# SPDX-License-Identifier: Apache-2.0
"""Weekly reproducibility audit of the live packs (BRF74, docs/pack_report.md).

For every pack the signed manifest lists, download the bytes through the
manifest (signature, then sha256), fetch its published ``report.json``
(checked against the manifest's ``report_sha256``) and re-run the checks, as
``packtool report --check`` does. A published number that this run does not
reproduce is a mismatch and fails the audit, naming the pack, the check and
both values. A pack this run cannot cover (a zip kind, one too large for a
hosted runner, one with no published record) is listed as skipped with the
reason, never silently left out.

When the record names a previous edition that the manifest still carries,
that edition's published record is supplied as ``previous``, so the delta
checks reproduce too.

Each record is re-run with the checks of the code that wrote it (Bill,
AER-7879): ``retro.commit`` for a retro record, ``built.commit`` for a build
record, checked out as a detached git worktree and run in its own process
(:class:`Pinned`). A check added or tightened since then does not fail an
old record, so the job goes red only when the same code, on the same bytes,
no longer gives the published number. A record whose commit this clone does
not have is re-run with the current code, and the summary says so.
"""

from __future__ import annotations

import hashlib
import json
import inspect
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import fetch, fetch_pack, report, signing
from .manifest import Manifest, PackEntry

#: The largest pack the audit downloads. A hosted runner has ~14 GB of disk;
#: the water pack (~3 GB) and the terrain packs (2.5-7.7 GB) are skipped.
MAX_BYTES = 1_000_000_000


@dataclass
class Mismatch:
    check: str
    published: str
    here: str


@dataclass
class Result:
    entry: PackEntry
    reproduced: int = 0
    not_here: list[str] = field(default_factory=list)   # check ids not reproducible here
    mismatches: list[Mismatch] = field(default_factory=list)
    error: str = ""
    previous: str = ""        # how the previous edition was supplied, for the summary
    checks_from: str = ""     # which code's checks re-ran the record, for the summary


@dataclass
class Audit:
    covered: list[Result] = field(default_factory=list)
    skipped: list[tuple[PackEntry, str]] = field(default_factory=list)

    @property
    def failed(self) -> list[Result]:
        return [r for r in self.covered if r.mismatches or r.error]


def skip_reason(entry: PackEntry, max_bytes: int = MAX_BYTES) -> str:
    """Why this run does not cover ``entry``, or "" if it does."""
    if entry.kind in report._ZIP_KINDS:
        return f"{entry.kind} is a zip pack, not a SQLite kind"
    if entry.kind in report._JSON_KINDS:
        return f"{entry.kind} is a JSON pack, not a SQLite kind"
    if entry.bytes > max_bytes:
        return (f"{entry.bytes / 1e9:.1f} GB, over the {max_bytes / 1e9:g} GB a hosted "
                "runner audits")
    if not entry.report_url:
        return "no published report"
    return ""


def _report_for(entry: PackEntry, http_get) -> dict:
    body = http_get(entry.report_url)
    got = hashlib.sha256(body).hexdigest()
    if got != entry.report_sha256:
        raise ValueError(f"{entry.report_url} sha256 {got} does not match the signed "
                         f"manifest's report_sha256 {entry.report_sha256}")
    return json.loads(body)


def _previous(published: dict, entry: PackEntry, entries: list[PackEntry],
              http_get) -> tuple[dict | None, str]:
    prev = published.get("previous")
    if not prev:
        return None, "first edition"
    match = next((e for e in entries if e.id == entry.id and e.cycle == prev.get("cycle")
                  and e.sha256 == prev.get("sha256")), None)
    if match is None or not match.report_url:
        return None, f"{prev.get('cycle')} is no longer in the manifest"
    return _report_for(match, http_get), f"{match.cycle} record"


def record_commit(published: dict) -> str | None:
    """The makerplane-data commit whose checks wrote this record."""
    return ((published.get("retro") or {}).get("commit")
            or (published.get("built") or {}).get("commit") or None)


