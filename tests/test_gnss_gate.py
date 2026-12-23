# SPDX-License-Identifier: Apache-2.0
"""The publish gate on a gnss pack (RAIM1b, AER-8765): device acceptance
through fix-gateway's reader, the mp-gnss/1 content checks, and the daily
build in run_cyclical.

The packs are built from the recorded NAVCEN copy (tests/fixtures/gnss), so
nothing here touches the network.
"""

import datetime as dt
import json
from pathlib import Path

import pytest

from packtools import gnss, packmeta, report
from packtools.packmeta import PackMeta

FIXTURE = Path(__file__).parent / "fixtures" / "gnss" / "navcen-20261127"
NOW = dt.datetime(2026, 11, 27, 16, 0, tzinfo=dt.timezone.utc)


def _doc():
    return gnss.build(gnss.fixture_getter(FIXTURE), NOW)


def _pack(path: Path, doc=None, *, cycle="261127", effective="2026-11-27",
          expires="2026-12-11") -> Path:
    p = gnss.write(doc if doc is not None else _doc(), path)
    packmeta.embed_json(p, PackMeta(id="gnss-global", kind="gnss", cycle=cycle,
                                    effective=effective, expires=expires,
                                    attribution=gnss.ATTRIBUTION, license=gnss.LICENSE,
                                    license_url=gnss.LICENSE_URL))
    return p


def _checks(rec):
    return {c["id"]: c for c in rec["checks"]}


# --- ACC-001: fix-gateway's reader ----------------------------------------------

_STUB_READER = '''
import json
from types import SimpleNamespace

def load(path):
    doc = json.load(open(path, encoding="utf-8"))
    if doc.get("schema") != "mp-gnss/1":
        raise ValueError("not an mp-gnss/1 document")
    alm = doc["almanac"]
    return SimpleNamespace(entries=alm["satellites"], exclusions=doc["nanu"]["outages"],
                           toa_gps_seconds=alm["week"] * 604800 + alm["toa_s"])
'''


def _stub_fixgw(root: Path, body: str = _STUB_READER) -> Path:
    raim = root / "src" / "fixgw" / "raim"
    raim.mkdir(parents=True)
    (root / "src" / "fixgw" / "__init__.py").write_text("")
    (raim / "__init__.py").write_text("")
    (raim / "pack.py").write_text(body)
    return root / "src"


def test_acc_001_for_gnss_needs_fix_gateway_not_pyefis(tmp_path, monkeypatch):
    monkeypatch.delenv("FIXGW_SRC_DIR", raising=False)
    pyefis = tmp_path / "pyefis-src"
    (pyefis / "pyefis").mkdir(parents=True)
    rec = report.build_report(_pack(tmp_path / "g.pack"), first_edition=True,
                              pyefis_src=pyefis)
    c = _checks(rec)["ACC-001"]
    assert c["status"] == "not-run" and "fix-gateway" in c["note"]
    assert "pyEfis" not in rec["built"]["builder_refs"]
    assert any(b.startswith("ACC-001 is blocking and did not run")
               for b in report.publish_blockers(rec))


def test_acc_001_runs_the_reader_in_fixgw_src_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("FIXGW_SRC_DIR", str(_stub_fixgw(tmp_path / "fixgw")))
    rec = report.build_report(_pack(tmp_path / "g.pack"), first_edition=True)
    c = _checks(rec)["ACC-001"]
    assert c["status"] == "pass", c
    assert [q["ok"] for q in rec["metrics"]["ACC-001"]] == [True, True, True]


def test_acc_001_fails_when_the_reader_refuses_the_pack(tmp_path, monkeypatch):
    refusing = _STUB_READER.replace('if doc.get("schema") != "mp-gnss/1"', "if True")
    monkeypatch.setenv("FIXGW_SRC_DIR", str(_stub_fixgw(tmp_path / "fixgw", refusing)))
    c = _checks(report.build_report(_pack(tmp_path / "g.pack"), first_edition=True))["ACC-001"]
    assert c["status"] == "fail" and c["measured"].startswith("reader did not open the pack")


