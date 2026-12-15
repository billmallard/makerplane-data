# SPDX-License-Identifier: Apache-2.0
# Build the AER-8139 bench config: the Pi's own served v42 with the cylinder
# count raised 4 -> 6 (CHT15/16 in aircraft.ini) and CHT15/16 + EGT15/16
# gauges on the Engine screen, so pyEfis subscribes to the new keys.
import copy, hashlib, sys, yaml

src, dst = sys.argv[1], sys.argv[2]
doc = yaml.safe_load(open(src))
ini = doc["fixgw"]["aircraft_ini"]
block = ini[ini.index("CHT14.Max"):ini.index("IAS.Va")]
add = "".join(block.replace("CHT14", f"CHT1{n}") for n in (5, 6))
ini = ini.replace("IAS.Va", add + "IAS.Va", 1)
doc["fixgw"]["aircraft_ini"] = ini
doc["fixgw"]["aircraft_ini_sha256"] = hashlib.sha256(ini.encode()).hexdigest()

found = 0
def walk(o):
    global found
    if isinstance(o, dict):
        if o.get("label") == "Engine" and "instruments" in o:
            ins = o["instruments"]
            tmpl = next(i for i in ins if i.get("options", {}).get("dbkey") == "CHT14")
            for k, row, col in (("CHT15", 2.2, 180), ("CHT16", 30, 180),
                                ("EGT15", 56.7, 180), ("EGT16", 84, 180)):
                g = copy.deepcopy(tmpl)
                g["row"], g["column"] = row, col
                g["span"] = {"rows": 24, "columns": 19}
                g["options"] = {"dbkey": k, "name": k[-1]}
                ins.append(g)
            found += 1
        for v in o.values():
            walk(v)
    elif isinstance(o, list):
        for v in o:
            walk(v)
walk(doc)
assert found == 1, found
yaml.safe_dump(doc, open(dst, "w"), sort_keys=False, width=1000)
print("ok", doc["fixgw"]["aircraft_ini_sha256"][:12])
