# SPDX-License-Identifier: Apache-2.0
"""packtool — Phase A command line.

Three subcommands prove the contract end to end:

    packtool genkey --out keys/                 # one-time, throwaway for now
    packtool build-pack SOURCE --id ... --kind ...   # source -> signed catalog
    packtool verify manifest.json --pub keys/minisign.pub

The full daily pipeline (fetch upstream -> build with pyEfis tools ->
upload to R2) is Phase B; this CLI takes an already-built sqlite/zip and
turns it into a signed, manifest-registered pack so the format and the
trust chain can be exercised today.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import cycles, packmeta, signing
from .manifest import Manifest, PackEntry
from .packmeta import PackMeta, KINDS, read as read_packmeta
from .regions import load_regions, manifest_regions_block

_DEFAULT_URL_BASE = "https://navdata.aerocommons.org/packs"


def _utc_stamp(date: _dt.date) -> str:
    # 'generated' is injected from --date so builds are reproducible.
    return f"{date.isoformat()}T00:00:00Z"


def _edit_stamp(args) -> str:
    """'generated' for an edit of the live manifest: the real UTC time, or
    midnight of ``--date``. Either way ``publish.sign_and_put`` lifts it
    past the live stamp (STAMP1, AER-9177)."""
    if args.date:
        return _utc_stamp(_dt.date.fromisoformat(args.date))
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cmd_genkey(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sk, pub = signing.generate_keypair(args.comment)
    (out / "minisign.pub").write_text(pub, encoding="ascii")
    sec_path = out / "minisign.sec"
    sec_path.write_text(sk.to_b64() + "\n", encoding="ascii")
    print(f"public key  -> {out / 'minisign.pub'}  (commit this)")
    print(f"secret key  -> {sec_path}  (gitignored; for CI use the base64 as MINISIGN_SECRET_KEY)")
    print(f"key id      -> {sk.key_id.hex()}")
    return 0


def _load_secret(args) -> signing.SecretKey:
    if os.environ.get("MINISIGN_SECRET_KEY"):
        return signing.SecretKey.from_b64(os.environ["MINISIGN_SECRET_KEY"])
    if args.sec:
        return signing.SecretKey.from_b64(Path(args.sec).read_text().strip())
    raise SystemExit("no secret key: set MINISIGN_SECRET_KEY or pass --sec PATH")


def _gate_options(args, record_dir: Path):
    """The publish gate's inputs from the command line. Build notes come
    only from ``--note`` / ``--notes-file``, never from a default."""
    import json
    from . import gate
    notes = gate.read_notes_file(getattr(args, "notes_file", None))
    notes.update(_kv_list(getattr(args, "note", None), "--note"))
    sources = []
    if getattr(args, "sources", None):
        sources = json.loads(Path(args.sources).read_text(encoding="utf-8"))
    built = {}
    if getattr(args, "built_runner", None) or getattr(args, "built_at", None) \
            or getattr(args, "builder_ref", None):
        built = {"at": getattr(args, "built_at", None),
                 "runner": getattr(args, "built_runner", None),
                 "builder_refs": _kv_list(getattr(args, "builder_ref", None), "--builder-ref")}
    return gate.Options(notes=notes, origin=getattr(args, "origin", None), sources=sources,
                        pyefis_src=getattr(args, "pyefis_src", None), record_dir=record_dir,
                        built=built)


def _require_device_reader(args) -> None:
    """Fail before a long build rather than after it: ACC-001 is blocking,
    so a publish with no reader checkout to probe with is refused anyway."""
    from .report import FIXGW_READER_KINDS, resolve_fixgw_src, resolve_pyefis_src
    if getattr(args, "kind", None) in FIXGW_READER_KINDS:
        if resolve_fixgw_src() is None:
            raise SystemExit(f"publish gate: no fix-gateway checkout for device acceptance "
                             f"of a {args.kind} pack (ACC-001, blocking). Set FIXGW_SRC_DIR "
                             "to a fix-gateway src/ that has fixgw/raim/pack.py.")
        return
    if resolve_pyefis_src(getattr(args, "pyefis_src", None)) is None:
        raise SystemExit("publish gate: no pyEfis checkout for device acceptance (ACC-001, "
                         "blocking). Pass --pyefis-src or set PYEFIS_SRC_DIR / PYEFIS_TOOLS_DIR.")


def _publish_refused(e) -> int:
    from .gate import GateRefused
    print(f"PUBLISH REFUSED: {e}", file=sys.stderr)
    if isinstance(e, GateRefused):
        for g in e.refused:
            print(f"  rejected record: {g.key}", file=sys.stderr)
    return 1


def cmd_build_pack(args) -> int:
    date = _dt.date.fromisoformat(args.date) if args.date else _dt.date.today()
    src = Path(args.source)
    if not src.exists():
        raise SystemExit(f"source not found: {src}")

    if args.kind == "magmodel" and args.upload:
        # The publish gate has no magmodel content check or device probe yet
        # (MAGVAR2a, AER-7892). gnss has both since RAIM1b (AER-8765).
        raise SystemExit(f"build-pack --upload: the publish gate has no {args.kind} checks "
                         f"yet; a {args.kind} pack can be built and signed locally, not "
                         "published")

    # Resolve the cycle + currency window. An explicit --cycle is enough
    # (non-cyclical kinds like water/terrain/highways have no effective/expires);
    # otherwise auto-compute from the kind's cadence.
    if args.cycle:
        cycle = args.cycle
        effective = args.effective
        expires = args.expires
    elif args.kind == "magmodel":
        # Current for the model's whole life: the cycle is the model's name,
        # effective at its epoch, expiring at valid_until (docs/magmodel.md).
        from . import magmodel
        try:
            cycle, effective, expires = magmodel.currency(json.loads(src.read_text("utf-8")))
        except (ValueError, KeyError, TypeError) as e:
            raise SystemExit(f"build-pack: {src} is not an mp-magmodel/1 document: {e!r}")
    else:
        cadence = packmeta.kind_record(args.kind).cadence
        if cadence is None:
            raise SystemExit(f"kind {args.kind!r} is non-cyclical; pass --cycle explicitly")
        cur, _nxt = cycles.current_and_next(cadence, today=date)
        cycle = cur.cycle
        effective = cur.effective.isoformat()
        expires = cur.expires.isoformat()

    if args.kind == "gnss":
        from . import gnss
        args.attribution = args.attribution or gnss.ATTRIBUTION
        args.license = args.license or gnss.LICENSE
        args.license_url = args.license_url or gnss.LICENSE_URL
    elif args.kind == "magmodel":
        from . import magmodel
        args.attribution = args.attribution or magmodel.ATTRIBUTION
        args.license = args.license or magmodel.LICENSE
        args.license_url = args.license_url or magmodel.LICENSE_URL

    # The pyEfis commit the source was built from goes into pack_meta as well
    # as the test record (CERT5a): the pack names its builder on its own.
    pyefis_sha = _kv_list(args.builder_ref, "--builder-ref").get("pyEfis")
    if pyefis_sha is not None and not re.fullmatch(r"[0-9a-f]{40}", pyefis_sha):
        raise SystemExit(f"--builder-ref pyEfis wants a full 40-hex commit sha, got {pyefis_sha!r}")
    meta = PackMeta(id=args.id, kind=args.kind, cycle=cycle,
                    effective=effective, expires=expires,
                    attribution=args.attribution,
                    license=args.license, license_url=args.license_url,
                    pyefis_commit=pyefis_sha)

    out_dir = Path(args.out)
    (out_dir / "packs").mkdir(parents=True, exist_ok=True)
    pack_path = out_dir / "packs" / f"{args.id}-{cycle}.pack"
    print(f"copying {src} -> {pack_path} ...")
    shutil.copy2(src, pack_path)

    # Embed pack_meta (sqlite table, zip member or json key), by the kind's
    # container; a source that is some other container is the wrong file.
    box = packmeta.kind_record(args.kind).container
    if packmeta.container(pack_path) != box:
        pack_path.unlink()
        raise SystemExit(f"build-pack: {src} is a {packmeta.container(src)} file, but a "
                         f"{args.kind} pack is a {box} pack")
    if box == "zip":
        packmeta.embed_zip(pack_path, meta)
    elif box == "json":
        packmeta.embed_json(pack_path, meta)
    else:
        # highways, procedures: schema_version has to speak for the
        # on-disk tables, not just PackMeta's own fields -- detect it from
        # the built pack rather than trusting the package-wide default
        # (AER-1715, AER-4446).
        detected = packmeta.detect_content_schema_version(args.kind, pack_path)
        if detected is not None:
            meta.schema_version = detected
        packmeta.embed_sqlite(pack_path, meta)
    print(f"embedded pack_meta: {read_packmeta(pack_path).as_dict()}")

    url = f"{args.url_base.rstrip('/')}/{pack_path.name}"
    entry = PackEntry.from_pack(pack_path, meta, url=url,
                                regions=args.regions or [],
                                min_pyefis=args.min_pyefis)
    print(f"sha256 {entry.sha256}  bytes {entry.bytes:,}")
    sk = _load_secret(args)

    # --upload: push to R2 and re-sign the live manifest (adds this pack
    # alongside whatever is already published). Used for water and one-offs.
    if args.upload:
        from .gate import GateError, GateRefused
        from .upload import R2Store
        from .publish import publish
        _require_device_reader(args)
        opts = _gate_options(args, out_dir / "reports")
        store = R2Store.from_env(args.bucket)
        try:
            publish(store, sk, [(entry, pack_path)], generated=_utc_stamp(date),
                    sign=signing.sign, comment=f"{args.id} {cycle}", gate=opts)
        except (GateError, GateRefused) as e:
            return _publish_refused(e)
        print(f"uploaded {pack_path.name} + its test record -> R2, manifest re-signed")
        return 0

    # Otherwise write a local signed manifest (dev / staging).
    manifest_path = out_dir / "manifest.json"
    if manifest_path.exists():
        m = Manifest.read(manifest_path)
        m.generated = _utc_stamp(date)
    else:
        m = Manifest.new(_utc_stamp(date))
    m.regions = manifest_regions_block(load_regions())
    m.upsert(entry)
    m.prune_old_cycles(keep=args.keep)
    m.write(manifest_path)
    print(f"wrote {manifest_path} ({len(m.packs)} pack(s))")
    sig = signing.sign_file(manifest_path, sk,
                            trusted_comment=f"generated {date.isoformat()}")
    print(f"signed -> {sig}")
    return 0


def cmd_remove_pack(args) -> int:
    from .upload import R2Store
    from .publish import retract
    store = R2Store.from_env(args.bucket)
    sk = _load_secret(args)
    retract(store, sk, args.id, args.cycle, generated=_edit_stamp(args), sign=signing.sign)
    return 0


def cmd_backfill_licenses(args) -> int:
    from .publish import backfill_licenses
    if args.manifest_url:
        # Read-only preview against the public manifest: no credentials needed.
        import requests

        class _ReadOnly:
            def get_bytes(self, key):
                r = requests.get(args.manifest_url, timeout=60)
                r.raise_for_status()
                return r.content
        if not args.dry_run:
            raise SystemExit("--manifest-url is read-only; pass --dry-run")
        store, sk = _ReadOnly(), None
    else:
        from .upload import R2Store
        store = R2Store.from_env(args.bucket)
        sk = None if args.dry_run else _load_secret(args)
    backfill_licenses(store, sk, generated=_edit_stamp(args), sign=signing.sign,
                      dry_run=args.dry_run)
    return 0


def cmd_backfill_installed_bytes(args) -> int:
    from .publish import backfill_installed_bytes
    if args.manifest_url:
        # Read-only preview against the public manifest: no credentials needed.
        import requests

        class _ReadOnly:
            def get_bytes(self, key):
                r = requests.get(args.manifest_url, timeout=60)
                r.raise_for_status()
                return r.content
        if not args.dry_run:
            raise SystemExit("--manifest-url is read-only; pass --dry-run")
        store, sk = _ReadOnly(), None
    else:
        from .upload import R2Store
        store = R2Store.from_env(args.bucket)
        sk = None if args.dry_run else _load_secret(args)
    backfill_installed_bytes(store, sk, generated=_edit_stamp(args), sign=signing.sign,
                             dry_run=args.dry_run)
    return 0


def cmd_retro(args) -> int:
    """Write and bind a retro record for every live edition that has none
    (TV4), one pack at a time; --dry-run writes the records locally only."""
    from . import retro, summary
    if args.from_url:
        if not args.dry_run:
            raise SystemExit("--from-url is read-only; pass --dry-run")
        store = _PublicStore(args.from_url)
    elif args.source:
        from .upload import LocalStore
        store = LocalStore(args.source)
    else:
        from .upload import R2Store
        store = R2Store.from_env(args.bucket)
    sk = None if args.dry_run and not os.environ.get("MINISIGN_SECRET_KEY") and not args.sec \
        else _load_secret(args)
    if not args.dry_run and not args.no_device:
        _require_device_reader(args)
    only = [x for x in (args.only or "").split(",") if x] or None
    results = retro.run(store, sk, scratch=Path(args.scratch), only=only,
                        out_dir=Path(args.out) if args.out else None,
                        pyefis_src=args.pyefis_src, probe=not args.no_device,
                        schema=not args.no_schema, dry_run=args.dry_run)
    md = retro.summary_markdown(results)
    print(md)
    summary.write(md)
    return 1 if any(r.outcome == "error" for r in results) else 0


class _PublicStore:
    """Read-only store over the public origin (navdata.aerocommons.org), for
    a dry run with no credentials."""

    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def get_bytes(self, key):
        import requests
        r = requests.get(f"{self.base}/{key}", timeout=120)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.content

    def get_file(self, key, dest) -> bool:
        import requests
        with requests.get(f"{self.base}/{key}", stream=True, timeout=120) as r:
            if r.status_code == 404:
                return False
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        return True


def cmd_advisories(args) -> int:
    """Validate the advisory feed and, unless --check-only, sign and upload it
    beside the manifest (BACKLOG L5, docs/advisories.md)."""
    from . import advisories
    try:
        obj = advisories.load_file(args.feed)
    except advisories.FeedError as e:
        print(f"INVALID: {e}", file=sys.stderr)
        return 2
    print(f"OK  {args.feed}: sequence {obj['sequence']}, "
          f"{len(obj['advisories'])} advisory(ies)")
    if args.check_only:
        return 0
    if args.local:
        from .upload import LocalStore
        store = LocalStore(args.local)
    else:
        from .upload import R2Store
        store = R2Store.from_env(args.bucket)
    try:
        advisories.publish(store, _load_secret(args), obj, sign=signing.sign,
                           dry_run=args.dry_run)
    except advisories.FeedError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    return 0


def cmd_deploy_site(args) -> int:
    """Upload changed files under site/ to the bucket root (AER-4098), and
    write what changed to the job summary."""
    from . import sitedeploy, summary
    from .upload import R2Store
    store = R2Store.from_env(args.bucket)
    rows = sitedeploy.deploy(store, args.root, dry_run=args.dry_run)
    md = (f"## deploy-site (dry_run={args.dry_run})\n\n"
          + summary.table(["key", "bytes", "status"], rows))
    summary.write(md)
    return 0


def cmd_report_site(args) -> int:
    """Render the report pages from the published records and upload the
    changed ones (TV5), or render a local preview with --from/--out."""
    from . import reportsite, sitedeploy, summary
    from .upload import LocalStore
    if args.source:
        src = LocalStore(args.source)
    else:
        from .upload import R2Store
        src = R2Store.from_env(args.bucket)
    raw = src.get_bytes("manifest.json")
    manifest = json.loads(raw) if raw else None
    try:
        objects = reportsite.build(reportsite.load_records(src), manifest,
                                   commit=reportsite.generator_commit())
    except reportsite.SiteError as e:
        print(f"report-site: {e}", file=sys.stderr)
        return 1
    if args.out:
        # A browsable preview: the site itself, the catalog it reads, and the pages.
        dst = LocalStore(args.out)
        for key, path, _ in sitedeploy.site_files(args.root):
            dst.put_file(key, path)
        if raw:
            dst.put_bytes("manifest.json", raw)
        for key in src.list_keys(reportsite.PREFIX):
            dst.put_bytes(key, src.get_bytes(key))
    else:
        dst = src
    rows = reportsite.publish(dst, objects, dry_run=args.dry_run)
    md = (f"## report-site (dry_run={args.dry_run})\n\n"
          + summary.table(["key", "bytes", "status"], rows))
    summary.write(md)
    return 0


def cmd_schema_site(args) -> int:
    """Render the pack format pages from the schema captures and upload the
    changed ones (SCH1), or render a local preview with --from/--out."""
    from . import community, reportsite, schemasite, sitedeploy, summary
    from .upload import LocalStore
    if args.source:
        src = LocalStore(args.source)
    else:
        from .upload import R2Store
        src = R2Store.from_env(args.bucket)
    pub = Path(args.pub).read_text(encoding="utf-8") if args.pub else None
    try:
        manifest = community.load_live_manifest(src, pub)
        if args.bootstrap and not args.dry_run:
            schemasite.bootstrap(src, manifest)
        objects = schemasite.build(schemasite.load_kinds(src), manifest,
                                   commit=reportsite.generator_commit())
    except (community.CommunityError, reportsite.SiteError) as e:
        print(f"schema-site: {e}", file=sys.stderr)
        return 1
    if args.out:
        # A browsable preview: the site itself, the catalog and the captures.
        dst = LocalStore(args.out)
        for key, path, _ in sitedeploy.site_files(args.root):
            dst.put_file(key, path)
        dst.put_bytes("manifest.json", src.get_bytes("manifest.json"))
        for key in src.list_keys(schemasite.PREFIX):
            dst.put_bytes(key, src.get_bytes(key))
    else:
        dst = src
    rows = schemasite.publish(dst, objects, dry_run=args.dry_run)
    md = (f"## schema-site (dry_run={args.dry_run})\n\n"
          + summary.table(["key", "bytes", "status"], rows))
    summary.write(md)
    return 0


def cmd_status_overlay(args) -> int:
    """Write the nightly status.json beside every published record (TV8),
    and with --ensure-labels create a pack:<id> label for each live id."""
    from . import community, reportsite, summary
    from .upload import LocalStore, R2Store
    store = LocalStore(args.source) if args.source else R2Store.from_env(args.bucket)
    today = _dt.date.fromisoformat(args.date) if args.date else _dt.date.today()
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    pub = Path(args.pub).read_text(encoding="utf-8") if args.pub else None
    try:
        manifest = community.load_live_manifest(store, pub)
        if args.ensure_labels:
            community.ensure_labels({p["id"] for p in manifest.get("packs") or []},
                                    args.repo, token, dry_run=args.dry_run)
        issues = (json.loads(Path(args.issues).read_text(encoding="utf-8")) if args.issues
                  else community.fetch_pack_issues(args.repo, token))
        objects = community.build_status(store, reportsite.load_records(store), manifest,
                                         issues, today)
        rows = community.publish_status(store, objects, dry_run=args.dry_run)
    except (community.CommunityError, reportsite.SiteError) as e:
        print(f"status-overlay: {e}", file=sys.stderr)
        return 1
    summary.write(f"## status-overlay (dry_run={args.dry_run}, as of {today})\n\n"
                  + summary.table(["key", "bytes", "status"], rows))
    return 0


def cmd_release_assets(args) -> int:
    """After a publish: the files for one GitHub Release per publish event
    (TV8). Writes nothing when this job published no edition."""
    from . import community, reportsite
    from .upload import LocalStore, R2Store
    store = LocalStore(args.source) if args.source else R2Store.from_env(args.bucket)
    pub = Path(args.pub).read_text(encoding="utf-8") if args.pub else None
    server, repo, run = (os.environ.get(k, "") for k in
                         ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    try:
        community.release_assets(
            args.records, community.load_live_manifest(store, pub), args.out,
            today=_dt.date.fromisoformat(args.date) if args.date else _dt.date.today(),
            run_id=run, run_attempt=os.environ.get("GITHUB_RUN_ATTEMPT", ""),
            run_url=f"{server}/{repo}/actions/runs/{run}" if server and repo and run else "",
            commit=reportsite.generator_commit())
    except (community.CommunityError, reportsite.SiteError) as e:
        print(f"release-assets: {e}", file=sys.stderr)
        return 1
    return 0


def _records_markdown(record_dir: str) -> str | None:
    """The job summary's test records, rendered from the JSON the publish
    gate wrote (``<id>-<cycle>.gate.json`` beside the record). None if no
    pack reached the gate."""
    import json
    from . import summary
    out = []
    for verdict in sorted(Path(record_dir).glob("*.gate.json")):
        v = json.loads(verdict.read_text(encoding="utf-8"))
        stem = verdict.name[: -len(".gate.json")]
        rec_path = verdict.with_name(f"{stem}.{'report' if v['accepted'] else 'rejected'}.json")
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        out.append(summary.record_markdown(rec, blockers=v["blockers"], previous=v["previous"]))
    return "\n".join(out) if out else None


def cmd_job_summary(args) -> int:
    """Append a dispatch build's summary to $GITHUB_STEP_SUMMARY (and print
    it). Never fails the job: it runs under `if: always()` to describe
    whatever happened, including a failed build. With ``--records`` the
    checks come from the test records the publish gate wrote; if no pack
    reached the gate it says so and describes the built files instead."""
    from . import summary
    inputs = dict(kv.split("=", 1) for kv in args.input)
    checks = [(c.split("|", 2) + ["", ""])[:3] for c in args.check]
    records = _records_markdown(args.records) if args.records else None
    if args.records:
        head = f"## {args.title}\n\n" + (summary.table(["input", "value"], list(
            map(list, inputs.items()))) if inputs else "")
        if records:
            md = head + "\n" + records
        else:
            md = (head + "\n**No test record:** no pack reached the publish gate (the build "
                  "failed, or publish was off).\n\n"
                  + "\n".join(summary.artifact_report(Path(f).name, f, level=3)
                               for f in args.file))
    else:
        if not args.file:
            raise SystemExit("job-summary: pass --file or --records")
        first, *rest = args.file
        md = "\n".join([summary.artifact_report(args.title, first, checks=checks, inputs=inputs)]
                        + [summary.artifact_report(Path(f).name, f, level=3) for f in rest])
    print(md)
    summary.write(md)
    return 0


def cmd_verify(args) -> int:
    pub = Path(args.pub).read_text(encoding="ascii")
    try:
        trusted = signing.verify_file(args.manifest, pub)
    except Exception as e:
        print(f"SIGNATURE INVALID: {e}", file=sys.stderr)
        return 2
    m = Manifest.read(args.manifest)
    print(f"signature OK  (trusted comment: {trusted!r})")
    print(f"manifest_version={m.manifest_version}  packs={len(m.packs)}")
    for p in m.packs:
        window = f"{p.effective}..{p.expires}" if p.effective else "non-cyclical"
        print(f"  {p.id:<22} {p.kind:<10} {p.cycle:<8} {window:<24} {p.bytes:>12,} B")
    return 0


def _published_at(store, secret, edition: str) -> set[str]:
    """Pack ids the signed live manifest already lists at ``edition``."""
    from .gate import load_signed
    live, _ = load_signed(store, secret)
    return {p.id for p in (live.packs if live else []) if p.cycle == edition}


def cmd_make_gnss(args) -> int:
    """Fetch (or replay) NAVCEN's almanac + NANUs and write the gnss payload.
    ``build-pack <out> --kind gnss`` then packs and signs it."""
    from . import gnss
    now = (_dt.datetime.fromisoformat(args.now.replace("Z", "+00:00"))
           if args.now else _dt.datetime.now(_dt.timezone.utc))
    if now.tzinfo is None:
        raise SystemExit("--now needs a UTC offset (e.g. 2026-11-27T16:00:00Z)")
    now = now.astimezone(_dt.timezone.utc)
    if args.fixture and args.record:
        raise SystemExit("--fixture replays a recording; --record makes one: pick one")
    if args.fixture:
        get = gnss.fixture_getter(Path(args.fixture))
    else:
        get = gnss.http_getter()
        if args.record:
            get = gnss.recording_getter(get, Path(args.record))
    try:
        doc = gnss.build(get, now, retrieved=args.retrieved)
    except gnss.GnssError as e:
        print(f"make-gnss: refused: {e}", file=sys.stderr)
        return 2
    out = gnss.write(doc, args.out)
    print(f"wrote {out}: almanac week {doc['almanac']['week']} "
          f"(TOA {doc['almanac']['toa_gps']} GPS), {len(doc['almanac']['satellites'])} satellites, "
          f"NANU {doc['nanu']['latest']}, {len(doc['nanu']['outages'])} outage window(s)")
    return 0


def cmd_make_magmodel(args) -> int:
    """Read NCEI's WMM coefficient zip (a local copy, or fetched) and write the
    magmodel payload. ``build-pack <out> --kind magmodel`` then packs and
    signs it."""
    from . import magmodel
    url = args.url or magmodel.COF_ZIP_URL
    if args.zip:
        data = Path(args.zip).read_bytes()
        retrieved = args.retrieved
        if not retrieved:
            raise SystemExit("make-magmodel --zip: pass --retrieved, the time the zip was "
                             "downloaded from --url")
    else:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": magmodel.USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        retrieved = args.retrieved or _dt.datetime.now(_dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    try:
        doc = magmodel.build(data, url=url, retrieved=retrieved)
    except magmodel.MagmodelError as e:
        print(f"make-magmodel: refused: {e}", file=sys.stderr)
        return 2
    out = magmodel.write(doc, args.out)
    cycle, effective, expires = magmodel.currency(doc)
    print(f"wrote {out}: {doc['version']} (epoch {doc['epoch']}, valid {effective} to "
          f"{expires}), {len(doc['checks'])} NCEI test values reproduced")
    return 0


def cmd_make_terrain(args) -> int:
    from . import make_terrain
    compress = not args.no_compress
    store = secret = None
    only = args.only or None
    if args.upload:
        # Terrain's origin label is make_terrain.TERRAIN_ORIGIN unless given.
        # Fail before the build, not after it, if the device probe (ACC-001)
        # has no pyEfis checkout.
        args.origin = args.origin or make_terrain.TERRAIN_ORIGIN
        _require_device_reader(args)
        from .regions import load_regions
        from .upload import R2Store
        store = R2Store.from_env(args.bucket)
        secret = _load_secret(args)
        # A published record is immutable, so an (id, edition) already listed
        # is skipped, as the cyclical run skips a present cycle. This keeps a
        # re-run of a part-failed edition re-runnable.
        listed = _published_at(store, secret, args.edition)
        if args.mosaic and make_terrain.MOSAIC_PACK_ID in listed:
            print(f"skip {make_terrain.MOSAIC_PACK_ID} {args.edition}: already published")
            return 0
        if not args.mosaic:
            keys = only or list(load_regions(args.regions))
            only = [k for k in keys if f"terrain-{k}" not in listed]
            for k in sorted(set(keys) - set(only)):
                print(f"skip terrain-{k} {args.edition}: already published")
            if not only:
                return 0
    gate_opts = (_gate_options(args, Path(args.out) / "reports") if args.upload else None)

    def wmask_ok(tp) -> bool:
        # Gate BEFORE upload/sign: an edition meant to carry water masks must
        # not publish maskless because the mask build quietly wrote nothing.
        missing = make_terrain.missing_wmask_members(tp.path)
        if missing:
            print(f"!! {tp.path.name}: {len(missing)} masked-level .hgt "
                  f"member(s) without a .wmask sibling, e.g. {missing[:3]}",
                  file=sys.stderr)
        return not missing

    def publish_one(tp) -> bool:
        # One gate and one manifest write per pack (MANIFEST1: each publish is
        # a read-modify-write), so a refused pack does not hold back the rest.
        from .gate import GateError, GateRefused
        try:
            make_terrain.update_manifest(store, secret, [tp],
                                         generated=make_terrain._now_stamp(), sign=signing.sign,
                                         gate=gate_opts)
        except (GateError, GateRefused) as e:
            _publish_refused(e)
            return False
        except Exception as e:  # noqa: BLE001 -- this pack fails, the next one is tried
            print(f"!! {tp.path.name}: publish failed: {type(e).__name__}: {e}",
                  file=sys.stderr)
            return False
        if args.rm_uploaded:
            tp.path.unlink(missing_ok=True)       # free scratch as we go
        return True

    failed: list[str] = []

    def on_pack(tp) -> None:
        if args.require_wmask and not wmask_ok(tp):
            failed.append(f"{tp.entry.id} (missing water masks"
                          + (", not uploaded)" if args.upload else ")"))
        elif args.upload and not publish_one(tp):
            failed.append(f"{tp.entry.id} (not published)")

    if args.mosaic:
        # Package the pre-built coarse mosaic (one whole-extent pack, shared by
        # all region combinations) instead of the per-region native packs.
        tp = make_terrain.build_mosaic_pack(
            args.source, out_dir=args.out, edition=args.edition,
            url_base=args.url_base, compress=compress)
        if tp is None:
            print("no mosaic under <source>/.mip/mosaic/ -- run pyEfis "
                  "tools/build_terrain_mosaic.py first")
            return 1
        packs = [tp]
        print(f"  mosaic: {tp.tile_count} level file(s) -> {tp.path.name} "
              f"({tp.entry.bytes:,} B, sha {tp.entry.sha256[:12]}...)")
        on_pack(tp)
    else:
        # Region packs build -j at a time; each one is gated and uploaded
        # here, one at a time, as it finishes (TERRPAR1).
        try:
            packs = make_terrain.make_terrain_packs(
                src_root=args.source, out_dir=args.out, edition=args.edition,
                url_base=args.url_base, regions_path=args.regions,
                only_regions=only, compress=compress, jobs=args.jobs,
                on_pack=on_pack)
        except make_terrain.TerrainBuildError as e:
            packs = None
            failed += [f"terrain-{r} (build failed)" for r in sorted(e.failed)]
        if packs == []:
            return 1
    if failed:
        print(f"make-terrain: {len(failed)} pack(s) failed: {', '.join(failed)}",
              file=sys.stderr)
        return 1
    if args.require_wmask:
        print(f"--require-wmask: .wmask present beside every masked-level "
              f".hgt in {len(packs)} pack(s)")
    if not args.upload:
        print(f"built {len(packs)} pack(s) under {args.out}/packs "
              f"(not uploaded; pass --upload with R2_* env + a key)")
    return 0


def cmd_make_plates(args) -> int:
    """Build per-region d-TPP plate packs (PA11). A test build is signed with
    a throwaway key and uploaded under the test prefix; ``--upload`` gates
    each region and signs it into the live manifest (PLATEPUB1)."""
    from . import make_plates

    if args.upload_test and not args.sign_test:
        raise SystemExit("--upload-test needs --sign-test")
    if args.upload:
        # A test build never writes a production id, and the production key
        # never signs a test catalog.
        if args.sign_test or args.upload_test:
            raise SystemExit("--upload publishes to the live manifest; it cannot be combined "
                             "with --sign-test / --upload-test")
        if args.procedures_db:
            raise SystemExit("--upload: the published build has no georeferencing pass "
                             "(--procedures-db); plate_georef ships empty (docs/plates.md)")
        _require_device_reader(args)
    if args.only_listed and not args.upload:
        raise SystemExit("--only-listed is for --upload")
    if args.cycle:
        if not (args.effective and args.expires):
            raise SystemExit("--cycle requires --effective and --expires too")
        cycle_obj = cycles.Cycle(cycle=args.cycle,
                                 effective=_dt.date.fromisoformat(args.effective),
                                 expires=_dt.date.fromisoformat(args.expires))
    else:
        date = _dt.date.fromisoformat(args.date) if args.date else _dt.date.today()
        cur, nxt = cycles.current_and_next("airac", today=date)
        cycle_obj = nxt if args.edition == "next" else cur

    regions = list(args.region or []) + list(args.only or []) or None
    store = secret = None
    if args.upload:
        from .upload import R2Store
        store = R2Store.from_env(args.bucket)
        secret = _load_secret(args)
        from .gate import load_signed
        live, _ = load_signed(store, secret)
        packs_live = live.packs if live else []
        keys = list(regions or make_plates.DEFAULT_REGIONS)
        # A published (id, cycle) is immutable: skip what is listed already,
        # so a part-failed cycle can be re-run.
        listed = {p.id for p in packs_live if p.cycle == cycle_obj.cycle}
        regions = [r for r in keys if f"plates-{r}" not in listed]
        for r in sorted(set(keys) - set(regions)):
            print(f"skip plates-{r} {cycle_obj.cycle}: already published")
        if args.only_listed:
            # The scheduled run only carries on a region a person has
            # published once (the first publish is a dispatch, PLATEPUB1).
            ever = {p.id for p in packs_live if p.kind == "plates"}
            for r in [r for r in regions if f"plates-{r}" not in ever]:
                print(f"skip plates-{r} {cycle_obj.cycle}: never published; the first publish "
                      "of a region is a dispatch (plates.yml publish: true)")
            regions = [r for r in regions if f"plates-{r}" in ever]
        if not regions:
            return 0

    packs = make_plates.run(
        out_dir=args.out, cycle=cycle_obj, url_base=args.url_base, work_dir=args.work,
        only_regions=regions, procedures_db=args.procedures_db,
        ourairports_cache_dir=args.ourairports_cache, jobs=args.jobs)
    if args.report:
        import json
        Path(args.report).write_text(json.dumps({
            "cycle": cycle_obj.cycle, "effective": cycle_obj.effective.isoformat(),
            "expires": cycle_obj.expires.isoformat(),
            "sources": make_plates.sources(args.work, cycle_obj),
            "packs": [{"id": p.entry.id, "region": p.region, "file": p.path.name,
                       "bytes": p.entry.bytes, "sha256": p.entry.sha256,
                       "records": p.record_count} for p in packs]}, indent=1) + "\n")
    if not packs:
        print("no plate packs built (no region matched any airport -- check --region / region coverage)")
        return 1
    if args.upload:
        from .gate import GateError, GateRefused
        opts = _gate_options(args, Path(args.out) / "reports")
        opts.sources = opts.sources or make_plates.sources(args.work, cycle_obj)
        failed = []
        # One region at a time, so a refused region does not hold back the rest.
        for p in packs:
            try:
                make_plates.update_manifest(store, secret, [p], sign=signing.sign, gate=opts,
                                            generated=_dt.datetime.now(_dt.timezone.utc)
                                            .strftime("%Y-%m-%dT%H:%M:%SZ"))
            except (GateError, GateRefused) as e:
                _publish_refused(e)
                failed.append(p.entry.id)
        if failed:
            print(f"make-plates: {len(failed)} pack(s) not published: {', '.join(failed)}",
                  file=sys.stderr)
            return 1
        print(f"published {len(packs)} plate pack(s) at {cycle_obj.cycle}")
        return 0
    print(f"built {len(packs)} plate pack(s) under {args.out}/packs (not published)")
    if args.sign_test:
        files = make_plates.sign_test_catalog(packs, cycle_obj, Path(args.out) / "test-catalog")
        print(f"signed a test catalog with a throwaway key: {files[0]}")
        if args.upload_test:
            from .upload import R2Store
            label = "+".join(sorted(p.region for p in packs)) or "none"
            make_plates.upload_test(R2Store.from_env(args.bucket), packs, files,
                                    cycle_obj.cycle, label)
    return 0


def cmd_plates_prune(args) -> int:
    """Drop expired plates packs from the live manifest, then the bucket
    (PLATEPUB1, ``make_plates.prune_expired``)."""
    from . import make_plates
    from .upload import R2Store
    today = _dt.date.fromisoformat(args.date) if args.date else _dt.date.today()
    store = R2Store.from_env(args.bucket)
    removed = make_plates.prune_expired(
        store, _load_secret(args), today=today, sign=signing.sign, keep=args.keep,
        generated=_dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    print(f"pruned {len(removed)} expired plates pack(s)")
    return 0


def cmd_fetch_pack(args) -> int:
    """Download one published pack, verified through the signed manifest;
    the local path is the last line on stdout (for shell capture)."""
    from . import fetch_pack
    from .fetch import http_get as _get

    day = _dt.date.fromisoformat(args.date) if args.date else _dt.date.today()
    pub = Path(args.pub).read_text(encoding="ascii")
    try:
        entry = fetch_pack.resolve_entry(
            _get(args.manifest_url), _get(args.manifest_url + ".minisig").decode("ascii"),
            pub, args.id, day)
        log = lambda msg: print(msg, file=sys.stderr)
        path = fetch_pack.fetch_verified_pack(entry, args.dest, log=log)
    except Exception as e:
        print(f"fetch-pack {args.id}: {e}", file=sys.stderr)
        return 2
    print(path)
    return 0


def cmd_build_roads(args) -> int:
    from . import make_roads
    make_roads.build_na_roads(args.states, args.dest, args.cache_dir,
                              keep_zips=args.keep_zips)
    print(f"built {args.dest} -- next: packtool build-pack {args.dest} "
          "--id highways-conus --kind highways --cycle <edition> ... "
          "(docs/roads.md)")
    return 0


def cmd_build_rivers(args) -> int:
    from . import make_rivers
    make_rivers.build_na_rivers(args.states, args.dest, args.cache_dir,
                                keep_zips=args.keep_zips)
    print(f"built {args.dest} -- next: packtool build-pack {args.dest} "
          "--id rivers-conus --kind rivers --cycle <edition> ... "
          "(docs/rivers.md)")
    return 0


def _kv_list(items, flag: str) -> dict:
    out = {}
    for item in items or []:
        k, sep, v = item.partition("=")
        if not sep or not k:
            raise SystemExit(f"{flag} wants KEY=VALUE, got {item!r}")
        out[k] = v
    return out


def _list_checks(kind: str | None) -> int:
    from . import report
    cats = report.all_checks()
    for k in ([kind] if kind else sorted(cats)):
        print(f"== {k}" + (f"  (UNGATED: {report.UNGATED[k]})" if k in report.UNGATED else ""))
        for c in cats[k]:
            flag = "blocking" if c.blocking else "non-blocking"
            print(f"  {c.id:<14} {flag:<13} {c.title}")
            print(f"  {'':<14} expected:     {c.expected}")
            print(f"  {'':<14} cannot catch: {c.cannot_catch}")
            print(f"  {'':<14} protects:     {', '.join(c.protects)}")
    return 0


def _published_report_for(pack: Path, args) -> dict:
    """Find the published record for these bytes through the signed live
    manifest: verify the signature, match the pack's sha256 to an entry,
    fetch its report_url and check it against report_sha256."""
    import json
    from .fetch import http_get
    from .manifest import Manifest
    sha = signing.sha256_file(pack)
    raw = http_get(args.manifest_url)
    signing.verify(raw, http_get(args.manifest_url + ".minisig").decode("ascii"),
                   Path(args.pub).read_text(encoding="ascii"))
    entry = next((p for p in Manifest.from_bytes(raw, lenient=True).packs if p.sha256 == sha), None)
    if entry is None:
        raise SystemExit("these bytes match no entry in the signed manifest; pass --against")
    if not entry.report_url:
        raise SystemExit(f"{entry.id} {entry.cycle} has no published report yet; pass --against")
    body = http_get(entry.report_url)
    import hashlib
    if hashlib.sha256(body).hexdigest() != entry.report_sha256:
        raise SystemExit(f"{entry.report_url} does not match the report_sha256 the signed "
                         "manifest carries")
    print(f"published record: {entry.report_url} (sha256 matches the signed manifest)")
    return json.loads(body)


def _load_against(spec: str) -> dict:
    import json
    if spec.startswith(("https://", "http://")):
        from .fetch import http_get
        return json.loads(http_get(spec))
    return json.loads(Path(spec).read_text(encoding="utf-8"))


def _load_auspex(spec: str) -> dict:
    """QA's ``auspex`` section, checked against the closed schema before any
    record is written: a section that does not validate writes nothing."""
    import json
    from . import report
    try:
        obj = json.loads(Path(spec).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"report: cannot read --auspex {spec}: {e}")
    errs = report.validate_auspex(obj)
    if errs:
        for e in errs:
            print(f"  MALFORMED {e}", file=sys.stderr)
        raise SystemExit(f"report: --auspex {spec} does not match the auspex schema "
                         "(docs/pack_report.md); no record written")
    return obj


def cmd_report(args) -> int:
    from . import report
    if args.list_checks:
        return _list_checks(args.kind)
    if not args.pack:
        raise SystemExit("report: a pack file is required (or --list-checks)")
    pack = Path(args.pack)
    if not pack.is_file():
        raise SystemExit(f"pack not found: {pack}")
    previous = report.previous_from(args.previous) if args.previous else None
    common = dict(previous=previous, inputs=args.inputs, pyefis_src=args.pyefis_src,
                  probe=not args.no_device, terrain=args.terrain, airports=args.airports,
                  golden_facts=args.golden_facts)

    if args.check:
        published = (_load_against(args.against) if args.against
                     else _published_report_for(pack, args))
        rows, problems = report.recheck(pack, published, **common)
        for r in rows:
            print(f"{r.id:<14} {r.outcome:<22} published {r.published}")
            if r.outcome in ("MISMATCH", "not reproducible here"):
                print(f"{'':<37} here      {r.here}")
        for line in report.auspex_lines(published):
            print(line)
        for p in problems:
            print(f"MISMATCH {p}")
        bad = problems + [r.id for r in rows if r.outcome == "MISMATCH"]
        n_ok = sum(1 for r in rows if r.outcome == "reproduced")
        print(f"{n_ok} reproduced, {len(bad)} mismatched, "
              f"{sum(1 for r in rows if r.outcome == 'not reproducible here')} not reproducible here")
        return 1 if bad else 0

    if args.check and args.auspex:
        raise SystemExit("report: --auspex writes a record; it does not go with --check")
    auspex = _load_auspex(args.auspex) if args.auspex else None

    sources = []
    if args.sources:
        import json
        sources = json.loads(Path(args.sources).read_text(encoding="utf-8"))
    notes = {}
    if args.notes_file:
        # The gate's own scoping: CHECK, or <pack id>:CHECK for one pack.
        from . import gate
        meta = packmeta.read(pack)
        try:
            notes = gate.notes_for(meta.id, meta.kind, gate.read_notes_file(args.notes_file))
        except gate.GateError as e:
            raise SystemExit(f"report: {e}")
    notes.update(_kv_list(args.note, "--note"))
    rec = report.build_report(
        pack, record=args.record, origin=args.origin, sources=sources,
        notes=notes, commit=args.build_commit,
        builder_refs=_kv_list(args.builder_ref, "--builder-ref"),
        first_edition=args.first_edition, **common)
    if auspex is not None:
        # Verbatim, inside the record the manifest's report_sha256 binds.
        rec["auspex"] = auspex
    errs = report.validate_report(rec)
    out = Path(args.out or f"{rec['pack']['id']}-{rec['pack']['cycle']}.report.json")
    out.write_bytes(report.to_bytes(rec))
    s = rec["summary"]
    print(f"{out}: {s['pass']} pass / {s['warn']} warn / {s['fail']} fail / "
          f"{s['not_run']} not run")
    for c in rec["checks"]:
        if c["status"] != "pass":
            detail = c["measured"] if c["status"] != "not-run" else c.get("note", "")
            print(f"  {c['status'].upper():<8} {c['id']:<14} {detail}")
    for e in errs:
        print(f"  MALFORMED {e}", file=sys.stderr)
    blockers = report.publish_blockers(rec)
    for b in blockers:
        print(f"  BLOCKS PUBLISH  {b}")
    return 1 if (blockers or errs) else 0


def cmd_report_audit(args) -> int:
    """Re-check every live pack this runner can hold against its published
    record (BRF74), each with the checks of the commit that wrote it unless
    --current-checks; exit 1 on any mismatch or audit error."""
    from . import audit
    from .fetch import http_get
    log = lambda msg: print(msg, flush=True)
    pinned = None if args.current_checks else audit.Pinned(args.repo)
    try:
        a = audit.run(http_get(args.manifest_url),
                      http_get(args.manifest_url + ".minisig").decode("ascii"),
                      Path(args.pub).read_text(encoding="ascii"), args.cache,
                      max_bytes=args.max_bytes,
                      only=args.only.split(",") if args.only else None,
                      keep=args.keep, pinned=pinned, log=log, pyefis_src=args.pyefis_src,
                      probe=not args.no_device)
    finally:
        if pinned is not None:
            pinned.close()
    for e, why in a.skipped:
        print(f"skipped {e.id} {e.cycle}: {why}")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for line in audit.annotations(a):
            print(line)
    audit.write_summary(a, args.summary)
    print(f"{len(a.covered)} covered, {len(a.failed)} did not reproduce, "
          f"{len(a.skipped)} skipped")
    return 1 if a.failed else 0


def cmd_diffmap(args) -> int:
    """Write the per-state diff maps (OSM-002/OSM-006) for two records as
    one standalone HTML page: the same figures the report site renders."""
    import html
    from . import diffmap
    cur, prev = _load_against(args.report), _load_against(args.previous)
    body = diffmap.page(cur, prev)
    if not body:
        print("diffmap: the two records carry no per-state metrics to compare "
              "(OSM-002/OSM-006)", file=sys.stderr)
        return 1
    p = cur.get("pack") or {}
    title = html.escape(f"{p.get('id')} {p.get('cycle')}: changes by state or province")
    Path(args.out).write_text(
        f"<!doctype html><meta charset=utf-8><title>{title}</title><style>"
        "body{font:14px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;"
        f"color:#1c2430;max-width:1000px;margin:20px auto;padding:0 16px}}{diffmap.CSS}"
        f"</style><h1>{title}</h1>{body}\n", encoding="utf-8")
    print(f"{args.out}: {body.count('<figure')} maps")
    return 0


def cmd_wmask_diff(args) -> int:
    """Everything but the water masks must be byte-identical; report what
    the masks gained and lost, and check named border edges are water."""
    from . import wmask_diff
    try:
        for spec in args.border:
            wmask_diff.parse_border(spec)
    except ValueError as e:
        raise SystemExit(str(e))
    d = wmask_diff.diff(args.staged, args.against, borders=args.border, jobs=args.jobs)
    print(wmask_diff.render(d, args.max_lost))
    return 1 if d.failures(args.max_lost) else 0


def cmd_vfr_crops(args) -> int:
    """Check an unpacked FAA VFR edition against the crop table (SECT3)."""
    from . import vfr_crops
    table = vfr_crops.load(args.table) if args.table else vfr_crops.load()
    rasters = vfr_crops.scan_edition(args.edition)
    problems = vfr_crops.check_edition(table, rasters)
    print(vfr_crops.render(problems, table, len(rasters)))
    return 1 if problems else 0


def cmd_make_charts(args) -> int:
    """Build per-region VFR chart packs (SECT4). A test build is signed with a
    throwaway key and uploaded under the test prefix; ``--upload`` gates each
    pack and signs it into the live manifest with the production key (SECT6)."""
    from . import make_charts

    if args.upload_test and not args.sign_test:
        raise SystemExit("--upload-test needs --sign-test")
    if args.upload:
        # A test build never writes a production id, and the production key
        # never signs a test catalog.
        if args.sign_test or args.upload_test:
            raise SystemExit("--upload publishes to the live manifest; it cannot be combined "
                             "with --sign-test / --upload-test")
        if args.charts:
            raise SystemExit("--upload: a smoke build (--charts) is never published")
        if args.skip_registration:
            raise SystemExit("--upload needs the registration check (--airports)")
        _require_device_reader(args)
    if not args.airports and not args.skip_registration:
        raise SystemExit("make-charts needs --airports PACK for the registration check (SECT5), "
                         "or --skip-registration to build without it")
    if args.airports and args.skip_registration:
        raise SystemExit("--airports and --skip-registration contradict each other")
    date = _dt.date.fromisoformat(args.date) if args.date else _dt.date.today()
    cur, nxt = cycles.current_and_next("vfr", today=date)
    cycle = nxt if args.edition == "next" else cur
    regions = args.region or None
    pins = json.loads(Path(args.pins).read_text()) if args.pins else None
    store = secret = None
    if args.upload:
        from .upload import R2Store
        store = R2Store.from_env(args.bucket)
        secret = _load_secret(args)
        # A published (id, cycle) is immutable: skip what is listed already,
        # so a part-failed edition can be re-run.
        listed = _published_at(store, secret, cycle.cycle)
        keys = list(regions or make_charts.DEFAULT_REGIONS)
        regions = [r for r in keys if f"charts-{r}" not in listed]
        for r in sorted(set(keys) - set(regions)):
            print(f"skip charts-{r} {cycle.cycle}: already published")
        if not regions:
            return 0
    try:
        result = make_charts.run(cycle=cycle, out_dir=args.out, work_dir=args.work,
                                 only_regions=regions, only_charts=args.charts or None,
                                 jobs=args.jobs, keep_downloads=args.keep_downloads,
                                 airports=args.airports, pins=pins)
    except make_charts.ChartsBuildError as e:
        if args.report:
            Path(args.report).write_text(
                json.dumps(e.report or {"problems": e.problems}, indent=1) + "\n")
        print("make-charts: FAIL\n  " + "\n  ".join(e.problems), file=sys.stderr)
        return 1
    if args.report:
        Path(args.report).write_text(json.dumps(result.report, indent=1) + "\n")
    if args.upload:
        opts = _gate_options(args, Path(args.out) / "reports")
        opts.airports = Path(args.airports)
        opts.sources = opts.sources or result.report.get("sources", [])
        failed = make_charts.publish_packs(
            store, secret, result.packs, url_base=args.url_base, gate=opts,
            generated=_dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        if failed:
            print(f"make-charts: {len(failed)} pack(s) not published: {', '.join(failed)}",
                  file=sys.stderr)
            return 1
        print(f"published {len(result.packs)} chart pack(s) at {cycle.cycle}")
        return 0
    print(f"built {len(result.packs)} chart pack(s) under {args.out}/packs (not published)")
    if args.sign_test:
        files = make_charts.sign_test_catalog(result.packs, cycle, Path(args.out) / "test-catalog")
        print(f"signed a test catalog with a throwaway key: {files[0]}")
        if args.upload_test:
            from .upload import R2Store
            tag = f"{cycle.cycle}-partial" if args.charts else cycle.cycle
            label = "+".join(sorted(p.region for p in result.packs)) or "none"
            make_charts.upload_test(R2Store.from_env(args.bucket), result.packs, files, tag, label)
    return 0


def cmd_chart_pins(args) -> int:
    """Fetch each zip a chart build of these regions reads, once, and write
    URL -> sha256 for its region jobs (``make-charts --pins``, CHTPIN1)."""
    from . import make_charts

    date = _dt.date.fromisoformat(args.date) if args.date else _dt.date.today()
    cur, nxt = cycles.current_and_next("vfr", today=date)
    cycle = nxt if args.edition == "next" else cur
    given = json.loads(Path(args.given).read_text()) if args.given else {}
    for item in args.pin or []:
        url, sep, sha = item.rpartition("=")
        if not sep:
            raise SystemExit(f"--pin {item!r}: expected URL=SHA256")
        given[url] = sha
    try:
        pins = make_charts.pin_sources(cycle, work_dir=args.work, only_regions=args.region or None,
                                       only_charts=args.charts or None, given=given)
    except make_charts.ChartsBuildError as e:
        print("chart-pins: FAIL\n  " + "\n  ".join(e.problems), file=sys.stderr)
        return 1
    Path(args.out).write_text(json.dumps(pins, indent=1, sort_keys=True) + "\n")
    print(f"pinned {len(pins)} zip(s) for edition {cycle.effective} ({len(given)} given)")
    return 0


def cmd_chart_registration(args) -> int:
    """Re-run the SECT5 registration measurement on a built charts pack,
    for every chart its index names. Exit 1 if a chart fails the gate."""
    import zipfile

    from . import chart_registration as reg
    from . import vfr_crops

    with zipfile.ZipFile(args.pack) as z:
        charts = json.loads(z.read("charts_index.json"))["charts"]
    results = reg.measure(reg.zip_reader(args.pack), vfr_crops.load(), args.airports, charts)
    block = reg.report(results)
    for f, r in block["charts"].items():
        print(f"{f}: {r['found']} of {r['candidates']} found"
              + (f", median {r['median_m']} m ({r['median_src_px']} source px), "
                 f"p90 {r['p90_m']} m" if r["found"] else ""))
    if args.json:
        Path(args.json).write_text(json.dumps(block, indent=1) + "\n")
    problems = reg.problems(results)
    for p in problems:
        print(f"FAIL {p}", file=sys.stderr)
    return 1 if problems else 0


def cmd_runway_profiles(args) -> int:
    """Write (or rewrite) the SVSRWY2 runway_profiles table of an airports
    sqlite from USGS 3DEP, then print the touchdown-zone comparison. With
    --check-only, write nothing and only compare the table already there."""
    import sqlite3

    from . import runway_profile as rp

    if not args.check_only:
        rp.add_3dep_profiles(args.db, workers=args.workers)
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        rows = rp.tdz_check(con)
    finally:
        con.close()
    print("  " + rp.tdz_summary(rows))
    if args.tdz_csv:
        with open(args.tdz_csv, "w", encoding="utf-8") as fh:
            fh.write("site_no,rwy_id,end_id,tdze_ft,profile_max_ft,diff_ft\n")
            for r in rows:
                fh.write(f"{r.site_no},{r.rwy_id},{r.end_id},{r.tdze_ft},"
                         f"{r.profile_max_ft:.2f},{r.diff_ft:.2f}\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="packtool")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("genkey", help="generate a signing keypair")
    g.add_argument("--out", default="keys")
    g.add_argument("--comment", default="makerplane-data public key")
    g.set_defaults(func=cmd_genkey)

    b = sub.add_parser("build-pack", help="turn a built sqlite/zip/json into a signed pack")
    b.add_argument("source")
    b.add_argument("--id", required=True)
    b.add_argument("--kind", required=True, choices=KINDS)
    b.add_argument("--cycle")
    b.add_argument("--effective")
    b.add_argument("--expires")
    b.add_argument("--attribution", default="")
    b.add_argument("--license", default="", help="machine-checkable license tag, e.g. ODbL-1.0")
    b.add_argument("--license-url", dest="license_url", default="", help="canonical URL to the license text")
    b.add_argument("--regions", nargs="*", default=[])
    b.add_argument("--min-pyefis", dest="min_pyefis")
    b.add_argument("--out", default="work")
    b.add_argument("--url-base", default=_DEFAULT_URL_BASE)
    b.add_argument("--keep", type=int, default=2)
    b.add_argument("--date", help="treat this ISO date as 'today' (reproducible builds)")
    b.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    b.add_argument("--upload", action="store_true", help="upload to R2 + re-sign the live manifest")
    b.add_argument("--bucket", default="makerplane-data")
    b.add_argument("--origin", help="origin label for the test record: federal / "
                    "agency / community / user-supplied (default: by kind)")
    b.add_argument("--note", action="append", metavar="CHECK_ID=TEXT",
                    help="build note for a check that warns, written by a person for this "
                         "edition ([PACK_ID:]CHECK_ID=TEXT; a warn without one refuses the publish)")
    b.add_argument("--notes-file", dest="notes_file",
                    help="build notes: a JSON object or KEY=TEXT lines, same keys as --note")
    b.add_argument("--sources", help="JSON file: the test record's sources[] array")
    b.add_argument("--pyefis-src", dest="pyefis_src",
                    help="pyEfis checkout's src/ for device acceptance "
                         "(default: PYEFIS_SRC_DIR, or PYEFIS_TOOLS_DIR/../src)")
    # A staged publish (AER-4676): the source was built elsewhere, so the
    # test record's `built` says where, not the run that gates and signs it.
    b.add_argument("--built-at", dest="built_at",
                   help="staged source: ISO-8601 UTC time its build started")
    b.add_argument("--built-runner", dest="built_runner",
                   choices=("github-hosted", "self-hosted", "local"),
                   help="staged source: where it was built")
    b.add_argument("--builder-ref", dest="builder_ref", action="append", metavar="NAME=SHA",
                   help="a repo the source's build ran code from (repeatable); "
                        "pyEfis=SHA is also written into pack_meta as pyefis_commit")
    b.set_defaults(func=cmd_build_pack)

    rp = sub.add_parser("remove-pack", help="retract one (id, cycle) entry from "
                        "the live manifest and re-sign (undo a bad publish)")
    rp.add_argument("--id", required=True)
    rp.add_argument("--cycle", required=True)
    rp.add_argument("--bucket", default="makerplane-data")
    rp.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    rp.add_argument("--date", help="treat this ISO date as 'today' (reproducible)")
    rp.set_defaults(func=cmd_remove_pack)

    bl = sub.add_parser("backfill-licenses", help="fill blank license/license_url "
                        "on live manifest entries from their attribution, and re-sign")
    bl.add_argument("--dry-run", action="store_true", help="report the fills; write nothing")
    bl.add_argument("--manifest-url", help="preview against this public manifest "
                    "instead of R2 (requires --dry-run)")
    bl.add_argument("--bucket", default="makerplane-data")
    bl.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    bl.add_argument("--date", help="treat this ISO date as 'today' (reproducible)")
    bl.set_defaults(func=cmd_backfill_licenses)

    bi = sub.add_parser("backfill-installed-bytes", help="set installed_bytes on live "
                        "manifest entries published without it, and re-sign (PACKSIZE1)")
    bi.add_argument("--dry-run", action="store_true", help="report the fills; write nothing")
    bi.add_argument("--manifest-url", help="preview against this public manifest "
                    "instead of R2 (requires --dry-run)")
    bi.add_argument("--bucket", default="makerplane-data")
    bi.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    bi.add_argument("--date", help="treat this ISO date as 'today' (reproducible)")
    bi.set_defaults(func=cmd_backfill_installed_bytes)

    rt = sub.add_parser("retro", help="write and bind a retro pack-report/1 record for "
                        "every live edition published without one (TV4)")
    rt.add_argument("--only", help="comma list of pack ids (default: every unbound edition)")
    rt.add_argument("--scratch", default="work/retro-scratch",
                    help="where each pack is downloaded; deleted before the next")
    rt.add_argument("--out", help="also write each record, schema and the run summary here")
    rt.add_argument("--dry-run", action="store_true",
                    help="write records locally only; upload nothing, sign nothing")
    rt.add_argument("--from-url", help="with --dry-run: read the manifest and packs from "
                    "this public origin, e.g. https://navdata.aerocommons.org")
    rt.add_argument("--from", dest="source", metavar="DIR",
                    help="use this directory as the store instead of the bucket")
    rt.add_argument("--pyefis-src", dest="pyefis_src",
                    help="pyEfis src/ for the device probe (default: PYEFIS_SRC_DIR)")
    rt.add_argument("--no-device", action="store_true",
                    help="skip the device probe (ACC-001 is then not-run in the record)")
    rt.add_argument("--no-schema", action="store_true",
                    help="do not write schema/<kind>.json (SCH1)")
    rt.add_argument("--bucket", default="makerplane-data")
    rt.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    rt.set_defaults(func=cmd_retro)

    av = sub.add_parser("advisories", help="validate the safety advisory feed, then "
                        "sign and upload it beside the manifest")
    av.add_argument("feed", nargs="?", default="advisories/feed.json")
    av.add_argument("--check-only", action="store_true", help="validate; sign nothing")
    av.add_argument("--dry-run", action="store_true",
                    help="check against the live feed; write nothing")
    av.add_argument("--local", metavar="DIR", help="use this directory as the store")
    av.add_argument("--bucket", default="makerplane-data")
    av.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    av.set_defaults(func=cmd_advisories)

    ds = sub.add_parser("deploy-site", help="upload changed site/ files to the "
                        "bucket root (navdata.aerocommons.org)")
    ds.add_argument("--root", default="site", help="site directory (default: site)")
    ds.add_argument("--dry-run", action="store_true",
                    help="compare against the live objects; write nothing")
    ds.add_argument("--bucket", default="makerplane-data")
    ds.set_defaults(func=cmd_deploy_site)

    rs = sub.add_parser("report-site", help="render the test-report pages from the "
                        "published records and upload the changed ones")
    rs.add_argument("--bucket", default="makerplane-data")
    rs.add_argument("--from", dest="source", metavar="DIR",
                    help="read records and manifest.json from this directory "
                    "instead of the bucket")
    rs.add_argument("--out", metavar="DIR", help="write a browsable preview here "
                    "(the site, the catalog, the records and the pages) instead of "
                    "uploading")
    rs.add_argument("--root", default="site", help="site directory for --out (default: site)")
    rs.add_argument("--dry-run", action="store_true",
                    help="compare against the live objects; write nothing")
    rs.set_defaults(func=cmd_report_site)

    sc = sub.add_parser("schema-site", help="render the pack format pages (/schema/) from "
                        "the schema captures and upload the changed ones")
    sc.add_argument("--bucket", default="makerplane-data")
    sc.add_argument("--from", dest="source", metavar="DIR",
                    help="read captures and the signed manifest from this directory "
                    "instead of the bucket")
    sc.add_argument("--out", metavar="DIR", help="write a browsable preview here "
                    "instead of uploading")
    sc.add_argument("--root", default="site", help="site directory for --out (default: site)")
    sc.add_argument("--pub", help="public key to check manifest.json against "
                    "(default: keys/minisign.pub)")
    sc.add_argument("--bootstrap", action="store_true",
                    help="first capture each live pack id that has no capture yet, from "
                    "the published pack (never replaces a publish-path capture)")
    sc.add_argument("--dry-run", action="store_true",
                    help="compare against the live objects; write nothing (skips --bootstrap)")
    sc.set_defaults(func=cmd_schema_site)

    so = sub.add_parser("status-overlay", help="write the nightly unsigned status.json "
                        "beside every published test record (state, pack:<id> issues, "
                        "Auspex addenda)")
    so.add_argument("--bucket", default="makerplane-data")
    so.add_argument("--from", dest="source", metavar="DIR",
                    help="read and write this directory instead of the bucket")
    so.add_argument("--repo", default="billmallard/makerplane-data",
                    help="GitHub repo whose pack:<id> issues are listed")
    so.add_argument("--issues", metavar="JSON", help="read the issues from this file "
                    "(GitHub REST shape) instead of the API")
    so.add_argument("--ensure-labels", action="store_true",
                    help="create a pack:<id> label for every id in the live catalog")
    so.add_argument("--pub", help="public key file (default: keys/minisign.pub)")
    so.add_argument("--date", help="treat this ISO date as 'today' (reproducible)")
    so.add_argument("--dry-run", action="store_true",
                    help="compare against the live objects; write nothing")
    so.set_defaults(func=cmd_status_overlay)

    ra = sub.add_parser("release-assets", help="after a publish: the files for a GitHub "
                        "Release holding each published edition's test record")
    ra.add_argument("--records", required=True, metavar="DIR",
                    help="the publish gate's record directory (<out>/reports)")
    ra.add_argument("--out", required=True, metavar="DIR")
    ra.add_argument("--bucket", default="makerplane-data")
    ra.add_argument("--from", dest="source", metavar="DIR",
                    help="read the signed manifest from this directory instead of the bucket")
    ra.add_argument("--pub", help="public key file (default: keys/minisign.pub)")
    ra.add_argument("--date", help="treat this ISO date as 'today' (reproducible)")
    ra.set_defaults(func=cmd_release_assets)

    js = sub.add_parser("job-summary", help="write a dispatch build's check table "
                        "to the GitHub Actions job summary")
    js.add_argument("--title", required=True)
    js.add_argument("--file", action="append", default=[],
                    help="built artifact to describe (repeatable; first gets the tables)")
    js.add_argument("--records", metavar="DIR",
                    help="the publish gate's record directory (<out>/reports): render "
                         "the summary from the test records")
    js.add_argument("--input", action="append", default=[], metavar="KEY=VALUE")
    js.add_argument("--check", action="append", default=[], metavar="CHECK|RESULT|DETAIL")
    js.set_defaults(func=cmd_job_summary)

    v = sub.add_parser("verify", help="verify a signed manifest")
    v.add_argument("manifest")
    v.add_argument("--pub", default="keys/minisign.pub")
    v.set_defaults(func=cmd_verify)

    gn = sub.add_parser("make-gnss", help="fetch NAVCEN's GPS almanac + NANUs and write "
                        "the gnss payload (pack it with build-pack --kind gnss)")
    gn.add_argument("--out", default="work/gnss/gnss.json")
    gn.add_argument("--fixture", help="replay a recorded NAVCEN copy instead of fetching")
    gn.add_argument("--record", help="fetch live and save every response under this dir")
    gn.add_argument("--now", help="ISO-8601 UTC build time (default: now)")
    gn.add_argument("--retrieved", help="ISO-8601 UTC time to stamp the sources with "
                    "(a fixture build passes the recording time; default: --now)")
    gn.set_defaults(func=cmd_make_gnss)

    mg = sub.add_parser("make-magmodel", help="turn NCEI's WMM coefficient zip into the "
                        "magmodel payload (pack it with build-pack --kind magmodel)")
    mg.add_argument("--out", default="work/magmodel/magmodel.json")
    mg.add_argument("--zip", help="a downloaded copy of the zip, instead of fetching --url")
    mg.add_argument("--url", default=None, help="the zip's NCEI URL (default: WMM2025's)")
    mg.add_argument("--retrieved", help="ISO-8601 UTC time the zip was downloaded "
                    "(required with --zip; default: now)")
    mg.set_defaults(func=cmd_make_magmodel)

    t = sub.add_parser("make-terrain", help="build terrain packs from an HGT tile tree")
    t.add_argument("source", help="root of the HGT tile tree (e.g. .../glo30hgt)")
    t.add_argument("--edition", required=True, help="edition tag, e.g. 2024ed")
    t.add_argument("--regions", help="regions.yaml path (default: repo regions.yaml)")
    t.add_argument("--only", nargs="*", help="limit to these region keys")
    t.add_argument("--mosaic", action="store_true",
                   help="package the pre-built coarse mosaic (.mip/mosaic/) as "
                        "the single national terrain-mosaic pack (ignores --only)")
    t.add_argument("--out", default="work")
    t.add_argument("--url-base", default=_DEFAULT_URL_BASE)
    t.add_argument("--no-compress", action="store_true", help="store uncompressed (faster)")
    t.add_argument("-j", "--jobs", type=int, default=0,
                   help="region packs to build at once (default 0: one per core, "
                        "bounded by the scratch space under --out); the gate and "
                        "upload still take one pack at a time")
    t.add_argument("--upload", action="store_true",
                   help="upload to R2 + update the manifest, one pack at a time as "
                        "each finishes building")
    t.add_argument("--rm-uploaded", action="store_true",
                   help="delete each pack from --out once it is published")
    t.add_argument("--require-wmask", action="store_true",
                   help="refuse to upload a pack unless every mip/mosaic .hgt member "
                        "carries a .wmask sibling (pyEfis build_water_masks.py)")
    t.add_argument("--bucket", default="makerplane-data")
    t.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    t.add_argument("--origin", help="origin label for the test record: federal / "
                    "agency / community / user-supplied (default: make_terrain.TERRAIN_ORIGIN, agency)")
    t.add_argument("--note", action="append", metavar="CHECK_ID=TEXT",
                    help="build note for a check that warns, written by a person for this "
                         "edition ([PACK_ID:]CHECK_ID=TEXT; a warn without one refuses the publish)")
    t.add_argument("--notes-file", dest="notes_file",
                    help="build notes: a JSON object or KEY=TEXT lines, same keys as --note")
    t.add_argument("--sources", help="JSON file: the test record's sources[] array")
    t.add_argument("--pyefis-src", dest="pyefis_src",
                    help="pyEfis checkout's src/ for device acceptance "
                         "(default: PYEFIS_SRC_DIR, or PYEFIS_TOOLS_DIR/../src)")
    t.set_defaults(func=cmd_make_terrain)

    p = sub.add_parser("make-plates", help="fetch+build per-region d-TPP plate packs")
    p.add_argument("--edition", choices=("current", "next"), default="current",
                   help="AIRAC cycle relative to today (--date): the one in effect, or the "
                        "next, which the FAA posts about three weeks ahead")
    p.add_argument("--cycle", help="explicit AIRAC cycle (e.g. 2609); requires --effective/--expires")
    p.add_argument("--effective", help="ISO date, with --cycle")
    p.add_argument("--expires", help="ISO date, with --cycle")
    p.add_argument("--date", help="treat this ISO date as 'today' when auto-computing the cycle")
    p.add_argument("--work", default="work/plates", help="working dir for the metafile + PDF fetch")
    p.add_argument("--region", action="append",
                   help="build this region (repeatable; default: every US region)")
    p.add_argument("--only", nargs="*", help="limit to these region keys (as --region)")
    p.add_argument("-j", "--jobs", type=int, default=4, help="PDFs fetched at once")
    p.add_argument("--procedures-db", dest="procedures_db",
                   help="path to an already-built procedures-conus pack -- enables the "
                        "IAP georeferencing attempt (packtools/build/georef.py); omit to "
                        "skip it (every plate ships with no geo tag)")
    p.add_argument("--ourairports-cache", dest="ourairports_cache",
                   help="cache dir for the OurAirports region-join CSVs")
    p.add_argument("--out", default="work")
    p.add_argument("--url-base", default=_DEFAULT_URL_BASE)
    p.add_argument("--report", help="write a JSON build report (packs, sizes, sources) here")
    p.add_argument("--sign-test", action="store_true",
                   help="sign a test catalog with a throwaway key (never the production key)")
    p.add_argument("--upload-test", action="store_true",
                   help="upload the test build under R2 test-fixtures/plates/ (needs --sign-test)")
    p.add_argument("--upload", action="store_true",
                   help="gate each region and sign it into the live manifest")
    p.add_argument("--only-listed", action="store_true", dest="only_listed",
                   help="with --upload: skip a region the manifest has never listed "
                        "(the scheduled run; a first publish is a dispatch)")
    p.add_argument("--note", action="append", help="build note for a check that warns: ID=TEXT")
    p.add_argument("--notes-file", dest="notes_file",
                   help="build notes: a JSON object or KEY=TEXT lines, same keys as --note")
    p.add_argument("--builder-ref", action="append", dest="builder_ref",
                   help="NAME=SHA of a checkout the build used, for the record")
    p.add_argument("--pyefis-src", dest="pyefis_src",
                   help="pyEfis checkout's src/ for device acceptance "
                        "(default: PYEFIS_SRC_DIR, or PYEFIS_TOOLS_DIR/../src)")
    p.add_argument("--bucket", default="makerplane-data")
    p.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    p.set_defaults(func=cmd_make_plates)

    p = sub.add_parser("plates-prune", help="drop expired plates packs from the live "
                       "manifest, then the bucket (keeps each region's newest cycles)")
    p.add_argument("--keep", type=int, default=2,
                   help="newest cycles per region never pruned, expired or not")
    p.add_argument("--date", help="treat this ISO date as 'today'")
    p.add_argument("--bucket", default="makerplane-data")
    p.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    p.set_defaults(func=cmd_plates_prune)

    f = sub.add_parser("fetch-pack", help="download one published pack, verified "
                       "against the signed manifest (sha256 + signature)")
    f.add_argument("id", help="pack id, e.g. water-na")
    f.add_argument("--dest", required=True, help="cache dir; a matching copy is reused")
    f.add_argument("--manifest-url", default=_DEFAULT_URL_BASE.rsplit("/", 1)[0] + "/manifest.json")
    f.add_argument("--pub", default="keys/minisign.pub")
    f.add_argument("--date", help="select the edition current on this ISO date")
    f.set_defaults(func=cmd_fetch_pack)

    r = sub.add_parser("build-roads", help="fetch Geofabrik state road layers "
                       "+ build highways.sqlite (docs/roads.md)")
    r.add_argument("--states", default="conus",
                   help="'conus', or a comma list of Geofabrik state slugs")
    r.add_argument("--dest", default="highways.sqlite")
    r.add_argument("--cache-dir", default="work/geofabrik-roads")
    r.add_argument("--keep-zips", action="store_true",
                   help="don't delete state zips after extraction")
    r.set_defaults(func=cmd_build_roads)

    rv = sub.add_parser("build-rivers", help="fetch Geofabrik state GeoPackages, "
                        "build + rank rivers.sqlite (docs/rivers.md)")
    rv.add_argument("--states", default="conus",
                    help="'conus', or a comma list of Geofabrik state slugs")
    rv.add_argument("--dest", default="rivers.sqlite")
    rv.add_argument("--cache-dir", default="work/geofabrik-rivers")
    rv.add_argument("--keep-zips", action="store_true",
                    help="don't delete state bundles after extraction")
    rv.set_defaults(func=cmd_build_rivers)

    rep = sub.add_parser("report", help="write a pack's pack-report/1 test record, or "
                         "re-run its open checks with --check (docs/pack_report.md)")
    rep.add_argument("pack", nargs="?", help="the pack file")
    rep.add_argument("--check", action="store_true",
                     help="re-run the open checks and diff against the published record")
    rep.add_argument("--against", help="published report.json (path or URL) for --check; "
                     "default: look the pack up in the signed live manifest")
    rep.add_argument("--list-checks", action="store_true", help="print the check catalogue")
    rep.add_argument("--kind", choices=KINDS, help="with --list-checks: one kind only")
    rep.add_argument("--previous", help="previous edition: its pack file or its report.json")
    rep.add_argument("--first-edition", action="store_true",
                     help="declare that this id has no earlier edition; the only way a "
                          "blocking delta check may be not-run in a build record")
    rep.add_argument("--inputs", help="extracted upstream files, for schema_guard layers 1-3")
    rep.add_argument("--pyefis-src", dest="pyefis_src",
                     help="pyEfis checkout's src/ dir for device acceptance "
                          "(default: PYEFIS_SRC_DIR, or PYEFIS_TOOLS_DIR/../src)")
    rep.add_argument("--no-device", action="store_true", help="skip device acceptance")
    rep.add_argument("--terrain", action="append", metavar="SOURCE",
                     help="Copernicus terrain for XS-001/XS-002: a terrain pack, a directory "
                          "of <N44>/<N44W122>.hgt tiles, or a published pack's https URL "
                          "(read by range request). Repeatable")
    rep.add_argument("--airports", help="an airports/navdata pack: for TER-005 on a terrain "
                     "pack, and ASP-004 on an airspace pack")
    rep.add_argument("--golden-facts", dest="golden_facts",
                     help="golden facts file for GLD-001 (default: the packaged one)")
    rep.add_argument("--record", choices=("build", "retro", "rejected"), default="build")
    rep.add_argument("--origin", help="federal / agency / community / user-supplied "
                     "(default: by kind; required for terrain)")
    rep.add_argument("--sources", help="JSON file: the record's sources[] array")
    rep.add_argument("--note", action="append", metavar="CHECK_ID=TEXT",
                     help="build note for a check (a warn without one blocks a publish)")
    rep.add_argument("--notes-file", dest="notes_file",
                     help="build notes file, as make-terrain/build-pack --notes-file "
                          "takes it (CHECK or <pack id>:CHECK keys)")
    rep.add_argument("--builder-ref", action="append", metavar="NAME=SHA")
    rep.add_argument("--build-commit", help="makerplane-data commit (default: git HEAD)")
    rep.add_argument("--auspex", metavar="AUSPEX_JSON",
                     help="QA's pre-publish auspex section, carried verbatim into the record; "
                          "refused, with no record written, unless it matches the closed "
                          "schema in docs/pack_report.md")
    rep.add_argument("-o", "--out", help="output path (default: <id>-<cycle>.report.json)")
    rep.add_argument("--manifest-url", default=_DEFAULT_URL_BASE.rsplit("/", 1)[0] + "/manifest.json")
    rep.add_argument("--pub", default="keys/minisign.pub")
    rep.set_defaults(func=cmd_report)

    ra = sub.add_parser("report-audit", help="re-run report --check on every live pack "
                        "a hosted runner can hold; fail on any mismatch (BRF74)")
    ra.add_argument("--cache", default="work/audit", help="download dir (packs are deleted "
                    "after each check unless --keep)")
    ra.add_argument("--keep", action="store_true", help="keep the downloaded packs")
    ra.add_argument("--only", help="comma list of pack ids")
    ra.add_argument("--max-bytes", dest="max_bytes", type=int, default=1_000_000_000,
                    help="skip packs larger than this (default 1 GB)")
    ra.add_argument("--summary", help="append the markdown summary here "
                    "(default: $GITHUB_STEP_SUMMARY when set)")
    ra.add_argument("--pyefis-src", dest="pyefis_src",
                    help="pyEfis checkout's src/ for device acceptance "
                         "(default: PYEFIS_SRC_DIR, or PYEFIS_TOOLS_DIR/../src)")
    ra.add_argument("--no-device", action="store_true", help="skip device acceptance")
    ra.add_argument("--current-checks", dest="current_checks", action="store_true",
                    help="re-run every record with this checkout's checks, not those of the "
                         "commit that wrote it: would today's gate still accept the pack")
    ra.add_argument("--repo", default=".", help="git checkout holding the record commits "
                    "(needs full history; default: .)")
    ra.add_argument("--manifest-url", default=_DEFAULT_URL_BASE.rsplit("/", 1)[0] + "/manifest.json")
    ra.add_argument("--pub", default="keys/minisign.pub")
    ra.set_defaults(func=cmd_report_audit)

    dm = sub.add_parser("diffmap", help="per-state diff maps (OSM-002/OSM-006) for two "
                        "records of an OSM pack, as one HTML page")
    dm.add_argument("report", help="this edition's report.json (path or URL)")
    dm.add_argument("previous", help="the previous edition's report.json (path or URL)")
    dm.add_argument("-o", "--out", default="diffmap.html")
    dm.set_defaults(func=cmd_diffmap)

    wd = sub.add_parser("wmask-diff", help="diff a mask-only terrain re-edition against "
                        "the published pack it replaces (AER-4595)")
    wd.add_argument("staged", help="the staged pack (file or URL)")
    wd.add_argument("--against", required=True, help="the published pack (file or URL)")
    wd.add_argument("--border", action="append", default=[], metavar="TILE:LEVEL:EDGES",
                    help="edges of one tile's mip mask that must be all water, "
                         "e.g. N27W097:5:SE (repeatable)")
    wd.add_argument("--max-lost", type=int, help="fail if more water posts are lost")
    wd.add_argument("-j", "--jobs", type=int, default=16, help="parallel member reads")
    wd.set_defaults(func=cmd_wmask_diff)

    mc = sub.add_parser("make-charts", help="build per-region FAA VFR chart packs "
                        "(Sectional + TAC; SECT4; needs the [charts] extra); --upload "
                        "publishes them (SECT6)")
    mc.add_argument("--edition", choices=("current", "next"), default="next",
                    help="which VFR edition, relative to --date (default: next, the one "
                         "the FAA posts about 20 days ahead)")
    mc.add_argument("--date", help="treat this ISO date as today")
    mc.add_argument("--region", action="append",
                    help="region key, repeatable (default: the five US regions)")
    mc.add_argument("--charts", nargs="*",
                    help="only these sheets (name or file): a smoke build, tagged <cycle>-partial")
    mc.add_argument("--work", default="work/charts", help="download and scratch dir")
    mc.add_argument("--out", default="work", help="packs go to OUT/packs")
    mc.add_argument("-j", "--jobs", type=int, default=0, help="worker processes (0: one per core)")
    mc.add_argument("--keep-downloads", action="store_true",
                    help="keep each chart's zip and GeoTIFF after it is tiled")
    mc.add_argument("--report", help="write the build report (JSON) here")
    mc.add_argument("--sign-test", action="store_true",
                    help="sign a test catalog of the packs with a throwaway key")
    mc.add_argument("--upload-test", action="store_true",
                    help="upload packs + test catalog under R2 test-fixtures/charts/ (R2_* env)")
    mc.add_argument("--bucket", default="makerplane-data")
    mc.add_argument("--airports", help="airports pack (NASR, airports-conus) for the "
                    "registration check (SECT5; packtool fetch-pack airports-conus)")
    mc.add_argument("--skip-registration", action="store_true",
                    help="build without the registration check; the report says it did not run")
    mc.add_argument("--upload", action="store_true",
                    help="gate each pack, upload it and sign it into the live manifest "
                         "(R2_* env + the production key); regions already listed at this "
                         "edition are skipped")
    mc.add_argument("--url-base", default=_DEFAULT_URL_BASE)
    mc.add_argument("--sec", help="secret key file (or set MINISIGN_SECRET_KEY)")
    mc.add_argument("--note", action="append", metavar="CHECK_ID=TEXT",
                    help="build note for a check that warns, written by a person for this "
                         "edition ([PACK_ID:]CHECK_ID=TEXT; a warn without one refuses the publish)")
    mc.add_argument("--notes-file", dest="notes_file",
                    help="build notes: a JSON object or KEY=TEXT lines, same keys as --note")
    mc.add_argument("--builder-ref", action="append", metavar="NAME=SHA",
                    help="a builder checkout this run used, for the test record")
    mc.add_argument("--pyefis-src", dest="pyefis_src",
                    help="pyEfis checkout's src/ for device acceptance (ACC-001) "
                         "(default: PYEFIS_SRC_DIR, or PYEFIS_TOOLS_DIR/../src)")
    mc.add_argument("--pins", help="URL -> sha256 JSON (packtool chart-pins): a zip that "
                    "comes back as other bytes is fetched again, then refused (CHTPIN1)")
    mc.set_defaults(func=cmd_make_charts)

    cp = sub.add_parser("chart-pins", help="fetch each zip a chart build reads, once, and "
                        "write URL -> sha256 pins for make-charts --pins (CHTPIN1)")
    cp.add_argument("--edition", choices=("current", "next"), default="next")
    cp.add_argument("--date", help="treat this ISO date as today")
    cp.add_argument("--region", action="append",
                    help="region key, repeatable (default: the five US regions)")
    cp.add_argument("--charts", nargs="*", help="only these sheets (name or file)")
    cp.add_argument("--pin", action="append", metavar="URL=SHA256",
                    help="hold this zip to these bytes instead of fetching it (repeatable)")
    cp.add_argument("--given", help="JSON object of URL -> sha256, as --pin")
    cp.add_argument("--work", default="work/chart-pins", help="download scratch dir")
    cp.add_argument("--out", required=True, help="write the pins (JSON) here")
    cp.set_defaults(func=cmd_chart_pins)

    cr = sub.add_parser("chart-registration", help="measure a built charts pack's "
                        "registration: NASR airports against the tiles (SECT5)")
    cr.add_argument("pack", help="a charts-<region> pack")
    cr.add_argument("--airports", required=True, help="airports pack (NASR, airports-conus)")
    cr.add_argument("--json", help="write the per-chart measurements here")
    cr.set_defaults(func=cmd_chart_registration)

    rw = sub.add_parser("runway-profiles", help="add USGS 3DEP runway profiles to an "
                        "airports sqlite and compare them with NASR TDZE (SVSRWY2; "
                        "needs rasterio)")
    rw.add_argument("db", help="airports.sqlite as pyEfis build_airport_db.py writes it")
    rw.add_argument("--workers", type=int, default=8, help="tiles read in parallel")
    rw.add_argument("--check-only", action="store_true",
                    help="write nothing; compare the profiles already in the pack")
    rw.add_argument("--tdz-csv", help="write the per-end touchdown-zone comparison here")
    rw.set_defaults(func=cmd_runway_profiles)

    vc = sub.add_parser("vfr-crops", help="check an unpacked FAA Sectional/TAC edition "
                        "against the crop table (SECT3; needs rasterio)")
    vc.add_argument("edition", help="directory holding the edition's unzipped GeoTIFFs")
    vc.add_argument("--table", help="crop table (default: packtools/data/vfr_crops.yaml)")
    vc.set_defaults(func=cmd_vfr_crops)

    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
