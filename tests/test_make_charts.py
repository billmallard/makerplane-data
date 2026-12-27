# SPDX-License-Identifier: Apache-2.0
"""SECT4: the VFR chart pack builder (packtools/make_charts.py).

No network and no rasterio except where a test asks for it by name: the
charts here are synthetic Lambert rasters, built from the same RasterInfo the
crop table carries, and the tile edge is shrunk to 64 px so a whole build
runs in well under a second.
"""

import dataclasses
import datetime as dt
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from packtools import make_charts as mc
from packtools import packmeta, signing, vfr_crops
from packtools.cycles import vfr_cycle
from packtools.upload import LocalStore
from packtools.vfr_crops import Crop, CropTable, Lcc, RasterInfo

ROOT = Path(__file__).resolve().parent.parent
CYCLE = vfr_cycle(dt.date(2026, 12, 12))        # 261029, the live edition the brief measured


@pytest.fixture(autouse=True)
def small_tiles(monkeypatch):
    monkeypatch.setattr(mc, "TILE", 64)


# --- a synthetic chart near Denver ---------------------------------------------

LCC = Lcc(lat_0=39.0, lon_0=-105.0, lat_1=38.0, lat_2=40.0)


def raster(x0=-60000.0, y0=60000.0, px=100.0, size=1200) -> RasterInfo:
    return RasterInfo(size, size, (x0, px, 0.0, y0, 0.0, -px), LCC)


def palette(seed: int) -> np.ndarray:
    """256 distinct colours; a different seed gives a mostly different set."""
    i = np.arange(256, dtype=np.uint32)
    r, g, b = (i * 3 + seed) % 256, (255 - i + 2 * seed) % 256, (i * 7 + 5 * seed) % 256
    return (r << 16) | (g << 8) | b


def index_band(size=1200) -> np.ndarray:
    r, c = np.mgrid[0:size, 0:size]
    return ((r * 37 + c * 11) % 200).astype(np.uint8)    # every tile sees all 200


def crop_on(r: RasterInfo, name="Test", quad=((100, 100), (1100, 100), (1100, 1100), (100, 1100)),
            product="sectional") -> Crop:
    if product == "sectional":
        corners = {c: r.pixel_to_latlon(*p) for c, p in zip(vfr_crops.CORNERS, quad)}
    else:
        corners = dict(zip(vfr_crops.CORNERS, quad))
    suffix = "SEC" if product == "sectional" else "TAC"
    return Crop(name=name, product=product, file=f"{name} {suffix}.tif", zip=name,
                corners=corners, raster=r)


def expected_rgb(r: RasterInfo, band: np.ndarray, lut: np.ndarray, key: mc.TileKey,
                 row: int, col: int) -> int:
    """The colour a tile pixel should take, by the scalar projection."""
    lat0, lon0 = key.sw
    step = key.span / mc.TILE
    c, rr = r.latlon_to_pixel(lat0 + key.span - (row + 0.5) * step, lon0 + (col + 0.5) * step)
    return int(lut[band[int(np.floor(rr)), int(np.floor(c))]])


# --- the grid --------------------------------------------------------------------

def test_tile_names_nest_in_terrain_cells():
    k = mc.TileKey("sec", 2, 39 * 4 + 1, -105 * 4 + 3)     # 39.25 N, 104.25 W
    assert k.cell == "N39W105"
    assert k.member == "sec/k2/N39W105/1_3.png"
    assert mc.TileKey.from_member(k.member) == k
    s = mc.TileKey("tac", 3, -1, 0)                          # just south of the equator
    assert s.cell == "S01E000" and s.member == "tac/k3/S01E000/7_0.png"
    assert mc.TileKey.from_member(s.member) == s


def test_array_projection_matches_the_scalar_one_on_every_real_crop():
    table = vfr_crops.load()
    for crop in table.crops.values():
        r = crop.raster
        (s, w, n, e) = mc.footprint(crop)
        lats, lons = np.array([s, (s + n) / 2, n]), np.array([w, (w + e) / 2, e])
        cols, rows = mc.lcc_forward_grid(r, lats, lons)
        for i, la in enumerate(lats):
            for j, lo in enumerate(lons):
                c, rr = r.latlon_to_pixel(float(la), float(lo))
                assert abs(cols[i, j] - c) < 1e-6 and abs(rows[i, j] - rr) < 1e-6, crop.file


