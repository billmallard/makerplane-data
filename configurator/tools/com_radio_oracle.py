# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-7531 (TESS6d twin): dump what the REAL pyEfis com_radio
# (instruments/radio.ComRadio, pyEfis #752) paints, as the fixture the
# editor's twin (crGeom / crSvg in public/editor.html) is tested against.
#
# Each case builds the widget through pyEfis's builder (apply_preferences
# resolves the font, build_com_radio constructs it) and applies the options
# through apply_options, the device's own path. The schema `preview` block is
# turned into the COM contract's FIX values (preview_state below), fresh, so
# the widget reaches its look by its own logic. Paint calls are recorded by
# swapping the module's QPainter for a subclass that records each call and
# then paints it; no paint formula is re-typed here. The pyEfis source is
# imported from a checkout, never copied.
#
#   PYEFIS=/path/to/pyEfis   # billmallard/pyEfis with #752, PyQt6 installed
#   QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS \
#       python3 tools/com_radio_oracle.py > test/fixtures/com_radio_pyefis.json
#
# The fixture also carries Qt's font metrics per pixel size for com_radio's
# fit_to_mask masks (the `metrics` block). The twin's CR_FONT_METRICS table
# is generated from it:
#
#   python3 tools/autopilot_panel_metrics.py test/fixtures/com_radio_pyefis.json CR_FONT_METRICS
#
# With --render OUT.png W H it instead saves one frame of the radio in the
# schema's preview state, the device half of the side-by-side; OPTIONS is
# optional JSON merged into its options.

import json
import os
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tests.mock_db.client  # noqa: E402  (pyEfis tests/: in-memory FIX)
import tests.mock_db.scheduler  # noqa: E402

sys.modules["pyavtools.fix.client"] = tests.mock_db.client
sys.modules["pyavtools.scheduler"] = tests.mock_db.scheduler

from PyQt6.QtCore import QPoint  # noqa: E402
from PyQt6.QtGui import (QColor, QFont, QFontMetricsF, QImage,  # noqa: E402
                         QPainter, QRegion)
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

import pyavtools.fix as fix  # noqa: E402

FAMILIES = ("DejaVu Sans Condensed", "DejaVu Sans")
# ComRadio's masks: FREQ_MASK, NAME_MASK, the label, the lamp, the level row.
MASKS = ("000.000", "XXXXXXXXXXXX", "STBY0", "TX", "VOL00", "00")
METRIC_PX = range(1, 401)

# The COM contract (fix-gateway database/com_radio.yaml), as pyEfis's
# tools/render_instrument.py seeds it.
COM = (("COMACTFREQ", "float", 118.0, 137.0), ("COMACTNAME", "str", None, None),
       ("COMSTDFREQ", "float", 118.0, 137.0), ("COMSTDNAME", "str", None, None),
       ("COMACTTX", "bool", None, None), ("COMACTRX", "bool", None, None),
       ("COMSTDRX", "bool", None, None), ("COMRXVOL", "float", 0.0, 12.0),
       ("COMSQUELCH", "float", 0.0, 10.0), ("COMSTDFREQSET", "int", 0, 300000),
       ("COMCMD", "str", None, None))


def _schema_entry():
    """com_radio's entry in the schema.json pyEfis builds (editor.schema):
    what the editor's palette and inspector read, and what the schema twin
    check (tools/schema_twin_check.mjs) holds CR_COLORS to."""
    from pyefis.editor import schema
    return schema.build_schema()["instruments"]["com_radio"]


def _schema_preview():
    from pyefis.screens import screenbuilder_factory as sf
    return dict(sf.REGISTRY["com_radio"].preview)


def preview_state(pv):
    """The COM contract's values that make the real radio show the preview."""
    return dict(COMACTFREQ=float(pv["active"]), COMACTNAME=pv["active_name"],
                COMSTDFREQ=float(pv["standby"]), COMSTDNAME=pv["standby_name"],
                COMACTTX=bool(pv["tx"]), COMACTRX=bool(pv["rx"]),
                COMSTDRX=bool(pv["standby_rx"]),
                COMRXVOL=float(pv["volume"]), COMSQUELCH=float(pv["squelch"]))


def _rgba(c):
    return [c.red(), c.green(), c.blue(), c.alpha()]


