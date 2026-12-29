# SPDX-License-Identifier: Apache-2.0
"""Manifest schema — roundtrip, validation, currency queries, and the
end-to-end build+sign+verify path with a real (tiny) sqlite pack."""

import datetime as dt
import json
import sqlite3

import pytest

from packtools import signing
from packtools.manifest import (Manifest, PackEntry, ManifestError, validate,
                                NOTICE, ORIGINS)
from packtools.packmeta import PackMeta, embed_sqlite
from packtools.regions import load_regions, manifest_regions_block


def D(s):
    return dt.date.fromisoformat(s)


GEN = "2026-06-14T03:10:00Z"


def _entry(**kw):
    base = dict(id="navdata-conus", kind="navdata", cycle="2606",
                bytes=1024, sha256="a" * 64, url="https://x/p.pack",
                effective="2026-06-11", expires="2026-07-09")
    base.update(kw)
    return PackEntry(**base)


def test_manifest_bytes_roundtrip():
    m = Manifest.new(GEN)
    m.upsert(_entry())
    raw = m.to_bytes()
    m2 = Manifest.from_bytes(raw)
    assert m2.to_bytes() == raw          # canonical form is stable
    assert m2.packs[0].cycle == "2606"


def test_canonical_bytes_are_deterministic():
    m = Manifest.new(GEN)
    m.upsert(_entry(cycle="2607", effective="2026-07-09", expires="2026-08-06"))
    m.upsert(_entry(cycle="2606"))
    # Insert order should not change the serialized bytes (sorted).
    n = Manifest.new(GEN)
    n.upsert(_entry(cycle="2606"))
    n.upsert(_entry(cycle="2607", effective="2026-07-09", expires="2026-08-06"))
    assert m.to_bytes() == n.to_bytes()


def test_upsert_replaces_same_id_cycle():
    m = Manifest.new(GEN)
    m.upsert(_entry(bytes=1))
    m.upsert(_entry(bytes=2))
    assert len(m.packs) == 1 and m.packs[0].bytes == 2


def test_select_by_date_window():
    m = Manifest.new(GEN)
    m.upsert(_entry(cycle="2606", effective="2026-06-11", expires="2026-07-09"))
    m.upsert(_entry(cycle="2607", effective="2026-07-09", expires="2026-08-06"))
    assert m.select("navdata-conus", D("2026-06-14")).cycle == "2606"
    assert m.select("navdata-conus", D("2026-07-20")).cycle == "2607"
    assert m.select("navdata-conus", D("2030-01-01")) is None


def test_select_no_date_pack_prefers_newest_cycle():
    # No-date packs (water/highways) all "cover" every day, so when a re-issue
    # leaves two editions in the catalog the picker must choose the newer one
    # (r6), not whichever is first in the list. Regression for the water-na
    # r5->r6 re-issue that the device kept ignoring.
    def water(cycle):
        return _entry(id="water-na", kind="water", cycle=cycle,
                      effective=None, expires=None)
    for order in (["2026q2r5", "2026q2r6"], ["2026q2r6", "2026q2r5"]):
        m = Manifest.new(GEN)
        for c in order:
            m.upsert(water(c))
        assert m.select("water-na", D("2026-07-28")).cycle == "2026q2r6", order


def test_non_cyclical_entry_always_covers():
    e = _entry(id="terrain-na", kind="terrain", cycle="2024ed",
               effective=None, expires=None)
    assert e.covers(D("2000-01-01")) and e.covers(D("2099-01-01"))
    assert e.days_until_expiry(D("2026-06-14")) is None


def test_remove_drops_matching_id_cycle_only():
    m = Manifest.new(GEN)
    m.upsert(_entry(id="highways-conus", kind="highways", cycle="2026q3r1",
                    effective=None, expires=None))
    m.upsert(_entry(id="highways-conus", kind="highways", cycle="2026q3r1-smoketest",
                    effective=None, expires=None))
    assert m.remove("highways-conus", "2026q3r1-smoketest") is True
    assert [p.cycle for p in m.packs] == ["2026q3r1"]
    assert m.remove("highways-conus", "2026q3r1-smoketest") is False   # already gone