def test_projection_agrees_with_proj():
    rasterio = pytest.importorskip("rasterio")
    crop = vfr_crops.load().crops["Denver SEC.tif"]
    lcc = crop.raster.lcc
    crs = rasterio.crs.CRS.from_dict({"proj": "lcc", "lat_0": lcc.lat_0, "lon_0": lcc.lon_0,
                                      "lat_1": lcc.lat_1, "lat_2": lcc.lat_2, "x_0": 0, "y_0": 0,
                                      "datum": "NAD83", "units": "m"})
    assert mc.projection_problems(crop, crop.raster, crs) == []
    moved = dataclasses.replace(lcc, lon_0=lcc.lon_0 + 0.001)
    assert mc.projection_problems(crop, dataclasses.replace(crop.raster, lcc=moved), crs)


# --- one chart ---------------------------------------------------------------------

def test_every_pixel_is_the_nearest_source_index_inside_the_crop(tmp_path):
    r, band, lut = raster(), index_band(), palette(0)
    crop = crop_on(r)
    ct = mc.tile_chart(crop, band, r, lut, tmp_path)
    assert ct.problems == [] and ct.floor > 4 and len(ct.tiles) > ct.floor
    quad = crop.pixel_quad(r)
    rng = np.random.default_rng(1)
    for key in sorted(ct.tiles)[::3]:
        rgb24, mask = mc.decode_png(ct.tiles[key].read_bytes())
        for row, col in rng.integers(0, mc.TILE, (40, 2)):
            lat0, lon0 = key.sw
            step = key.span / mc.TILE
            c, rr = r.latlon_to_pixel(lat0 + key.span - (row + 0.5) * step, lon0 + (col + 0.5) * step)
            inside = mc.edge_distance(quad, np.array([c]), np.array([rr]))[0]
            if abs(inside) < 1e-6:
                continue
            assert mask[row, col] == (inside > 0)
            if inside > 0:
                assert rgb24[row, col] == expected_rgb(r, band, lut, key, row, col)


def test_tiling_can_stop_at_the_cells_being_built(tmp_path):
    r, band, lut = raster(), index_band(), palette(0)
    crop = crop_on(r)
    whole = mc.tile_chart(crop, band, r, lut, tmp_path / "whole")
    cells = sorted({k.cell for k in whole.tiles})
    assert len(cells) > 1
    part = mc.tile_chart(crop, band, r, lut, tmp_path / "part", keep_cell=lambda c: c == cells[0])
    assert part.problems == [] and {k.cell for k in part.tiles} == {cells[0]}
    assert 0 < part.floor < whole.floor


def test_the_floor_fails_a_chart_whose_interior_comes_out_holed(tmp_path, monkeypatch):
    r, band, lut = raster(), index_band(), palette(0)
    crop = crop_on(r)
    real = mc.warp_tile
    victim = sorted(mc.interior_tiles(crop, mc.candidate_tiles(crop)))[0]

    def holed(index, rr, quad, key, masks=()):
        got = real(index, rr, quad, key, masks)
        if key == victim:
            got[1][5, 5] = False
        return got

    monkeypatch.setattr(mc, "warp_tile", holed)
    ct = mc.tile_chart(crop, band, r, lut, tmp_path)
    assert len(ct.problems) == 1 and "1 not fully covered" in ct.problems[0]


def test_masked_pixels_are_transparent_and_leave_the_floor(tmp_path):
    """SECT3b: a mask's source pixels come out transparent, every other crop
    pixel keeps its colour, and a tile the mask reaches is not counted in the
    floor, so the build still passes."""
    r, band, lut = raster(), index_band(), palette(0)
    plain = crop_on(r)
    m = vfr_crops.Mask("inset", 300, 300, 520, 610)
    masked = dataclasses.replace(plain, masks=(m,))
    keys = mc.candidate_tiles(plain)
    floor_plain, floor_masked = mc.interior_tiles(plain, keys), mc.interior_tiles(masked, keys)
    assert floor_masked < floor_plain                  # the mask takes tiles out of the floor
    ct = mc.tile_chart(masked, band, r, lut, tmp_path)
    assert ct.problems == []
    hidden = shown = 0
    quad = plain.pixel_quad(r)
    for key, path in ct.tiles.items():
        rgb24, alpha = mc.decode_png(path.read_bytes())
        cols, rows = mc.tile_pixels(r, key)
        c, rr = np.floor(cols), np.floor(rows)
        in_mask = (c >= m.col0) & (c < m.col1) & (rr >= m.row0) & (rr < m.row1)
        in_crop = mc.edge_distance(quad, cols, rows) >= 0
        assert not alpha[in_mask].any(), key
        assert alpha[in_crop & ~in_mask].all(), key
        hidden += int((in_mask & in_crop).sum())
        shown += int(alpha.sum())
    assert hidden > 1000 and shown > 0
    assert any(not mc.decode_png(ct.tiles[k].read_bytes())[1].all()
               for k in floor_plain - floor_masked)


