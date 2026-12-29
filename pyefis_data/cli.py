# SPDX-License-Identifier: Apache-2.0
"""pyefis-data — the on-Pi navigation-data updater CLI.

    pyefis-data status [--json]      installed vs catalog; currency per pack
    pyefis-data catalog [--json]     every available pack (on-device picker view)
    pyefis-data sources [--json]     which sources are available (network/USB)
    pyefis-data drives  [--json]     candidate storage drives for the data root
    pyefis-data update [--dry-run]   pull stale packs, verify, atomic-swap
        [--only id,id] [--source dir]    install exactly this set / from USB
        [--root path]                    install to + persist this data root
    pyefis-data import <dir>         install from a USB stick (same verify path)
    pyefis-data verify [path]        check a manifest's signature
    pyefis-data notice [--json]      the software notice + acknowledgment history
    pyefis-data accept [--yes]       accept the notice (update/import require it)
    pyefis-data advisories [--json]  safety advisories that apply here (opt-in)
        [--enable | --disable] [--check]

The signing public key is embedded below so verification needs no file and
no network — the Pi trusts this key and nothing else. If the key is ever
rotated, ship a release that updates this constant.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from packtools import signing

from .config import Config
from .core import (Updater, detect_sources, disk_info, list_drives, used_bytes,
                   EXPIRED, EXPIRES, UPDATE, MISSING, UNKNOWN, ROLLBACK,
                   UNVERIFIED, PACK_UNVERIFIED)

# The keys this device trusts (CERT16). Defined in packtools.signing so the
# build side checks the live catalog against the same set (PACKSIG1); the
# rotation and revocation procedure is docs/signing_key.md.
PUBLIC_KEY = signing.PUBLIC_KEY
PUBLIC_KEYS = signing.PUBLIC_KEYS

# statuses that mean "the EFIS should annunciate" — also used for exit codes.
_ATTENTION = {EXPIRED, EXPIRES, UPDATE, MISSING, ROLLBACK, UNVERIFIED,
              PACK_UNVERIFIED}

# Exit code for a user-cancelled update (the on-device picker sends SIGTERM
# when the user taps Cancel on the progress screen). Distinct from the
# verification-error code (2) so the caller can tell "interrupted" from "broke".
CANCELED_RC = 130

# Exit code when the software notice has not been accepted for this version
# (no terminal to ask at, or the user declined). Nothing was installed.
NOTICE_RC = 3


def _software_args(args) -> dict | None:
    """``--software name=ver`` (repeatable) as a dict, or None (after printing
    why) when one is malformed."""
    extra = {}
    for item in getattr(args, "software", None) or []:
        name, sep, ver = item.partition("=")
        if not sep or not name or not ver:
            print(f"--software expects name=version, got {item!r}", file=sys.stderr)
            return None
        extra[name] = ver
    return extra


def _require_acceptance(args, up: Updater, trigger: str) -> int | None:
    """The install/update gate: proceed only once the software notice is
    accepted for this pyefis-data version, appending a record on each new
    accept. Returns None to proceed, or an exit code to stop. Runs before any
    selection is persisted or any pack fetched, so a decline changes nothing.

    Unattended runs (timer, USB import) never prompt: they proceed on a
    recorded accept and otherwise stop. A caller that displayed the notice
    itself (the pyEfis installer or picker) passes --accept-notice. A bench
    unit (``bench_auto_accept: true``) never waits on a person: it accepts
    automatically, once per pyefis-data version, recorded as ``via: bench``."""
    from . import acknowledge as ack
    extra = _software_args(args)
    if extra is None:
        return 2
    path = ack.default_log_path()
    via = None
    if getattr(args, "accept_notice", False):
        via = "caller"
    elif ack.find_acceptance(path=path) is not None:
        return None
    elif up.config.bench_auto_accept:
        if ack.find_acceptance(path=path, include_bench=True) is not None:
            return None
        via = ack.BENCH_VIA
    elif sys.stdin.isatty():
        if not ack.prompt(sys.stdin, sys.stdout):
            print("notice not accepted; nothing installed", file=sys.stderr)
            return NOTICE_RC
        via = "tty"
    else:
        if getattr(args, "progress", False):
            print(json.dumps({"event": "notice_required", "notice": ack.NOTICE_TEXT,
                              "notice_id": ack.NOTICE_ID}), flush=True)
        print(f"{ack.NOTICE_TEXT}\n\nThis notice has not been accepted for "
              f"pyefis-data {ack.__version__}. Run `pyefis-data accept` at a "
              f"terminal; nothing installed.", file=sys.stderr)
        return NOTICE_RC
    rec = ack.make_record(via=via, trigger=trigger,
                          software=ack.software_versions(extra),
                          packs=ack.pack_versions(up.inventory))
    try:
        ack.append_record(rec, path)
    except Exception as e:
        print(f"could not record the acknowledgment at {path}: {e}; "
              f"nothing installed", file=sys.stderr)
        return 2
    if via == ack.BENCH_VIA:
        print(f"notice auto-accepted (bench unit); recorded in {path}", file=sys.stderr)
    else:
        print(f"notice accepted; recorded in {path}", file=sys.stderr)
    if via == "tty":
        print("\n" + _adv_disclosure(), file=sys.stderr)
    return None


class UpdateCancelled(Exception):
    """Raised from the SIGTERM handler to unwind a running update. Module-level
    so the cancel path is testable without delivering a real signal."""


def _cleanup_staging(up: Updater) -> None:
    """Drop any partial download left in staging/ by an interrupted update —
    both the final ``*.pack`` name and the in-flight ``*.pack.part`` the fetcher
    streams to (packtools.fetch downloads to ``dest.suffix + '.part'``).
    Best-effort: installed data lives elsewhere and is never touched here, so a
    failure to clean is harmless (the next update overwrites the partial)."""
    try:
        staging = up.config.root / "staging"
        for f in staging.glob("*.pack*"):
            if f.is_file():
                f.unlink(missing_ok=True)
    except Exception:
        pass


def _updater(args, *, override: dict | None = None) -> Updater:
    cfg = Config.load(args.config)
    if getattr(args, "base_url", None):
        cfg = _replace(cfg, base_url=args.base_url)
    if getattr(args, "root", None):
        cfg = _replace(cfg, root=Path(args.root))
    if override:
        cfg = _replace(cfg, **override)
    # --source <dir>: read the catalog + packs from a USB stick / local dir
    # instead of the network (same verified manifest contract).
    remote = None
    src = getattr(args, "source", None)
    if src:
        from .core import LocalDirRemote
        remote = LocalDirRemote(Path(src))
    # --json: stdout carries one JSON document the picker parses, so the
    # updater's log lines (the offline fallback, a refused catalog) go to
    # stderr instead of in front of it.
    log = (lambda m: print(m, file=sys.stderr)) if getattr(args, "json", False) else print
    return Updater(cfg, PUBLIC_KEYS, remote=remote, log=log,
                   allow_rollback=getattr(args, "allow_rollback", False))


def _rollback_dry_run(args) -> bool:
    """--allow-rollback with --dry-run is refused: the fetch itself makes the
    older manifest the cached baseline, so a "dry" run would roll back."""
    if getattr(args, "allow_rollback", False) and args.dry_run:
        print("--allow-rollback cannot be combined with --dry-run: accepting "
              "the older catalog is itself the change", file=sys.stderr)
        return True
    return False


def _report_refusal(up) -> bool:
    """Print why an older or unverifiable manifest was refused (nothing was
    installed from it) and, for an older one, how to roll back on purpose.
    True when there was a refusal."""
    u = up.unverified
    if u:
        print(f"REFUSED: the offered catalog failed its signature check ({u['error']}); "
              f"nothing installed, current data left untouched, kept the verified "
              f"catalog generated {u['cached']}.", file=sys.stderr)
        return True
    r = up.rollback_refused
    if not r:
        return False
    print(f"REFUSED: the offered catalog (generated {r['offered']}) is older than "
          f"the one this device already trusts ({r['cached']}); nothing installed, "
          "current data left untouched. To roll back deliberately, rerun with "
          "--allow-rollback (logged to rollback.log in the data root).",
          file=sys.stderr)
    return True


def _fmt_bytes(n: int) -> str:
    if not n:
        return "-"
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f}G"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.0f}M"
    if n >= 1 << 10:
        return f"{n / (1 << 10):.0f}K"
    return f"{n}B"


def _replace(cfg: Config, **kw) -> Config:
    from dataclasses import replace
    return replace(cfg, **kw)


_SEV_RANK = {"none": 0, "white": 1, "amber": 2}


def _status_doc(up, software: dict | None = None) -> dict:
    from . import advisories as adv
    from . import build, panel_change
    rows = up.status()
    worst = max((r.severity for r in rows), key=lambda s: _SEV_RANK.get(s, 1), default="none")
    return {
        "ok": True,
        "generated": up.manifest_generated,
        "worst": worst,
        "any_attention": any(r.status in _ATTENTION for r in rows),
        "rollback_refused": up.rollback_refused,
        "unverified": up.unverified,
        "packs": [r.as_dict() for r in rows],
        "advisories": adv.report(up.config, up.public_key, up.inventory, software),
        "panel_change": panel_change.report(),
        "updater": build.report(),
    }


def _check_advisories(up, remote, software: dict | None) -> None:
    """After an update or import: fetch + verify the advisory feed when the
    channel is on, and print what applies. Never changes the exit code and
    never raises; an empty feed prints nothing."""
    from . import advisories as adv
    if not up.config.advisories:
        return
    try:
        adv.check(up.config, up.public_key, remote or up.remote,
                  log=lambda m: print(m, file=sys.stderr))
        for line in adv.lines(adv.report(up.config, up.public_key, up.inventory, software)):
            print(line)
    except Exception as e:
        print(f"advisories: check failed ({type(e).__name__})", file=sys.stderr)


def _write_status_json(doc: dict, path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.replace(tmp, out)            # atomic: the EFIS never sees a half-written file
    return out


def cmd_status(args) -> int:
    up = _updater(args)
    try:
        doc = _status_doc(up)
    except Exception as e:
        if args.json:
            from . import build
            print(json.dumps({"ok": False, "error": str(e), "packs": [],
                              "updater": build.report()}))
        else:
            print(f"ERROR: could not read catalog: {e}", file=sys.stderr)
        return 2
    if args.json:
        if args.out:
            from .config import default_status_path
            out = default_status_path() if args.out is True else Path(args.out)
            print(f"wrote {_write_status_json(doc, out)}")
        else:
            print(json.dumps(doc, indent=2))
    else:
        for p in doc["packs"]:
            mark = {"amber": "!", "white": "*", "none": " "}.get(p["severity"], " ")
            print(f" {mark} {p['name']:<24} {p['status']:<18} {p['detail']}")
        for line in _panel_lines(doc.get("panel_change") or {}):
            print(f" ! {line}")
    return 0


def _panel_lines(block: dict) -> list[str]:
    from . import panel_change
    return panel_change.lines(block) if block.get("pending") else []


def cmd_catalog(args) -> int:
    """List every available pack (the full catalog the on-device picker shows),
    from the network or a USB dir (--source). ``tracked`` marks the current
    data.yaml selection so the picker can pre-check it."""
    up = _updater(args)
    try:
        rows = up.catalog()
    except Exception as e:
        if args.json:
            print(json.dumps({"ok": False, "error": str(e), "packs": []}))
        else:
            print(f"ERROR: could not read catalog: {e}", file=sys.stderr)
        return 2
    # used_bytes is the measured on-disk total (du -s semantics, staging/ left
    # out): neighbouring terrain packs share tiles, so summing the rows reads high.
    storage = {**disk_info(up.config.root), "used_bytes": used_bytes(up.config.root)}
    doc = {"ok": True, "generated": up.manifest_generated, "packs": rows,
           "storage": storage}
    if args.json:
        print(json.dumps(doc, indent=2))
    else:
        st = doc["storage"]
        if st.get("free_bytes") is not None:
            used = (f", {_fmt_bytes(st['used_bytes'])} installed"
                    if st.get("used_bytes") is not None else "")
            print(f" storage: {st['root']}  ({_fmt_bytes(st['free_bytes'])} free "
                  f"of {_fmt_bytes(st['total_bytes'])}{used})")
        for p in rows:
            mark = "x" if p["tracked"] else ("+" if p["installed"] else " ")
            label = p["name"]
            if p.get("regions"):                  # disambiguate per-region packs (terrain)
                label += " " + ",".join(p["regions"])
            print(f" [{mark}] {label:<32} {p['kind']:<10} "
                  f"{_fmt_bytes(p['bytes']):>7}  {p['status']}")
    return 0


def cmd_sources(args) -> int:
    """Report available update sources (network reachable? USB drives with data
    present?) so the on-device Update flow can offer a choice or fail cleanly."""
    cfg = Config.load(args.config)
    if getattr(args, "base_url", None):
        cfg = _replace(cfg, base_url=args.base_url)
    info = detect_sources(cfg)
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print(f" network: {'yes' if info['network'] else 'no'}")
        print(f" usb:     {', '.join(info['usb']) if info['usb'] else 'none'}")
    return 0


def cmd_drives(args) -> int:
    """List candidate storage drives (where the data root can live) for the
    picker's storage chooser."""
    drives = list_drives()
    if args.json:
        print(json.dumps({"drives": drives}, indent=2))
    else:
        for d in drives:
            tag = "USB" if d["removable"] else "fixed"
            print(f" {d['mount']:<28} {tag:<5} "
                  f"{_fmt_bytes(d['free_bytes'])} free of {_fmt_bytes(d['total_bytes'])}")
    return 0


