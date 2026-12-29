# SPDX-License-Identifier: Apache-2.0
"""STAMP1 (AER-9177): a manifest write is never stamped at or before the
live manifest it replaces. Devices refuse a manifest older than the one
they cached (CERT3), so a same-day retraction stamped at midnight, after a
publish stamped with the real time, never reached them (AER-9169)."""

import datetime as dt

import pytest

from packtools import publish as _publish
from packtools import signing
from packtools.manifest import Manifest
from packtools.publish import publish, retract
from packtools.upload import LocalStore
from pyefis_data.config import Config
from pyefis_data.core import LocalDirRemote, Updater
from tests.gatefake import STANDIN
from tests.test_gate import _pack, quiet

LIVE = "2026-12-27T16:54:17Z"        # the charts publish, real time
MIDNIGHT = "2026-12-27T00:00:00Z"    # packtool remove-pack's stamp, same day


def _live(store):
    return Manifest.from_bytes(store.get_bytes("manifest.json"))


def _published(tmp_path, at=LIVE):
    store = LocalStore(tmp_path / "r2")
    sk, pub = signing.generate_keypair()
    pairs = [_pack(tmp_path, id=i) for i in ("highways-conus", "water-conus")]
    publish(store, sk, pairs, generated=at, sign=signing.sign, gate=STANDIN, **quiet)
    assert _live(store).generated == at
    return store, sk, pub


def test_a_same_day_retract_is_stamped_after_the_live_manifest(tmp_path):
    store, sk, pub = _published(tmp_path)
    retract(store, sk, "water-conus", "2026q3r1", generated=MIDNIGHT,
            sign=signing.sign, **quiet)
    m = _live(store)
    assert [p.id for p in m.packs] == ["highways-conus"]
    assert m.generated > LIVE
    signing.verify(store.get_bytes("manifest.json"),
                   store.get_bytes("manifest.json.minisig").decode(), pub)


def test_a_device_that_cached_the_publish_takes_the_retraction(tmp_path):
    store, sk, pub = _published(tmp_path)
    cfg = Config(base_url="https://test.local", root=tmp_path / "pi",
                 packs=("water-conus",))
    up = Updater(cfg, pub, remote=LocalDirRemote(tmp_path / "r2"),
                 today=dt.date(2026, 12, 27), **quiet)
    assert up.fetch_manifest().generated == LIVE
    retract(store, sk, "water-conus", "2026q3r1", generated=MIDNIGHT,
            sign=signing.sign, **quiet)
    m = up.fetch_manifest()
    assert up.rollback_refused is None
    assert [p.id for p in m.packs] == ["highways-conus"]


def test_an_earlier_publish_stamp_is_lifted_too(tmp_path):
    # The daily run, terrain and plates stamp midnight as well.
    store, sk, _pub = _published(tmp_path)
    entry, path = _pack(tmp_path, id="roads-conus")
    publish(store, sk, [(entry, path)], generated=MIDNIGHT, sign=signing.sign,
            gate=STANDIN, **quiet)
    assert _live(store).generated > LIVE


def test_a_later_stamp_is_kept(tmp_path):
    store, sk, _pub = _published(tmp_path)
    later = "2026-12-28T00:00:00Z"
    retract(store, sk, "water-conus", "2026q3r1", generated=later,
            sign=signing.sign, **quiet)
    assert _live(store).generated == later


def test_the_lift_is_one_second_past_the_live_stamp(tmp_path):
    store, sk, _pub = _published(tmp_path)
    retract(store, sk, "water-conus", "2026q3r1", generated=LIVE,
            sign=signing.sign, **quiet)
    assert _live(store).generated == "2026-12-27T16:54:18Z"


@pytest.mark.parametrize("prev", [None, "", "not a time", "2026-12-27"])
def test_an_unreadable_live_stamp_is_not_lifted(prev):
    assert _publish.later_stamp(MIDNIGHT, prev) == MIDNIGHT


def test_remove_pack_stamps_the_real_time_without_date():
    from argparse import Namespace
    from packtools.cli import _edit_stamp
    before = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    stamp = dt.datetime.strptime(_edit_stamp(Namespace(date=None)), "%Y-%m-%dT%H:%M:%SZ")
    assert before <= stamp.replace(tzinfo=dt.timezone.utc) <= before + dt.timedelta(seconds=5)
    assert _edit_stamp(Namespace(date="2026-12-27")) == MIDNIGHT


