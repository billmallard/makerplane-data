# SPDX-License-Identifier: Apache-2.0
"""PACKSIG1 (AER-7295, makerplane-data#283): the two edges of the trust chain.

Device side: a fetched catalog that fails its signature (tampered, or signed
by a key outside the trusted set) is not "offline". The device keeps its
verified cache, installs nothing from the bad one, shows a CATALOG
UNVERIFIED status row, and ``verify`` exits non-zero. Before the fix,
``signing.verify`` raised ``ValueError``/``BadSignatureError``, never
``VerificationError``, so the offline fallback caught it: status showed no
row, update ran from the cache, and ``verify`` printed OK.

Build side: every catalog writer reads the live catalog against the trusted
key set, not the signing secret's own key. Before the fix, the first write
signed with the next key, over a catalog the current key signed, raised
``GateError``. A key outside the set is still refused.
"""

import json
from functools import partial

import pytest

from packtools import advisories as feed
from packtools import gate, signing
from packtools.manifest import Manifest
from packtools.publish import publish, retract
from packtools.upload import LocalStore
from pyefis_data import cli, core
from pyefis_data.config import Config
from pyefis_data.core import LocalDirRemote, Updater
from tests.gatefake import STANDIN
from tests.test_gate import GEN, _pack, quiet
from tests.test_pi_updater import NEWER, ORIGIN, TODAY, _sign_manifest_dir

LATER = dict(NEWER, generated="2026-06-20T00:00:00Z")


@pytest.fixture
def keys():
    """(current, next, unlisted) keypairs, each a (SecretKey, public text)."""
    return tuple(signing.generate_keypair() for _ in range(3))


# --- device: an unverifiable catalog is its own status, not "offline" -------

def _tampered(remote_dir, sk, _out_sk):
    """LATER, signed by a trusted key, then edited after signing."""
    _sign_manifest_dir(remote_dir.parent, LATER, sk)
    m = remote_dir / "manifest.json"
    m.write_bytes(m.read_bytes().replace(b"2026-06-20", b"2026-06-21"))


def _untrusted(remote_dir, _sk, out_sk):
    """LATER, validly signed by a key the device does not trust."""
    _sign_manifest_dir(remote_dir.parent, LATER, out_sk)


BAD = [pytest.param(_tampered, id="tampered"), pytest.param(_untrusted, id="untrusted-key")]


def _device(tmp_path, keys, make_bad):
    """A device that cached a verified NEWER, now served a LATER catalog
    that does not verify."""
    (sk, pub), _nxt, (out_sk, _) = keys
    remote_dir = _sign_manifest_dir(tmp_path, NEWER, sk)
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=("navdata-conus",))
    up = Updater(cfg, pub, remote=LocalDirRemote(remote_dir), today=TODAY,
                 log=lambda *a: None)
    up.fetch_manifest()
    cached = (tmp_path / "pi" / "manifest.json").read_bytes()
    make_bad(remote_dir, sk, out_sk)
    return up, pub, remote_dir, cached


@pytest.mark.parametrize("make_bad", BAD)
def test_status_shows_an_unverified_catalog_row(tmp_path, keys, make_bad):
    up, _pub, _dir, cached = _device(tmp_path, keys, make_bad)
    rows = up.status()
    assert rows[0].pack_id == "catalog"
    assert rows[0].status == "CATALOG UNVERIFIED"
    assert rows[0].status in cli._ATTENTION
    assert NEWER["generated"] in rows[0].detail          # names the kept catalog
    assert (tmp_path / "pi" / "manifest.json").read_bytes() == cached   # never cached


@pytest.mark.parametrize("make_bad", BAD)
def test_update_installs_nothing_from_an_unverified_catalog(tmp_path, keys, make_bad):
    up, _pub, _dir, cached = _device(tmp_path, keys, make_bad)
    rows = up.update()
    assert [(r.pack_id, r.status) for r in rows] == [("catalog", "CATALOG UNVERIFIED")]
    assert not (tmp_path / "pi" / "navdata").exists()
    assert (tmp_path / "pi" / "manifest.json").read_bytes() == cached