def test_acc_001_fails_when_the_reader_drops_an_outage(tmp_path, monkeypatch):
    dropping = _STUB_READER.replace('exclusions=doc["nanu"]["outages"]',
                                    'exclusions=doc["nanu"]["outages"][1:]')
    monkeypatch.setenv("FIXGW_SRC_DIR", str(_stub_fixgw(tmp_path / "fixgw", dropping)))
    c = _checks(report.build_report(_pack(tmp_path / "g.pack"), first_edition=True))["ACC-001"]
    assert c["status"] == "fail" and "NANU outage windows read" in c["measured"]


def test_an_older_fix_gateway_reads_as_no_checkout(tmp_path, monkeypatch):
    old = tmp_path / "fixgw" / "src"
    (old / "fixgw").mkdir(parents=True)              # no raim/pack.py
    monkeypatch.setenv("FIXGW_SRC_DIR", str(old))
    assert report.resolve_fixgw_src() is None


def _real_fixgw():
    src = report.resolve_fixgw_src()
    if src is None:
        pytest.skip("no fix-gateway checkout with fixgw/raim/pack.py (set FIXGW_SRC_DIR)")
    pytest.importorskip("numpy")
    return src


def test_acc_001_with_fix_gateway_s_own_reader(tmp_path):
    # Runs only beside a real fix-gateway checkout (FIXGW_SRC_DIR); the
    # cyclical workflow has one, the unit-test job does not.
    _real_fixgw()
    rec = report.build_report(_pack(tmp_path / "good.pack"), first_edition=True)
    assert _checks(rec)["ACC-001"]["status"] == "pass"
    # A satellite without af1: the reader refuses the whole pack.
    doc = _doc()
    del doc["almanac"]["satellites"][3]["af1"]
    c = _checks(report.build_report(_pack(tmp_path / "bad.pack", doc),
                                    first_edition=True))["ACC-001"]
    assert c["status"] == "fail" and "af1" in c["measured"]


# --- GNSS-001: the document as published ------------------------------------------

def _content(tmp_path, mutate=None, **meta):
    doc = _doc()
    if mutate:
        mutate(doc)
    rec = report.build_report(_pack(tmp_path / "g.pack", doc, **meta), first_edition=True,
                              probe=False)
    return _checks(rec)["GNSS-001"]


def test_gnss_001_passes_the_recorded_navcen_build(tmp_path):
    c = _content(tmp_path)
    assert c["status"] == "pass" and c["blocking"]
    assert c["measured"].startswith("32 satellites, almanac TOA 2026-11-29T17:04:00Z")


def _drop_to(n):
    def f(doc):
        doc["almanac"]["satellites"] = doc["almanac"]["satellites"][:n]
    return f


def _sat(i, key, value):
    def f(doc):
        doc["almanac"]["satellites"][i][key] = value
    return f


def _dup_prn(doc):
    doc["almanac"]["satellites"][1]["prn"] = doc["almanac"]["satellites"][0]["prn"]


def _week_slip(doc):
    doc["almanac"]["week"] -= 1024            # a mod-1024 week resolved one epoch early
    doc["almanac"]["toa_gps"] = "2007-04-15T17:04:00Z"


def _mod1024(doc):
    doc["almanac"]["week_mod1024"] = 398


def _toa_gps(doc):
    doc["almanac"]["toa_gps"] = "2026-11-22T17:04:00Z"


def _stale(doc):
    doc["almanac"]["week"] -= 3
    doc["almanac"]["toa_gps"] = "2026-11-08T17:04:00Z"


def _outage(key, value):
    def f(doc):
        doc["nanu"]["outages"][0][key] = value
    return f


def _no_sha(doc):
    doc["nanu"]["sources"][0]["sha256"] = ""


def _latest(doc):
    doc["nanu"]["latest"] = doc["nanu"]["considered"][0]


