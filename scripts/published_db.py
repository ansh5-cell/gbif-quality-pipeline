"""Stage 13: get or replace the daily database kept in the "data-latest" release.

    python scripts/published_db.py download                  # previous run's database
    python scripts/published_db.py upload --run-id <run_id>   # after a run (the workflow)

Needs the GitHub CLI, signed in (`gh auth login`) on your own computer; on
GitHub's runners the workflow's token is used.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gbif_quality import published_db  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["download", "upload"])
    parser.add_argument("--run-id", help="for upload: the run the database is from")
    parser.add_argument("--db", default=str(published_db.DB_PATH))
    args = parser.parse_args()
    try:
        if args.action == "download":
            published_db.download(Path(args.db))
        else:
            if not args.run_id:
                parser.error("upload needs --run-id")
            published_db.upload(args.run_id, Path(args.db))
    except published_db.ReleaseError as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
