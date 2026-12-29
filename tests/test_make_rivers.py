# SPDX-License-Identifier: Apache-2.0
"""Rivers-pack input builder (makerplane-data#16). No network and no pyEfis:
GeoPackages are written here, and the builder's output is simulated the way
pyEfis tools/build_highway_db.py writes it (rows numbered from 1 in input
order, first vertex kept by Douglas-Peucker)."""

import sqlite3
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest

from packtools import make_rivers
from packtools.build import BuildError, build_rivers


def _gp_line(pts, *, envelope=True, multi=False):
    """A GeoPackage geometry blob: GP header (little endian, srs 100000,
    optional xy envelope) then WKB."""
    flags = 0x01 | ((1 << 1) if envelope else 0)
    head = b"GP" + bytes([0, flags]) + struct.pack("<i", 100000)
    if envelope:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        head += struct.pack("<4d", min(xs), max(xs), min(ys), max(ys))

    def ls(p):
        return struct.pack("<BII", 1, 2, len(p)) + b"".join(struct.pack("<2d", *q) for q in p)

    if multi:
        return head + struct.pack("<BII", 1, 5, 2) + ls(pts) + ls(pts[::-1])
    return head + ls(pts)


def _gpkg(path, rows):
    """rows: (osm_id, fclass, name, [(lon, lat), ...])."""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE gis_osm_waterways_free (fid INTEGER PRIMARY KEY, geom BLOB, "
                "osm_id TEXT, code INTEGER, fclass TEXT, width INTEGER, name TEXT)")
    con.executemany("INSERT INTO gis_osm_waterways_free (geom, osm_id, fclass, name) "
                    "VALUES (?, ?, ?, ?)",
                    [(_gp_line(p), i, f, n) for i, f, n, p in rows])
    con.commit()
    con.close()
    return Path(path)


def test_gpkg_linestring_blob_decodes_to_lon_lat():
    pts = [(-71.4, 41.8), (-71.3, 41.9), (-71.2, 41.95)]
    (part,) = make_rivers.gpkg_linestrings(_gp_line(pts))
    assert part.tolist() == [list(p) for p in pts]
    (part,) = make_rivers.gpkg_linestrings(_gp_line(pts, envelope=False))
    assert part.tolist() == [list(p) for p in pts]
    assert len(make_rivers.gpkg_linestrings(_gp_line(pts, multi=True))) == 2


def test_gpkg_blob_that_is_not_a_line_stops_the_build():
    point = b"GP\x00\x01" + struct.pack("<i", 0) + struct.pack("<BI2d", 1, 1, 0.0, 0.0)
    with pytest.raises(ValueError, match="geometry type 1"):
        make_rivers.gpkg_linestrings(point)
    empty = b"GP\x00\x11" + struct.pack("<i", 0)
    assert make_rivers.gpkg_linestrings(empty) == []


def test_read_waterways_keeps_rivers_and_canals_only(tmp_path):
    g = _gpkg(tmp_path / "s.gpkg", [
        ("1", "river", "Blackstone River", [(0, 0), (0, 1)]),
        ("2", "stream", "Some Brook", [(0, 0), (1, 0)]),
        ("3", "canal", None, [(1, 1), (2, 2)]),
        ("4", "drain", "", [(1, 1), (2, 2)]),
    ])
    got = list(make_rivers.read_waterways(g))
    assert [(i, f, n) for i, f, n, _ in got] == [("1", "river", "Blackstone River"),
                                               ("3", "canal", "")]


def test_read_waterways_refuses_a_layer_missing_a_column(tmp_path):
    con = sqlite3.connect(tmp_path / "s.gpkg")
    con.execute("CREATE TABLE gis_osm_waterways_free (fid INTEGER PRIMARY KEY, geom BLOB, "
                "osm_id TEXT, fclass TEXT)")
    con.close()
    with pytest.raises(BuildError, match="name"):
        list(make_rivers.read_waterways(tmp_path / "s.gpkg"))


def test_state_gpkg_url_uses_the_state_directory():
    assert make_rivers.state_gpkg_url("rhode-island") == (
        "https://download.geofabrik.de/north-america/us/rhode-island/"
        "rhode-island-latest-free.gpkg.zip")
    assert make_rivers.state_gpkg_url("california/norcal") == (
        "https://download.geofabrik.de/north-america/us/california/norcal/"
        "norcal-latest-free.gpkg.zip")


