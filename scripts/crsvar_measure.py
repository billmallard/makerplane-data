# SPDX-License-Identifier: Apache-2.0
"""Which variation explains the coded final approach courses (CRSVAR1).

Prints every number quoted in docs/course_variation.md. For every approach
whose common route ends in a ``CF`` to a runway fix more than 2 nm from the
fix before it, the true course of the line between the two fixes (the
great-circle course arriving at the runway) is compared with the coded
magnetic course. The variation that course implies, coded less true,
positive west, is then compared with three candidates:

- the 2027.0 World Magnetic Model at the midpoint of the line (what
  fix-gateway and pyEfis apply today, at the airplane);
- the airport's Magnetic Variation (``airport_variation``, PA 5.39);
- the leg's recommended navaid's Station Declination
  (``legs.recd_navaid_variation``, 5.66 of the localizer or VOR).

    python3 scripts/crsvar_measure.py procedures.pack \\
        [--wmm tests/fixtures/magmodel/WMM2025COF.zip] [--epoch 2027.0]

The pack is a ``procedures`` build of one CIFP cycle
(``packtools.build.procedures.build_procedures``).
"""

from __future__ import annotations

import argparse
import math
import sqlite3
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packtools import magmodel  # noqa: E402
from packtools.geo import great_circle_nm  # noqa: E402

MIN_NM = 2.0


def _course_in(a: tuple[float, float], b: tuple[float, float]) -> float:
    """True course arriving at ``b`` along the great circle from ``a``."""
    la1, lo1, la2, lo2 = map(math.radians, (b[0], b[1], a[0], a[1]))
    d = lo2 - lo1
    back = math.degrees(math.atan2(
        math.sin(d) * math.cos(la2),
        math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(d)))
    return (back + 180.0) % 360.0


def _wrap(x: float) -> float:
    return (x + 180.0) % 360.0 - 180.0


