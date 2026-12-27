# SPDX-License-Identifier: Apache-2.0
"""SECT6: the ``charts`` kind's report checks and its device probe.

The packs are the synthetic Sectional of tests/test_chart_registration.py
(magenta discs where an airports pack puts them), built by the real
``make_charts.run``. CHT-001 re-measures the built pack, as ``packtool
report`` and the publish gate do; CHT-002 holds the pack to its own index.
"""

import zipfile

import pytest

from packtools import device_probe, make_charts as mc, packmeta, report, vfr_crops
from tests.test_chart_registration import SITES, build, crop_of, draw_discs, raster

@pytest.fixture(autouse=True)
def small_tiles(monkeypatch):
    monkeypatch.setattr(mc, "TILE", 128)


@pytest.fixture
def built_pack(tmp_path, monkeypatch):
    """A built charts pack and the airports pack it was registered against.
    ``vfr_crops.load`` answers with the synthetic crop, as the build used."""
    crop = crop_of(raster(), "sectional")
    monkeypatch.setattr(vfr_crops, "load",
                        lambda *a, **k: vfr_crops.CropTable(reviewed_editions=["2026-10-29"],
                                                            crops={crop.file: crop}))
    result = build(tmp_path, draw_discs(SITES))
    return result, tmp_path / "apt.sqlite"


def _west(result):
    """The synthetic chart is centred on 105 W: us-west holds all its
    airports, us-central only a strip of it with none to judge."""
    return next(p for p in result.packs if p.region == "us-west")


def _check(rec, cid):
    return next(c for c in rec["checks"] if c["id"] == cid)


# --- the record --------------------------------------------------------------------

def test_charts_is_a_gated_installable_kind():
    rec = packmeta.kind_record("charts")
    assert rec.installable and not rec.ungated
    assert "charts" not in report.UNGATED
    blocking = {c.id for c in report.catalogue("charts") if c.blocking}
    assert {"PACK-001", "ACC-001", "CHT-001", "CHT-002"} <= blocking
    assert "charts" in report._PROBE_KINDS and "charts" in device_probe.PROBES


# --- CHT-001 and CHT-002 ---------------------------------------------------------------

def test_cht_checks_pass_on_a_built_pack(built_pack):
    result, airports = built_pack
    rec = report.build_report(_west(result).path, probe=False, airports=airports)
    c1, c2 = _check(rec, "CHT-001"), _check(rec, "CHT-002")
    assert c1["status"] == "pass", c1
    assert "1 of 1 chart(s) judged" in c1["measured"]
    assert rec["metrics"]["CHT-001"]["charts"]["Test SEC.tif"]["found"] == len(SITES)
    assert c2["status"] == "pass", c2


def test_cht_001_does_not_run_without_airports_and_that_blocks(built_pack):
    result, _ = built_pack
    rec = report.build_report(_west(result).path, probe=False)
    assert _check(rec, "CHT-001")["status"] == "not-run"
    assert any(b.startswith("CHT-001 is blocking and did not run")
               for b in report.publish_blockers(rec))


def test_cht_001_fails_a_pack_drawn_away_from_nasr(built_pack, tmp_path, monkeypatch):
    """The pack the build wrote, re-measured against airports moved 12 source
    px (2.4 km) east: what a pack drawn in the wrong place looks like."""
    from tests.test_chart_registration import write_airports
    result, _ = built_pack
    moved = tmp_path / "moved.sqlite"
    write_airports(moved, raster(), [(c + 12, r) for c, r in SITES])
    rec = report.build_report(_west(result).path, probe=False, airports=moved)
    assert _check(rec, "CHT-001")["status"] == "fail"
    assert any(b.startswith("CHT-001 failed") for b in report.publish_blockers(rec))


def test_cht_001_fails_a_pack_with_no_chart_to_judge(built_pack):
    """A region pack that only clips a chart has too few airports to judge
    it. With no chart judged there is no registration evidence at all, so
    the check fails rather than passing on nothing."""
    result, airports = built_pack
    central = next(p for p in result.packs if p.region == "us-central")
    c1 = _check(report.build_report(central.path, probe=False, airports=airports), "CHT-001")
    assert c1["status"] == "fail" and "no chart has enough measurable airports" in c1["measured"]


def test_cht_002_fails_a_pack_missing_a_tile_its_index_counts(built_pack, tmp_path):
    result, airports = built_pack
    src = _west(result).path
    cut = tmp_path / src.name
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(cut, "w") as zout:
        dropped = None
        for info in zin.infolist():
            if dropped is None and info.filename.startswith("sec/k2/"):
                dropped = info.filename
                continue
            zout.writestr(info, zin.read(info))
    rec = report.build_report(cut, probe=False, airports=airports)
    c2 = _check(rec, "CHT-002")
    assert c2["status"] == "fail" and "sec/k2" in c2["measured"], c2


# --- the device probe ------------------------------------------------------------------

def test_the_probe_reads_tile_coordinates_back_from_member_names():
    """``_chart_tile_key`` inverts pyEfis's ``chart_tiles.member_name``
    (copied here: ``ty`` and ``tx`` count tiles from the equator and the
    meridian, the cell is the 1-degree cell they nest in)."""
    def member_name(tier, k, ty, tx):
        n = 1 << k
        lat, lon = ty // n, tx // n
        cell = f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}"
        return f"{tier}/k{k}/{cell}/{ty % n}_{tx % n}.png"
    for key in [("sec", 2, 157, -419), ("tac", 3, 318, -838), ("sec", 0, 64, -150),
                ("sec", 1, 79, -209)]:
        assert device_probe._chart_tile_key(member_name(*key)) == key
    assert device_probe._chart_tile_key("charts_index.json") is None
    assert device_probe._chart_tile_key("pack_meta.json") is None
