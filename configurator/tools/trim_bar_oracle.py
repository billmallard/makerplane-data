# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-9162 (TRIMIND1, pyEfis#1019 / #1048, docs/trim_indicator.md there):
# record what the REAL pyEfis bar gauges paint in `bar_style: trim`, as the
# fixture the editor's trim twin is tested against
# (test/fixtures/trim_bar_pyefis.json). Nothing here re-types a pyEfis
# formula: each widget is built, its options go through the screen builder's
# own apply_options, its key's range and takeoff aux through setAuxData, and
# a QPainter subclass swapped in for the module's QPainter records every
# rect, polygon, line and text the paint draws, with the brush, pen and font
# in force at that moment.
#
#   PYEFIS=/path/to/pyEfis   # billmallard/pyEfis @ aer-9146/trimind1 (e59504a) or later
#   QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src \
#       python3 tools/trim_bar_oracle.py > test/fixtures/trim_bar_pyefis.json
#
# With --render OUT.png it instead saves the device half of the PR evidence:
# every state tools/trim_bar_capture.mjs draws through the twin, drawn by the
# real widgets, in the same order and at the same sizes (STATES below). With
# --states it prints those states as JSON, the capture's input.

import json
import os
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QFont, QFontInfo, QImage, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv[:1])

from pyefis.instruments.gauges import horizontalBar, verticalBar  # noqa: E402
from pyefis.screens.screenbuilder_options import apply_options  # noqa: E402

TYPES = {"vertical_bar_gauge": (verticalBar, "VerticalBar"),
         "horizontal_bar_gauge": (horizontalBar, "HorizontalBar")}
# The trim keys' range in fix-gateway (database/trims.yaml): -100 to 100.
KEY_RANGE = (-100, 100)


def _rgba(c):
    c = QColor(c)
    return [c.red(), c.green(), c.blue(), c.alpha()]


def _r(x):
    return round(float(x), 6)


class Recorder(QPainter):
    """A QPainter that records each draw with the state in force."""
    ops = None

    def _brush(self):
        b = self.brush()
        return None if b.style() == Qt.BrushStyle.NoBrush else _rgba(b.color())

    def _pen(self):
        p = self.pen()
        if p.style() == Qt.PenStyle.NoPen:
            return None
        return {"rgba": _rgba(p.color()), "width": _r(p.widthF())}

    def drawRect(self, *a):
        r = QRectF(a[0])
        Recorder.ops.append({"op": "rect", "x": _r(r.x()), "y": _r(r.y()), "w": _r(r.width()),
                             "h": _r(r.height()), "fill": self._brush(), "pen": self._pen()})
        super().drawRect(*a)

    def drawPolygon(self, *a):
        poly = a[0]
        Recorder.ops.append({"op": "poly", "pts": [[_r(p.x()), _r(p.y())] for p in poly],
                             "fill": self._brush(), "pen": self._pen()})
        super().drawPolygon(*a)

    def drawLine(self, *a):
        p0, p1 = QPointF(a[0]), QPointF(a[1])
        Recorder.ops.append({"op": "line", "x1": _r(p0.x()), "y1": _r(p0.y()),
                             "x2": _r(p1.x()), "y2": _r(p1.y()), "pen": self._pen()})
        super().drawLine(*a)

    def drawText(self, *a):
        r, text = QRectF(a[0]), a[1]
        align = int(a[2].alignment().value) if len(a) > 2 else 0
        f = self.font()
        Recorder.ops.append({"op": "text", "x": _r(r.x()), "y": _r(r.y()), "w": _r(r.width()),
                             "h": _r(r.height()), "text": text, "align": align,
                             "px": f.pixelSize(), "family": QFontInfo(f).family(),
                             "pen": self._pen()})
        super().drawText(*a)


