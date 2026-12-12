# SPDX-License-Identifier: Apache-2.0
"""The magmodel pack (MAGVAR2a, AER-7892): NCEI's WMM coefficient zip to an
``mp-magmodel/1`` document, packed, signed and installed like gnss.

The fixture is NCEI's WMM2025COF.zip as downloaded (tests/fixtures/magmodel/
README.md). Each refusal test breaks one thing in a copy of it; the good zip
passes the same build, so every refusal has a baseline that does not refuse.
"""

import datetime as dt
import hashlib
import importlib
import io
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from packtools import magmodel, packmeta, signing
from packtools.cli import main as packtool
from packtools.manifest import Manifest, PackEntry
from packtools.packmeta import PackMeta
from packtools.upload import LocalStore
from pyefis_data.config import Config
from pyefis_data.core import LocalDirRemote, Updater

FIXTURE = Path(__file__).parent / "fixtures" / "magmodel" / "WMM2025COF.zip"
FIXTURE_SHA256 = "2e76569370d081f2cd7919490218bd094ca9afde347b198eff5621e0af460d03"
RETRIEVED = "2026-12-12T00:00:00Z"
COF = "WMM2025COF/WMM2025.COF"
LEGACY_COF = "WMM2025COF/WMM.COF"
TEST_VALUES = "WMM2025COF/WMM2025_TestValues.txt"


def _build(data=None):
    return magmodel.build(FIXTURE.read_bytes() if data is None else data,
                          url=magmodel.COF_ZIP_URL, retrieved=RETRIEVED)


def _members():
    with zipfile.ZipFile(FIXTURE) as z:
        return {i.filename: z.read(i.filename) for i in z.infolist()}


