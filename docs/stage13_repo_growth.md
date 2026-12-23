# Stage 13: stop the repository growing with every daily run

## The problem

Since Stage 6, the daily GitHub run committed `published/warehouse.duckdb`, a 7 MB DuckDB file. Git keeps **every version** of a committed file forever, and a changed binary file barely compresses against the previous one. So each run added about **1.7 MB** to the repository's history, about 0.6 GB a year, for a file nobody needs old copies of.

Measured on `main` before this change: **7 versions** of the database in history, **49.4 MB** uncompressed and **12.5 MB** packed. It only grows.

## The change

- **The database lives in a GitHub Release.** The release is called `data-latest`, and the database is its asset `warehouse.duckdb`, replaced by every run. Release assets are stored by GitHub next to the repository, **not in git history**, so they don't make clones bigger.
- **Only the run's report is committed.** That's about 4 KB of text, so it diffs well.
- **The file is removed from git and ignored** (`.gitignore`). The copy on your disk stays; only git stops tracking it.
- **History is not rewritten.** The 7 old versions stay in history. Removing them would change every commit's ID (see "Not done" below).

The workflow (`.github/workflows/scheduled_run.yml`) now does this:

```
checkout (full history) → download the previous database → run the pipeline
    → upload the new database to the release → commit the report
```

`scripts/published_db.py` does the download and the upload with the GitHub CLI. That's preinstalled on GitHub's runners and signed in with the workflow's own short-lived token, so **no new secret is needed**.

## Details that matter

**Migration with no gap.**
- The first run after this change finds no release.
- It then takes the **last version that was committed to git** (from history), runs on it, and creates the release.
- No run's history (volume, freshness, first-seen keys) is lost.
- After that, git is never read again.

**Never carry on with an old copy.**
- If the release exists but can't be read (network, auth), the run **stops**.
- It doesn't fall back to the old copy in git history, because that copy would then be uploaded over the newer one, silently losing every run since the migration.
- A shallow clone is refused too: with no history, the migration step would think there had never been a database.

**`gh release upload --clobber` deletes before it uploads.** If an upload failed halfway, the release would have no database at all. So each run first uploads a **safe copy** (`warehouse.safe-copy.duckdb`) and then replaces the main asset. If the second step fails, the next run downloads the safe copy, which is that run's data.

**Every download and upload is checked.** The file size must match what the release reports, and an empty or missing file is never uploaded.

## Using the database locally

```bash
python scripts/published_db.py download     # needs the GitHub CLI, signed in: gh auth login
streamlit run dashboard/app.py
```

The repository is private, so downloading the asset needs a GitHub sign-in with access to it.

## Tests

`tests/test_published_db.py` has 12 tests. It uses a fake `gh` and a real throwaway git repository. They cover:

- downloading from the release;
- the migration taking the **last** committed version, not the first;
- the release winning over git once it exists;
- a network error stopping the run;
- a release with no database stopping the run;
- a first run with nothing anywhere;
- a shallow clone being refused;
- the release being created once, then only replaced;
- an empty file never being uploaded;
- **an upload that stops halfway losing nothing;**
- the workflow no longer committing the database, and downloading before it runs;
- git ignoring the file.

I broke the error handling on purpose (falling back to git on *any* error), and a test failed.

## Not done: rewriting history (your decision)

The 7 old versions, 12.5 MB packed, stay in git history.

Removing them is possible:
- run `git filter-repo --path published/warehouse.duckdb --invert-paths`, then force-push `main`;
- but it gives **every commit a new ID**, breaks every existing clone and branch, and loses PR links to the old commits.

For 12.5 MB that isn't worth it, so it's left for the owner to decide.