def cmd_update(args) -> int:
    # --only id,id,...: install exactly this selection and persist it to
    # data.yaml so the next auto-update tracks the same set (the on-device
    # picker uses this; it turns the picker into the yaml editor). A --root
    # given alongside --only is also persisted (the picker's storage chooser).
    # --scheduled: this run is the daily timer's (pyefis-data.service). With
    # `auto_update: false` in data.yaml it installs nothing and exits 0; an
    # update a person starts (no --scheduled) always runs (#196).
    if getattr(args, "scheduled", False) and not Config.load(args.config).auto_update:
        print("auto_update is off in data.yaml; scheduled update skipped")
        return 0
    if _rollback_dry_run(args):
        return 2
    if not args.dry_run:
        rc = _require_acceptance(args, _updater(args), "update")
        if rc is not None:
            return rc
    override = None
    only = getattr(args, "only", None)
    if only is not None:
        ids = tuple(s.strip() for s in only.split(",") if s.strip())
        override = {"packs": ids, "track_kinds": (), "regions": ()}
        if not args.dry_run:
            from .config import write_config
            updates = {"packs": list(ids), "track_kinds": [], "regions": []}
            if getattr(args, "root", None):
                updates["root"] = args.root
            saved = write_config(args.config, updates)
            print(f"saved selection ({len(ids)} pack(s)) to {saved}")
    up = _updater(args, override=override)
    progress = getattr(args, "progress", False)
    if progress:
        # Emit one JSON object per line; the on-device picker parses these to
        # drive its progress bar. Human runs omit --progress and stay quiet.
        up.progress = lambda ev: print(json.dumps(ev), flush=True)

    # Graceful cancel: the on-device picker sends SIGTERM when the user taps
    # Cancel on the progress screen. Turn it into a clean unwind -- abort the
    # (possibly mid-download) update, drop the partial staging file, and exit
    # without a traceback. Installed data is never at risk: downloads land in
    # staging/ and only an atomic rename + symlink flip make them current, so an
    # interrupted download leaves the previous data fully intact. The handler is
    # only meaningful in the main thread; install it just for this call.
    import signal
    def _on_term(_signum, _frame):
        raise UpdateCancelled()
    try:
        prev_term = signal.signal(signal.SIGTERM, _on_term)
    except (ValueError, OSError):
        prev_term = None                  # not main thread / unsupported platform
    try:
        rows = up.update(dry_run=args.dry_run)
    except UpdateCancelled:
        _cleanup_staging(up)
        if progress:
            print(json.dumps({"event": "canceled"}), flush=True)
        print("update canceled; current data left untouched", file=sys.stderr)
        return CANCELED_RC
    finally:
        if prev_term is not None:
            signal.signal(signal.SIGTERM, prev_term)
    for r in rows:
        print(f"  {r.pack_id:<22} {r.status:<18} {r.detail}")
    software = _software_args(args) or None
    if not args.dry_run:
        _check_advisories(up, None, software)
    # Refresh the status JSON the EFIS reads, so the boot screen / DATA flag
    # reflect the result of this update (this is why a manual Update on the
    # device flips amber -> green without a separate `status` call).
    if not args.dry_run:
        try:
            from .config import default_status_path
            _write_status_json(_status_doc(up, software), default_status_path())
        except Exception as e:
            print(f"(could not refresh status.json: {e})", file=sys.stderr)
    if _report_refusal(up):
        return 2
    if up.errors:
        print(f"FAILED: {len(up.errors)} pack error(s); current data left untouched",
              file=sys.stderr)
        return 2
    return 0


