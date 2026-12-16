# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-7862: render the PULLED panel's NAV radio tab offscreen on the Pi,
# reusing ~/capture_gl_screens.py (mock FIX, seeded values; not the glass).
import os, sys, time
sys.path.insert(0, os.path.expanduser("~"))
import capture_gl_screens as cg
from PyQt6.QtWidgets import QApplication
import pyavtools.fix as fix
import pyefis.hmi as hmi, pyefis.cfg as cfg, yaml
from pyefis.main import merge_dict
CFG = os.path.expanduser("~/makerplane/pyefis/config")
OUT = os.path.expanduser("~/bench-scratch/aer7862"); os.makedirs(OUT, exist_ok=True)
app = QApplication(sys.argv); print("platform:", app.platformName())
sys.excepthook = lambda t, v, tb: sys.stderr.write(f"[qt cb] {t.__name__}: {v}\n")
cg.seed()
def setv(k, dtype, v):
    try: fix.db.get_item(k)
    except Exception: pass
    if k not in fix.db.db if hasattr(fix.db, "db") else False: pass
    try:
        fix.db.define_item(k, k, dtype, 0 if dtype != "str" else None, 300000 if dtype != "str" else None, "", 50000, "")
    except Exception: pass
    fix.db.set_value(k, v); it = fix.db.get_item(k); it.bad = it.fail = it.old = False
# Seeded demo values (render_instrument.py's NAV1 preview; NAV2 an ILS).
for n, (f, s, ident, typ) in {1: (114.9, 110.3, "RZS", 1.0), 2: (109.3, 113.0, "IAUS", 2.0)}.items():
    setv(f"NAV{n}FREQ", "float", f); setv(f"NAV{n}STDFREQ", "float", s)
    setv(f"NAV{n}ID", "str", ident); setv(f"NAV{n}TYPE", "float", typ)
    setv(f"NAV{n}STDFREQSET", "int", 0); setv(f"NAVCMD{n}", "str", "")
hmi.initialize({})
prefs = yaml.safe_load(open(os.path.join(CFG, "preferences.yaml")))
if os.path.exists(os.path.join(CFG, "preferences.yaml.custom")):
    merge_dict(prefs, yaml.safe_load(open(os.path.join(CFG, "preferences.yaml.custom"))))
prefs.setdefault("enabled", {})["BUTTONS"] = False
# As pyefis.main loads it (BINDMERGE1 include default, the stock bindings layer).
prefs.setdefault("includes", {}).setdefault("DATABINDING_STOCK", "databindings/stock.yaml")
from pyefis.main import add_stock_bindings_layer
config = cfg.from_yaml(os.path.join(CFG, "default.yaml"), preferences=prefs)
add_stock_bindings_layer(config, CFG, prefs)
sc = dict(config["screens"]["MAP_CTL_TEST"])
sc["instruments"] = [i for i in sc.get("instruments", []) if not cg.is_button(i)]
cg.W, cg.H = 1920, 1080
p = cg.Parent(config["main"], sc, CFG, prefs)
p.show(); p.screen_obj.initScreen()   # gui.Main builds inactive screens this way
for _ in range(40): app.processEvents(); time.sleep(0.05)
from pyefis.instruments.radio import NavRadio
from pyefis.instruments import tab_section
from collections import Counter
from PyQt6.QtWidgets import QWidget
print("children:", Counter(type(w).__name__ for w in p.screen_obj.findChildren(QWidget)).most_common(25))
print("instruments attr:", len(getattr(p.screen_obj, "instruments", {}) or {}))
radios = p.screen_obj.findChildren(NavRadio)
print("NavRadio built:", len(radios), [(r.radio_id, r.width(), r.height()) for r in radios])
tab_section.reveal(radios[0])
for _ in range(20): app.processEvents(); time.sleep(0.05)
print("screen grab:", p.screen_obj.grab().save(os.path.join(OUT, "map_ctl_test_nav_tab.png")))
for r in radios: print("radio grab:", r.grab().save(os.path.join(OUT, f"nav_radio_{r.radio_id}.png")))
os._exit(0)
