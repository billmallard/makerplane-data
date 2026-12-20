# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-8562 (XPDR4 twin): dump what the REAL pyEfis xpdr
# (instruments/radio/xpdr.Transponder, pyEfis #919/#935) paints, as the
# fixture the editor's twin (xpGeom / xpSvg in public/editor.html) is tested
# against.
#
# Each case builds the widget through pyEfis's builder (apply_preferences
# resolves the font, build_xpdr constructs it) and applies the options
# through apply_options, the device's own path. The schema `preview` block is
# turned into the XPDR1 keys' FIX values (preview_state below) so the widget
# reaches its look by its own logic. A case's preview may carry a `flags`
# map, which the schema's never does: per preview field, "fail", "old",
# "bad" or "missing" (the key is not defined), and `cmd: "missing"` for a
# gateway with no XPDRCMD. That is how the IFLAG looks (red XXXX, amber bad,
# the dashed stale lamp and tile) reach the fixture; the twin reads the same
# map. Paint calls are recorded by swapping the module's QPainter for a
# subclass that records each call and then paints it; no paint formula is
# re-typed here. The pyEfis source is imported from a checkout, never copied.
#
#   PYEFIS=/path/to/pyEfis   # billmallard/pyEfis with #935, PyQt6 installed
#   QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS \
#       python3 tools/xpdr_oracle.py > test/fixtures/xpdr_pyefis.json
#
# The fixture also carries Qt's font metrics per pixel size for the head's
# fit_to_mask masks (the `metrics` block). The twin's XP_FONT_METRICS table
# is generated from it:
#
#   python3 tools/autopilot_panel_metrics.py test/fixtures/xpdr_pyefis.json XP_FONT_METRICS
#
# With --render OUT.png W H it instead saves one frame of the head in the
# schema's preview state, the device half of the side-by-side; OPTIONS is
# optional JSON for its options, PREVIEW optional JSON merged into the
# preview (a `flags` map included).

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
# The head's fit_to_mask masks: the XPDR label, a lamp, CODE_MASK, the
# special word, the mode, the altitude / flight ID, a key at rest.
MASKS = ("XPDR", "REPLY", "0000", "RESERVED", "STBY", "PA 00000", "IDENT")
METRIC_PX = range(1, 401)

# The XPDR1 keys (fix-gateway database/transponder.yaml), as pyEfis's
# tools/render_instrument.py seeds them: (key, type, min, max, preview field).
KEYS = (("XPDRCODE", "int", 0, 7777, "code"),
        ("XPDRMODE", "int", 0, 5, "mode"),
        ("XPDRREPLY", "bool", None, None, "reply"),
        ("XPDRIDENT", "bool", None, None, "ident"),
        ("XPDRALT", "int", -1000, 126700, "altitude"),
        ("XPDRADSB", "bool", None, None, "adsb"),
        ("XPDRFLTID", "str", None, None, "flight_id"),
        ("XPDRSPECIAL", "int", 0, 4, "special"),
        ("XPDRCMD", "str", None, None, "cmd"))
MODES = {"OFF": 0, "STBY": 1, "ON": 2, "ALT": 3, "GND": 4, "TEST": 5}


def _schema_entry():
    """xpdr's entry in the schema.json pyEfis builds (editor.schema): what
    the editor's palette and inspector read, and what the schema twin check
    (tools/schema_twin_check.mjs) holds XP_COLORS to."""
    from pyefis.editor import schema
    return schema.build_schema()["instruments"]["xpdr"]


def _schema_preview():
    from pyefis.screens import screenbuilder_factory as sf
    return dict(sf.REGISTRY["xpdr"].preview)


def preview_state(pv):
    """The XPDR1 values that make the real head show the preview: the code
    and altitude as the ints the keys carry, the mode's number, the special
    series (an empty string is 0, none). An empty altitude is a key nobody
    writes: it is left old (render_instrument's `no writer`)."""
    out = {"XPDRCODE": int(pv["code"]), "XPDRMODE": MODES[pv["mode"]],
           "XPDRREPLY": bool(pv["reply"]), "XPDRIDENT": bool(pv["ident"]),
           "XPDRADSB": bool(pv["adsb"]), "XPDRFLTID": str(pv["flight_id"]),
           "XPDRSPECIAL": int(pv["special"] or 0), "XPDRCMD": ""}
    if str(pv["altitude"]).strip():
        out["XPDRALT"] = int(pv["altitude"])
    return out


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
    """QPainter that records what the head paints, then paints it."""
    ops = None

    def _pen(self):
        p = self.pen()
        out = {"rgba": _rgba(p.color()), "width": p.widthF(),
               "style": p.style().name, "cap": p.capStyle().name,
               "join": p.joinStyle().name}
        if p.style().name not in ("SolidLine", "NoPen"):
            out["dashes"] = list(p.dashPattern())
        return out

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

    def drawLine(self, *a):
        self._rec("line", pen=self._pen())
        return super().drawLine(*a)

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


