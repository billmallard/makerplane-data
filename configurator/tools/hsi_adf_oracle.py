#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
"""AER-7024 (ADF2 twin of pyEfis#629, pyEfis PR #675 and its label follow-up,
Bill 2026-12-01: OFF reads "n ADF OFF", ident alpha 205): drive the REAL pyEfis
HSI through each bearing-pointer preview state the editor offers, and dump
what it drew.

Each case builds the widget with both pointers enabled and a
bearing1_source / bearing2_source pair, then steps the pointers on with real
taps (the BRG tab under top_panel, a corner label elsewhere) until the tab
state is BOTH, as tools/render_hsi_adf_evidence.py does in pyEfis. A stand-in
for fix-gateway's select routes BRGn from its BRGnSRC (VOR1BRG, VOR2BRG or
ADF1BRG), with ADF1BRG failed in ANT and OFF and bad with no station.

The scene is the editor preview's (buildHSI): heading 87, CDI on GPS, VOR1 at
30, VOR2 at 250, and the ADF at 95. The NDB lookup is a stub that knows one
station, HGT on 209 kHz, because the twin only needs "an ident or none"; the
real lookup is pinned by pyEfis's own tests.

Per case and pointer it records each corner-label drawText (text and pen
RGBA, through a proxy painter handed to the widget's own
_draw_bearing_corner_label), whether the needle is drawn (_bearing_visible)
and, when it is, its on-screen angle (_bearing_angle_deg). Heading-up only: pyEfis HSIO1 (#696) removed the HSI's
orientation option and arc view, so the twin's arc branch has no device
to check against; HSIO1b removes it from the editor.

    QT_QPA_PLATFORM=offscreen PYEFIS=/path/to/pyEfis \\
      python3 tools/hsi_adf_oracle.py test/fixtures/hsi_adf_pyefis.json

With --grab DIR it instead saves the widget's grab for the evidence cases
(bearing2_source adf1, top_panel, the four editor states) as DIR/<state>_<orientation>.png, for docs/images/aer-7024.
"""

import json
import os
import subprocess
import sys
import time

PYEFIS = os.environ["PYEFIS"]
sys.path.insert(0, PYEFIS)
sys.path.insert(0, os.path.join(PYEFIS, "src"))

from tools import render_instrument as ri  # noqa: E402  (installs the mock FIX db)

import pyavtools.fix as fix  # noqa: E402
from PyQt6.QtCore import QPoint, Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

SIZE = 425
HEAD, VOR1, VOR2, ADF = 87.0, 30.0, 250.0, 95.0

#: (state, ADF1MODE, ADF1FREQ or None for unknown, ADF1BRG bad, ADF1BRG,
#: ADF1BRG failed in ANT and OFF). The names are the editor's
#: HSI_BRG_PREVIEWS keys, plus nofreq (ADF1FREQ failed), two with the NDB
#: behind (250, the needle's tail up), and ANT and OFF with ADF1BRG's flags
#: clean: the mode alone hides the needle.
STATES = (
    ("on", 2, 209.0, False, ADF, True),
    ("nostation", 2, 400.0, True, ADF, True),
    ("ant", 1, 209.0, False, ADF, True),
    ("off", 0, 209.0, False, ADF, True),
    ("nofreq", 2, None, False, ADF, True),
    ("on_aft", 2, 209.0, False, 250.0, True),
    ("ant_aft", 1, 209.0, False, 250.0, True),
    ("off_aft", 0, 209.0, False, 250.0, True),
    ("ant_flagless", 1, 209.0, False, ADF, False),
    ("off_flagless", 0, 209.0, False, ADF, False),
)
SOURCES = (("vor1", "adf1"), ("adf1", "vor2"), ("adf1", "adf1"), ("vor1", "vor2"))
LAYOUTS = ("top_panel", "corners", "split", "none")
ORIENTATIONS = ("heading_up",)


class _StubNdb:
    def __init__(self, path):
        self.path = path

    def ident(self, freq, lat, lon):
        return "HGT" if abs(freq - 209.0) < 0.25 else ""


class _Rec:
    """A proxy over the real QPainter that records setPen/drawText."""

    def __init__(self, c, out):
        self._c, self._out, self._pen = c, out, None

    def setPen(self, pen):
        self._pen = pen.color()
        return self._c.setPen(pen)

    def drawText(self, *a):
        p = self._pen
        self._out.append({"text": a[-1], "rgba": [p.red(), p.green(), p.blue(), p.alpha()]})
        return self._c.drawText(*a)

    def __getattr__(self, k):
        return getattr(self._c, k)


def _settle(app, n=30):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def _define(key, val, lo, hi, dtype="float"):
    fix.db.define_item(key, key, dtype, lo, hi, "", 50000, "")
    fix.db.set_value(key, val)
    it = fix.db.get_item(key)
    it.bad = it.fail = it.old = False
    return it


