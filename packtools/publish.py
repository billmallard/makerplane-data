# SPDX-License-Identifier: Apache-2.0
"""Publish packs to an object store and re-sign the manifest.

Shared by every build path (cyclical navdata, terrain, water, roads, plates,
one-off build-pack --upload): gate each pack (``packtools.gate``: its
pack-report/1 record is built and judged before anything is signed), upload
the records and pack files, upsert their entries into the existing manifest
(so other data types are preserved), and re-sign. :func:`sign_and_put` is
the single place that writes the manifest+signature pair; every write,
retract and backfill included, goes through it.

MANIFEST1: every writer is a read-modify-write of one object, and writers
overlap (the nightly cyclical run fires hours late; a terrain publish holds
its read through a multi-GB upload). :func:`commit` makes the write a
compare-and-set: the manifest is put only if it is still the version that
was read (``If-Match`` on its ETag, ``If-None-Match: *`` for the first
one). A writer that lost the race re-reads, re-applies its edit to what is
live now, re-signs and retries, so neither side's entries are dropped.

PUBKIND1: a pack whose kind is not in ``packmeta.KINDS`` on ``main`` is
refused before anything is signed (:func:`check_kinds_on_main`). The
updater a device runs ships from ``main``; a kind it does not know never
reaches the device, and before AER-1935 it lost the device every pack.
Test builds under ``test-fixtures/`` never come through here.

STAMP1: a write is never stamped at or before the manifest it replaces
(:func:`later_stamp`). A device refuses a manifest older than the one it
cached (CERT3), and writers stamp differently: a charts publish uses the
real time, a retract or the nightly run uses midnight. A same-day retract
after a charts publish was refused by every device that had seen the
publish (AER-9177).
"""

from __future__ import annotations

import ast
import datetime as _dt
import json
import random
import subprocess
import time
from pathlib import Path

from . import gate as _gate
from . import schemasite as _schema
from .manifest import Manifest, PackEntry, validate
from .upload import PreconditionFailed

MANIFEST_KEY = _gate.MANIFEST_KEY
SIG_KEY = _gate.SIG_KEY


class KindNotOnMain(_gate.GateError):
    """A pack's kind is not in ``packmeta.KINDS`` on ``main``, or ``main``
    could not be read to tell. Nothing was signed or written. A
    ``GateError``, so every publish caller already reports it as a refusal."""


#: The branch the device updater ships from, and the file that names its kinds.
MAIN_BRANCH = "main"
PACKMETA_PATH = "packtools/packmeta.py"


def kinds_in_source(src: str) -> frozenset[str]:
    """The kind names in a ``packmeta.py`` source: the first argument of
    every ``Kind(...)`` in the ``KIND_RECORDS`` assignment. Parsed, not run:
    it is another commit's code."""
    for node in ast.walk(ast.parse(src)):
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, ast.AnnAssign) else [])
        if not any(isinstance(t, ast.Name) and t.id == "KIND_RECORDS" for t in targets):
            continue
        names = {c.args[0].value for c in ast.walk(node.value)
                 if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                 and c.func.id == "Kind" and c.args and isinstance(c.args[0], ast.Constant)
                 and isinstance(c.args[0].value, str)}
        if names:
            return frozenset(names)
    raise KindNotOnMain(f"no Kind(...) records in KIND_RECORDS in {PACKMETA_PATH}")


def read_main_kinds(root: str | Path | None = None, *, log=print) -> tuple[str, frozenset[str]]:
    """``(sha, kinds)``: the commit ``origin/main`` is at and the kinds its
    ``packmeta.py`` records. Fetches ``main`` first (one commit deep in a
    shallow clone, as CI and the terrain container check out). A failed
    fetch falls back to the ``origin/main`` already here, which can only be
    older and so know fewer kinds; no ``origin/main`` at all refuses."""
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    ref = f"origin/{MAIN_BRANCH}"

    def git(*a):
        return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True)

    shallow = git("rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    fetch = git("fetch", "--quiet", "--no-tags", *(["--depth=1"] if shallow else []), "origin",
                f"+refs/heads/{MAIN_BRANCH}:refs/remotes/{ref}")
    if fetch.returncode:
        log(f"kinds on main: fetching {ref} failed ({fetch.stderr.strip() or fetch.returncode}); "
            f"using the {ref} already in {root}")
    sha = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if sha.returncode:
        raise KindNotOnMain(f"cannot read {ref} in {root} to check pack kinds against it "
                            "(not a git checkout, or no origin); nothing signed")
    sha = sha.stdout.strip()
    src = git("show", f"{sha}:{PACKMETA_PATH}")
    if src.returncode:
        raise KindNotOnMain(f"cannot read {PACKMETA_PATH} at {ref} {sha}: "
                            f"{src.stderr.strip()}; nothing signed")
    return sha, kinds_in_source(src.stdout)