def _seed(pv):
    """A fresh database holding the preview's values. Flags are cleared,
    then each value set, then the case's flags raised, in that order (a
    value set while a flag is up must not be lost; ui-twin-fidelity)."""
    fix.initialize({"main": {"FixServer": "localhost", "FixPort": "3490"}})
    flags = dict(pv.get("flags") or {})
    values = preview_state(pv)
    for key, dtype, lo, hi, field in KEYS:
        if flags.get(field) == "missing":
            continue
        fix.db.define_item(key, key, dtype, lo, hi, "", 0, "")
        i = fix.db.get_item(key)
        i.old = i.bad = i.fail = False
        if key in values:
            fix.db.set_value(key, values[key])
        else:
            i.old = True          # nobody writes it
        i = fix.db.get_item(key)
        flag = flags.get(field)
        if flag in ("fail", "old", "bad"):
            setattr(i, flag, True)


def _build(opts, pv, w, h):
    from pyefis.screens import screenbuilder_factory as sf
    from pyefis.screens import screenbuilder_options as so
    from pyefis.screens import screenbuilder_preferences as sp
    _seed(pv)
    screen = QWidget()
    screen.encoder_list = []
    cfg = {"type": "xpdr", "options": dict(opts)}
    prefs = {"gauges": {}, "style": {}, "styles": {}}
    font_percent, font_family = sp.apply_preferences(cfg, prefs)
    widget = sf.build_xpdr(screen, cfg, font_percent=font_percent,
                           font_family=font_family)
    screen.instruments = {0: widget}
    so.apply_options(screen, 0, cfg)
    # The real option path must have landed every option this case sets.
    for k, v in opts.items():
        if k in ("font_percent", "font_family"):
            continue
        if getattr(widget, k) != v:
            raise SystemExit("apply_options left %s at %r, not %r"
                             % (k, getattr(widget, k), v))
    widget.resize(int(w), int(h))
    _check_state(widget, pv)
    return screen, widget


def _check_state(widget, pv):
    """The widget's own reading of each key equals what the case seeded."""
    flags = pv.get("flags") or {}
    for key, _, _, _, field in KEYS[:-1]:
        item = widget.binding(key).item
        flag = flags.get(field)
        if flag == "missing":
            assert item is None, key
            continue
        stale = field == "altitude" and not str(pv["altitude"]).strip()
        assert item is not None, key
        assert item.fail == (flag == "fail"), key
        assert item.bad == (flag == "bad"), key
        assert item.old == (flag == "old" or stale), key
    assert (widget._cmd_item is None) == (flags.get("cmd") == "missing")
    if not flags.get("code"):
        assert widget._report_text() == "%04d" % int(pv["code"]), pv
    if not flags.get("mode"):
        assert widget.mode() == pv["mode"], pv


