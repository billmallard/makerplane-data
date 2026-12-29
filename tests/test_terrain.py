# SPDX-License-Identifier: Apache-2.0
"""Terrain pipeline: build region packs from an HGT tree, then install them
through the real Pi updater (download -> verify -> unzip-merge)."""

import datetime as dt
import json
import os
import zipfile

import pytest

from packtools import make_terrain, signing
from packtools.manifest import Manifest
from packtools.sources import COPERNICUS_DEM_LICENSE, COPERNICUS_DEM_LICENSE_URL
from packtools.upload import LocalStore
from tests.gatefake import STANDIN, standin_reporter
from pyefis_data.config import Config
from pyefis_data.core import Updater, LocalDirRemote, VerificationError

TODAY = dt.date(2026, 6, 14)
ORIGIN = "https://test.local"
# Tiles whose SW corners fall in the us-west region (bbox 31,-125,49,-102).
US_WEST_TILES = ["N32W120", "N33W121"]


def _ns(name):
    return make_terrain._ns_dir(name)


def make_hgt_tree(root, names):
    for n in names:
        d = root / _ns(n)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{n}.hgt").write_bytes(b"\x00\x01\x02\x03" * 64)   # tiny fake tile
    return root


def build_store_with_terrain(tmp_path, names=US_WEST_TILES):
    src = make_hgt_tree(tmp_path / "hgt", names)
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    return store, pub, packs


def make_updater(tmp_path, pub, store_root, regions=("us-west",)):
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", regions=regions)
    return Updater(cfg, pub, remote=LocalDirRemote(store_root), today=TODAY)


