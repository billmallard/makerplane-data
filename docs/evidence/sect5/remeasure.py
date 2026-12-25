# SPDX-License-Identifier: Apache-2.0
"""Re-run the SECT5 registration measurement on a build tree.

    python remeasure.py TREE AIRPORTS_PACK "Chart A SEC.tif|Chart B TAC.tif" OUT.json

TREE is the ``tree`` directory ``make_charts.run`` leaves in its work dir
(native tiles at ``<tier>/k<k>/<cell>/<i>_<j>.png``). OUT.json is the
build report's ``registration`` block plus every found airport's residual.
"""

import json
import sys
import time

from packtools import chart_registration as reg
from packtools import vfr_crops

tree, airports, charts, out = sys.argv[1], sys.argv[2], sys.argv[3].split("|"), sys.argv[4]
t0 = time.time()
results = reg.measure(reg.tree_reader(tree, cache=512), vfr_crops.load(), airports, charts)
block = reg.report(results)
block["found_all"] = {f: [list(x) for x in r.found] for f, r in results.items()}
with open(out, "w") as fh:
    json.dump(block, fh, indent=1)
for f, s in block["charts"].items():
    print(f, s["found"], "/", s["candidates"], s.get("median_m"), s.get("p90_m"),
          s.get("median_east_m"), s.get("median_north_m"), "judged" if s["judged"] else "")
print(reg.problems(results))
print(round(time.time() - t0), "s")