def run(opts, w, h, pv=None):
    from pyefis.instruments.radio import xpdr as mod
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

    def v(flags=None, **kw):
        out = dict(pv, **kw)
        if flags:
            out["flags"] = flags
        return out
    sizes = [(400, 240), (480, 300), (300, 300), (240, 160), (600, 200),
             (800, 480), (333, 177), (200, 320), (1024, 600), (120, 80)]
    out = [({}, w, h, None) for w, h in sizes]
    w, h = sizes[0]
    for extra in (
            {"touch_edit": False},
            {"show_altitude": False},
            {"show_adsb": False},
            {"show_flight_id": False},
            {"show_altitude": False, "show_adsb": False,
             "show_flight_id": False, "touch_edit": False},
            {"font_percent": 150},
            {"font_percent": 50},
            {"font_percent": 0.8},
            {"font_family": "DejaVu Sans"},
            {"active_color": "#ff00ff", "edit_color": "#ffff00",
             "lamp_color": "#00ff80", "label_color": "#606060",
             "caution_color": "#ff8000", "warning_color": "#800000",
             "key_color": "#303030", "line_color": "#00ff80",
             "bg_color": "#102030"},
            {"lamp_color": "#8000ff00", "line_color": "#80ffffff",
             "label_color": "#80aaaaaa", "key_color": "#40101418"},
            ):
        out.append((extra, w, h, None))
    for extra, p in (
            # The modes: the mode keys light from XPDRMODE; GND and TEST
            # light none.
            ({}, v(mode="OFF")), ({}, v(mode="STBY")), ({}, v(mode="ON")),
            ({}, v(mode="GND")), ({}, v(mode="TEST")),
            # The lamps and IDENT, off and lit.
            ({}, v(reply=False, adsb=False, ident=True)),
            ({}, v(code="0200", altitude="-500", flight_id="  CAP714 ")),
            # Special series from XPDRSPECIAL; the head never reads the code.
            ({}, v(code="7500", special="1")),
            ({}, v(code="7600", special="2")),
            ({}, v(code="7700", special="3")),
            ({}, v(code="7777", special="4")),
            ({}, v(code="7700", special="")),          # the code alone: none
            ({}, v(code="1200", special="3")),         # the key alone: EMERG
            ({"warning_color": "#80ff0000", "caution_color": "#ff8000"},
             v(code="7700", special="3")),
            ({"caution_color": "#ff8000"}, v(code="7777", special="4")),
            # IFLAG: the code removed (red XXXX) or amber.
            ({}, v(flags={"code": "fail"})),
            ({}, v(flags={"code": "old"})),
            ({}, v(flags={"code": "missing"})),
            ({}, v(flags={"code": "bad"})),
            ({}, v(code="7700", special="3", flags={"code": "bad"})),
            ({}, v(code="7700", special="3", flags={"code": "fail"})),
            # A stale XPDRSPECIAL: the dashed tile, neither emergency nor none.
            ({}, v(flags={"special": "fail"})),
            ({}, v(code="7700", special="3", flags={"special": "old"})),
            ({}, v(flags={"special": "bad"})),
            ({}, v(flags={"special": "missing"})),
            # The mode removed: red XXX, its keys dashed; bad: amber, dashed.
            ({}, v(flags={"mode": "fail"})),
            ({}, v(flags={"mode": "old"})),
            ({}, v(flags={"mode": "missing"})),
            ({}, v(flags={"mode": "bad"})),
            # Lamps and IDENT not fresh: dashed, never the last state.
            ({}, v(flags={"reply": "old", "adsb": "fail"})),
            ({}, v(ident=True, flags={"ident": "bad", "adsb": "bad"})),
            ({}, v(flags={"reply": "missing", "adsb": "missing",
                          "ident": "missing"})),
            # Altitude and flight ID: blank unless fresh, amber when bad.
            ({}, v(flags={"altitude": "bad", "flight_id": "bad"})),
            ({}, v(flags={"altitude": "fail", "flight_id": "old"})),
            ({}, v(flags={"altitude": "missing", "flight_id": "missing"})),
            ({}, v(altitude="", flight_id="")),
            # A gateway with no XPDRCMD: keys unlit and muted, no edit icon.
            ({}, v(ident=True, flags={"cmd": "missing"})),
            ({"touch_edit": False}, v(ident=True, flags={"cmd": "missing"})),
            # Everything stale at once, and at a non-square size.
            ({}, v(flags={k: "old" for k in ("code", "mode", "reply", "ident",
                                              "altitude", "adsb", "flight_id",
                                              "special")})),
            ):
        out.append((extra, w, h, p))
    out.append(({}, 333, 177, v(code="7700", special="3",
                                flags={"mode": "bad", "reply": "old"})))
    out.append(({"show_adsb": False}, 200, 320,
                v(flags={"special": "old", "code": "bad"})))
    return out


def render(path, w, h):
    opts = json.loads(os.environ.get("OPTIONS") or "{}")
    pv = dict(_schema_preview(), **json.loads(os.environ.get("PREVIEW") or "{}"))
    screen, widget = _build(opts, pv, w, h)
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
        json.dump({"generator": "configurator/tools/xpdr_oracle.py",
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