#: What :func:`check_kinds_on_main` asks. tests/conftest.py replaces it, so
#: a test does not depend on this checkout's ``origin/main``.
main_kinds = read_main_kinds


def check_kinds_on_main(entries, *, log=print) -> None:
    """Refuse (:class:`KindNotOnMain`) unless every entry's kind is in
    ``packmeta.KINDS`` on ``main``. Names the kind and the ``main`` commit."""
    kinds = sorted({e.kind for e in entries})
    if not kinds:
        return
    sha, on_main = main_kinds()
    missing = [k for k in kinds if k not in on_main]
    if missing:
        raise KindNotOnMain(
            f"pack kind {', '.join(missing)} is not in packmeta.KINDS on {MAIN_BRANCH} "
            f"({sha}): the device updater does not know it yet. Merge it to dev, promote "
            f"it to {MAIN_BRANCH}, then publish (CLAUDE.md, AER-1935); nothing signed")
    log(f"kinds on {MAIN_BRANCH} ({sha[:12]}): {', '.join(kinds)} known")


_STAMP = "%Y-%m-%dT%H:%M:%SZ"


def later_stamp(generated: str, previous: str | None) -> str:
    """``generated``, or one second past ``previous`` when that is not
    earlier (STAMP1). A ``previous`` that is not a full UTC stamp is no
    baseline and lifts nothing; the device does not compare it either."""
    try:
        prev = _dt.datetime.strptime(previous or "", _STAMP)
        new = _dt.datetime.strptime(generated, _STAMP)
    except ValueError:
        return generated
    return generated if new > prev else (prev + _dt.timedelta(seconds=1)).strftime(_STAMP)


class ManifestConflict(RuntimeError):
    """The manifest kept changing under this write (every retry lost the
    race), or another writer changed an entry this write had decided on.
    Nothing was written; the run must go red, not guess."""


def sign_and_put(store, secret, m: Manifest, *, previous: dict, sign, comment: str,
                 etag: str | None, retro: dict | None = None) -> bytes:
    """Validate, sign and upload ``m``. ``previous`` is the signed manifest
    object this write replaces (``{"packs": []}`` if none): every entry new
    relative to it must carry a pack report, and no entry it bound to a
    report may change that binding (``manifest.validate``). An entry it
    listed with no binding may gain one only for a ``retro`` record in
    ``retro`` (``{(id, cycle): raw bytes}``, TV4). Returns the signed bytes.

    ``etag`` is the version ``previous`` was read at (``None``: there was no
    manifest). The manifest is put only if that is still the live version,
    else :class:`packtools.upload.PreconditionFailed` and nothing is written.
    Use :func:`commit`, which retries; this is its single write.

    An entry new relative to ``previous`` whose kind ``main`` does not know
    is refused (:func:`check_kinds_on_main`); one already listed is not, so
    a retract or backfill still runs.

    ``m.generated`` is lifted past the stamp of ``previous`` if it is not
    later (:func:`later_stamp`), so no device takes the write for a rollback."""
    m.generated = later_stamp(m.generated, previous.get("generated"))
    listed = {(p.get("id"), p.get("cycle")) for p in previous.get("packs", [])}
    check_kinds_on_main([p for p in m.packs if (p.id, p.cycle) not in listed],
                        log=lambda _msg: None)
    validate(m.to_obj(), previous=previous, retro=retro)
    raw = m.to_bytes()
    sig = sign(raw, secret, trusted_comment=comment)
    cond = {"if_match": etag} if etag is not None else {"if_none_match": "*"}
    store.put_bytes(MANIFEST_KEY, raw, content_type="application/json", **cond)
    # The signature follows its manifest. A reader between the two puts sees
    # the new manifest with the old signature, which fails verification
    # (closed): a device keeps its cached manifest, a writer re-reads.
    store.put_bytes(SIG_KEY, sig.encode("ascii"), content_type="text/plain")
    return raw


