"""Stage 13: keep the daily database in a GitHub Release, not in git.

Until Stage 12 the scheduled run committed published/warehouse.duckdb every
day. Git keeps every version of a binary file forever, so the repository grew
by about 1.7 MB a day. Now the file is an ASSET of one release, "data-latest",
which each run replaces. Release assets aren't part of git history.

    download   before a run: get the previous run's database
    upload     after a run: replace the asset with the new database

Both use the GitHub CLI (`gh`), which is preinstalled on GitHub's runners
and authenticated there by the workflow's own short-lived token.

Migration: the first run after this change finds no release. It then takes
the last version of the database that was committed to git, once, so no
history is lost. After that the release is the only copy that changes.
"""

import json
import shutil
import subprocess
from pathlib import Path

RELEASE = "data-latest"
ASSET = "warehouse.duckdb"
SAFE_ASSET = "warehouse.safe-copy.duckdb"   # uploaded first: `gh --clobber` deletes before it uploads
DB_PATH = Path("published/warehouse.duckdb")
GIT_PATH = "published/warehouse.duckdb"     # where it used to be committed


class ReleaseError(RuntimeError):
    pass


def run(args, check=True):
    """Run a command, return (exit code, stdout, stderr). Patched in the tests."""
    result = subprocess.run(args, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise ReleaseError(f"{' '.join(args[:3])} failed: {result.stderr.strip()}")
    return result.returncode, result.stdout, result.stderr


def release_assets(release=RELEASE):
    """{asset name: size} for the release, or None if the release doesn't exist.

    Any other failure (network, auth) raises: the run must not carry on with
    an old copy of the database and then upload it over the newer one."""
    code, out, err = run(["gh", "release", "view", release, "--json", "assets"], check=False)
    if code != 0:
        if "release not found" in err.lower():
            return None
        raise ReleaseError(f"couldn't read release {release}: {err.strip()}")
    return {a["name"]: a["size"] for a in json.loads(out)["assets"]}


def last_committed_version(path=GIT_PATH):
    """The last commit in which the database was added or changed, or None.

    Refuses a shallow clone: with only the latest commit, git would find no
    committed database and the run would silently start with no history."""
    _, shallow, _ = run(["git", "rev-parse", "--is-shallow-repository"])
    if shallow.strip() == "true":
        raise ReleaseError("this clone has no git history (shallow): check out with "
                           "fetch-depth: 0 to recover the last committed database")
    _, out, _ = run(["git", "log", "-1", "--format=%H", "--diff-filter=AM", "--", path])
    return out.strip() or None


def download(db_path=DB_PATH, release=RELEASE, log=print):
    """Put the previous database at db_path. Returns where it came from."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    assets = release_assets(release)
    if assets is not None:
        name = ASSET if ASSET in assets else SAFE_ASSET if SAFE_ASSET in assets else None
        if name is None:
            raise ReleaseError(
                f"release {release} has no {ASSET}. Re-upload a good copy "
                f"(scripts/published_db.py upload) before running, or the run would start "
                f"with no history.")
        if name == SAFE_ASSET:
            log(f"{ASSET} is missing (the last upload stopped halfway): using {SAFE_ASSET}")
        run(["gh", "release", "download", release, "--pattern", name,
             "--output", str(db_path), "--clobber"])
        if db_path.stat().st_size != assets[name]:
            raise ReleaseError(f"downloaded {db_path.stat().st_size} bytes, "
                               f"expected {assets[name]}")
        log(f"Got the previous database from release {release} "
            f"({assets[name] / 1e6:.1f} MB)")
        return "release"
    commit = last_committed_version()
    if commit:
        _, data, _ = run_bytes(["git", "show", f"{commit}:{GIT_PATH}"])
        db_path.write_bytes(data)
        log(f"No release {release} yet: took the database last committed in "
            f"{commit[:7]} (one-time migration out of git)")
        return "git"
    log("No previous database: this is the first run")
    return "none"


def run_bytes(args):
    """Like run(), for a command whose output is binary."""
    result = subprocess.run(args, capture_output=True)
    if result.returncode != 0:
        raise ReleaseError(f"{' '.join(args[:3])} failed: {result.stderr.decode().strip()}")
    return result.returncode, result.stdout, result.stderr


def upload(run_id, db_path=DB_PATH, release=RELEASE, log=print):
    """Replace the release's database with db_path (creating the release once)."""
    db_path = Path(db_path)
    if not db_path.exists() or db_path.stat().st_size == 0:
        raise ReleaseError(f"{db_path} is missing or empty: nothing uploaded")
    notes = (f"The pipeline's database after scheduled run {run_id}. Replaced by every run; "
             f"this is not a software release. Download it to use the dashboard locally: "
             f"python scripts/published_db.py download")
    if release_assets(release) is None:
        run(["gh", "release", "create", release, "--title", "Latest pipeline database",
             "--notes", notes, "--prerelease", "--latest=false"])
        log(f"Created release {release}")
    if db_path.name != ASSET:              # the asset takes the file's own name
        raise ReleaseError(f"expected a file named {ASSET}, got {db_path.name}")
    # 1. the safe copy, 2. the main asset. If 2 fails after gh deleted the old
    # main asset, the next run downloads the safe copy, which is this run's data.
    safe = db_path.with_name(SAFE_ASSET)
    shutil.copyfile(db_path, safe)
    try:
        run(["gh", "release", "upload", release, str(safe), "--clobber"])
    finally:
        safe.unlink(missing_ok=True)
    run(["gh", "release", "upload", release, str(db_path), "--clobber"])
    run(["gh", "release", "edit", release, "--notes", notes])
    size = (release_assets(release) or {}).get(ASSET)
    if size != db_path.stat().st_size:
        raise ReleaseError(f"release has {size} bytes for {ASSET}, "
                           f"expected {db_path.stat().st_size}")
    log(f"Uploaded {db_path} to release {release} ({size / 1e6:.1f} MB) for run {run_id}")
