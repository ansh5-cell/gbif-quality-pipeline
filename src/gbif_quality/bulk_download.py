"""Stage 8: GBIF's bulk download API, for millions of records at once.

The search API (Stages 1-7) returns 300 records per request, so 4.78
million records would take about 16,000 requests. A bulk download is one
request: GBIF builds a single file on its side, then we fetch it.

Steps: request_download() -> wait_until_ready() -> fetch_file()

A download needs a free GBIF account. The password is read from your
Mac's Keychain (or from environment variables in CI), never from code.
"""

import json
import os
import subprocess
import time
from pathlib import Path

import requests

from gbif_quality.gbif_client import BASE_URL

DOWNLOAD_DIR = Path("data/bulk")
KEYCHAIN_SERVICE = "gbif-api"
SECONDS_BETWEEN_CHECKS = 60
MAX_HOURS_TO_WAIT = 12


def credentials(username=None):
    """(username, password) from GBIF_USER/GBIF_PASSWORD, else the macOS Keychain."""
    username = username or os.environ.get("GBIF_USER")
    password = os.environ.get("GBIF_PASSWORD")
    if not username:
        raise RuntimeError("Set GBIF_USER (your GBIF username) or pass --user")
    if not password:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", username, "-w"],
            capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"No GBIF password found. Save it with:\n"
                f"  security add-generic-password -s {KEYCHAIN_SERVICE} -a {username} -w")
        password = result.stdout.strip()
    return username, password


def build_predicate(settings):
    """The filter GBIF applies, in its own JSON format."""
    return {
        "type": "and",
        "predicates": [
            {"type": "equals", "key": "TAXON_KEY", "value": str(settings["kingdom_key"])},
            {"type": "in", "key": "IUCN_RED_LIST_CATEGORY",
             "values": list(settings["iucn_categories"])},
            {"type": "greaterThanOrEquals", "key": "YEAR", "value": str(settings["start_year"])},
        ],
    }


def expected_count(settings):
    """How many records GBIF's search says match, to check the file against later."""
    params = [("limit", 0), ("kingdomKey", settings["kingdom_key"]),
              ("year", f"{settings['start_year']},{time.localtime().tm_year}")]
    params += [("iucnRedListCategory", c) for c in settings["iucn_categories"]]
    response = requests.get(f"{BASE_URL}/occurrence/search", params=params, timeout=60)
    response.raise_for_status()
    return response.json()["count"]


def request_download(settings, username, password):
    """Ask GBIF to build the file. Returns the download key, e.g. '0012345-261201...'."""
    body = {"creator": username, "sendNotification": False,
            "format": settings["format"], "predicate": build_predicate(settings)}
    response = requests.post(f"{BASE_URL}/occurrence/download/request", json=body,
                             auth=(username, password), timeout=60)
    if response.status_code == 401:
        raise RuntimeError("GBIF rejected the username or password")
    response.raise_for_status()
    return response.text.strip()


def download_status(key):
    response = requests.get(f"{BASE_URL}/occurrence/download/{key}", timeout=60)
    response.raise_for_status()
    return response.json()


FAILED_STATUSES = ("FAILED", "KILLED", "CANCELLED", "FILE_ERASED")
# Exit codes for --check, read by Airflow's sensor. NOT_YET is deliberately not 1:
# Python exits with 1 when it crashes, and a crash must fail, not wait 12 hours.
READY, FAILED, NOT_YET = 0, 2, 99


def check_status(key):
    """One look at a download: (READY / NOT_YET / FAILED, what GBIF said).

    A key GBIF doesn't know (404) is FAILED; a network hiccup or a GBIF
    server error is NOT_YET, so the sensor simply looks again later."""
    try:
        status = download_status(key)["status"]
    except requests.HTTPError as error:
        code = error.response.status_code if error.response is not None else None
        if code is not None and 400 <= code < 500:
            return FAILED, f"GBIF answered {code}: no such download"
        return NOT_YET, f"GBIF answered {code}; will look again"
    except (requests.ConnectionError, requests.Timeout) as error:
        return NOT_YET, f"couldn't reach GBIF ({type(error).__name__}); will look again"
    if status == "SUCCEEDED":
        return READY, status
    if status in FAILED_STATUSES:
        return FAILED, status
    return NOT_YET, status


def wait_until_ready(key, seconds_between_checks=SECONDS_BETWEEN_CHECKS):
    """Check every minute until GBIF says SUCCEEDED (or it fails, or 12 hours pass)."""
    deadline = time.monotonic() + MAX_HOURS_TO_WAIT * 3600
    while True:
        info = download_status(key)
        status = info["status"]
        print(f"  {time.strftime('%H:%M:%S')} {key}: {status}")
        if status == "SUCCEEDED":
            return info
        if status in FAILED_STATUSES:
            raise RuntimeError(f"GBIF download {key} ended as {status}")
        if time.monotonic() > deadline:
            raise RuntimeError(f"GBIF download {key} not ready after {MAX_HOURS_TO_WAIT} hours")
        time.sleep(seconds_between_checks)


def fetch_file(info, folder=DOWNLOAD_DIR):
    """Download the finished zip, resuming if it was interrupted. Returns its path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{info['key']}.zip"
    expected_size = info.get("size")
    if path.exists() and expected_size and path.stat().st_size == expected_size:
        return path
    partial = path.with_suffix(".zip.part")
    have = partial.stat().st_size if partial.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    with requests.get(info["downloadLink"], headers=headers, stream=True, timeout=60) as response:
        response.raise_for_status()
        mode = "ab" if response.status_code == 206 else "wb"
        with open(partial, mode) as file:
            for chunk in response.iter_content(chunk_size=8 * 1024 * 1024):
                file.write(chunk)
    if expected_size and partial.stat().st_size != expected_size:
        raise RuntimeError(f"Downloaded {partial.stat().st_size} bytes, expected {expected_size}")
    partial.rename(path)
    (folder / f"{info['key']}.json").write_text(json.dumps(info, indent=2))
    return path
