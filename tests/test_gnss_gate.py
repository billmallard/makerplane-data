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
