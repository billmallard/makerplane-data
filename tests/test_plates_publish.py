# SPDX-License-Identifier: Apache-2.0
"""Publishing plates every cycle (PLATEPUB1, AER-9383): the fetch that has
to survive thousands of requests, the recorded sources, the expired-cycle
prune, and the test build's throwaway-key catalog."""

import datetime as dt
import json
from pathlib import Path

import pytest

from packtools import make_plates, signing
from packtools.manifest import Manifest, PackEntry
from packtools.upload import LocalStore

from tests.test_plates_report import _CYCLE, _pack

# --- fetch -------------------------------------------------------------------

def test_fetch_tries_a_failed_pdf_again_then_gives_up(tmp_path):
    calls = {}

    def flaky(url, path):
        calls[url] = calls.get(url, 0) + 1
        if url.endswith("BAD.PDF") or calls[url] == 1:
            raise ConnectionError("reset")
        Path(path).write_bytes(b"%PDF-ok")

    make_plates.fetch_plate_pdfs(["A.PDF", "B.PDF"], tmp_path / "a", cycle=_CYCLE,
                                 downloader=flaky, jobs=4, sleep=lambda s: None,
                                 log=lambda *a: None)
    assert (tmp_path / "a" / "A.PDF").read_bytes() == b"%PDF-ok"
    assert calls[make_plates.plate_pdf_url(_CYCLE, "A.PDF")] == 2
    with pytest.raises(RuntimeError, match="BAD.PDF.*3 tries"):
        make_plates.fetch_plate_pdfs(["BAD.PDF"], tmp_path / "b", cycle=_CYCLE,
                                     downloader=flaky, jobs=4, sleep=lambda s: None,
                                     log=lambda *a: None)


def test_sources_name_the_metafile_with_its_sha256(tmp_path):
    make_plates.metafile_path(tmp_path, _CYCLE).write_bytes(b"<digital_tpp/>")
    (src,) = make_plates.sources(tmp_path, _CYCLE)
    assert src["edition"] == "2613" and len(src["sha256"]) == 64
    assert src["url"].endswith("/2613/xml_data/d-tpp_Metafile.xml")


# --- prune -------------------------------------------------------------------

def _entry(id, kind, cycle, effective, expires):
    return PackEntry(id=id, kind=kind, cycle=cycle, bytes=1, sha256="0" * 64,
                     url=f"https://navdata.test/packs/{id}-{cycle}.pack",
                     effective=effective, expires=expires)


def _live_store(tmp_path, entries):
    store = LocalStore(tmp_path / "r2")
    sk, pub = signing.generate_keypair()
    m = Manifest.new("2026-12-01T00:00:00Z")
    for e in entries:
        m.upsert(e)
        store.put_bytes(f"packs/{e.url.rsplit('/', 1)[1]}", b"pack")
    raw = m.to_bytes()
    store.put_bytes("manifest.json", raw)
    store.put_bytes("manifest.json.minisig", signing.sign(raw, sk).encode())
    return store, sk, pub


def test_prune_drops_expired_cycles_and_their_objects_only(tmp_path):
    entries = [
        _entry("plates-us-east", "plates", "2612", "2026-11-26", "2026-12-24"),   # expired
        _entry("plates-us-east", "plates", "2613", "2026-12-24", "2027-01-21"),   # current
        _entry("plates-us-east", "plates", "2701", "2027-01-21", "2027-02-18"),   # next
        _entry("plates-alaska", "plates", "2612", "2026-11-26", "2026-12-24"),    # its newest
        _entry("airports-conus", "navdata", "2612", "2026-11-26", "2026-12-24"),  # not plates
    ]
    store, sk, pub = _live_store(tmp_path, entries)
    removed = make_plates.prune_expired(store, sk, today=dt.date(2026, 12, 29),
                                        generated="2026-12-29T10:00:00Z", sign=signing.sign,
                                        log=lambda *a: None)
    assert removed == [("plates-us-east", "2612")]
    raw = store.get_bytes("manifest.json")
    signing.verify(raw, store.get_bytes("manifest.json.minisig").decode(), pub)
    left = {(p.id, p.cycle) for p in Manifest.from_bytes(raw).packs}
    assert left == {(e.id, e.cycle) for e in entries} - {("plates-us-east", "2612")}
    assert not store.exists("packs/plates-us-east-2612.pack")
    assert store.exists("packs/plates-us-east-2613.pack")
    assert store.exists("packs/plates-alaska-2612.pack")
    assert store.exists("packs/airports-conus-2612.pack")
    # Nothing more to do: no write at all.
    before = store.get_bytes("manifest.json")
    assert make_plates.prune_expired(store, sk, today=dt.date(2026, 12, 29),
                                     generated="2026-12-29T11:00:00Z", sign=signing.sign,
                                     log=lambda *a: None) == []
    assert store.get_bytes("manifest.json") == before


