# SPDX-License-Identifier: Apache-2.0
"""The plates publish gate (PLATEPUB1, AER-9383): PLT-001, PLT-002,
ROW-001's declared-empty plate_georef, and the device probe's approaches."""

import datetime as dt
import hashlib
import sqlite3

import pytest

from packtools import device_probe, make_plates, report
from packtools.cycles import Cycle
from packtools.dtpp import PlateRecord
from packtools.regions import load_regions

_CYCLE = Cycle(cycle="2613", effective=dt.date(2026, 12, 24), expires=dt.date(2027, 1, 21))


def _rec(icao, pdf, code="IAP", name="RNAV (GPS) RWY 09"):
    return PlateRecord(state="TN", state_name="TENNESSEE", city="BRISTOL", volume="SE-2",
                       apt_ident=icao[1:], icao_ident=icao, military=False, chart_seq="1",
                       chart_code=code, chart_name=name, pdf_name=pdf, procuid=None,
                       faanfd18=None, civil=None, amdt_num=None, amdt_date=None)


def _pack(tmp_path, n=40, cycle=_CYCLE):
    """A us-east plates pack of ``n`` chart records, one PDF each, built by
    the real builder with no georeferencing pass, as plates.yml builds."""
    pdfs = tmp_path / f"pdfs-{n}"
    pdfs.mkdir(exist_ok=True)
    records = []
    for i in range(n):
        name = f"P{i:04d}.PDF"
        (pdfs / name).write_bytes(f"%PDF-1.4 plate {i}".encode())
        records.append(_rec(f"K{i:03d}", name))
    packs = make_plates.make_plate_packs(
        records=records, region_map={r.icao_ident: ["us-east"] for r in records},
        pdf_dir=pdfs, out_dir=tmp_path / f"out-{n}", cycle=cycle,
        url_base="https://navdata.test/packs", log=lambda *a: None)
    return packs[0]


def _check(rec, cid):
    return next(c for c in rec["checks"] if c["id"] == cid)


# --- the kind is gated -------------------------------------------------------

def test_plates_is_gated_with_its_own_checks():
    assert "plates" not in report.UNGATED
    checks = {c.id: c for c in report.catalogue("plates")}
    assert checks["PLT-001"].blocking and checks["PLT-002"].blocking
    assert checks["ACC-001"].blocking
    assert checks["PLT-002"].exempt == (report.FIRST_EDITION,)
    assert "plates" in device_probe.PROBES


def test_a_published_build_passes_the_plates_catalogue(tmp_path):
    """No georeferencing pass: plate_georef ships empty, declared so, and
    ROW-001 passes."""
    p = _pack(tmp_path)
    rec = report.build_report(p.path, probe=False, first_edition=True)
    assert _check(rec, "PLT-001")["status"] == "pass"
    assert _check(rec, "ROW-001")["status"] == "pass"
    assert _check(rec, "PLT-002")["status"] == "not-run"
    assert _check(rec, "PLT-002")["not_run_reason"] == "first-edition"


# --- PLT-001 -----------------------------------------------------------------

def _edit(path, sql, *args):
    con = sqlite3.connect(str(path))
    con.execute(sql, args)
    con.commit()
    con.close()


@pytest.mark.parametrize("sql, args, says", [
    ("UPDATE plate_files SET data = ? WHERE pdf_name = 'P0003.PDF'", (b"%PDF-1.4 plate 9",),
     "sha256 differs"),
    ("UPDATE plate_files SET data = ? WHERE pdf_name = 'P0003.PDF'", (b"%PDF",), "B stored"),
    ("DELETE FROM plate_files WHERE pdf_name = 'P0003.PDF'", (), "not stored: P0003.PDF"),
    ("DELETE FROM plates WHERE pdf_name = 'P0003.PDF'", (), "no record names: P0003.PDF"),
])
def test_plt001_fails_a_pack_whose_pdfs_do_not_match_their_rows(tmp_path, sql, args, says):
    p = _pack(tmp_path)
    _edit(p.path, sql, *args)
    c = _check(report.build_report(p.path, probe=False, first_edition=True), "PLT-001")
    assert c["status"] == "fail" and says in c["measured"]


