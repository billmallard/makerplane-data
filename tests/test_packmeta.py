# SPDX-License-Identifier: Apache-2.0
"""pack_meta embedding/reading for both container types."""

import sqlite3
import zipfile

import pytest

from packtools import packmeta
from packtools.packmeta import PackMeta


def _make_sqlite(path):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE airports (icao TEXT, lat REAL, lon REAL)")
    con.execute("INSERT INTO airports VALUES ('KSBA', 34.4, -119.8)")
    con.commit()
    con.close()


def test_sqlite_embed_read_roundtrip(tmp_path):
    db = tmp_path / "airports.sqlite"
    _make_sqlite(db)
    meta = PackMeta(id="navdata-conus", kind="navdata", cycle="2606",
                    effective="2026-06-11", expires="2026-07-09",
                    attribution="FAA NASR (public domain)")
    packmeta.embed_sqlite(db, meta)
    got = packmeta.read_sqlite(db)
    assert got == meta


def test_embedding_does_not_disturb_payload(tmp_path):
    db = tmp_path / "airports.sqlite"
    _make_sqlite(db)
    packmeta.embed_sqlite(db, PackMeta(id="x", kind="navdata", cycle="2606"))
    con = sqlite3.connect(str(db))
    rows = con.execute("SELECT icao FROM airports").fetchall()
    con.close()
    assert rows == [("KSBA",)]


def test_reembed_replaces_not_appends(tmp_path):
    db = tmp_path / "a.sqlite"
    _make_sqlite(db)
    packmeta.embed_sqlite(db, PackMeta(id="x", kind="navdata", cycle="2605"))
    packmeta.embed_sqlite(db, PackMeta(id="x", kind="navdata", cycle="2606"))
    con = sqlite3.connect(str(db))
    n = con.execute("SELECT COUNT(*) FROM pack_meta WHERE key='cycle'").fetchone()[0]
    cycle = con.execute("SELECT value FROM pack_meta WHERE key='cycle'").fetchone()[0]
    con.close()
    assert n == 1 and cycle == "2606"


def test_zip_embed_read_roundtrip(tmp_path):
    z = tmp_path / "terrain-us-west.pack"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("N32/N32W097.hgt", b"\x00\x01\x02")
    meta = PackMeta(id="terrain-us-west", kind="terrain", cycle="2024ed",
                    attribution="Copernicus GLO-30")
    packmeta.embed_zip(z, meta)
    assert packmeta.read_zip(z) == meta
    # payload survived
    with zipfile.ZipFile(z) as zf:
        assert "N32/N32W097.hgt" in zf.namelist()


def _zip_body(path):
    """The bytes before a zip's central directory: every member's local
    header and compressed data."""
    with zipfile.ZipFile(path) as zf:
        start_dir = zf.start_dir
    return path.read_bytes()[:start_dir]


def test_zip_embed_appends_without_recompressing(tmp_path):
    # TERRPAR2: built at compresslevel 1, so a re-DEFLATE at the default
    # level would change the members' compressed bytes and sizes.
    z = tmp_path / "terrain-us-central.pack"
    tile = bytes(range(256)) * 400
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        zf.writestr("N32/N32W097.hgt", tile)
        zf.writestr(".mip/1/N32/N32W097.hgt", tile[:5000])
        zf.writestr(".mip/1/N32/N32W097.wmask", b"\x01" * 3000,
                    compress_type=zipfile.ZIP_STORED)
    body = _zip_body(z)
    with zipfile.ZipFile(z) as zf:
        before = [(i.filename, i.CRC, i.file_size, i.compress_size, i.compress_type,
                   i.header_offset) for i in zf.infolist()]

    meta = PackMeta(id="terrain-us-central", kind="terrain", cycle="2024edr4")
    packmeta.embed_zip(z, meta)

    assert z.read_bytes().startswith(body)
    with zipfile.ZipFile(z) as zf:
        infos = zf.infolist()
        assert zf.testzip() is None
        after = [(i.filename, i.CRC, i.file_size, i.compress_size, i.compress_type,
                  i.header_offset) for i in infos[:-1]]
        assert after == before
        assert infos[-1].filename == "pack_meta.json"
        assert infos[-1].compress_type == zipfile.ZIP_DEFLATED
    assert packmeta.read_zip(z) == meta