@pytest.mark.parametrize("make_bad", BAD)
def test_cli_verify_and_status_report_an_unverified_catalog(tmp_path, keys, make_bad,
                                                           monkeypatch, capsys):
    _up, pub, remote_dir, _cached = _device(tmp_path, keys, make_bad)
    monkeypatch.setattr(cli, "PUBLIC_KEYS", (pub,))
    monkeypatch.setattr(core, "HttpRemote", lambda: LocalDirRemote(remote_dir))
    monkeypatch.setattr(cli, "Updater", partial(Updater, today=TODAY))
    base = ["--base-url", ORIGIN, "--root", str(tmp_path / "pi")]
    assert cli.main(base + ["verify"]) == 2
    capsys.readouterr()
    assert cli.main(base + ["status", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["any_attention"] is True
    assert doc["packs"][0]["status"] == "CATALOG UNVERIFIED"
    assert doc["unverified"]["cached"] == NEWER["generated"]
    assert cli.main(base + ["update"]) == 2


def test_offline_is_still_offline(tmp_path, keys):
    """A transport failure still falls back to the cache with no row."""
    up, *_ = _device(tmp_path, keys, lambda d, sk, out: (d / "manifest.json").unlink())
    assert up.fetch_manifest().generated == NEWER["generated"]
    assert up.unverified is None
    assert all(r.pack_id != "catalog" for r in up.status())


def test_unverified_with_no_cache_still_raises(tmp_path, keys):
    (_sk, pub), _nxt, (out_sk, _) = keys
    remote_dir = _sign_manifest_dir(tmp_path, NEWER, out_sk)
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=("navdata-conus",))
    up = Updater(cfg, pub, remote=LocalDirRemote(remote_dir), today=TODAY)
    with pytest.raises(core.VerificationError, match="does not match any trusted"):
        up.fetch_manifest()
    assert not (tmp_path / "pi" / "manifest.json").exists()


# --- build side: writers accept the trusted set across a cutover ------------

@pytest.fixture
def rotating(monkeypatch, keys):
    """The trusted set holds current and next, as it will at cutover."""
    (_c, cur), (_n, nxt), _ = keys
    monkeypatch.setattr(signing, "PUBLIC_KEYS", (cur, nxt), raising=False)
    return keys


def _publish(tmp_path, store, sk, cycle):
    entry, path = _pack(tmp_path, cycle=cycle)
    return publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign,
                   gate=STANDIN, **quiet)


def test_next_key_publishes_over_a_catalog_current_signed(tmp_path, rotating):
    (cur_sk, _), (nxt_sk, nxt), _ = rotating
    store = LocalStore(tmp_path / "r2")
    _publish(tmp_path, store, cur_sk, "2026q3r1")
    _publish(tmp_path, store, nxt_sk, "2026q3r2")
    raw = store.get_bytes("manifest.json")
    signing.verify(raw, store.get_bytes("manifest.json.minisig").decode(), nxt)
    assert sorted(p.cycle for p in Manifest.from_bytes(raw).packs) == ["2026q3r1", "2026q3r2"]


def test_next_key_retracts_from_a_catalog_current_signed(tmp_path, rotating):
    (cur_sk, _), (nxt_sk, _), _ = rotating
    store = LocalStore(tmp_path / "r2")
    _publish(tmp_path, store, cur_sk, "2026q3r1")
    _publish(tmp_path, store, cur_sk, "2026q3r2")
    retract(store, nxt_sk, "highways-conus", "2026q3r2", generated=GEN,
            sign=signing.sign, **quiet)
    assert [p.cycle for p in Manifest.from_bytes(store.get_bytes("manifest.json")).packs] \
        == ["2026q3r1"]


def test_a_catalog_signed_outside_the_set_is_still_refused(tmp_path, rotating):
    _cur, (nxt_sk, _), (out_sk, _) = rotating
    store = LocalStore(tmp_path / "r2")
    _publish(tmp_path, store, out_sk, "2026q3r1")
    with pytest.raises(gate.GateError, match="does not verify"):
        gate.load_signed_etag(store, nxt_sk)


def test_next_key_publishes_advisories_over_a_feed_current_signed(tmp_path, rotating):
    (cur_sk, _), (nxt_sk, _), (out_sk, _) = rotating
    store = LocalStore(tmp_path / "r2")
    pub = partial(feed.publish, store, sign=signing.sign, log=lambda m: None)
    assert pub(cur_sk, _feed(1)) == "published"
    assert pub(nxt_sk, _feed(2)) == "published"
    other = LocalStore(tmp_path / "r2-other")
    feed.publish(other, out_sk, _feed(1), sign=signing.sign, log=lambda m: None)
    with pytest.raises(feed.FeedError, match="does not verify"):
        feed.publish(other, nxt_sk, _feed(2), sign=signing.sign, log=lambda m: None)


def _feed(seq):
    return {"schema": feed.SCHEMA, "generated": "2026-11-08T00:00:00Z",
            "sequence": seq, "advisories": []}