def build(itype, w, h, options, pose):
    """The widget as the screen builder leaves it, then the key's state."""
    mod, cls = TYPES[itype]
    widget = getattr(mod, cls)(min_size=False)

    class Screen:
        instruments = [widget]
        encoder_list = []
    apply_options(Screen, 0, {"type": itype, "options": dict(options)})
    widget.lowRange, widget.highRange = KEY_RANGE
    band = pose.get("band")
    widget.setAuxData({"takeoffLow": band[0], "takeoffHigh": band[1]} if band else {})
    flag = pose.get("flag")
    if flag in ("bad", "old", "fail"):
        setattr(widget, flag, True)
    widget.setColors()
    widget.setValue(pose.get("value", 0))
    widget.resize(w, h)
    widget.resizeEvent(None)
    return widget


def record(itype, w, h, options, pose):
    widget = build(itype, w, h, options, pose)
    mod = TYPES[itype][0]
    real = mod.QPainter
    Recorder.ops = []
    mod.QPainter = Recorder
    try:
        widget.grab()
    finally:
        mod.QPainter = real
    return Recorder.ops


# Sizes: the bench layout's (pitch 96x353, roll/yaw 250x98: 10x36 and 26x10
# cells of 1920x1080 on the 200x110 grid) and a smaller and larger of each.
V_SIZES = [(96, 353), (60, 210), (130, 460)]
H_SIZES = [(250, 98), (170, 62), (330, 120)]
V_OPTS = [
    {"name": "TRIM", "bar_style": "trim", "high_label": "UP", "low_label": "DN",
     "show_value": False, "show_units": False},
    {"name": "TRIM", "bar_style": "trim", "high_label": "UP", "low_label": "DN"},
    {"name": "", "bar_style": "trim", "show_value": False, "show_units": False},
    {"name": "PITCH", "bar_style": "trim", "high_label": "NOSE UP",
     "show_value": True, "show_units": False, "decimal_places": 0},
]
H_OPTS = [
    {"name": "ROLL", "bar_style": "trim", "high_label": "R", "low_label": "L",
     "show_value": False, "show_units": False},
    {"name": "YAW", "bar_style": "trim", "high_label": "R", "low_label": "L",
     "decimal_places": 0, "show_units": False},
    {"name": "RUD", "bar_style": "trim", "show_units": False},
]
POSES = [
    {"value": 0}, {"value": 40}, {"value": -60}, {"value": 20, "band": [10, 35]},
    {"value": 20, "band": [10, 35], "flag": "bad"},
    {"value": 20, "band": [10, 35], "flag": "old"},
    {"value": 20, "band": [10, 35], "flag": "fail"},
    {"value": 150}, {"value": -130, "band": [-140, -50]},
    {"value": 5, "band": [35, 10]}, {"value": 5, "band": [100, 120]},
    {"value": -12.5, "band": [-20, 0]},
]


def cases():
    out = []
    for itype, sizes, opts in (("vertical_bar_gauge", V_SIZES, V_OPTS),
                               ("horizontal_bar_gauge", H_SIZES, H_OPTS)):
        for (w, h) in sizes:
            for o in opts:
                for pose in POSES:
                    out.append((itype, w, h, o, pose))
        # Unbound (a removed tank reference, pyEfis#452) through apply_options.
        out.append((itype, sizes[0][0], sizes[0][1], {**opts[0], "unbound": True}, {"value": 0}))
    return out


# The evidence states, in the order states.png shows them (pyEfis
# docs/images/aer-9146/states.py), at the bench layout's sizes.
P_OPTS = {"name": "TRIM", "bar_style": "trim", "high_label": "UP", "low_label": "DN",
          "show_value": False, "show_units": False}