def test_the_floor_fails_a_chart_that_reads_nothing(tmp_path, monkeypatch):
    r, band, lut = raster(), index_band(), palette(0)
    monkeypatch.setattr(mc, "warp_tile", lambda *a: None)
    ct = mc.tile_chart(crop_on(r), band, r, lut, tmp_path)
    assert ct.tiles == {} and "missing" in ct.problems[0]


# --- PNG ----------------------------------------------------------------------------

def test_png8_is_lossless_and_keeps_transparency():
    rgb24 = palette(3)[index_band(64)]
    mask = np.ones((64, 64), bool)
    mask[:10] = False
    data = mc.encode_png8(rgb24, mask)
    assert Image.open(io.BytesIO(data)).mode == "P"
    back, m = mc.decode_png(data)
    assert (m == mask).all() and (back[mask] == rgb24[mask]).all()


def test_an_edge_tile_using_all_256_entries_goes_truecolour(tmp_path):
    """A palette has no free index for transparency when a chart's edge tile
    uses all 256 entries."""
    r = raster()
    band = ((np.mgrid[0:1200, 0:1200][0] * 37 + np.mgrid[0:1200, 0:1200][1] * 11) % 256
            ).astype(np.uint8)
    ct = mc.tile_chart(crop_on(r), band, r, palette(0), tmp_path)
    assert ct.problems == []
    _, problems, stats = mc.finish_native([ct], tmp_path / "tree")
    assert problems == [] and 0 < stats["truecolour_tiles"] < len(ct.tiles)


def test_more_colours_than_a_palette_go_truecolour_still_lossless():
    rgb24 = np.arange(64 * 64, dtype=np.uint32).reshape(64, 64) * 997
    mask = np.ones((64, 64), bool)
    mask[0, 0] = False
    with pytest.raises(ValueError):
        mc.encode_png8(rgb24, mask)
    data, truecolour = mc.encode_lossless(rgb24, mask)
    assert truecolour and Image.open(io.BytesIO(data)).mode == "RGBA"
    back, m = mc.decode_png(data)
    assert (m == mask).all() and (back[mask] == rgb24[mask]).all()


# --- assembly ------------------------------------------------------------------------

def two_charts(tmp_path):
    """Two charts side by side on one raster grid, each with its own palette,
    so tiles on their seam are drawn by both. (Column 600 is lon_0, -105,
    a tile edge: a seam there would touch no tile twice.)"""
    r, band = raster(), index_band()
    west = crop_on(r, "West", ((100, 100), (650, 100), (650, 1100), (100, 1100)))
    east = crop_on(r, "East", ((650, 100), (1100, 100), (1100, 1100), (650, 1100)))
    cts = [mc.tile_chart(c, band, r, palette(seed), tmp_path / c.name)
           for c, seed in ((west, 0), (east, 101))]
    return r, band, cts


def test_seam_tiles_are_composited_and_pass_the_palette_check(tmp_path):
    r, band, cts = two_charts(tmp_path)
    assert all(ct.problems == [] for ct in cts)
    contributors, problems, stats = mc.finish_native(cts, tmp_path / "tree")
    assert problems == []
    seams = [k for k, v in contributors.items() if len(v) == 2]
    assert seams and stats["truecolour_tiles"] >= 1
    # A seam pixel takes the colour of the chart whose crop holds it.
    for key in seams[:2]:
        rgb24, mask = mc.decode_png((tmp_path / "tree" / key.member).read_bytes())
        for ct in cts:
            own, m = mc.decode_png(ct.tiles[key].read_bytes())
            assert (rgb24[m] == own[m]).all()


def test_palette_check_names_a_colour_from_no_contributing_chart(tmp_path):
    r, band, cts = two_charts(tmp_path)
    lut = cts[0].palette.copy()
    lut[band[600, 300]] ^= 0x010101                   # the west chart now claims another colour
    cts[0] = dataclasses.replace(cts[0], palette=lut)
    _, problems, _ = mc.finish_native(cts, tmp_path / "tree")
    assert problems and "outside the palettes of West SEC.tif" in problems[0]


