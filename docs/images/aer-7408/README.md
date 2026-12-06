<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# AER-7408: `ASP-004` on a local 2612 build

Evidence for the `ASP-004` section of `docs/pack_report.md`.

| File | What it is |
|---|---|
| `airspace-conus-2612.report.json` | the record `report.build_report` writes for the 2612 build, with `--inputs` and `--airports`; `ASP-001`..`004` pass, and `metrics.ASP-004` lists the declared exceptions and which ones were used |
| `asp004_mutations_2612.md` | `ASP-004` on that build, unchanged and with each of QA's four mutations |
| `asp004_adds_exceptions.md` | for each declared exception, whether the FAA's ADDS airspace (built from NASR) also leaves the airport outside |

## Inputs

- CIFP 2612: `https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_261126.zip`,
  downloaded 2026-12-06, sha256 `9bf85e1d01882b215b0d4b0e3ed3c056034d24f453c8cbf9554aa84337ea8e64`.
- `airports-conus` 2612, the live published pack:
  `https://navdata.aerocommons.org/packs/airports-conus-2612.pack`, sha256
  `4d92db795da05d88f22ee074adfd137852cac2a58548addc5f350936f89e02dd` (matches
  the signed manifest).
- The built pack: 2,867 rows, sha256
  `0889df1917643e6570e173220a9665614a3cc9deaad89832c32ec0fe95bd3d61`.
  Device acceptance was off (`probe=False`), so `ACC-001` is not-run in the
  record. The record is not a gate decision. It was written at `fbbffb8`,
  the commit QA accepted, while `airspace` was still in `UNGATED`, so it
  says `"gated": false`; rerun on a later commit, it says `true`.

## Commands

```bash
mkdir -p work/cifp && cd work
curl -sSfLO https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_261126.zip
curl -sSfL -o apt2612.pack https://navdata.aerocommons.org/packs/airports-conus-2612.pack
python -c "import zipfile; zipfile.ZipFile('CIFP_261126.zip').extractall('cifp')"
cd ..
python - <<'EOF'
import json
from packtools import report
from packtools.build.airspace_cifp import build_airspace_cifp
from packtools.packmeta import PackMeta, embed_sqlite
build_airspace_cifp("work/cifp", "work/airspace-conus-2612.pack")
embed_sqlite("work/airspace-conus-2612.pack", PackMeta(
    id="airspace-conus", kind="airspace", cycle="2612", effective="2026-11-26",
    expires="2026-12-24", attribution="FAA CIFP (public domain)",
    license="LicenseRef-us-public-domain"))
rec = report.build_report("work/airspace-conus-2612.pack", origin="federal",
                          first_edition=True, inputs="work/cifp",
                          airports="work/apt2612.pack", probe=False)
open("airspace-conus-2612.report.json", "w").write(
    json.dumps(rec, indent=1, sort_keys=True) + "\n")
EOF
python -m tests.asp_mutations work/airspace-conus-2612.pack work/cifp work/apt2612.pack
python scripts/asp004_adds_check.py work/apt2612.pack
```

The mutation run writes a copy of the pack beside it, mutates the copy, and
deletes it at the end. The first command takes about 5 seconds; the
mutation run takes about 75 seconds.
