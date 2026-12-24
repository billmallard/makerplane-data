#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
"""AER-8718 (twin of pyEfis#953, RND1a): render the REAL pyEfis HSI with
`readout_layout: inside` and dump where it put every readout.

The widget is built at the editor preview's sample pose (heading 87, bug 50,
course 110, CDI on GPS) and painted once with the hsi module's QPainter
swapped for a recording subclass, so the dump is what the widget drew, not
a reading of its source:

- `<name>.png`, the widget grab (square, so it lines up with the twin's
  0..100 viewBox);
- `hsi_inside_oracle.json`: per config, the rose (cx, cy, r), every rounded
  readout box (rect, corner radius, fill alpha, border colour and width) and
  every text the widget drew (its string, centre x, baseline y, pixel size,
  bold, colour), all in 0..100 viewBox units.

A rect-form drawText (the boxes' label and value) is reduced to the point Qt
draws it at: AlignHCenter|AlignVCenter puts the baseline at
rect top + (rect height - font height) / 2 + ascent.

    QT_QPA_PLATFORM=offscreen PYEFIS=/path/to/pyEfis \\
      python3 tools/hsi_inside_oracle.py OUTDIR [SIZE]

SIZE defaults to 425, where the widget's fontSize (15 px) is the twin's
FS (44 / 12.5 viewBox units).
"""

import json
import os
import sys
import time

PYEFIS = os.environ["PYEFIS"]
sys.path.insert(0, PYEFIS)
sys.path.insert(0, os.path.join(PYEFIS, "src"))

from tools import render_instrument as ri  # noqa: E402  (installs the mock FIX db)

import pyavtools.fix as fix  # noqa: E402
from PyQt6.QtCore import QRectF  # noqa: E402
from PyQt6.QtGui import QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

# (name, options, pointers on). Pointers on is the editor's "Preview bearing
# pointers as" control turning both on; off is the panel at boot.
CONFIGS = (
    ("inside", dict(readout_layout="inside"), False),
    ("inside_brg12_boot", dict(readout_layout="inside", bearing1_enabled=True,
                               bearing2_enabled=True), False),
    ("inside_brg12_on", dict(readout_layout="inside", bearing1_enabled=True,
                             bearing2_enabled=True), True),
    ("inside_brg2_boot", dict(readout_layout="inside", bearing2_enabled=True), False),
    ("inside_colours", dict(readout_layout="inside", heading_bug_color="#ffaa00",
                            course_color="#00ff00", fg_color="#ffff80"), False),
)


def _settle(app, n=30):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def _seed():
    # The editor preview's sample values (buildHSI).
    for key, val in (("HEAD", 87.0), ("HEADBUG", 50.0), ("COURSE", 110.0),
                     ("NAVSRC", 2.0), ("NAVTYPE", 0.0), ("CDI", 0.3),
                     ("GSI", -0.2), ("TOFROM", 1.0), ("TRACK", 78.0),
                     ("BRG1", 30.0), ("BRG2", 250.0),
                     ("BRG1SRC", 0.0), ("BRG2SRC", 1.0),
                     ("CDIV", 1.0), ("GSV", 1.0)):
        hi = 3.0 if key in ("NAVSRC", "NAVTYPE", "BRG1SRC", "BRG2SRC",
                            "TOFROM", "CDIV", "GSV") else 359.9
        lo = -1.0 if key in ("CDI", "GSI") else 0.0
        fix.db.define_item(key, key, "float", lo, hi, "deg", 50000, "")
        fix.db.set_value(key, val)
        it = fix.db.get_item(key)
        it.bad = it.fail = it.old = False


class Rec(QPainter):
    """Records rounded rects and text, in widget pixels."""
    log = None

    def drawRoundedRect(self, *a):
        if Rec.log is not None and isinstance(a[0], QRectF):
            r = a[0]
            Rec.log["boxes"].append({
                "rect": [r.x(), r.y(), r.width(), r.height()], "radius": a[1],
                "fill_alpha": round(self.brush().color().alphaF(), 4),
                "stroke": self.pen().color().name(), "w": self.pen().widthF()})
        return super().drawRoundedRect(*a)

    def drawText(self, *a):
        if Rec.log is not None:
            fm = self.fontMetrics()
            f = self.font()
            ent = None
            if len(a) == 3 and isinstance(a[2], str) and not isinstance(a[0], QRectF):
                x, y, s = float(a[0]), float(a[1]), a[2]
                ent = {"text": s, "cx": x + fm.horizontalAdvance(s) / 2.0, "y": y}
            elif len(a) == 3 and isinstance(a[0], QRectF) and isinstance(a[2], str):
                r, s = a[0], a[2]
                ent = {"text": s, "cx": r.x() + r.width() / 2.0,
                       "y": r.y() + (r.height() - fm.height()) / 2.0 + fm.ascent()}
            if ent is not None and ent["text"]:
                ent.update(px=f.pixelSize(), bold=f.bold(),
                           color=self.pen().color().name(),
                           alpha=round(self.pen().color().alphaF(), 4))
                Rec.log["texts"].append(ent)
        return super().drawText(*a)


def _scale(log, k):
    for b in log["boxes"]:
        b["rect"] = [v * k for v in b["rect"]]
        b["radius"] *= k
        b["w"] *= k
    for t in log["texts"]:
        t["cx"] *= k
        t["y"] *= k
        t["size"] = t["px"] * k
    return log


def render(app, size, opts, on):
    import pyefis.instruments.hsi as hsimod
    from pyefis.instruments.hsi import HSI

    _seed()
    host = QWidget()
    host.setStyleSheet("background: black")
    host.resize(size, size)
    h = HSI(host, cdi_enabled=True, gsi_enabled=True,
            font_family="DejaVu Sans Condensed")
    for k, v in dict(heading_bug_enabled=True, track_indicator_enabled=True,
                     source_auto_color=True, **opts).items():
        setattr(h, k, v)
    h.setGeometry(0, 0, size, size)
    host.show()
    _settle(app, 50)
    if on:
        for n in (1, 2):
            if getattr(h, "bearing%d_enabled" % n, False):
                h._brgOn[n] = True
    assert h.readout_layout == "inside"

    log = {"boxes": [], "texts": []}
    orig = hsimod.QPainter
    hsimod.QPainter = Rec
    Rec.log = log
    try:
        h.viewport().repaint()
        _settle(app)
    finally:
        Rec.log = None
        hsimod.QPainter = orig
    img = host.grab().toImage()
    k = 100.0 / size
    out = {"font_size": h.fontSize,
           "rose": {"cx": h.cx * k, "cy": h.cy * k, "r": h.r * k},
           **_scale(log, k)}
    host.close()
    return img, out


def main(outdir, size):
    os.makedirs(outdir, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    ri._load_fonts()
    ri._setup_fix()
    import pyefis.hmi as hmi
    if hmi.actions is None:
        hmi.initialize({})
    dump = {"size": size, "configs": {}}
    for name, opts, on in CONFIGS:
        img, out = render(app, size, opts, on)
        img.save(os.path.join(outdir, "%s.png" % name))
        dump["configs"][name] = {"options": opts, "pointers_on": on, **out}
    with open(os.path.join(outdir, "hsi_inside_oracle.json"), "w") as f:
        json.dump(dump, f, indent=1, sort_keys=True)
        f.write("\n")
    print("%d configs at %d px -> %s" % (len(CONFIGS), size, outdir))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 425)
