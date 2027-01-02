# SPDX-License-Identifier: Apache-2.0
# Build a us-east plates pack holding only KTRI's and KATL's charts from one
# AIRAC cycle's d-TPP, for the device probe. Local evidence only: it is
# never uploaded. Usage: build_probe_pack.py METAFILE WORKDIR
import datetime as dt
import sys

from packtools import make_plates
from packtools.cycles import Cycle
from packtools.dtpp import distinct_pdf_names, parse_metafile

meta, work = sys.argv[1], sys.argv[2]
c = Cycle("2701", dt.date(2027, 1, 21), dt.date(2027, 2, 18))
recs = [r for r in parse_metafile(meta) if r.icao_ident in ("KTRI", "KATL")]
make_plates.fetch_plate_pdfs(distinct_pdf_names(recs), f"{work}/pdfs", cycle=c, jobs=2)
make_plates.make_plate_packs(records=recs, region_map={"KTRI": ["us-east"], "KATL": ["us-east"]},
                             pdf_dir=f"{work}/pdfs", out_dir=f"{work}/out", cycle=c,
                             url_base="https://local.invalid/packs")