def cmd_import(args) -> int:
    if _rollback_dry_run(args):
        return 2
    up = _updater(args)
    src = Path(args.path)
    if not (src / "manifest.json").exists():
        print(f"no manifest.json under {src}", file=sys.stderr)
        return 2
    if not args.dry_run:
        rc = _require_acceptance(args, up, "import")
        if rc is not None:
            return rc
    rows = up.import_dir(src, dry_run=args.dry_run)
    for r in rows:
        print(f"  {r.pack_id:<22} {r.status:<18} {r.detail}")
    if not args.dry_run:
        from .core import LocalDirRemote
        _check_advisories(up, LocalDirRemote(src), _software_args(args) or None)
    if _report_refusal(up):
        return 2
    return 2 if up.errors else 0


def cmd_verify(args) -> int:
    if args.path:
        p = Path(args.path)
        sig = p.with_name(p.name + ".minisig")
        try:
            trusted = signing.verify(p.read_bytes(), sig.read_text("ascii"), PUBLIC_KEYS)
        except Exception as e:
            print(f"INVALID: {e}", file=sys.stderr)
            return 2
        print(f"OK  (trusted comment: {trusted!r})")
        return 0
    # no path: fetch + verify the live manifest
    up = _updater(args)
    try:
        m = up.fetch_manifest()
    except Exception as e:
        print(f"INVALID or unreachable: {e}", file=sys.stderr)
        return 2
    if up.unverified:
        # fetch_manifest kept the verified cache; the offered one is bad.
        print(f"INVALID: {up.unverified['error']} (the cached catalog "
              f"{up.unverified['cached']} still verifies)", file=sys.stderr)
        return 2
    print(f"OK  signature valid; {len(m.packs)} pack(s); generated {m.generated}")
    return 0


def cmd_notice(args) -> int:
    """Print the software notice and the acknowledgment history (the pyEfis
    About screen and startup banner read --json)."""
    from . import acknowledge as ack
    path = ack.default_log_path()
    records = ack.read_records(path)
    current = ack.find_acceptance(path=path)
    bench = Config.load(args.config).bench_auto_accept
    bench_rec = ack.find_acceptance(path=path, include_bench=True) if bench else None
    if args.json:
        # `accepted` is a person's accept only; a bench auto-accept is reported
        # separately so no reader mistakes it for one.
        print(json.dumps({
            "notice_id": ack.NOTICE_ID, "notice_sha256": ack.NOTICE_SHA256,
            "notice": ack.NOTICE_TEXT, "software": ack.software_versions(),
            "accepted": current is not None, "bench_auto_accept": bench,
            "advisory_disclosure": _adv_disclosure(),
            "log": str(path), "records": records}, indent=2))
        return 0
    print(ack.NOTICE_TEXT + "\n")
    if current:
        print(f"accepted for pyefis-data {ack.__version__} on {current['timestamp']} "
              f"by {current['user']}@{current['host']}")
    elif bench_rec:
        print(f"auto-accepted for pyefis-data {ack.__version__} on "
              f"{bench_rec['timestamp']} (bench unit; not a pilot's accept)")
    else:
        print(f"not yet accepted for pyefis-data {ack.__version__}")
    print(f"{len(records)} acknowledgment record(s) in {path}")
    return 0


def _adv_disclosure() -> str:
    from . import advisories as adv
    return adv.DISCLOSURE


