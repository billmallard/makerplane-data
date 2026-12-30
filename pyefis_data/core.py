# SPDX-License-Identifier: Apache-2.0
"""On-Pi updater core — fetch, verify, install (verify-then-atomic-swap).

The safety contract (this is avionics-adjacent, so it matters):

  * The manifest signature is checked against the embedded public key
    BEFORE the manifest is trusted or cached. Any failure => use the last
    good cached manifest, or refuse — never trust unverified bytes.
  * A pack is downloaded to ``staging/``, sha256-verified against the
    signed manifest, and only THEN moved into place and the ``current``
    symlink atomically flipped. A bad download/signature can never disturb
    the live data a running pyEfis is serving.
  * A validly signed manifest OLDER than the cached one (by ``generated``) is
    refused, not cached, and nothing is installed from it: a signature
    proves who signed, not when, so a replayed old manifest would otherwise
    re-serve superseded cycles as current. ``allow_rollback`` is the
    explicit operator override, and every use of it is logged to disk.
  * POSIX rename semantics: flipping ``current`` does not affect a process
    that already has the old file open; the new data applies on restart /
    next cache miss.

Shares ``packtools.signing`` and ``packtools.manifest`` with the build
side so the verify logic can never drift from the sign logic.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from packtools import signing
from packtools.manifest import Manifest, ManifestError, PackEntry
from packtools.packmeta import KIND_RECORDS

from .config import Config

# --- status vocabulary (also what the DATA annunciation keys off, Phase F) --
CURRENT = "current"
UPDATE = "UPDATE AVAILABLE"
STAGED = "update-staged"
EXPIRES = "EXPIRES"
EXPIRED = "EXPIRED"
MISSING = "MISSING"
UNKNOWN = "unknown"
ROLLBACK = "CATALOG REFUSED"     # an older signed manifest was offered and refused
UNVERIFIED = "CATALOG UNVERIFIED"  # the offered manifest failed its signature check
PACK_UNVERIFIED = "PACK UNVERIFIED"  # a downloaded pack failed its sha256; not installed

# The device's kind tables, all read off the one per-kind record
# (packtools.packmeta.KIND_RECORDS, KIND1). A kind with no install route
# there is listed and never installed, and the publish gate refuses it.

# kind -> (subdirectory under root, canonical filename pyEfis opens). gnss and
# magmodel are not sqlite, but installs the same way: one verified file, then the current
# symlink flips.
SQLITE_KINDS: dict[str, tuple[str, str]] = {
    k: r.install for k, r in KIND_RECORDS.items() if r.install is not None}

# Kinds where multiple packs coexist, so the install path is keyed by pack id
# (vs one current symlink per kind).
PER_PROVIDER_KINDS = frozenset(k for k, r in KIND_RECORDS.items() if r.per_provider)


def _sqlite_subdir(kind: str, pack_id: str) -> tuple[str, str]:
    """(subdir, filename) for a sqlite pack. Per-provider kinds nest the pack id
    so several providers of the same kind don't collide."""
    base, filename = SQLITE_KINDS[kind]
    if kind in PER_PROVIDER_KINDS:
        return f"{base}/{pack_id}", filename
    return base, filename

# Selection policy (what a Pi tracks):
#   core navdata kinds  -> tracked by default (small, CONUS-wide)
#   bulk kinds          -> opt-in by region (large, region-grouped)
BULK_KINDS = tuple(k for k, r in KIND_RECORDS.items() if r.bulk)

# Zip "tile" packs that are unzipped and merged into a shared tile tree
# (vs. sqlite packs that are swapped via the current symlink).
TILE_KINDS = tuple(k for k, r in KIND_RECORDS.items() if r.tiles)

# The national terrain MOSAIC (fast wide-range zoom) is a single whole-extent
# pack tagged with this synthetic region so it never collides with the real
# region packs' tile provenance. Mirrors packtools.make_terrain.MOSAIC_REGION;
# duplicated here to keep the device updater independent of the build side.
MOSAIC_REGION = "mosaic"

# Human labels for the on-device status screen; a kind with none shows the
# pack id.
KIND_LABELS = {k: r.label for k, r in KIND_RECORDS.items() if r.label}

# status -> display severity. Subtle by design: expired/out-of-window is amber,
# soon-to-expire/missing is white, healthy is none. The EFIS informs; it never
# restricts (old data with awareness beats no data).
SEVERITY = {
    CURRENT: "none", STAGED: "none",
    EXPIRES: "white", MISSING: "white", UNKNOWN: "white", ROLLBACK: "white",
    UNVERIFIED: "white",
    UPDATE: "amber", EXPIRED: "amber", PACK_UNVERIFIED: "amber",
}


class VerificationError(ValueError):
    """Signature or sha256 mismatch — caller must not install. A ValueError
    because that is what ``signing.verify`` raised before ``_verify`` mapped
    every failure to this (PACKSIG1)."""


# --------------------------------------------------------------------------
# transports
# --------------------------------------------------------------------------

class HttpRemote:
    """Production transport: HTTPS GET against the public R2 origin."""

    def get_bytes(self, url: str, timeout: int = 30) -> bytes:
        import requests  # lazy
        r = requests.get(url, timeout=timeout)
        r.raise_for_status()
        return r.content

    def download(self, url: str, dest: Path, progress=None) -> Path:
        from packtools import fetch  # resumable download
        return fetch.download(url, dest, progress=progress)


def disk_info(root) -> dict:
    """Free/total bytes of the filesystem that holds ``root`` (walking up to the
    nearest existing parent, since the data root may not exist yet). Used by the
    on-device picker to show 'installing to <root> - N GB free'."""
    import shutil
    p = Path(root)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        du = shutil.disk_usage(p)
        return {"root": str(root), "free_bytes": du.free, "total_bytes": du.total}
    except Exception:
        return {"root": str(root), "free_bytes": None, "total_bytes": None}


# Top-level dirs of the data root that hold no installed data: ``staging`` keeps
# in-flight downloads (a part file is moved into place or removed on install).
_NOT_INSTALLED = frozenset({"staging"})