def finals(con: sqlite3.Connection):
    """One row per qualifying approach, in pack order."""
    airport_var = dict(con.execute("SELECT airport, variation FROM airport_variation"))
    rows = con.execute(
        "SELECT p.airport, p.ident, t.id, l.seq, l.path_term, l.fix_id, l.fix_lat, l.fix_lon, "
        "l.course, l.fix_type, l.recd_navaid, l.recd_navaid_variation "
        "FROM procedures p JOIN transitions t ON t.proc_id = p.id "
        "JOIN legs l ON l.transition_id = t.id "
        "WHERE p.kind = 'approach' AND t.ident IS NULL ORDER BY p.id, t.id, l.seq").fetchall()
    seen: set[tuple[str, str]] = set()
    prev = None
    for r in rows:
        (airport, ident, tid, _seq, pt, fix, lat, lon, course, ftype, navaid, nvar) = r
        if (prev is not None and prev[2] == tid and (airport, ident) not in seen
                and ftype == "runway" and pt == "CF" and course is not None):
            seen.add((airport, ident))
            if prev[6] is not None:
                a, b = (prev[6], prev[7]), (lat, lon)
                d = great_circle_nm(a, b)
                if d > MIN_NM:
                    true = _course_in(a, b)
                    yield dict(airport=airport, ident=ident, prev=prev[5], fix=fix, nm=d,
                               course=course, true=true, implied=_wrap(course - true),
                               mid=((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
                               airport_var=airport_var.get(airport), navaid=navaid,
                               navaid_var=nvar)
        prev = r


def _q(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def _line(name: str, errs: list[float]) -> str:
    a = [abs(e) for e in errs]
    if not a:
        return f"  {name:34s} n=0"
    return (f"  {name:34s} n={len(a):5d}  median {_q(a, .5):4.2f}  p90 {_q(a, .9):4.2f}  "
            f"p99 {_q(a, .99):5.2f}  >1 deg {sum(x > 1 for x in a):4d}  "
            f">2 deg {sum(x > 2 for x in a):4d}  max {max(a):4.1f}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pack")
    ap.add_argument("--wmm", default=str(Path(__file__).resolve().parents[1]
                                         / "tests/fixtures/magmodel/WMM2025COF.zip"))
    ap.add_argument("--epoch", type=float, default=2027.0)
    args = ap.parse_args(argv)

    with zipfile.ZipFile(args.wmm) as z:
        cof = next(n for n in z.namelist() if n.endswith(".COF"))
        model = magmodel.Model(z.read(cof).decode("ascii"))
    con = sqlite3.connect(args.pack)
    cycle = con.execute("SELECT cycle FROM procedures LIMIT 1").fetchone()[0]
    rows = list(finals(con))
    for r in rows:
        r["wmm"] = -model.declination(r["mid"][0], r["mid"][1], 0.0, args.epoch)
        r["e_wmm"] = r["implied"] - r["wmm"]
        r["e_apt"] = None if r["airport_var"] is None else r["implied"] - r["airport_var"]
        r["e_nav"] = None if r["navaid_var"] is None else r["implied"] - r["navaid_var"]

    print(f"cycle {cycle}: {len(rows)} approaches whose final is a CF of more than "
          f"{MIN_NM:g} nm to the runway")
    print("|coded course - (true course + variation)|, degrees:")
    print(_line(f"WMM {args.epoch:g} at the final", [r["e_wmm"] for r in rows]))
    print(_line("airport (PA 5.39)", [r["e_apt"] for r in rows if r["e_apt"] is not None]))
    print(f"  airport variation NULL on {sum(r['e_apt'] is None for r in rows)}")

    # A US localizer ident is four characters starting with I (IHKY); a VOR's is three.
    for r in rows:
        nav = r["navaid"] or ""
        r["via"] = (None if r["e_nav"] is None
                    else "loc" if len(nav) == 4 and nav.startswith("I") else "vor")
    loc = [r for r in rows if r["via"] == "loc"]
    vor = [r for r in rows if r["via"] == "vor"]
    other = [r for r in rows if r["e_nav"] is None]
    for name, sub in (("localizer as the recommended navaid", loc),
                      ("VOR as the recommended navaid", vor),
                      ("no VOR or localizer declination", other)):
        print(f"{name} ({len(sub)}):")
        print(_line(f"WMM {args.epoch:g}", [r["e_wmm"] for r in sub]))
        print(_line("airport", [r["e_apt"] for r in sub if r["e_apt"] is not None]))
        if sub is not other:
            print(_line("navaid declination", [r["e_nav"] for r in sub]))
            same = sum(r["navaid_var"] == r["airport_var"] for r in sub)
            print(f"  navaid declination equals the airport's on {same} of {len(sub)}")

    best = [r["e_nav"] if r["via"] == "vor" else r["e_apt"] for r in rows]
    print(_line("airport, or the VOR's on a VOR final", [e for e in best if e is not None]))
    first = [r["e_nav"] if r["e_nav"] is not None else r["e_apt"] for r in rows]
    print(_line("navaid's declination, else airport", [e for e in first if e is not None]))

    def show(r):
        nav = "-" if r["navaid_var"] is None else f"{r['navaid_var']:+.1f}"
        apt = "-" if r["airport_var"] is None else f"{r['airport_var']:+.1f}"
        return (f"  {r['airport']} {r['ident']:6s} {r['prev']:>5s}->{r['fix']:5s} "
                f"{r['nm']:4.1f} nm  coded {r['course']:5.1f}  true {r['true']:5.1f}  "
                f"implied {r['implied']:+5.1f}  airport {apt}  "
                f"{(r['navaid'] or '-'):4s} {nav}  WMM {r['wmm']:+5.1f}")
    for r in rows:
        if r["airport"] == "KHKY":
            print("KHKY:\n" + show(r))
    print("largest residual against the navaid's declination, else the airport's:")
    ranked = sorted((r for r in rows if r["e_apt"] is not None),
                    key=lambda r: -abs(r["e_nav"] if r["e_nav"] is not None else r["e_apt"]))
    for r in ranked[:12]:
        print(show(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
