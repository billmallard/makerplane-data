# SPDX-License-Identifier: Apache-2.0
"""The VFR chart crop table and its per-edition check (SECT3).

No network and no rasterio: the two editions' raster metadata were read
once from the FAA GeoTIFFs into tests/fixtures/vfr_rasters/ (size,
transform and Lambert parameters only), and the projection is checked
against values GDAL computed for the same points.
"""

import dataclasses
import json
from pathlib import Path

import pytest
import yaml

from packtools import vfr_crops
from packtools.vfr_crops import Lcc, RasterInfo

FIXTURES = Path(__file__).parent / "fixtures" / "vfr_rasters"
EDITIONS = ("2026-10-29", "2026-12-24")


def _edition(date):
    doc = json.loads((FIXTURES / f"{date}.json").read_text())
    return {name: None if r is None else RasterInfo(r["width"], r["height"],
                                                    tuple(r["transform"]), Lcc(**r["lcc"]))
            for name, r in doc["rasters"].items()}


@pytest.fixture(scope="module")
def table():
    return vfr_crops.load()


# --- the projection --------------------------------------------------------

# (file, lat, lon) -> (x, y, col, row) from GDAL 3.12 via rasterio
# (rasterio.warp.transform from EPSG:4269, then the inverse geotransform).
GDAL = [
    ("Denver SEC.tif", 40.05, -111.0,
     -299025.3850451041, 288499.4783515396, 1925.0334838841727, 71.58111492821263),
    ("Denver SEC.tif", 35.583333333333336, -103.95,
     321347.37346947653, -206625.99979951273, 16579.046641137473, 11767.037535499498),
    ("Hawaiian Islands SEC.tif", 21.866666666666667, -160.91666666666666,
     -353017.745702342, 99882.94336021101, 1897.6213234120842, 5536.900740381039),
    ("Point Barrow SEC.tif", 72.16666666666667, -157.0,
     -273255.76578273973, 240989.28304272925, 2138.989051060221, 46.536756714905096),
]


@pytest.mark.parametrize("file,lat,lon,x,y,col,row", GDAL)
def test_lambert_matches_gdal(file, lat, lon, x, y, col, row):
    r = _edition("2026-12-24")[file]
    px, py = r.lcc.forward(lat, lon)
    assert px == pytest.approx(x, abs=1e-3)
    assert py == pytest.approx(y, abs=1e-3)
    c, w = r.latlon_to_pixel(lat, lon)
    assert c == pytest.approx(col, abs=1e-4)
    assert w == pytest.approx(row, abs=1e-4)


# --- the table --------------------------------------------------------------

def test_lambert_inverse_round_trips(table):
    """pixel -> lat/lon -> pixel, on every sheet: the inverse make_charts uses
    to find a TAC crop's footprint."""
    for crop in table.crops.values():
        r = crop.raster
        for col, row in [(0, 0), (r.width, r.height), (r.width / 3, r.height / 2)]:
            c, rr = r.latlon_to_pixel(*r.pixel_to_latlon(col, row))
            assert abs(c - col) < 1e-6 and abs(rr - row) < 1e-6, crop.file


def test_table_covers_every_sheet_once(table):
    """52 Sectionals (53 FAA zips less the Western Aleutian pair), the 34 TAC
    sheets, and a reason for every other GeoTIFF the FAA ships."""
    assert len(table.of("sectional")) == 52
    assert len(table.of("tac")) == 34
    for date in EDITIONS:
        files = set(_edition(date))
        assert files == set(table.crops) | set(table.excluded)


def test_exclusions_are_the_ones_the_brief_names(table):
    ex = table.excluded
    assert sum(f.endswith(" FLY.tif") for f in ex) == 21
    for f in ("Honolulu Inset SEC.tif", "Mariana Islands Inset SEC.tif",
              "Samoan Islands Inset SEC.tif", "Western Aleutian Islands East SEC.tif",
              "Western Aleutian Islands West SEC.tif"):
        assert f in ex
    assert all(e.reason for e in ex.values())
    # the two GeoTIFFs with no georeferencing cannot be cropped at all
    for date in EDITIONS:
        for f, r in _edition(date).items():
            if r is None:
                assert f in ex


def _inside(quad, p, slack=0.01):
    """``p`` inside a clockwise (on the page) convex quad, within ``slack`` px."""
    for (x0, y0), (x1, y1) in zip(quad, quad[1:] + quad[:1]):
        ex, ey = x1 - x0, y1 - y0
        if (ex * (p[1] - y0) - ey * (p[0] - x0)) / (ex * ex + ey * ey) ** 0.5 < -slack:
            return False
    return True


