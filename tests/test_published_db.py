"""Stage 13: the daily database lives in a release, not in git.

`gh` is faked (no network); `git` is real, in a throwaway repository."""

import json
import subprocess
from pathlib import Path

import pytest

from gbif_quality import published_db as pdb

real_run = pdb.run


class FakeGitHub:
    """Just enough of `gh release` to test against, holding assets in memory."""

    def __init__(self, release_exists=True, assets=None, view_error=None, fail_upload_of=None):
        self.releases = {pdb.RELEASE: dict(assets or {})} if release_exists else {}
        self.view_error = view_error
        self.fail_upload_of = fail_upload_of
        self.calls = []

    def __call__(self, args, check=True):
        if args[0] != "gh":
            return real_run(args, check)
        self.calls.append(args[1:3])
        verb, release = args[2], args[3]
        if verb == "view":
            if self.view_error:
                return self._fail(self.view_error, check)
            if release not in self.releases:
                return self._fail("release not found", check)
            assets = [{"name": n, "size": len(b)} for n, b in self.releases[release].items()]
            return 0, json.dumps({"assets": assets}), ""
        if verb == "create":
            self.releases[release] = {}
        elif verb == "upload":
            path = Path(args[4])
            if self.fail_upload_of == path.name:
                self.releases[release].pop(path.name, None)     # gh deletes, then fails
                return self._fail("upload interrupted", check)
            self.releases[release][path.name] = path.read_bytes()
        elif verb == "download":
            out = args[args.index("--output") + 1]
            name = args[args.index("--pattern") + 1]
            open(out, "wb").write(self.releases[release][name])
        return 0, "", ""

    def _fail(self, message, check):
        if check:
            raise pdb.ReleaseError(message)
        return 1, "", message


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git repository whose history has two committed versions, then the removal."""
    monkeypatch.chdir(tmp_path)

    def git(*args):
        subprocess.run(["git", *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "test")
    db = tmp_path / pdb.GIT_PATH
    db.parent.mkdir()
    for version in [b"version 1", b"version 2 (last committed)"]:
        db.write_bytes(version)
        git("add", "-f", pdb.GIT_PATH)
        git("commit", "-q", "-m", "daily run")
    git("rm", "-q", "--cached", pdb.GIT_PATH)
    git("commit", "-q", "-m", "Stage 13: stop committing the database")
    db.unlink()
    return tmp_path


def test_download_from_the_release(repo, monkeypatch):
    gh = FakeGitHub(assets={pdb.ASSET: b"from the release"})
    monkeypatch.setattr(pdb, "run", gh)
    assert pdb.download(log=lambda *_: None) == "release"
    assert pdb.DB_PATH.read_bytes() == b"from the release"


def test_first_run_after_the_change_recovers_the_last_committed_copy(repo, monkeypatch):
    monkeypatch.setattr(pdb, "run", FakeGitHub(release_exists=False))
    assert pdb.download(log=lambda *_: None) == "git"
    assert pdb.DB_PATH.read_bytes() == b"version 2 (last committed)"   # not version 1


def test_once_the_release_exists_git_is_never_used_again(repo, monkeypatch):
    """A newer database in the release must win over the stale one in git history."""
    gh = FakeGitHub(assets={pdb.ASSET: b"newer, from the release"})
    monkeypatch.setattr(pdb, "run", gh)
    pdb.download(log=lambda *_: None)
    assert pdb.DB_PATH.read_bytes() == b"newer, from the release"


def test_a_network_or_auth_error_stops_the_run_instead_of_using_an_old_copy(repo, monkeypatch):
    monkeypatch.setattr(pdb, "run", FakeGitHub(view_error="HTTP 502: Bad Gateway"))
    with pytest.raises(pdb.ReleaseError, match="couldn't read release"):
        pdb.download(log=lambda *_: None)
    assert not pdb.DB_PATH.exists()


def test_a_release_with_no_database_stops_the_run(repo, monkeypatch):
    monkeypatch.setattr(pdb, "run", FakeGitHub(assets={}))
    with pytest.raises(pdb.ReleaseError, match="has no warehouse.duckdb"):
        pdb.download(log=lambda *_: None)


def test_no_release_and_no_database_ever_committed_is_a_first_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for args in [["init", "-q"], ["config", "user.email", "t@example.com"],
                 ["config", "user.name", "t"], ["commit", "-q", "--allow-empty", "-m", "start"]]:
        subprocess.run(["git", *args], check=True, capture_output=True)
    monkeypatch.setattr(pdb, "run", FakeGitHub(release_exists=False))
    assert pdb.download(log=lambda *_: None) == "none"


def test_a_shallow_clone_refuses_instead_of_losing_history(repo, tmp_path, monkeypatch):
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow)],
                   check=True, capture_output=True)
    monkeypatch.chdir(shallow)
    monkeypatch.setattr(pdb, "run", FakeGitHub(release_exists=False))
    with pytest.raises(pdb.ReleaseError, match="shallow"):
        pdb.download(log=lambda *_: None)


def test_upload_creates_the_release_once_then_replaces_the_asset(repo, monkeypatch):
    gh = FakeGitHub(release_exists=False)
    monkeypatch.setattr(pdb, "run", gh)
    pdb.DB_PATH.write_bytes(b"run 1")
    pdb.upload("run1", log=lambda *_: None)
    pdb.DB_PATH.write_bytes(b"run 2, a bit longer")
    pdb.upload("run2", log=lambda *_: None)
    assert gh.releases[pdb.RELEASE] == {pdb.ASSET: b"run 2, a bit longer",
                                        pdb.SAFE_ASSET: b"run 2, a bit longer"}
    assert [c for c in gh.calls if c[1] == "create"] == [["release", "create"]]


def test_upload_refuses_a_missing_or_empty_database(repo, monkeypatch):
    gh = FakeGitHub(assets={pdb.ASSET: b"keep me"})
    monkeypatch.setattr(pdb, "run", gh)
    with pytest.raises(pdb.ReleaseError, match="missing or empty"):
        pdb.upload("run1", log=lambda *_: None)
    pdb.DB_PATH.write_bytes(b"")
    with pytest.raises(pdb.ReleaseError, match="missing or empty"):
        pdb.upload("run1", log=lambda *_: None)
    assert gh.releases[pdb.RELEASE][pdb.ASSET] == b"keep me"


ROOT = Path(__file__).resolve().parent.parent


def test_the_workflow_no_longer_commits_the_database():
    workflow = (ROOT / ".github" / "workflows" / "scheduled_run.yml").read_text()
    commit_step = workflow.split("name: Commit the report")[1]
    assert "warehouse.duckdb" not in commit_step
    assert "published_db.py download" in workflow and "published_db.py upload" in workflow
    assert workflow.index("published_db.py download") < workflow.index("run_pipeline.py")


def test_the_database_is_ignored_by_git():
    ignore = (ROOT / ".gitignore").read_text()
    assert "published/warehouse.duckdb" in ignore.splitlines()


def test_an_upload_that_stops_halfway_loses_nothing(repo, monkeypatch):
    """gh --clobber deletes the old asset before uploading. If that upload fails,
    the next run must still get this run's database (from the safe copy)."""
    gh = FakeGitHub(assets={pdb.ASSET: b"yesterday", pdb.SAFE_ASSET: b"yesterday"},
                    fail_upload_of=pdb.ASSET)
    monkeypatch.setattr(pdb, "run", gh)
    pdb.DB_PATH.write_bytes(b"today")
    with pytest.raises(pdb.ReleaseError, match="interrupted"):
        pdb.upload("today", log=lambda *_: None)
    assert pdb.ASSET not in gh.releases[pdb.RELEASE]          # the main copy is gone...
    pdb.DB_PATH.unlink()
    assert pdb.download(log=lambda *_: None) == "release"
    assert pdb.DB_PATH.read_bytes() == b"today"               # ...but nothing was lost
