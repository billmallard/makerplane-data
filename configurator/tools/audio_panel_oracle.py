# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-8480 (AUD4 twin): dump what the REAL pyEfis audio_panel
# (instruments/audio.AudioPanel, pyEfis #931) paints, as the fixture the
# editor's twin (auGeom / auSvg in public/editor.html) is tested against.
#
# Each case builds the widget through pyEfis's builder (apply_preferences
# resolves the font, build_audio_panel constructs it) and applies the options
# through apply_options, the device's own path. The schema `preview` block is
# turned into the AUD0 key block's FIX values (preview_state below), fresh,
# for `stations` headset stations, so the widget reaches its look by its own
# logic. Paint calls are recorded by swapping the module's QPainter for a
# subclass that records each call and then paints it; no paint formula is
# re-typed here. The pyEfis source is imported from a checkout, never copied.
#
#   PYEFIS=/path/to/pyEfis   # billmallard/pyEfis with #931, PyQt6 installed
#   QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS \
#       python3 tools/audio_panel_oracle.py > test/fixtures/audio_panel_pyefis.json
#
# The fixture also carries Qt's font metrics per pixel size for the panel's
# two fit_to_mask masks (the `metrics` block). The twin's AU_FONT_METRICS
# table is generated from it:
#
#   python3 tools/autopilot_panel_metrics.py test/fixtures/audio_panel_pyefis.json AU_FONT_METRICS
#
# With --render OUT.png W H it instead saves one frame of the panel in the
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
# AudioPanel's masks: CENTRE_MASK and CAPTION_MASK.
MASKS = ("FLOOR +20", "SET BY CREW")
METRIC_PX = range(1, 401)

# The AUD0 key block (fix-gateway database/audio_panel.yaml).
STATION = (("MIC", "int", 0, 2), ("COM1", "bool", None, None),
           ("COM2", "bool", None, None), ("NAV1", "bool", None, None),
           ("NAV2", "bool", None, None), ("ADF1", "bool", None, None),
           ("MKR", "bool", None, None), ("ALRT", "bool", None, None),
           ("ISO", "bool", None, None), ("AUX", "bool", None, None),
           ("VOL", "int", -40, 0), ("ALRTV", "int", 0, 20),
           ("AUXV", "int", -40, 0))
AIRCRAFT = (("AUDCMD", "str", None, None), ("AUDMODE", "int", 1, 3),
            ("AUDSQL", "int", 0, 10), ("AUDPATH", "int", 0, 5))
MODES = {"ISO": 1, "CREW": 2, "ALL": 3}
PATHS = {"NONE": 0, "DIGITAL": 1, "ANALOG": 2, "SIM": 3, "UNKNOWN": 4,
         "PENDING": 5}


def _schema_entry():
    """audio_panel's entry in the schema.json pyEfis builds (editor.schema):
    what the editor's palette and inspector read, and what the schema twin
    check (tools/schema_twin_check.mjs) holds AU_COLORS to."""
    from pyefis.editor import schema
    return schema.build_schema()["instruments"]["audio_panel"]


def _schema_preview():
    from pyefis.screens import screenbuilder_factory as sf
    return dict(sf.REGISTRY["audio_panel"].preview)


def preview_state(pv, station):
    """The AUD0 values that make the real panel show the preview at the seat
    shown. Every other station gets the same values."""
    per = dict(MIC=int(pv["mic"]), COM1=bool(pv["com1"]),
               COM2=bool(pv["com2"]), NAV1=bool(pv["nav1"]),
               NAV2=bool(pv["nav2"]), ADF1=bool(pv["adf"]),
               MKR=bool(pv["mkr"]), ALRT=bool(pv["alerts"]),
               ISO=bool(pv["iso"]), AUX=bool(pv["aux"]),
               VOL=int(pv["volume"]), ALRTV=int(pv["alert_level"]),
               AUXV=int(pv["aux_level"]))
    out = {"AUDCMD": "", "AUDMODE": MODES[pv["mode"]],
           "AUDSQL": int(pv["squelch"]), "AUDPATH": PATHS[pv["path"]]}
    for s in range(1, int(pv["stations"]) + 1):
        for k, v in per.items():
            out["AUD%d%s" % (s, k)] = v
    return out


def _rgba(c):
    return [c.red(), c.green(), c.blue(), c.alpha()]


def _rect(r):
    return {"x": r.x(), "y": r.y(), "w": r.width(), "h": r.height()}


