# SPDX-License-Identifier: Apache-2.0
# Render the plate the CHARTS key opens for KTRI R09, with the viewer's own
# reader and renderer, from a plates pack laid out as the device installs it.
import sys, tempfile
from pathlib import Path
from PyQt6.QtGui import QGuiApplication
from packtools.device_probe import _import_reader
pack, out = sys.argv[1], sys.argv[2]
app = QGuiApplication(["render"])
plates = _import_reader("pyefis.flightplan.plates")
render = _import_reader("pyefis.instruments.flight_plan.plate_render")
root = Path(tempfile.mkdtemp()); cur = root / "plates" / "plates-us-east" / "current"
cur.mkdir(parents=True); (cur / "plates.sqlite").symlink_to(Path(pack).resolve())
idx = plates.PlateIndex(root / "plates")
pl = idx.plate_for_approach("KTRI", "R09")
print(pl)
img = render.PlateRenderer().render(pl.pdf_name, lambda: idx.pdf_bytes(pl.pdf_name), 800, 1200)
print(img.save(out))
