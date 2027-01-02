<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# The variation a procedure's courses were charted in

CRSVAR1 (makerplane-data#532, CAP-213, epic pyEfis#614), part one of three.
Parsers: `arinc424.build_airport_variation_index`,
`arinc424.build_navaid_declination_index`. Builder: `_build_airport_variation`
and `_build_procedures` in `packtools/build/procedures.py`. Pack
`procedures-conus`. One new table and one new column; `schema_version` 5 -> 6.

A coded procedure course is magnetic, in the variation the procedure was
charted with. Until now the pack did not carry that variation, so fix-gateway
and pyEfis turned the courses true with today's variation at the airplane,
and the course came out turned. Bill flew the KHKY ILS RWY 24 on 2026-12-31:
10 nm out, on the GPS final course, the airplane was 0.23 nm off the line
through TAWBA and the runway. The final codes 241.0 magnetic along a line
whose true course is 235.25, so it was charted at 5.75 W. The airport record
and the localizer both read 6.0 W; the live variation, the 2027.0 model, is
7.8 W.

This part stores the variation. Using it is CRSVAR2 and CRSVAR3.

## `airport_variation`

| Column | |
|---|---|
| `airport` | every airport with a procedure in the pack, one row each |
| `variation` | ARINC 424 Magnetic Variation (5.39) from the airport's `PA` record, cols 52-56, in degrees, **positive west**, the sign of the FIX `MAGVAR` key. NULL where the field is blank or true-referenced (`T`), and where the airport has no `PA` record. Never 0 for "not coded". |
| `cycle` | the file's cycle, as on every other table |

The field is a letter and four digits, tenths of a degree: KFNT `W0060` is
6.0, KAST `E0150` is -15.0. Anything else stops the build.

In CIFP 2613 every one of the 13,319 `PA` records is E or W; none is blank or
`T`, and neither is any in 2605, 2611, 2612 or 2701. 398 code `E0000`, all of
them between 86 and 94 W, on the agonic line, so 0.0 is a real value there.
The 2613 build has 3,068 rows, every one with a value; 116 are 0.0.

## `legs.recd_navaid_variation`

ARINC 424 Station Declination (5.66) of the leg's recommended navaid (cols
51-56, with its section and subsection at cols 79-80), positive west: the
localizer's (`PI` cols 91-95), looked up by the leg's own airport, or the VHF
navaid's (`D`, cols 75-79), looked up by its ICAO region. NULL on a leg with no
recommended navaid, one that names an NDB (`DB`, `PN`) or anything else, and
where the field is blank or referenced to true or grid north (`T`, `G`).

In 2613 all 1,279 localizer records and 2,084 VHF navaid records carry E or
W. Of the 201,480 legs, 22,730 name a recommended navaid and 22,579 carry its
declination; the other 151 name an NDB (150) or carry no section (1). Every
VOR or localizer reference resolves.

Why the column as well as the table: the measurement below shows the
airport's value is the right one for a localizer final, but not for a VOR
final.

## Which variation the courses were charted in

`python3 scripts/crsvar_measure.py procedures.pack` on the 2613 build. For
every approach whose common route ends in a `CF` to a runway more than 2 nm
from the fix before it (2,272), the coded course is compared with the true
course of the line between the two fixes. The variation that implies is then
compared with each candidate: |coded - (true + variation)|, degrees.

| Candidate | n | median | 90th | 99th | > 1 | > 2 | max |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2027.0 model at the final (today) | 2,272 | 1.09 | 3.38 | 6.14 | 1,177 | 608 | 11.9 |
| Airport (`PA` 5.39) | 2,272 | 0.24 | 0.55 | 4.96 | 148 | 109 | 10.0 |
| Navaid declination, else airport | 2,272 | 0.21 | 0.47 | 0.61 | 3 | 1 | 10.0 |

By the final's recommended navaid:

| Final flown on | n | model | airport | navaid's own |
|---|---:|---:|---:|---:|
| a localizer | 2,083 | 0.97 / 460 | 0.23 / 9 | 0.22 / 1 |
| a VOR | 171 | 4.52 / 144 | 2.81 / 100 | 0.10 / 0 |
| an NDB | 18 | 0.99 / 4 | 0.09 / 0 | - |

Each cell is the median and the count over 2 degrees.

- **A localizer final** is charted in the airport's variation, and the
  localizer's declination is the same number on 2,059 of the 2,083. Where
  they differ the localizer fits better: PANC 07L/07R (airport 16.0 E,
  localizers 14.0 E, implied 13.9 E), KENW I07L, KRST I13, KBDE I30. The
  residual of about half a degree is the coded course rounded to a whole
  degree.
- **A VOR final** follows the VOR's station declination, which is often years
  old: KTLH VOR RWY 18 is charted with SEMINOLE's 2.0 E against the airport's
  5.0 W. The airport's value leaves 100 of 171 more than 2 degrees off; the
  VOR's leaves none over 0.7.
- **KHKY** I24 and L24, TAWBA to RW24, 4.4 nm: implied 5.75 W, airport 6.0 W,
  IHKY 6.0 W, model 7.8 W. The airport's value leaves 0.25 degrees; the
  model's 2.0, the 0.23 nm Bill saw.
- **The outliers**, against the navaid's declination else the airport's: KIPJ
  I23-Z, CISBU to RW23, implies 4.0 E where every source says 6.0 W, 10
  degrees; that is the coding, not the variation. Then KIER L35 1.4, KECG N10
  (NDB, airport value) 1.1, and nothing else over 1.0. The true course is the
  great-circle course arriving at the runway, the course a `CF` codes; the
  course leaving the fix before it differs by at most 0.25 degree (PABR I08,
  at 71 N) and far less at CONUS latitudes.

So a reader that wants the charted variation for a leg takes
`legs.recd_navaid_variation` where it is set, and the airport's
`airport_variation.variation` otherwise. That choice belongs to CRSVAR2.

## Compatibility

Additive: one table and one column on `legs`. `schema_version` moves 5 -> 6
for the table, by the table-set rule (`packmeta.PROCEDURES_TABLE_SCHEMAS`); a
reader that knows only the earlier tables is unaffected, and pyEfis and
fix-gateway select tables and columns by name. Built from the same CIFP 2613
file, this branch and `dev` before it differ only in the new table and the
new `legs` column: every other table, and every earlier `legs` column, has
the same rows. The current pyEfis (`ProcedureIndex`, `proc_load.assemble`,
`pack_reader.open_pack`) and fix-gateway (`procedures_pack.look_up`) readers
return the same result for every procedure in both packs
([evidence/crsvar1](evidence/crsvar1/README.md)). Editions already published do not carry it; the first that does is the
first cycle built after this change reaches `main`.
