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
"""

from __future__ import annotations

import hashlib
import json
import os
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


def audit_entry(entry: PackEntry, entries: list[PackEntry], cache: Path, *,
                http_get=fetch.http_get, download=fetch.download, keep: bool = False,
                log=print, **kw) -> Result:
    """Re-run one pack's checks against its published record. ``kw`` goes
    to :func:`report.build_report` (pyefis_src, probe, ...)."""
    res = Result(entry)
    pack = None
    try:
        published = _report_for(entry, http_get)
        previous, res.previous = _previous(published, entry, entries, http_get)
        pack = fetch_pack.fetch_verified_pack(entry, cache, download=download, log=log)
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
        log=print, **kw) -> Audit:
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
                        keep=keep, log=log, **kw)
        for m in r.mismatches:
            log(f"MISMATCH {e.id} {e.cycle} {m.check}: published {m.published}; here {m.here}")
        if r.error:
            log(f"ERROR {e.id} {e.cycle}: {r.error}")
        log(f"{r.reproduced} reproduced, {len(r.mismatches)} mismatched, "
            f"{len(r.not_here)} not reproducible here ({r.previous})")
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
              "| Pack | Cycle | Reproduced | Mismatched | Not reproducible here | Previous |",
              "|---|---|---|---|---|---|"]
    for r in a.covered:
        lines.append(f"| {r.entry.id} | {r.entry.cycle} | {r.reproduced} | "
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
