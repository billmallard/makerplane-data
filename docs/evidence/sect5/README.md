# SECT5 evidence: chart registration, edition 2026-12-24

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

The registration gate (`packtools/chart_registration.py`), measured on every
chart of the five US region builds of FAA VFR edition 2026-12-24, against
`airports-conus-2613` (NASR, from the signed manifest). Built and measured
on 2026-12-18 on this agent's 8-core build container. `docs/charts.md`,
"Registration", has the numbers and the limits.

| File | What |
|---|---|
| `registration_261224.json` | per region build, the report's `registration` block: per chart, candidates, found, median, p90, max, median east and north offset, the three worst airports, judged or not |
| `pipeline_vs_source_261224.json` | per Sectional, the same disc filter on the FAA GeoTIFF and on our tiles. `src_*` is the FAA's drawing against NASR, `pipe_*` is what our crop, warp and tiles add. Discs only |
| `mutation_builds.txt` | Denver SEC and Denver TAC rebuilt with the warp moved 0, 8 and 12 source px north |
| `limits.png` | every judged chart's median and median offset against its limit; per chart, the region build with the most measurable airports |
| `airports.png` | four airports in the native tiles, NASR against what the filter found |
| `remeasure.py` | the measurement on a build tree; writes a region's report block plus every found airport |
| `srcdiff.py` | the GeoTIFF-against-tiles split |
| `mutbuild.py` | the moved-warp builds |
| `render_evidence.py` | the two pictures |

Nothing here is a pack; packs are never committed. The build trees are
the `tree/` directories `make_charts.run` leaves in its work dir.

```bash
pip install -e .[charts]
packtool fetch-pack airports-conus --dest work/airports --date 2026-12-18   # airports-conus-2613
A=work/airports/airports-conus-2613.pack

# one build per region; each leaves work/<region>/tree and a build report
for r in us-central us-west us-east us-south alaska; do
  packtool make-charts --edition next --date 2026-12-12 --region $r -j 8 \
      --work work/$r --out work/$r/out --airports $A --report work/$r/report.json
done

# per region, the charts it drew (the report's "charts" keys, '|'-joined)
CH=$(python -c "import json; print('|'.join(json.load(open('work/us-west/report.json'))['charts']))")
python docs/evidence/sect5/remeasure.py work/us-west/tree $A "$CH" work/r_us-west.json

# the FAA GeoTIFFs, one directory per zip (unzip each chart's zip into ed1224/<zip stem>/)
python docs/evidence/sect5/srcdiff.py $A work/r_us-west.json ed1224 work/d_us-west.json "$CH"

# moved warp: WORK/zip holds Denver.zip and Denver_TAC.zip
for n in 0 8 12; do python docs/evidence/sect5/mutbuild.py $n work/mut $A; done

python docs/evidence/sect5/render_evidence.py limits
python docs/evidence/sect5/render_evidence.py airports $A docs/evidence/sect5/airports.png \
    "work/us-west/tree:Denver SEC.tif:EIK" "work/alaska/tree:Bethel SEC.tif:AKI" \
    "work/us-central/tree:Dallas-Ft Worth TAC.tif:0F2" "work/mut/tree:Denver SEC.tif:EIK"
```

`registration_261224.json` came from `remeasure.py` on each region's tree,
not from the build log. The builds ran while the filter was still being
tuned, so the measurement was re-run on the finished trees with the final
code. The tiles are the same either way: the check only reads them.