def test_prune_never_drops_a_cycle_still_in_effect(tmp_path):
    """Three cycles listed, the oldest still in effect (a next-next cycle
    published early): keep 2 by rank would drop it; it has not expired."""
    entries = [
        _entry("plates-us-east", "plates", "2613", "2026-12-24", "2027-01-21"),
        _entry("plates-us-east", "plates", "2701", "2027-01-21", "2027-02-18"),
        _entry("plates-us-east", "plates", "2702", "2027-02-18", "2027-03-18"),
    ]
    store, sk, _pub = _live_store(tmp_path, entries)
    assert make_plates.prune_expired(store, sk, today=dt.date(2027, 1, 2),
                                     generated="2027-01-02T10:00:00Z", sign=signing.sign,
                                     log=lambda *a: None) == []


# --- the test build ---------------------------------------------------------

def test_test_catalog_is_signed_by_a_throwaway_key(tmp_path):
    p = _pack(tmp_path)
    cat, sig, pubf = make_plates.sign_test_catalog([p], _CYCLE, tmp_path / "tc")
    data = cat.read_bytes()
    signing.verify(data, sig.read_text(), pubf.read_text())
    body = json.loads(data)
    assert body["packs"][0]["sha256"] == p.entry.sha256 and body["cycle"] == "2613"
    assert make_plates.plates_test_key("2613", "us-east", p.path.name).startswith(
        make_plates.TEST_PREFIX)
    with pytest.raises(ValueError):
        make_plates.plates_test_key("2613", "../manifest", "x")


# --- make-plates --upload: which regions it builds ----------------------------

def test_upload_skips_listed_cycles_and_with_only_listed_unpublished_regions(
        tmp_path, monkeypatch):
    """The scheduled run (--only-listed) never makes a region's first
    publish; any run skips a region already listed at the cycle."""
    from packtools import cli, upload
    entries = [_entry("plates-us-east", "plates", "2613", "2026-12-24", "2027-01-21"),
               _entry("plates-us-south", "plates", "2701", "2027-01-21", "2027-02-18")]
    store, sk, _pub = _live_store(tmp_path, entries)
    monkeypatch.setattr(upload.R2Store, "from_env", classmethod(lambda cls, b=None: store))
    monkeypatch.setattr(cli, "_load_secret", lambda args: sk)
    monkeypatch.setattr(cli, "_require_device_reader", lambda args: None)
    asked = []

    def fake_run(**kw):
        asked.append(kw["only_regions"])
        return []

    monkeypatch.setattr(make_plates, "run", fake_run)
    base = ["make-plates", "--cycle", "2701", "--effective", "2027-01-21",
            "--expires", "2027-02-18", "--upload", "--out", str(tmp_path / "w")]
    cli.main(base + ["--only-listed"])
    assert asked == [["us-east"]]       # us-south listed at 2701; the rest never published
    cli.main(base)
    assert asked[-1] == ["us-west", "us-central", "us-east", "alaska"]
    asked.clear()
    assert cli.main(base + ["--only-listed", "--region", "alaska"]) == 0
    assert asked == []                  # nothing to build, nothing run
