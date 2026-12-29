# SPDX-License-Identifier: Apache-2.0
"""publish.backfill_installed_bytes -- set installed_bytes on live entries
published without it, re-sign, and touch nothing else (PACKSIZE1, AER-9388)."""

import io
import json
import zipfile

import pytest

from packtools import signing
from packtools.manifest import Manifest, PackEntry
from packtools.publish import MANIFEST_KEY, SIG_KEY, backfill_installed_bytes
from packtools.upload import LocalStore

GEN = "2026-12-29T00:00:00Z"
KEY = signing.generate_keypair()


def _zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("N32/", b"")
        for name, size in members.items():
            z.writestr(name, b"\0" * size)
        z.writestr("pack_meta.json", b"{}" * 50)
    return buf.getvalue()


TERRAIN = _zip({"N32/N32W120.hgt": 4000, ".mip/1/N32/N32W120.hgt": 1000,
                ".mip/1/N32/N32W120.wmask": 125})


def _entry(id, kind, cycle, bytes, **kw):
    return PackEntry(id=id, kind=kind, cycle=cycle, bytes=bytes, sha256="ab" * 32,
                     url=f"https://e/{id}-{cycle}.pack", **kw)


@pytest.fixture
def store(tmp_path):
    s = LocalStore(tmp_path / "r2")
    m = Manifest.new("2026-12-01T00:00:00Z")
    for e in [_entry("airports-conus", "navdata", "2613", 6_025_216),
              _entry("charts-us-west", "charts", "261224", 1_323_397_900),
              _entry("terrain-us-west", "terrain", "2024edr5", len(TERRAIN)),
              _entry("water-na", "water", "2026q4r2", 99, installed_bytes=7)]:
        m.upsert(e)
    s.put_bytes(MANIFEST_KEY, m.to_bytes())
    s.put_bytes(SIG_KEY, signing.sign(m.to_bytes(), KEY[0]).encode("ascii"))
    return s


def _packs(store):
    return {p.id: p for p in Manifest.from_bytes(store.get_bytes(MANIFEST_KEY)).packs}


def test_fills_every_blank_entry_and_resigns(store):
    sk, pub = KEY
    opened = []

    def open_pack(e):
        opened.append(e.id)
        return io.BytesIO(TERRAIN)
    before = json.loads(store.get_bytes(MANIFEST_KEY))
    filled = backfill_installed_bytes(store, sk, generated=GEN, sign=signing.sign,
                                      log=lambda *_: None, open_pack=open_pack)
    assert {i for i, *_ in filled} == {"airports-conus", "charts-us-west", "terrain-us-west"}
    p = _packs(store)
    # a tile pack is its extracted members (not pack_meta.json, not dirs) ...
    assert p["terrain-us-west"].installed_bytes == 4000 + 1000 + 125
    # ... and only a tile pack's zip is opened; the rest are moved whole
    assert opened == ["terrain-us-west"]
    assert p["airports-conus"].installed_bytes == 6_025_216
    assert p["charts-us-west"].installed_bytes == 1_323_397_900
    assert p["water-na"].installed_bytes == 7               # a set value is never overwritten

    raw = store.get_bytes(MANIFEST_KEY)
    signing.verify(raw, store.get_bytes(SIG_KEY).decode("ascii"), pub)
    after = json.loads(raw)
    assert after["generated"] == GEN
    for a, b in zip(before["packs"], after["packs"]):
        assert {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)} <= {"installed_bytes"}


def test_dry_run_writes_nothing(store):
    before, sig = store.get_bytes(MANIFEST_KEY), store.get_bytes(SIG_KEY)
    filled = backfill_installed_bytes(store, KEY[0], generated=GEN, sign=signing.sign,
                                      dry_run=True, log=lambda *_: None,
                                      open_pack=lambda e: io.BytesIO(TERRAIN))
    assert len(filled) == 3
    assert store.get_bytes(MANIFEST_KEY) == before and store.get_bytes(SIG_KEY) == sig


def test_second_run_has_nothing_to_fill(store):
    kw = dict(generated=GEN, sign=signing.sign, log=lambda *_: None,
              open_pack=lambda e: io.BytesIO(TERRAIN))
    backfill_installed_bytes(store, KEY[0], **kw)
    after = store.get_bytes(MANIFEST_KEY)
    assert backfill_installed_bytes(store, KEY[0], **kw) == []
    assert store.get_bytes(MANIFEST_KEY) == after


def test_a_tile_pack_that_is_not_a_zip_is_left_and_reported(store):
    lines = []
    filled = backfill_installed_bytes(store, KEY[0], generated=GEN, sign=signing.sign,
                                      log=lines.append,
                                      open_pack=lambda e: io.BytesIO(b"not a zip"))
    assert "terrain-us-west" not in {i for i, *_ in filled}
    assert _packs(store)["terrain-us-west"].installed_bytes is None
    assert any(l.startswith("UNREADABLE terrain-us-west/") for l in lines)