def used_bytes(root, *, budget_s: float = 10.0) -> int | None:
    """Bytes the installed data takes on disk under ``root``, measured like
    ``du -s``: allocated size (``st_blocks * 512``, the apparent size where the
    platform has no block count), each hard-linked inode counted once,
    symlinks not followed. Neighbouring terrain packs share boundary tiles in
    one tree, so this is the honest total where a sum of pack sizes reads high.

    Scope is everything under the root except ``staging/``: the kind trees
    (every cycle dir, not only ``current``), the terrain tile tree and the
    small state files beside them. ``None`` when it cannot be measured: the
    root is missing, a directory cannot be read (a partial total would read
    low), or the walk runs past ``budget_s`` seconds."""
    import time
    deadline = time.monotonic() + budget_s
    try:
        st = os.lstat(root)
    except OSError:
        return None
    seen: set[tuple[int, int]] = set()

    def size(s) -> int:
        if s.st_nlink > 1:
            key = (s.st_dev, s.st_ino)
            if key in seen:
                return 0
            seen.add(key)
        blocks = getattr(s, "st_blocks", None)
        return blocks * 512 if blocks is not None else s.st_size

    total = size(st)
    stack = [os.fspath(root)]
    top = True
    while stack:
        if time.monotonic() > deadline:
            return None
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except FileNotFoundError:
            continue                        # removed mid-walk (a prune)
        except OSError:
            return None
        for e in entries:
            if top and e.name in _NOT_INSTALLED:
                continue
            try:
                s = e.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                return None
            total += size(s)
            if e.is_dir(follow_symlinks=False):
                stack.append(e.path)
        top = False
    return total


# Filesystems that can actually hold a data root (skip tmpfs/overlay/proc/...).
_REAL_FS = {"ext4", "ext3", "ext2", "vfat", "exfat", "ntfs", "ntfs3",
            "btrfs", "xfs", "f2fs"}


def _read_proc_mounts():
    out = []
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3:
                    out.append((parts[0], parts[1].replace("\\040", " "), parts[2]))
    except Exception:
        pass
    return out


def _sys_removable(device):
    """True if ``device`` (e.g. /dev/sda1, /dev/mmcblk0p1) is on removable media,
    per /sys/block/<base>/removable."""
    import re
    base = None
    m = re.match(r"/dev/(sd[a-z]+|hd[a-z]+)\d*$", device)
    if m:
        base = re.sub(r"\d+$", "", m.group(1))
    else:
        m = re.match(r"/dev/(nvme\d+n\d+|mmcblk\d+)p?\d*$", device)
        if m:
            base = m.group(1)
    if not base:
        return False
    try:
        with open(f"/sys/block/{base}/removable", encoding="ascii") as f:
            return f.read().strip() == "1"
    except Exception:
        return False


def list_drives(*, mounts=None, usage=None, removable=None, min_free=0):
    """Candidate storage drives for the data root: writable, real-filesystem
    mounts with their free/total space and a removable flag. Fixed drives sort
    first, then by most-free. ``mounts``/``usage``/``removable`` are injectable
    for tests; by default reads /proc/mounts + shutil.disk_usage + /sys."""
    import shutil
    mounts = mounts if mounts is not None else _read_proc_mounts()
    usage = usage or (lambda mp: (lambda d: (d.total, d.free))(shutil.disk_usage(mp)))
    removable = removable or _sys_removable
    seen, drives = set(), []
    for dev, mp, fs in mounts:
        if fs not in _REAL_FS or mp in seen:
            continue
        if mp.startswith(("/boot", "/proc", "/sys", "/dev")):
            continue
        if not os.path.isdir(mp) or not os.access(mp, os.W_OK):
            continue
        try:
            total, free = usage(mp)
        except Exception:
            continue
        if total <= 0 or free < min_free:
            continue
        seen.add(mp)
        drives.append({"mount": mp, "device": dev, "fstype": fs,
                       "free_bytes": free, "total_bytes": total,
                       "removable": bool(removable(dev))})
    drives.sort(key=lambda d: (d["removable"], -d["free_bytes"]))
    return drives


def network_available(config, timeout: int = 5) -> bool:
    """Cheap reachability probe for the data origin (HEAD the manifest)."""
    try:
        import requests  # lazy
        r = requests.head(config.manifest_url, timeout=timeout, allow_redirects=True)
        return r.status_code == 200
    except Exception:
        return False


def detect_sources(config, *, mount_globs=None, network_check=None) -> dict:
    """What update sources are available right now, for the Update flow:
    ``{"network": bool, "usb": [dir, ...]}``. A USB dir is any mounted location
    holding a ``manifest.json`` (either at its root or under a ``makerplane-data``
    subdir, matching the web-GUI sneakernet layout). ``mount_globs`` and
    ``network_check`` are injectable for tests."""
    import glob as _glob
    net = bool(network_check(config) if network_check else network_available(config))
    globs = mount_globs or ["/media/*/*", "/media/*", "/run/media/*/*", "/mnt/*"]
    usb: list[str] = []
    seen: set[str] = set()
    for pat in globs:
        for d in _glob.glob(pat):
            for cand in (Path(d) / "makerplane-data", Path(d)):
                key = str(cand)
                if key not in seen and (cand / "manifest.json").is_file():
                    seen.add(key)
                    usb.append(key)
    return {"network": net, "usb": usb}


