# SPDX-License-Identifier: Apache-2.0
"""KIND1: one record per pack kind (``packmeta.KIND_RECORDS``).

Before the record the kind facts sat in about 24 kind-keyed tables across 11
files, and nothing failed when they disagreed: plates was listed as a zip in
two of them though it is SQLite, schema capture raised on a gnss pack, and a
publish of a kind the device cannot install went through. These tests hold
the record as the one place, and fail when a table names a kind it lacks.
"""

import ast
import dataclasses
import importlib
import pkgutil
import types
import zipfile
from pathlib import Path

import pytest

import packtools
import packtools.build
import pyefis_data
from packtools import gate, gnss, packmeta, packschema, report, schemasite, signing
from packtools.packmeta import KIND_RECORDS, KINDS, PackMeta
from packtools.publish import publish
from packtools.sources import SOURCES
from packtools.upload import LocalStore
from pyefis_data import config, core
from tests.gatefake import STANDIN
from tests.test_gate import GEN, _pack
from tests.test_gnss import NOW

ROOT = Path(__file__).resolve().parent.parent
GNSS_FIXTURE = Path(__file__).parent / "fixtures" / "gnss" / "navcen-20261127"

#: Module-level tables whose keys are something other than pack kinds that
#: happen to share a name with one (builder ids, schema_guard contracts).
NOT_KIND_KEYED = {
    ("packtools.build", "BUILDERS"),        # builder ids ("airspace-cifp")
    ("packtools.schema_guard", "CONTRACTS"),  # pyEfis builder names
}


def _modules():
    for pkg in (packtools, packtools.build, pyefis_data):
        for m in pkgutil.iter_modules(pkg.__path__):
            yield importlib.import_module(f"{pkg.__name__}.{m.name}")


def stray_kinds(mod) -> list[str]:
    """Every module-level table that names at least one pack kind and also
    names something the record does not know, as ``module.TABLE: [names]``.
    A table of kinds that gained a kind the record lacks (or kept one the
    record dropped) is exactly that."""
    out = []
    for attr, v in vars(mod).items():
        if (mod.__name__, attr) in NOT_KIND_KEYED:
            continue
        if not isinstance(v, (dict, tuple, list, set, frozenset)):
            continue
        names = [x for x in v if isinstance(x, str)]
        if any(x in KINDS for x in names):
            stray = sorted(x for x in names if x not in KINDS)
            if stray:
                out.append(f"{mod.__name__}.{attr}: {stray}")
    return out


# --- the record ---------------------------------------------------------------

def test_every_kind_table_names_only_recorded_kinds():
    assert [s for m in _modules() for s in stray_kinds(m)] == []


def test_the_scan_fails_on_a_kind_added_to_a_table_but_not_the_record():
    """The test above is only worth having if it fails on a miss: a table
    that gained "charts" (pyefis_data.core had it long before KINDS did, SECT6).
    "weather" stands in for it now that charts is recorded."""
    mod = types.ModuleType("fake")
    mod.BULK_KINDS = ("water", "terrain", "weather")
    mod.LABELS = {"navdata": "Airports", "weather": "Weather"}
    mod.OTHER = ("runways", "taxiways")         # names no kind: not a kind table
    assert stray_kinds(mod) == ["fake.BULK_KINDS: ['weather']", "fake.LABELS: ['weather']"]


def test_every_record_is_whole():
    for k, r in KIND_RECORDS.items():
        assert r.name == k
        assert r.container in packmeta.CONTAINERS, k
        assert r.report_label, f"{k} has no report-site label"
        assert r.label or r.per_provider, f"{k} has no device label"
        assert r.origin or k == "terrain", f"{k} has no default origin"
        assert not (r.install and r.tiles), k
        assert r.builder or r.ungated, f"{k} is gated but names no builder"


def test_other_kind_fields_name_recorded_kinds():
    assert {s.kind for s in SOURCES.values()} <= set(KINDS)
    assert set(config.DEFAULT_TRACK_KINDS) <= set(KINDS)
    assert set(report._PROBE_KINDS) <= set(KINDS)
    from packtools.reportsite import INSPECTOR_KINDS
    assert {KIND_RECORDS[k].container for k in INSPECTOR_KINDS} == {"sqlite"}


def test_a_held_source_waits_only_while_its_kind_is_unrecorded():
    """sources.HELD_SOURCES is where a source waits for its kind to be
    recorded. Once the kind is in the record the source belongs in SOURCES,
    where the test above holds it to the record."""
    from packtools.sources import HELD_SOURCES
    assert {s.kind for s in HELD_SOURCES.values()}.isdisjoint(KINDS)
    assert set(HELD_SOURCES).isdisjoint(SOURCES)