def test_sectional_crops_only_move_inward_from_the_published_corners(table):
    """A crop starts at the IAC 2 corners and only ever moves inward
    (docs/vfr_crops.md): every crop corner lies inside the IAC 2 quad, and a
    side that found no printed neatline sits exactly 3 px inside the IAC 2
    line, as its ``edges`` entry says."""
    doc = yaml.safe_load(vfr_crops.DATA.read_text())["sectional"]
    sides = {"n": (0, 1), "e": (1, 2), "s": (2, 3), "w": (3, 0)}
    defaults = 0
    for c in table.of("sectional"):
        r = c.raster
        iac = [r.latlon_to_pixel(doc[c.name]["iac2"][k]["lat"], doc[c.name]["iac2"][k]["lon"])
               for k in vfr_crops.CORNERS]
        quad = c.pixel_quad(r)
        for k, p in zip(vfr_crops.CORNERS, quad):
            assert _inside(iac, p), (c.name, k)
        for s, (i, j) in sides.items():
            if doc[c.name]["edges"][s] != "3 px inside the IAC 2 line":
                continue
            defaults += 1
            (x0, y0), (x1, y1) = quad[i], quad[j]
            ex, ey = x1 - x0, y1 - y0
            for px, py in (iac[i], iac[j]):
                dist = (ey * (px - x0) - ex * (py - y0)) / (ex * ex + ey * ey) ** 0.5
                assert dist == pytest.approx(3.0, abs=0.01), (c.name, s)
    assert defaults > 100      # the rule is exercised, not vacuous


@pytest.mark.parametrize("date", EDITIONS)
def test_both_reviewed_editions_pass(table, date):
    assert vfr_crops.check_edition(table, _edition(date)) == []


# --- the check fails what it should -----------------------------------------

def _denver_sec(table):
    return table.crops["Denver SEC.tif"]


def test_shrunk_raster_fails(table):
    crop = _denver_sec(table)
    r = dataclasses.replace(crop.raster, width=crop.raster.width - 300)
    problems = vfr_crops.check_sheet(crop, r)
    assert any("not the" in p for p in problems)          # not the reviewed raster
    assert any("outside the" in p for p in problems)      # and the crop spills off it


def test_moved_georeferencing_fails_even_when_inside(table):
    """A 5-pixel re-registration keeps the crop inside the raster but makes
    the review stale; the check must not pass it silently."""
    crop = _denver_sec(table)
    t = list(crop.raster.transform)
    t[0] += 5 * t[1]
    problems = vfr_crops.check_sheet(crop, dataclasses.replace(crop.raster, transform=tuple(t)))
    assert problems and all("outside" not in p for p in problems)


def test_tac_quad_outside_raster_fails(table):
    crop = table.crops["Denver TAC.tif"]
    r = dataclasses.replace(crop.raster, height=int(crop.corners["sw"][1]) - 10)
    assert any("sw corner" in p for p in vfr_crops.check_sheet(crop, r))


def test_new_and_missing_sheets_fail(table):
    rasters = _edition("2026-12-24")
    rasters["Springfield TAC.tif"] = rasters["Denver TAC.tif"]
    del rasters["Denver SEC.tif"]
    problems = vfr_crops.check_edition(table, rasters)
    assert any(p.startswith("Springfield TAC.tif: new in this edition") for p in problems)
    assert any(p.startswith("Denver SEC.tif: in the crop table but not") for p in problems)


def test_lost_georeferencing_fails(table):
    rasters = _edition("2026-12-24")
    rasters["Denver TAC.tif"] = None
    assert vfr_crops.check_edition(table, rasters) == [
        "Denver TAC.tif: has no georeferencing in this edition"]


# --- masks (SECT3b) ----------------------------------------------------------

def test_masks_cover_the_insets_the_review_found(table):
    """Every sheet docs/vfr_crops.md names as carrying an inset, a legend
    panel or a tint box inside its neatline has masks."""
    masked = {(c.product, c.name) for c in table.crops.values() if c.masks}
    sectionals = {"Bethel", "Dutch Harbor", "Jacksonville", "Juneau", "Ketchikan", "Kodiak",
                  "Los Angeles", "New Orleans", "Nome", "San Francisco", "Seward", "Washington"}
    tacs = {"Atlanta", "Baltimore-Washington", "Boston", "Charlotte", "Cincinnati", "Cleveland",
            "Colorado Springs", "Dallas-Ft Worth", "Denver", "Kansas City", "Las Vegas",
            "Los Angeles", "Memphis", "Miami", "New Orleans", "Orlando", "Philadelphia",
            "Phoenix", "Pittsburgh", "Portland", "Puerto Rico-VI", "St Louis", "Tampa"}
    assert masked == {("sectional", n) for n in sectionals} | {("tac", n) for n in tacs}
    assert sum(len(c.masks) for c in table.crops.values()) == 49


def _with_mask(crop, col0, row0, col1, row1, name="test"):
    return dataclasses.replace(crop, masks=crop.masks + (
        vfr_crops.Mask(name, col0, row0, col1, row1),))


