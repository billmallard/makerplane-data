# SPDX-License-Identifier: Apache-2.0
"""GLIDE-OCEAN (AER-8183): each terrain region's ocean tiles -- the cells
Copernicus publishes no GLO-30 tile for -- ride in pack_meta and are recorded
on the device in ``.region_ocean.json``, so a reader can tell an ocean tile
(0 m) from a tile outside every installed region (unknown)."""

import json
import zipfile

import pytest

from packtools import make_terrain, signing
from packtools.regions import GLO30_TILES, Region, load_regions, ocean_tiles, tile_sw_corner
from packtools.upload import LocalStore
from pyefis_data.config import Config
from pyefis_data.core import LocalDirRemote, Updater
from tests.gatefake import STANDIN
from tests.test_terrain import (ORIGIN, TODAY, US_WEST_TILES, build_store_with_terrain,
                                make_hgt_tree)


def _ocean(tiles_dir):
    return json.loads((tiles_dir / ".region_ocean.json").read_text())


def _store(tmp_path, tag, edition, names, regions, monkeypatch=None, ocean=None):
    """A signed store of ``regions`` packs; ``ocean`` (region -> names, or None
    for a pre-field edition) stands in for the Copernicus list when given."""
    if monkeypatch is not None:
        monkeypatch.setattr(make_terrain, "ocean_tiles", lambda r: ocean.get(r.key))
    src = make_hgt_tree(tmp_path / f"hgt-{tag}", names)
    store = LocalStore(tmp_path / f"r2-{tag}")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / f"build-{tag}", edition=edition,
        url_base=f"{ORIGIN}/packs", only_regions=list(regions), log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z",
                                 gate=STANDIN, sign=signing.sign, log=lambda *a: None)
    return store, pub


def _updater(tmp_path, store, pub, regions):
    return Updater(Config(base_url=ORIGIN, root=tmp_path / "pi", regions=regions), pub,
                   remote=LocalDirRemote(store.root), today=TODAY)


# --- build side: the list comes from the Copernicus tile list -------------------

def test_ocean_tiles_are_the_cells_copernicus_does_not_publish():
    west = ocean_tiles(load_regions()["us-west"])
    assert "N35W125" in west                 # open Pacific off Point Conception
    assert "N39W105" not in west             # Denver: Copernicus publishes it
    assert west == sorted(west) and len(set(west)) == len(west)
    # every cell of the 18 x 23 bbox is either listed by Copernicus or ocean
    listed = {ln.strip() for ln in GLO30_TILES.read_text().splitlines()
              if ln.strip() and not ln.startswith("#")}
    inside = {t for t in listed
              if load_regions()["us-west"].contains(*tile_sw_corner(t))}
    assert len(west) + len(inside) == 18 * 23


def test_no_ocean_claim_past_the_bboxes_the_list_was_built_for():
    wider = Region("us-west", "US West", (31, -130, 49, -102))
    assert ocean_tiles(wider) is None
    assert ocean_tiles(Region("atlantis", "Atlantis", (0, -40, 1, -39))) is None


def test_pack_meta_carries_the_ocean_list_less_carried_tiles(tmp_path, monkeypatch):
    monkeypatch.setattr(make_terrain, "ocean_tiles",
                        lambda r: ["N32W120", "N35W125", "N36W125"])
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "b", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    meta = json.loads(zipfile.ZipFile(packs[0].path).read("pack_meta.json"))
    assert meta["ocean_tiles"] == ["N35W125", "N36W125"]   # N32W120 is carried


def test_real_build_embeds_the_real_ocean_list(tmp_path):
    _store_, _pub, packs = build_store_with_terrain(tmp_path)
    meta = json.loads(zipfile.ZipFile(packs[0].path).read("pack_meta.json"))
    want = sorted(set(ocean_tiles(load_regions()["us-west"])) - set(US_WEST_TILES))
    assert meta["ocean_tiles"] == want and "N35W125" in want


# --- device side: the record follows the installed set --------------------------

def test_install_records_ocean_paths_beside_regions_json(tmp_path, monkeypatch):
    store, pub = _store(tmp_path, "a", "2024ed", US_WEST_TILES, ["us-west"],
                        monkeypatch, {"us-west": ["N32W120", "N35W125"]})
    _updater(tmp_path, store, pub, ("us-west",)).update()
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    assert _ocean(tiles) == {"us-west": ["N35/N35W125.hgt"]}
    assert json.loads((tiles / ".regions.json").read_text()) == {"us-west": "2024ed"}


