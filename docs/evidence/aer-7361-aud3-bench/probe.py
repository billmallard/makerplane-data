# SPDX-License-Identifier: Apache-2.0
# Which per-station audio keys the running fix-gateway has (netfix getList).
import sys, time
from fixgw.netfix import Client
c = Client("localhost", 3490)
c.connect()
keys = set(c.getList())
c.disconnect()
print("AUD keys per station:", " ".join(f"AUD{n}RX" for n in range(1, 10) if f"AUD{n}RX" in keys) or "(none)")
print("aircraft AUD keys:", " ".join(sorted(k for k in keys if k.startswith("AUD") and not k[3].isdigit())) or "(none)")
