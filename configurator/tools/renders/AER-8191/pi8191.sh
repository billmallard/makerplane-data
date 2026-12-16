#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
# AER-8191: device frames for the SVSNIGHT1 twin at the four preview poses
# (pyEfis tools/export_svs_preview_patch.py SCENES), scene palette day and
# night at DIM 100 and night at DIM 50. svs_capture --offscreen --terrain-only
# on eglfs, beside the live pyEfis (no restart), from a throwaway clone of
# the pyEfis commit given as $3. Usage: sh pi8191.sh PYTHON DATA_ROOT SHA
set -u
PY=$1; D=$2; SHA=$3
W=$HOME/bench-scratch/aer8191
mkdir -p $W/out; cd $W
[ -d src ] || git clone -q https://github.com/billmallard/pyEfis.git src
git -C src fetch -q origin && git -C src checkout -q --detach $SHA
echo "pyefis=$(git -C src rev-parse HEAD)" > out/revs.txt
TILES=$D/terrain/tiles; NASR=$D/navdata/current/airports.sqlite
WATER=$D/water/current/water.sqlite
while read name lat lon alt head; do
  for v in day:100 night:100 night:50; do
    pal=${v%:*}; dim=${v#*:}
    ( cd src && QT_QPA_PLATFORM=eglfs QT_QPA_EGLFS_KMS_CONFIG=$HOME/eglfs_hdmi.json \
        PYTHONPATH=$W/src/src timeout 300 $PY tools/svs_capture.py \
        --out $W/out/${name}_${pal}_dim${dim}.png --lat $lat --lon $lon --alt $alt \
        --heading $head --tiles $TILES --nasr $NASR --water $WATER \
        --offscreen --width 800 --height 480 --range 15 --terrain-only \
        --scene-palette $pal --dim $dim ) > out/${name}_${pal}_dim${dim}.log 2>&1
    echo "$name $pal $dim rc=$?"
  done
done <<SCENES
coastal 34.4275 -119.8546 2500 0
mountains 39.20 -106.85 12500 150
approach 37.96933 -107.98168 10500 105
final 34.42721 -119.87481 611 89
SCENES
echo DONE