def test_zip_reembed_replaces_the_member(tmp_path):
    z = tmp_path / "t.pack"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("N32/N32W097.hgt", b"\x00\x01" * 100)
    packmeta.embed_zip(z, PackMeta(id="t", kind="terrain", cycle="2024edr3"))
    packmeta.embed_zip(z, PackMeta(id="t", kind="terrain", cycle="2024edr4"))
    with zipfile.ZipFile(z) as zf:
        names = zf.namelist()
        assert zf.read("N32/N32W097.hgt") == b"\x00\x01" * 100
    assert names == ["N32/N32W097.hgt", "pack_meta.json"]
    assert packmeta.read_zip(z).cycle == "2024edr4"


def test_read_dispatch_detects_container(tmp_path):
    db = tmp_path / "a.sqlite"
    _make_sqlite(db)
    packmeta.embed_sqlite(db, PackMeta(id="x", kind="obstacles", cycle="260611"))
    assert packmeta.read(db).kind == "obstacles"

    z = tmp_path / "b.pack"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("f", b"x")
    packmeta.embed_zip(z, PackMeta(id="y", kind="terrain", cycle="2024ed"))
    assert packmeta.read(z).kind == "terrain"


def test_unknown_kind_rejected():
    with pytest.raises(ValueError):
        PackMeta(id="x", kind="nonsense", cycle="2606")


def test_non_cyclical_meta_omits_none_fields():
    meta = PackMeta(id="terrain-na", kind="terrain", cycle="2024ed")
    d = meta.as_dict()
    assert "effective" not in d and "expires" not in d
    assert d["schema_version"] == packmeta.SCHEMA_VERSION


def test_license_fields_default_empty_and_round_trip(tmp_path):
    # Additive fields: default "" for every existing source, and travel
    # through embed/read like any other field.
    default_meta = PackMeta(id="x", kind="navdata", cycle="2606")
    assert default_meta.license == "" and default_meta.license_url == ""

    db = tmp_path / "airports.sqlite"
    _make_sqlite(db)
    meta = PackMeta(id="water-conus", kind="water", cycle="2026q2",
                    attribution="OpenStreetMap contributors (ODbL)",
                    license="ODbL-1.0",
                    license_url="https://opendatacommons.org/licenses/odbl/1-0/")
    packmeta.embed_sqlite(db, meta)
    got = packmeta.read_sqlite(db)
    assert got == meta
    assert got.license == "ODbL-1.0"
    assert got.license_url == "https://opendatacommons.org/licenses/odbl/1-0/"


def test_pre_existing_dict_without_license_fields_still_loads():
    # Simulates a pack_meta.json / sqlite row written before this change --
    # from_dict must not choke on missing keys, and defaults must apply.
    old_dict = {
        "id": "terrain-na", "kind": "terrain", "cycle": "2024ed",
        "attribution": "Copernicus GLO-30", "schema_version": 1,
    }
    meta = PackMeta.from_dict(old_dict)
    assert meta.license == "" and meta.license_url == ""


def test_airspace_kind_accepted_and_carries_openaip_license(tmp_path):
    db = tmp_path / "airspace-ca.sqlite"
    _make_sqlite(db)
    meta = PackMeta(id="airspace-ca", kind="airspace", cycle="r1",
                    attribution="openAIP (CC BY-NC 4.0)",
                    license="CC-BY-NC-4.0",
                    license_url="https://creativecommons.org/licenses/by-nc/4.0/")
    packmeta.embed_sqlite(db, meta)
    got = packmeta.read_sqlite(db)
    assert got == meta
    assert got.kind == "airspace"
    assert got.license == "CC-BY-NC-4.0"
    assert got.effective is None and got.expires is None   # non-cyclical


def test_plates_kind_accepted_and_carries_faa_public_domain_license(tmp_path):
    # Plate packs are sqlite (BLOB payload), like navdata/water -- not zip;
    # see packtools/build/plates.py for why.
    db = tmp_path / "plates-us-east.sqlite"
    _make_sqlite(db)
    meta = PackMeta(id="plates-us-east", kind="plates", cycle="2609",
                    effective="2026-09-03", expires="2026-10-01",
                    attribution="FAA Digital Terminal Procedures Publication "
                                 "(d-TPP), AeroNav Products",
                    license="LicenseRef-us-public-domain")
    packmeta.embed_sqlite(db, meta)
    got = packmeta.read_sqlite(db)
    assert got == meta
    assert got.kind == "plates"