class LocalDirRemote:
    """Filesystem transport: maps a URL's *path* under a local root.

    Serves both the USB-import flow (root = the stick's ``makerplane-data/``
    dir) and the test suite (root = an orchestrator LocalStore output), since
    both lay out ``manifest.json`` + ``packs/<file>`` identically.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, url: str) -> Path:
        return self.root / urlparse(url).path.lstrip("/")

    def get_bytes(self, url: str, timeout: int = 30) -> bytes:
        return self._path(url).read_bytes()

    def download(self, url: str, dest: Path, progress=None) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = self._path(url).read_bytes()
        dest.write_bytes(data)
        if progress:                       # local copy is instant: report complete
            progress(len(data), len(data))
        return dest


# --------------------------------------------------------------------------
# local inventory
# --------------------------------------------------------------------------

class Inventory:
    """``installed.json`` — what is on disk, by pack id."""

    def __init__(self, path: Path, data: dict | None = None):
        self.path = Path(path)
        self.data = data if data is not None else {"packs": {}}

    @classmethod
    def load(cls, path: str | Path) -> "Inventory":
        path = Path(path)
        try:
            return cls(path, json.loads(path.read_text()))
        except (FileNotFoundError, ValueError):
            return cls(path)

    def get(self, pack_id: str) -> dict | None:
        return self.data["packs"].get(pack_id)

    def set_current(self, pack_id: str, cycle: str, sha256: str, kind: str = "") -> None:
        e = self.data["packs"].setdefault(pack_id, {})
        e["current"] = cycle
        e["sha256"] = sha256
        if kind:
            e["kind"] = kind

    def set_staged(self, pack_id: str, cycle: str, sha256: str) -> None:
        e = self.data["packs"].setdefault(pack_id, {})
        e["staged"] = cycle
        e["staged_sha256"] = sha256

    def ids(self) -> list[str]:
        return list(self.data["packs"].keys())

    def remove(self, pack_id: str) -> None:
        self.data["packs"].pop(pack_id, None)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True))
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------
# the updater
# --------------------------------------------------------------------------

@dataclass
class PackStatus:
    pack_id: str
    status: str
    detail: str
    kind: str = ""
    name: str = ""
    cycle: str = ""                 # installed cycle, or "" if none
    expires: str | None = None      # installed cycle's expiry (ISO)
    days: int | None = None         # days until that expiry (negative if past)
    effective: str | None = None    # installed cycle's effective date (ISO)
    # The pre-published NEXT cycle, when the catalog carries one (the FAA
    # releases each cycle ahead of its effective date; the updater stages
    # it early so rollover is seamless). Mirrors the catalog site.
    next_cycle: str | None = None
    next_effective: str | None = None
    next_staged: bool = False
    # The installed cycle's manifest ``notice`` (L1), so pyEfis's About
    # screen can show it from status.json without reading the manifest.
    # "" when nothing is installed or the entry predates the field.
    notice: str = ""

    @property
    def severity(self) -> str:
        return SEVERITY.get(self.status, "white")

    def as_dict(self) -> dict:
        return {
            "id": self.pack_id, "name": self.name, "kind": self.kind,
            "status": self.status, "severity": self.severity,
            "cycle": self.cycle, "expires": self.expires, "days": self.days,
            "effective": self.effective, "next_cycle": self.next_cycle,
            "next_effective": self.next_effective,
            "next_staged": self.next_staged,
            "notice": self.notice,
            "detail": self.detail,
        }


def _generated_at(stamp) -> _dt.datetime | None:
    """A manifest's ``generated`` stamp as an aware datetime, or None when it
    is not a parseable ISO-8601 time (never raises)."""
    if not isinstance(stamp, str):
        return None
    try:
        t = _dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)


def _write_json_atomic(path: Path, obj) -> None:
    """Write ``obj`` as JSON to ``path`` via a sibling temp file and a rename,
    so a reader never sees a half-written file and a hard-linked inode is
    replaced, never truncated in place."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True))
    os.replace(tmp, path)


_TILE_NAME = re.compile(r"[NS]\d{2}[EW]\d{3}")


def _ocean_paths(raw, tiles) -> list[str] | None:
    """A terrain pack's pack_meta ``ocean_tiles`` as tile-tree paths
    (``N59/N59W140.hgt``, the form ``.region_tiles.json`` uses), less any tile
    the pack carries. None -- no ocean claim -- for a pack without the field
    (an edition built before it) or with any malformed name: an absent tile
    then reads as unknown, never as 0 m."""
    if not isinstance(raw, list) or not all(
            isinstance(n, str) and _TILE_NAME.fullmatch(n) for n in raw):
        return None
    carried = set(tiles or [])
    return sorted({f"{n[:3]}/{n}.hgt" for n in raw} - carried)


def _entry_notice(entry: PackEntry | None) -> str:
    """The entry's notice, or "" -- a missing entry, a pre-TV1 entry, or a
    malformed (non-string) value never raises."""
    notice = getattr(entry, "notice", "") if entry is not None else ""
    return notice if isinstance(notice, str) else ""