#: Attempts :func:`commit` makes before :class:`ManifestConflict`, and the
#: first backoff (doubled per attempt, jittered).
ATTEMPTS = 6
BACKOFF_S = 2.0


#: Reads :func:`read_live` makes in all, however busy the manifest is.
READ_CAP = 30


def read_live(store, secret, *, attempts: int = 3, sleep=time.sleep):
    """``(manifest | None, raw object, etag)`` of the signed live manifest.

    A read that lands between another writer's manifest put and its
    signature put does not verify; that is transient, so it is re-read.
    The :class:`packtools.gate.GateError` stands after ``attempts``
    failures in a row at one manifest version: a signature that stays bad
    is not transient. A failure at a version the last failure did not see
    is another writer mid-put, which is progress, and starts the count
    again (capped at :data:`READ_CAP` reads); counting it let a reader
    racing a run of writers give up while every one of them succeeded."""
    tries, seen = 0, None
    for _ in range(READ_CAP):
        try:
            return _gate.load_signed_etag(store, secret)
        except _gate.GateError:
            etag = store.get_bytes_etag(MANIFEST_KEY)[1] if hasattr(store, "get_bytes_etag") else None
            tries = tries + 1 if etag == seen else 1
            seen = etag
            if tries == attempts:
                raise
            sleep(BACKOFF_S * tries)
    raise _gate.GateError(f"{MANIFEST_KEY} did not verify in {READ_CAP} reads")


def commit(store, secret, edit, *, sign, comment, retro: dict | None = None,
           state=None, attempts: int = ATTEMPTS, sleep=time.sleep, log=print):
    """The one read-modify-write of the live manifest (MANIFEST1).

    ``edit(live, previous)`` gets the signed live manifest (``None`` if
    there is none) and its raw object, and returns the :class:`Manifest` to
    write, or ``None`` to write nothing. It is called again on every retry
    with what is live *then*, so it must derive its result from its
    arguments, never from a manifest it read earlier. It may raise
    :class:`ManifestConflict` when the live manifest moved in a way that
    voids a decision made before the edit (a gate verdict, say).

    ``state`` is an already-read ``read_live`` triple to use for the first
    attempt (the caller decided things from it). ``comment`` is the trusted
    comment, or a callable taking the edited manifest. Returns the signed
    bytes, or ``None`` if ``edit`` wrote nothing."""
    for attempt in range(1, attempts + 1):
        live, previous, etag = state if state is not None else read_live(store, secret, sleep=sleep)
        state = None
        m = edit(live, previous)
        if m is None:
            return None
        try:
            return sign_and_put(store, secret, m, previous=previous, sign=sign,
                                comment=comment(m) if callable(comment) else comment,
                                etag=etag, retro=retro)
        except PreconditionFailed as e:
            if attempt == attempts:
                raise ManifestConflict(
                    f"{MANIFEST_KEY} changed under every one of {attempts} attempts "
                    f"to write it ({e}); nothing written") from None
            wait = BACKOFF_S * 2 ** (attempt - 1) * (0.5 + random.random())
            log(f"manifest: another writer published first ({e}); re-reading and "
                f"re-applying (attempt {attempt + 1}/{attempts}, in {wait:.1f} s)")
            sleep(wait)


def changed_ids(before: Manifest | None, after: Manifest | None, ids) -> list[str]:
    """The ``ids`` whose entries differ between two live manifests: another
    writer touched the same pack, so any decision taken from ``before``
    about it (first edition, previous edition) no longer holds."""
    def view(m):
        out = {}
        for p in (m.packs if m else []):
            out.setdefault(p.id, set()).add(json.dumps(p.as_dict(), sort_keys=True))
        return out
    a, b = view(before), view(after)
    return sorted(i for i in set(ids) if a.get(i) != b.get(i))


def _load(store, secret) -> tuple[Manifest | None, dict]:
    """The live manifest for an edit. A signing key verifies it first; a
    read-only dry run (no key) parses it unverified, since it writes nothing."""
    if secret is not None:
        return _gate.load_signed(store, secret)
    raw = store.get_bytes(MANIFEST_KEY)
    return (Manifest.from_bytes(raw), json.loads(raw)) if raw else (None, {"packs": []})