def test_select_prefers_canonical_cycle_over_test_suffixed():
    # The exact incident this guards against: a states-limited test build's
    # cycle string ("...-smoketest") used to sort higher than the real
    # edition it stood in for, so select() picked the test pack as "current"
    # until the bad entry was manually retracted (makerplane-data#60,
    # AER-1109). A hyphen-suffixed cycle is the test/pre-release convention
    # (docs/roads.md) and must never outrank a canonical one, in either
    # insertion order -- so select() no longer depends on retract() having
    # already run.
    def hwy(cycle):
        return _entry(id="highways-conus", kind="highways", cycle=cycle,
                      effective=None, expires=None)
    for order in (["2026q3r1", "2026q3r1-smoketest"], ["2026q3r1-smoketest", "2026q3r1"]):
        m = Manifest.new(GEN)
        for c in order:
            m.upsert(hwy(c))
        assert m.select("highways-conus", D("2026-07-28")).cycle == "2026q3r1", order
    # retract() still fully drops the bad entry, e.g. to reclaim bucket
    # listing hygiene once select() is no longer relying on it for safety.
    m.remove("highways-conus", "2026q3r1-smoketest")
    assert [p.cycle for p in m.packs] == ["2026q3r1"]


def test_prune_old_cycles_keeps_recent():
    m = Manifest.new(GEN)
    for c, eff, exp in [("2605", "2026-05-14", "2026-06-11"),
                        ("2606", "2026-06-11", "2026-07-09"),
                        ("2607", "2026-07-09", "2026-08-06")]:
        m.upsert(_entry(cycle=c, effective=eff, expires=exp))
    m.prune_old_cycles(keep=2)
    assert sorted(p.cycle for p in m.packs) == ["2606", "2607"]


def test_prune_old_cycles_prefers_canonical_over_test_suffixed():
    m = Manifest.new(GEN)
    m.upsert(_entry(id="highways-conus", kind="highways", cycle="2026q3r1",
                    effective=None, expires=None))
    m.upsert(_entry(id="highways-conus", kind="highways", cycle="2026q3r1-smoketest",
                    effective=None, expires=None))
    m.prune_old_cycles(keep=1)
    assert [p.cycle for p in m.packs] == ["2026q3r1"]


def test_validate_rejects_bad_manifests():
    with pytest.raises(ManifestError):
        validate({"manifest_version": 999, "generated": GEN, "packs": []})
    with pytest.raises(ManifestError):
        validate({"manifest_version": 1, "generated": GEN,
                  "packs": [{"id": "x", "kind": "navdata", "cycle": "1"}]})  # missing fields
    with pytest.raises(ManifestError):
        validate({"manifest_version": 1, "generated": GEN,
                  "packs": [{"id": "x", "kind": "BOGUS", "cycle": "1",
                             "bytes": 1, "sha256": "a" * 64, "url": "u"}]})
    with pytest.raises(ManifestError):
        validate({"manifest_version": 1, "generated": GEN,
                  "packs": [{"id": "x", "kind": "navdata", "cycle": "1",
                             "bytes": 1, "sha256": "short", "url": "u"}]})


def test_validate_rejects_expires_without_effective():
    with pytest.raises(ManifestError):
        validate({"manifest_version": 1, "generated": GEN, "packs": [{
            "id": "x", "kind": "navdata", "cycle": "1", "bytes": 1,
            "sha256": "a" * 64, "url": "u", "expires": "2026-07-09"}]})


def test_from_obj_strict_rejects_unknown_kind():
    obj = {"manifest_version": 1, "generated": GEN, "packs": [{
        "id": "x", "kind": "BOGUS", "cycle": "1", "bytes": 1,
        "sha256": "a" * 64, "url": "u"}]}
    with pytest.raises(ManifestError):
        Manifest.from_obj(obj)


def test_from_obj_lenient_drops_unknown_kind_keeps_rest():
    """A manifest built by a newer packtools than this client's -- one that
    knows a pack kind this client doesn't yet -- must not lose every OTHER
    pack too (AER-1935)."""
    good = _entry(id="navdata-conus", kind="navdata", cycle="2606")
    obj = {
        "manifest_version": 1, "generated": GEN,
        "packs": [good.as_dict(), {
            "id": "bogus-conus", "kind": "BOGUS", "cycle": "2609",
            "bytes": 5, "sha256": "b" * 64, "url": "https://x/p.pack"}],
        "regions": {},
    }
    m = Manifest.from_obj(obj, lenient=True)
    assert [p.id for p in m.packs] == ["navdata-conus"]
    assert m.dropped_kinds == ["BOGUS"]


