"""Everything that talks to the GBIF API lives in this file.

Keeping all API code in one place means that if GBIF changes something,
we only have one file to fix.
"""

import json
import time

import requests

BASE_URL = "https://api.gbif.org/v1"

# Facts we checked against GBIF's docs and live API (Dec 2026):
MAX_PAGE_SIZE = 300        # GBIF silently caps "limit" at 300
MAX_OFFSET = 100_000       # offset + limit above this returns an error
# Measured Dec 2026: pages past offset 10,000 crawl (90s for a fraction of a
# page, vs ~2s normally). So we never page that deep: big species are split
# into one search per year, and a huge year into one search per month.
DEEP_PAGING_LIMIT = 10_000

SECONDS_BETWEEN_REQUESTS = 0.5   # be polite: GBIF has no published rate limit
MAX_RETRIES = 4
TIMEOUT_SECONDS = 30            # longest wait to connect, or between two chunks of data
MAX_SECONDS_PER_REQUEST = 120   # longest a whole page download may take

# Status codes worth retrying: "too many requests" and temporary server errors.
RETRYABLE_STATUS_CODES = [429, 500, 502, 503, 504]


def get_json(url, params):
    """GET a URL and return the JSON body, retrying on temporary failures.

    Waits longer after each failed try (1s, 2s, 4s, 8s). This is called
    "exponential backoff": it gives a busy server time to recover.
    """
    wait_seconds = 1

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(url, params=params, timeout=TIMEOUT_SECONDS,
                                    stream=True)
            if response.status_code == 200:
                return read_json_with_deadline(response)
        except requests.exceptions.RequestException as error:
            # Network problem (no connection, timeout, too slow...). Treat it as temporary.
            print(f"  attempt {attempt}: network error: {error}")
        else:
            if response.status_code not in RETRYABLE_STATUS_CODES:
                # 400 or 404 means our request is wrong. Retrying won't help.
                response.raise_for_status()
            print(f"  attempt {attempt}: HTTP {response.status_code}, will retry")

        if attempt < MAX_RETRIES:
            time.sleep(wait_seconds)
            wait_seconds = wait_seconds * 2

    raise RuntimeError(f"GBIF request failed after {MAX_RETRIES} attempts: {url}")


class SlowResponseError(requests.exceptions.RequestException):
    """The server kept sending data, but too slowly to ever finish."""


def read_json_with_deadline(response):
    """Read the response body in chunks, giving up after MAX_SECONDS_PER_REQUEST.

    Why not just response.json()? requests' timeout only limits the gap
    BETWEEN chunks of data. A server that drips a few bytes every 20 seconds
    never trips it, and the program hangs forever. (This happened to us on
    a real full run in Dec 2026.) So we also watch the total time.
    """
    started = time.monotonic()
    chunks = []
    try:
        for chunk in response.iter_content(chunk_size=64 * 1024):
            chunks.append(chunk)
            if time.monotonic() - started > MAX_SECONDS_PER_REQUEST:
                raise SlowResponseError(
                    f"download took over {MAX_SECONDS_PER_REQUEST}s, giving up on this try")
    finally:
        response.close()
    return json.loads(b"".join(chunks))


def resolve_species_key(scientific_name):
    """Turn a name like "Panthera uncia" into GBIF's numeric species key.

    Why: names are messy. GBIF treats "Panthera uncia" as a SYNONYM of
    "Uncia uncia". Searching by the accepted key gets every record, no matter
    which name the observer used.
    """
    match = get_json(f"{BASE_URL}/species/match", {"name": scientific_name})

    if match.get("matchType") == "NONE":
        raise ValueError(f"GBIF could not match the name: {scientific_name}")

    # If the name is a synonym, use the accepted species instead.
    if match.get("status") == "SYNONYM" and "acceptedUsageKey" in match:
        species_key = match["acceptedUsageKey"]
    else:
        species_key = match["usageKey"]

    return {
        "species_key": species_key,
        "searched_name": scientific_name,
        "gbif_accepted_name": match.get("species"),
        "name_status": match.get("status"),
        "match_type": match.get("matchType"),
    }


def fetch_occurrences(species_key, start_year, max_records=None):
    """Download occurrence records for one species since start_year.

    Returns (records, total_count). total_count is how many records GBIF says
    exist, which can be more than we downloaded if max_records is set.

    Small species: one search, read page by page.
    Big species (over DEEP_PAGING_LIMIT records): one search per year,
    so no single search ever has to page past record 10,000.
    """
    current_year = time.localtime().tm_year
    whole_range = {"taxonKey": species_key, "year": f"{start_year},{current_year}"}

    first_page = get_page(whole_range, offset=0)
    total_count = first_page["count"]

    fits_in_one_search = total_count <= DEEP_PAGING_LIMIT
    if fits_in_one_search or (max_records is not None and max_records <= DEEP_PAGING_LIMIT):
        records = page_through(whole_range, first_page, max_records)
        return records, total_count

    print(f"  {total_count} records is too many for one search: splitting by year")
    records = []
    for year in range(start_year, current_year + 1):
        remaining = None if max_records is None else max_records - len(records)
        if remaining == 0:
            break
        filters = {"taxonKey": species_key, "year": year}
        records.extend(fetch_slice(filters, remaining))

    return records, total_count


def fetch_slice(filters, max_records):
    """Fetch one year. If even one year is too big, split it into months."""
    first_page = get_page(filters, offset=0)
    if first_page["count"] <= DEEP_PAGING_LIMIT:
        return page_through(filters, first_page, max_records)

    print(f"  year {filters['year']} has {first_page['count']} records: splitting by month")
    records = []
    for month in range(1, 13):
        remaining = None if max_records is None else max_records - len(records)
        if remaining == 0:
            break
        month_filters = {**filters, "month": month}
        records.extend(page_through(month_filters, get_page(month_filters, 0), remaining))
    return records


def get_page(filters, offset):
    params = {**filters, "limit": MAX_PAGE_SIZE, "offset": offset}
    return get_json(f"{BASE_URL}/occurrence/search", params)


def page_through(filters, first_page, max_records=None):
    """Read one search page by page, starting from a page we already have."""
    total_count = first_page["count"]
    label = ", ".join(f"{k}={v}" for k, v in filters.items() if k != "taxonKey")
    records = []
    page = first_page
    offset = 0

    while True:
        page_records = page["results"]
        records.extend(page_records)
        print(f"  [{label}] page at offset {offset}: got {len(page_records)} records "
              f"({len(records)} of {total_count} so far)")

        # Stop when GBIF says there's nothing left, or when we hit a limit.
        if page["endOfRecords"] or len(page_records) == 0:
            break
        if max_records is not None and len(records) >= max_records:
            records = records[:max_records]
            break
        offset = offset + MAX_PAGE_SIZE
        if offset >= DEEP_PAGING_LIMIT:
            # Only reachable if a single month has over 10,000 records.
            print(f"  WARNING: stopping at {DEEP_PAGING_LIMIT} records for [{label}]; "
                  f"{total_count - len(records)} records left out")
            break

        time.sleep(SECONDS_BETWEEN_REQUESTS)
        page = get_page(filters, offset)

    return records
