#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
C=~/makerplane/pyefis/config
T0=$(date -u +%FT%TZ); echo "start $T0"
~/.local/bin/pyefis-data config-pull 2>&1 | grep -v "BENCH UNIT" | tail -8
echo "--- files"
ls $C/databindings/
test -e $C/databindings/managed.yaml && echo "managed.yaml PRESENT" || echo "managed.yaml absent"
grep -n "DATABINDING" $C/preferences.yaml.custom || echo "no DATABINDING token in preferences.yaml.custom"
grep "config_version" ~/.makerplane/pyefis/data.yaml
grep -c "managed.yaml" $C/.panel_backup/manifest.txt; grep "databindings" $C/.panel_backup/manifest.txt
sleep 20
echo "--- journal since pull: override lines"
journalctl --user-unit pyefis.service --since "$T0" --no-pager | grep -c "Stock data binding"
journalctl --user-unit pyefis.service --since "$T0" --no-pager | grep -E "booted screen|Traceback" | sed 's/^.*\]: //' | head -3