def test_coarse_levels_average_and_drop_mostly_empty_pixels(tmp_path):
    tree = tmp_path / "tree"
    n = 4                                              # k=2 tiles per cell side
    for i in range(n):
        for j in range(n):
            key = mc.TileKey("sec", 2, 39 * n + i, -105 * n + j)
            rgb24 = np.full((64, 64), 0x204060 if j < 2 else 0x406080, np.uint32)
            mask = np.ones((64, 64), bool)
            if (i, j) == (0, 0):
                mask[:, :] = False
                mask[:, :16] = True                    # a quarter covered: k=0 drops it
            p = tree / key.member
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(mc.encode_png8(rgb24, mask))
    written = mc.build_coarse([mc.TileKey("sec", 2, 39 * n, -105 * n)], tree)
    assert sorted(k.member for k in written) == [
        "sec/k0/N39W105/0_0.png",
        "sec/k1/N39W105/0_0.png", "sec/k1/N39W105/0_1.png",
        "sec/k1/N39W105/1_0.png", "sec/k1/N39W105/1_1.png"]
    k0, m0 = mc.decode_png((tree / "sec/k0/N39W105/0_0.png").read_bytes())
    assert m0.sum() < 64 * 64 and m0[0].all()          # the south-west corner is gone
    west = k0[m0][:1]
    assert int(west[0]) == 0x204060                    # a block of one colour stays that colour
    k1, m1 = mc.decode_png((tree / "sec/k1/N39W105/1_1.png").read_bytes())
    assert m1.all() and (k1 == 0x406080).all()


# --- packing -------------------------------------------------------------------------

def built(tmp_path, **kw):
    r, band, lut = raster(), index_band(), palette(0)
    crop = crop_on(r)
    table = CropTable(reviewed_editions=["2026-10-29"], crops={crop.file: crop})

    def downloader(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(f"sub/{crop.file}", b"not read: the reader is faked")
        downloader.urls.append(url)
    downloader.urls = []
    out = mc.run(cycle=CYCLE, out_dir=tmp_path / "out", work_dir=tmp_path / "work", table=table,
                 jobs=1, downloader=downloader, reader=kw.pop("reader", lambda tif: (band, lut, r, None)),
                 projection_check=lambda *a: [], log=lambda *a: None, **kw)
    return out, downloader.urls


def test_a_build_packs_each_region_with_pack_meta_and_an_index(tmp_path):
    result, urls = built(tmp_path)
    assert urls == ["https://aeronav.faa.gov/visual/10-29-2026/sectional-files/Test.zip"]
    by_id = {p.pack_id: p for p in result.packs}
    assert set(by_id) <= {f"charts-{r}" for r in mc.DEFAULT_REGIONS} and by_id
    p = by_id[sorted(by_id)[0]]
    assert p.path.name == f"{p.pack_id}-261029.pack"
    assert p.sha256 == signing.sha256_file(p.path)
    with zipfile.ZipFile(p.path) as z:
        names = z.namelist()
        meta = json.loads(z.read("pack_meta.json"))
        index = json.loads(z.read("charts_index.json"))
        assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())
    tiles = [n for n in names if n.endswith(".png")]
    assert {n.split("/")[1] for n in tiles} == {"k0", "k1", "k2"}
    assert meta == {"id": p.pack_id, "kind": "charts", "cycle": "261029",
                    "effective": "2026-10-29", "expires": "2026-12-24",
                    "attribution": "FAA VFR Raster Charts (Sectional, TAC), AeroNav Products",
                    "license": "LicenseRef-us-public-domain", "license_url": mc.LICENSE_URL,
                    "schema_version": packmeta.SCHEMA_VERSION}
    assert index["charts"] == ["Test SEC.tif"] and index["tile_px"] == 64
    assert sum(index["tiles"].values()) == len(tiles)
    # Every member's cell belongs to the pack's region by its SW corner.
    from packtools.regions import load_regions, regions_for_tile
    regions = load_regions()
    assert all(p.region in regions_for_tile(n.split("/")[2], regions) for n in tiles)
    assert result.report["problems"] == [] and result.report["charts"]["Test SEC.tif"]["floor"] > 0