def test_fetch_state_refuses_a_non_zip(tmp_path):
    def html(url, dest):
        Path(dest).write_bytes(b"<html>Geofabrik</html>")
    with pytest.raises(BuildError, match="non-zip"):
        make_rivers.fetch_state("atlantis", tmp_path, downloader=html)
    assert not list(tmp_path.glob("*.zip"))


def test_a_retry_starts_from_scratch_not_from_the_partial_file(tmp_path):
    seen_parts = []

    def flaky(url, dest):
        part = Path(str(dest) + ".part")
        seen_parts.append(part.exists())
        if len(seen_parts) == 1:
            part.write_bytes(b"PK\x03\x04half")
            raise OSError("Read timed out")
        Path(dest).write_bytes(b"PK\x03\x04whole")
    got = make_rivers.fetch_state("idaho", tmp_path, downloader=flaky, sleep=lambda s: None)
    assert seen_parts == [False, False]
    assert got.read_bytes() == b"PK\x03\x04whole"


def test_build_lists_every_state_still_failing(tmp_path):
    def down(url, dest):
        raise OSError("503")
    with pytest.raises(BuildError, match="2 state.*alabama, utah"):
        make_rivers.build_na_rivers("alabama,utah", tmp_path / "r.sqlite", tmp_path,
                                    downloader=down, log=lambda *a: None,
                                    sleep=lambda s: None)


def test_a_state_with_no_river_lines_fails_the_build(tmp_path):
    g = _gpkg(tmp_path / "dry.gpkg", [("1", "stream", "Brook", [(0, 0), (0, 1)])])

    def down(url, dest):
        with zipfile.ZipFile(dest, "w") as z:
            z.write(g, "dry.gpkg")
    with pytest.raises(BuildError, match="1 state.*nevada"):
        make_rivers.build_na_rivers("nevada", tmp_path / "r.sqlite", tmp_path / "cache",
                                    downloader=down, log=lambda *a: None,
                                    sleep=lambda s: None)


def _line(name, pts, fclass="river", state="s"):
    return make_rivers.Line(state, "x", fclass, name, np.asarray(pts, dtype=float))


def _km_east(lon0, km, lat=40.0):
    return lon0 + km / (111.195 * np.cos(np.radians(lat)))


def test_rank_follows_the_named_chain_not_the_single_way():
    # Four 100 km ways of one named river, end to end: each way is short, the
    # river is 400 km, so every way is rank 1.
    lons = [-100.0]
    for _ in range(4):
        lons.append(_km_east(lons[-1], 100))
    big = [_line("Big River", [(a, 40.0), (b, 40.0)]) for a, b in zip(lons, lons[1:])]
    # The same name 1000 km away, not touching it: a separate 60 km river.
    far = [_line("Big River", [(-80.0, 35.0), (_km_east(-80.0, 60, 35.0), 35.0)])]
    # A 400 km named canal: long, but a canal never holds rank 1.
    canal = [_line("Long Canal", [(-90.0, 30.0), (_km_east(-90.0, 400, 30.0), 30.0)],
                   fclass="canal")]
    # An unnamed river of any length stays rank 3.
    unnamed = [_line("", [(-95.0, 45.0), (_km_east(-95.0, 500, 45.0), 45.0)])]
    ranks = make_rivers.rank_lines(big + far + canal + unnamed)
    assert ranks == [1, 1, 1, 1, 2, 2, 3]


def test_rank_thresholds_are_inclusive_edges():
    just = _line("A", [(-100.0, 40.0), (_km_east(-100.0, make_rivers.RANK1_KM + 0.5), 40.0)])
    under = _line("B", [(-90.0, 40.0), (_km_east(-90.0, make_rivers.RANK2_KM - 0.5), 40.0)])
    assert make_rivers.rank_lines([just, under]) == [1, 3]