def cmd_advisories(args) -> int:
    """Show the safety advisories that apply to this device, from the last
    verified feed (BACKLOG L5). --enable/--disable switch the opt-in channel
    in data.yaml; --check fetches the feed now. Exit 0 whether or not any
    advisory applies; 2 only when the setting cannot be written."""
    from . import advisories as adv
    from .config import write_config
    if args.enable or args.disable:
        on = bool(args.enable)
        try:
            saved = write_config(args.config, {"advisories": on})
        except Exception as e:
            print(f"could not write data.yaml: {e}", file=sys.stderr)
            return 2
        if on:
            print(adv.DISCLOSURE + "\n")
        print(f"safety advisories {'on' if on else 'off'}; saved to {saved}")
        if not on:
            return 0
    up = _updater(args)
    software = _software_args(args)
    if software is None:
        return 2
    if args.check or args.enable:
        adv.check(up.config, up.public_key, up.remote,
                  log=lambda m: print(m, file=sys.stderr))
    block = adv.report(up.config, up.public_key, up.inventory, software or None)
    if args.json:
        print(json.dumps(block, indent=2))
        return 0
    if not block["enabled"]:
        print("safety advisories are off (turn on: pyefis-data advisories --enable)")
        return 0
    out = adv.lines(block)
    if out:
        print("\n".join(out))
    elif block.get("sequence") is None:
        print("no verified advisory feed on this device yet; nothing checked")
    else:
        print("no safety advisories apply to this device")
    if block.get("error"):
        print(f"(last check: {block['error']})", file=sys.stderr)
    elif block.get("checked"):
        print(f"(feed sequence {block['sequence']}, checked {block['checked']})")
    return 0


def cmd_accept(args) -> int:
    """Record an accept of the software notice. At a terminal it shows the
    notice and asks; --yes is for a caller (the pyEfis installer or picker)
    that has displayed the full notice itself and collected the accept."""
    from . import acknowledge as ack
    from .core import Inventory
    extra = _software_args(args)
    if extra is None:
        return 2
    if args.yes:
        via = "caller"
    elif sys.stdin.isatty():
        if not ack.prompt(sys.stdin, sys.stdout):
            print("notice not accepted", file=sys.stderr)
            return NOTICE_RC
        via = "tty"
    else:
        print("no terminal to show the notice on; a caller that displayed it "
              "itself passes --yes", file=sys.stderr)
        return NOTICE_RC
    cfg = Config.load(args.config)
    if getattr(args, "root", None):
        cfg = _replace(cfg, root=Path(args.root))
    rec = ack.make_record(
        via=via, trigger=args.trigger, software=ack.software_versions(extra),
        packs=ack.pack_versions(Inventory.load(cfg.root / "installed.json")))
    try:
        path = ack.append_record(rec)
    except Exception as e:
        print(f"could not record the acknowledgment: {e}", file=sys.stderr)
        return 2
    print(f"notice accepted; recorded in {path}")
    if via == "tty":
        print("\n" + _adv_disclosure())
    return 0


