#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -u
D=~/bench-scratch/aer8922; mkdir -p $D; cd $D
T0=$(date -u +%FT%TZ); echo "start $T0"
~/.local/bin/pyefis-data config-pull 2>&1 | tail -15
echo "--- files"
C=~/makerplane/pyefis/config
ls -l --time-style=+%FT%T $C/databindings/
grep -n "DATABINDING" $C/preferences.yaml.custom
head -12 $C/databindings/managed.yaml; grep -c "key: TSBTN" $C/databindings/managed.yaml
grep -E "config_version|config_etag" ~/.makerplane/pyefis/data.yaml
sleep 20
echo "--- journal since pull"
journalctl --user-unit pyefis.service --since "$T0" --no-pager | grep -E "Stock data binding|panel bindings layer|booted screen|Traceback" | sed 's/^.*python[0-9.]*\[[0-9]*\]: //' | head -30
echo "--- press"
PY=~/fix-gateway/.venv/bin/python
$PY - <<'PYEOF'
import fixgw.netfix as n, time, subprocess, os
env=dict(os.environ, WAYLAND_DISPLAY="wayland-0")
c=n.Client("127.0.0.1",3490); c.connect(); time.sleep(0.5)
def shot(name): subprocess.run(["grim","-o","HDMI-A-2",name],env=env,check=True)
def pulse():
    c.writeValue("TSBTN153", True); time.sleep(0.3); c.writeValue("TSBTN153", False)
print("before:", c.read("MAPAIRPORTS")); shot("apt-before.png")
pulse(); time.sleep(3)
print("after press 1:", c.read("MAPAIRPORTS")); shot("apt-after.png")
pulse(); time.sleep(3)
print("after press 2:", c.read("MAPAIRPORTS")); shot("apt-restored.png")
c.disconnect()
PYEOF
ls -l $D/*.png
