# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-5812: print the editor's AP_FONT_METRICS table (public/editor.html) from
# the Qt metrics tools/autopilot_panel_oracle.py recorded in
# test/fixtures/autopilot_panel_pyefis.json. No Qt needed here.
#
#   python3 tools/autopilot_panel_metrics.py test/fixtures/autopilot_panel_pyefis.json
#
# AER-7531: a second argument names the table, so another oracle's fixture
# gives its own (com_radio: CR_FONT_METRICS from com_radio_pyefis.json).
#
# fit_to_mask reads two Qt metrics: the mask's horizontalAdvance and its
# boundingRect height. Both are whole pixels, hinted and kerned, and depend
# only on the rounded pixel size. Each is stored as a base law plus one
# residual character per pixel size 1..400: the height's base is
# round(ascent * px) + round(descent * px), an advance's base is
# round(em * px) with em fitted over 300..400 px. The character is the
# residual + 2 as a digit (or + the table's `o`, see main).
# test/autopilot_panel_twin.test.mjs (and com_radio_twin) decode the table
# and check it against the fixture, value for value.

import json
import math
import sys

ASC, DESC = 1901 / 2048, 483 / 2048


def jsround(x):
    return math.floor(x + 0.5)


def main(path, name="AP_FONT_METRICS"):
    m = json.load(open(path))["metrics"]
    cols = m["columns"]
    hi = cols.index("height")
    raw = {}
    for fam, rows in m["families"].items():
        assert [r[0] for r in rows] == list(range(1, len(rows) + 1))
        ems, res = [], []
        base_h = [jsround(ASC * r[0]) + jsround(DESC * r[0]) for r in rows]
        res.append([int(r[hi]) - b for r, b in zip(rows, base_h)])
        for mask in m["masks"]:
            ci = cols.index(mask)
            big = [r for r in rows if r[0] >= 300]
            em = round(sum(r[ci] for r in big) / sum(r[0] for r in big), 5)
            ems.append(em)
            res.append([int(r[ci]) - jsround(em * r[0]) for r in rows])
        raw[fam] = (ems, res)
    # The residual + `o` is one character from "0"; `o` is 2 (and left out
    # of the table) while every residual fits a digit. A long mask (twelve
    # X's) strays further, so its table carries an offset that puts every
    # residual in A..Z (never ";", which ends the editor's const, nor a
    # quote or backslash).
    lo = min(min(r) for _, res in raw.values() for r in res)
    hi_ = max(max(r) for _, res in raw.values() for r in res)
    off = 2 if lo >= -2 and hi_ <= 7 else ord("A") - 48 - lo
    assert 48 + off + hi_ <= ord("9" if off == 2 else "Z"), "residuals too wide to encode"
    out = {fam: {"em": ems, "d": ["".join(chr(48 + off + x) for x in r) for r in res]}
           for fam, (ems, res) in raw.items()}
    table = {"masks": m["masks"]}
    if off != 2:
        table["o"] = off
    table["families"] = out
    print("const " + name + " = " + json.dumps(table, separators=(",", ":")) + ";")

if __name__ == "__main__":
    main(*sys.argv[1:3])