def test_a_mask_outside_its_crop_fails_the_edition(table):
    """Denver TAC's crop starts at column 1548; a mask in the collar west of
    it points at the wrong pixels."""
    crop = table.crops["Denver TAC.tif"]
    bad = dataclasses.replace(table, crops={**table.crops,
                                            crop.file: _with_mask(crop, 200, 3000, 900, 3500)})
    problems = vfr_crops.check_edition(bad, _edition("2026-12-24"))
    assert problems == ["Denver TAC.tif: mask 'test' [200, 3000, 900, 3500] falls outside its crop"]


def test_a_mask_outside_its_raster_fails(table):
    crop = table.crops["Denver TAC.tif"]
    r = crop.raster
    problems = vfr_crops.check_sheet(_with_mask(crop, 5000, 4000, r.width + 10, 4200), r)
    assert any("outside the" in p and "mask 'test'" in p for p in problems)


def test_a_mask_side_the_crop_line_crosses_fails(table):
    """Los Angeles' west crop side slants by about 390 px over the sheet. Its
    legend-column mask runs past that line; pulled in to where the line
    crosses the mask's west side, the strip between them shows the legend."""
    crop = table.crops["Los Angeles SEC.tif"]
    legend = next(m for m in crop.masks if m.name == "legend column")
    nw, _, _, sw = crop.pixel_quad(crop.raster)
    mid = (legend.row0 + legend.row1) / 2
    x = round(sw[0] + (mid - sw[1]) * (nw[0] - sw[0]) / (nw[1] - sw[1]))
    moved = dataclasses.replace(crop, masks=tuple(
        dataclasses.replace(m, col0=x) if m is legend else m for m in crop.masks))
    problems = vfr_crops.check_sheet(moved, crop.raster)
    assert len(problems) == 1 and "crosses the mask's west side" in problems[0]
    assert vfr_crops.check_sheet(crop, crop.raster) == []


def test_load_refuses_a_mask_outside_its_crop(tmp_path):
    doc = _doc()
    doc["tac"]["Denver"]["masks"].append(
        {"name": "stray", "col0": 200, "row0": 3000, "col1": 900, "row1": 3500})
    with pytest.raises(ValueError, match="falls outside its crop"):
        vfr_crops.load(_write(tmp_path, doc))


@pytest.mark.parametrize("change,match", [
    ({"col1": 1}, "col0 < col1"),
    ({"row0": 2729.5}, "whole pixels"),
    ({"name": "  "}, "name is empty"),
])
def test_load_refuses_a_malformed_mask(tmp_path, change, match):
    doc = _doc()
    doc["tac"]["Denver"]["masks"][0].update(change)
    with pytest.raises(ValueError, match=match):
        vfr_crops.load(_write(tmp_path, doc))


def test_load_refuses_a_mask_named_twice(tmp_path):
    doc = _doc()
    masks = doc["tac"]["Miami"]["masks"]
    masks[1]["name"] = masks[0]["name"]
    with pytest.raises(ValueError, match="listed twice"):
        vfr_crops.load(_write(tmp_path, doc))


# --- loading refuses a bad table --------------------------------------------

def _write(tmp_path, doc):
    p = tmp_path / "crops.yaml"
    p.write_text(yaml.safe_dump(doc))
    return p


def _doc():
    return yaml.safe_load(vfr_crops.DATA.read_text())


def test_load_refuses_crossed_corners(tmp_path):
    doc = _doc()
    q = doc["tac"]["Denver"]["corners"]
    q["ne"], q["nw"] = q["nw"], q["ne"]
    with pytest.raises(ValueError, match="convex quad"):
        vfr_crops.load(_write(tmp_path, doc))


def test_load_refuses_a_missing_corner(tmp_path):
    doc = _doc()
    del doc["sectional"]["Denver"]["corners"]["se"]
    with pytest.raises(ValueError, match="exactly nw, ne, se, sw"):
        vfr_crops.load(_write(tmp_path, doc))


def test_load_refuses_an_exclusion_without_a_reason(tmp_path):
    doc = _doc()
    doc["excluded"][0]["reason"] = " "
    with pytest.raises(ValueError, match="reason is empty"):
        vfr_crops.load(_write(tmp_path, doc))


def test_load_refuses_a_sheet_listed_twice(tmp_path):
    doc = _doc()
    doc["excluded"].append({"file": "Denver SEC.tif", "zip": "Denver", "reason": "dup"})
    with pytest.raises(ValueError, match="listed twice"):
        vfr_crops.load(_write(tmp_path, doc))


# --- packtool vfr-crops ------------------------------------------------------

def test_cli_passes_a_good_edition_and_fails_a_bad_one(monkeypatch, capsys):
    from packtools import cli
    rasters = _edition("2026-12-24")
    monkeypatch.setattr(vfr_crops, "scan_edition", lambda root: dict(rasters))
    assert cli.main(["vfr-crops", "ed1224"]) == 0
    out = capsys.readouterr().out
    assert "49 masks" in out and "OK: every crop lies inside" in out
    del rasters["Denver SEC.tif"]
    assert cli.main(["vfr-crops", "ed1224"]) == 1
    assert "Denver SEC.tif: in the crop table but not in this edition" in capsys.readouterr().out
