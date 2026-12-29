# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-7862 (NAVR4 twin): dump what the REAL pyEfis nav_radio
# (instruments/radio.NavRadio, pyEfis #771; the CRS box beside the standby
# frequency, NAVCRS1, pyEfis #1031, AER-9010) paints, as the fixture the
# editor's twin (crGeom with NR_KIND, crSvg in public/editor.html) is tested
# against.
#
# The same method as tools/com_radio_oracle.py, whose recording painter,
# font check and metrics dump this imports: each case builds the widget
# through pyEfis's builder and apply_options, the schema `preview` block is
# turned into the NAVR1 keys' FIX values (preview_state below), fresh, and
# the module's QPainter is swapped for the recording one. No paint formula
# is re-typed here; the pyEfis source is imported from a checkout.
#
#   PYEFIS=/path/to/pyEfis   # billmallard/pyEfis with #771, PyQt6 installed
#   QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS \
#       python3 tools/nav_radio_oracle.py > test/fixtures/nav_radio_pyefis.json
#
# The twin's NR_FONT_METRICS table is generated from the fixture's metrics:
#
#   python3 tools/autopilot_panel_metrics.py test/fixtures/nav_radio_pyefis.json NR_FONT_METRICS
#
# With --render OUT.png W H it instead saves one frame of the radio in the
# schema's preview state; OPTIONS is optional JSON merged into its options,
# PREVIEW optional JSON merged over the preview.

import json
import os
import sys

import com_radio_oracle as cro  # noqa: E402  (sets up the mock FIX first)

from PyQt6.QtCore import QPoint  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter, QRegion  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

import pyavtools.fix as fix  # noqa: E402

# NavRadio's masks: FREQ_MASK, NAME_MASK (the ident), the label, the tag,
# CRS_MASK (the course).
MASKS = ("000.00", "XXXXXXXXXXXX", "STBY0", "LOC", "000\u00b0")

# The NAVR1 keys (fix-gateway doc/nav_radio_keys.md), as pyEfis's
# tools/render_instrument.py seeds them; the radio id sits inside the name.
NAV = (("NAV{}FREQ", "float", 0.0, 117.95), ("NAV{}STDFREQ", "float", 0.0, 117.95),
       ("NAV{}ID", "str", None, None), ("NAV{}TYPE", "float", 0.0, 3.0),
       ("NAV{}CRS", "float", 0.0, 359.9),
       ("NAV{}STDFREQSET", "int", 0, 300000), ("NAVCMD{}", "str", None, None))

# The preview's tag as the NAVnTYPE that shows it (radio.TYPE_TAGS).
TYPES = {"": 0.0, "VOR": 1.0, "LOC": 2.0}


def _schema_entry():
    from pyefis.editor import schema
    return schema.build_schema()["instruments"]["nav_radio"]


def _schema_preview():
    from pyefis.screens import screenbuilder_factory as sf
    return dict(sf.REGISTRY["nav_radio"].preview)


def preview_state(pv):
    """The NAVR1 values that make the real radio show the preview. A blank
    course is NAVnCRS with no report (None: the item is failed), which the
    radio shows as dashes."""
    course = str(pv.get("course", "")).strip()
    return {"NAV{}FREQ": float(pv["active"]), "NAV{}STDFREQ": float(pv["standby"]),
            "NAV{}ID": pv["ident"], "NAV{}TYPE": TYPES[pv["type"]],
            "NAV{}CRS": float(course) if course else None}


def _set(radio, values):
    for base, dtype, lo, hi in NAV:
        key = base.format(radio)
        try:
            fix.db.get_item(key)
        except KeyError:
            fix.db.define_item(key, key, dtype, lo, hi, "", 0, "")
    for base, v in values.items():
        key = base.format(radio)
        if v is not None:
            fix.db.set_value(key, v)
        i = fix.db.get_item(key)
        i.old = i.bad = False
        i.fail = v is None