def test_from_bytes_lenient_roundtrips_through_json():
    obj = {"manifest_version": 1, "generated": GEN, "packs": [{
        "id": "x", "kind": "BOGUS", "cycle": "1", "bytes": 1,
        "sha256": "a" * 64, "url": "u"}]}
    m = Manifest.from_bytes(json.dumps(obj).encode(), lenient=True)
    assert m.packs == []
    assert m.dropped_kinds == ["BOGUS"]
    # strict path on the same bytes still raises -- the build side must
    # never silently forgive a bogus kind before it publishes anything.
    with pytest.raises(ManifestError):
        Manifest.from_bytes(json.dumps(obj).encode())


def test_regions_block_loads():
    regions = load_regions()
    block = manifest_regions_block(regions)
    assert "conus" in block and "bbox" in block["conus"]


def test_pack_entry_license_fields_default_empty():
    e = _entry()
    assert e.license == "" and e.license_url == ""


def test_from_pack_threads_license_fields_through(tmp_path):
    db = tmp_path / "airspace-ca.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE airspaces (id TEXT)")
    con.commit()
    con.close()
    meta = PackMeta(id="airspace-ca", kind="airspace", cycle="r1",
                    attribution="openAIP (CC BY-NC 4.0)",
                    license="CC-BY-NC-4.0",
                    license_url="https://creativecommons.org/licenses/by-nc/4.0/")
    embed_sqlite(db, meta)
    entry = PackEntry.from_pack(db, meta, url="https://x/airspace-ca-r1.pack",
                                regions=["ca"])
    assert entry.license == "CC-BY-NC-4.0"
    assert entry.license_url == "https://creativecommons.org/licenses/by-nc/4.0/"
    # Round-trips through the manifest -- checkable without opening the pack.
    m = Manifest.new(GEN)
    m.upsert(entry)
    reloaded = Manifest.from_bytes(m.to_bytes())
    assert reloaded.packs[0].license == "CC-BY-NC-4.0"
    assert reloaded.packs[0].license_url == meta.license_url


def test_notice_is_the_adopted_short_text_verbatim():
    # Plan section 4.7 (D3). A wording change is Bill's, not a refactor's.
    assert NOTICE == ("Experimental / Amateur-Built use only. Not certified. "
                      "This data is provided as-is with no warranty and any "
                      "use of the data is at your own risk.")
    assert ORIGINS == ("federal", "agency", "community", "user-supplied")


def test_testing_visibility_fields_default_empty_and_roundtrip():
    e = _entry()
    assert (e.report_url, e.report_sha256, e.origin, e.notice,
            e.build_commit, e.build_run_url, e.pyefis_commit) == ("",) * 7
    full = _entry(report_url="https://x/reports/navdata-conus/2606/report.json",
                  report_sha256="b" * 64, origin="federal", notice=NOTICE,
                  build_commit="c" * 40,
                  build_run_url="https://github.com/o/r/actions/runs/123",
                  pyefis_commit="d" * 40)
    m = Manifest.new(GEN)
    m.upsert(full)
    assert Manifest.from_bytes(m.to_bytes()).packs[0] == full


def test_from_pack_carries_notice_by_default(tmp_path):
    db = tmp_path / "navdata.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE t (x INTEGER)")
    con.commit()
    con.close()
    meta = PackMeta(id="navdata-conus", kind="navdata", cycle="2606")
    embed_sqlite(db, meta)
    entry = PackEntry.from_pack(db, meta, url="https://x/p.pack",
                                origin="federal", build_commit="c" * 40)
    assert entry.notice == NOTICE
    assert entry.origin == "federal" and entry.build_commit == "c" * 40
    assert entry.report_url == "" and entry.report_sha256 == ""


def test_installed_bytes_optional_roundtrips_and_validates():
    """PACKSIZE1: optional, absent from the bytes when unset (entries
    published before it re-serialize unchanged), a non-negative int when set."""
    bare = _entry()
    assert bare.installed_bytes is None
    assert "installed_bytes" not in bare.as_dict()
    m = Manifest.new(GEN)
    m.upsert(_entry(installed_bytes=4096))
    assert Manifest.from_bytes(m.to_bytes()).packs[0].installed_bytes == 4096
    for bad in (-1, 1.5, "10", True):
        with pytest.raises(ManifestError, match="installed_bytes"):
            validate(_obj(_entry(installed_bytes=bad)))
    validate(_obj(_entry(installed_bytes=0)))
    validate({**_obj(), "packs": [{**_entry().as_dict(), "installed_bytes": None}]})


