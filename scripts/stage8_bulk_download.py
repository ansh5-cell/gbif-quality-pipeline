"""Stage 8: request, wait for and download the GBIF bulk file.

    python scripts/stage8_bulk_download.py --user ansh                 # request, wait, download
    python scripts/stage8_bulk_download.py --key 0012345-2612...       # resume an existing one

For a scheduler (Stage 12), the same three steps one at a time:

    python scripts/stage8_bulk_download.py --user ansh --request-only  # prints only the key
    python scripts/stage8_bulk_download.py --key <key> --check         # exit 0 ready, 99 not yet, 2 failed
    python scripts/stage8_bulk_download.py --key <key>                 # download (it's ready)
"""

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gbif_quality import bulk_download  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user", help="GBIF username (or set GBIF_USER)")
    parser.add_argument("--key", help="a download GBIF is building or has built")
    parser.add_argument("--request-only", action="store_true",
                        help="request a download and print only its key")
    parser.add_argument("--check", action="store_true",
                        help="look once: exit 0 if ready, 99 if not yet, 2 if it failed")
    args = parser.parse_args()
    settings = yaml.safe_load(open(ROOT / "config" / "bulk_download.yaml"))

    if args.check:
        if not args.key:
            sys.exit("--check needs --key")
        code, status = bulk_download.check_status(args.key)
        print(f"{args.key}: {status}")
        sys.exit(code)

    key = args.key
    if not key:
        username, password = bulk_download.credentials(args.user)
        if not args.request_only:
            print(f"GBIF search says {bulk_download.expected_count(settings):,} records match")
        key = bulk_download.request_download(settings, username, password)
        if args.request_only:
            print(key)                   # the last line is what the scheduler keeps
            return
        print(f"Requested download {key}")
    info = bulk_download.wait_until_ready(key)
    print(f"Ready: {info['totalRecords']:,} records, {info['size'] / 1e6:,.0f} MB, DOI {info.get('doi')}")
    path = bulk_download.fetch_file(info)
    print(f"Saved {path}")


if __name__ == "__main__":
    main()