def _zip(members: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def _edit_cof(fn, *, both=True) -> bytes:
    """The fixture with its .COF text passed through ``fn`` (in WMM.COF too,
    unless ``both`` is False)."""
    m = _members()
    new = fn(m[COF].decode("ascii")).encode("ascii")
    m[COF] = new
    if both:
        m[LEGACY_COF] = new
    return _zip(m)


# --- the good build -----------------------------------------------------------

def test_fixture_is_the_recorded_download():
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == FIXTURE_SHA256


def test_build_from_the_wmm2025_zip():
    doc = _build()
    assert doc["schema"] == "mp-magmodel/1" and doc["model"] == "WMM"
    assert (doc["version"], doc["epoch"], doc["valid_until"]) == ("WMM2025", 2025.0, 2030.0)
    cof = _members()[COF].decode("ascii")
    assert doc["cof"] == cof                                   # verbatim
    assert doc["cof"].startswith("    2025.0            WMM-2025     11/13/2024\n")
    assert doc["cof_sha256"] == hashlib.sha256(cof.encode("utf-8")).hexdigest()
    assert doc["sources"] == [{"url": magmodel.COF_ZIP_URL, "sha256": FIXTURE_SHA256,
                               "retrieved": RETRIEVED}]
    assert doc["license"] == "LicenseRef-US-Government-Work"


def test_checks_are_every_ncei_test_value_row():
    doc = _build()
    assert len(doc["checks"]) == 100
    # The first data row of WMM2025_TestValues.txt, fields 1-5, read by eye.
    assert doc["checks"][0] == {"year": 2025.0, "alt_km": 28.0, "lat": 89.0, "lon": -121.0,
                                "decl": -99.77}
    assert sorted({c["year"] for c in doc["checks"]}) == [2025.0 + y / 2 for y in range(10)]


def test_the_synthesis_reproduces_every_ncei_test_value():
    doc = _build()
    worst = magmodel.verify_checks(magmodel.Model(doc["cof"]), doc["checks"])
    # NCEI prints declination to 0.01 deg, so rounding alone is up to 0.005.
    assert worst <= 0.005


def test_build_is_deterministic():
    assert magmodel.dumps(_build()) == magmodel.dumps(_build())


def test_currency_is_the_models_life():
    assert magmodel.currency(_build()) == ("WMM2025", "2025-01-01", "2030-01-01")


def test_version_names():
    assert magmodel.version_of("WMM-2025") == "WMM2025"
    assert magmodel.version_of("WMM2025v2") == "WMM2025v2"
    for bad in ("WMMHR-2025", "EMM2017", "IGRF14", "WMM25"):
        with pytest.raises(magmodel.MagmodelError):
            magmodel.version_of(bad)


# --- refusals: one thing broken at a time ---------------------------------------

def test_header_name_disagreeing_with_the_file_names_refuses():
    data = _edit_cof(lambda t: t.replace("WMM-2025", "WMM-2030", 1))
    with pytest.raises(magmodel.MagmodelError, match="header names WMM-2030"):
        _build(data)


def test_header_epoch_disagreeing_with_the_name_refuses():
    data = _edit_cof(lambda t: t.replace("2025.0", "2026.0", 1))
    with pytest.raises(magmodel.MagmodelError, match="epoch 2026.0 disagrees"):
        _build(data)


def test_a_moved_coefficient_misses_the_test_values():
    """g(1,1) and h(1,1) moved by 300 nT: a well-formed .COF of a model that
    is not WMM2025, so only the test values catch it."""
    def move(t):
        return t.replace("  1  1   -1410.8    4545.4", "  1  1   -1110.8    4245.4", 1)
    data = _edit_cof(move)
    assert data != FIXTURE.read_bytes()
    with pytest.raises(magmodel.MagmodelError, match="does not reproduce NCEI's test value"):
        _build(data)


def test_a_missing_coefficient_refuses():
    def drop(t):
        lines = t.splitlines(keepends=True)
        return "".join(ln for ln in lines if not ln.startswith("  7  3 "))
    with pytest.raises(magmodel.MagmodelError, match="incomplete"):
        _build(_edit_cof(drop))


def test_a_truncated_cof_refuses():
    with pytest.raises(magmodel.MagmodelError, match="truncated"):
        _build(_edit_cof(lambda t: t.split("9999")[0]))


def test_wmm_cof_differing_from_the_named_cof_refuses():
    data = _edit_cof(lambda t: t.replace("-1410.8", "-1410.9", 1), both=False)
    with pytest.raises(magmodel.MagmodelError, match="differ"):
        _build(data)


def test_a_test_value_off_by_two_hundredths_refuses():
    """The model gives -99.7746 here. NCEI's -99.77 is the rounding; -99.78
    is still inside the 0.006 deg tolerance, so a 0.01 slip on this row is
    not detectable. 0.02 is."""
    m = _members()
    text = m[TEST_VALUES].decode("ascii")
    m[TEST_VALUES] = text.replace("   -99.77 ", "   -99.79 ", 1).encode("ascii")
    with pytest.raises(magmodel.MagmodelError, match="NCEI -99.79"):
        _build(_zip(m))


def test_too_few_test_values_refuse():
    m = _members()
    lines = m[TEST_VALUES].decode("ascii").splitlines(keepends=True)
    data = [ln for ln in lines if not ln.startswith("#")]
    m[TEST_VALUES] = "".join([ln for ln in lines if ln.startswith("#")] + data[:9]).encode()
    with pytest.raises(magmodel.MagmodelError, match="fewer than 10"):
        _build(_zip(m))


def test_a_zip_without_test_values_refuses():
    m = _members()
    del m[TEST_VALUES]
    with pytest.raises(magmodel.MagmodelError, match="no WMM2025_TestValues.txt"):
        _build(_zip(m))


# --- the CLI and the pack ------------------------------------------------------

def _payload(tmp_path):
    out = tmp_path / "magmodel.json"
    assert packtool(["make-magmodel", "--zip", str(FIXTURE), "--retrieved", RETRIEVED,
                     "--out", str(out)]) == 0
    return out


def test_make_magmodel_refuses_and_writes_nothing(tmp_path):
    bad = tmp_path / "WMM2025COF.zip"
    bad.write_bytes(_edit_cof(lambda t: t.replace("2025.0", "2026.0", 1)))
    out = tmp_path / "magmodel.json"
    assert packtool(["make-magmodel", "--zip", str(bad), "--retrieved", RETRIEVED,
                     "--out", str(out)]) == 2
    assert not out.exists()


def test_make_magmodel_needs_the_retrieval_time_for_a_local_zip(tmp_path):
    with pytest.raises(SystemExit, match="--retrieved"):
        packtool(["make-magmodel", "--zip", str(FIXTURE), "--out", str(tmp_path / "m.json")])


def test_build_pack_takes_currency_from_the_model(tmp_path):
    sk, _pub = signing.generate_keypair()
    (tmp_path / "k.sec").write_text(sk.to_b64())
    assert packtool(["build-pack", str(_payload(tmp_path)), "--id", "magmodel-wmm",
                     "--kind", "magmodel", "--sec", str(tmp_path / "k.sec"),
                     "--out", str(tmp_path / "out")]) == 0
    m = json.loads((tmp_path / "out" / "manifest.json").read_text())
    (e,) = m["packs"]
    assert (e["kind"], e["cycle"], e["effective"], e["expires"]) == (
        "magmodel", "WMM2025", "2025-01-01", "2030-01-01")
    assert e["license"] == magmodel.LICENSE and "NOAA" in e["attribution"]
    pack = tmp_path / "out" / "packs" / "magmodel-wmm-WMM2025.pack"
    assert packmeta.read(pack).kind == "magmodel"
    doc = json.loads(pack.read_text())
    assert doc["schema"] == "mp-magmodel/1" and doc["cof_sha256"] == _build()["cof_sha256"]


def test_build_pack_refuses_to_publish_magmodel(tmp_path):
    with pytest.raises(SystemExit, match="no magmodel checks"):
        packtool(["build-pack", str(_payload(tmp_path)), "--id", "magmodel-wmm",
                  "--kind", "magmodel", "--upload"])


def _signed_store(tmp_path):
    pack = tmp_path / "build" / "magmodel-wmm-WMM2025.pack"
    pack.parent.mkdir(parents=True)
    shutil.copy2(_payload(tmp_path), pack)
    meta = PackMeta(id="magmodel-wmm", kind="magmodel", cycle="WMM2025",
                    effective="2025-01-01", expires="2030-01-01",
                    attribution=magmodel.ATTRIBUTION, license=magmodel.LICENSE)
    packmeta.embed_json(pack, meta)
    origin = "https://test.local"
    store = LocalStore(tmp_path / "r2")
    sk, pub = signing.generate_keypair()
    m = Manifest.new("2026-12-12T00:00:00Z")
    store.put_file(f"packs/{pack.name}", pack)
    m.upsert(PackEntry.from_pack(pack, meta, url=f"{origin}/packs/{pack.name}"))
    store.put_bytes("manifest.json", m.to_bytes())
    store.put_bytes("manifest.json.minisig", signing.sign(m.to_bytes(), sk).encode("ascii"))
    return origin, store, pub


def test_updater_installs_magmodel_and_reports_it(tmp_path, monkeypatch):
    """The device path fix-gateway reads: <root>/magmodel/current/magmodel.json,
    tracked by default, and the installed pack is a row of status.json."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    origin, store, pub = _signed_store(tmp_path)
    cfg = Config(base_url=origin, root=tmp_path / "pi")          # default track_kinds
    up = Updater(cfg, pub, remote=LocalDirRemote(store.root), today=dt.date(2026, 12, 12))
    up.update()
    f = tmp_path / "pi" / "magmodel" / "current" / "magmodel.json"
    doc = json.loads(f.read_text())
    assert doc["version"] == "WMM2025" and doc["pack_meta"]["cycle"] == "WMM2025"
    from pyefis_data.cli import _status_doc
    rows = {r["id"]: r for r in _status_doc(up)["packs"]}
    row = rows["magmodel-wmm"]
    assert (row["status"], row["cycle"], row["expires"]) == ("current", "WMM2025", "2030-01-01")
    assert row["name"] == "Magnetic Model"


# --- the consumer: fix-gateway's load_pack --------------------------------------

def _fixgw_magmodel():
    """fix-gateway's ``fixgw.magmodel`` from a checkout named by FIXGW_SRC_DIR
    (its ``src`` directory). It is GPL-2.0-or-later, so it is imported from
    there, never copied here."""
    src = os.environ.get("FIXGW_SRC_DIR")
    if not src:
        pytest.skip("FIXGW_SRC_DIR is not set (a fix-gateway checkout's src/)")
    sys.path.insert(0, src)
    try:
        return importlib.import_module("fixgw.magmodel")
    finally:
        sys.path.remove(src)


def test_fixgw_load_pack_accepts_the_built_pack(tmp_path):
    fm = _fixgw_magmodel()
    sk, _pub = signing.generate_keypair()
    (tmp_path / "k.sec").write_text(sk.to_b64())
    assert packtool(["build-pack", str(_payload(tmp_path)), "--id", "magmodel-wmm",
                     "--kind", "magmodel", "--sec", str(tmp_path / "k.sec"),
                     "--out", str(tmp_path / "out")]) == 0
    model = fm.load_pack(str(tmp_path / "out" / "packs" / "magmodel-wmm-WMM2025.pack"))
    assert (model.label(), model.epoch, model.valid_until, model.source) == (
        "WMM2025", 2025.0, 2030.0, "pack")
    # The two syntheses agree far inside the check tolerance everywhere NCEI
    # tested, so the pack's checks do not depend on whose code ran them.
    ours = magmodel.Model(_build()["cof"])
    for c in _build()["checks"]:
        theirs, _h = model.field(c["lat"], c["lon"], c["alt_km"], c["year"])
        assert abs(theirs - ours.declination(c["lat"], c["lon"], c["alt_km"], c["year"])) < 1e-6
