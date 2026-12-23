"""Stage 8: request, wait for and download the GBIF bulk file.

    python scripts/stage8_bulk_download.py --user ansh            # new request
    python scripts/stage8_bulk_download.py --key 0012345-2612...  # resume an existing one
"""

import argparse
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import bulk_download  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user", help="GBIF username (or set GBIF_USER)")
    parser.add_argument("--key", help="resume a download GBIF is already building")
    args = parser.parse_args()

    settings = yaml.safe_load(open("config/bulk_download.yaml"))
    print(f"GBIF search says {bulk_download.expected_count(settings):,} records match")

    key = args.key
    if not key:
        username, password = bulk_download.credentials(args.user)
        key = bulk_download.request_download(settings, username, password)
        print(f"Requested download {key}")
    info = bulk_download.wait_until_ready(key)
    print(f"Ready: {info['totalRecords']:,} records, {info['size'] / 1e6:,.0f} MB, DOI {info.get('doi')}")
    path = bulk_download.fetch_file(info)
    print(f"Saved {path}")


if __name__ == "__main__":
    main()