class Updater:
    def __init__(self, config: Config, public_key: str | tuple[str, ...], *,
                 remote=None, today: _dt.date | None = None, log=print,
                 allow_rollback: bool = False):
        self.config = config
        # One key text or the trusted key set (cli.PUBLIC_KEYS, CERT16);
        # signing.verify takes either.
        self.public_key = public_key
        self.remote = remote if remote is not None else HttpRemote()
        self.today = today or _dt.date.today()
        self.log = log
        self.inventory = Inventory.load(config.root / "installed.json")
        self.errors: list[str] = []   # verification failures during the last update
        self.manifest_generated: str | None = None   # set on each fetch
        self.progress = None          # optional sink: callable(event_dict)
        # Operator override: accept a manifest older than the cache (logged).
        self.allow_rollback = allow_rollback
        # {"offered", "cached"} generated stamps when the last fetch refused
        # an older manifest; None otherwise.
        self.rollback_refused: dict | None = None
        # {"error", "cached"} when the last fetch got a manifest that failed
        # its signature and fell back to the verified cache; None otherwise.
        self.unverified: dict | None = None

    def _emit(self, ev: dict) -> None:
        if self.progress:
            try:
                self.progress(ev)
            except Exception:
                pass

    def _dl_progress(self, entry):
        """A throttled download callback for one pack: emit a 'progress' event
        only when the whole-percent advances (or ~8 MB for unknown-size), so a
        multi-GB pack produces ~100 events, not tens of thousands."""
        if not self.progress:
            return None
        state = {"pct": -1, "last": 0}

        def cb(done, total):
            if total:
                pct = int(done * 100 / total) if total else 0
                if pct != state["pct"]:
                    state["pct"] = pct
                    self._emit({"event": "progress", "id": entry.id,
                                "done": done, "total": total, "pct": pct})
            elif done - state["last"] >= (8 << 20):
                state["last"] = done
                self._emit({"event": "progress", "id": entry.id,
                            "done": done, "total": None, "pct": None})
        return cb

    # --- manifest fetch + verify ---
    def _verify(self, raw: bytes, sig: str | bytes) -> str:
        """``signing.verify`` with every failure as ``VerificationError``: it
        raises ``ValueError`` (malformed, untrusted key) or PyNaCl's
        ``BadSignatureError``, and a caller that catches only one of them
        must never read the other as "offline" (PACKSIG1). A fetched
        signature is decoded here too: a non-ASCII byte is a bad signature,
        not a dropped connection (SIGKEY1)."""
        try:
            if isinstance(sig, bytes):
                sig = sig.decode("ascii")
            return signing.verify(raw, sig, self.public_key)
        except Exception as e:
            raise VerificationError(f"manifest signature: {str(e) or type(e).__name__}") from e

    def fetch_manifest(self, remote=None) -> Manifest:
        """Fetch + verify the manifest. Falls back to the last good cache when
        offline; the cache is itself re-verified, so stale-but-signed is OK and
        unsigned is never trusted.

        A manifest that fetches fine and verifies fine but fails to *parse*
        (``ManifestError``) is not an offline condition -- the network and the
        signature are both proven good, the catalog itself is bad. Treating
        that as "offline" hides a permanent problem behind a label that says
        "try again later", and re-fetching never helps (AER-1935). So it is
        parsed -- and only on success cached -- before anything is written to
        disk: a bad manifest must never overwrite the last good cache.

        A verified manifest whose ``generated`` is older than the cached one
        is refused (CERT3): the cached manifest is returned instead and
        ``rollback_refused`` records both stamps, so ``update`` installs
        nothing and ``status`` reports it. ``allow_rollback`` accepts it.

        A fetched manifest that fails its signature (tampered, or signed by a
        key outside the trusted set) is not offline either (PACKSIG1). With
        a verified cache the cache is returned and ``unverified`` records
        why, so ``update`` installs nothing, ``status`` shows a CATALOG
        UNVERIFIED row and ``verify`` fails; with none it raises.
        """
        remote = remote or self.remote
        cache = self.config.root / "manifest.json"
        cache_sig = self.config.root / "manifest.json.minisig"
        self.rollback_refused = None
        self.unverified = None
        try:
            raw = remote.get_bytes(self.config.manifest_url)
            sig = remote.get_bytes(self.config.sig_url)
            try:
                self._verify(raw, sig)                   # before trust/cache
            except VerificationError as e:
                return self._unverified_fallback(e, cache, cache_sig)
            m = self._loaded(raw)                         # before caching
            newer = self._newer_cache(m, cache, cache_sig)
            if newer is not None:
                cached_raw, cached_gen = newer
                if not self.allow_rollback:
                    self.rollback_refused = {"offered": m.generated,
                                             "cached": cached_gen}
                    self.log(f"catalog: refused manifest generated {m.generated}, "
                             f"older than the cached {cached_gen}; nothing "
                             "installed from it (use --allow-rollback to roll "
                             "back deliberately)")
                    return self._loaded(cached_raw)
                self._record_rollback(m.generated, cached_gen, remote)
            self.config.root.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(raw)
            cache_sig.write_bytes(sig)                    # verified, so ASCII
            return m
        except (VerificationError, ManifestError):
            raise
        except Exception as e:
            if cache.exists() and cache_sig.exists():
                raw = cache.read_bytes()
                self._verify(raw, cache_sig.read_text("ascii"))
                self.log(f"offline: using cached manifest ({type(e).__name__})")
                return self._loaded(raw)
            raise

    def _unverified_fallback(self, err: VerificationError, cache: Path,
                             cache_sig: Path) -> Manifest:
        """The offered manifest failed its signature: keep the verified
        cache, say so, and record it; with no usable cache, raise ``err``."""
        if not (cache.exists() and cache_sig.exists()):
            raise err
        raw = cache.read_bytes()
        try:
            self._verify(raw, cache_sig.read_text("ascii"))
        except VerificationError:
            raise err from None
        m = self._loaded(raw)
        self.unverified = {"error": str(err), "cached": m.generated}
        self.log(f"catalog: REFUSED the offered manifest ({err}); nothing "
                 f"installed from it, kept the verified cached catalog "
                 f"{m.generated}")
        return m

    def _newer_cache(self, m: Manifest, cache: Path, cache_sig: Path):
        """(raw, generated) of the cached manifest when it verifies and is
        strictly newer than ``m``; otherwise None. A cache that is missing,
        fails its signature, or carries an unparseable stamp is no baseline
        -- the same trust rule as the offline fallback."""
        if not (cache.exists() and cache_sig.exists()):
            return None
        try:
            raw = cache.read_bytes()
            self._verify(raw, cache_sig.read_text("ascii"))
            cached_gen = json.loads(raw).get("generated")
        except Exception as e:
            self.log(f"catalog: cached manifest unusable as a baseline "
                     f"({type(e).__name__}); not checked for rollback")
            return None
        old, new = _generated_at(cached_gen), _generated_at(m.generated)
        if old is None or new is None:
            self.log("catalog: manifest 'generated' not comparable "
                     f"({m.generated!r} vs cached {cached_gen!r}); not checked "
                     "for rollback")
            return None
        return (raw, cached_gen) if new < old else None

    def _record_rollback(self, offered: str, cached: str, remote) -> None:
        """The operator accepted an older manifest: say so, and append an
        audit line to ``<root>/rollback.log`` that outlives the console."""
        self.log(f"catalog: ROLLBACK ACCEPTED (--allow-rollback): manifest "
                 f"generated {offered} replaces the cached {cached}")
        rec = {"at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
               "offered": offered, "cached": cached,
               "manifest_url": self.config.manifest_url,
               "source": str(getattr(remote, "root", "")) or "network"}
        self.config.root.mkdir(parents=True, exist_ok=True)
        with open(self.config.root / "rollback.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")

    def _rollback_row(self) -> PackStatus:
        r = self.rollback_refused
        return PackStatus("catalog", ROLLBACK,
                          f"older catalog {r['offered']} refused; kept {r['cached']}",
                          name="Catalog")

    def _unverified_row(self) -> PackStatus:
        u = self.unverified
        return PackStatus("catalog", UNVERIFIED,
                          f"offered catalog failed its signature ({u['error']}); "
                          f"kept {u['cached']}", name="Catalog")

    def _catalog_rows(self) -> list[PackStatus]:
        """The catalog's own attention rows, ahead of the pack rows."""
        rows = []
        if self.unverified:
            rows.append(self._unverified_row())
        if self.rollback_refused:
            rows.append(self._rollback_row())
        return rows

    def _loaded(self, raw: bytes) -> Manifest:
        m = Manifest.from_bytes(raw, lenient=True)
        if m.dropped_kinds:
            self.log("catalog: ignoring pack kind(s) this client doesn't "
                      f"recognize yet: {', '.join(m.dropped_kinds)} "
                      "(update pyefis-data to track them)")
        self.manifest_generated = m.generated
        return m

    def _tracked_ids(self, m: Manifest) -> list[str]:
        """Which pack ids this Pi tracks: all core-navdata kinds by default,
        plus bulk packs whose region is opted-in, plus any explicit ids."""
        by_id: dict[str, PackEntry] = {}
        for e in m.packs:
            by_id.setdefault(e.id, e)
        ids = set(self.config.packs)
        for pid, e in by_id.items():
            if e.kind in self.config.track_kinds:
                ids.add(pid)
            elif e.kind in BULK_KINDS and set(e.regions) & set(self.config.regions):
                ids.add(pid)
        # Auto-track the national terrain mosaic whenever any *real* terrain
        # region is tracked, so wide-range zoom is fast with no separate opt-in.
        # (It's one whole-extent pack that serves any region combination.)
        tracks_real_terrain = any(
            by_id[pid].kind == "terrain" and MOSAIC_REGION not in by_id[pid].regions
            for pid in ids if pid in by_id)
        if tracks_real_terrain:
            ids.update(pid for pid, e in by_id.items()
                       if e.kind == "terrain" and MOSAIC_REGION in e.regions)
        return sorted(ids)

    # --- status ---
    def status(self) -> list[PackStatus]:
        m = self.fetch_manifest()
        rows = [self._status_for(m, pid) for pid in self._tracked_ids(m)]
        return self._catalog_rows() + rows

    def _status_for(self, m: Manifest, pid: str) -> PackStatus:
        entries = m.for_id(pid)
        kind = entries[0].kind if entries else ""
        name = KIND_LABELS.get(kind, pid)
        inv = self.inventory.get(pid) or {}
        installed = inv.get("current", "")
        inst_entry = next((e for e in entries if e.cycle == installed), None) if installed else None
        days = inst_entry.days_until_expiry(self.today) if inst_entry else None
        expires = inst_entry.expires if inst_entry else None
        nxt = self._next_entry(m, pid)
        status, detail = self._classify(m, pid, entries, inv, installed,
                                        inst_entry, days, nxt)
        return PackStatus(pid, status, detail, kind=kind, name=name,
                          cycle=installed, expires=expires, days=days,
                          effective=inst_entry.effective if inst_entry else None,
                          next_cycle=nxt.cycle if nxt else None,
                          next_effective=nxt.effective if nxt else None,
                          next_staged=bool(nxt and inv.get("staged") == nxt.cycle),
                          notice=_entry_notice(inst_entry))

    def _classify(self, m, pid, entries, inv, installed, inst_entry, days,
                  nxt=None):
        if not entries:
            return UNKNOWN, "not in catalog"
        cur = m.select(pid, self.today)             # entry whose window covers today

        def next_note():
            # The pre-published next cycle (visible as soon as the FAA
            # releases it, marked once staged on this device).
            if not nxt:
                return ""
            staged = " (staged)" if inv.get("staged") == nxt.cycle else ""
            return f", next {nxt.cycle} from {nxt.effective}{staged}"

        if not installed:
            if cur and cur.expires:
                return MISSING, (f"available: {cur.cycle} (effective "
                                 f"{cur.effective} to {cur.expires})")
            return MISSING, (f"available: {cur.cycle}" if cur else "no current cycle")
        if days is not None and days < 0:
            return EXPIRED, f"{installed} expired {inst_entry.expires}"
        if cur and cur.cycle != installed:
            if inv.get("staged") == cur.cycle:
                return STAGED, f"{cur.cycle} staged (effective {cur.effective})"
            return UPDATE, f"{installed} -> {cur.cycle}"
        if days is not None and days <= 7:
            return EXPIRES, (f"{installed} expires {inst_entry.expires} "
                             f"({days}d)" + next_note())
        if inst_entry is not None and inst_entry.expires:
            return CURRENT, (f"{installed} effective {inst_entry.effective} "
                             f"to {inst_entry.expires}" + next_note())
        return CURRENT, installed

    # --- catalog (full picker listing) ---
    def _all_ids(self, m: Manifest) -> list[str]:
        """Every unique pack id in the manifest, ordered by (kind, id) so the
        on-device picker groups consistently."""
        kind_of: dict[str, str] = {}
        for e in m.packs:
            kind_of.setdefault(e.id, e.kind)
        return sorted(kind_of, key=lambda pid: (kind_of[pid], pid))

    def catalog(self, *, remote=None) -> list[dict]:
        """Full catalog for the on-device picker: EVERY pack in the verified
        manifest (not just the tracked subset that ``status`` reports), each
        with its label, kind, download and installed sizes, currency, regions, and
        ``installed`` / ``tracked`` flags.

        Reuses ``_status_for`` so the picker and the boot status screen can
        never disagree about a pack's currency. ``tracked`` reflects the
        current data.yaml selection so the picker can pre-check it."""
        remote = remote or self.remote
        m = self.fetch_manifest(remote)
        tracked = set(self._tracked_ids(m))
        rows: list[dict] = []
        for pid in self._all_ids(m):
            st = self._status_for(m, pid)
            entries = m.for_id(pid)
            # The entry the user would install now: the one whose window covers
            # today, else the sole non-cyclical edition.
            sel = m.select(pid, self.today) or (entries[0] if entries else None)
            row = st.as_dict()
            row.update({
                "bytes": sel.bytes if sel else 0,
                # Room the pack takes once installed (PACKSIZE1); None when
                # the entry predates the field.
                "installed_bytes": sel.installed_bytes if sel else None,
                "regions": list(sel.regions) if sel and sel.regions else [],
                "attribution": sel.attribution if sel else "",
                "available_cycle": sel.cycle if sel else None,
                "tracked": pid in tracked,
                "installed": bool(st.cycle),
            })
            rows.append(row)
        return rows

    # --- install (verify-then-atomic-swap) ---
    def install_pack(self, entry: PackEntry, *, make_current: bool, remote=None) -> Path:
        if entry.kind in TILE_KINDS:
            return self._install_tile_pack(entry, remote=remote)
        if entry.kind not in SQLITE_KINDS:
            raise NotImplementedError(
                f"installing kind {entry.kind!r} is not supported yet")
        remote = remote or self.remote
        subdir, filename = _sqlite_subdir(entry.kind, entry.id)
        root = self.config.root
        staging = root / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        part = staging / f"{entry.id}-{entry.cycle}.pack"

        self.log(f"  download {entry.id} {entry.cycle} ({entry.bytes:,} B)")
        remote.download(entry.url, part, progress=self._dl_progress(entry))

        got = signing.sha256_file(part)
        if got != entry.sha256:
            part.unlink(missing_ok=True)
            raise VerificationError(
                f"sha256 mismatch for {entry.id} {entry.cycle}: "
                f"expected {entry.sha256[:12]}…, got {got[:12]}…")

        version_dir = root / subdir / entry.cycle
        version_dir.mkdir(parents=True, exist_ok=True)
        final = version_dir / filename
        os.replace(part, final)                      # move verified file into place
        if make_current:
            self._flip_current(root / subdir, entry.cycle)
        return final

    def _install_tile_pack(self, entry: PackEntry, remote=None) -> Path:
        """Install a zip tile pack (terrain): verify, then build the merged HGT
        tree *beside* the live one and swap it in. Tiles union across region
        packs into one tree the SVS reads at ``terrain/tiles``.

        ``terrain/tiles`` is a relative symlink to a ``.tiles.<token>`` tree.
        The new tree gets the pack's tiles extracted fresh, then hard links to
        every live tile the pack does not replace, then the updated region
        records; only then does one ``os.replace`` flip the link. A cancel,
        crash, or bad zip at any earlier point discards the staged tree and
        the live tiles and ``.regions.json`` are untouched (BRF63)."""
        remote = remote or self.remote
        root = self.config.root
        staging = root / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        part = staging / f"{entry.id}-{entry.cycle}.pack"

        self.log(f"  download {entry.id} {entry.cycle} ({entry.bytes:,} B)")
        remote.download(entry.url, part, progress=self._dl_progress(entry))
        got = signing.sha256_file(part)
        if got != entry.sha256:
            part.unlink(missing_ok=True)
            raise VerificationError(
                f"sha256 mismatch for {entry.id} {entry.cycle}: "
                f"expected {entry.sha256[:12]}…, got {got[:12]}…")

        import zipfile
        terrain = root / "terrain"
        live = terrain / "tiles"
        terrain.mkdir(parents=True, exist_ok=True)
        self._sweep_terrain_builds(terrain)
        new = terrain / f".tiles.{os.urandom(4).hex()}"
        try:
            new.mkdir()
            tiles = []
            with zipfile.ZipFile(part) as z:
                try:
                    ocean = json.loads(z.read("pack_meta.json")).get("ocean_tiles")
                except Exception:
                    ocean = None
                for member in z.namelist():
                    if member.endswith("/") or member == "pack_meta.json":
                        continue
                    z.extract(member, new)     # zipfile sanitizes path traversal
                    tiles.append(member)
            if live.is_dir():
                self._link_tree(live, new)
            self._record_terrain_region(entry, tiles, src=live, dst=new,
                                        ocean=_ocean_paths(ocean, tiles))
            self._swap_terrain_tree(terrain, new)
        except BaseException:
            # Keep whichever tree ``tiles`` points at and drop the rest: before
            # the flip that discards ``new``; after it, the superseded tree.
            self._sweep_terrain_builds(terrain)
            raise
        part.unlink(missing_ok=True)
        return live

    @staticmethod
    def _link_tree(src: Path, dst: Path) -> None:
        """Carry ``src``'s files into ``dst`` as hard links, skipping any path
        ``dst`` already has (the new pack's tile wins) and the region records
        (rewritten fresh, never through a shared inode). No copy fallback: a
        filesystem without hard links fails the install cleanly rather than
        silently duplicating a tree that runs to tens of gigabytes."""
        skip = {".regions.json", ".region_tiles.json", ".region_ocean.json"}
        for dirpath, _dirs, files in os.walk(src):
            rel = Path(dirpath).relative_to(src)
            for name in files:
                if rel == Path(".") and name in skip:
                    continue
                target = dst / rel / name
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(Path(dirpath) / name, target)

    @staticmethod
    def _swap_terrain_tree(terrain: Path, new: Path) -> None:
        """Point ``terrain/tiles`` at ``new`` with one atomic rename, then
        reclaim the tree it replaced. A pre-BRF63 real directory is moved
        aside first (its tiles are already linked into ``new``)."""
        import shutil
        live = terrain / "tiles"
        old = None
        if live.is_symlink():
            old = terrain / os.readlink(live)
        elif live.exists():
            old = terrain / f".tiles.legacy-{os.urandom(4).hex()}"
            os.rename(live, old)
        tmp = terrain / ".tiles.link.new"
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(new.name, tmp, target_is_directory=True)
        os.replace(tmp, live)                    # POSIX-atomic swap
        if old is not None and old.resolve() != new.resolve():
            shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def _sweep_terrain_builds(terrain: Path) -> None:
        """Remove ``.tiles.*`` trees the live link does not point at: a staged
        build a crash left behind, or a superseded tree whose cleanup was cut
        short. If ``tiles`` is missing but a legacy tree was moved aside (a
        crash between the two renames of a migration), put it back."""
        import shutil
        live = terrain / "tiles"
        if not live.is_symlink() and not live.exists():
            legacy = sorted(terrain.glob(".tiles.legacy-*"))
            if legacy:
                os.rename(legacy[0], live)
        keep = os.readlink(live) if live.is_symlink() else None
        for p in terrain.glob(".tiles.*"):
            if p.name == keep:
                continue
            if p.is_symlink() or p.is_file():
                p.unlink(missing_ok=True)
            else:
                shutil.rmtree(p, ignore_errors=True)

    def _record_terrain_region(self, entry: PackEntry, tiles=None,
                               src: Path | None = None, dst: Path | None = None,
                               ocean: list[str] | None = None) -> None:
        """Track which terrain regions/edition are merged into the tile tree
        (``.regions.json``: region -> edition) and, separately, which tile files
        each region contributed (``.region_tiles.json``: region -> [paths]) so a
        deselected region's exclusive tiles can be removed later. The two files
        are kept separate so ``.regions.json`` stays the simple region->edition
        contract other code reads. ``.region_ocean.json`` (region -> [paths])
        holds the tiles the region's build found Copernicus publishes none for:
        open ocean, 0 m (docs/terrain.md). A pack with no ocean list leaves its
        regions out of it, so a stale list from an earlier edition never
        outlives that edition. Reads the records from ``src`` and writes them
        to ``dst`` (both default to the live tree)."""
        base = self.config.root / "terrain" / "tiles"
        src = src or base
        dst = dst or base
        try:
            regs = json.loads((src / ".regions.json").read_text())
        except Exception:
            regs = {}
        try:
            tmap = json.loads((src / ".region_tiles.json").read_text())
        except Exception:
            tmap = {}
        try:
            omap = json.loads((src / ".region_ocean.json").read_text())
        except Exception:
            omap = {}
        for region in (entry.regions or [entry.id]):
            regs[region] = entry.cycle
            tmap[region] = sorted(tiles or [])
            if ocean is None:
                omap.pop(region, None)
            else:
                omap[region] = list(ocean)
        _write_json_atomic(dst / ".regions.json", regs)
        _write_json_atomic(dst / ".region_tiles.json", tmap)
        _write_json_atomic(dst / ".region_ocean.json", omap)

    # --- removal (reconcile installed -> tracked selection) ---
    def remove_pack(self, pid: str, kind: str, m: Manifest | None = None) -> None:
        """Delete an installed pack's data from disk. SQLite kinds drop their
        whole kind subdir; terrain removes the region's exclusive tiles from the
        shared tree. Re-downloadable, so it's safe to be thorough."""
        import shutil
        root = self.config.root
        if kind in SQLITE_KINDS:
            subdir = _sqlite_subdir(kind, pid)[0]
            shutil.rmtree(root / subdir, ignore_errors=True)
        elif kind in TILE_KINDS:
            entries = m.for_id(pid) if m else []
            regions = entries[0].regions if entries else [pid]
            self._remove_terrain_regions(regions)

    def _remove_terrain_regions(self, regions) -> None:
        """Remove ``regions`` from the merged terrain tree: delete the tiles they
        contributed that no *remaining* region also provides. If no terrain
        regions remain, drop the whole tile tree. Tiles whose provenance is
        unknown (legacy install with no .region_tiles.json) are left in place
        unless the tree is being fully removed."""
        import shutil
        base = self.config.root / "terrain" / "tiles"
        if not base.is_dir():
            return
        regf, tilef = base / ".regions.json", base / ".region_tiles.json"
        oceanf = base / ".region_ocean.json"
        try:
            regs = json.loads(regf.read_text())
        except Exception:
            regs = {}
        try:
            tmap = json.loads(tilef.read_text())
        except Exception:
            tmap = {}
        try:
            omap = json.loads(oceanf.read_text())
        except Exception:
            omap = {}
        removing = set(regions)
        remaining = [r for r in regs if r not in removing]
        if not remaining:                       # nothing left -> reclaim everything
            if base.is_symlink():
                target = base.parent / os.readlink(base)
                base.unlink()
                shutil.rmtree(target, ignore_errors=True)
            else:
                shutil.rmtree(base, ignore_errors=True)
            return
        keep = set()
        for r in remaining:
            keep.update(tmap.get(r, []))
        drop = set()
        for r in removing:
            drop.update(tmap.get(r, []))
        for rel in drop - keep:
            (base / rel).unlink(missing_ok=True)
        for r in removing:
            regs.pop(r, None)
            tmap.pop(r, None)
            omap.pop(r, None)
        _write_json_atomic(regf, regs)
        _write_json_atomic(tilef, tmap)
        _write_json_atomic(oceanf, omap)
        self._prune_empty_dirs(base)

    @staticmethod
    def _prune_empty_dirs(base: Path) -> None:
        for d in sorted([p for p in base.iterdir() if p.is_dir()], reverse=True):
            try:
                next(d.iterdir())
            except StopIteration:
                d.rmdir()
            except Exception:
                pass

    def _reconcile_removals(self, tracked: set, m: Manifest) -> list:
        """Remove installed packs that are no longer in the tracked selection so
        the drive matches what the user chose (the picker is the desired state).
        Returns the ids removed."""
        removed = []
        for pid in self.inventory.ids():
            if pid in tracked:
                continue
            kind = (self.inventory.get(pid) or {}).get("kind", "")
            if not kind:
                ents = m.for_id(pid)
                kind = ents[0].kind if ents else ""
            try:
                self.remove_pack(pid, kind, m)
            except Exception as e:
                self.log(f"  could not remove {pid}: {e}")
                continue
            self.inventory.remove(pid)
            removed.append(pid)
            self.log(f"  removed {pid} ({kind})")
        return removed

    def _flip_current(self, kind_dir: Path, cycle: str) -> None:
        """Atomically point ``<kind_dir>/current`` at the ``cycle`` subdir.

        On POSIX this is a relative symlink (what pyEfis opens). Where symlinks
        are unavailable (a Windows dev box without the privilege) it degrades
        to a text pointer file so the tooling still works for testing; the Pi
        always gets the symlink.
        """
        link = kind_dir / "current"
        try:
            tmp = kind_dir / ".current.new"
            if tmp.exists() or tmp.is_symlink():
                tmp.unlink()
            os.symlink(cycle, tmp, target_is_directory=True)
            os.replace(tmp, link)                          # POSIX-atomic swap
        except OSError:
            tmp = kind_dir / ".current.txt.new"
            tmp.write_text(cycle, encoding="ascii")
            os.replace(tmp, link)

    def _current_target(self, kind_dir: Path) -> str | None:
        """The cycle name ``current`` points at (symlink or pointer-file form)."""
        link = kind_dir / "current"
        if link.is_symlink():
            return os.readlink(link)
        if link.is_file():
            return link.read_text(encoding="ascii").strip()
        return None

    # --- update ---
    def _next_entry(self, m: Manifest, pid: str) -> PackEntry | None:
        future = [e for e in m.for_id(pid)
                  if e.effective and _dt.date.fromisoformat(e.effective) > self.today]
        return min(future, key=lambda e: e.effective) if future else None

    def update(self, *, dry_run: bool = False, remote=None) -> list[PackStatus]:
        remote = remote or self.remote
        m = self.fetch_manifest(remote)
        self.errors = []
        if self.rollback_refused or self.unverified:
            return self._catalog_rows()       # install nothing: a replay, or unverified
        results: list[PackStatus] = []
        tracked = self._tracked_ids(m)
        # Reconcile: drop installed packs no longer selected, so the drive
        # matches the desired set (the picker is the source of truth). Never
        # during a dry run.
        if not dry_run:
            for pid in self._reconcile_removals(set(tracked), m):
                results.append(PackStatus(pid, MISSING, "removed (deselected)"))
        # Count the packs that actually need downloading, for the progress UI.
        need = [pid for pid in tracked
                if (lambda c, iv: bool(c) and iv.get("current") != c.cycle)(
                    m.select(pid, self.today), self.inventory.get(pid) or {})]
        if not dry_run:
            self._emit({"event": "begin", "total": len(need)})
        installed_idx = 0
        # Save even when the loop unwinds (a user Cancel): a pack already
        # flipped current must be on record, or status reports stale data.
        try:
            for pid in tracked:
                entries = m.for_id(pid)
                if not entries:
                    results.append(PackStatus(pid, UNKNOWN, "not in catalog"))
                    continue
                inv = self.inventory.get(pid) or {}
                cur = m.select(pid, self.today)

                if cur and inv.get("current") != cur.cycle:
                    if dry_run:
                        results.append(PackStatus(pid, UPDATE, f"would install {cur.cycle}"))
                    else:
                        installed_idx += 1
                        self._emit({"event": "pack", "index": installed_idx,
                                    "total": len(need), "id": pid,
                                    "name": KIND_LABELS.get(entries[0].kind, pid)})
                        try:
                            self.install_pack(cur, make_current=True, remote=remote)
                        except VerificationError as e:
                            # leave 'current' untouched; record as a hard error
                            self.errors.append(f"{pid}: {e}")
                            results.append(PackStatus(pid, PACK_UNVERIFIED, str(e)))
                            continue
                        except OSError as e:
                            # a dropped link or a full card: nothing flipped, so
                            # the update is still owed; the other packs go on
                            self.errors.append(f"{pid}: download failed: {e}")
                            results.append(PackStatus(pid, UPDATE, f"download failed: {e}"))
                            continue
                        except NotImplementedError as e:
                            results.append(PackStatus(pid, UNKNOWN, str(e)))
                            continue
                        self.inventory.set_current(pid, cur.cycle, cur.sha256, kind=cur.kind)
                        results.append(PackStatus(pid, CURRENT, f"installed {cur.cycle}"))
                else:
                    results.append(PackStatus(pid, CURRENT, cur.cycle if cur else "(no current cycle)"))

                # pre-stage the next cycle so rollover is seamless on its effective date
                if self.config.stage_next and not dry_run:
                    nxt = self._next_entry(m, pid)
                    inv_now = self.inventory.get(pid) or {}
                    if nxt and inv_now.get("staged") != nxt.cycle:
                        try:
                            self.install_pack(nxt, make_current=False, remote=remote)
                            self.inventory.set_staged(pid, nxt.cycle, nxt.sha256)
                            self.log(f"  staged next: {pid} {nxt.cycle} (effective {nxt.effective})")
                        except (VerificationError, NotImplementedError, OSError) as e:
                            # pre-staging is best effort: the live cycle is good,
                            # and the next run retries it
                            self.log(f"  stage-next skipped for {pid}: {e}")

                self._prune(pid, entries[0].kind)
        finally:
            self.inventory.save()
        return results

    def _prune(self, pid: str, kind: str) -> None:
        """Remove version dirs for this pack other than current + staged, to
        bound SD-card use. Operates on the pack's own subdir — per-provider
        kinds nest the pack id, so prune must not run on the shared base dir
        (that would delete sibling providers)."""
        if kind not in SQLITE_KINDS:
            return
        inv = self.inventory.get(pid) or {}
        keep = {inv.get("current"), inv.get("staged")} - {None}
        base = self.config.root / _sqlite_subdir(kind, pid)[0]
        if not base.is_dir():
            return
        cur_target = self._current_target(base)
        import shutil
        for child in base.iterdir():
            if child.is_dir() and child.name not in keep and child.name != cur_target:
                shutil.rmtree(child, ignore_errors=True)

    # --- USB import ---
    def import_dir(self, path: str | Path, *, dry_run: bool = False) -> list[PackStatus]:
        """Install from a local directory (the USB sneakernet path). The
        directory's manifest copy is signature-verified exactly like the
        network one."""
        local = LocalDirRemote(path)
        return self.update(dry_run=dry_run, remote=local)