class Pinned:
    """Detached worktrees of ``repo`` at the commits that wrote the records,
    one per commit, removed by :meth:`close`."""

    def __init__(self, repo: str | Path = "."):
        self.repo = Path(repo)
        self.dir = Path(tempfile.mkdtemp(prefix="report-audit-code-"))
        self._roots: dict[str, Path | None] = {}

    def root(self, sha: str) -> Path | None:
        if sha not in self._roots:
            dest = self.dir / sha[:12]
            r = subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "--detach",
                                str(dest), f"{sha}^{{commit}}"], capture_output=True, text=True)
            self._roots[sha] = dest if r.returncode == 0 else None
        return self._roots[sha]

    def close(self) -> None:
        for root in self._roots.values():
            if root is not None:
                subprocess.run(["git", "-C", str(self.repo), "worktree", "remove", "--force",
                                str(root)], capture_output=True)
        shutil.rmtree(self.dir, ignore_errors=True)


# Runs inside the pinned worktree, against that commit's packtools.report:
# only build_report and compare, which every record-writing commit has.
_PINNED_DRIVER = """
import inspect, json, sys
from packtools import report as r
a = json.loads(sys.argv[1])
pub = json.load(open(a["published"], encoding="utf-8"))
prev = json.load(open(a["previous"], encoding="utf-8")) if a["previous"] else None
mark = getattr(r, "ORIGIN_PASSED", None)
given = bool(mark) and any(c["id"] == "PACK-003" and mark in str(c.get("measured"))
                           for c in pub.get("checks") or [])
kw = dict(previous=prev, pyefis_src=a["pyefis_src"], probe=a["probe"],
          origin=pub.get("origin") if given else None)
ok = inspect.signature(r.build_report).parameters
rows, problems = r.compare(pub, r.build_report(a["pack"], **{k: v for k, v in kw.items() if k in ok}))
with open(a["out"], "w", encoding="utf-8") as f:
    json.dump({"rows": [vars(x) for x in rows], "problems": problems}, f)
"""


def recheck_pinned(root: Path, pack: Path, published: dict, previous: dict | None, *,
                   pyefis_src=None, probe: bool = True,
                   timeout: int = 3600) -> tuple[list[report.Comparison], list[str]]:
    """:func:`report.recheck`, run by the checks in the worktree ``root``."""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "published.json").write_text(json.dumps(published), encoding="utf-8")
        if previous is not None:
            (t / "previous.json").write_text(json.dumps(previous), encoding="utf-8")
        args = {"pack": str(Path(pack).resolve()), "published": str(t / "published.json"),
                "previous": str(t / "previous.json") if previous is not None else None,
                "pyefis_src": str(pyefis_src) if pyefis_src else None, "probe": probe,
                "out": str(t / "out.json")}
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(root), env.get("PYTHONPATH", "")) if p)
        proc = subprocess.run([sys.executable, "-c", _PINNED_DRIVER, json.dumps(args)],
                              cwd=root, env=env, capture_output=True, text=True,
                              timeout=timeout)
        if proc.returncode != 0 or not (t / "out.json").is_file():
            err = (proc.stderr.strip().splitlines() or ["no output"])[-1]
            raise RuntimeError(f"pinned checks at {root.name} exited {proc.returncode}: {err}")
        out = json.loads((t / "out.json").read_text(encoding="utf-8"))
    names = {f for f in inspect.signature(report.Comparison).parameters}
    return ([report.Comparison(**{k: v for k, v in row.items() if k in names})
             for row in out["rows"]], out["problems"])


def audit_entry(entry: PackEntry, entries: list[PackEntry], cache: Path, *,
                http_get=fetch.http_get, download=fetch.download, keep: bool = False,
                pinned: Pinned | None = None, log=print, **kw) -> Result:
    """Re-run one pack's checks against its published record, with the
    checks of the commit that wrote it when ``pinned`` is given. ``kw`` goes
    to :func:`report.build_report` (pyefis_src, probe)."""
    res = Result(entry)
    pack = None
    try:
        published = _report_for(entry, http_get)
        previous, res.previous = _previous(published, entry, entries, http_get)
        pack = fetch_pack.fetch_verified_pack(entry, cache, download=download, log=log)
        sha = record_commit(published) if pinned is not None else None
        root = pinned.root(sha) if sha else None
        if root is not None:
            res.checks_from = sha[:12]
            rows, problems = recheck_pinned(root, pack, published, previous, **kw)
        else:
            res.checks_from = ("current code" if pinned is None else
                               f"current code ({sha[:12]} not in this clone)" if sha else
                               "current code (record names no commit)")
            rows, problems = report.recheck(pack, published, previous=previous, **kw)
    except Exception as e:      # one bad pack must not hide the rest
        res.error = f"{type(e).__name__}: {e}"
        return res
    finally:
        if pack is not None and not keep:
            pack.unlink(missing_ok=True)
    for p in problems:
        name, _, rest = p.partition(": ")
        pub, _, here = rest.partition(", here ")
        res.mismatches.append(Mismatch(name, pub.removeprefix("published "), here))
    for r in rows:
        if r.outcome == "reproduced":
            res.reproduced += 1
        elif r.outcome == "MISMATCH":
            res.mismatches.append(Mismatch(r.id, r.published, r.here))
        elif r.outcome == "not reproducible here":
            res.not_here.append(r.id)
    return res