def _make_highway_lines(path, *, flags_ref: bool):
    con = sqlite3.connect(str(path))
    if flags_ref:
        con.execute(
            "CREATE TABLE highway_lines (id INTEGER, fclass TEXT, min_lat REAL, "
            "max_lat REAL, min_lon REAL, max_lon REAL, verts BLOB, "
            "flags INTEGER, ref TEXT)")
    else:
        con.execute(
            "CREATE TABLE highway_lines (id INTEGER, fclass TEXT, min_lat REAL, "
            "max_lat REAL, min_lon REAL, max_lon REAL, verts BLOB)")
    con.commit()
    con.close()


def test_detect_highways_schema_version_pre_rd3a(tmp_path):
    db = tmp_path / "highways.sqlite"
    _make_highway_lines(db, flags_ref=False)
    assert packmeta.detect_highways_schema_version(db) == 1


def test_detect_highways_schema_version_post_rd3a(tmp_path):
    db = tmp_path / "highways.sqlite"
    _make_highway_lines(db, flags_ref=True)
    assert packmeta.detect_highways_schema_version(db) == 2


def test_detect_highways_schema_version_rejects_unknown_shape(tmp_path):
    db = tmp_path / "highways.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE highway_lines (id INTEGER, fclass TEXT, lanes INTEGER)")
    con.commit()
    con.close()
    with pytest.raises(ValueError, match="unrecognised highway_lines schema"):
        packmeta.detect_highways_schema_version(db)


def _make_tables(db, names):
    con = sqlite3.connect(str(db))
    for n in names:
        con.execute(f"CREATE TABLE {n} (id INTEGER)")
    con.commit()
    con.close()


_PROC_TABLES = ("airways", "airway_legs", "procedures", "transitions", "legs")


def test_detect_procedures_schema_version_before_and_after_msa_and_grid_mora(tmp_path):
    _make_tables(tmp_path / "v1.sqlite", _PROC_TABLES)
    _make_tables(tmp_path / "v2.sqlite", _PROC_TABLES + ("msa",))
    _make_tables(tmp_path / "v3.sqlite", _PROC_TABLES + ("msa", "grid_mora_bands", "grid_mora"))
    assert packmeta.detect_procedures_schema_version(tmp_path / "v1.sqlite") == 1
    assert packmeta.detect_procedures_schema_version(tmp_path / "v2.sqlite") == 2
    assert packmeta.detect_procedures_schema_version(tmp_path / "v3.sqlite") == 3


def test_grid_mora_without_msa_is_not_a_known_table_set(tmp_path):
    # The builder always writes msa beside the grid, so this set is never
    # built; it must not borrow msa's version 2 (AER-4446 and AER-4447 each
    # claimed 2 for their own table before both landed).
    db = tmp_path / "p.sqlite"
    _make_tables(db, _PROC_TABLES + ("grid_mora_bands", "grid_mora"))
    with pytest.raises(ValueError, match="unrecognised procedures table set"):
        packmeta.detect_procedures_schema_version(db)


def test_detect_procedures_schema_version_ignores_pack_meta(tmp_path):
    db = tmp_path / "p.sqlite"
    _make_tables(db, _PROC_TABLES + ("msa",))
    packmeta.embed_sqlite(db, PackMeta(id="procedures-conus", kind="procedures", cycle="2611"))
    assert packmeta.detect_procedures_schema_version(db) == 2


def test_detect_procedures_schema_version_rejects_unknown_table_set(tmp_path):
    db = tmp_path / "p.sqlite"
    _make_tables(db, _PROC_TABLES + ("holds",))
    with pytest.raises(ValueError, match="unrecognised procedures table set"):
        packmeta.detect_procedures_schema_version(db)


def test_detect_content_schema_version_only_for_tracked_kinds(tmp_path):
    db = tmp_path / "p.sqlite"
    _make_tables(db, _PROC_TABLES)
    assert packmeta.detect_content_schema_version("procedures", db) == 1
    assert packmeta.detect_content_schema_version("obstacles", db) is None


def test_as_dict_emits_license_fields_older_readers_ignore_unknown_keys():
    # as_dict() always includes license/license_url (default "", not None,
    # so they are never dropped) -- forward direction of the compatibility
    # contract. A reader that doesn't know these keys (from_dict, or a raw
    # dict consumer that only looks up what it recognizes) simply ignores them.
    meta = PackMeta(id="x", kind="navdata", cycle="2606")
    d = meta.as_dict()
    assert d["license"] == "" and d["license_url"] == ""
    known_only = {"id", "kind", "cycle"}
    filtered = {k: v for k, v in d.items() if k in known_only}
    assert filtered == {"id": "x", "kind": "navdata", "cycle": "2606"}