def _rect(r):
    return {"x": r.x(), "y": r.y(), "w": r.width(), "h": r.height()}


def _path(pp):
    out = []
    for i in range(pp.elementCount()):
        e = pp.elementAt(i)
        out.append([e.type.name[0], e.x, e.y])   # M(ove), L(ine), C(urve), D(ata)
    return out


class _RecPainter(QPainter):
    """QPainter that records what the radio paints, then paints it."""
    ops = None

    def _pen(self):
        p = self.pen()
        return {"rgba": _rgba(p.color()), "width": p.widthF(),
                "style": p.style().name, "cap": p.capStyle().name,
                "join": p.joinStyle().name}

    def _brush(self):
        b = self.brush()
        return {"style": b.style().name, "rgba": _rgba(b.color())}

    def _rec(self, op, **kw):
        t = self.worldTransform()
        if t.dx() or t.dy():
            kw.update(dx=t.dx(), dy=t.dy())
        _RecPainter.ops.append(dict(op=op, **kw))

    def fillRect(self, rect, color, *a):
        self._rec("fill_rect", rect=_rect(rect), rgba=_rgba(QColor(color)))
        return super().fillRect(rect, color, *a)

    def drawRoundedRect(self, rect, rx, ry, *a):
        self._rec("rounded_rect", rect=_rect(rect), rx=rx, ry=ry,
                  pen=self._pen(), brush=self._brush())
        return super().drawRoundedRect(rect, rx, ry, *a)

    def drawEllipse(self, rect, *a):
        self._rec("ellipse", rect=_rect(rect), pen=self._pen(),
                  brush=self._brush())
        return super().drawEllipse(rect, *a)

    def drawPath(self, path, *a):
        self._rec("path", path=_path(path), pen=self._pen(),
                  brush=self._brush())
        return super().drawPath(path, *a)

    def drawText(self, rect, flags, text, *a):
        f = self.font()
        fm = QFontMetricsF(f)
        br = self.boundingRect(rect, flags, text)
        self._rec("text", text=text, rect=_rect(rect), flags=int(flags),
                  pen=self._pen(), family=f.family(),
                  point_size=f.pointSizeF(), pixel_size=f.pixelSize(),
                  bold=f.bold(), laid_out=_rect(br), ascent=fm.ascent(),
                  descent=fm.descent())
        return super().drawText(rect, flags, text, *a)


def _define(radio):
    for base, dtype, lo, hi in COM:
        key = "%s%d" % (base, radio)
        try:
            fix.db.get_item(key)
        except KeyError:
            fix.db.define_item(key, key, dtype, lo, hi, "", 0, "")


def _set(radio, values):
    _define(radio)
    for base, v in values.items():
        key = "%s%d" % (base, radio)
        fix.db.set_value(key, v)
        i = fix.db.get_item(key)
        i.old = i.bad = i.fail = False


def _build(opts, pv, w, h):
    from pyefis.screens import screenbuilder_factory as sf
    from pyefis.screens import screenbuilder_options as so
    from pyefis.screens import screenbuilder_preferences as sp
    radio = int(opts.get("radio_id", 1))
    _set(radio, preview_state(pv))
    screen = QWidget()
    screen.encoder_list = []
    cfg = {"type": "com_radio", "options": dict(opts)}
    prefs = {"gauges": {}, "style": {}, "styles": {}}
    font_percent, font_family = sp.apply_preferences(cfg, prefs)
    widget = sf.build_com_radio(screen, cfg, font_percent=font_percent,
                                font_family=font_family)
    screen.instruments = {0: widget}
    so.apply_options(screen, 0, cfg)
    if widget.radio_id != radio:
        raise SystemExit("apply_options left radio_id at %r" % widget.radio_id)
    widget.resize(int(w), int(h))
    return screen, widget


def run(opts, w, h, pv=None):
    from pyefis.instruments import radio as mod
    pv = _schema_preview() if pv is None else pv
    screen, widget = _build(opts, pv, w, h)
    mod.QPainter = _RecPainter
    _RecPainter.ops = []
    try:
        widget.grab()
    finally:
        mod.QPainter = QPainter
    return {"options": opts, "w": int(w), "h": int(h), "preview": pv,
            "family": widget.font_family, "ops": _RecPainter.ops}