def publish(store, secret, pairs: list[tuple[PackEntry, str | Path]], *,
            generated: str, sign, comment: str | None = None, log=print,
            gate: "_gate.Options | None" = None) -> Manifest:
    """Gate, upload and re-sign.

    ``pairs`` is a list of (PackEntry, local pack path). ``sign`` is
    ``packtools.signing.sign``. Loads the signed live manifest so the new
    entries are *added* alongside whatever is already published. ``gate``
    carries the person-supplied build notes, origin and sources.

    All or nothing: every pack is reported on first. If the gate refuses
    any of them, their ``rejected`` records are uploaded and
    :class:`packtools.gate.GateRefused` is raised before any pack, accepted
    record or manifest is written. Before all of that, a kind ``main``
    does not know refuses the lot (:class:`KindNotOnMain`)."""
    check_kinds_on_main([entry for entry, _ in pairs], log=log)
    opts = gate or _gate.Options()
    state = read_live(store, secret)
    live = state[0]
    gated = [_gate.gate_one(store, live, entry, path, opts=opts, log=log)
             for entry, path in pairs]
    refused = [g for g in gated if not g.accepted]
    if refused:
        raise _gate.GateRefused(refused)
    for g in gated:
        path = Path(g.path)
        ctype = "application/json" if path.suffix == ".sqlite" else "application/octet-stream"
        _gate.put_record(store, g)
        store.put_file(f"packs/{path.name}", path, content_type=ctype)
    ids = [g.entry.id for g in gated]
    out: list[Manifest] = []

    def edit(now, previous):
        # The gate judged each pack against ``live``. Another writer may add
        # other packs meanwhile (kept: they are in ``now``), but one that
        # changed these same ids voids the verdict, so stop rather than guess.
        moved = changed_ids(live, now, ids)
        if moved:
            raise ManifestConflict(
                f"another writer changed {', '.join(moved)} in {MANIFEST_KEY} after this "
                "publish gated it; nothing written, re-run the publish")
        m = Manifest.from_obj(previous) if now is not None else Manifest.new(generated)
        m.generated = generated
        for g in gated:
            m.upsert(g.entry)
        out[:] = [m]
        return m

    commit(store, secret, edit, sign=sign, comment=comment or f"published {generated}",
           state=state, log=log)
    m = out[0]
    log(f"manifest: {len(m.packs)} pack(s), +{len(pairs)} new, records bound, signed + uploaded")
    # Only once the manifest naming them is signed: the pack format pages
    # (schema/<kind>.json, SCH1) describe published packs, never refused ones.
    _schema.put_captures(store, [(g.path, g.record) for g in gated], log=log)
    return m


def retract(store, secret, pack_id: str, cycle: str, *,
            generated: str, sign, comment: str | None = None, log=print) -> Manifest:
    """Drop one (id, cycle) entry from the live manifest and re-sign.

    For undoing a bad publish -- e.g. a states-limited test build uploaded
    under the production pack id. ``Manifest.select`` no longer lets a
    hyphen-suffixed test cycle outrank the canonical edition it stood in for
    (AER-1109), but the bad entry is still wrong data to leave listed under
    the production id, so still retract it. Does not touch the pack object
    itself, only its manifest listing.
    """
    out: list[Manifest] = []

    def edit(live, previous):
        if live is None:
            raise RuntimeError("no manifest to modify")
        if not live.remove(pack_id, cycle):
            raise RuntimeError(f"no entry {pack_id}/{cycle} in manifest")
        live.generated = generated
        out[:] = [live]
        return live

    commit(store, secret, edit, sign=sign, log=log,
           comment=comment or f"retracted {pack_id}/{cycle} at {generated}")
    m = out[0]
    log(f"manifest: retracted {pack_id}/{cycle}, {len(m.packs)} pack(s) remain, signed + uploaded")
    return m