STATES = [
    ("vertical_bar_gauge", 96, 353, P_OPTS, {"value": 0}, "neutral"),
    ("vertical_bar_gauge", 96, 353, P_OPTS, {"value": 40}, "+40 nose up"),
    ("vertical_bar_gauge", 96, 353, P_OPTS, {"value": -60}, "-60 nose down"),
    ("vertical_bar_gauge", 96, 353, P_OPTS, {"value": 20, "band": [10, 35]}, "+20, takeoff 10 to 35"),
    ("vertical_bar_gauge", 96, 353, P_OPTS, {"value": 20, "band": [10, 35], "flag": "bad"}, "bad (suspect)"),
    ("vertical_bar_gauge", 96, 353, P_OPTS, {"value": 20, "band": [10, 35], "flag": "old"}, "old"),
    ("vertical_bar_gauge", 96, 353, P_OPTS, {"value": 20, "band": [10, 35], "flag": "fail"}, "failed"),
    ("horizontal_bar_gauge", 250, 98, {**P_OPTS, "name": "ROLL", "high_label": "R", "low_label": "L"},
     {"value": 50}, "roll +50"),
    ("horizontal_bar_gauge", 250, 98, {**P_OPTS, "name": "YAW", "high_label": "R", "low_label": "L"},
     {"value": -30, "band": [-20, 10]}, "yaw -30, takeoff -20 to 10"),
    ("horizontal_bar_gauge", 250, 98, {**P_OPTS, "name": "ROLL", "high_label": "R", "low_label": "L"},
     {"value": 0, "flag": "old"}, "roll old"),
]


def render(path):
    """The device half: each STATES widget on black, one row per type."""
    gap = 24
    verts = [s for s in STATES if s[0] == "vertical_bar_gauge"]
    horiz = [s for s in STATES if s[0] == "horizontal_bar_gauge"]
    W = max(len(verts) * (96 + gap), len(horiz) * (250 + gap)) + gap
    H = 10 + 353 + gap + 98 + 10
    img = QImage(W, H, QImage.Format.Format_RGB32)
    img.fill(QColor(0, 0, 0))
    p = QPainter(img)
    x = gap
    for itype, w, h, o, pose, _ in verts:
        build(itype, w, h, o, pose).render(p, QPoint(x, 10), flags=QWidget.RenderFlag.DrawChildren)
        x += w + gap
    x = gap
    for itype, w, h, o, pose, _ in horiz:
        build(itype, w, h, o, pose).render(p, QPoint(x, 10 + 353 + gap),
                                           flags=QWidget.RenderFlag.DrawChildren)
        x += w + gap
    p.end()
    img.save(path)


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--render":
        render(sys.argv[2])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "--states":
        # The evidence states as JSON, for tools/trim_bar_capture.mjs.
        json.dump([{"type": t, "w": w, "h": h, "options": o, "pose": p, "caption": c}
                   for t, w, h, o, p, c in STATES], sys.stdout, indent=1)
        sys.stdout.write("\n")
        return
    pyefis = os.environ.get("PYEFIS") or os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(verticalBar.__file__)))))
    try:
        commit = subprocess.run(["git", "-C", pyefis, "rev-parse", "HEAD"],
                                capture_output=True, text=True).stdout.strip()
    except OSError:
        commit = ""
    records = []
    for itype, w, h, o, pose in cases():
        records.append({"type": itype, "w": w, "h": h, "options": o, "pose": pose,
                        "ops": record(itype, w, h, o, pose)})
    probe = QFont("DejaVu Sans Condensed")
    # One record per line, so a regenerated fixture diffs case by case.
    # The three options as the schema pyEfis builds declares them, so the
    # twin check's BAR_STYLES test runs ahead of the dev schema fixture.
    from pyefis.editor.schema import build_schema
    spec = build_schema()["instruments"]
    schema_options = {t: {k: spec[t]["options"][k] for k in ("bar_style", "high_label", "low_label")}
                      for t in TYPES}
    head = {"pyefis_commit": commit, "key_range": list(KEY_RANGE),
            "font": QFontInfo(probe).family(), "schema_options": schema_options}
    out = sys.stdout
    out.write(json.dumps(head)[:-1] + ', "records": [\n')
    out.write(",\n".join(json.dumps(r, separators=(",", ":")) for r in records))
    out.write("\n]}\n")


if __name__ == "__main__":
    main()