# MANSTAMP1 (billmallard/makerplane-data#493): the same ordering for every
# writer that stamps midnight. `build-pack --upload` calls publish() itself,
# covered by test_an_earlier_publish_stamp_is_lifted_too.

def _device(tmp_path, pub, packs, today):
    cfg = Config(base_url="https://test.local", root=tmp_path / "pi", packs=packs)
    return Updater(cfg, pub, remote=LocalDirRemote(tmp_path / "r2"), today=today, **quiet)


def test_a_same_day_backfill_is_stamped_after_the_live_manifest(tmp_path):
    from packtools.manifest import PackEntry
    from packtools.publish import MANIFEST_KEY, SIG_KEY, backfill_licenses
    store = LocalStore(tmp_path / "r2")
    sk, pub = signing.generate_keypair()
    m = Manifest.new(LIVE)
    m.upsert(PackEntry(id="airports-conus", kind="navdata", cycle="2612", bytes=1,
                       sha256="ab" * 32, url="https://e/a.sqlite",
                       attribution="FAA NASR (public domain)"))
    store.put_bytes(MANIFEST_KEY, m.to_bytes())
    store.put_bytes(SIG_KEY, signing.sign(m.to_bytes(), sk).encode("ascii"))
    up = _device(tmp_path, pub, ("airports-conus",), dt.date(2026, 12, 27))
    assert up.fetch_manifest().generated == LIVE
    assert backfill_licenses(store, sk, generated=MIDNIGHT, sign=signing.sign, **quiet)
    assert _live(store).generated > LIVE
    assert up.fetch_manifest().packs[0].license
    assert up.rollback_refused is None


def test_a_plates_upload_writes_through_publish(tmp_path, monkeypatch):
    # The gate refuses every plates publish today (plates is ungated), so no
    # plates write reaches sign_and_put yet. When one can, it goes through
    # publish(), whose ordering is tested above.
    from types import SimpleNamespace
    from packtools import make_plates
    calls = []
    monkeypatch.setattr(_publish, "publish", lambda *a, **kw: calls.append(kw["generated"]))
    entry, path = _pack(tmp_path, id="plates-us-west", kind="plates")
    make_plates.update_manifest(None, None, [SimpleNamespace(entry=entry, path=path)],
                                generated=MIDNIGHT, sign=signing.sign, **quiet)
    assert calls == [MIDNIGHT]


def test_a_nightly_run_after_a_same_day_publish_reaches_the_device(tmp_path):
    from tests.test_manifest_race import OBSTACLES, _runner
    from tests.test_orchestrator import TODAY
    live = f"{TODAY.isoformat()}T16:54:17Z"   # the run stamps TODAY at midnight
    store, sk, pub = _published(tmp_path, at=live)
    up = _device(tmp_path, pub, ("obstacles-conus",), TODAY)
    assert up.fetch_manifest().generated == live
    runner = _runner(store, sk, tmp_path)
    runner.log = lambda *a: None
    runner.run([OBSTACLES])
    assert _live(store).generated > live
    assert "obstacles-conus" in {p.id for p in up.fetch_manifest().packs}
    assert up.rollback_refused is None


def test_a_genuinely_older_signed_manifest_is_still_refused(tmp_path):
    # The lift is on the writer only. A replay of an earlier, validly signed
    # catalog is still refused by the device (CERT3).
    store, sk, pub = _published(tmp_path)
    old = store.get_bytes("manifest.json"), store.get_bytes("manifest.json.minisig")
    up = _device(tmp_path, pub, ("water-conus",), dt.date(2026, 12, 27))
    up.fetch_manifest()
    retract(store, sk, "water-conus", "2026q3r1", generated=MIDNIGHT,
            sign=signing.sign, **quiet)
    after = up.fetch_manifest()
    assert up.rollback_refused is None
    store.put_bytes("manifest.json", old[0])
    store.put_bytes("manifest.json.minisig", old[1])
    m = up.fetch_manifest()
    assert up.rollback_refused == {"offered": LIVE, "cached": after.generated}
    assert [p.id for p in m.packs] == ["highways-conus"]
