# SPDX-License-Identifier: Apache-2.0
# AER-9302 bench only: the live served body plus the two VSLIM2 lines, through
# config-pull and fix-gateway on the Pi 5. README.md beside this file.
set -u
B=~/bench-scratch/aer9302; mkdir -p $B; cd $B
PY=~/pyefis-data-venv/bin/python3; PD=~/pyefis-data-venv/bin/pyefis-data
CFG=~/makerplane/fixgw/config
$PY - <<'PY'
import yaml, pathlib, urllib.request
from pyefis_data import config_pull as cp
d = yaml.safe_load(pathlib.Path.home().joinpath(".makerplane/pyefis/data.yaml").read_text())
r = urllib.request.Request(d["configurator_url"] + "/device/config",
    headers={"Authorization": "Bearer " + d["device_token"], "User-Agent": cp._UA})
real = urllib.request.urlopen(r, timeout=20).read().decode()
pathlib.Path("served_real.yaml").write_text(real)
head = real[:real.index("\nprofile:")]
assert head.count("\nfixgw:\n") == 1 and "ap_max" not in head, "unexpected served head"
for name, down in (("served_fix.yaml", 2200), ("served_bad.yaml", 1500)):
    pathlib.Path(name).write_text(real.replace("\nfixgw:\n",
        f"\nfixgw:\n  ap_max_descent_fpm: {down}\n  ap_max_climb_fpm: 1200\n", 1))
print("stand-ins written from the live served body,", len(real), "bytes")
PY
[ -f served_fix.yaml ] || exit 1
cat > serve.py <<'PY'
import http.server, sys
body = open(sys.argv[1], "rb").read(); ver, port = sys.argv[2], int(sys.argv[3])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("X-Config-Version", ver)
        self.send_header("ETag", f'"bench-aer9302-{sys.argv[1]}"')
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
PY
URL=http://127.0.0.1:8941
pull() { $PY serve.py $1 47 8941 & SRV=$!; sleep 1; $PD config-pull --maintenance --configurator-url $URL 2>&1 | grep -v BENCH; echo "rc=$?"; kill $SRV; wait $SRV 2>/dev/null; }
fg() {
  rm -rf $B/config; cp -a $CFG $B/config
  $PY - "$B/config" <<'PY'
import sys, pathlib
d = pathlib.Path(sys.argv[1])
p = d/"default.yaml"; p.write_text(p.read_text().replace("      level: WARNING", "      level: INFO", 1))
c = d/"preferences.yaml.custom"; c.write_text(c.read_text().replace("enabled:\n", "enabled:\n  GUIDANCE: true  # AER-9302 scratch copy only\n", 1))
PY
  systemctl --user stop fixgw.service
  (cd ~/fix-gateway && timeout 25 .venv/bin/fixgw --config-file $B/config/default.yaml > $B/fg_$1.log 2>&1)
  systemctl --user start fixgw.service
  grep -h -E "VS limits|ap_max" $B/fg_$1.log
}
echo "== A: the stand-in body, 2200 down and 1200 up =="; pull served_fix.yaml
echo "-- preferences.yaml.custom:"; grep -n "ap_max" $CFG/preferences.yaml.custom
echo "-- fixgw (foreground, scratch config copy, guidance on, INFO):"; fg A
echo "== B: the same body with 1500 down =="; pull served_bad.yaml
echo "-- preferences.yaml.custom:"; grep -n "ap_max" $CFG/preferences.yaml.custom
echo "== C: restore, a real pull from pyefis-dev =="
$PD config-pull --maintenance 2>&1 | grep -v BENCH; echo "rc=$?"
echo "-- preferences.yaml.custom:"; grep -n "ap_max" $CFG/preferences.yaml.custom || echo "(no ap_max lines)"
sleep 5; echo "fixgw $(systemctl --user is-active fixgw.service) pyefis $(systemctl --user is-active pyefis.service)"
