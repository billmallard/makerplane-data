# SPDX-License-Identifier: Apache-2.0
"""report-audit (BRF74): every live SQLite pack is re-checked against its
published record through the signed manifest; a number that does not
reproduce fails and is named, and what is not covered says why."""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from packtools import audit, packmeta, report, signing
from packtools.manifest import Manifest, PackEntry
from packtools.packmeta import PackMeta

BASE = "https://x"


def _airports_pack(path, cycle, n):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE airports (site_no TEXT PRIMARY KEY, icao TEXT NOT NULL, "
                "name TEXT, lat REAL NOT NULL, lon REAL NOT NULL, elev_ft REAL)")
    con.executemany("INSERT INTO airports VALUES (?, ?, 'x', 39.8, -104.6, 0)",
                    [(str(i), f"K{i:03d}") for i in range(n)])
    con.commit()
    con.close()
    packmeta.embed_sqlite(path, PackMeta(id="airports-conus", kind="navdata", cycle=cycle,
                                         attribution="FAA NASR (public domain)",
                                         license="LicenseRef-us-public-domain"))
    return Path(path)


class Site:
    """A fake CDN plus a signed manifest over what it serves."""

    def __init__(self, tmp_path):
        self.sk, self.pub = signing.generate_keypair()
        self.files: dict[str, bytes] = {}
        self.entries: list[PackEntry] = []
        self.src = tmp_path / "src"
        self.src.mkdir()

    def add(self, cycle, n, *, previous=None, edit=None, record=True):
        pack = _airports_pack(self.src / f"airports-conus-{cycle}.pack", cycle, n)
        rec = report.build_report(pack, probe=False, commit="0" * 40, previous=previous,
                                  first_edition=previous is None)
        if edit:
            edit(rec)
        body, raw = report.to_bytes(rec), pack.read_bytes()
        url = f"{BASE}/packs/airports-conus-{cycle}.pack"
        self.files[url] = raw
        e = PackEntry(id="airports-conus", kind="navdata", cycle=cycle, bytes=len(raw),
                      sha256=hashlib.sha256(raw).hexdigest(), url=url)
        if record:
            e.report_url = f"{BASE}/reports/airports-conus/{cycle}/report.json"
            e.report_sha256 = hashlib.sha256(body).hexdigest()
            self.files[e.report_url] = body
        self.entries.append(e)
        return rec

    def signed(self):
        m = Manifest.new("2026-12-11T00:00:00Z")
        for e in self.entries:
            m.upsert(e)
        raw = m.to_bytes()
        return raw, signing.sign(raw, self.sk), self.pub

    def http_get(self, url):
        return self.files[url]

    def download(self, url, dest):
        Path(dest).write_bytes(self.files[url])
        return dest

    def run(self, tmp_path, **kw):
        raw, sig, pub = self.signed()
        return audit.run(raw, sig, pub, tmp_path / "cache", http_get=self.http_get,
                         download=self.download, probe=False, log=lambda *a: None, **kw)


def test_a_faithful_record_reproduces_and_the_delta_checks_use_the_previous_record(tmp_path):
    s = Site(tmp_path)
    first = s.add("2612", 10)
    s.add("2613", 11, previous=first)
    a = s.run(tmp_path)
    assert not a.failed and not a.skipped
    assert [r.entry.cycle for r in a.covered] == ["2612", "2613"]
    newer = a.covered[1]
    assert newer.previous == "2612 record"
    assert "ROW-002" not in newer.not_here and newer.reproduced > 0
    assert not list((tmp_path / "cache").iterdir())       # packs deleted after the check


def _misreport_geo_001(rec):
    c = next(c for c in rec["checks"] if c["id"] == "GEO-001")
    c["measured"] = 7


def test_a_published_number_that_differs_fails_and_names_both_values(tmp_path):
    s = Site(tmp_path)
    s.add("2613", 10, edit=_misreport_geo_001)
    a = s.run(tmp_path)
    [r] = a.failed
    [m] = r.mismatches
    assert (m.check, m.published, m.here) == ("GEO-001", "pass: 7", "pass: 0")
    md = audit.summary_markdown(a)
    assert "| airports-conus | 2613 | GEO-001 | pass: 7 | pass: 0 |" in md
    assert audit.annotations(a) == [
        "::error title=airports-conus 2613 GEO-001::published pass: 7; here pass: 0"]


def test_a_table_count_that_differs_is_a_mismatch(tmp_path):
    s = Site(tmp_path)
    s.add("2613", 10, edit=lambda rec: rec["tables"]["airports"].update(rows=9))
    [r] = s.run(tmp_path).failed
    assert [(m.check, m.published, m.here) for m in r.mismatches] == [
        ("tables.airports", "9", "10")]


def test_a_report_that_does_not_match_the_signed_hash_is_an_error(tmp_path):
    s = Site(tmp_path)
    s.add("2613", 10)
    url = s.entries[0].report_url
    s.files[url] = s.files[url].replace(b'"pass"', b'"warn"', 1)
    [r] = s.run(tmp_path).failed
    assert "report_sha256" in r.error


def test_a_forged_manifest_is_refused_before_anything_is_fetched(tmp_path):
    s = Site(tmp_path)
    s.add("2613", 10)
    raw, sig, pub = s.signed()
    with pytest.raises(Exception):
        audit.run(raw.replace(b"2613", b"2614"), sig, pub, tmp_path / "c",
                  http_get=s.http_get, download=s.download, probe=False)


def test_what_is_not_covered_is_listed_with_its_reason(tmp_path):
    s = Site(tmp_path)
    s.add("2613", 10, record=False)
    for kind, cycle, size in (("terrain", "2024edr4", 5_000_000_000),
                              ("water", "2026q4r2", 3_051_786_240)):
        s.entries.append(PackEntry(id=f"{kind}-x", kind=kind, cycle=cycle, bytes=size,
                                   sha256="0" * 64, url=f"{BASE}/{kind}.pack",
                                   report_url=f"{BASE}/r.json", report_sha256="0" * 64))
    a = s.run(tmp_path)
    assert not a.covered
    why = {e.id: r for e, r in a.skipped}
    assert why == {"airports-conus": "no published report",
                   "terrain-x": "terrain is a zip pack, not a SQLite kind",
                   "water-x": "3.1 GB, over the 1 GB a hosted runner audits"}
    md = audit.summary_markdown(a)
    assert "### Skipped (3)" in md and "| water-x | 2026q4r2 | 3.1 GB" in md


def test_a_previous_edition_gone_from_the_manifest_is_said(tmp_path):
    s = Site(tmp_path)
    first = s.add("2612", 10)
    s.add("2613", 11, previous=first)
    del s.entries[0]
    [r] = s.run(tmp_path).covered
    assert r.previous == "2612 is no longer in the manifest"
    assert "ROW-002" in r.not_here and not r.mismatches
