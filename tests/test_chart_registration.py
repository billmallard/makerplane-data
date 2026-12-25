# SPDX-License-Identifier: Apache-2.0
"""SECT5: the VFR chart registration gate (packtools/chart_registration.py).

Synthetic charts in the style of test_make_charts: a Lambert raster near
Denver, 200 m pixels, a 128 px tile (a Sectional tile pixel is then about
200 m too, as on a real chart, 42 m and 43 m). Airports are drawn into the raster as
the FAA draws them (a magenta disc on a Sectional, an outlined runway on a
TAC), and an airports pack is written to match. Each test that says the gate
fails moves something, the chart or the pipeline, and confirms the build
stops with no pack written.
"""

import datetime as dt
import math
import sqlite3
import zipfile
from pathlib import Path

import numpy as np
import pytest

from packtools import chart_registration as reg
from packtools import make_charts as mc
from packtools.cycles import vfr_cycle
from packtools.vfr_crops import Crop, CropTable, CORNERS, Lcc, Mask, RasterInfo

CYCLE = vfr_cycle(dt.date(2026, 12, 12))
LCC = Lcc(lat_0=39.0, lon_0=-105.0, lat_1=38.0, lat_2=40.0)
SIZE = 1200
PX = 200.0
PAPER, MAGENTA, WHITE, BROWN = 0, 1, 2, 3
PALETTE = np.zeros(256, np.uint32)
PALETTE[[PAPER, MAGENTA, WHITE, BROWN]] = [0xF0CC86, 0x783240, 0xFFFFFF, 0x684639]


@pytest.fixture(autouse=True)
def small_tiles(monkeypatch):
    monkeypatch.setattr(mc, "TILE", 128)


def raster() -> RasterInfo:
    return RasterInfo(SIZE, SIZE, (-SIZE * PX / 2, PX, 0.0, SIZE * PX / 2, 0.0, -PX), LCC)


def crop_of(r: RasterInfo, product: str, masks=()) -> Crop:
    quad = ((100, 100), (1100, 100), (1100, 1100), (100, 1100))
    if product == "sectional":
        corners = {c: r.pixel_to_latlon(*p) for c, p in zip(CORNERS, quad)}
        name, suffix = "Test", "SEC"
    else:
        corners = dict(zip(CORNERS, quad))
        name, suffix = "Test", "TAC"
    return Crop(name=name, product=product, file=f"{name} {suffix}.tif", zip=f"{name}_{suffix}",
                corners=corners, raster=r, masks=tuple(masks))


#: Airport sites on the raster, source pixels: a 4 x 4 grid inside the
#: crop, spaced wider than the neighbour rule.
SITES = [(300 + 180 * i, 300 + 180 * j) for i in range(4) for j in range(4)]


