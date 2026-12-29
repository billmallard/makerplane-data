<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Runway threshold elevation in the procedures pack

AER-9164 / VNAV2b. Parser: `arinc424.build_threshold_index`. Builder:
`_build_procedures` in `packtools/build/procedures.py`. Pack
`procedures-conus`. One new column, so `schema_version` does not move.

The `flightplan` engine scales the vertical deviation about the glidepath
intercept point (GPIP), `TCH / tan(GPA)` beyond the runway threshold. The
pack already carries the glidepath angle (`legs.vertical_angle_deg`,
[service_levels.md](service_levels.md)) and the altitude coded at the
missed approach point, which on a runway is threshold elevation plus TCH. It
did not carry either part of that sum on its own. This column carries the
elevation, so the engine can take the TCH out.

## `legs.threshold_elev_ft`

ARINC 424 Landing Threshold Elevation (5.68), cols 67-71 of the runway
(`PG`) primary record: feet MSL, five digits, or a minus and four below sea
level (`00565`, `-0001`). It is stored on every procedure leg whose fix is a
runway (`fix_type` `runway`, the leg's `PG` reference), looked up by the
leg's own airport and the runway ident. It is NULL on every other leg, and
where the field is blank. A value that is neither stops the build.

In CIFP 2613 every one of the 17,052 `PG` records carries it; 27 are
negative. The test fixture's KSSF RW28 reads 565 ft.

### Reading it: the approach's TCH

On the leg to the runway, `alt1_ft - threshold_elev_ft` is the approach's
threshold crossing height. KSSF R28: the RW28 leg codes 605 ft and -3.00
degrees, RW28's threshold is 565 ft, so the TCH is 40 ft, which is the TCH in
R28's FAS block too.

- **No runway leg**, or NULL elevation: the source does not place the GPIP.
  Fall back to the threshold. That is also every pack built before this
  column. A reader selects the column by name and treats its absence as NULL.
- **An implied TCH that is not plausible** is in the data. In 2613, of the
  6,506 RNAV (GPS/RNP) approaches whose coded angle runs to a runway leg,
  6,503 give 0 to 100 ft, one of them exactly 0 (PFTO RNV-A). Three give
  more: KCLW RNV-A 473 ft, KHJO RNV-B 520 ft and KRUG R30 611 ft (its runway
  leg codes 2,160 ft against a 1,549 ft threshold). Where the approach has an FAS block,
  `fas_blocks.tch` is the TCH coded for that approach's path and is the
  better source. The engine owns the bound and the fallback; this pack stores
  what is coded.

## Why the elevation and not the TCH

The same `PG` record carries Threshold Crossing Height (5.67, cols 76-77),
but it is the TCH of whichever approach its TCH Value Indicator (5.270, col
81) names: `I` ILS, `R` RNAV, `V` visual glide slope, `D` a default. In 2613
that is `D` on 9,480 runways, `R` on 4,940, `V` on 1,369, `I` on 1,263. On an
RNAV approach to a runway whose indicator is `I` or `V`, that is another
procedure's TCH.

Checked against every FAS block in the 2613 build that codes a TCH (all
4,196 LPV blocks and 545 of the 719 LP blocks) and whose approach has a
runway leg with a coded angle, 4,601 blocks, converting metres to feet and
comparing with each block's own approach:

| Source | Within 1 ft of the FAS TCH | More than 1 ft off |
|---|---:|---:|
| Runway-leg `alt1_ft` less 5.68 | 4,571 | 30 |
| `PG` 5.67 TCH | 4,451 | 150 |

24 of the 30 are 1 to 3 ft, from the FAS block's tenths against whole-foot
altitudes. Six are more than 3 ft off and are disagreements in the source:
4A4 R10 (33 ft against 41.0), KBZN R12-Y (34 against 52.5), KCLM R27 (60
against 49.9), KLYO R35 (41 against 45.0), KRUG R30 (above) and Y19 R13 (50
against 55.0). Across all 6,506 approaches above, the `PG` TCH differs from
the runway-leg altitude less the elevation on 1,063.

The elevation is filled in on every runway, means one thing whatever the
approach, and gives the approach's own TCH through its own coded altitude.
The `PG` TCH does none of those reliably, so it is not stored.

## Compatibility

Additive: one column on `legs`. `schema_version` is read from the table set
(`packmeta.PROCEDURES_TABLE_SCHEMAS`) and does not move, by the published
rule that a new column does not; the full 2613 build still detects as 5. Built
from the same CIFP 2613 file, this branch and the one before it
(makerplane-data#490) differ only in the `legs` DDL: every table has the same
rows on the earlier columns. 9,102 of the 201,480 legs name a runway, and all
9,102 carry the elevation (-185 to 9,931 ft); no other leg does.
Editions already published do not carry it; the first that does is the first
cycle built after this change reaches `main`.