def _seed(mode, freq, adf_brg):
    for key, val in (("HEAD", HEAD), ("HEADBUG", 50.0), ("COURSE", 110.0),
                     ("NAVSRC", 2.0), ("NAVTYPE", 0.0), ("CDI", 0.3),
                     ("GSI", -0.2), ("TOFROM", 1.0), ("TRACK", 78.0),
                     ("CDIV", 1.0), ("GSV", 1.0),
                     ("VOR1BRG", VOR1), ("VOR2BRG", VOR2), ("ADF1BRG", adf_brg),
                     ("BRG1", 0.0), ("BRG2", 0.0)):
        _define(key, val, -1.0 if key in ("CDI", "GSI") else 0.0, 359.9)
    _define("BRG1SRC", 2.0, 0.0, 4.0)
    _define("BRG2SRC", 2.0, 0.0, 4.0)
    it = _define("ADF1FREQ", 209.0 if freq is None else freq, 190.0, 1799.5)
    it.fail = freq is None
    _define("ADF1MODE", mode, 0, 3, dtype="int")
    _define("LAT", 36.1, -90.0, 90.0)
    _define("LONG", -121.4, -180.0, 180.0)


def _route(adf_bad, mode, fail_off):
    src = {0.0: "VOR1BRG", 1.0: "VOR2BRG", 4.0: "ADF1BRG"}
    for n in (1, 2):
        sel = fix.db.get_item("BRG%dSRC" % n).value
        if sel not in src:
            continue
        fix.db.set_value("BRG%d" % n, fix.db.get_item(src[sel]).value)
        it = fix.db.get_item("BRG%d" % n)
        it.old = False
        it.bad = adf_bad if src[sel] == "ADF1BRG" else False
        it.fail = fail_off and src[sel] == "ADF1BRG" and mode in (0, 1)


def _tap(h, rect):
    x, y, w, hh = rect
    QTest.mouseClick(h.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(int(x + w * 0.5), int(y + hh * 0.5)))


def render(app, opts, state, grab=None):
    from pyefis.instruments.hsi import HSI

    _name, mode, freq, bad, adf_brg, fail_off = state
    _seed(mode, freq, adf_brg)
    host = QWidget()
    host.resize(SIZE, SIZE)
    h = HSI(host, cdi_enabled=True, gsi_enabled=True,
            font_family="DejaVu Sans Condensed")
    for k, v in dict(heading_bug_enabled=True, track_indicator_enabled=True,
                     source_auto_color=True, bearing1_enabled=True,
                     bearing2_enabled=True, **opts).items():
        setattr(h, k, v)
    h.setGeometry(0, 0, SIZE, SIZE)
    host.show()
    _settle(app, 40)
    h.viewport().repaint()
    _settle(app, 10)
    for _ in range(4):                         # NONE -> BRG 1 -> BRG 2 -> BOTH
        if h._bearing_tab_label() == "BOTH":
            break
        rect = h._brg_tab_rect if h.readout_layout == "top_panel" else next(
            r for r in (h._brg_label_rect[1], h._brg_label_rect[2]) if r is not None)
        _tap(h, rect)
        _route(bad, mode, fail_off)
        h.viewport().repaint()
        _settle(app, 10)
    assert h._bearing_tab_label() == "BOTH", h._bearing_tab_label()

    drawn = {1: [], 2: []}
    orig = h._draw_bearing_corner_label

    def spy(c, n, txt, invalid):
        return orig(_Rec(c, drawn[n]), n, txt, invalid)

    h._draw_bearing_corner_label = spy
    h.viewport().repaint()
    _settle(app, 10)
    out = {}
    for n in (1, 2):
        needle = h._bearing_visible(n)
        # On-screen needle angle, deg clockwise from the lubber, when drawn:
        # pins which bearing an ADF pointer follows.
        out[str(n)] = {"label": drawn[n], "needle": bool(needle),
                       "angle": round(h._bearing_angle_deg(n), 6) if needle else None,
                       "src": int(round(fix.db.get_item("BRG%dSRC" % n).value))}
    if grab:
        host.setStyleSheet("background: black")
        host.grab().save(grab)
    host.close()
    return out


def main(path, grab_dir=None):
    app = QApplication.instance() or QApplication(sys.argv[:1])
    ri._load_fonts()
    ri._setup_fix()
    import pyefis.hmi as hmi
    if hmi.actions is None:
        hmi.initialize({})
    from pyefis.screens import instrument_table
    real_lookup = instrument_table.lookup
    instrument_table.lookup = lambda name: _StubNdb if name == "ndb_ident" else real_lookup(name)

    if grab_dir:
        os.makedirs(grab_dir, exist_ok=True)
        for st in STATES[:4]:
            for orientation in ORIENTATIONS:
                opts = dict(bearing1_source="vor1", bearing2_source="adf1",
                            readout_layout="top_panel", orientation=orientation,
                            navaid_db_path="navaids.sqlite")
                render(app, opts, st, os.path.join(grab_dir, "%s_%s.png" % (st[0], orientation)))
        return
    cases = []
    for s1, s2 in SOURCES:
        for layout in LAYOUTS:
            for orientation in ORIENTATIONS:
                for nav in ("navaids.sqlite", ""):
                    for st in STATES:
                        opts = dict(bearing1_source=s1, bearing2_source=s2,
                                    readout_layout=layout, orientation=orientation)
                        if nav:
                            opts["navaid_db_path"] = nav
                        cases.append({"options": opts, "state": st[0],
                                      "pointers": render(app, opts, st)})
    rev = subprocess.run(["git", "-C", PYEFIS, "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    with open(path, "w") as f:
        json.dump({"pyefis_commit": rev, "size": SIZE, "cases": cases}, f, indent=1, sort_keys=True)
        f.write("\n")
    print("%d cases from pyEfis %s -> %s" % (len(cases), rev[:12], path))


if __name__ == "__main__":
    if sys.argv[1] == "--grab":
        main(None, sys.argv[2])
    else:
        main(sys.argv[1])