def test_from_pack_sqlite_installed_bytes_is_the_file(tmp_path):
    """A sqlite pack is moved into place whole, so the two sizes agree."""
    db = tmp_path / "navdata.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE t (x INTEGER)")
    con.commit()
    con.close()
    meta = PackMeta(id="navdata-conus", kind="navdata", cycle="2606")
    embed_sqlite(db, meta)
    entry = PackEntry.from_pack(db, meta, url="https://x/p.pack")
    assert entry.installed_bytes == entry.bytes == db.stat().st_size


def test_installed_size_of_a_tile_pack_that_is_not_a_zip_is_absent(tmp_path):
    """Not guessed and not a crash: the entry stays valid without the field."""
    from packtools.manifest import installed_size
    p = tmp_path / "terrain.pack"
    p.write_bytes(b"not a zip")
    assert installed_size(p, "terrain") is None
    assert installed_size(p, "water") == 9


def _obj(*entries):
    return {"manifest_version": 1, "generated": GEN,
            "packs": [e.as_dict() for e in entries], "regions": {}}


def _reported(**kw):
    base = dict(report_url="https://x/reports/r.json", report_sha256="b" * 64,
                notice=NOTICE, origin="federal")
    base.update(kw)
    return _entry(**base)


def test_validate_new_entry_needs_report_and_notice():
    """A NEW (id, cycle) must carry a report and the notice (AER-4099)."""
    prev = _obj()
    validate(_obj(_reported()), previous=prev)                 # complete: ok
    validate(_obj(_reported(origin="")), previous=prev)        # origin optional
    validate(_obj(_reported(origin="agency")), previous=prev)  # AER-5978
    for bad in (dict(report_url=""), dict(report_sha256=""),
                dict(report_sha256="B" * 64), dict(report_sha256="short"),
                dict(notice=""), dict(notice="   "), dict(origin="vendor")):
        with pytest.raises(ManifestError):
            validate(_obj(_reported(**bad)), previous=prev)


def test_validate_existing_entries_stay_valid():
    """Entries already published before pack-report/1 carry none of the new
    fields; a publish that leaves them in place must not be refused, while
    the new cycle beside them is still held to the rule."""
    old = _entry(cycle="2606")
    prev = _obj(old)
    validate(_obj(old, _reported(cycle="2607")), previous=prev)
    with pytest.raises(ManifestError, match="2607.*report_url"):
        validate(_obj(old, _entry(cycle="2607")), previous=prev)


def test_validate_without_previous_ignores_new_fields():
    """The device parse path (no ``previous``) must never refuse a catalog
    over these fields, including an origin value this client predates."""
    validate(_obj(_entry()))
    validate(_obj(_entry(origin="some-future-origin", report_sha256="zz")))
    m = Manifest.from_obj(_obj(_entry(origin="some-future-origin")),
                          lenient=True)
    assert m.packs[0].origin == "some-future-origin"


def test_end_to_end_build_sign_verify(tmp_path):
    """The Phase A acceptance path in miniature: build a pack, embed
    pack_meta, register it in a manifest, sign the manifest, verify."""
    pack = tmp_path / "navdata-conus-2606.pack"
    con = sqlite3.connect(str(pack))
    con.execute("CREATE TABLE airports (icao TEXT)")
    con.execute("INSERT INTO airports VALUES ('KSBA')")
    con.commit()
    con.close()

    meta = PackMeta(id="navdata-conus", kind="navdata", cycle="2606",
                    effective="2026-06-11", expires="2026-07-09",
                    attribution="FAA NASR (public domain)")
    embed_sqlite(pack, meta)

    entry = PackEntry.from_pack(pack, meta,
                                url="https://data.makerplane.org/packs/navdata-conus-2606.pack",
                                regions=["conus"])
    assert entry.bytes == pack.stat().st_size
    assert len(entry.sha256) == 64

    m = Manifest.new(GEN)
    m.upsert(entry)
    manifest_path = tmp_path / "manifest.json"
    m.write(manifest_path)

    sk, pub = signing.generate_keypair()
    signing.sign_file(manifest_path, sk, trusted_comment="generated 2026-06-14")

    # The Pi-side verification: verify the exact bytes, then trust the sha256.
    trusted = signing.verify_file(manifest_path, pub)
    assert trusted == "generated 2026-06-14"
    reloaded = Manifest.read(manifest_path)
    assert signing.sha256_file(pack) == reloaded.packs[0].sha256


