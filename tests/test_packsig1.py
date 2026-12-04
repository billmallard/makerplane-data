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
