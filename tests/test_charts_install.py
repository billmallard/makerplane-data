# SPDX-License-Identifier: Apache-2.0
"""VFR charts on the device (SECT6): a charts pack (kind=charts, a zip, one
per region) installs through the verify-then-swap path every single-file kind
uses, under charts/<pack id>/current/charts.pack, so overlapping regions
coexist. It stays a zip: pyEfis's chart layer (map/chart_tiles.py, SECT7)
reads every ``<pack id>/current/*.pack`` under its charts_path in place.

Packs are listed directly (no publish gate): these tests are about the
device install path, not about publishing."""

import datetime as dt
import json
import zipfile

from packtools import signing
from packtools.manifest import Manifest, PackEntry
from packtools.packmeta import PackMeta
from packtools.upload import LocalStore
from pyefis_data.config import Config
from pyefis_data.core import CURRENT, MISSING, LocalDirRemote, Updater

TODAY = dt.date(2026, 12, 28)
ORIGIN = "https://test.local"
CYCLE, EFFECTIVE, EXPIRES = "261224", "2026-12-24", "2027-02-19"


def _charts_pack(tmp_path, region, cell):
    """A minimal charts-<region> zip in make_charts' layout: pack_meta.json,
    charts_index.json and one Sectional tile. Returns (entry, pack_path)."""
    pid = f"charts-{region}"
    pack = tmp_path / "build" / "packs" / f"{pid}-{CYCLE}.pack"
    pack.parent.mkdir(parents=True, exist_ok=True)
    meta = PackMeta(id=pid, kind="charts", cycle=CYCLE, effective=EFFECTIVE, expires=EXPIRES,
                    attribution="FAA VFR Raster Charts (public domain)")
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_STORED) as z:
        z.writestr(f"sec/k2/{cell}/1_3.png", b"\x89PNG fake tile")
        z.writestr("charts_index.json", json.dumps({"tiles": {"sec/k2": 1}}))
        z.writestr("pack_meta.json", json.dumps(meta.as_dict()))
    entry = PackEntry.from_pack(pack, meta, url=f"{ORIGIN}/packs/{pack.name}", regions=[region])
    return entry, pack


def _store(tmp_path, pairs):
    store = LocalStore(tmp_path / "r2")
    sk, pub = signing.generate_keypair()
    m = Manifest.new("2026-12-20T00:00:00Z")
    for entry, path in pairs:
        store.put_file(f"packs/{path.name}", path)
        m.upsert(entry)
    store.put_bytes("manifest.json", m.to_bytes())
    store.put_bytes("manifest.json.minisig", signing.sign(m.to_bytes(), sk).encode("ascii"))
    return store, pub


def _two_regions(tmp_path):
    return [_charts_pack(tmp_path, "us-west", "N39W106"),
            _charts_pack(tmp_path, "us-central", "N39W104")]


def _updater(tmp_path, store, pub, regions):
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", regions=regions)
    return Updater(cfg, pub, remote=LocalDirRemote(store.root), today=TODAY)


def test_charts_install_per_region_as_the_zip_itself(tmp_path):
    """Two regions install side by side, each under its own pack id, and each
    installed file is the signed pack byte for byte (not unpacked)."""
    pairs = _two_regions(tmp_path)
    store, pub = _store(tmp_path, pairs)
    up = _updater(tmp_path, store, pub, ("us-west", "us-central"))
    up.update()
    assert not up.errors
    base = tmp_path / "pi" / "charts"
    for entry, pack in pairs:
        got = base / entry.id / "current" / "charts.pack"
        assert got.read_bytes() == pack.read_bytes()
        assert signing.sha256_file(got) == entry.sha256
    assert sorted(p.name for p in base.glob("*/current/*.pack")) == ["charts.pack"] * 2


def test_charts_are_opt_in_by_region(tmp_path):
    """Most of a GB a region: nothing installs by default, and opting into one
    region pulls only that one."""
    store, pub = _store(tmp_path, _two_regions(tmp_path))
    _updater(tmp_path, store, pub, ()).update()
    assert not (tmp_path / "pi" / "charts").exists()
    _updater(tmp_path, store, pub, ("us-west",)).update()
    assert (tmp_path / "pi" / "charts" / "charts-us-west" / "current" / "charts.pack").exists()
    assert not (tmp_path / "pi" / "charts" / "charts-us-central").exists()


def test_charts_status_reports_the_edition(tmp_path):
    store, pub = _store(tmp_path, _two_regions(tmp_path))
    up = _updater(tmp_path, store, pub, ("us-west",))
    assert {r.pack_id: r for r in up.status()}["charts-us-west"].status == MISSING
    up.update()
    row = {r.pack_id: r for r in up.status()}["charts-us-west"]
    assert row.status == CURRENT
    assert row.kind == "charts" and row.name == "VFR Charts"