def run(manifest_bytes: bytes, sig_text: str, pub_text: str, cache: str | Path, *,
        max_bytes: int = MAX_BYTES, only: list[str] | None = None,
        http_get=fetch.http_get, download=fetch.download, keep: bool = False,
        pinned: Pinned | None = None, log=print, **kw) -> Audit:
    """Verify the manifest signature, then audit every entry it lists."""
    signing.verify(manifest_bytes, sig_text, pub_text)
    entries = Manifest.from_bytes(manifest_bytes, lenient=True).packs
    out = Audit()
    for e in sorted(entries, key=lambda e: (e.id, e.cycle)):
        if only and e.id not in only:
            continue
        why = skip_reason(e, max_bytes)
        if why:
            out.skipped.append((e, why))
            continue
        log(f"== {e.id} {e.cycle}")
        r = audit_entry(e, entries, Path(cache), http_get=http_get, download=download,
                        keep=keep, pinned=pinned, log=log, **kw)
        for m in r.mismatches:
            log(f"MISMATCH {e.id} {e.cycle} {m.check}: published {m.published}; here {m.here}")
        if r.error:
            log(f"ERROR {e.id} {e.cycle}: {r.error}")
        log(f"{r.reproduced} reproduced, {len(r.mismatches)} mismatched, "
            f"{len(r.not_here)} not reproducible here ({r.previous}; "
            f"checks from {r.checks_from or '-'})")
        out.covered.append(r)
    return out


def _cell(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def summary_markdown(a: Audit) -> str:
    """The job summary: mismatches first, then covered and skipped packs."""
    lines = ["## Published pack reports, re-checked", ""]
    if a.failed:
        lines += [f"**{len(a.failed)} pack(s) did not reproduce their published record.**", "",
                  "| Pack | Cycle | Check | Published | Here |", "|---|---|---|---|---|"]
        for r in a.failed:
            for m in r.mismatches:
                lines.append(f"| {r.entry.id} | {r.entry.cycle} | {_cell(m.check)} | "
                             f"{_cell(m.published)} | {_cell(m.here)} |")
            if r.error:
                lines.append(f"| {r.entry.id} | {r.entry.cycle} | (audit error) | | "
                             f"{_cell(r.error)} |")
        lines.append("")
    else:
        lines += ["Every covered pack reproduced its published record.", ""]
    lines += [f"### Covered ({len(a.covered)})", "",
              "| Pack | Cycle | Checks from | Reproduced | Mismatched | Not reproducible here "
              "| Previous |", "|---|---|---|---|---|---|---|"]
    for r in a.covered:
        lines.append(f"| {r.entry.id} | {r.entry.cycle} | {_cell(r.checks_from or '-')} | "
                     f"{r.reproduced} | "
                     f"{len(r.mismatches) + bool(r.error)} | "
                     f"{', '.join(r.not_here) or '-'} | {_cell(r.previous or '-')} |")
    lines += ["", f"### Skipped ({len(a.skipped)})", "", "| Pack | Cycle | Reason |",
              "|---|---|---|"]
    for e, why in a.skipped:
        lines.append(f"| {e.id} | {e.cycle} | {_cell(why)} |")
    return "\n".join(lines) + "\n"


def annotations(a: Audit) -> list[str]:
    """GitHub ``::error::`` lines, one per mismatch or audit error."""
    out = []
    for r in a.failed:
        for m in r.mismatches:
            out.append(f"::error title={r.entry.id} {r.entry.cycle} {m.check}::published "
                       f"{m.published}; here {m.here}")
        if r.error:
            out.append(f"::error title={r.entry.id} {r.entry.cycle}::{r.error}")
    return out


def write_summary(a: Audit, path: str | None = None) -> None:
    path = path or os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(summary_markdown(a))
