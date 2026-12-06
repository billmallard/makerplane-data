# SPDX-License-Identifier: Apache-2.0
"""Position defects injected into a copy of an airspace pack, for ASP-004
(AER-7408): the mutations QA ran on the 2612 build (docs/pack_report.md,
"The airspace catalogue: QA review (AER-7394)").

Each rewrites only ``geometry``, as QA's did; ``properties_json`` keeps the
source vertices verbatim, which is why ASP-004 reads FAACIFP18 instead.
The tests run them on the fixture pack; the 2612 record in
docs/pack_report.md came from running them on a full cycle build:

    python -m tests.asp_mutations PACK FAACIFP18_DIR AIRPORTS_PACK
"""

import json
import sqlite3
import sys
from pathlib import Path

#: One degree of latitude is 60 NM, so 0.1 degrees is the 6 NM of QA's
#: sensitivity case.
SIX_NM_DEG = 0.1


def _rewrite(pack: Path, fn, where: str = "1") -> int:
    con = sqlite3.connect(str(pack))
    try:
        rows = con.execute(f"SELECT id, geometry FROM airspaces WHERE {where}").fetchall()
        for rid, geom in rows:
            g = json.loads(geom)
            g["coordinates"] = [fn(ring) for ring in g["coordinates"]]
            con.execute("UPDATE airspaces SET geometry = ? WHERE id = ?",
                        (json.dumps(g, separators=(",", ":")), rid))
        con.commit()
    finally:
        con.close()
    return len(rows)


def flip_longitude_sign(pack: Path) -> int:
    """Every longitude's sign flipped (west to east)."""
    return _rewrite(pack, lambda ring: [[-x, y] for x, y in ring])


def shift_north(pack: Path, degrees: float = 0.5) -> int:
    """Every sector moved ``degrees`` north."""
    return _rewrite(pack, lambda ring: [[x, y + degrees] for x, y in ring])


def mirror_east_west(pack: Path) -> int:
    """Every ring mirrored east-west about its own centre (the middle of
    its longitude extent)."""
    def mirror(ring):
        c = (min(p[0] for p in ring) + max(p[0] for p in ring)) / 2
        return [[2 * c - x, y] for x, y in ring]
    return _rewrite(pack, mirror)


def shift_one_airspace(pack: Path, ident: str, degrees: float = SIX_NM_DEG) -> int:
    """Every sector of one airspace (row id up to the sector letter, e.g.
    ``cifp-UC-K2-A-KSBA``) moved ``degrees`` north."""
    return _rewrite(pack, lambda ring: [[x, y + degrees] for x, y in ring],
                    where=f"id LIKE '{ident}-%'")


def rename_row(pack: Path, row_id: str, suffix: str = " ") -> None:
    """Append ``suffix`` to one row's id: a builder whose id format drifted
    from the one ASP-004 rebuilds (QA's review of #310)."""
    con = sqlite3.connect(str(pack))
    try:
        assert con.execute("UPDATE airspaces SET id = id || ? WHERE id = ?",
                           (suffix, row_id)).rowcount == 1
        con.commit()
    finally:
        con.close()


MUTATIONS = {
    "every longitude's sign flipped": flip_longitude_sign,
    "every sector moved 0.5 degrees north": shift_north,
    "every ring mirrored east-west about its own centre": mirror_east_west,
}


def main(argv=None) -> int:
    from packtools import report
    pack, inputs, airports, *ident = (argv or sys.argv[1:])
    ident = ident[0] if ident else "cifp-UC-K2-A-KSBA"
    work = Path(pack).with_suffix(".mut.pack")
    cases = dict(MUTATIONS)
    cases[f"{ident} moved 6 NM north"] = lambda p: shift_one_airspace(p, ident)
    for name, fn in [("unmutated", lambda p: 0), *cases.items()]:
        work.write_bytes(Path(pack).read_bytes())
        n = fn(work)
        rec = report.build_report(work, origin="federal", first_edition=True, inputs=inputs,
                                  airports=airports, probe=False)
        c = next(c for c in rec["checks"] if c["id"] == "ASP-004")
        print(f"| {name} | {n:,} | {c['status']} | {c['measured']} |")
    work.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
