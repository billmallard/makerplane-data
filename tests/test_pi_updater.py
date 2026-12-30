# SPDX-License-Identifier: Apache-2.0
"""pyefis_data end-to-end — the Pi updater against real orchestrator-built,
signed packs served from a local directory (no network, no pyEfis tools).

The build side (CyclicalRunner) produces the exact bytes the Pi consumes, so
these tests exercise the real sign->verify and manifest contract across both
halves of the system."""

import datetime as dt
import json
import sqlite3
from functools import partial
from pathlib import Path

import pytest
import nacl.exceptions

from packtools import signing
from packtools.run_cyclical import CyclicalRunner
from packtools.schema_guard import NULL_GUARD
from packtools.sources import SOURCES
from packtools.upload import LocalStore
from tests.gatefake import STANDIN, standin_reporter

from pyefis_data import cli, core
from pyefis_data.config import Config
from pyefis_data.core import Updater, LocalDirRemote, CURRENT, MISSING, UPDATE, VerificationError

TODAY = dt.date(2026, 6, 14)
ORIGIN = "https://test.local"


def _fake_fetch(url, work_dir, member=None):
    d = Path(work_dir) / "x"
    d.mkdir(parents=True, exist_ok=True)
    (d / "f").write_text("x")
    return d


def _fake_build(input_dir, out):
    con = sqlite3.connect(str(out))
    con.execute("CREATE TABLE t (x INTEGER)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    return Path(out)


def build_store(tmp_path, keypair=None):
    """Run the real pipeline into a LocalStore; return (store_root, pubkey).
    Pass ``keypair`` to keep the secret key for re-signing an edited manifest."""
    sk, pub = keypair or signing.generate_keypair()
    store = LocalStore(tmp_path / "r2")
    CyclicalRunner(reporter=standin_reporter,
        store=store, secret=sk, work_dir=tmp_path / "wbuild",
        url_base=f"{ORIGIN}/packs", fetcher=_fake_fetch,
        builders={"airports": _fake_build, "obstacles": _fake_build},
        guard=NULL_GUARD,          # fake FAA data; real guard tested separately
        today=TODAY,
    ).run([SOURCES["airports-conus"], SOURCES["obstacles-conus"]])
    return store.root, pub


def make_updater(tmp_path, pub, *, remote_root=None, packs=("airports-conus", "obstacles-conus")):
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=packs)
    remote = LocalDirRemote(remote_root) if remote_root else None
    return Updater(cfg, pub, remote=remote, today=TODAY)


class CountingRemote:
    def __init__(self, inner):
        self.inner, self.downloads = inner, 0

    def get_bytes(self, url, timeout=30):
        return self.inner.get_bytes(url)

    def download(self, url, dest, progress=None):
        self.downloads += 1
        return self.inner.download(url, dest, progress=progress)


def test_selection_navdata_by_kind_bulk_opt_in(tmp_path):
    """Default tracks core navdata kinds; terrain is opt-in by region."""
    import datetime as _dt
    from packtools.manifest import Manifest, PackEntry
    m = Manifest.new("2026-06-14T00:00:00Z")
    m.upsert(PackEntry(id="airports-conus", kind="navdata", cycle="2606",
                       bytes=1, sha256="a"*64, url="u", effective="2026-06-11",
                       expires="2026-07-09"))
    m.upsert(PackEntry(id="obstacles-conus", kind="obstacles", cycle="260611",
                       bytes=1, sha256="a"*64, url="u", effective="2026-06-11",
                       expires="2026-08-06"))
    m.upsert(PackEntry(id="terrain-us-west", kind="terrain", cycle="2024ed",
                       bytes=1, sha256="a"*64, url="u", regions=["us-west"]))

    # Fresh defaults: navdata + obstacles, NOT terrain.
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi1")
    up = Updater(cfg, "x", today=TODAY)
    assert up._tracked_ids(m) == ["airports-conus", "obstacles-conus"]

    # Opt into the us-west region: terrain joins.
    cfg2 = Config(base_url=ORIGIN, root=tmp_path / "pi2", regions=("us-west",))
    up2 = Updater(cfg2, "x", today=TODAY)
    assert "terrain-us-west" in up2._tracked_ids(m)