def test_build_region_pack_shape(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "b", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    assert len(packs) == 1
    tp = packs[0]
    assert tp.region == "us-west" and tp.tile_count == 2
    assert tp.entry.kind == "terrain"
    assert tp.entry.effective is None and tp.entry.expires is None   # non-cyclical
    assert tp.entry.regions == ["us-west"]
    assert tp.entry.license == COPERNICUS_DEM_LICENSE                # AER-4098: not blank
    assert tp.entry.license_url == COPERNICUS_DEM_LICENSE_URL
    assert tp.entry.tiles_bbox == [32, -121, 34, -119]               # SW corners +1deg
    with zipfile.ZipFile(tp.path) as z:
        names = set(z.namelist())
    assert "N32/N32W120.hgt" in names and "N33/N33W121.hgt" in names
    assert "pack_meta.json" in names


def _add_mip_pyramid(root, names, levels=2):
    """Fake coarse .mip/<L>/<NSdir>/<name>.hgt tiles alongside the native tree."""
    for n in names:
        for level in range(1, levels + 1):
            d = root / ".mip" / str(level) / _ns(n)
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{n}.hgt").write_bytes(b"\x0a\x0b" * (8 // level or 1))
    return root


def test_pack_carries_mip_pyramid_and_updater_installs_it(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mip_pyramid(src, US_WEST_TILES, levels=2)
    # native tiles are still found; the .mip tree is NOT treated as native
    assert set(make_terrain.find_tiles(src)) == {"N32W120", "N33W121"}
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    assert packs[0].tile_count == 2                       # native count, not inflated by mips
    with zipfile.ZipFile(packs[0].path) as z:
        names_in = set(z.namelist())
    assert "N32/N32W120.hgt" in names_in                  # native
    assert ".mip/1/N32/N32W120.hgt" in names_in           # coarse levels ride along
    assert ".mip/2/N33/N33W121.hgt" in names_in
    # install through the real updater: the pyramid lands in the tile tree
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    make_updater(tmp_path, pub, store.root).update()
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    assert (tiles / "N32" / "N32W120.hgt").exists()
    assert (tiles / ".mip" / "1" / "N32" / "N32W120.hgt").exists()
    assert (tiles / ".mip" / "2" / "N33" / "N33W121.hgt").exists()


def _add_mosaic(root, levels=(4, 5, 6)):
    """Fake .mip/mosaic/L<level>.{hgt,json} as build_terrain_mosaic.py writes
    them (a 2deg CONUS-ish window: lat 32..34, lon -121..-119)."""
    mdir = root / ".mip" / "mosaic"
    mdir.mkdir(parents=True, exist_ok=True)
    for lv in levels:
        spd = 225 >> (lv - 4)                              # coarser levels, smaller spd
        rows = cols = 2 * spd + 1                          # 2deg span
        (mdir / f"L{lv}.hgt").write_bytes(b"\x00\x64" * (rows * cols))
        (mdir / f"L{lv}.json").write_text(json.dumps(
            {"level": lv, "rows": rows, "cols": cols, "spd": spd,
             "lat_n": 34, "lon_w": -121}))
    return root


def test_build_mosaic_pack_shape(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mosaic(src)
    tp = make_terrain.build_mosaic_pack(
        src, out_dir=tmp_path / "b", edition="2024ed", url_base=f"{ORIGIN}/packs")
    assert tp is not None
    assert tp.entry.id == "terrain-mosaic" and tp.entry.kind == "terrain"
    assert tp.entry.regions == ["mosaic"]                  # synthetic region, isolates provenance
    assert tp.entry.license == COPERNICUS_DEM_LICENSE      # AER-4098: not blank
    assert tp.entry.effective is None and tp.entry.expires is None
    assert tp.entry.tiles_bbox == [32, -121, 34, -119]     # derived from the L*.json sidecar
    with zipfile.ZipFile(tp.path) as z:
        names = set(z.namelist())
    assert ".mip/mosaic/L4.hgt" in names and ".mip/mosaic/L4.json" in names
    assert ".mip/mosaic/L6.hgt" in names                   # every level rides in one pack
    assert "pack_meta.json" in names
    assert "N32/N32W120.hgt" not in names                  # NOT the native tiles


def test_build_mosaic_pack_absent_returns_none(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)   # no .mip/mosaic built
    assert make_terrain.build_mosaic_pack(
        src, out_dir=tmp_path / "b", edition="2024ed", url_base=f"{ORIGIN}/packs") is None


def test_updater_installs_mosaic_pack_by_explicit_id(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mosaic(src)
    store = LocalStore(tmp_path / "r2")
    tp = make_terrain.build_mosaic_pack(
        src, out_dir=tmp_path / "build", edition="2024ed", url_base=f"{ORIGIN}/packs")
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, [tp], generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    # A device opts in with an explicit pack id (always tracked), no region needed.
    cfg = Config(base_url=ORIGIN, root=tmp_path / "pi", packs=("terrain-mosaic",))
    up = Updater(cfg, pub, remote=LocalDirRemote(store.root), today=TODAY)
    assert up._tracked_ids(Manifest.from_bytes(store.get_bytes("manifest.json"))) == ["terrain-mosaic"]
    up.update()
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    assert (tiles / ".mip" / "mosaic" / "L4.hgt").exists()
    assert (tiles / ".mip" / "mosaic" / "L4.json").exists()
    assert not (tiles / "pack_meta.json").exists()         # metadata not unpacked into the tree


def test_terrain_only_tracked_when_region_opted_in(tmp_path):
    store, pub, _ = build_store_with_terrain(tmp_path)
    m = Manifest.from_bytes(store.get_bytes("manifest.json"))
    # default config (no regions) does NOT track terrain
    no_region = Updater(Config(base_url=ORIGIN, root=tmp_path / "p0"), pub, today=TODAY)
    assert no_region._tracked_ids(m) == []
    # opting into us-west tracks it
    yes = make_updater(tmp_path, pub, store.root)
    assert yes._tracked_ids(m) == ["terrain-us-west"]


def test_mosaic_auto_tracked_with_any_terrain_region(tmp_path):
    """The national terrain-mosaic pack is pulled automatically whenever any real
    terrain region is tracked -- no separate opt-in -- but never on its own."""
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mosaic(src)
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    packs.append(make_terrain.build_mosaic_pack(
        src, out_dir=tmp_path / "build", edition="2024ed", url_base=f"{ORIGIN}/packs"))
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    m = Manifest.from_bytes(store.get_bytes("manifest.json"))
    # no terrain regions -> mosaic NOT tracked (it only rides along)
    none_up = Updater(Config(base_url=ORIGIN, root=tmp_path / "p0"), pub, today=TODAY)
    assert none_up._tracked_ids(m) == []
    # opting into us-west auto-adds the mosaic
    yes = make_updater(tmp_path, pub, store.root)
    assert yes._tracked_ids(m) == ["terrain-mosaic", "terrain-us-west"]


def test_installed_bytes_is_what_the_updater_unpacks(tmp_path):
    """PACKSIZE1: a terrain entry's installed_bytes is the room the real
    install takes -- every extracted tile and mip level, not pack_meta.json
    -- and it reaches the device's catalog row beside the download size."""
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mip_pyramid(src, US_WEST_TILES, levels=2)
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    up = make_updater(tmp_path, pub, store.root)
    up.update()
    tiles = (tmp_path / "pi" / "terrain" / "tiles").resolve()
    # The updater's own .region*.json records are a few bytes per tile, not
    # pack content.
    on_disk = sum(f.stat().st_size for f in tiles.rglob("*")
                  if f.is_file() and not f.name.startswith(".region"))
    entry = packs[0].entry
    assert entry.installed_bytes == on_disk > 0
    assert entry.installed_bytes != entry.bytes           # a zip is not its unpacked tree
    row = {r["id"]: r for r in up.catalog()}["terrain-us-west"]
    assert (row["bytes"], row["installed_bytes"]) == (entry.bytes, on_disk)


def test_install_merges_tiles_and_records_region(tmp_path):
    store, pub, _ = build_store_with_terrain(tmp_path)
    up = make_updater(tmp_path, pub, store.root)
    up.update()
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    assert (tiles / "N32" / "N32W120.hgt").exists()
    assert (tiles / "N33" / "N33W121.hgt").exists()
    assert not (tiles / "pack_meta.json").exists()      # metadata not unpacked into the tree
    regs = json.loads((tiles / ".regions.json").read_text())
    assert regs["us-west"] == "2024ed"
    # status: terrain is non-cyclical -> current once installed
    st = {r.pack_id: r for r in up.status()}
    assert st["terrain-us-west"].status == "current"
    assert st["terrain-us-west"].kind == "terrain"


def test_two_regions_union_into_one_tree(tmp_path):
    # us-west + a us-central tile; opting into both unions the tree.
    names = US_WEST_TILES + ["N35W095"]                 # N35W095 -> us-central
    src = make_hgt_tree(tmp_path / "hgt", names)
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west", "us-central"],
        log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    up = make_updater(tmp_path, pub, store.root, regions=("us-west", "us-central"))
    up.update()
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    assert (tiles / "N32" / "N32W120.hgt").exists()     # us-west
    assert (tiles / "N35" / "N35W095.hgt").exists()     # us-central
    regs = json.loads((tiles / ".regions.json").read_text())
    assert set(regs) == {"us-west", "us-central"}


def test_deselecting_terrain_region_removes_its_tiles(tmp_path):
    """Unchecking a terrain region removes its exclusive tiles (keeping any a
    remaining region still provides); deselecting all reclaims the whole tree."""
    names = US_WEST_TILES + ["N35W095"]                 # N35W095 -> us-central
    src = make_hgt_tree(tmp_path / "hgt", names)
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west", "us-central"],
        log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    piroot = tmp_path / "pi"
    tiles = piroot / "terrain" / "tiles"

    def updater(regions):
        return Updater(Config(base_url=ORIGIN, root=piroot, regions=regions),
                       pub, remote=LocalDirRemote(store.root), today=TODAY)

    updater(("us-west", "us-central")).update()         # install both
    assert (tiles / "N32" / "N32W120.hgt").exists() and (tiles / "N35" / "N35W095.hgt").exists()

    up2 = updater(("us-west",))                          # deselect us-central
    up2.update()
    assert (tiles / "N32" / "N32W120.hgt").exists()      # us-west kept
    assert not (tiles / "N35" / "N35W095.hgt").exists()  # us-central tile gone
    assert up2.inventory.get("terrain-us-central") is None
    assert set(json.loads((tiles / ".regions.json").read_text())) == {"us-west"}

    updater(()).update()                                 # deselect all terrain
    assert not tiles.exists()                            # whole tree reclaimed


# --- staged install: extract beside the live tree, then swap (BRF63) ---

def _edition_store(tmp_path, tag, edition, fill):
    """A signed store whose us-west pack carries tiles of ``fill`` bytes, so two
    editions are told apart by tile content."""
    src = tmp_path / f"hgt-{tag}"
    for n in US_WEST_TILES:
        d = src / _ns(n)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{n}.hgt").write_bytes(fill * 256)
    store = LocalStore(tmp_path / f"r2-{tag}")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / f"build-{tag}", edition=edition,
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    return store, pub


def _tree_snapshot(tiles):
    return {str(p.relative_to(tiles)): p.read_bytes()
            for p in sorted(tiles.rglob("*")) if p.is_file()}


def test_cancelled_terrain_install_leaves_previous_tree_intact(tmp_path, monkeypatch):
    """A Cancel (SIGTERM -> UpdateCancelled) part-way through extracting a new
    edition must leave the previous tiles and .regions.json exactly as they
    were: no mixed-edition tree, no half-written tile."""
    from pyefis_data.cli import UpdateCancelled
    piroot = tmp_path / "pi"
    tiles = piroot / "terrain" / "tiles"
    old_store, old_pub = _edition_store(tmp_path, "a", "2024ed", b"\x0a")
    Updater(Config(base_url=ORIGIN, root=piroot, regions=("us-west",)), old_pub,
            remote=LocalDirRemote(old_store.root), today=TODAY).update()
    before = _tree_snapshot(tiles)
    assert json.loads(before[".regions.json"]) == {"us-west": "2024ed"}
    assert ".region_ocean.json" in before               # GLIDE-OCEAN record, held below too

    real_extract = zipfile.ZipFile.extract
    calls = []

    def cancel_on_second(self, member, path=None, pwd=None):
        calls.append(member)
        if len(calls) == 2:
            raise UpdateCancelled()
        return real_extract(self, member, path, pwd)

    monkeypatch.setattr(zipfile.ZipFile, "extract", cancel_on_second)
    new_store, new_pub = _edition_store(tmp_path, "b", "2025ed", b"\x0b")
    up = Updater(Config(base_url=ORIGIN, root=piroot, regions=("us-west",)), new_pub,
                 remote=LocalDirRemote(new_store.root), today=TODAY)
    with pytest.raises(UpdateCancelled):
        up.update()
    assert len(calls) == 2                               # cancelled mid-extract, one tile written
    assert _tree_snapshot(tiles) == before               # old tiles + .regions.json unchanged
    # no staged build left behind: only the link and the tree it points at
    assert {p.name for p in (piroot / "terrain").iterdir()} == {"tiles", os.readlink(tiles)}

    monkeypatch.setattr(zipfile.ZipFile, "extract", real_extract)
    up.update()                                          # an uncancelled retry swaps in whole
    after = _tree_snapshot(tiles)
    assert json.loads(after[".regions.json"]) == {"us-west": "2025ed"}
    assert all(v == b"\x0b" * 256 for k, v in after.items() if k.endswith(".hgt"))


def test_terrain_install_keeps_other_regions_and_swaps_atomically(tmp_path):
    """The staged tree carries forward every tile of the regions it does not
    replace, and the live path is one symlink flip from old tree to new."""
    piroot = tmp_path / "pi"
    tiles = piroot / "terrain" / "tiles"
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES + ["N35W095"])   # N35W095 -> us-central
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west", "us-central"],
        log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    Updater(Config(base_url=ORIGIN, root=piroot, regions=("us-central",)), pub,
            remote=LocalDirRemote(store.root), today=TODAY).update()
    first = os.readlink(tiles)
    Updater(Config(base_url=ORIGIN, root=piroot, regions=("us-west", "us-central")), pub,
            remote=LocalDirRemote(store.root), today=TODAY).update()
    assert tiles.is_symlink() and os.readlink(tiles) != first
    assert not (piroot / "terrain" / first).exists()     # superseded tree reclaimed
    assert (tiles / "N35" / "N35W095.hgt").exists()      # carried forward
    assert (tiles / "N32" / "N32W120.hgt").exists()      # newly installed
    assert set(json.loads((tiles / ".regions.json").read_text())) == {"us-west", "us-central"}


def test_legacy_real_directory_tree_migrates_to_swapped_tree(tmp_path):
    """A device installed before BRF63 has terrain/tiles as a real directory.
    The next install carries its tiles and regions into the staged tree and
    replaces the directory with the swap link."""
    store, pub, _ = build_store_with_terrain(tmp_path)
    piroot = tmp_path / "pi"
    tiles = piroot / "terrain" / "tiles"
    legacy = tiles / "N40" / "N40W100.hgt"               # a tile from an older install
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"legacy")
    (tiles / ".regions.json").write_text(json.dumps({"us-central": "2023ed"}))
    Updater(Config(base_url=ORIGIN, root=piroot, regions=("us-west",)), pub,
            remote=LocalDirRemote(store.root), today=TODAY).update()
    assert tiles.is_symlink()
    assert legacy.read_bytes() == b"legacy"
    assert json.loads((tiles / ".regions.json").read_text()) == {
        "us-central": "2023ed", "us-west": "2024ed"}
    assert {p.name for p in (piroot / "terrain").iterdir()} == {"tiles", os.readlink(tiles)}


def _write_wmask(hgt_path, side):
    """Fixture-only stand-in for pyEfis MP10a's build_water_masks.py: a
    row-packed 1-bit-per-pixel bitmask, no header, written as ``<name>.wmask``
    next to its ``.hgt`` sibling. Content is arbitrary here -- this pins that
    make_terrain rides the file through verbatim, not the mask math itself.
    Built with stdlib int/bytes ops (no numpy): the real mask comes from
    MP10a's array pipeline, but make_terrain never inspects the bytes, so a
    deterministic fixture of the right length and packing is enough."""
    half = side // 2
    row_bytes = -(-side // 8)                          # ceil(side / 8)
    pad = row_bytes * 8 - side                          # np.packbits pads each row with trailing zero bits
    zero_row = bytes(row_bytes)
    half_bits = "0" * half + "1" * (side - half) + "0" * pad
    half_row = int(half_bits, 2).to_bytes(row_bytes, "big")
    content = zero_row * half + half_row * (side - half)
    hgt_path.with_suffix(".wmask").write_bytes(content)
    return content


def test_region_pack_rides_wmask_siblings_for_native_and_mip_tiles(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mip_pyramid(src, US_WEST_TILES, levels=2)
    expected = {}
    for n in US_WEST_TILES:
        ns = _ns(n)
        expected[f"{ns}/{n}.wmask"] = _write_wmask(src / ns / f"{n}.hgt", side=3601)
        for level in (1, 2):
            mp = src / ".mip" / str(level) / ns / f"{n}.hgt"
            expected[f".mip/{level}/{ns}/{n}.wmask"] = _write_wmask(mp, side=3600 // (2 ** level) + 1)

    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    with zipfile.ZipFile(packs[0].path) as z:
        names = set(z.namelist())
        for arcname, content in expected.items():
            assert arcname in names
            assert z.read(arcname) == content      # byte-identical, no re-encoding


def test_mosaic_pack_rides_wmask_siblings(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mosaic(src)
    expected = {}
    for lv in (4, 5, 6):
        spd = 225 >> (lv - 4)
        expected[f".mip/mosaic/L{lv}.wmask"] = _write_wmask(
            src / ".mip" / "mosaic" / f"L{lv}.hgt", side=2 * spd + 1)

    tp = make_terrain.build_mosaic_pack(
        src, out_dir=tmp_path / "b", edition="2024ed", url_base=f"{ORIGIN}/packs")
    with zipfile.ZipFile(tp.path) as z:
        names = set(z.namelist())
        for arcname, content in expected.items():
            assert arcname in names
            assert z.read(arcname) == content


def test_packs_unchanged_when_wmask_absent(tmp_path):
    """Absent masks are a permanently supported state (an edition built before
    MP10b, or a level MP10a didn't cover): no .wmask member appears and the
    rest of the pack is exactly what it was before this channel existed."""
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mip_pyramid(src, US_WEST_TILES, levels=2)
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    with zipfile.ZipFile(packs[0].path) as z:
        names = set(z.namelist())
    assert not any(n.endswith(".wmask") for n in names)
    assert names == {
        "N32/N32W120.hgt", "N33/N33W121.hgt",
        ".mip/1/N32/N32W120.hgt", ".mip/1/N33/N33W121.hgt",
        ".mip/2/N32/N32W120.hgt", ".mip/2/N33/N33W121.hgt",
        "pack_meta.json",
    }

    src2 = make_hgt_tree(tmp_path / "hgt2", US_WEST_TILES)
    _add_mosaic(src2)
    tp = make_terrain.build_mosaic_pack(
        src2, out_dir=tmp_path / "b2", edition="2024ed", url_base=f"{ORIGIN}/packs")
    with zipfile.ZipFile(tp.path) as z:
        names2 = set(z.namelist())
    assert not any(n.endswith(".wmask") for n in names2)
    assert names2 == {
        ".mip/mosaic/L4.hgt", ".mip/mosaic/L4.json",
        ".mip/mosaic/L5.hgt", ".mip/mosaic/L5.json",
        ".mip/mosaic/L6.hgt", ".mip/mosaic/L6.json",
        "pack_meta.json",
    }


def test_installer_installs_wmask_siblings_alongside_tiles(tmp_path):
    """End-to-end through the real Pi updater: a .wmask rides into the tile
    tree exactly like its .hgt sibling (no core.py change -- the installer
    already extracts every zip member but pack_meta.json)."""
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _write_wmask(src / _ns(US_WEST_TILES[0]) / f"{US_WEST_TILES[0]}.hgt", side=3601)
    store = LocalStore(tmp_path / "r2")
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    sk, pub = signing.generate_keypair()
    make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                 sign=signing.sign, log=lambda *a: None)
    up = make_updater(tmp_path, pub, store.root)
    up.update()
    assert up.errors == []                              # verify-then-swap raised nothing
    tiles = tmp_path / "pi" / "terrain" / "tiles"
    ns = _ns(US_WEST_TILES[0])
    assert (tiles / ns / f"{US_WEST_TILES[0]}.wmask").exists()
    assert not (tiles / _ns(US_WEST_TILES[1]) / f"{US_WEST_TILES[1]}.wmask").exists()


def test_manifest_signature_verifies_with_and_without_masks(tmp_path):
    """The signed-manifest contract (docs/data_manager_implementation.md) is
    untouched by the ride-along channel: `packtool verify`'s check
    (`signing.verify_file`) passes for a manifest covering a masked pack and
    one covering an unmasked pack, identically."""
    for label, add_mask in (("masked", True), ("bare", False)):
        src = make_hgt_tree(tmp_path / f"hgt-{label}", US_WEST_TILES)
        if add_mask:
            _write_wmask(src / _ns(US_WEST_TILES[0]) / f"{US_WEST_TILES[0]}.hgt", side=3601)
        store = LocalStore(tmp_path / f"r2-{label}")
        packs = make_terrain.make_terrain_packs(
            src_root=src, out_dir=tmp_path / f"build-{label}", edition="2024ed",
            url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
        sk, pub = signing.generate_keypair()
        make_terrain.update_manifest(store, sk, packs, generated="2026-06-14T00:00:00Z", gate=STANDIN,
                                     sign=signing.sign, log=lambda *a: None)
        trusted = signing.verify_file(store.root / "manifest.json", pub)
        assert trusted   # non-empty trusted comment -> signature verified OK


def test_corrupt_terrain_pack_leaves_tree_untouched(tmp_path):
    store, pub, packs = build_store_with_terrain(tmp_path)
    # tamper the pack bytes in the store
    pk = store.root / "packs" / packs[0].path.name
    pk.write_bytes(pk.read_bytes() + b"corrupt")
    up = make_updater(tmp_path, pub, store.root)
    up.update()
    assert up.errors                                    # sha mismatch recorded
    assert not (tmp_path / "pi" / "terrain" / "tiles" / "N32").exists()


# --- --require-wmask: the publish gate for a mask-carrying edition (AER-2287) ---

def test_missing_wmask_members_reports_masked_levels_only(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mip_pyramid(src, US_WEST_TILES, levels=2)
    n0, n1 = US_WEST_TILES
    _write_wmask(src / ".mip" / "1" / _ns(n0) / f"{n0}.hgt", side=1801)   # one of four
    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "build", edition="2024ed",
        url_base=f"{ORIGIN}/packs", only_regions=["us-west"], log=lambda *a: None)
    missing = make_terrain.missing_wmask_members(packs[0].path)
    assert missing == sorted([f".mip/2/{_ns(n0)}/{n0}.hgt",
                              f".mip/1/{_ns(n1)}/{n1}.hgt",
                              f".mip/2/{_ns(n1)}/{n1}.hgt"])
    assert not any(not m.startswith(".mip/") for m in missing)   # native L0 never required


def test_missing_wmask_members_mosaic(tmp_path):
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mosaic(src)
    out = tmp_path / "b"
    tp = make_terrain.build_mosaic_pack(src, out_dir=out, edition="2024ed",
                                        url_base=f"{ORIGIN}/packs")
    assert make_terrain.missing_wmask_members(tp.path) == [
        ".mip/mosaic/L4.hgt", ".mip/mosaic/L5.hgt", ".mip/mosaic/L6.hgt"]
    for lv in (4, 5, 6):
        _write_wmask(src / ".mip" / "mosaic" / f"L{lv}.hgt", side=2 * (225 >> (lv - 4)) + 1)
    tp = make_terrain.build_mosaic_pack(src, out_dir=out, edition="2024ed",
                                        url_base=f"{ORIGIN}/packs")
    assert make_terrain.missing_wmask_members(tp.path) == []


def test_cli_require_wmask_refuses_before_upload(tmp_path, monkeypatch):
    from packtools import cli
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mosaic(src)
    uploads = []
    monkeypatch.setattr(make_terrain, "update_manifest",
                        lambda *a, **k: uploads.append(a))
    # --upload checks the live manifest for an already-published edition
    # before building; stand in for R2 and the device reader so the test
    # reaches the mask gate without credentials.
    from packtools import upload
    monkeypatch.setattr(upload.R2Store, "from_env", classmethod(lambda cls, b=None: object()))
    monkeypatch.setattr(cli, "_published_at", lambda *a: set())
    monkeypatch.setattr(cli, "_load_secret", lambda args: None)
    (tmp_path / "pyefis-src" / "pyefis").mkdir(parents=True)
    monkeypatch.setenv("PYEFIS_SRC_DIR", str(tmp_path / "pyefis-src"))
    argv = ["make-terrain", str(src), "--edition", "2024ed", "--mosaic",
            "--out", str(tmp_path / "b"), "--require-wmask"]
    # The mask gate must refuse before anything is uploaded.
    assert cli.main(argv + ["--upload", "--origin", "community"]) == 1
    assert uploads == []
    for lv in (4, 5, 6):
        _write_wmask(src / ".mip" / "mosaic" / f"L{lv}.hgt", side=2 * (225 >> (lv - 4)) + 1)
    assert cli.main(argv) == 0                            # masks present: gate passes


def test_cli_upload_labels_terrain_records_agency_by_default(tmp_path, monkeypatch):
    # Bill's ruling on AER-5978 (superseding AER-4101's "federal"): a terrain
    # build without --origin labels its records "agency", since Copernicus is
    # not FAA-originated (PACK-003 has no terrain default in the catalogue).
    from packtools import cli, upload
    src = make_hgt_tree(tmp_path / "hgt", US_WEST_TILES)
    _add_mosaic(src)
    for lv in (4, 5, 6):
        _write_wmask(src / ".mip" / "mosaic" / f"L{lv}.hgt", side=2 * (225 >> (lv - 4)) + 1)
    seen = []
    monkeypatch.setattr(make_terrain, "update_manifest", lambda *a, **k: seen.append(k["gate"]))
    monkeypatch.setattr(upload.R2Store, "from_env", classmethod(lambda cls, b=None: object()))
    monkeypatch.setattr(cli, "_published_at", lambda *a: set())
    monkeypatch.setattr(cli, "_load_secret", lambda args: None)
    (tmp_path / "pyefis-src" / "pyefis").mkdir(parents=True)
    monkeypatch.setenv("PYEFIS_SRC_DIR", str(tmp_path / "pyefis-src"))
    argv = ["make-terrain", str(src), "--edition", "2024ed", "--mosaic",
            "--out", str(tmp_path / "b"), "--require-wmask", "--upload"]
    assert cli.main(argv) == 0
    assert [g.origin for g in seen] == ["agency"] == [make_terrain.TERRAIN_ORIGIN]


# ---- TERRPAR1: region packs build in parallel, publish one at a time ----

# us-west, us-central and us-east, one each (regions.yaml bboxes); all
# three also fall in conus.
THREE_REGION_TILES = ["N32W120", "N33W121", "N40W095", "N40W080", "N41W075"]


def _three_region_tree(root):
    src = make_hgt_tree(root, THREE_REGION_TILES)
    _add_mip_pyramid(src, THREE_REGION_TILES, levels=2)
    for n in THREE_REGION_TILES:
        _write_wmask(src / ".mip" / "1" / _ns(n) / f"{n}.hgt", side=17)
        _write_wmask(src / ".mip" / "2" / _ns(n) / f"{n}.hgt", side=9)
    return src


def _members(path):
    with zipfile.ZipFile(path) as z:
        return [(i.filename, i.compress_type, z.read(i.filename)) for i in z.infolist()]


def test_parallel_build_matches_serial_member_for_member(tmp_path):
    src = _three_region_tree(tmp_path / "hgt")
    logs = {1: [], 3: []}
    built = {}
    for jobs in (1, 3):
        built[jobs] = make_terrain.make_terrain_packs(
            src_root=src, out_dir=tmp_path / f"j{jobs}", edition="2024ed",
            url_base=f"{ORIGIN}/packs", jobs=jobs, log=logs[jobs].append)
    # The -j 3 run really went through the pool; -j 1 did not.
    assert any("3 at a time" in m for m in logs[3])
    assert not any("at a time" in m for m in logs[1])
    regions = [tp.region for tp in built[1]]
    assert regions == [tp.region for tp in built[3]]
    assert {"us-central", "us-east", "us-west"} <= set(regions)   # + conus
    for a, b in zip(built[1], built[3]):
        # Same members, same order, same compression, same bytes (pack_meta
        # included); only the zip's own timestamps may differ.
        assert _members(a.path) == _members(b.path)
        assert a.entry.tiles_bbox == b.entry.tiles_bbox
        assert a.tile_count == b.tile_count
    # No build leftovers next to the packs.
    assert sorted(p.name for p in (tmp_path / "j3" / "packs").iterdir()) == sorted(
        tp.path.name for tp in built[3])


def test_on_pack_runs_in_this_process_one_pack_at_a_time(tmp_path):
    import os
    src = _three_region_tree(tmp_path / "hgt")
    seen = []
    busy = []

    def on_pack(tp):
        assert not busy, "on_pack re-entered"
        busy.append(1)
        seen.append((tp.region, os.getpid(), tp.path.is_file()))
        busy.pop()

    packs = make_terrain.make_terrain_packs(
        src_root=src, out_dir=tmp_path / "b", edition="2024ed",
        url_base=f"{ORIGIN}/packs", jobs=3, on_pack=on_pack, log=lambda *a: None)
    assert sorted(r for r, _, _ in seen) == [tp.region for tp in packs]
    assert {pid for _, pid, _ in seen} == {os.getpid()}
    assert all(ok for _, _, ok in seen)


def test_failed_region_leaves_no_pack_and_others_still_build(tmp_path):
    src = _three_region_tree(tmp_path / "hgt")
    # A tile that cannot be read fails only its own region (us-east).
    (src / "N39").mkdir()
    (src / "N39" / "N39W081.hgt").symlink_to(tmp_path / "nowhere.hgt")
    seen = []
    with pytest.raises(make_terrain.TerrainBuildError) as ei:
        make_terrain.make_terrain_packs(
            src_root=src, out_dir=tmp_path / "b", edition="2024ed",
            url_base=f"{ORIGIN}/packs", jobs=3, on_pack=lambda tp: seen.append(tp.region),
            log=lambda *a: None)
    # conus holds the bad tile too.
    assert sorted(ei.value.failed) == ["conus", "us-east"]
    assert sorted(seen) == ["us-central", "us-west"]
    left = sorted(p.name for p in (tmp_path / "b" / "packs").iterdir())
    assert left == ["terrain-us-central-2024ed.pack", "terrain-us-west-2024ed.pack"]


def test_default_jobs_is_cores_bounded_by_scratch(tmp_path, monkeypatch):
    from collections import namedtuple
    usage = namedtuple("usage", "total used free")
    sizes = {"a": 7_700, "b": 3_000, "c": 2_900}
    monkeypatch.setattr(make_terrain.shutil, "disk_usage", lambda p: usage(0, 0, 10**9))
    assert make_terrain.default_jobs(sizes, tmp_path, cpus=6) == 3     # one per region
    assert make_terrain.default_jobs(sizes, tmp_path, cpus=2) == 2     # one per core
    # Room for two of the largest region at once, not three.
    monkeypatch.setattr(make_terrain.shutil, "disk_usage", lambda p: usage(0, 0, 2 * 7_700 + 1))
    assert make_terrain.default_jobs(sizes, tmp_path, cpus=6) == 2
    # Not even one fits: still one (a full disk fails the build, as before).
    monkeypatch.setattr(make_terrain.shutil, "disk_usage", lambda p: usage(0, 0, 10))
    assert make_terrain.default_jobs(sizes, tmp_path, cpus=6) == 1


def _cli_upload_fakes(tmp_path, monkeypatch):
    from packtools import cli, upload
    monkeypatch.setattr(upload.R2Store, "from_env", classmethod(lambda cls, b=None: object()))
    monkeypatch.setattr(cli, "_published_at", lambda *a: set())
    monkeypatch.setattr(cli, "_load_secret", lambda args: None)
    (tmp_path / "pyefis-src" / "pyefis").mkdir(parents=True)
    monkeypatch.setenv("PYEFIS_SRC_DIR", str(tmp_path / "pyefis-src"))
    return cli


def test_cli_publishes_each_region_pack_on_its_own(tmp_path, monkeypatch):
    from packtools.gate import GateError
    cli = _cli_upload_fakes(tmp_path, monkeypatch)
    src = _three_region_tree(tmp_path / "hgt")
    # us-central's mip tiles lose their masks: --require-wmask holds that pack
    # back, and the gate refuses us-east; us-west still publishes.
    for lv in (1, 2):
        (src / ".mip" / str(lv) / "N40" / "N40W095.wmask").unlink()
    writes = []

    def update_manifest(store, secret, packs, **k):
        assert len(packs) == 1, "one manifest write per pack"
        writes.append(packs[0].region)
        if packs[0].region == "us-east":
            raise GateError("refused by the fake gate")

    monkeypatch.setattr(make_terrain, "update_manifest", update_manifest)
    out = tmp_path / "b"
    rc = cli.main(["make-terrain", str(src), "--edition", "2024ed", "--out", str(out),
                   "--only", "us-west", "us-central", "us-east", "-j", "3",
                   "--require-wmask", "--upload", "--rm-uploaded"])
    assert rc == 1
    assert sorted(writes) == ["us-east", "us-west"]
    # Only the published pack is removed from scratch.
    assert sorted(p.name for p in (out / "packs").iterdir()) == [
        "terrain-us-central-2024ed.pack", "terrain-us-east-2024ed.pack"]


def test_cli_all_published_exits_zero(tmp_path, monkeypatch):
    cli = _cli_upload_fakes(tmp_path, monkeypatch)
    src = _three_region_tree(tmp_path / "hgt")
    writes = []
    monkeypatch.setattr(make_terrain, "update_manifest",
                        lambda store, secret, packs, **k: writes.append(packs[0].region))
    rc = cli.main(["make-terrain", str(src), "--edition", "2024ed",
                   "--out", str(tmp_path / "b"), "--only", "us-west", "us-central",
                   "us-east", "--require-wmask", "--upload"])
    assert rc == 0
    assert sorted(writes) == ["us-central", "us-east", "us-west"]
