<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Runway profiles in the navdata pack

SVSRWY2 / AER-9187 (makerplane-data#489). Builder:
`packtools/runway_profile.py`, run by `build_airports` in
`packtools/build/__init__.py` after pyEfis `tools/build_airport_db.py`. Pack
`airports-conus`. One new table; the three NASR tables do not change.

pyEfis draws a runway as a straight line between its two NASR end
elevations, because the pack carried nothing else. Real runways are not
straight. At Aspen 15/33 the line is up to 4.9 ft above the surface in
runway 15's touchdown zone and 2.3 ft below it near 33 (pyEfis #1044). This
table carries the surface along the centreline, for the runways where the
source can be trusted.

## `runway_profiles`

| Column | Meaning |
|---|---|
| `site_no`, `rwy_id` | The runway, as in `runways` (primary key). |
| `from_end_id`, `to_end_id` | `heights_ft[0]` is at `from_end_id`, the last height at `to_end_id`. `from_end_id` is the end named first in `rwy_id` (`15` of `15/33`). |
| `points` | Number of heights, at least 2. |
| `heights_ft` | JSON array of surface elevations, ft NAVD 88, evenly spaced along the straight line between the two `runway_ends` positions, both ends included, at most 50 m apart. The first and last equal those ends' `elev_ft`. |
| `source` | `USGS 3DEP 1/3 arc-second`. |
| `end_residual_ft` | How far the raw 3DEP profile missed NASR at its worse end, before anchoring. At most 3 ft. |

**Reading it.** Height at distance `d` from `from_end_id` along a runway of
length `L`: index `x = d / L * (points - 1)`, linear between the two
neighbours. **No row means the straight line**, as before: the runway has no
two surveyed ends, or 3DEP does not cover it, or the profile failed a rule
below. A pyEfis that predates the reader ignores the table.

## How a profile is made

1. Sample USGS 3DEP 1/3 arc-second along the centreline every 10 m (about
   one post), bilinear between posts. 3DEP is NAVD 88 metres on NAD83, the
   same datums as NASR's elevations and positions.
2. Anchor to NASR: subtract the straight line through the two end misses,
   so the profile passes through both NASR end elevations exactly. The
   survey stays the authority; 3DEP only supplies the shape between.
3. Keep it only if (a) a tile exists and no sample is nodata, (b) the raw
   profile meets each NASR end within **3 ft**, and (c) its grade nowhere
   changes by more than **2%** between consecutive 50 m segments.
4. Store every 50 m or closer, rounded to 0.1 ft.

The tiles are read over HTTP range requests (rasterio `/vsicurl/`), one
window per runway, grouped by tile so an airport's runways share blocks. A
build never downloads a whole tile.

## Measured on cycle 2613 (2026-12-27)

All numbers below are from the live `airports-conus` 2613 pack (sha256
`22a401b1...`) and the 3DEP tiles as served that day.

### Aspen 15/33 against the USGS point query

The nine points of the pyEfis #1044 table, re-queried from USGS's Elevation
Point Query Service (EPQS) on the line between the NASR end positions. They
are in `packtools/data/golden_facts.yaml` with a 1 ft tolerance (GLD-001).

| Along 15 -> 33 | EPQS, ft | Stored profile, ft | Straight line, ft |
|---|---|---|---|
| 0% | 7680.5 | 7680.3 | 7680.3 |
| 12.5% | 7695.1 | 7695.1 | 7700.0 |
| 25% | 7715.2 | 7715.4 | 7719.7 |
| 37.5% | 7737.2 | 7737.4 | 7739.4 |
| 50% | 7757.8 | 7757.8 | 7759.1 |
| 62.5% | 7777.0 | 7777.0 | 7778.8 |
| 75% | 7799.7 | 7799.9 | 7798.5 |
| 87.5% | 7820.5 | 7820.6 | 7818.2 |
| 100% | 7838.0 | 7837.9 | 7837.9 |

Worst difference 0.25 ft. EPQS and the tiles are both 3DEP, so this checks
the step (sampling, orientation, anchoring) against an independent read of
the same survey; the touchdown-zone check below is the one against NASR.

### Coverage

8,656 runways have two ends with a position and an elevation. 6,201 get a
profile:

| Without a profile | Runways |
|---|---|
| End residual over 3 ft | 1,923 |
| Grade change over 2% | 491 |
| No 3DEP tile | 35 |
| Nodata under the centreline | 6 |
| Read failed | 0 |

End residual over every sampled runway: p50 0.6 ft, p90 7.7, p99 46.4. The
tail is mostly unpaved strips without a published TDZE (p90 17.8 ft there,
against 2.9 ft on runways with one), where NASR's end positions and
elevations are often not surveyed.

### Why 3 ft

Each runway end with a NASR touchdown-zone elevation, bucketed by its
runway's end residual (no residual or grade rule applied), comparing the
highest profile point in the touchdown zone with the TDZE:

| End residual, ft | Ends | \|diff\| p50, ft | \|diff\| p90, ft | within 1 ft | within 3 ft |
|---|---|---|---|---|---|
| 0 to 1 | 9,037 | 0.10 | 0.40 | 95.6% | 98.0% |
| 1 to 2 | 867 | 0.20 | 1.80 | 81.1% | 93.1% |
| 2 to 3 | 434 | 0.39 | 2.60 | 72.8% | 92.4% |
| 3 to 5 | 432 | 0.60 | 4.04 | 58.3% | 85.2% |
| 5 to 7.5 | 266 | 0.70 | 5.36 | 55.6% | 77.1% |
| 7.5 to 10 | 132 | 1.57 | 8.18 | 44.7% | 58.3% |
| 10 to 15 | 126 | 3.45 | 9.95 | 31.7% | 46.0% |
| 15 to 25 | 72 | 7.95 | 18.18 | 20.8% | 37.5% |
| over 25 | 74 | 8.10 | 55.98 | 24.3% | 33.8% |

Below 3 ft, 92% or more of ends land within 3 ft of the TDZE. Above it the
agreement falls steadily, and a profile whose touchdown zone is 4 ft off at
p90 is no better than the straight line it replaces.

### Why the grade rule

3DEP is a bare-earth model: bridges are removed. A runway on a deck or a
recent embankment therefore reads as the ground beneath it, while both of
its ends still match NASR, so the end residual cannot catch it.

- ATL 10/28 crosses I-285 on a bridge. The profile has a 70 ft pit;
  end residual 0.5 ft. Grade change 37.9%.
- FLL 10R/28L rises over US-1 and the railway on an embankment and bridge.
  Grade change 24.9%; end residual 0.5 ft.
- SUO 16/34 (43.4%) and CWA 17/35 (24.7%) read the same way.

Against them: Aspen 15/33 reads 0.24%, Eagle 07/25 0.32%, Telluride 09/27
0.32%, the four other ATL runways 0.13 to 0.40%. The FAA design standard
allows at most a 2% change of grade on a utility runway (1.5% on the rest,
AC 150/5300-13B) and spreads it over a vertical curve, so 2% between
consecutive 50 m segments is above anything a built runway should read.
The TDZE agreement by grade change (runways already within 3 ft at the
ends):

| Grade change | Ends | \|diff\| p90, ft | within 1 ft | within 3 ft |
|---|---|---|---|---|
| under 1% | 9,281 | 0.41 | 95.5% | 98.1% |
| 1 to 1.5% | 504 | 1.90 | 81.9% | 94.6% |
| 1.5 to 2% | 252 | 2.69 | 77.0% | 92.1% |
| 2 to 3% | 167 | 3.00 | 67.7% | 90.4% |
| 3 to 5% | 82 | 6.00 | 48.8% | 73.2% |
| over 5% | 52 | 11.34 | 57.7% | 69.2% |

### Stored spacing

Each kept profile resampled to the stored spacing and back to 10 m; the
largest difference per runway:

| Spacing | Points in the pack | p50, ft | p90, ft | p99, ft | max, ft |
|---|---|---|---|---|---|
| 25 m | 359,506 | 0.11 | 0.27 | 0.72 | 1.68 |
| 50 m | 184,391 | 0.19 | 0.48 | 1.15 | 2.15 |
| 100 m | 97,034 | 0.30 | 0.79 | 1.48 | 2.43 |

50 m: half the size of 25 m for a quarter-foot at p90. Some of what 50 m
drops is 10 m texture in the DEM rather than the runway.

### Pack-wide check: the touchdown zones

NASR's TDZE is defined as the highest elevation in the first 3,000 ft of the
landing surface. For every runway end with a TDZE and a stored profile, the
highest stored point in the first 3,000 ft from its landing threshold (the
displaced threshold where NASR has one) is compared with it. `packtool
runway-profiles <db> --check-only` prints it.

| | Ends | \|diff\| p50, ft | \|diff\| p90, ft | \|diff\| p99, ft | within 1 ft |
|---|---|---|---|---|---|
| Stored profile | 10,037 | 0.10 | 0.50 | 7.11 | 94.4% |
| Straight line, same ends | 10,037 | 0.50 | 4.58 | 13.28 | 61.0% |

Signed, profile minus TDZE: p1 -2.4 ft, p50 +0.0, p99 +4.9. The profile is
closer to the TDZE than the straight line at 5,690 ends, further at 992, and
within 0.05 ft of it at 3,355.

**The tail.** 223 ends differ by more than 3 ft (60 by more than 10):

- **156 are NASR disagreeing with itself.** At 105 the straight line between
  NASR's own end elevations misses the TDZE by more than 3 ft in the same
  direction; at 44 the TDZE equals that end's threshold elevation on a
  runway that climbs away from it (24PS 23: TDZE 1669.0, threshold 1669.0,
  the runway rises 60 ft); at 7 the TDZE is below both end elevations, which
  a highest-point figure cannot be (O26 13/31: ends 3691.4 and 3709.8, TDZE
  3620.4). No profile anchored to those ends can match such a TDZE.
- **64 are further from the TDZE than the straight line**, by 3 to 17 ft.
  Many are runways NASR publishes as level, both ends and the TDZE the same
  figure (6A1, LQR, N85, ADT, Y58, NVD): the profile finds 3 to 9 ft of
  crown or hump that the published figures cannot show.
- 3 others.

**Which side is right.** For every end that is more than 3 ft from its
TDZE *and* further from it than the straight line (124 ends, a wider set
than the 64, since it includes ends from the first group), the profile's
highest touchdown-zone point was compared with EPQS at the same spot. EPQS
is a separate USGS service over 3DEP, and it does not read the same raster
as the 1/3 arc-second tiles everywhere (at HIF, below, the two differ by
10 ft), so it is a second read of the ground, though not an independent
survey:

| Profile minus EPQS at the touchdown-zone peak | Ends |
|---|---|
| within 1 ft | 95 |
| 1 to 2 ft | 19 |
| 2 to 3 ft | 8 |
| over 3 ft | 2 |

Where the profile and NASR disagree, the ground sides with the profile at
114 of 124 ends within 2 ft. At N85 13/31, for instance, NASR's ends are
444.0 and 458.7 ft with TDZEs to match, and both the profile and EPQS put
the middle of the runway at 467 to 468 ft.

**The one profile defect found: HIF 14/32** (Hill AFB, the 2 ends over
3 ft). The 1/3 arc-second tile reads up to 10 ft above EPQS along the first
half (25% along: profile 4798.6, EPQS 4788.2, NASR TDZE 4786.0), while EPQS
agrees with NASR. Its end residual (1.4 ft) and grade change are inside the
rules, so nothing in the step catches it. Which 3DEP source each reads
there was not established. It is
one runway of 6,201 in this check; a layer defect that does not reach the
touchdown zone of an end with a TDZE would not show here at all.

### Build time and size

- **Time.** 8 min 52 s for the whole 2613 pack with 8 threads (the build's
  default) from the agent workspace, reading 1,085 tiles; 5 min 36 s with
  16. The navdata pack is built once per NASR cycle (the nightly run skips
  a cycle already published), so this lands on the day a new cycle is
  built, not every night.
- **Size.** `airports-conus` 2613 grows from 5,783,552 to 7,532,544 bytes
  (both vacuumed), +1.75 MB (+30%). The heights are 1.15 MB of it.

## Guards

- `schema_guard` floor: `runway_profiles` must hold 3,100 rows (50% of
  6,201). The step writes no row on a read failure rather than failing, so
  this floor is what refuses a build during a 3DEP outage instead of
  shipping straight lines. An empty table fails too, as every table does.
- GLD-001: the nine Aspen facts, 1 ft tolerance.

## Out of scope

- Drawing the profile: the pyEfis item that depends on this one.
- Airports outside 3DEP coverage, including the provider packs built from
  OurAirports (`airports-canada`): they keep the straight line.
- NASR's displaced-threshold elevation column.

## Re-running

```bash
pip install -e .[profiles]
packtool runway-profiles airports.sqlite --tdz-csv tdz.csv   # write the table, then compare
packtool runway-profiles airports.sqlite --check-only        # compare only
```