def test_status_json_is_rich(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()
    up2 = make_updater(tmp_path, pub, remote_root=root)
    rows = {r.pack_id: r for r in up2.status()}
    a = rows["airports-conus"]
    assert a.name == "Airports & Runways"
    assert a.kind == "navdata" and a.cycle == "2606"
    assert a.severity == "none"
    d = a.as_dict()
    assert set(d) >= {"id", "name", "kind", "status", "severity", "cycle",
                      "expires", "days", "detail", "effective", "next_cycle",
                      "next_effective", "next_staged", "notice"}


def test_status_rows_carry_installed_entry_notice(tmp_path):
    """Each status row carries the notice of the manifest entry for the
    INSTALLED cycle (pyEfis's About screen reads it from status.json): ""
    before install, the installed cycle's text after -- not the pre-staged
    next cycle's -- and "" for an entry that predates the field or carries
    a malformed value."""
    sk, pub = signing.generate_keypair()
    root, _ = build_store(tmp_path, keypair=(sk, pub))
    mpath = root / "manifest.json"
    obj = json.loads(mpath.read_bytes())
    for p in obj["packs"]:
        if p["id"] == "airports-conus":
            p["notice"] = f"airports notice for {p['cycle']}"
        else:
            p["notice"] = None          # malformed; must not leak or raise
    mpath.write_bytes((json.dumps(obj, indent=2, sort_keys=True) + "\n").encode())
    signing.sign_file(mpath, sk)

    up = make_updater(tmp_path, pub, remote_root=root)
    before = {r.pack_id: r for r in up.status()}
    assert all(r.cycle == "" and r.notice == "" for r in before.values())
    assert all(d["notice"] == "" for d in cli._status_doc(up)["packs"])

    up.update()
    up2 = make_updater(tmp_path, pub, remote_root=root)
    rows = {r.pack_id: r for r in up2.status()}
    a, o = rows["airports-conus"], rows["obstacles-conus"]
    assert a.cycle == "2606" and a.next_cycle == "2607"
    assert a.notice == "airports notice for 2606"
    assert o.cycle and o.notice == ""
    doc = {d["id"]: d for d in cli._status_doc(up2)["packs"]}
    assert doc["airports-conus"]["notice"] == "airports notice for 2606"
    assert doc["obstacles-conus"]["notice"] == ""


def test_status_detail_spells_out_cycle_dates(tmp_path):
    """The CLI/status.json mirror the catalog site: the happy path names
    the cycle's validity window and surfaces the pre-published (staged)
    next cycle, not just the word "current"."""
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()   # installs 2606, pre-stages 2607
    up2 = make_updater(tmp_path, pub, remote_root=root)
    rows = {r.pack_id: r for r in up2.status()}

    a = rows["airports-conus"]
    assert a.effective and a.expires
    assert f"effective {a.effective} to {a.expires}" in a.detail
    assert a.next_cycle == "2607" and a.next_staged
    assert f"next 2607 from {a.next_effective} (staged)" in a.detail

    o = rows["obstacles-conus"]     # DOF: no next cycle in the fixture
    assert f"effective {o.effective} to {o.expires}" in o.detail
    assert o.next_cycle is None and "next" not in o.detail


def test_status_missing_detail_includes_window(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    rows = {r.pack_id: r for r in up.status()}   # nothing installed yet
    a = rows["airports-conus"]
    assert a.status == MISSING
    assert "available: 2606 (effective " in a.detail


def test_update_refreshes_status_doc(tmp_path):
    """`update` must leave a fresh status doc (this is what flips the EFIS
    boot screen amber->green after a manual Update)."""
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()
    doc = cli._status_doc(up)
    assert doc["ok"] and doc["worst"] == "none"        # all current after install
    assert {p["id"] for p in doc["packs"]} == {"airports-conus", "obstacles-conus"}
    out = tmp_path / "sj.json"
    cli._write_status_json(doc, out)
    import json
    assert json.loads(out.read_text())["packs"][0]["severity"] in ("none", "white", "amber")
    # BRF15: the updater names its own build for pyEfis's About screen.
    from pyefis_data import __version__
    assert json.loads(out.read_text())["updater"]["version"] == __version__
    assert "build" in doc["updater"]


def test_status_missing_then_current(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    assert all(r.status == MISSING for r in up.status())
    up.update()
    up2 = make_updater(tmp_path, pub, remote_root=root)   # reloads inventory
    assert all(r.status == CURRENT for r in up2.status())


def test_update_installs_verifies_and_flips_current(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()
    piroot = tmp_path / "pi"

    # current cycle installed under the canonical filename
    assert (piroot / "navdata" / "2606" / "airports.sqlite").exists()
    assert (piroot / "obstacles" / "260611" / "obstacles.sqlite").exists()
    # current pointer resolves to the right cycle
    assert up._current_target(piroot / "navdata") == "2606"
    # next AIRAC cycle pre-staged (not current)
    assert (piroot / "navdata" / "2607" / "airports.sqlite").exists()
    assert up._current_target(piroot / "navdata") == "2606"
    # inventory reflects it
    assert up.inventory.get("airports-conus")["current"] == "2606"
    assert up.inventory.get("airports-conus")["staged"] == "2607"


def test_installed_sqlite_is_real_and_matches_manifest_sha(tmp_path):
    import hashlib
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()
    f = tmp_path / "pi" / "navdata" / "2606" / "airports.sqlite"
    con = sqlite3.connect(str(f))
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
    con.close()
    m = up.fetch_manifest()
    e = next(p for p in m.packs if p.cycle == "2606")
    assert hashlib.sha256(f.read_bytes()).hexdigest() == e.sha256


def test_update_is_idempotent(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()
    counting = CountingRemote(LocalDirRemote(root))
    up.remote = counting
    up.update()
    assert counting.downloads == 0          # nothing re-downloaded


def test_bad_sha_leaves_current_untouched(tmp_path):
    root, pub = build_store(tmp_path)
    # Corrupt the current airports pack bytes (sha no longer matches manifest).
    pack = root / "packs" / "airports-conus-2606.pack"
    pack.write_bytes(pack.read_bytes() + b"tamper")
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()
    # airports failed verification -> nothing installed, error recorded
    assert up.errors
    assert not (tmp_path / "pi" / "navdata" / "current").exists()
    assert up.inventory.get("airports-conus") is None
    # obstacles still installed fine (independent)
    assert (tmp_path / "pi" / "obstacles" / "260611" / "obstacles.sqlite").exists()


def test_bad_sha_is_reported_as_pack_unverified_not_expired(tmp_path):
    """A pack that fails its sha256 gets its own status word (BRF61). Before,
    it was reported EXPIRED, so the pilot read a currency fault for what was a
    verification fault."""
    root, pub = build_store(tmp_path)
    pack = root / "packs" / "airports-conus-2606.pack"
    pack.write_bytes(pack.read_bytes() + b"tamper")
    up = make_updater(tmp_path, pub, remote_root=root)
    rows = {r.pack_id: r for r in up.update()}
    assert rows["airports-conus"].status == core.PACK_UNVERIFIED
    assert rows["airports-conus"].status != core.EXPIRED
    assert "sha256 mismatch" in rows["airports-conus"].detail
    assert rows["obstacles-conus"].status == CURRENT
    assert core.PACK_UNVERIFIED in cli._ATTENTION
    assert core.SEVERITY[core.PACK_UNVERIFIED] == "amber"


class FailingRemote:
    """Delegates to ``inner`` but raises ``exc`` on download number ``fail_on``
    (1-based). Records every URL it was asked for."""

    def __init__(self, inner, fail_on, exc):
        self.inner, self.fail_on, self.exc = inner, fail_on, exc
        self.urls = []

    def get_bytes(self, url, timeout=30):
        return self.inner.get_bytes(url)

    def download(self, url, dest, progress=None):
        self.urls.append(url)
        if len(self.urls) == self.fail_on:
            raise self.exc
        return self.inner.download(url, dest, progress=progress)


def test_stage_next_connection_error_does_not_abort_update(tmp_path):
    """BRF61: a ConnectionError while pre-staging the next cycle (here the
    second download: airports-conus 2607) used to escape update(), so
    installed.json was never written -- the airports pack that had just been
    flipped current went unrecorded -- and obstacles was never tried."""
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    remote = FailingRemote(LocalDirRemote(root), 2, ConnectionError("link dropped"))
    up.remote = remote
    rows = {r.pack_id: r for r in up.update()}

    assert remote.urls[1].endswith("airports-conus-2607.pack")
    # current packs recorded on disk
    inv = json.loads((tmp_path / "pi" / "installed.json").read_text())
    assert inv["packs"]["airports-conus"]["current"] == "2606"
    assert "staged" not in inv["packs"]["airports-conus"]
    assert inv["packs"]["obstacles-conus"]["current"] == "260611"
    # the next pack was still tried, and installed
    assert any(u.endswith("obstacles-conus-260611.pack") for u in remote.urls[2:])
    assert rows["airports-conus"].status == CURRENT
    assert rows["obstacles-conus"].status == CURRENT
    # a failed pre-stage leaves the live data good: not an update error
    assert up.errors == []


def test_current_download_connection_error_does_not_abort_update(tmp_path):
    """The same transport fault on a current-cycle download is recorded
    against that pack (still UPDATE AVAILABLE, live data untouched) and the
    remaining packs are still tried and recorded."""
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    remote = FailingRemote(LocalDirRemote(root), 1, ConnectionError("link dropped"))
    up.remote = remote
    rows = {r.pack_id: r for r in up.update()}

    assert rows["airports-conus"].status == UPDATE
    assert "download failed" in rows["airports-conus"].detail
    assert not (tmp_path / "pi" / "navdata" / "current").exists()
    assert up.errors and up.errors[0].startswith("airports-conus:")
    inv = json.loads((tmp_path / "pi" / "installed.json").read_text())
    assert "airports-conus" not in inv["packs"]
    assert inv["packs"]["obstacles-conus"]["current"] == "260611"


def test_cli_update_exits_2_on_a_download_failure(tmp_path, monkeypatch, capsys):
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    monkeypatch.setattr(cli, "Updater", partial(Updater, today=TODAY))
    monkeypatch.setattr("pyefis_data.config.default_status_path",
                        lambda: tmp_path / "status.json")
    real_download = LocalDirRemote.download
    calls = []

    def flaky(self, url, dest, progress=None):
        calls.append(url)
        if len(calls) == 1:
            raise ConnectionError("link dropped")
        return real_download(self, url, dest, progress=progress)

    monkeypatch.setattr(LocalDirRemote, "download", flaky)
    rc = cli.main(["--base-url", ORIGIN, "--root", str(tmp_path / "pi"),
                   "update", "--source", str(root)])
    assert rc == 2
    assert "1 pack error(s)" in capsys.readouterr().err


def test_cancel_mid_update_still_records_flipped_pack(tmp_path):
    """A user Cancel raised during the second download unwinds update(), but
    the airports pack already flipped current is written to installed.json."""
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.remote = FailingRemote(LocalDirRemote(root), 2, cli.UpdateCancelled())
    with pytest.raises(cli.UpdateCancelled):
        up.update()
    inv = json.loads((tmp_path / "pi" / "installed.json").read_text())
    assert inv["packs"]["airports-conus"]["current"] == "2606"
    assert up._current_target(tmp_path / "pi" / "navdata") == "2606"


def test_bad_signature_is_refused(tmp_path):
    root, pub = build_store(tmp_path)
    manifest = root / "manifest.json"
    manifest.write_bytes(manifest.read_bytes().replace(b"airports", b"a1rports"))
    up = make_updater(tmp_path, pub, remote_root=root)
    # every signature failure is a VerificationError (PACKSIG1), never a
    # bare BadSignatureError a caller could read as "offline"
    with pytest.raises(VerificationError) as ei:
        up.update()
    assert isinstance(ei.value.__cause__, nacl.exceptions.BadSignatureError)
    assert not (tmp_path / "pi" / "navdata").exists()    # nothing installed


def test_offline_uses_cached_manifest(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    up.update()                                   # caches a verified manifest

    class Dead:
        def get_bytes(self, url, timeout=30):
            raise ConnectionError("no network")

        def download(self, url, dest):
            raise ConnectionError("no network")

    up.remote = Dead()
    rows = up.status()                            # must fall back to cache
    assert any(r.status == CURRENT for r in rows)


def _sign_manifest_dir(tmp_path, obj, sk):
    """A hand-built signed manifest served from a directory, for exercising
    fetch_manifest() without running the full pack-build pipeline."""
    remote_dir = tmp_path / "remote"
    remote_dir.mkdir(exist_ok=True)
    raw = (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode()
    (remote_dir / "manifest.json").write_bytes(raw)
    signing.sign_file(remote_dir / "manifest.json", sk)
    return remote_dir


def test_unknown_pack_kind_is_skipped_not_fatal(tmp_path):
    """A manifest published by a newer packtools that knows a pack kind this
    client predates must not lose every OTHER pack too (AER-1935) -- an
    older device tracking an older branch will see this the moment a new
    kind's first pack is published anywhere upstream of it."""
    sk, pub = signing.generate_keypair()
    obj = {
        "manifest_version": 1, "generated": "2026-06-14T00:00:00Z",
        "packs": [
            {"id": "navdata-conus", "kind": "navdata", "cycle": "2606",
             "bytes": 1, "sha256": "a" * 64, "url": f"{ORIGIN}/p.pack",
             "effective": "2026-06-11", "expires": "2026-07-09"},
            {"id": "bogus-conus", "kind": "BOGUS", "cycle": "2609",
             "bytes": 1, "sha256": "b" * 64, "url": f"{ORIGIN}/q.pack"},
        ],
        "regions": {},
    }
    remote_dir = _sign_manifest_dir(tmp_path, obj, sk)
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=("navdata-conus",))
    up = Updater(cfg, pub, remote=LocalDirRemote(remote_dir), today=TODAY)
    m = up.fetch_manifest()
    assert [p.id for p in m.packs] == ["navdata-conus"]
    assert m.dropped_kinds == ["BOGUS"]


def test_device_ignores_unknown_manifest_fields(tmp_path):
    """Old devices keep working when the manifest grows fields (AER-4099).

    The testing-visibility fields (report_url, report_sha256, origin, notice,
    build_commit) are unknown to every device released before them, and the
    next revision will add fields unknown to this one. Stand in for both
    with fields this client has never heard of, per pack and at top level,
    on a real built-and-signed catalog: the device must still verify,
    select, download, sha-check and install exactly as before."""
    sk, pub = signing.generate_keypair()
    root, _ = build_store(tmp_path, keypair=(sk, pub))
    mpath = root / "manifest.json"
    obj = json.loads(mpath.read_bytes())
    obj["future_top_level"] = {"anything": [1, 2, 3]}
    for p in obj["packs"]:
        p.update({
            "report_url": f"{ORIGIN}/reports/{p['id']}/{p['cycle']}/report.json",
            "report_sha256": "c" * 64, "origin": "a-value-no-client-knows",
            "notice": "x", "build_commit": "d" * 40,
            "future_field": {"nested": True}, "future_list": ["a"],
        })
    mpath.write_bytes((json.dumps(obj, indent=2, sort_keys=True) + "\n").encode())
    signing.sign_file(mpath, sk)

    up = make_updater(tmp_path, pub, remote_root=root)
    m = up.fetch_manifest()
    assert {p.id for p in m.packs} == {"airports-conus", "obstacles-conus"}
    assert m.dropped_kinds == []
    up.update()
    piroot = tmp_path / "pi"
    assert (piroot / "navdata" / "2606" / "airports.sqlite").exists()
    assert up._current_target(piroot / "navdata") == "2606"
    assert all(r.status == CURRENT for r in up.status())


def test_catalog_rejected_manifest_is_not_reported_as_offline(tmp_path):
    """A manifest that fetches and verifies fine but fails to parse is a
    broken catalog, not a network problem -- it must be reported as itself
    (ManifestError), never silently swapped for a stale cache under an
    'offline' label, and it must never overwrite the last good cache."""
    sk, pub = signing.generate_keypair()
    good_obj = {
        "manifest_version": 1, "generated": "2026-06-14T00:00:00Z",
        "packs": [{"id": "navdata-conus", "kind": "navdata", "cycle": "2606",
                   "bytes": 1, "sha256": "a" * 64, "url": f"{ORIGIN}/p.pack",
                   "effective": "2026-06-11", "expires": "2026-07-09"}],
        "regions": {},
    }
    remote_dir = _sign_manifest_dir(tmp_path, good_obj, sk)
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=("navdata-conus",))
    up = Updater(cfg, pub, remote=LocalDirRemote(remote_dir), today=TODAY)
    up.fetch_manifest()                              # populates a good cache
    cached_raw = (tmp_path / "pi" / "manifest.json").read_bytes()

    # Replace with a manifest that is genuinely structurally broken (not just
    # an unrecognized kind, which is now tolerated) -- missing a required field.
    bad_obj = {
        "manifest_version": 1, "generated": "2026-06-15T00:00:00Z",
        "packs": [{"id": "navdata-conus", "kind": "navdata", "cycle": "2607"}],
        "regions": {},
    }
    _sign_manifest_dir(tmp_path, bad_obj, sk)

    logs = []
    up.log = logs.append
    with pytest.raises(core.ManifestError):
        up.fetch_manifest()
    assert not any("offline" in line for line in logs)
    # the bad manifest must not have clobbered the last good cache
    assert (tmp_path / "pi" / "manifest.json").read_bytes() == cached_raw


def test_offline_self_heals_a_cache_poisoned_before_the_fix(tmp_path):
    """Before AER-1935, fetch_manifest() wrote the raw bytes to cache *before*
    parsing them, so a device that ever received a manifest with an
    unrecognized kind was left with that manifest on disk permanently. A
    device upgraded to the fix does not get that stale cache cleaned up for
    it -- nothing deletes or rewrites it. The fix must still work on exactly
    that leftover file, with no network, or the upgrade alone doesn't clear
    the symptom."""
    sk, pub = signing.generate_keypair()
    poisoned_obj = {
        "manifest_version": 1, "generated": "2026-06-14T00:00:00Z",
        "packs": [
            {"id": "navdata-conus", "kind": "navdata", "cycle": "2606",
             "bytes": 1, "sha256": "a" * 64, "url": f"{ORIGIN}/p.pack",
             "effective": "2026-06-11", "expires": "2026-07-09"},
            {"id": "bogus-conus", "kind": "BOGUS", "cycle": "2609",
             "bytes": 1, "sha256": "b" * 64, "url": f"{ORIGIN}/q.pack"},
        ],
        "regions": {},
    }
    raw = (json.dumps(poisoned_obj, indent=2, sort_keys=True) + "\n").encode()
    sig = signing.sign(raw, sk)
    root = tmp_path / "pi"
    root.mkdir(parents=True)
    # Written directly, not via fetch_manifest(): this is what the pre-fix
    # write-before-parse left behind, not a state this test can reach by
    # calling the (now fixed) updater against a live remote.
    (root / "manifest.json").write_bytes(raw)
    (root / "manifest.json.minisig").write_text(sig, encoding="ascii")

    class Dead:
        def get_bytes(self, url, timeout=30):
            raise ConnectionError("no network")

        def download(self, url, dest):
            raise ConnectionError("no network")

    cfg = Config(base_url=ORIGIN, root=root, packs=("navdata-conus",))
    up = Updater(cfg, pub, remote=Dead(), today=TODAY)
    logs = []
    up.log = logs.append
    m = up.fetch_manifest()
    assert [p.id for p in m.packs] == ["navdata-conus"]
    assert m.dropped_kinds == ["BOGUS"]
    assert any("offline" in line for line in logs)


# --- replayed older manifest (CERT3, AER-5033) ------------------------------
# A valid signature proves who signed a manifest, not when. Without a recency
# check, a stale CDN edge, a hostile network or an old USB stick could serve
# an older, still validly signed manifest and the device would treat its
# superseded cycles as current.

def _navdata_manifest(generated, cycle, effective, expires):
    return {
        "manifest_version": 1, "generated": generated,
        "packs": [{"id": "navdata-conus", "kind": "navdata", "cycle": cycle,
                   "bytes": 1, "sha256": "a" * 64,
                   "url": f"{ORIGIN}/packs/navdata-conus-{cycle}.pack",
                   "effective": effective, "expires": expires}],
        "regions": {},
    }


NEWER = _navdata_manifest("2026-06-14T00:00:00Z", "2606", "2026-06-11", "2026-07-09")
OLDER = _navdata_manifest("2026-06-01T00:00:00Z", "2605", "2026-05-14", "2026-06-30")


def _replay_setup(tmp_path, **kw):
    """A device that has trusted NEWER (cached, 2606 installed), now served a
    validly signed OLDER manifest whose 2605 window still covers today."""
    sk, pub = signing.generate_keypair()
    remote_dir = _sign_manifest_dir(tmp_path, NEWER, sk)
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=("navdata-conus",))
    up = Updater(cfg, pub, remote=LocalDirRemote(remote_dir), today=TODAY, **kw)
    up.fetch_manifest()
    up.inventory.set_current("navdata-conus", "2606", "a" * 64, kind="navdata")
    up.inventory.save()
    cached_raw = (tmp_path / "pi" / "manifest.json").read_bytes()
    _sign_manifest_dir(tmp_path, OLDER, sk)
    logs = []
    up.log = logs.append
    return up, sk, cached_raw, logs


def test_replayed_older_manifest_is_refused(tmp_path):
    up, _sk, cached_raw, logs = _replay_setup(tmp_path)
    m = up.fetch_manifest()
    assert m.generated == NEWER["generated"]          # kept the newer cache
    assert [e.cycle for e in m.packs] == ["2606"]
    assert up.manifest_generated == NEWER["generated"]
    assert (tmp_path / "pi" / "manifest.json").read_bytes() == cached_raw
    assert up.rollback_refused == {"offered": OLDER["generated"],
                                   "cached": NEWER["generated"]}
    assert any("refused" in line and OLDER["generated"] in line for line in logs)


def test_replayed_older_manifest_installs_nothing(tmp_path):
    up, _sk, _raw, _logs = _replay_setup(tmp_path)
    counting = CountingRemote(up.remote)
    up.remote = counting
    rows = up.update()
    assert counting.downloads == 0
    assert up.inventory.get("navdata-conus")["current"] == "2606"
    assert [(r.pack_id, r.status) for r in rows] == [("catalog", core.ROLLBACK)]


def test_replayed_older_manifest_shows_on_data_status(tmp_path):
    """The Data Status screen renders every row of status.json, so the
    refusal is a row there (and lifts the DATA annunciation off 'none')."""
    up, _sk, _raw, _logs = _replay_setup(tmp_path)
    doc = cli._status_doc(up)
    row = next(p for p in doc["packs"] if p["id"] == "catalog")
    assert row["name"] == "Catalog"
    assert row["status"] == core.ROLLBACK
    assert row["severity"] == "white"
    assert OLDER["generated"] in row["detail"] and NEWER["generated"] in row["detail"]
    assert doc["worst"] == "white" and doc["any_attention"]
    nav = next(p for p in doc["packs"] if p["id"] == "navdata-conus")
    assert nav["status"] == CURRENT and nav["cycle"] == "2606"


def test_newer_manifest_after_a_refusal_is_accepted(tmp_path):
    up, sk, _raw, _logs = _replay_setup(tmp_path)
    up.fetch_manifest()
    assert up.rollback_refused
    newest = _navdata_manifest("2026-06-15T00:00:00Z", "2606", "2026-06-11", "2026-07-09")
    _sign_manifest_dir(tmp_path, newest, sk)
    m = up.fetch_manifest()
    assert m.generated == newest["generated"]
    assert up.rollback_refused is None
    assert not any(r.pack_id == "catalog" for r in up.status())


def test_same_manifest_refetched_is_not_a_rollback(tmp_path):
    sk, pub = signing.generate_keypair()
    remote_dir = _sign_manifest_dir(tmp_path, NEWER, sk)
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=("navdata-conus",))
    up = Updater(cfg, pub, remote=LocalDirRemote(remote_dir), today=TODAY)
    up.fetch_manifest()
    up.fetch_manifest()
    assert up.rollback_refused is None


def test_unverifiable_cache_is_no_baseline(tmp_path):
    """A cache whose signature no longer checks out was never trusted, so it
    cannot hold back a validly signed manifest (same rule as offline use)."""
    up, _sk, _raw, _logs = _replay_setup(tmp_path)
    (tmp_path / "pi" / "manifest.json.minisig").write_text("garbage", encoding="ascii")
    m = up.fetch_manifest()
    assert m.generated == OLDER["generated"]
    assert up.rollback_refused is None


def test_allow_rollback_accepts_older_manifest_and_logs_it(tmp_path):
    """The deliberate operator path: --allow-rollback takes the older
    manifest, makes it the cache, and leaves an audit line on disk."""
    up, _sk, _raw, logs = _replay_setup(tmp_path, allow_rollback=True)
    m = up.fetch_manifest()
    assert m.generated == OLDER["generated"]
    assert up.rollback_refused is None
    cached = json.loads((tmp_path / "pi" / "manifest.json").read_bytes())
    assert cached["generated"] == OLDER["generated"]
    assert any("ROLLBACK ACCEPTED" in line for line in logs)
    lines = (tmp_path / "pi" / "rollback.log").read_text().splitlines()
    rec = json.loads(lines[-1])
    assert rec["offered"] == OLDER["generated"]
    assert rec["cached"] == NEWER["generated"]
    assert rec["at"] and rec["source"] == str(tmp_path / "remote")


def test_cli_update_refuses_rollback_then_allows_it(tmp_path, monkeypatch, capsys):
    up, _sk, _raw, _logs = _replay_setup(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (up.public_key,))
    monkeypatch.setattr(cli, "Updater", partial(Updater, today=TODAY))
    monkeypatch.setattr("pyefis_data.config.default_status_path",
                        lambda: tmp_path / "status.json")
    base = ["--base-url", ORIGIN, "--root", str(tmp_path / "pi")]
    src = str(tmp_path / "remote")

    rc = cli.main(base + ["update", "--source", src])
    assert rc == 2
    assert "--allow-rollback" in capsys.readouterr().err
    status = json.loads((tmp_path / "status.json").read_text())
    assert any(p["id"] == "catalog" for p in status["packs"])

    # A dry run cannot carry the override: the fetch alone would roll back.
    rc = cli.main(base + ["update", "--source", src, "--allow-rollback", "--dry-run"])
    assert rc == 2
    assert not (tmp_path / "pi" / "rollback.log").exists()
    cached = json.loads((tmp_path / "pi" / "manifest.json").read_bytes())
    assert cached["generated"] == NEWER["generated"]

    for sub in (["update", "--source", src], ["import", src]):
        args = cli.build_parser().parse_args(base + sub + ["--allow-rollback"])
        assert cli._updater(args).allow_rollback is True


def test_import_dir_via_cli_offline(tmp_path, monkeypatch):
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))   # cli embeds the prod key; sub the test one
    # Pin the updater's clock: the CLI path has no today seam, so without this it
    # uses the real date and cycle 2606 (expires 2026-07-09) reads as expired ->
    # select() returns None -> nothing installs. Mirrors make_updater(today=TODAY).
    monkeypatch.setattr(cli, "Updater", partial(Updater, today=TODAY))
    piroot = tmp_path / "pi"
    rc = cli.main(["--base-url", ORIGIN, "--root", str(piroot),
                   "import", str(root)])
    assert rc == 0
    assert (piroot / "navdata" / "2606" / "airports.sqlite").exists()


def test_cli_verify_file(tmp_path, monkeypatch):
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    assert cli.main(["verify", str(root / "manifest.json")]) == 0
    # tamper -> non-zero
    (root / "manifest.json").write_bytes(b"{}")
    assert cli.main(["verify", str(root / "manifest.json")]) == 2


def test_catalog_cli_via_source(tmp_path, monkeypatch, capsys):
    """`catalog --json --source <dir>` lists the whole catalog from a USB/local
    dir, with the picker fields and the tracked/installed flags."""
    import json
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    capsys.readouterr()                 # discard build_store's progress output
    rc = cli.main(["--base-url", ORIGIN, "--root", str(tmp_path / "pi"),
                   "catalog", "--json", "--source", str(root)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"]
    assert {p["id"] for p in out["packs"]} == {"airports-conus", "obstacles-conus"}
    a = next(p for p in out["packs"] if p["id"] == "airports-conus")
    assert a["bytes"] > 0 and a["tracked"] is True and a["installed"] is False
    # catalog doc also carries storage info for the picker's free-space readout
    assert out["storage"]["root"].endswith("pi")
    assert isinstance(out["storage"]["free_bytes"], int)
    # and the measured installed total (PACKSIZE1); the root holds no data yet
    assert isinstance(out["storage"]["used_bytes"], int)


def test_update_only_persists_and_installs(tmp_path, monkeypatch):
    """`update --only <id> --source <dir>` installs exactly the selection and
    writes it to data.yaml (core kinds emptied so the resolved set == the
    selection), so the next auto-update tracks the same set."""
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    monkeypatch.setattr(cli, "Updater", partial(Updater, today=TODAY))  # pin clock (see import test)
    piroot = tmp_path / "pi"
    cfgpath = tmp_path / "data.yaml"
    rc = cli.main(["--config", str(cfgpath), "--base-url", ORIGIN, "--root", str(piroot),
                   "update", "--only", "airports-conus", "--source", str(root)])
    assert rc == 0
    # exactly the selection installed; obstacles (a default-tracked kind) skipped
    assert (piroot / "navdata" / "2606" / "airports.sqlite").exists()
    assert not (piroot / "obstacles").exists()
    # selection persisted as an explicit packs list
    saved = Config.load(cfgpath)
    assert saved.packs == ("airports-conus",)
    assert saved.track_kinds == () and saved.regions == ()


def test_update_only_persists_root_when_given(tmp_path, monkeypatch):
    """A --root passed with --only (picker storage chooser) installs there AND
    persists the new data root to data.yaml."""
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    monkeypatch.setattr(cli, "Updater", partial(Updater, today=TODAY))  # pin clock (see import test)
    cfgpath = tmp_path / "data.yaml"
    newroot = tmp_path / "usbssd"
    rc = cli.main(["--config", str(cfgpath), "--base-url", ORIGIN,
                   "--root", str(newroot), "update", "--only", "airports-conus",
                   "--source", str(root)])
    assert rc == 0
    saved = Config.load(cfgpath)
    assert saved.packs == ("airports-conus",) and saved.root == newroot
    assert (newroot / "navdata" / "2606" / "airports.sqlite").exists()


def test_update_removes_deselected_pack(tmp_path):
    """Deselecting a pack (tracked set shrinks) removes it from the drive on the
    next update -- the picker is the desired state."""
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)        # airports + obstacles
    up.update()
    piroot = tmp_path / "pi"
    assert (piroot / "obstacles" / "260611" / "obstacles.sqlite").exists()
    # reconfigure to airports only (explicit packs, no kind defaults) -> obstacles drops
    cfg = Config(base_url=ORIGIN, root=piroot, packs=("airports-conus",),
                 track_kinds=(), regions=())
    up2 = Updater(cfg, pub, remote=LocalDirRemote(root), today=TODAY)
    rows = up2.update()
    assert not (piroot / "obstacles").exists()               # removed from disk
    assert (piroot / "navdata" / "2606" / "airports.sqlite").exists()   # kept
    assert up2.inventory.get("obstacles-conus") is None
    assert any(r.pack_id == "obstacles-conus" and "removed" in r.detail for r in rows)


def test_update_emits_progress_events(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    events = []
    up.progress = events.append
    up.update()
    kinds = [e["event"] for e in events]
    assert "begin" in kinds and "pack" in kinds and "progress" in kinds
    begin = next(e for e in events if e["event"] == "begin")
    assert begin["total"] == 2                       # airports + obstacles need install
    pcts = [e["pct"] for e in events
            if e["event"] == "progress" and e.get("id") == "airports-conus"]
    assert 100 in pcts                               # reaches complete


def test_update_progress_flag_prints_json(tmp_path, monkeypatch, capsys):
    import json
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    monkeypatch.setattr(cli, "Updater", partial(Updater, today=TODAY))  # pin clock (see import test)
    capsys.readouterr()
    cli.main(["--base-url", ORIGIN, "--root", str(tmp_path / "pi"),
              "update", "--source", str(root), "--progress"])
    events = [json.loads(l) for l in capsys.readouterr().out.splitlines()
              if l.startswith("{")]
    assert any(e["event"] == "begin" for e in events)
    assert any(e["event"] == "pack" for e in events)


def test_update_cancel_cleans_staging_and_exits_130(tmp_path, monkeypatch, capsys):
    """A user cancel (SIGTERM -> UpdateCancelled) unwinds the update cleanly:
    the partial staging file is dropped, a 'canceled' event is emitted for the
    UI, and the exit code is the distinct CANCELED_RC (not the verify-error 2).
    Installed data is never touched -- here we drive the cancel via the same
    exception the signal handler raises, without delivering a real signal."""
    import json
    root, pub = build_store(tmp_path)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    piroot = tmp_path / "pi"

    def fake_update(self, *, dry_run=False, remote=None):
        # mimic an interrupted download: a partial sits in staging/ when the
        # cancel arrives mid-transfer
        staging = self.config.root / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        # the fetcher streams to <name>.pack.part until the download completes
        (staging / "water-na-2026q2r4.pack.part").write_bytes(b"partial")
        raise cli.UpdateCancelled()

    monkeypatch.setattr(cli.Updater, "update", fake_update)
    capsys.readouterr()
    rc = cli.main(["--base-url", ORIGIN, "--root", str(piroot),
                   "update", "--source", str(root), "--progress"])
    assert rc == cli.CANCELED_RC == 130
    assert not list((piroot / "staging").glob("*.pack"))     # partial cleaned up
    events = [json.loads(l) for l in capsys.readouterr().out.splitlines()
              if l.startswith("{")]
    assert any(e.get("event") == "canceled" for e in events)  # UI told it stopped


def test_prune_keeps_per_provider_airport_packs(tmp_path):
    """Per-provider 'airports' packs install under airports/<pack_id>/<cycle>/.
    _prune must operate on that subdir, not the shared 'airports' base — else it
    deletes the just-installed pack and any sibling provider."""
    up = make_updater(tmp_path, "x")
    root = up.config.root
    for pid in ("airports-canada", "airports-mexico"):
        vdir = root / "airports" / pid / "2026.06"
        vdir.mkdir(parents=True)
        (vdir / "airports.sqlite").write_text("db")
        up._flip_current(root / "airports" / pid, "2026.06")
        up.inventory.set_current(pid, "2026.06", "sha", kind="airports")
    up._prune("airports-canada", "airports")
    assert (root / "airports" / "airports-canada" / "2026.06" / "airports.sqlite").exists()
    assert (root / "airports" / "airports-mexico" / "2026.06" / "airports.sqlite").exists()


def test_prune_removes_old_cycles(tmp_path):
    root, pub = build_store(tmp_path)
    up = make_updater(tmp_path, pub, remote_root=root)
    base = tmp_path / "pi" / "navdata"
    for cyc in ("2604", "2605", "2606"):
        (base / cyc).mkdir(parents=True, exist_ok=True)
        (base / cyc / "airports.sqlite").write_text("x")
    up._flip_current(base, "2606")
    up.inventory.set_current("airports-conus", "2606", "x", kind="navdata")
    up.inventory.set_staged("airports-conus", "2607", "x")
    (base / "2607").mkdir(exist_ok=True)
    up._prune("airports-conus", "navdata")
    remaining = sorted(p.name for p in base.iterdir() if p.is_dir())
    assert "2604" not in remaining and "2605" not in remaining
    assert "2606" in remaining and "2607" in remaining


def test_airspace_pack_installs_where_pyefis_reads_it(tmp_path):
    """pyEfis's moving-map airspace layer opens
    <root>/airspace/current/airspace.sqlite (AIRSP4, AER-7599). Before the kind
    was in SQLITE_KINDS the updater listed airspace-conus and never installed
    it, so this pins the whole path: verified download, canonical filename,
    current symlink, and default tracking on a fresh device."""
    import hashlib
    sk, pub = signing.generate_keypair()
    remote_dir = tmp_path / "remote"
    (remote_dir / "packs").mkdir(parents=True)
    pack = remote_dir / "packs" / "airspace-conus-2606.pack"
    con = sqlite3.connect(str(pack))
    con.execute("CREATE TABLE airspaces (id TEXT, geometry TEXT)")
    con.execute("INSERT INTO airspaces VALUES ('KDEN-B-A', 'x')")
    con.commit()
    con.close()
    obj = {
        "manifest_version": 1, "generated": "2026-06-14T00:00:00Z",
        "packs": [
            {"id": "airspace-conus", "kind": "airspace", "cycle": "2606",
             "bytes": pack.stat().st_size,
             "sha256": hashlib.sha256(pack.read_bytes()).hexdigest(),
             "url": f"{ORIGIN}/packs/airspace-conus-2606.pack",
             "effective": "2026-06-11", "expires": "2026-07-09",
             "regions": ["conus"]},
        ],
        "regions": {},
    }
    _sign_manifest_dir(tmp_path, obj, sk)
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi")      # default track_kinds
    up = Updater(cfg, pub, remote=LocalDirRemote(remote_dir), today=TODAY)
    assert up._tracked_ids(up.fetch_manifest()) == ["airspace-conus"]
    up.update()

    db = tmp_path / "pi" / "airspace" / "current" / "airspace.sqlite"
    assert db.is_file()
    assert up._current_target(tmp_path / "pi" / "airspace") == "2606"
    con = sqlite3.connect(str(db))
    assert con.execute("SELECT id FROM airspaces").fetchall() == [("KDEN-B-A",)]
    con.close()
    assert [r.status for r in up.status() if r.pack_id == "airspace-conus"] == [CURRENT]