def _simulate_builder(shp_dir, dest):
    """What build_highway_db.py writes, near enough: rows from 1 in the
    sorted shapefile order, the first vertex as float32 (lat, lon)."""
    import shapefile
    con = sqlite3.connect(dest)
    con.execute("CREATE TABLE highway_lines (id INTEGER PRIMARY KEY, fclass TEXT NOT NULL, "
                "min_lat REAL, max_lat REAL, min_lon REAL, max_lon REAL, verts BLOB NOT NULL, "
                "flags INTEGER NOT NULL DEFAULT 0, ref TEXT)")
    for shp in sorted(Path(shp_dir).rglob("gis_osm_waterways_free_1.shp")):
        sf = shapefile.Reader(str(shp))
        fi = [f[0] for f in sf.fields[1:]].index("fclass")
        for sr in sf.iterShapeRecords():
            pts = np.asarray(sr.shape.points)
            latlon = np.column_stack([pts[:, 1], pts[:, 0]])
            con.execute("INSERT INTO highway_lines (fclass, min_lat, max_lat, min_lon, max_lon, "
                        "verts) VALUES (?, ?, ?, ?, ?, ?)",
                        (sr.record[fi], latlon[:, 0].min(), latlon[:, 0].max(),
                         latlon[:, 1].min(), latlon[:, 1].max(),
                         latlon.astype("<f4").tobytes()))
        sf.close()
    con.commit()
    con.close()


def _two_states(tmp_path):
    a = _gpkg(tmp_path / "a.gpkg", [
        ("10", "river", "Border River", [(-71.5, 41.5), (-71.4, 41.6)]),
        ("11", "canal", "", [(-71.3, 41.5), (-71.2, 41.5)]),
    ])
    b = _gpkg(tmp_path / "b.gpkg", [
        ("10", "river", "Border River", [(-71.5, 41.5), (-71.4, 41.6)]),   # same way
        ("20", "river", "", [(-72.0, 42.0), (-72.1, 42.1)]),
    ])
    shp = tmp_path / "shp"
    seen: set = set()
    # The second state read sorts first on disk: rows follow disk order.
    lines = (make_rivers.extract_state("rhode-island", a, seen, shp, log=lambda *x: None)
             + make_rivers.extract_state("massachusetts", b, seen, shp, log=lambda *x: None))
    return lines, shp


def test_a_way_in_two_state_extracts_is_kept_once(tmp_path):
    lines, _ = _two_states(tmp_path)
    assert [(ln.state, ln.osm_id) for ln in lines] == [
        ("rhode-island", "10"), ("rhode-island", "11"), ("massachusetts", "20")]


def test_enrich_ranks_every_row_in_the_builders_order(tmp_path):
    lines, shp = _two_states(tmp_path)
    db = tmp_path / "rivers.sqlite"
    _simulate_builder(shp, db)
    counts = make_rivers.enrich(db, lines, [1, 2, 3])
    con = sqlite3.connect(db)
    rows = con.execute("SELECT fclass, rank, width_m FROM highway_lines ORDER BY id").fetchall()
    # massachusetts' shapefile is read first, so its line is row 1.
    assert rows == [("river", 3, None), ("river", 1, None), ("canal", 2, None)]
    assert counts == {1: 1, 2: 1, 3: 1}


def test_enrich_refuses_rows_that_do_not_match_the_lines(tmp_path):
    lines, shp = _two_states(tmp_path)
    db = tmp_path / "rivers.sqlite"
    _simulate_builder(shp, db)
    con = sqlite3.connect(db)
    con.execute("UPDATE highway_lines SET verts = ? WHERE id = 2",
                (struct.pack("<4f", 0, 0, 1, 1),))
    con.commit()
    con.close()
    with pytest.raises(BuildError, match="does not match"):
        make_rivers.enrich(db, lines, [1, 2, 3])
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(highway_lines)")}
    assert "rank" not in cols                    # nothing written


def test_enrich_refuses_a_row_count_mismatch(tmp_path):
    lines, shp = _two_states(tmp_path)
    db = tmp_path / "rivers.sqlite"
    _simulate_builder(shp, db)
    with pytest.raises(BuildError, match="wrote 3 lines for 2"):
        make_rivers.enrich(db, lines[:2], [1, 2])


def test_build_rivers_refuses_a_state_dir_without_its_shapefile(tmp_path):
    (tmp_path / "texas").mkdir()
    with pytest.raises(BuildError, match="texas"):
        build_rivers(tmp_path, tmp_path / "out.sqlite")