def test_the_device_installs_exactly_what_the_record_says():
    installable = {k for k, r in KIND_RECORDS.items() if r.installable}
    assert set(core.SQLITE_KINDS) | set(core.TILE_KINDS) == installable
    assert set(core.KIND_LABELS) <= set(KINDS)
    assert "charts" in core.BULK_KINDS and "charts" in core.PER_PROVIDER_KINDS


def test_no_container_is_sniffed_outside_packmeta():
    """The container is the record's; ``packmeta.container`` is the one
    sniff. A ``zipfile.is_zipfile`` elsewhere is a second opinion, which is
    how plates came to be read as a zip (DP5)."""
    hits = []
    for path in sorted((ROOT / "packtools").rglob("*.py")) + sorted((ROOT / "pyefis_data").rglob("*.py")):
        if path.name == "packmeta.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr in ("is_zipfile", "is_json_pack"):
                hits.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert hits == []


# --- plates is SQLite, so its SQLite checks run --------------------------------

def test_plates_catalogue_runs_the_blocking_sqlite_checks():
    ids = {c.id for c in report.all_checks()["plates"]}
    assert {"SQL-001", "ROW-001", "ROW-003"} <= ids
    blocking = {c.id for c in report.all_checks()["plates"] if c.blocking}
    assert {"SQL-001", "ROW-001", "ROW-003"} <= blocking


def test_a_pack_in_the_wrong_container_for_its_kind_is_not_reported(tmp_path):
    """A plates pack that is not SQLite would have run the zip catalogue
    before; now it is the wrong file and says so."""
    p = tmp_path / "plates.pack"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("x.pdf", b"%PDF")
    packmeta.embed_zip(p, PackMeta(id="plates-us-west", kind="plates", cycle="2612"))
    with pytest.raises(report.ReportError, match="a plates pack is a sqlite pack"):
        report.build_report(p, probe=False)


# --- gnss captures ---------------------------------------------------------------

def _gnss_pack(tmp_path):
    p = gnss.write(gnss.build(gnss.fixture_getter(GNSS_FIXTURE), NOW),
                   tmp_path / "gnss-global-261127.pack")
    packmeta.embed_json(p, PackMeta(id="gnss-global", kind="gnss", cycle="261127",
                                    attribution=gnss.ATTRIBUTION, license=gnss.LICENSE))
    return p


def test_schema_capture_on_a_gnss_pack(tmp_path):
    p = _gnss_pack(tmp_path)
    c = packschema.capture(p)
    assert c["format"] == "json" and "almanac" in c["keys"] and "pack_meta" not in c["keys"]
    assert "kind" in c["pack_meta_keys"]

    c = schemasite.capture(p)
    assert c["container"] == "json"
    assert {"key": "almanac", "type": "object"} in c["keys"]
    assert c["builder"]["tool"] == "packtools/gnss.py"
    html, missing = schemasite.kind_page("gnss", {"packs": {"gnss-global": c}}, {}, {},
                                         commit="")
    assert "GPS almanac &amp; NANUs" in html and "almanac" in missing


def test_a_gnss_pack_as_the_previous_edition_is_reported_on_not_read_as_a_record(tmp_path):
    rec = report.previous_from(_gnss_pack(tmp_path))
    assert rec["schema"] == report.SCHEMA and rec["pack"]["kind"] == "gnss"


# --- a publish the device cannot install is refused ---------------------------------

def test_publish_of_a_kind_the_device_cannot_install_is_refused(tmp_path):
    store = LocalStore(tmp_path / "r2")
    sk, _pub = signing.generate_keypair()
    entry, path = _pack(tmp_path, id="cifp-conus", kind="cifp", cycle="2612")
    with pytest.raises(gate.GateError, match="cannot install kind 'cifp'"):
        publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign, gate=STANDIN,
                log=lambda *a: None)
    assert not store.exists("manifest.json")


def test_dropping_a_kind_s_install_route_refuses_its_publish(tmp_path, monkeypatch):
    """The gate reads the same record the device installs from: take
    highways' route away and a highways publish, which passes otherwise,
    stops."""
    store = LocalStore(tmp_path / "r2")
    sk, _pub = signing.generate_keypair()
    entry, path = _pack(tmp_path)
    monkeypatch.setitem(KIND_RECORDS, "highways",
                        dataclasses.replace(KIND_RECORDS["highways"], install=None))
    with pytest.raises(gate.GateError, match="cannot install kind 'highways'"):
        publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign, gate=STANDIN,
                log=lambda *a: None)
    monkeypatch.undo()
    publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign, gate=STANDIN,
            log=lambda *a: None)
    assert store.exists("manifest.json")
