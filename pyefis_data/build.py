# SPDX-License-Identifier: Apache-2.0
"""Which build of the updater this device runs (BRF15).

pyEfis shows one identity line per package on its About screen and writes it
to its startup log: ``pyefis-data 0.9.0, baseline-2026-12-03``. pyEfis never
reconstructs another package's build, so the updater reports its own in the
``updater`` block of ``status.json``::

    "updater": {"version": "0.9.0", "build": "baseline-2026-12-03"}

``build`` takes the same form pyEfis and fix-gateway use, because pyEfis shows
the string as given:

* ``baseline-YYYY-MM-DD`` (or ``-N`` for a later cut that day) when a baseline
  tag points at the installed commit; with several, the latest cut;
* otherwise ``commit <first 12 hex>``;
* `` (modified)`` appended when a tracked file differs from the commit
  (untracked files do not count): a patch-deployed tree is not that commit.

Sources, in order: the git checkout ``pyefis_data/__init__.py`` is tracked in
(the benches run one, and an editable install points at one), then the PEP 610
``direct_url.json`` pip writes for an install from a git URL. Neither gives
``None``, which pyEfis shows as "build unknown". Nothing here raises.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import __version__

DIST_NAME = "makerplane-data"
SHORT_SHA = 12
_BASELINE = re.compile(r"baseline-(\d{4}-\d{2}-\d{2})(?:-(\d+))?")
_SHA = re.compile(r"[0-9a-f]{40}")


def _git(cwd: Path, *args: str) -> str | None:
    """stdout of ``git -C cwd args``, or None on any failure."""
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _cut(tag: str) -> tuple[str, int]:
    # baseline-2026-11-30-2 is the second cut of that day; the bare date is the first.
    m = _BASELINE.fullmatch(tag)
    return (m.group(1), int(m.group(2) or 1))


def git_build(module_file) -> str | None:
    """The build of the checkout ``module_file`` is tracked in, or None when
    it is not tracked (an installed copy, even one inside some other
    checkout) or git is missing."""
    path = Path(module_file).resolve()
    here = path.parent
    if _git(here, "ls-files", "--error-unmatch", path.name) is None:
        return None
    sha = _git(here, "rev-parse", "HEAD")
    if not sha or not _SHA.fullmatch(sha):
        return None
    tags = [t for t in (_git(here, "tag", "--points-at", "HEAD",
                             "--list", "baseline-*") or "").split()
            if _BASELINE.fullmatch(t)]
    build = max(tags, key=_cut) if tags else f"commit {sha[:SHORT_SHA]}"
    dirty = _git(here, "status", "--porcelain", "--untracked-files=no")
    if dirty is None or dirty:
        build += " (modified)"
    return build


def installed_build(dist_name: str = DIST_NAME) -> str | None:
    """The build pip recorded for an install from a git URL (PEP 610), or
    None. A requested revision that is a baseline tag is reported as the tag;
    an install from an index or a plain directory records no commit."""
    try:
        from importlib import metadata
        raw = metadata.distribution(dist_name).read_text("direct_url.json")
        info = json.loads(raw).get("vcs_info") if raw else None
    except Exception:
        return None
    if not isinstance(info, dict):
        return None
    rev, sha = info.get("requested_revision"), info.get("commit_id")
    if isinstance(rev, str) and _BASELINE.fullmatch(rev):
        return rev
    if isinstance(sha, str) and _SHA.fullmatch(sha):
        return f"commit {sha[:SHORT_SHA]}"
    return None


def build() -> str | None:
    """The updater's build: the checkout first, then the installed record."""
    from . import __file__ as init_file
    try:
        return git_build(init_file) or installed_build()
    except Exception:
        return None


def report() -> dict:
    """The ``updater`` block of status.json. Never raises."""
    return {"version": __version__, "build": build()}