def metrics():
    """Qt's metrics fit_to_mask reads, per family and rounded pixel size."""
    out = {}
    for fam in FAMILIES:
        rows = []
        for px in METRIC_PX:
            f = QFont(fam)
            f.setPixelSize(px)
            fm = QFontMetricsF(f)
            rows.append([px, fm.ascent(), fm.descent(),
                         fm.boundingRect(MASKS[0]).height()]
                        + [fm.horizontalAdvance(m) for m in MASKS])
        out[fam] = rows
    return {"masks": list(MASKS), "columns": ["px", "ascent", "descent",
                                              "height"] + list(MASKS),
            "families": out}


def cases():
    pv = _schema_preview()

    def v(**kw):
        return dict(pv, **kw)
    sizes = [(400, 200), (300, 160), (600, 260), (240, 120), (500, 150),
             (200, 200), (800, 240), (333, 177), (160, 90)]
    out = [({}, w, h, None) for w, h in sizes]
    for w, h in ((400, 200), (300, 240), (200, 120)):
        for extra in (
                {"show_volume": True},
                {"show_squelch": True},
                {"show_volume": True, "show_squelch": True},
                ):
            out.append((extra, w, h, None))
    w, h = sizes[0]
    for extra in (
            {"radio_id": 2},
            {"radio_id": 9, "show_volume": True, "show_squelch": True},
            {"touch_edit": False},
            {"channel_spacing": "8.33"},
            {"font_percent": 150},
            {"font_percent": 50},
            {"font_percent": 0.8, "show_volume": True},
            {"font_family": "DejaVu Sans"},
            {"font_family": "DejaVu Sans", "show_volume": True,
             "show_squelch": True},
            {"active_color": "#ff00ff", "standby_color": "#ffff00",
             "lamp_color": "#00ff80", "label_color": "#606060",
             "caution_color": "#ff8000", "warning_color": "#800000",
             "key_color": "#303030", "line_color": "#00ff80",
             "bg_color": "#102030", "show_volume": True},
            {"lamp_color": "#8000ff00", "line_color": "#80ffffff"},
            ):
        out.append((extra, w, h, None))
    for p in (
            v(tx=True, rx=False, standby_rx=True),
            v(tx=True, rx=True, standby_rx=True),
            v(tx=False, rx=False, standby_rx=False),
            v(active_name="", standby_name=""),
            v(active="118.000", standby="136.990", active_name="ZOA CTR 12",
              standby_name="KSBA TWR"),
            v(volume="0", squelch="10"),
            v(volume="11.6", squelch="0.4"),
            v(volume="2.5", squelch="3.5"),   # "%.0f" ties to even: 2, 4
            ):
        out.append(({"show_volume": True, "show_squelch": True}, w, h, p))
    return out


def render(path, w, h):
    opts = json.loads(os.environ.get("OPTIONS") or "{}")
    screen, widget = _build(opts, _schema_preview(), w, h)
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0))
    widget.render(img, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    img.save(path)


def _rev():
    import pyefis
    src = pyefis.__file__
    try:
        return subprocess.run(["git", "-C", src.rsplit("/src/", 1)[0], "rev-parse",
                               "HEAD"], capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def _fonts():
    from PyQt6.QtGui import QFontInfo
    for fam in FAMILIES:
        got = QFontInfo(QFont(fam)).family()
        if got != fam:
            raise SystemExit("font %r resolved to %r; point FONTCONFIG_FILE "
                             "at a dir holding the DejaVu TTFs" % (fam, got))


def main(argv):
    app = QApplication.instance() or QApplication(argv[:1])  # noqa: F841 (kept alive)
    _fonts()
    fix.initialize({"main": {"FixServer": "localhost", "FixPort": "3490"}})
    if len(argv) > 1 and argv[1] == "--render":
        render(argv[2], int(argv[3]), int(argv[4]))
    else:
        json.dump({"generator": "configurator/tools/com_radio_oracle.py",
                   "pyefis_rev": os.environ.get("PYEFIS_REV") or _rev(),
                   "schema_preview": _schema_preview(),
                   "schema_entry": _schema_entry(),
                   "metrics": metrics(),
                   "cases": [run(*c) for c in cases()]},
                  sys.stdout, indent=None, separators=(",", ":"))
        sys.stdout.write("\n")
    sys.stdout.flush()
    # The mock FIX scheduler's timers do not shut down cleanly at exit.
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv)
