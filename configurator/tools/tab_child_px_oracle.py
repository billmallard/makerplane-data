# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-7531: dump the device-pixel size pyEfis gives an instrument on a
# tab_section page, as the fixture the editor's nested twin sizing
# (mapDevicePx inside buildContainerTwin, public/editor.html) is tested
# against. Each case builds a real Screen holding one tab_section through
# screenbuilder, the device's own path, at a real screen size, and records
# the container's box, its tab bar and every child widget's geometry. The
# pyEfis source is imported from a checkout, never copied.
#
#   PYEFIS=/path/to/pyEfis   # billmallard/pyEfis dev, PyQt6 + pytest installed
#   QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS \
#       python3 tools/tab_child_px_oracle.py > test/fixtures/tab_child_px_pyefis.json

import json
import os
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tests.mock_db.client  # noqa: E402  (pyEfis tests/: in-memory FIX)
import tests.mock_db.scheduler  # noqa: E402

sys.modules["pyavtools.fix.client"] = tests.mock_db.client
sys.modules["pyavtools.scheduler"] = tests.mock_db.scheduler

from PyQt6.QtWidgets import QApplication  # noqa: E402

import pyavtools.fix as fix  # noqa: E402


def _child(t, row, col, rows, cols, **opts):
    return {"type": t, "row": row, "column": col,
            "span": {"rows": rows, "columns": cols}, "options": opts}


RADIOS = [_child("com_radio", 3, 106, 30, 90, radio_id=2, show_volume=True, show_squelch=True),
          _child("com_radio", 3, 1, 30, 90, show_volume=True, show_squelch=True)]
TEXTS = [_child("static_text", 0, 0, 2, 5, text="OIL"),
         _child("static_text", 2, 1, 1, 3, text="CHT")]


def cases():
    # The Beelink bench's tab_section and Radio page first (config v72).
    bench = {"row": 0, "column": 131, "span": {"rows": 110, "columns": 69},
             "options": {"font_family": "B612", "tab_position": "top", "default_tab": 0}}
    out = [((1920, 1080), bench, {"rows": 110, "columns": 200}, RADIOS)]
    for pos in ("bottom", "left", "right"):
        b = json.loads(json.dumps(bench)); b["options"]["tab_position"] = pos
        out.append(((1920, 1080), b, {"rows": 110, "columns": 200}, RADIOS))
    b = json.loads(json.dumps(bench)); b["options"]["font_percent"] = 150
    out.append(((1920, 1080), b, {"rows": 110, "columns": 200}, RADIOS))
    plain = {"row": 10, "column": 20, "span": {"rows": 60, "columns": 120}, "options": {}}
    for screen in ((1280, 800), (1024, 600), (1920, 1080)):
        out.append((screen, plain, {"rows": 4, "columns": 8}, TEXTS))
    return out


def run(screen_wh, ts, tab_layout, children):
    from tests.screens.test_screenbuilder import _TestParent, _config_with_instruments
    from pyefis.screens.screenbuilder import Screen
    inst = dict(type="tab_section", tabs=[{"label": "Page", "layout": tab_layout,
                                           "instruments": children}], **ts)
    cfg = _config_with_instruments([inst])
    cfg["layout"] = {"rows": 110, "columns": 200}
    s = Screen(_TestParent(cfg))
    s.resize(*screen_wh)
    s.init_screen()
    w = s.instruments[0]
    g = lambda x: {"x": x.x(), "y": x.y(), "w": x.width(), "h": x.height()}  # noqa: E731
    page = w._pages[0]
    return {"screen": {"w": screen_wh[0], "h": screen_wh[1]}, "layout": cfg["layout"],
            "tab_section": inst | {"tabs": None}, "tab_layout": tab_layout,
            "box": g(w), "bar": g(w.tab_bar), "stack": g(w.stack),
            "children": [dict(c, geom=g(page.instruments[i])) for i, c in enumerate(children)]}


def _rev():
    import pyefis
    try:
        return subprocess.run(["git", "-C", pyefis.__file__.rsplit("/src/", 1)[0], "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def main():
    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841 (kept alive)
    fix.initialize({"main": {"FixServer": "localhost", "FixPort": "3490"}})
    json.dump({"generator": "configurator/tools/tab_child_px_oracle.py",
               "pyefis_rev": os.environ.get("PYEFIS_REV") or _rev(),
               "cases": [run(*c) for c in cases()]}, sys.stdout, indent=1)
    sys.stdout.write("\n")
    sys.stdout.flush()
    # The mock FIX scheduler's timers do not shut down cleanly at exit.
    os._exit(0)


if __name__ == "__main__":
    main()
