# SPDX-License-Identifier: Apache-2.0
"""The ``updater`` block of status.json (BRF15): pyEfis shows
``pyefis-data <version>, <build>`` from it, so the build string must take the
form pyEfis and fix-gateway use."""
import json
import shutil
import subprocess

import pytest

import pyefis_data
from pyefis_data import build, panel_change

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path):
    """A one-commit repo with pyefis_data/__init__.py tracked in it."""
    repo = tmp_path / "repo"
    pkg = repo / "pyefis_data"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('__version__ = "0.9.0"\n')
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "c")
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return pkg / "__init__.py", sha


@needs_git
def test_checkout_commit(checkout):
    init, sha = checkout
    assert build.git_build(init) == f"commit {sha[:12]}"


@needs_git
def test_checkout_baseline_tag_wins_and_latest_cut(checkout):
    init, _ = checkout
    repo = init.parent.parent
    for tag in ("baseline-2026-12-03", "baseline-2026-12-03-2", "v0.9.0",
                "baseline-junk"):
        _git(repo, "tag", tag)
    assert build.git_build(init) == "baseline-2026-12-03-2"


@needs_git
def test_checkout_modified_counts_tracked_files_only(checkout):
    init, sha = checkout
    (init.parent / "untracked.py").write_text("x = 1\n")
    assert build.git_build(init) == f"commit {sha[:12]}"
    init.write_text('__version__ = "0.9.1"\n')
    assert build.git_build(init) == f"commit {sha[:12]} (modified)"


@needs_git
def test_untracked_copy_is_not_a_checkout(checkout):
    # An installed copy that happens to sit inside some other repository.
    init, _ = checkout
    stray = init.parent.parent / "site" / "pyefis_data"
    stray.mkdir(parents=True)
    (stray / "__init__.py").write_text("")
    assert build.git_build(stray / "__init__.py") is None


class _Dist:
    def __init__(self, text):
        self._text = text

    def read_text(self, name):
        assert name == "direct_url.json"
        return self._text


def _pep610(monkeypatch, doc):
    from importlib import metadata
    text = None if doc is None else json.dumps(doc)
    monkeypatch.setattr(metadata, "distribution", lambda name: _Dist(text))


SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("vcs_info,expect", [
    ({"vcs": "git", "commit_id": SHA}, "commit 0123456789ab"),
    ({"vcs": "git", "commit_id": SHA, "requested_revision": "baseline-2026-12-03"},
     "baseline-2026-12-03"),
    ({"vcs": "git", "commit_id": SHA, "requested_revision": "v0.9.0"},
     "commit 0123456789ab"),
    ({"vcs": "git", "commit_id": "not-a-sha"}, None),
])
def test_installed_package_pep610(monkeypatch, vcs_info, expect):
    _pep610(monkeypatch, {"url": "https://github.com/x/y", "vcs_info": vcs_info})
    assert build.installed_build() == expect


def test_installed_from_index_or_directory_records_no_build(monkeypatch):
    _pep610(monkeypatch, {"url": "file:///src", "dir_info": {}})
    assert build.installed_build() is None
    _pep610(monkeypatch, None)
    assert build.installed_build() is None


def test_checkout_is_read_before_the_installed_record(monkeypatch):
    monkeypatch.setattr(build, "git_build", lambda f: "commit aaaaaaaaaaaa")
    _pep610(monkeypatch, {"url": "u", "vcs_info": {"commit_id": SHA}})
    assert build.build() == "commit aaaaaaaaaaaa"
    monkeypatch.setattr(build, "git_build", lambda f: None)
    assert build.build() == "commit 0123456789ab"


def test_unknown_build_is_null(monkeypatch):
    monkeypatch.setattr(build, "git_build", lambda f: None)

    def missing(name):
        from importlib.metadata import PackageNotFoundError
        raise PackageNotFoundError(name)
    from importlib import metadata
    monkeypatch.setattr(metadata, "distribution", missing)
    assert build.report() == {"version": pyefis_data.__version__, "build": None}


def test_report_never_raises(monkeypatch):
    def boom(f):
        raise RuntimeError("x")
    monkeypatch.setattr(build, "git_build", boom)
    assert build.report()["build"] is None


def test_panel_refresh_writes_the_updater_block(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "build", lambda: "baseline-2026-12-03")
    out = tmp_path / "status.json"
    out.write_text(json.dumps({"ok": True, "packs": [], "keep": 1}))
    panel_change.refresh_status(out=out, path=tmp_path / "panel.jsonl")
    doc = json.loads(out.read_text())
    assert doc["keep"] == 1
    assert doc["updater"] == {"version": pyefis_data.__version__,
                              "build": "baseline-2026-12-03"}