def test_update_to_a_new_edition_replaces_the_entry(tmp_path, monkeypatch):
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    a, pa = _store(tmp_path, "a", "2024ed", US_WEST_TILES, ["us-west"],
                   monkeypatch, {"us-west": ["N35W125", "N36W125"]})
    _updater(tmp_path, a, pa, ("us-west",)).update()
    b, pb = _store(tmp_path, "b", "2025ed", US_WEST_TILES, ["us-west"],
                   monkeypatch, {"us-west": ["N36W125"]})
    _updater(tmp_path, b, pb, ("us-west",)).update()
    assert _ocean(tiles) == {"us-west": ["N36/N36W125.hgt"]}


def test_an_edition_without_the_list_drops_the_entry(tmp_path, monkeypatch):
    """A stale list must not outlive its edition: an edition built before the
    field (or for a bbox the list does not cover) leaves the region out."""
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    a, pa = _store(tmp_path, "a", "2024ed", US_WEST_TILES, ["us-west"],
                   monkeypatch, {"us-west": ["N35W125"]})
    _updater(tmp_path, a, pa, ("us-west",)).update()
    b, pb = _store(tmp_path, "b", "2025ed", US_WEST_TILES, ["us-west"],
                   monkeypatch, {})
    _updater(tmp_path, b, pb, ("us-west",)).update()
    assert _ocean(tiles) == {}
    assert json.loads((tiles / ".regions.json").read_text()) == {"us-west": "2025ed"}


def test_removing_a_region_removes_its_entry(tmp_path, monkeypatch):
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    store, pub = _store(tmp_path, "a", "2024ed", US_WEST_TILES + ["N35W095"],
                        ["us-west", "us-central"], monkeypatch,
                        {"us-west": ["N35W125"], "us-central": ["N26W097"]})
    _updater(tmp_path, store, pub, ("us-west", "us-central")).update()
    assert _ocean(tiles) == {"us-west": ["N35/N35W125.hgt"],
                             "us-central": ["N26/N26W097.hgt"]}
    _updater(tmp_path, store, pub, ("us-west",)).update()
    assert _ocean(tiles) == {"us-west": ["N35/N35W125.hgt"]}
    _updater(tmp_path, store, pub, ()).update()
    assert not tiles.exists()                    # the whole tree, record and all


def test_a_malformed_list_is_no_ocean_claim(tmp_path, monkeypatch):
    store, pub = _store(tmp_path, "a", "2024ed", US_WEST_TILES, ["us-west"],
                        monkeypatch, {"us-west": ["N35W125", "../../etc/passwd"]})
    _updater(tmp_path, store, pub, ("us-west",)).update()
    assert _ocean(tmp_path / "pi" / "terrain" / "tiles") == {}


@pytest.mark.parametrize("fail", ["cancel", "corrupt"])
def test_a_failed_edition_leaves_the_record_unchanged(tmp_path, monkeypatch, fail):
    from pyefis_data.cli import UpdateCancelled
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    a, pa = _store(tmp_path, "a", "2024ed", US_WEST_TILES, ["us-west"],
                   monkeypatch, {"us-west": ["N35W125"]})
    _updater(tmp_path, a, pa, ("us-west",)).update()
    before = (tiles / ".region_ocean.json").read_bytes()
    b, pb = _store(tmp_path, "b", "2025ed", US_WEST_TILES, ["us-west"],
                   monkeypatch, {"us-west": ["N36W125"]})
    up = _updater(tmp_path, b, pb, ("us-west",))
    if fail == "corrupt":
        pk = next((b.root / "packs").glob("terrain-us-west-*.pack"))
        pk.write_bytes(pk.read_bytes() + b"corrupt")
        up.update()
        assert up.errors
    else:
        real = zipfile.ZipFile.extract

        def cancel(self, member, path=None, pwd=None):
            raise UpdateCancelled()
        monkeypatch.setattr(zipfile.ZipFile, "extract", cancel)
        with pytest.raises(UpdateCancelled):
            up.update()
        monkeypatch.setattr(zipfile.ZipFile, "extract", real)
    assert (tiles / ".region_ocean.json").read_bytes() == before
    assert json.loads((tiles / ".regions.json").read_text()) == {"us-west": "2024ed"}