def write_airports(path: Path, r: RasterInfo, sites, *, length_ft=4000.0, surface="ASPH",
                   runway_px=12.0) -> list[tuple[str, float, float]]:
    """An airports pack with one airport per site: its ARP at the site and
    one runway running 30 degrees east of north through it."""
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE airports (site_no TEXT PRIMARY KEY, icao TEXT, name TEXT, lat REAL,
            lon REAL, elev_ft REAL, mag_var REAL, state TEXT, city TEXT, icao_id TEXT);
        CREATE TABLE runways (site_no TEXT, rwy_id TEXT, length_ft REAL, width_ft REAL,
            surface TEXT, lighting TEXT);
        CREATE TABLE runway_ends (site_no TEXT, rwy_id TEXT, end_id TEXT, lat REAL, lon REAL);
    """)
    out = []
    dc, dr = runway_px * math.sin(math.radians(30)), -runway_px * math.cos(math.radians(30))
    for n, (c, row) in enumerate(sites):
        lat, lon = r.pixel_to_latlon(c, row)
        ident = f"T{n:02d}"
        con.execute("INSERT INTO airports VALUES (?,?,?,?,?,0,0,'CO','X',NULL)",
                    (str(n), ident, ident, lat, lon))
        con.execute("INSERT INTO runways VALUES (?, '03/21', ?, 75, ?, '')",
                    (str(n), length_ft, surface))
        for end, s in (("03", -1), ("21", 1)):
            la, lo = r.pixel_to_latlon(c + s * dc, row + s * dr)
            con.execute("INSERT INTO runway_ends VALUES (?, '03/21', ?, ?, ?)", (str(n), end, la, lo))
        out.append((ident, lat, lon))
    con.commit()
    con.close()
    return out


def draw_discs(sites, shift=(0.0, 0.0), radius=30.0) -> np.ndarray:
    """A Sectional: paper, a magenta disc at each site (moved by ``shift``
    source px), a white runway inside, and a brown contour line that must
    not read as ink."""
    band = np.full((SIZE, SIZE), PAPER, np.uint8)
    rr, cc = np.mgrid[0:SIZE, 0:SIZE]
    band[(rr % 97) < 3] = BROWN
    for c, r in sites:
        c, r = c + shift[0], r + shift[1]
        band[(cc + 0.5 - c) ** 2 + (rr + 0.5 - r) ** 2 <= radius ** 2] = MAGENTA
        band[(np.abs(cc + 0.5 - c) < 2) & (np.abs(rr + 0.5 - r) < radius * 0.6)] = WHITE
    return band


def draw_rings(sites, inner=21.0, outer=26.0) -> np.ndarray:
    """A Sectional's open ring at each site, as drawn for an airport with no
    hard runway."""
    band = np.full((SIZE, SIZE), PAPER, np.uint8)
    rr, cc = np.mgrid[0:SIZE, 0:SIZE] + 0.5
    for c, r in sites:
        d = np.hypot(cc - c, rr - r)
        band[(d >= inner) & (d <= outer)] = MAGENTA
    return band


def draw_runways(sites, shift=(0.0, 0.0), half=11.0, core=4.0, runway_px=12.0) -> np.ndarray:
    """A TAC: each runway as a magenta outline around a white core."""
    band = np.full((SIZE, SIZE), PAPER, np.uint8)
    rr, cc = np.mgrid[0:SIZE, 0:SIZE] + 0.5
    ux, uy = math.sin(math.radians(30)), -math.cos(math.radians(30))
    for c, r in sites:
        c, r = c + shift[0], r + shift[1]
        along = (cc - c) * ux + (rr - r) * uy
        across = np.abs((cc - c) * uy - (rr - r) * ux)
        t = np.clip(along, -runway_px, runway_px)
        d = np.hypot(along - t, across)
        band[d <= half] = MAGENTA
        band[d < core] = WHITE
    return band


def build(tmp_path, band, product="sectional", airports="default", masks=(), **kw):
    r = raster()
    crop = crop_of(r, product, masks)
    table = CropTable(reviewed_editions=["2026-10-29"], crops={crop.file: crop})
    if airports == "default":
        airports = tmp_path / "apt.sqlite"
        write_airports(airports, r, SITES)

    def downloader(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(crop.file, b"not read")
    return mc.run(cycle=CYCLE, out_dir=tmp_path / "out", work_dir=tmp_path / "work", table=table,
                  jobs=1, downloader=downloader, reader=lambda tif: (band, PALETTE, r, None),
                  projection_check=lambda *a: [], airports=airports, log=lambda *a: None, **kw)


# --- ink --------------------------------------------------------------------------

def test_ink_is_the_airport_hues_and_not_contours_or_tints():
    ink = [0x783232, 0x681C29, 0x78344B, 0x883836, 0x086868, 0x086888, 0x08576B]
    not_ink = [0x684639, 0x685838, 0x804838, 0x7B4727, 0xF0CC86, 0xFFFFFF, 0x4B816D,
               0xD8E8CE, 0x000000, 0xF8F858]
    got = reg.ink_of(np.array(ink + not_ink, np.uint32))
    assert got.tolist() == [True] * len(ink) + [False] * len(not_ink)


# --- a Sectional --------------------------------------------------------------------

def test_discs_where_nasr_puts_them_pass_with_residuals_reported(tmp_path):
    result = build(tmp_path, draw_discs(SITES))
    block = result.report["registration"]["charts"]["Test SEC.tif"]
    assert block["candidates"] == len(SITES) and block["found"] == len(SITES)
    # A nearest-pixel warp: under one source pixel.
    assert block["median_m"] < PX and block["max_m"] < 1.5 * PX
    assert result.packs


def test_a_chart_drawn_off_its_airports_fails_and_writes_no_pack(tmp_path):
    """The whole chart 3 px (600 m) east of NASR: over the 400 m limit."""
    with pytest.raises(mc.ChartsBuildError, match="registration: median") as e:
        build(tmp_path, draw_discs(SITES, shift=(3.0, 0.0)))
    reg_block = e.value.report["registration"]["charts"]["Test SEC.tif"]
    assert reg_block["median_east_m"] == pytest.approx(600, abs=PX / 2)
    assert abs(reg_block["median_north_m"]) < PX / 2
    assert not list((tmp_path / "out").rglob("*.pack"))


def test_a_pipeline_regression_fails_the_gate(tmp_path, monkeypatch):
    """The chart is right; our warp samples 3 px north of where it should.
    The floor and palette checks pass (every tile is full, every colour the
    chart's), and only the registration gate stops it."""
    real = mc.lcc_forward_grid

    def off(raster_, lats, lons):
        cols, rows = real(raster_, lats, lons)
        return cols, rows - 3.0
    monkeypatch.setattr(mc, "lcc_forward_grid", off)
    with pytest.raises(mc.ChartsBuildError) as e:
        build(tmp_path, draw_discs(SITES))
    assert all("registration" in p for p in e.value.problems)
    block = e.value.report["registration"]["charts"]["Test SEC.tif"]
    assert block["median_north_m"] == pytest.approx(-600, abs=PX / 2)   # drawn 600 m south


def test_airports_scattered_off_nasr_fail_on_the_median(tmp_path):
    """Each disc 3 px (600 m) off, east, west, north or south in turn: no
    common offset, so only the median residual can catch it."""
    moves = [(3, 0), (-3, 0), (0, 3), (0, -3)]
    drawn = [(c + moves[i % 4][0], r + moves[i % 4][1]) for i, (c, r) in enumerate(SITES)]
    with pytest.raises(mc.ChartsBuildError) as e:
        build(tmp_path, draw_discs(drawn))
    assert len(e.value.problems) == 1 and "median NASR-to-drawn" in e.value.problems[0]


def test_an_airport_under_a_mask_is_not_measured(tmp_path):
    """A masked inset is transparent in the tiles; its airports are not the
    chart's to judge. The mask covers the first column of four sites."""
    mask = Mask("inset", 250, 250, 350, 900)
    result = build(tmp_path, draw_discs(SITES), masks=[mask])
    block = result.report["registration"]["charts"]["Test SEC.tif"]
    assert block["candidates"] == len(SITES) - 4 and block["found"] == len(SITES) - 4


def test_a_chart_too_far_off_to_find_fails(tmp_path):
    """Beyond the search radius nothing is found: that fails too."""
    with pytest.raises(mc.ChartsBuildError, match="0 of 16 airports found.*under 25%"):
        build(tmp_path, draw_discs(SITES, shift=(60.0, 0.0)))


def test_a_small_shift_fails_on_the_offset_before_the_median(tmp_path):
    """About 1.7 px (340 m) north-east of NASR: the median residual is under
    the Sectional's 400 m limit, but every airport moved the same way, and
    the median offset is over its 300 m one."""
    with pytest.raises(mc.ChartsBuildError) as e:
        build(tmp_path, draw_discs(SITES, shift=(1.2, -1.2)))
    assert len(e.value.problems) == 1 and "median offset" in e.value.problems[0]


def test_a_chart_with_few_airports_here_is_reported_not_judged(tmp_path):
    """A region build that holds only a corner of a chart has few airports
    of it. That is not a failure; the report says the chart was not judged."""
    apt = tmp_path / "few.sqlite"
    write_airports(apt, raster(), SITES[:reg.MIN_CANDIDATES - 1])
    result = build(tmp_path, draw_discs(SITES), airports=apt)
    block = result.report["registration"]["charts"]["Test SEC.tif"]
    assert block["judged"] is False and block["candidates"] == reg.MIN_CANDIDATES - 1
    assert result.packs


def test_a_seaplane_base_is_not_a_candidate(tmp_path):
    apt = tmp_path / "water.sqlite"
    write_airports(apt, raster(), SITES, surface="WATER")
    result = build(tmp_path, draw_discs(SITES), airports=apt)
    block = result.report["registration"]["charts"]["Test SEC.tif"]
    assert block["candidates"] == 0 and block["judged"] is False


def test_an_airport_with_no_hard_runway_is_found_by_its_open_ring(tmp_path):
    """Turf and gravel fields are drawn as an open ring; most of Alaska is."""
    apt = tmp_path / "turf.sqlite"
    write_airports(apt, raster(), SITES, surface="TURF")
    result = build(tmp_path, draw_rings(SITES), airports=apt)
    block = result.report["registration"]["charts"]["Test SEC.tif"]
    assert block["found"] == len(SITES) and block["median_m"] < PX


def test_a_ring_is_not_found_by_the_disc_filter(tmp_path):
    """A hard-surfaced airport's filter does not take an open ring for its
    disc: the paper inside the ring scores against it."""
    with pytest.raises(mc.ChartsBuildError, match="0 of 16 airports found"):
        build(tmp_path, draw_rings(SITES))


def test_a_crowded_airport_is_skipped(tmp_path):
    apt = tmp_path / "apt.sqlite"
    sites = SITES + [(SITES[0][0] + 50, SITES[0][1])]      # 50 px from T00
    write_airports(apt, raster(), sites)
    result = build(tmp_path, draw_discs(SITES), airports=apt)
    block = result.report["registration"]["charts"]["Test SEC.tif"]
    assert block["candidates"] == len(SITES) - 1


def test_without_an_airports_pack_the_report_says_not_run(tmp_path):
    result = build(tmp_path, draw_discs(SITES), airports=None)
    assert result.report["registration"] == {"not_run": "no airports pack was given"}


def test_the_measurement_runs_on_a_built_pack_too(tmp_path):
    result = build(tmp_path, draw_discs(SITES))
    table = CropTable(reviewed_editions=[], crops={"Test SEC.tif": crop_of(raster(), "sectional")})
    got = {}
    for p in result.packs:
        got.update(reg.measure(reg.zip_reader(p.path), table, tmp_path / "apt.sqlite",
                               ["Test SEC.tif"]))
    s = got["Test SEC.tif"].summary()
    assert s["found"] == len(SITES) and s["median_m"] < PX


# --- a TAC ----------------------------------------------------------------------------

def test_runway_patterns_where_nasr_puts_them_pass(tmp_path):
    result = build(tmp_path, draw_runways(SITES), product="tac")
    block = result.report["registration"]["charts"]["Test TAC.tif"]
    assert block["found"] == len(SITES) and block["median_m"] < PX


def test_a_tac_drawn_off_its_runways_fails(tmp_path):
    with pytest.raises(mc.ChartsBuildError, match="registration: median"):
        build(tmp_path, draw_runways(SITES, shift=(0.0, 3.0)), product="tac")


# --- the window -----------------------------------------------------------------------

def test_a_window_across_tiles_reads_each_pixel_from_its_tile():
    """Every pixel of a window spanning four tiles, on both sides of the
    equator and the meridian, comes from the tile and pixel it should."""
    T = mc.TILE

    def read(tier, k, ty, tx):
        rows = np.arange(T)[:, None]
        cols = np.arange(T)[None, :]
        gy = -(ty + 1) * T + rows               # global row of each pixel
        gx = tx * T + cols
        rgb = ((gy % 4096) << 12 | (gx % 4096)).astype(np.uint32)
        return rgb, np.ones((T, T), bool)
    for gx0, gy0 in ((-40, -30), (100, 37), (-200, -130)):
        rgb, opq, whole = reg.read_window(read, "sec", 2, gx0, gy0, 90, 70)
        gy, gx = np.mgrid[gy0:gy0 + 70, gx0:gx0 + 90]
        assert whole and opq.all()
        assert (rgb == ((gy % 4096) << 12 | (gx % 4096))).all()


def test_a_window_on_a_tile_the_build_did_not_make_is_not_counted():
    def read(tier, k, ty, tx):
        return None if tx < 0 else (np.zeros((mc.TILE, mc.TILE), np.uint32),
                                    np.ones((mc.TILE, mc.TILE), bool))
    assert reg.read_window(read, "sec", 2, -10, 0, 20, 20)[2] is False
    assert reg.read_window(read, "sec", 2, 0, 0, 20, 20)[2] is True


# --- the command line -----------------------------------------------------------------

def test_make_charts_needs_airports_or_an_explicit_skip():
    from packtools import cli
    parser = cli.build_parser()
    for argv, msg in ((["make-charts"], "needs --airports"),
                      (["make-charts", "--airports", "a.pack", "--skip-registration"], "contradict")):
        args = parser.parse_args(argv)
        with pytest.raises(SystemExit, match=msg):
            args.func(args)