def backfill_installed_bytes(store, secret, *, generated: str, sign, dry_run: bool = False,
                             log=print, open_pack=None) -> list[tuple[str, str, int]]:
    """Set ``installed_bytes`` on live manifest entries published without it
    (PACKSIZE1, AER-9388), and re-sign.

    A tile pack's value is read from its zip directory over HTTP ``Range``
    (:func:`packtools.manifest.installed_size`), a few hundred KB per pack,
    never a download; any other pack's is its ``bytes``. ``open_pack(entry)``
    returns a seekable file for a tile pack (tests inject one). The
    directory read is not checked against the entry's sha256: the value is a
    size for a free-space check, and the pack itself is still verified
    before it installs. A tile pack that is not a zip is left without one
    and reported. A set value is never overwritten, and pack objects
    are never touched. Returns the (id, cycle, installed_bytes) fills;
    writes nothing if ``dry_run`` or if there is nothing to fill."""
    from .manifest import installed_size
    from .packmeta import kind_record
    if open_pack is None:
        import io
        from .schemasite import HTTPRangeFile

        def open_pack(e):
            return io.BufferedReader(HTTPRangeFile(e.url, e.bytes), buffer_size=1 << 16)
    measured: dict[tuple, int | None] = {}      # reused across commit() retries
    filled: list = []

    def measure(p) -> int:
        key = (p.id, p.cycle, p.sha256)
        if key not in measured:
            if kind_record(p.kind).tiles:
                with open_pack(p) as f:
                    measured[key] = installed_size(f, p.kind)
            else:
                measured[key] = p.bytes
        return measured[key]

    def edit(live, previous):
        if live is None:
            raise RuntimeError("no manifest to modify")
        filled.clear()
        for p in live.packs:
            if p.installed_bytes is not None:
                continue
            size = measure(p)
            if size is None:
                log(f"UNREADABLE {p.id}/{p.cycle}: not a zip -- left without one")
                continue
            p.installed_bytes = size
            filled.append((p.id, p.cycle, size))
            log(f"fill {p.id}/{p.cycle}: bytes {p.bytes:,} installed_bytes "
                f"{p.installed_bytes:,}")
        if dry_run or not filled:
            log(f"manifest: {len(filled)} installed size(s) to fill; "
                f"{'dry-run, ' if dry_run else ''}nothing written")
            return None
        live.generated = generated
        return live

    if secret is None:  # a read-only dry run: no key, nothing written
        live, previous = _load(store, secret)
        edit(live, previous)
        return filled
    if commit(store, secret, edit, sign=sign, log=log,
              comment=lambda m: f"backfilled {len(filled)} installed size(s) at {generated}") is not None:
        log(f"manifest: filled {len(filled)} installed size(s), signed + uploaded")
    return filled


def backfill_licenses(store, secret, *, generated: str, sign, dry_run: bool = False,
                      log=print) -> list[tuple[str, str, str, str]]:
    """Fill a blank ``license``/``license_url`` on live manifest entries from
    the upstream their ``attribution`` names, and re-sign.

    Only blank licenses are touched -- a non-blank one is never overwritten --
    and pack objects are never touched, only their manifest listing (so every
    sha256 still matches). An entry whose attribution matches no known upstream
    is left blank and reported. Returns the (id, cycle, license, license_url)
    fills; writes nothing if ``dry_run`` or if there is nothing to fill.
    """
    from .sources import license_for_attribution
    filled: list = []

    def edit(live, previous):
        if live is None:
            raise RuntimeError("no manifest to modify")
        filled.clear()
        for p in live.packs:
            if p.license:
                continue
            hit = license_for_attribution(p.attribution)
            if hit is None:
                log(f"UNMATCHED {p.id}/{p.cycle}: attribution {p.attribution!r} -- left blank")
                continue
            p.license, p.license_url = hit
            filled.append((p.id, p.cycle, p.license, p.license_url))
            log(f"fill {p.id}/{p.cycle}: {p.license} {p.license_url}".rstrip())
        if dry_run or not filled:
            log(f"manifest: {len(filled)} license(s) to fill; "
                f"{'dry-run, ' if dry_run else ''}nothing written")
            return None
        live.generated = generated
        return live

    if secret is None:  # a read-only dry run: no key, nothing written
        live, previous = _load(store, secret)
        edit(live, previous)
        return filled
    if commit(store, secret, edit, sign=sign, log=log,
              comment=lambda m: f"backfilled {len(filled)} license(s) at {generated}") is not None:
        log(f"manifest: filled {len(filled)} license(s), signed + uploaded")
    return filled