def test_signing_refuses_a_repointed_record():
    prev = {"manifest_version": 1, "generated": "2026-06-14T00:00:00Z", "packs": [
        {"id": "x", "kind": "water", "cycle": "1", "bytes": 1, "sha256": "a" * 64, "url": "u",
         "report_url": "https://r/1", "report_sha256": "b" * 64, "notice": "n"}]}
    moved = json.loads(json.dumps(prev))
    moved["packs"][0]["report_sha256"] = "c" * 64
    with pytest.raises(ManifestError, match="immutable"):
        validate(moved, previous=prev)
    # Binding a record to an entry that had none needs a retro record (TV4).
    bare = json.loads(json.dumps(prev))
    for f in ("report_url", "report_sha256"):
        bare["packs"][0][f] = ""
    with pytest.raises(ManifestError, match="only a retro record"):
        validate(prev, previous=bare)


# --- TV4: a retro record binds to an entry published without one -------------

def _retro_case(record="retro", **pack):
    import hashlib
    bare = {"manifest_version": 1, "generated": "2026-06-14T00:00:00Z", "packs": [
        {"id": "x", "kind": "water", "cycle": "1", "bytes": 10, "sha256": "a" * 64,
         "url": "https://h/packs/x-1.pack"}]}
    rec = {"record": record, "pack": {"id": "x", "cycle": "1", "sha256": "a" * 64,
                                      "bytes": 10, **pack}}
    raw = json.dumps(rec).encode()
    bound = json.loads(json.dumps(bare))
    bound["packs"][0].update(report_url="https://h/reports/x/1/report.json",
                             report_sha256=hashlib.sha256(raw).hexdigest())
    return bare, bound, raw


def test_retro_record_binds_to_a_blank_entry():
    bare, bound, raw = _retro_case()
    validate(bound, previous=bare, retro={("x", "1"): raw})


def test_retro_binding_refuses_a_build_record():
    bare, bound, raw = _retro_case(record="build")
    with pytest.raises(ManifestError, match="not retro"):
        validate(bound, previous=bare, retro={("x", "1"): raw})


def test_retro_binding_refuses_bytes_that_are_not_the_record():
    bare, bound, raw = _retro_case()
    with pytest.raises(ManifestError, match="not the sha256"):
        validate(bound, previous=bare, retro={("x", "1"): raw + b" "})


def test_retro_binding_refuses_a_record_about_other_bytes():
    bare, bound, raw = _retro_case(sha256="d" * 64)
    with pytest.raises(ManifestError, match="pack.sha256"):
        validate(bound, previous=bare, retro={("x", "1"): raw})


def test_retro_binding_refuses_a_changed_pack():
    bare, bound, raw = _retro_case()
    bound["packs"][0]["url"] = "https://h/packs/other.pack"
    with pytest.raises(ManifestError, match="changes its url"):
        validate(bound, previous=bare, retro={("x", "1"): raw})


def test_retro_never_replaces_an_existing_binding():
    bare, bound, raw = _retro_case()
    # Same binding, retro offered again: refused, not silently accepted.
    with pytest.raises(ManifestError, match="never replaces"):
        validate(bound, previous=bound, retro={("x", "1"): raw})
    # A different retro record over an existing binding: immutable.
    _, other, raw2 = _retro_case(schema_version="2")
    with pytest.raises(ManifestError, match="immutable"):
        validate(other, previous=bound, retro={("x", "1"): raw2})


def test_retro_never_binds_a_new_entry():
    bare, bound, raw = _retro_case()
    bound["packs"][0]["notice"] = "n"
    with pytest.raises(ManifestError, match="is new"):
        validate(bound, previous={"packs": []}, retro={("x", "1"): raw})


def test_retro_record_must_be_used_and_needs_previous():
    bare, _, raw = _retro_case()
    with pytest.raises(ManifestError, match="not bound"):
        validate(bare, previous=bare, retro={("x", "1"): raw})
    with pytest.raises(ManifestError, match="not in this manifest"):
        validate(bare, previous=bare, retro={("y", "1"): raw})
    with pytest.raises(ManifestError, match="needs the previous"):
        validate(bare, retro={("x", "1"): raw})