def cmd_pair(args) -> int:
    """Redeem a one-time claim code (shown in the configurator dashboard) for a
    long-lived device token, and persist it to data.yaml so subsequent config
    pulls authenticate as this device (#65)."""
    import urllib.error
    import urllib.request

    cfg = Config.load(args.config)
    base = (getattr(args, "configurator_url", None) or cfg.configurator_url).rstrip("/")
    code = args.code.strip().upper()
    body = json.dumps({"claim_code": code}).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/device/pair", data=body, method="POST",
        headers={
            "content-type": "application/json",
            # A real UA: Cloudflare's edge 403s the default "Python-urllib/*".
            "user-agent": "pyefis-data/0.1 (+https://github.com/billmallard/makerplane-data)",
        })
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", str(e))
        except Exception:
            msg = str(e)
        print(f"pairing failed: {msg}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"pairing failed: {e}", file=sys.stderr)
        return 2

    token = data.get("device_token")
    if not token:
        print("pairing failed: no token returned", file=sys.stderr)
        return 2
    from .config import write_config
    saved = write_config(args.config, {
        "configurator_url": base,
        "device_token": token,
        "device_id": data.get("device_id"),
    })
    print(f"paired as '{data.get('name')}' (device {data.get('device_id')}); "
          f"token saved to {saved}")
    return 0


def _restart_fixgw_reported(config_pull) -> None:
    """Restart fix-gateway after its config changed; a failure is reported,
    never fatal (the panel is pyEfis's, not fix-gateway's). Maintenance mode
    only -- the caller checks."""
    ok = config_pull.restart_fixgw()
    if ok:
        print("restarted fix-gateway")
    elif ok is None:
        print("no fix-gateway service found to restart; restart it to apply "
              "its new config", file=sys.stderr)
    else:
        print("could not restart fix-gateway; restart it to apply its new "
              "config", file=sys.stderr)


_MAINTENANCE_HINT = ("on the ground, run `pyefis-data config-pull --maintenance` "
                     "to apply it")


def _report_aircraft_ini(ini: dict) -> None:
    sha = (ini.get("sha256") or "")[:12]
    if "IAS.Vg" in (ini.get("omitted") or []):
        print("aircraft.ini: left out IAS.Vg (best-glide speed): this fix-gateway has no "
              "Vg aux (it predates GLIDE2) and would refuse the whole file on it, so the "
              "glide ring reads NO PERF. Update fix-gateway; the next profile change "
              "pulled in maintenance mode installs the line", file=sys.stderr)
    if ini.get("skipped"):
        print(f"aircraft.ini not installed: {ini['skipped']}", file=sys.stderr)
    elif ini.get("state") == "installed":
        print(f"installed aircraft.ini (sha256 {sha}) in fix-gateway's init_data, "
              f"listed last in default.yaml")
        if ini.get("tanks"):
            print(f"raised fix-gateway's fuel tank count to {ini['tanks']} (t)")
        if ini.get("cylinders"):
            print(f"set fix-gateway's cylinder count to {ini['cylinders']} (c)")
        if ini.get("variables_restored"):
            print("fix-gateway variables.yaml: back to its shipped copy, which fix-gateway "
                  "updates again (its counts kept in preferences.yaml.custom)")
        kept = ini.get("cylinders_kept")
        if kept:
            print(f"kept fix-gateway's cylinder count at {kept['c']} (the profile has "
                  f"{kept['profile']}): this fix-gateway would fail on a plugin write "
                  f"past the lower count. Update fix-gateway, then run "
                  f"`pyefis-data config-pull --maintenance` again", file=sys.stderr)
    if ini.get("state") == "pending":
        print(f"aircraft.ini (sha256 {sha}) is staged; fix-gateway restarts only in "
              f"maintenance mode -- {_MAINTENANCE_HINT}", file=sys.stderr)


def _report_glide(gl: dict) -> None:
    if gl.get("skipped"):
        print(f"fix-gateway glide numbers not written: {gl['skipped']}", file=sys.stderr)
    elif gl.get("changed"):
        g = gl.get("glide") or {}
        print("fix-gateway glide numbers: " + (", ".join(f"{k} {v}" for k, v in g.items())
                                               or "removed"))


def _report_vs_limits(vl: dict) -> None:
    if vl.get("skipped"):
        print(f"fix-gateway autopilot limits not written: {vl['skipped']}", file=sys.stderr)
    elif vl.get("changed"):
        v = vl.get("vs_limits") or {}
        print("fix-gateway autopilot limits: " + (", ".join(f"{k} {n}" for k, n in v.items())
                                                  or "removed"))


def _report_fuel(fu: dict) -> None:
    if fu.get("skipped"):
        print(f"fix-gateway cruise numbers not written: {fu['skipped']}", file=sys.stderr)
    elif fu.get("changed"):
        f = fu.get("fuel") or {}
        print("fix-gateway cruise numbers: " + (", ".join(f"{k} {v}" for k, v in f.items())
                                                or "removed"))


def _report_intercom(ic: dict) -> None:
    n, mixer = ic.get("stations"), ic.get("mixer")
    if ic.get("aux_duck_db") is not None:
        mixer = f"{mixer}, AUX duck {ic['aux_duck_db']} dB"
    if ic.get("skipped"):
        print(f"intercom not applied: {ic['skipped']}", file=sys.stderr)
    elif ic.get("state") == "installed" and ic.get("changed"):
        print(f"intercom: fix-gateway's audio plugin on, {n} headset stations "
              f"(variables: h), mixer {mixer}")
    elif ic.get("state") == "removed" and ic.get("changed"):
        print("intercom: removed from the profile; fix-gateway's audio plugin off")
    if ic.get("warning"):
        print(f"intercom: {ic['warning']}", file=sys.stderr)
    if ic.get("state") == "pending":
        what = (f"{n} headset stations, mixer {mixer}" if n is not None
                else "turning the audio plugin off")
        print(f"intercom ({what}) is staged; fix-gateway restarts only in "
              f"maintenance mode -- {_MAINTENANCE_HINT}", file=sys.stderr)


def _report_xpdr(xp: dict) -> None:
    code = xp.get("vfr_code")
    if xp.get("skipped"):
        print(f"transponder VFR code not applied: {xp['skipped']}", file=sys.stderr)
    elif xp.get("state") == "installed" and xp.get("changed"):
        print(f"transponder: the VFR key sets {code} (vfr_code in fix-gateway's "
              "connections/xplane.yaml)")
    elif xp.get("state") == "removed" and xp.get("changed"):
        print("transponder: VFR code removed from the profile; the line it replaced "
              "is back")
    if xp.get("warning"):
        print(f"transponder: {xp['warning']}", file=sys.stderr)
    if xp.get("state") == "pending":
        what = f"VFR code {code}" if code is not None else "putting the VFR code back"
        print(f"transponder ({what}) is staged; fix-gateway restarts only in "
              f"maintenance mode -- {_MAINTENANCE_HINT}", file=sys.stderr)


def _report_tfcnet(tn: dict) -> None:
    what = None
    if tn.get("provider") is not None:
        what = (f"{tn['provider']}, {tn['radius_nm']} nm"
                + (", with your key" if tn.get("key") else ""))
    if tn.get("skipped"):
        print(f"internet traffic not applied: {tn['skipped']}", file=sys.stderr)
    elif tn.get("state") == "installed" and tn.get("changed"):
        print(f"internet traffic: fix-gateway's tfcnet plugin on ({what})")
        if tn.get("include_added"):
            print("internet traffic: added TFCNET_CONFIG to fix-gateway's default.yaml, "
                  "which it no longer updates")
    elif tn.get("state") == "removed" and tn.get("changed"):
        print("internet traffic: off in the profile; fix-gateway's tfcnet plugin off")
    if tn.get("warning"):
        print(f"internet traffic: {tn['warning']}", file=sys.stderr)
    if tn.get("state") == "pending":
        print(f"internet traffic ({what or 'turning it off'}) is staged; fix-gateway "
              f"restarts only in maintenance mode -- {_MAINTENANCE_HINT}", file=sys.stderr)


def _restart_fixgw_checked(config_pull) -> bool:
    """Maintenance mode: restart fix-gateway and check it stays up. If it does
    not, put its previous files back and restart it on those. False when
    fix-gateway did not take the new config; the caller then leaves pyEfis
    alone (PULLORD1): pyEfis subscribes to fix-gateway's keys when it starts,
    so one started against the old gateway shows every new key as failed."""
    res = config_pull.restart_fixgw_and_verify()
    if res == config_pull.RESTART_OK:
        print("restarted fix-gateway -- it is up")
        return True
    if res is None:
        print("no fix-gateway service found to restart; restart it to apply "
              "its new config", file=sys.stderr)
        return True
    if res == config_pull.RESTART_FAILED:
        print("could not restart fix-gateway, so pyEfis was not restarted either: "
              "it would start against the old gateway and show any new keys as "
              "failed. The new config is staged; restart fix-gateway, then pyEfis, "
              "to apply it (a system fixgw.service needs the polkit rule in "
              "pyefis_data/systemd/)", file=sys.stderr)
        return False
    print("fix-gateway did not stay up on its new config; putting its previous "
          "files back", file=sys.stderr)
    if config_pull.rollback_fixgw():
        again = config_pull.restart_fixgw_and_verify()
        print("fix-gateway is up on its previous config" if again == config_pull.RESTART_OK
              else "fix-gateway is still not up -- check `systemctl status fixgw` "
                   "(or `systemctl --user status fixgw`)",
              file=sys.stderr)
    print("pyEfis was not restarted: fix-gateway refused the new config, and pyEfis "
          "would show its new keys as failed", file=sys.stderr)
    return False


def _restart_pyefis_after_fixgw(config_pull, scope) -> int:
    """An up-to-date pull that restarted fix-gateway on new files: restart
    pyEfis after it, so it subscribes to any keys the gateway now has
    (PULLORD1). The panel did not change, so there is nothing to roll back."""
    outcome = config_pull.restart_and_verify(scope=scope)
    if outcome == config_pull.RESTART_OK:
        print("restarted pyEfis -- panel is up")
        return 0
    if outcome == config_pull.RESTART_FAILED:
        print("could not restart pyEfis automatically (its systemd service was "
              "unreachable); restart it to pick up fix-gateway's new keys",
              file=sys.stderr)
    else:
        print("pyEfis did not come back up cleanly after the fix-gateway restart; "
              "check its log", file=sys.stderr)
    return 1


def _report_hand_back(res: dict) -> None:
    if res.get("changed"):
        kept = ", ".join(f"{k}: {n}" for k, n in res.get("counts", {}).items())
        print("fix-gateway variables.yaml: back to its shipped copy, which fix-gateway "
              "updates again" + (f" ({kept} kept in preferences.yaml.custom)" if kept else ""))
    elif res.get("skipped"):
        print(f"fix-gateway variables.yaml: left edited ({res['skipped']})", file=sys.stderr)


def _pending_ini_step(config_pull, maintenance: bool, no_restart: bool,
                      scope: str | None = None) -> int:
    """On a pull that changed nothing: install an intercom change and an
    aircraft.ini an earlier pull staged, and hand an edited variables.yaml
    back to fix-gateway (AER-7525), if this is maintenance mode, then restart
    fix-gateway and pyEfis after it. 0 unless fix-gateway refused one or a
    restart failed."""
    staged = config_pull.pending_intercom()
    staged_xp = config_pull.pending_xpdr()
    staged_tn = config_pull.pending_tfcnet()
    if config_pull.pending_ini() is None and staged is None and staged_xp is None \
            and staged_tn is None \
            and not (maintenance and config_pull.variables_to_hand_back()):
        return 0
    if not maintenance:
        if staged is not None:
            _report_intercom({"state": "pending", **{k: v for k, v in staged.items() if k != "off"}})
        if staged_xp is not None:
            _report_xpdr({"state": "pending", **{k: v for k, v in staged_xp.items() if k != "off"}})
        if staged_tn is not None:
            _report_tfcnet({"state": "pending", **config_pull._tfcnet_public(staged_tn)})
        if config_pull.pending_ini() is not None:
            _report_aircraft_ini({"state": "pending", "sha256": config_pull.pending_ini()})
        return 0
    config_pull.snapshot()
    # The intercom first: the aircraft.ini dry run builds the database on h.
    ic = config_pull.install_pending_intercom()
    _report_intercom(ic)
    xp = config_pull.install_pending_xpdr()
    _report_xpdr(xp)
    tn = config_pull.install_pending_tfcnet()
    _report_tfcnet(tn)
    ini = config_pull.install_pending_ini()
    _report_aircraft_ini(ini)
    back = config_pull.hand_back_variables()
    _report_hand_back(back)
    if not (ini.get("changed") or ic.get("changed") or xp.get("changed") or tn.get("changed")
            or back.get("changed")):
        return 1 if (ini.get("skipped") or ic.get("skipped") or xp.get("skipped")
                     or tn.get("skipped")) else 0
    if no_restart:
        print("(skipped fix-gateway restart; --no-restart) restart it, then pyEfis, "
              "to apply its new config")
        return 0
    if not _restart_fixgw_checked(config_pull):
        return 1
    return _restart_pyefis_after_fixgw(config_pull, scope)


def cmd_config_pull(args) -> int:
    """Pull this device's panel config from the configurator and install it,
    then restart pyEfis (#65 P3).

    fix-gateway is restarted only with --maintenance: the aircraft is on the
    ground and a person said so (AVI-CON-4; Bill's ruling, AER-5973). Without
    it a served aircraft.ini (ACINI1), intercom section (AUD3),
    transponder VFR code (XPDR4) and internet traffic settings (TFCNET7) are
    staged, not installed."""
    import time
    from . import config_pull
    maintenance = bool(getattr(args, "maintenance", False))
    cfg = Config.load(args.config)
    if getattr(args, "configurator_url", None):
        cfg = _replace(cfg, configurator_url=args.configurator_url)

    # On boot the network may not be up yet: the boot service can fire seconds
    # into boot, before NetworkManager finishes -- and a systemd *user* unit
    # can't usefully order against the system network-online.target, so the
    # ordering in the unit is inert. With --wait-online, retry a transient fetch
    # failure (DNS "name resolution", connection refused, timeout) until the
    # network comes up or the deadline passes, so a power-cycle reliably pulls.
    # Default 0 = manual runs fail fast; non-error statuses never loop.
    wait_online = max(0, int(getattr(args, "wait_online", 0) or 0))
    deadline = time.monotonic() + wait_online
    waited = False
    while True:
        res = config_pull.fetch_config(cfg)
        status, version, text = res[:3]
        etag = res[3] if len(res) > 3 else None
        if not status.startswith("error") or time.monotonic() >= deadline:
            break
        if not waited:
            print("waiting for network to come up...", file=sys.stderr)
            waited = True
        time.sleep(3)

    if status == "unpaired":
        print("not paired -- run `pyefis-data pair <code>` first", file=sys.stderr)
        return 2
    if status == "up-to-date":
        print(f"panel config up to date (v{version})")
        return _pending_ini_step(config_pull, maintenance, args.no_restart,
                                 cfg.pyefis_unit_scope)
    if status == "none":
        print("no panel config published for this device yet")
        return 0
    if status.startswith("error"):
        msg = status[len('error:'):]
        if wait_online:
            # Boot path: a parked aircraft usually has NO network. After the
            # retry window, giving up is the expected, correct outcome -- keep
            # the current panel and exit cleanly so the boot unit isn't left in
            # a "failed" state on every offline power-up.
            print(f"could not reach configurator after {wait_online}s ({msg}); "
                  f"kept current config", file=sys.stderr)
            return 0
        print(f"config pull failed: {msg}", file=sys.stderr)
        return 2

    old_version = cfg.config_version          # to revert to if the new config crashes
    old_etag = cfg.config_etag
    try:
        summary = config_pull.install_config(text, scope=cfg.pyefis_unit_scope,
                                             maintenance=maintenance,
                                             data_root=cfg.root)
    except ValueError as e:
        print(f"config install skipped: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"config install failed: {e}", file=sys.stderr)
        return 2

    from .config import write_config
    write_config(args.config, {"config_version": version, "config_etag": etag})
    # CERT17: a pull that changed the panel stays on the Data Status screen
    # until a pilot acknowledges it. Recorded, and status.json refreshed,
    # before pyEfis restarts onto the new panel. A failure here is reported,
    # never fatal: the panel is already installed.
    trigger = "boot" if wait_online else "manual"
    _record_panel_change(lambda pc: pc.record_change(text, version, trigger))
    if summary.get("units"):
        print("aircraft units: " + ", ".join(
            f"{g} {u}" for g, u in summary["units"].items()))
    if (summary.get("nearest") or {}).get("min_runway_ft"):
        print(f"minimum runway: {summary['nearest']['min_runway_ft']} ft")
    if (summary.get("aircraft") or {}).get("category"):
        print(f"aircraft category: {summary['aircraft']['category']}")
    described = summary.get("instruments") or {}
    if described.get("skipped"):
        print(f"instrument descriptions not installed: {described['skipped']}",
              file=sys.stderr)
    elif described.get("types"):
        print("instrument descriptions: " + ", ".join(described["types"]))
    prof = summary.get("profile") or {}
    if prof.get("skipped"):
        print(f"aircraft profile not installed: {prof['skipped']}", file=sys.stderr)
    elif prof.get("installed") and prof.get("changed"):
        print(f"aircraft profile: version {prof['version']} "
              f"(schema {prof['schema_version']})")
    elif prof.get("changed"):
        print("aircraft profile: removed (the configurator serves none)")
    bound = summary.get("databindings") or {}
    if bound.get("skipped"):
        print(f"panel bindings not installed: {bound['skipped']}", file=sys.stderr)
    elif bound.get("changed"):
        print(f"panel bindings: {bound['bindings']}" if bound.get("bindings")
              else "panel bindings: removed (the panel implies none)")
    roles = summary.get("main") or {}
    if roles:
        tones = roles.get("AuralEnabled")
        print("display role: " + ", ".join(
            ([f"node {roles['nodeID']}"] if "nodeID" in roles else [])
            + ([] if tones is None else ["plays alert tones" if tones else "alert tones off"])))
    fixgw = summary.get("fixgw") or {}
    if fixgw.get("skipped"):
        print(f"fix-gateway ownship address not written: {fixgw['skipped']}",
              file=sys.stderr)
    elif fixgw.get("changed"):
        addr = fixgw.get("ownship_address")
        print(f"fix-gateway ownship address: {addr}" if addr
              else "fix-gateway ownship address: removed")
    gl = summary.get("glide") or {}
    _report_glide(gl)
    vl = summary.get("vs_limits") or {}
    _report_vs_limits(vl)
    fu = summary.get("fuel") or {}
    _report_fuel(fu)
    ic = summary.get("intercom") or {}
    _report_intercom(ic)
    xp = summary.get("xpdr") or {}
    _report_xpdr(xp)
    tn = summary.get("tfcnet") or {}
    _report_tfcnet(tn)
    ini = summary.get("aircraft_ini") or {}
    _report_aircraft_ini(ini)
    back = summary.get("variables") or {}
    _report_hand_back(back)
    if (fixgw.get("changed") or gl.get("changed") or vl.get("changed")
            or fu.get("changed")) and not maintenance:
        what = " and ".join(w for w, c in (("the ownship address", fixgw.get("changed")),
                                           ("the glide numbers", gl.get("changed")),
                                           ("the autopilot limits", vl.get("changed")),
                                           ("the cruise numbers", fu.get("changed"))) if c)
        verb = "applies" if what == "the ownship address" else "apply"
        print(f"fix-gateway not restarted (not in maintenance mode); {what} "
              f"{verb} when it next starts, or " + _MAINTENANCE_HINT,
              file=sys.stderr)
    fixgw_due = maintenance and (fixgw.get("changed") or gl.get("changed")
                                 or vl.get("changed") or fu.get("changed")
                                 or ini.get("changed")
                                 or ic.get("changed") or xp.get("changed")
                                 or tn.get("changed") or back.get("changed"))
    n = summary.get("screens", 1)
    if n > 1:
        print(f"installed panel config v{version} -- {n} screens "
              f"({', '.join(summary.get('screen_names', []))}); "
              f"boot screen: {summary['boot_screen']}")
    else:
        print(f"installed panel config v{version} (boot screen: {summary['boot_screen']})")
    if args.no_restart:
        print("(skipped pyEfis restart; --no-restart)")
        if fixgw_due:
            print("(skipped fix-gateway restart too; restart it to apply its new config)")
        return 0
    # fix-gateway first, and pyEfis only once it is up on its new config
    # (PULLORD1): pyEfis started against the old gateway shows new keys failed.
    if fixgw_due and not _restart_fixgw_checked(config_pull):
        print(f"installed panel config v{version}; pyEfis keeps the panel it is "
              f"showing until it is restarted", file=sys.stderr)
        return 1
    outcome = config_pull.restart_and_verify(scope=cfg.pyefis_unit_scope)
    if outcome == config_pull.RESTART_OK:
        print("restarted pyEfis -- panel is up")
        return 0
    if outcome == config_pull.RESTART_FAILED:
        # The panel installed fine; only the restart *mechanism* failed (e.g.
        # pyEfis runs in a systemd scope we couldn't reach). Do NOT roll back a
        # good panel over that -- keep it and tell the user how to apply it. This
        # is the #23 bug: a wrong scope used to masquerade as a crashed panel.
        print(f"installed panel config v{version}, but could not restart pyEfis "
              f"automatically (its systemd service was unreachable). The panel is "
              f"installed -- restart pyEfis to apply it (e.g. `sudo systemctl "
              f"restart pyefis` for a system service, or `systemctl --user restart "
              f"pyefis` for a user service), or set `pyefis_unit_scope: user|system` "
              f"in data.yaml.", file=sys.stderr)
        return 1
    # RESTART_CRASHED: the new config actually crashed pyEfis -> roll back to the
    # last working state so the device is never left on a screen it can't boot.
    restored = config_pull.rollback()
    # Outside maintenance mode fix-gateway never read the new files, so
    # putting them back needs no restart.
    if config_pull.rollback_fixgw() and maintenance:
        _restart_fixgw_reported(config_pull)
    write_config(args.config, {"config_version": old_version, "config_etag": old_etag})
    _record_panel_change(lambda pc: pc.record_rollback(text))
    config_pull.restart_pyefis(scope=cfg.pyefis_unit_scope)
    print(f"new config crashed pyEfis on load; rolled back to {restored} "
          f"(config v{version} left available to retry)", file=sys.stderr)
    return 1


def _record_panel_change(write) -> None:
    from . import panel_change
    try:
        write(panel_change)
        panel_change.refresh_status()
    except Exception as e:
        print(f"could not record the panel change for the Data Status screen: {e}",
              file=sys.stderr)


def cmd_panel_ack(args) -> int:
    """Acknowledge a panel change a config pull made (CERT17). The Data Status
    screen passes --yes and the --hash it displayed; at a terminal the change
    is shown and the user types the word. Exit 0 when acknowledged, or when
    nothing is waiting (with --json either way); 2 when the hash shown is no
    longer the installed config or the record cannot be written."""
    from . import panel_change
    block = panel_change.report()
    if not block["pending"]:
        if args.json:
            print(json.dumps(block, indent=2))
        else:
            print("no panel change is waiting for acknowledgment")
        return 0
    if args.yes:
        via = "caller"
    elif sys.stdin.isatty():
        print("\n".join(panel_change.lines(block)))
        sys.stdout.write(f'Type "{panel_change.ACK_WORD}" once every instrument '
                         f'reads the right source: ')
        sys.stdout.flush()
        if sys.stdin.readline().strip().lower() != panel_change.ACK_WORD:
            print("not acknowledged", file=sys.stderr)
            return NOTICE_RC
        via = "tty"
    else:
        print("no terminal to show the change on; a caller that displayed it "
              "itself passes --yes --hash <config_hash>", file=sys.stderr)
        return NOTICE_RC
    try:
        panel_change.acknowledge(via, expect_hash=args.hash)
    except LookupError as e:
        print(f"not acknowledged: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"could not record the acknowledgment: {e}", file=sys.stderr)
        return 2
    try:
        panel_change.refresh_status()
    except Exception as e:
        print(f"(could not refresh status.json: {e})", file=sys.stderr)
    block = panel_change.report()
    if args.json:
        print(json.dumps(block, indent=2))
    else:
        print("\n".join(panel_change.lines(block)))
    return 0


_SOFTWARE_HELP = ("also record this component version in an accept (repeatable), "
                  "e.g. --software pyefis=2.1.0")
_ALLOW_ROLLBACK_HELP = ("accept a validly signed catalog OLDER than the one this "
                        "device already trusts (a deliberate rollback); "
                        "recorded in rollback.log under the data root")
_ACCEPT_NOTICE_HELP = ("the caller displayed the full software notice and the user "
                       "accepted it; record that and proceed (no prompt)")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pyefis-data")
    ap.add_argument("--config", help="path to data.yaml (default ~/.makerplane/pyefis/data.yaml)")
    ap.add_argument("--base-url", help="override the data origin")
    ap.add_argument("--root", help="override the data root dir")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("status", help="show installed vs catalog currency")
    s.add_argument("--json", action="store_true")
    s.add_argument("--out", nargs="?", const=True, default=None,
                   help="with --json, write to PATH (default ~/.makerplane/pyefis/status.json)")
    s.set_defaults(func=cmd_status)

    c = sub.add_parser("catalog", help="list every available pack (picker view)")
    c.add_argument("--json", action="store_true")
    c.add_argument("--source", help="read the catalog from a USB/local dir instead of the network")
    c.set_defaults(func=cmd_catalog)

    so = sub.add_parser("sources", help="report available update sources (network/USB)")
    so.add_argument("--json", action="store_true")
    so.set_defaults(func=cmd_sources)

    dr = sub.add_parser("drives", help="list candidate storage drives for the data root")
    dr.add_argument("--json", action="store_true")
    dr.set_defaults(func=cmd_drives)

    u = sub.add_parser("update", help="download + verify + install stale packs")
    u.add_argument("--dry-run", action="store_true")
    u.add_argument("--only", help="install exactly these comma-separated pack ids and "
                                  "persist the selection to data.yaml")
    u.add_argument("--source", help="install from a USB/local dir instead of the network")
    u.add_argument("--progress", action="store_true",
                   help="emit JSON progress events on stdout (for the on-device picker)")
    u.add_argument("--accept-notice", action="store_true", help=_ACCEPT_NOTICE_HELP)
    u.add_argument("--allow-rollback", action="store_true", help=_ALLOW_ROLLBACK_HELP)
    u.add_argument("--scheduled", action="store_true",
                   help="this is the daily timer's run: skip it when data.yaml "
                        "sets auto_update: false")
    u.add_argument("--software", action="append", metavar="NAME=VERSION",
                   help=_SOFTWARE_HELP)
    u.set_defaults(func=cmd_update)

    i = sub.add_parser("import", help="install from a USB/local directory")
    i.add_argument("path")
    i.add_argument("--dry-run", action="store_true")
    i.add_argument("--accept-notice", action="store_true", help=_ACCEPT_NOTICE_HELP)
    i.add_argument("--allow-rollback", action="store_true", help=_ALLOW_ROLLBACK_HELP)
    i.add_argument("--software", action="append", metavar="NAME=VERSION",
                   help=_SOFTWARE_HELP)
    i.set_defaults(func=cmd_import)

    v = sub.add_parser("verify", help="verify a manifest signature")
    v.add_argument("path", nargs="?", help="manifest file (default: fetch live)")
    v.set_defaults(func=cmd_verify)

    n = sub.add_parser("notice", help="show the software notice and acknowledgment history")
    n.add_argument("--json", action="store_true")
    n.set_defaults(func=cmd_notice)

    a = sub.add_parser("accept", help="accept the software notice and record it")
    a.add_argument("--yes", action="store_true",
                   help="record an accept the caller collected after displaying the "
                        "full notice itself (no prompt)")
    a.add_argument("--software", action="append", metavar="NAME=VERSION",
                   help=_SOFTWARE_HELP)
    a.add_argument("--trigger", default="install",
                   help="what prompted the accept, recorded as-is (default: install)")
    a.set_defaults(func=cmd_accept)

    pa = sub.add_parser("panel-ack", help="acknowledge a panel change made by a config pull")
    pa.add_argument("--yes", action="store_true",
                    help="record an acknowledgment the caller collected after "
                         "displaying the change itself (no prompt)")
    pa.add_argument("--hash", help="the config hash the caller displayed; refused "
                                   "if the installed config is no longer that one")
    pa.add_argument("--json", action="store_true")
    pa.set_defaults(func=cmd_panel_ack)

    ad = sub.add_parser("advisories", help="safety advisories that apply here (opt-in)")
    onoff = ad.add_mutually_exclusive_group()
    onoff.add_argument("--enable", action="store_true",
                       help="turn the advisory channel on (saved in data.yaml) and check now")
    onoff.add_argument("--disable", action="store_true",
                       help="turn it off; nothing is fetched after this")
    ad.add_argument("--check", action="store_true", help="fetch and verify the feed now")
    ad.add_argument("--json", action="store_true")
    ad.add_argument("--software", action="append", metavar="NAME=VERSION",
                    help=_SOFTWARE_HELP)
    ad.set_defaults(func=cmd_advisories)

    pr = sub.add_parser("pair", help="redeem a claim code from the configurator dashboard")
    pr.add_argument("code", help="the claim code shown in the dashboard")
    pr.add_argument("--configurator-url", help="override the configurator origin")
    pr.set_defaults(func=cmd_pair)

    cp = sub.add_parser("config-pull", help="pull + install this device's panel config, restart pyEfis")
    cp.add_argument("--no-restart", action="store_true", help="install but don't restart pyEfis")
    cp.add_argument("--configurator-url", help="override the configurator origin")
    cp.add_argument("--wait-online", type=int, default=0, metavar="SECONDS",
                    help="retry a transient (network-not-ready) fetch failure for up "
                         "to SECONDS before giving up -- used by the boot service so a "
                         "power-cycle reliably pulls once the network is up")
    cp.add_argument("--maintenance", action="store_true",
                    help="the aircraft is on the ground in maintenance: allow "
                         "fix-gateway to restart, to apply aircraft.ini and the "
                         "ownship address. Without it aircraft.ini is only staged.")
    cp.set_defaults(func=cmd_config_pull)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    # Bench mode must never be silent: every run says so while it is on.
    if Config.load(args.config).bench_auto_accept:
        print(f"pyefis-data: BENCH UNIT: bench_auto_accept is on in "
              f"{args.config or '~/.makerplane/pyefis/data.yaml'}; `update` and "
              f"`import` accept the software notice automatically and record it "
              f"as a bench accept (an explicit `accept` still asks, and records "
              f"a person's accept). This must never be set on an aircraft.",
              file=sys.stderr)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
