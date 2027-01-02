# PLATEPUB1 evidence: the plates probe on the Pi 5, cycle 2701

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

AER-9383, `billmallard/makerplane-data#510`. Measured 2026-12-29.

`ktri_r09_2701.png`: the plate pyEfis's `PlateIndex.plate_for_approach("KTRI",
"R09")` returns from a plates pack laid out as the device installs it, drawn by
the viewer's `PlateRenderer` at 800 x 1200 on the Pi 5 (pyEfis `b648b815`,
system Qt PDF, offscreen). It is what the CHARTS key looks up and renders, not
a capture of the glass: the Pi runs eglfs and has no screenshot.

The pack holds only KTRI's and KATL's 132 chart records from the FAA's 2701
d-TPP (35,508,224 bytes); it was built locally and never uploaded.

```bash
curl -o meta2701.xml https://aeronav.faa.gov/d-tpp/2701/xml_data/d-tpp_Metafile.xml
python3 docs/evidence/platepub1/build_probe_pack.py meta2701.xml work
#   -> work/out/packs/plates-us-east-2701.pack
# on the Pi, with this branch's packtools on PYTHONPATH:
QT_QPA_PLATFORM=offscreen PYTHONPATH=$HOME/pyEfis/src:. \
  ~/pyEfis/.venv/bin/python -m packtools.device_probe plates plates-us-east-2701.pack
QT_QPA_PLATFORM=offscreen PYTHONPATH=$HOME/pyEfis/src:. \
  ~/pyEfis/.venv/bin/python docs/evidence/platepub1/render_plate.py plates-us-east-2701.pack ktri_r09_2701.png
```

The probe (ACC-001) on that pack, all six queries passing:

| Query | Count | Min |
|---|---:|---:|
| KTRI R09: CHARTS finds RNAV (GPS) RWY 09 | 1 | 1 |
| KTRI RNAV (GPS) RWY 09: page 1 draws ink | 27,072 | 2,000 |
| KTRI airport diagram | 1 | 1 |
| KATL I08L: CHARTS finds ILS OR LOC RWY 08L | 1 | 1 |
| KATL ILS OR LOC RWY 08L: page 1 draws ink | 38,129 | 2,000 |
| KATL airport diagram | 1 | 1 |

Negative control, on a pack whose KTRI plate bytes were replaced with a
one-line non-page PDF and whose KATL approaches were removed: the KTRI ink
query read 0, and both KATL approach queries failed; the diagram queries
still passed.