def test_pack_meta_reads_back_as_the_recorded_kind(tmp_path):
    """SECT6 recorded ``charts``: the header written here is exactly what
    PackMeta reads back, and the device installs it per pack id."""
    result, _ = built(tmp_path)
    path = result.packs[0].path
    meta = packmeta.read_zip(path)
    assert meta.as_dict() == json.loads(zipfile.ZipFile(path).read("pack_meta.json"))
    rec = packmeta.kind_record(meta.kind)
    assert (rec.container, rec.install, rec.per_provider) == ("zip", ("charts", "charts.pack"), True)


def test_a_rebuild_gives_the_same_bytes(tmp_path):
    a, _ = built(tmp_path / "a")
    b, _ = built(tmp_path / "b")
    assert [p.sha256 for p in a.packs] == [p.sha256 for p in b.packs]


def test_a_smoke_build_is_tagged_partial(tmp_path):
    result, _ = built(tmp_path, only_charts=["Test"])
    assert all(p.path.name.endswith("-261029-partial.pack") for p in result.packs)


def test_a_failed_crop_check_writes_no_pack(tmp_path):
    band, lut = index_band(), palette(0)
    recut = raster(size=1100)                       # the FAA re-cut the sheet
    with pytest.raises(mc.ChartsBuildError, match="re-review the crop"):
        built(tmp_path, reader=lambda tif: (band, lut, recut, None))
    assert not list((tmp_path / "out").rglob("*.pack"))


def test_an_unknown_region_is_refused(tmp_path):
    with pytest.raises(mc.ChartsBuildError, match="unknown region"):
        built(tmp_path, only_regions=["atlantis"])


def test_charts_are_chosen_by_the_regions_they_touch():
    table = vfr_crops.load()
    from packtools.regions import load_regions
    chosen = mc.select_charts(table, load_regions(), list(mc.DEFAULT_REGIONS))
    assert {"us-west", "us-central"} <= set(chosen["Denver SEC.tif"])
    assert chosen["Denver TAC.tif"]
    assert "conus" not in {r for v in chosen.values() for r in v}
    only = mc.select_charts(table, load_regions(), ["us-east"])
    assert "Denver SEC.tif" not in only and "New York SEC.tif" in only



# --- one set of bytes per chart (CHTPIN1) ------------------------------------------------