def test_plt001_fails_a_stored_file_that_is_not_a_pdf(tmp_path):
    p = _pack(tmp_path)
    html = b"<html>404 Not Found</html>"
    _edit(p.path, "UPDATE plate_files SET data = ?, sha256 = ?, bytes = ? "
                  "WHERE pdf_name = 'P0001.PDF'", html, hashlib.sha256(html).hexdigest(), len(html))
    c = _check(report.build_report(p.path, probe=False, first_edition=True), "PLT-001")
    assert c["status"] == "fail" and "P0001.PDF: not a PDF" in c["measured"]


# --- PLT-002 -----------------------------------------------------------------

def test_plt002_against_the_previous_edition(tmp_path):
    prev = report.build_report(_pack(tmp_path, n=40).path, probe=False, first_edition=True)
    same = report.build_report(_pack(tmp_path, n=39).path, probe=False, previous=prev)
    assert _check(same, "PLT-002")["status"] == "pass"          # 2.5%
    lost = report.build_report(_pack(tmp_path, n=30).path, probe=False, previous=prev)
    c = _check(lost, "PLT-002")
    assert c["status"] == "fail" and "40 -> 30" in c["measured"]
    grew = report.build_report(_pack(tmp_path, n=50).path, probe=False, previous=prev)
    assert _check(grew, "PLT-002")["status"] == "fail"


def test_plt002_with_no_previous_record_blocks(tmp_path):
    rec = report.build_report(_pack(tmp_path).path, probe=False)
    assert _check(rec, "PLT-002")["not_run_reason"] == "no-previous"
    assert any("PLT-002" in b for b in report.publish_blockers(rec))


# --- the device probe's approaches -------------------------------------------

#: Each probe airport's ARP, from the FAA's airport data (AirNav).
_ARP = {"KTRI": (36.4752, -82.4074), "KATL": (33.6367, -84.4281),
        "KDFW": (32.8968, -97.0380), "KMSP": (44.8820, -93.2218),
        "KMCI": (39.2976, -94.7139), "KSEA": (47.4490, -122.3093),
        "KDEN": (39.8617, -104.6731), "PANC": (61.1744, -149.9964),
        "PAFA": (64.8151, -147.8561)}


def test_every_plates_region_has_probe_approaches_inside_it():
    regions = load_regions()
    assert set(device_probe.PLATE_APPROACHES) == set(make_plates._PLATE_REGIONS)
    for region, approaches in device_probe.PLATE_APPROACHES.items():
        assert len(approaches) >= 2
        for airport, _ident, _chart in approaches:
            assert regions[region].contains(*_ARP[airport]), (region, airport)
    # The bench's approach (the item's definition of done).
    assert ("KTRI", "R09", "RNAV (GPS) RWY 09") in device_probe.PLATE_APPROACHES["us-east"]


def test_plt001_fails_a_stored_pdf_with_no_name(tmp_path):
    """QA, AER-9433: pdf_name is a TEXT PRIMARY KEY, which SQLite lets be
    NULL, and `x NOT IN (subquery holding a NULL)` is never true. A record
    whose PDF was replaced by a NULL-named file passed PLT-001."""
    p = _pack(tmp_path)
    _edit(p.path, "DELETE FROM plate_files WHERE pdf_name = 'P0003.PDF'")
    data = b"%PDF-1.4 plate 3"
    _edit(p.path, "INSERT INTO plate_files (pdf_name, sha256, bytes, data) VALUES (NULL, ?, ?, ?)",
          hashlib.sha256(data).hexdigest(), len(data), data)
    c = _check(report.build_report(p.path, probe=False, first_edition=True), "PLT-001")
    assert c["status"] == "fail"
    assert "not stored: P0003.PDF" in c["measured"] and "with no name" in c["measured"]