@pytest.mark.parametrize("mutate,meta,needle", [
    (_drop_to(23), {}, "23 satellites, below the floor of 24"),
    (_sat(0, "sqrt_a", 6000.0), {}, "sqrt_a = 6000.0 outside"),
    (_sat(2, "af1", None), {}, "af1 is None"),
    (_sat(4, "toa_s", 0.0), {}, "toa_s differs from the almanac's"),
    (_dup_prn, {}, "a PRN appears twice"),
    (_week_slip, {}, "7166.0 days before generation"),
    (_mod1024, {}, "week_mod1024 398 is not week 2447 mod 1024"),
    (_toa_gps, {}, "is not week 2447"),
    (_stale, {}, "days before generation"),
    (_outage("stop", "2026-01-01T00:00:00Z"), {}, "stop is before start"),
    (_outage("type", "FCSTCANC"), {}, "sets no window"),
    (_outage("prn", 0), {}, "prn 0"),
    (_outage("nanu", 1999001), {}, "was not considered"),
    (_no_sha, {}, "is not a NAVCEN URL with a 64-hex sha256"),
    (_latest, {}, "is not the highest NANU considered"),
    (None, {"expires": "2026-12-04"}, "expires 2026-12-04 is not 14 days after 2026-11-27"),
    (None, {"cycle": "261128"}, "cycle 261128 is not the effective date"),
    (None, {"cycle": "261128", "effective": "2026-11-28", "expires": "2026-12-12"},
     "is not on the effective date 2026-11-28"),
])
def test_gnss_001_refuses_a_planted_defect(tmp_path, mutate, meta, needle):
    c = _content(tmp_path, mutate, **meta)
    assert c["status"] == "fail" and needle in c["measured"], c["measured"]


def test_gnss_001_refuses_another_schema(tmp_path):
    def f(doc):
        doc["schema"] = "mp-gnss/2"
    assert "not mp-gnss/1" in _content(tmp_path, f)["measured"]


# --- GNSS-002: never older than the previous edition -------------------------------

def _newer(tmp_path, previous=None, first_edition=False):
    rec = report.build_report(_pack(tmp_path / "g.pack"), previous=previous,
                              first_edition=first_edition, probe=False)
    return rec, _checks(rec)["GNSS-002"]


def _prev(toa="2026-11-29T17:04:00Z", latest=2026105):
    return {"pack": {"cycle": "261126", "sha256": "0" * 64},
            "metrics": {"GNSS-002": {"toa_gps": toa, "nanu_latest": latest, "satellites": 32}}}


def test_gnss_002_first_edition_is_exempt(tmp_path):
    rec, c = _newer(tmp_path, first_edition=True)
    assert c["status"] == "not-run" and c["exempt"]
    assert not any(b.startswith("GNSS-002") for b in report.publish_blockers(rec))


def test_gnss_002_no_previous_blocks(tmp_path):
    rec, c = _newer(tmp_path)
    assert c["status"] == "not-run" and "exempt" not in c
    assert any(b.startswith("GNSS-002") for b in report.publish_blockers(rec))


@pytest.mark.parametrize("prev,ok", [
    (_prev(), True),                                    # a rebuild of the same files
    (_prev(toa="2026-11-22T17:04:00Z", latest=2026101), True),
    (_prev(toa="2026-12-06T17:04:00Z"), False),         # the previous almanac is newer
    (_prev(latest=2026106), False),                     # the previous saw a newer NANU
])
def test_gnss_002_refuses_a_pack_older_than_the_previous(tmp_path, prev, ok):
    _rec, c = _newer(tmp_path, previous=prev)
    assert c["status"] == ("pass" if ok else "fail"), c


def test_gnss_002_previous_pack_reported_on_carries_the_metric(tmp_path):
    prev = report.previous_from(_pack(tmp_path / "prev.pack"))
    assert prev["metrics"]["GNSS-002"]["nanu_latest"] == 2026105
    (tmp_path / "next").mkdir()
    rec = report.build_report(_pack(tmp_path / "next" / "g.pack"), previous=prev, probe=False)
    assert _checks(rec)["GNSS-002"]["status"] == "pass"