def _build(opts, pv, w, h):
    from pyefis.screens import screenbuilder_factory as sf
    from pyefis.screens import screenbuilder_options as so
    from pyefis.screens import screenbuilder_preferences as sp
    radio = int(opts.get("radio_id", 1))
    _set(radio, preview_state(pv))
    screen = QWidget()
    screen.encoder_list = []
    cfg = {"type": "nav_radio", "options": dict(opts)}
    prefs = {"gauges": {}, "style": {}, "styles": {}}
    font_percent, font_family = sp.apply_preferences(cfg, prefs)
    widget = sf.build_nav_radio(screen, cfg, font_percent=font_percent,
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
    mod.QPainter = cro._RecPainter
    cro._RecPainter.ops = []
    try:
        widget.grab()
    finally:
        mod.QPainter = QPainter
    return {"options": opts, "w": int(w), "h": int(h), "preview": pv,
            "family": widget.font_family, "ops": cro._RecPainter.ops}


def cases():
    pv = _schema_preview()

    def v(**kw):
        return dict(pv, **kw)
    sizes = [(400, 200), (300, 160), (600, 260), (240, 120), (500, 150),
             (200, 200), (800, 240), (333, 177), (160, 90)]
    out = [({}, w, h, None) for w, h in sizes]
    w, h = sizes[0]
    for extra in (
            {"radio_id": 2},
            {"radio_id": 7},
            {"radio_id": "2"},
            {"touch_edit": False},
            {"touch_edit": "no"},
            {"font_percent": 150},
            {"font_percent": 50},
            {"font_percent": 0.8},
            {"font_family": "DejaVu Sans"},
            {"font_family": "DejaVu Sans", "radio_id": 2},
            {"active_color": "#ff00ff", "standby_color": "#ffff00",
             "tag_color": "#00ff80", "label_color": "#606060",
             "caution_color": "#ff8000", "warning_color": "#800000",
             "key_color": "#303030", "line_color": "#00ff80",
             "bg_color": "#102030"},
            {"tag_color": "#8000ff00", "line_color": "#80ffffff"},
            ):
        out.append((extra, w, h, None))
    for p in (
            v(type="LOC", active="109.30", ident="IAUS"),
            v(type=""),
            v(ident=""),
            v(type="", ident=""),
            v(active="108.00", standby="117.95"),
            v(active="110.125", standby="113.875"),   # "%06.2f" ties to even
            v(active="99.5", standby="8"),
            v(course="000"),                          # north reads 360
            v(course="359.6"),                        # rounds up to 360
            v(course="0.6"),                          # rounds up to 001
            v(course="180.5"),                        # round() ties to even
            v(course="7"),
            v(course=""),                             # no report: dashes
            v(type="LOC", active="109.30", ident="IAUS", course="161"),
            ):
        for (ww, hh) in ((400, 200), (240, 120)):
            out.append(({}, ww, hh, p))
    return out


def render(path, w, h):
    opts = json.loads(os.environ.get("OPTIONS") or "{}")
    pv = dict(_schema_preview(), **json.loads(os.environ.get("PREVIEW") or "{}"))
    screen, widget = _build(opts, pv, w, h)
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0))
    widget.render(img, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    img.save(path)


def main(argv):
    app = QApplication.instance() or QApplication(argv[:1])  # noqa: F841 (kept alive)
    cro._fonts()
    fix.initialize({"main": {"FixServer": "localhost", "FixPort": "3490"}})
    if len(argv) > 1 and argv[1] == "--render":
        render(argv[2], int(argv[3]), int(argv[4]))
    else:
        cro.MASKS = MASKS
        json.dump({"generator": "configurator/tools/nav_radio_oracle.py",
                   "pyefis_rev": os.environ.get("PYEFIS_REV") or cro._rev(),
                   "schema_preview": _schema_preview(),
                   "schema_entry": _schema_entry(),
                   "metrics": cro.metrics(),
                   "cases": [run(*c) for c in cases()]},
                  sys.stdout, indent=None, separators=(",", ":"))
        sys.stdout.write("\n")
    sys.stdout.flush()
    # The mock FIX scheduler's timers do not shut down cleanly at exit.
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv)
