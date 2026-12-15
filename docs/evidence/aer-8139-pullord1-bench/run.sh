#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# AER-8139 bench run on the Pi 5. Runs under the bench lock; the trap stops
# the local server whatever happens. Teardown: a real --maintenance pull.
set -u
B=$HOME/bench-scratch/aer8139
PY=$HOME/pyefis-data-venv/bin/python3
export PATH=$HOME/.local/bin:$PATH
cd $B
$PY make_served.py served_v42.yaml served_bench.yaml || exit 1
$PY serve.py served_bench.yaml 9420 8939 & SRV=$!
trap 'kill $SRV 2>/dev/null' EXIT INT TERM
sleep 1
URL=http://127.0.0.1:8939
pid() { systemctl --user show "$1" -p MainPID --value; }
warns() { systemctl --user status pyefis -n 3000 --no-pager | grep "\[$1\]" | grep "not in the database"; }
c_now() { grep -E "^\s+c:" $HOME/makerplane/fixgw/config/preferences.yaml.custom; }

echo "== start: fixgw $(pid fixgw) pyefis $(pid pyefis) $(c_now)"
echo "== 1 control: boot-mode pull (panel installed, pyEfis restarted, gateway not)"
PYTHONPATH=$B/code $PY -m pyefis_data.cli config-pull --configurator-url $URL; echo "rc=$?"
P=$(pid pyefis); sleep 20
echo "-- fixgw $(pid fixgw) pyefis $P $(c_now); warnings from pyEfis[$P]:"; warns $P | sed 's/^.*python[^:]*: //' | head -8

echo "== 2 fix: --maintenance pull, branch code"
G0=$(pid fixgw)
PYTHONPATH=$B/code $PY -m pyefis_data.cli config-pull --maintenance --configurator-url $URL; echo "rc=$?"
P=$(pid pyefis); sleep 20
echo "-- fixgw $G0 -> $(pid fixgw) pyefis $P $(c_now); warnings from pyEfis[$P]: $(warns $P | wc -l)"
warns $P | head -3

echo "== 3 restore: real --maintenance pull from the configurator"
kill $SRV
PYTHONPATH=$B/code $PY -m pyefis_data.cli config-pull --maintenance; echo "rc=$?"
sleep 20
echo "-- fixgw $(pid fixgw) pyefis $(pid pyefis) $(systemctl --user is-active fixgw pyefis | tr '\n' ' ') $(c_now)"
grep -E "^(config_version|config_etag)" $HOME/.makerplane/pyefis/data.yaml
