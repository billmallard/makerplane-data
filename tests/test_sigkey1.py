# SPDX-License-Identifier: Apache-2.0
"""SIGKEY1 (AER-8018): two gaps PACKSIG1 left.

Build side: PACKSIG1 had every catalog writer read the live catalog under the
device's key set plus the signing secret's own key. Nothing checked that the
secret's key is one a device trusts, so a misconfigured
``MINISIGN_SECRET_KEY`` passed the gate and published a catalog every device
refuses. A writer now refuses a secret whose key is not in ``PUBLIC_KEYS``;
the throwaway-key tests opt out through the ``untrusted_signer`` fixture in
conftest, which nothing outside the tests can set.

Device side: a fetched signature holding a non-ASCII byte was decoded
outside ``_verify``, so the ``UnicodeDecodeError`` read as "offline". It now
reads as an unverified catalog, like any other signature failure.
"""

import pytest

from packtools import advisories as feed
from packtools import gate, signing
from packtools.publish import publish
from packtools.upload import LocalStore
from tests.gatefake import STANDIN
from tests.test_gate import GEN, _pack, quiet
from tests.test_packsig1 import NEWER, _device, _feed


@pytest.fixture
def trusted(monkeypatch):
    """(trusted, untrusted) keypairs; only the first is in PUBLIC_KEYS, and
    the test override is off."""
    good, bad = signing.generate_keypair(), signing.generate_keypair()
    monkeypatch.setattr(signing, "PUBLIC_KEYS", (good[1],))
    monkeypatch.setattr(signing, "ALLOW_UNTRUSTED_SIGNER", False)
    return good, bad


def _publish(tmp_path, store, sk, cycle):
    entry, path = _pack(tmp_path, cycle=cycle)
    return publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign,
                   gate=STANDIN, **quiet)


def test_an_untrusted_secret_cannot_publish_over_a_trusted_catalog(tmp_path, trusted):
    (good_sk, _), (bad_sk, _) = trusted
    store = LocalStore(tmp_path / "r2")
    _publish(tmp_path, store, good_sk, "2026q3r1")
    before = store.get_bytes("manifest.json")
    with pytest.raises(gate.GateError, match="not in the device's trusted set"):
        _publish(tmp_path, store, bad_sk, "2026q3r2")
    assert store.get_bytes("manifest.json") == before


def test_an_untrusted_secret_cannot_start_a_catalog(tmp_path, trusted):
    _good, (bad_sk, _) = trusted
    store = LocalStore(tmp_path / "r2")
    with pytest.raises(gate.GateError, match="not in the device's trusted set"):
        _publish(tmp_path, store, bad_sk, "2026q3r1")
    assert store.get_bytes("manifest.json") is None


def test_a_trusted_key_id_with_other_key_bytes_is_refused(tmp_path, trusted):
    (good_sk, _), (bad_sk, _) = trusted
    forged = signing.SecretKey(good_sk.key_id, bad_sk.signing_key)
    with pytest.raises(gate.GateError, match="not in the device's trusted set"):
        gate.load_signed_etag(LocalStore(tmp_path / "r2"), forged)


def test_an_untrusted_secret_cannot_publish_advisories(tmp_path, trusted):
    (good_sk, _), (bad_sk, _) = trusted
    store = LocalStore(tmp_path / "r2")
    pub = dict(sign=signing.sign, log=lambda m: None)
    assert feed.publish(store, good_sk, _feed(1), **pub) == "published"
    with pytest.raises(feed.FeedError, match="not in the device's trusted set"):
        feed.publish(store, bad_sk, _feed(2), **pub)
    with pytest.raises(feed.FeedError, match="not in the device's trusted set"):
        feed.publish(LocalStore(tmp_path / "empty"), bad_sk, _feed(1), **pub)


def test_the_trusted_secret_still_publishes(tmp_path, trusted):
    (good_sk, good), _bad = trusted
    store = LocalStore(tmp_path / "r2")
    _publish(tmp_path, store, good_sk, "2026q3r1")
    _publish(tmp_path, store, good_sk, "2026q3r2")
    signing.verify(store.get_bytes("manifest.json"),
                   store.get_bytes("manifest.json.minisig").decode(), good)


def _non_ascii_sig(remote_dir, _sk, _out_sk):
    sig = remote_dir / "manifest.json.minisig"
    sig.write_bytes(sig.read_bytes().replace(b"\n", b"\xff\n", 1))


def test_a_non_ascii_signature_is_unverified_not_offline(tmp_path):
    keys = tuple(signing.generate_keypair() for _ in range(3))
    up, _pub, _dir, cached = _device(tmp_path, keys, _non_ascii_sig)
    rows = up.status()
    assert rows[0].pack_id == "catalog"
    assert rows[0].status == "CATALOG UNVERIFIED"
    assert up.unverified["cached"] == NEWER["generated"]
    assert (tmp_path / "pi" / "manifest.json").read_bytes() == cached
