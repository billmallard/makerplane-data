# SPDX-License-Identifier: Apache-2.0
# AER-7361 bench step: this branch's config-pull intercom install, with an
# injected served block (the bench's aircraft profile is not edited).
import json, sys
sys.path.insert(0, "/tmp/aer7361")
from pyefis_data import config_pull as cp
arg = sys.argv[1]
block = {} if arg == "off" else {"intercom": {"stations": int(arg), "mixer": "none"}}
cd, fcd = cp.config_dir(), cp.fixgw_config_dir()
print("config_pull from:", cp.__file__)
cp.snapshot()
res = cp._apply_intercom(cd, fcd, block, True)
print("install:", json.dumps(res))
if res.get("changed"):
    print("restart fixgw:", cp.restart_fixgw_and_verify())