def flapping(crop, copies):
    """A downloader that serves the next of ``copies`` (bytes tagging the zip)
    on each call, the way the FAA served two Jacksonville.zips in one run."""
    def downloader(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        tag = copies[min(len(downloader.urls), len(copies) - 1)]
        with zipfile.ZipFile(dest, "w") as z:
            # A fixed date: the same copy must zip to the same sha256 in any second.
            z.writestr(zipfile.ZipInfo(f"sub/{crop.file}", (2026, 12, 23, 17, 17, 56)), tag)
        downloader.urls.append(url)
    downloader.urls = []
    return downloader


def zip_sha(tmp_path, crop, tag):
    one = flapping(crop, [tag])
    one("u", tmp_path / "sha.zip")
    return signing.sha256_file(tmp_path / "sha.zip")


def pinned_build(tmp_path, copies, pins):
    r, band, lut = raster(), index_band(), palette(0)
    crop = crop_on(r)
    table = CropTable(reviewed_editions=["2026-10-29"], crops={crop.file: crop})
    dl = flapping(crop, copies)
    run = lambda: mc.run(cycle=CYCLE, out_dir=tmp_path / "out", work_dir=tmp_path / "work",
                         table=table, jobs=1, downloader=dl, reader=lambda tif: (band, lut, r, None),
                         projection_check=lambda *a: [], log=lambda *a: None, pins=pins(crop))
    return run, dl


URL = "https://aeronav.faa.gov/visual/10-29-2026/sectional-files/Test.zip"


def test_a_pinned_zip_that_comes_back_different_is_fetched_again(tmp_path):
    good = zip_sha(tmp_path, crop_on(raster()), b"9b8f")
    run, dl = pinned_build(tmp_path, [b"2ecb", b"9b8f"], lambda crop: {URL: good})
    result = run()
    assert len(dl.urls) == 2
    assert result.report["sources"][0]["sha256"] == good


def test_a_pinned_zip_that_never_matches_writes_no_pack(tmp_path):
    good = zip_sha(tmp_path, crop_on(raster()), b"9b8f")
    run, dl = pinned_build(tmp_path, [b"2ecb"], lambda crop: {URL: good})
    with pytest.raises(mc.ChartsBuildError, match="not the pinned"):
        run()
    assert len(dl.urls) == mc.PIN_ATTEMPTS
    assert not list((tmp_path / "out").rglob("*.pack"))


def test_two_regions_pinned_from_one_fetch_build_from_the_same_bytes(tmp_path):
    """The run's plan fetches each zip once; every region job then holds that
    copy, even when the FAA hands the next fetch a different one."""
    r = raster()
    crop = crop_on(r)
    table = CropTable(reviewed_editions=["2026-10-29"], crops={crop.file: crop})
    plan_dl = flapping(crop, [b"9b8f"])
    pins = mc.pin_sources(CYCLE, work_dir=tmp_path / "plan", table=table,
                          downloader=plan_dl, log=lambda *a: None)
    assert list(pins) == [URL] and plan_dl.urls == [URL]
    shas = set()
    for job, copies in (("a", [b"9b8f"]), ("b", [b"2ecb", b"9b8f"])):
        run, _ = pinned_build(tmp_path / job, copies, lambda crop: pins)
        shas.add(run().report["sources"][0]["sha256"])
    assert shas == {pins[URL]}


def test_a_given_pin_is_not_fetched_and_an_unknown_one_is_refused(tmp_path):
    r = raster()
    crop = crop_on(r)
    table = CropTable(reviewed_editions=["2026-10-29"], crops={crop.file: crop})
    dl = flapping(crop, [b"x"])
    pins = mc.pin_sources(CYCLE, work_dir=tmp_path, table=table, downloader=dl,
                          given={URL: "9b8f" + "0" * 60}, log=lambda *a: None)
    assert pins == {URL: "9b8f" + "0" * 60} and dl.urls == []
    with pytest.raises(mc.ChartsBuildError, match="not a source of this build"):
        mc.pin_sources(CYCLE, work_dir=tmp_path, table=table, downloader=dl,
                       given={URL.replace("10-29", "12-24"): "0" * 64}, log=lambda *a: None)
    with pytest.raises(mc.ChartsBuildError, match="not a sha256"):
        mc.pin_sources(CYCLE, work_dir=tmp_path, table=table, downloader=dl,
                       given={URL: "9b8f2afd..."}, log=lambda *a: None)



def test_every_region_job_of_charts_yml_builds_from_the_plans_pins():
    import yaml
    wf = yaml.safe_load((Path(__file__).parents[1] / ".github/workflows/charts.yml").read_text())
    plan = "\n".join(s.get("run", "") for s in wf["jobs"]["plan"]["steps"])
    assert "packtool chart-pins" in plan and wf["jobs"]["plan"]["outputs"]["pins"]
    for job in ("build", "publish"):
        steps = wf["jobs"][job]["steps"]
        runs = [s for s in steps if "make-charts" in s.get("run", "")]
        assert runs and all("--pins work/pins.json" in s["run"] for s in runs), job
        assert all(s["env"]["PINS"] == "${{ needs.plan.outputs.pins }}" for s in runs), job


# --- the test location -----------------------------------------------------------------

def test_a_test_build_is_signed_with_a_throwaway_key(tmp_path):
    result, _ = built(tmp_path)
    cat, sig, pub = mc.sign_test_catalog(result.packs, CYCLE, tmp_path / "cat",
                                         generated="2026-12-12T00:00:00Z")
    assert cat.name == "charts-test-catalog.json"
    signing.verify(cat.read_bytes(), sig.read_text(), pub.read_text())
    production = (ROOT / "keys" / "minisign.pub").read_text()
    with pytest.raises(Exception):
        signing.verify(cat.read_bytes(), sig.read_text(), production)
    doc = json.loads(cat.read_text())
    assert "not a manifest" in doc["what"] and "schema" not in doc
    assert {p["sha256"] for p in doc["packs"]} == {p.sha256 for p in result.packs}


def test_a_test_build_uploads_only_under_the_test_prefix(tmp_path):
    result, _ = built(tmp_path)
    files = mc.sign_test_catalog(result.packs, CYCLE, tmp_path / "cat")
    store = LocalStore(tmp_path / "r2")
    keys = mc.upload_test(store, result.packs, files, "261029", "us-west", log=lambda *a: None)
    assert keys and all(k.startswith("test-fixtures/charts/261029/us-west/") for k in keys)
    assert set(store.list_keys("")) == set(keys)
    assert not store.exists("manifest.json")
    for bad in (("261029", "us-west", "../manifest.json"), ("261029", "..", "x"),
                ("", "us-west", "x")):
        with pytest.raises(ValueError):
            mc.charts_test_key(*bad)