class _RecPainter(QPainter):
    """QPainter that records what the panel paints, then paints it."""
    ops = None

    def _pen(self):
        p = self.pen()
        return {"rgba": _rgba(p.color()), "width": p.widthF(),
                "style": p.style().name}

    def _brush(self):
        b = self.brush()
        return {"style": b.style().name, "rgba": _rgba(b.color())}

    def _rec(self, op, **kw):
        _RecPainter.ops.append(dict(op=op, **kw))

    def fillRect(self, rect, color, *a):
        self._rec("fill_rect", rect=_rect(rect), rgba=_rgba(QColor(color)))
        return super().fillRect(rect, color, *a)

    def drawRoundedRect(self, rect, rx, ry, *a):
        self._rec("rounded_rect", rect=_rect(rect), rx=rx, ry=ry,
                  pen=self._pen(), brush=self._brush())
        return super().drawRoundedRect(rect, rx, ry, *a)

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


def _set(values, dtypes):
    for key, v in values.items():
        try:
            fix.db.get_item(key)
        except KeyError:
            dtype, lo, hi = dtypes[key]
            fix.db.define_item(key, key, dtype, lo, hi, "", 0, "")
        fix.db.set_value(key, v)
        i = fix.db.get_item(key)
        i.old = i.bad = i.fail = False


def _dtypes(stations):
    out = {k: (d, lo, hi) for k, d, lo, hi in AIRCRAFT}
    for s in range(1, stations + 1):
        for k, d, lo, hi in STATION:
            out["AUD%d%s" % (s, k)] = (d, lo, hi)
    return out


def _build(opts, pv, w, h):
    from pyefis.screens import screenbuilder_factory as sf
    from pyefis.screens import screenbuilder_options as so
    from pyefis.screens import screenbuilder_preferences as sp
    # A fresh database per case, so a smaller station count is not padded
    # with a previous case's stations.
    fix.initialize({"main": {"FixServer": "localhost", "FixPort": "3490"}})
    station = int(opts.get("station", 1))
    _set(preview_state(pv, station), _dtypes(int(pv["stations"])))
    screen = QWidget()
    screen.encoder_list = []
    cfg = {"type": "audio_panel", "options": dict(opts)}
    prefs = {"gauges": {}, "style": {}, "styles": {}}
    font_percent, font_family = sp.apply_preferences(cfg, prefs)
    widget = sf.build_audio_panel(screen, cfg, font_percent=font_percent,
                                  font_family=font_family)
    screen.instruments = {0: widget}
    so.apply_options(screen, 0, cfg)
    widget.resize(int(w), int(h))
    return screen, widget


def run(opts, w, h, pv=None):
    from pyefis.instruments import audio as mod
    pv = _schema_preview() if pv is None else pv
    screen, widget = _build(opts, pv, w, h)
    mod.QPainter = _RecPainter
    _RecPainter.ops = []
    try:
        widget.grab()
    finally:
        mod.QPainter = QPainter
    return {"options": opts, "w": int(w), "h": int(h), "preview": pv,
            "family": widget.font_family, "station": widget.station,
            "ops": _RecPainter.ops}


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
    sizes = [(480, 300), (600, 360), (320, 200), (800, 300), (300, 300),
             (240, 160), (1024, 600), (333, 177)]
    out = [({}, w, h, None) for w, h in sizes]
    w, h = sizes[0]
    for extra in (
            {"station": 2},
            {"station": 3},
            {"station": 4},
            {"station": 8},           # past the installation: the last seat
            {"font_percent": 150},
            {"font_percent": 50},
            {"font_percent": 0.8},
            {"font_family": "DejaVu Sans"},
            {"text_color": "#ff00ff", "label_color": "#606060",
             "lamp_color": "#00ff80", "mode_color": "#ffff00",
             "caution_color": "#ff8000", "key_color": "#303030",
             "line_color": "#00ff80", "bg_color": "#102030"},
            {"lamp_color": "#8000ff00", "line_color": "#80ffffff"},
            ):
        out.append((extra, w, h, None))
    for extra, p in (
            ({}, v(mode="ISO", mic=2, com1=False, com2=True, nav1=True,
                   nav2=True, adf=True, mkr=False, iso=True, aux=True)),
            ({}, v(mode="CREW", mic=0)),
            ({"station": 2}, v(alerts=False)),
            ({"station": 3}, v(mic=0, alerts=False, aux=True, iso=True)),
            ({}, v(path="NONE")),
            ({}, v(path="DIGITAL")),
            ({}, v(path="ANALOG")),
            ({}, v(path="UNKNOWN")),
            ({}, v(path="PENDING")),
            ({}, v(volume=0, alert_level=0, squelch=0, aux_level=-40)),
            ({}, v(volume=-40, alert_level=20, squelch=10, aux_level=0)),
            ({"station": 1}, v(stations=1)),
            ({"station": 6}, v(stations=8)),
            ):
        out.append((extra, w, h, p))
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
        json.dump({"generator": "configurator/tools/audio_panel_oracle.py",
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
