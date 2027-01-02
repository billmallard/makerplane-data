<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Vertical angle and levels of service in the procedures pack

AER-9154 / VNAV2b. Parser: `arinc424._decode_vertical_angle` and
`arinc424.iter_service_levels`. Builder: `_build_procedures` and
`_build_service_levels` in `packtools/build/procedures.py`. Pack
`procedures-conus`, `schema_version` 5.

The `flightplan` engine needs two facts to fly LNAV/VNAV and LNAV+V on an
approach: the vertical angle coded on the final legs, and which levels of
service the approach authorizes. Without the second, an approach with
LNAV/VNAV minima and an LNAV-only approach that codes an advisory angle look
the same.

## `legs.vertical_angle_deg`

ARINC 424 Vertical Angle (5.70), cols 103-106 of the `PD`/`PE`/`PF` primary
record. A sign and three digits in hundredths of a degree, negative
descending: `-300` is stored as `-3.00`. NULL where the field is blank.

In CIFP 2613 it is coded on 14,784 legs, all of them approach (`PF`) legs.
The range is `-8.91` to `0.00`. 866 legs code ` 000`, 864 of them on a
missed approach point leg, and that `0.0` is stored as coded: a reader
treats it as no descent path, not as a level one. A value the parser cannot
read (not a sign or blank followed by three digits) stops the build, so an
angle is never quietly lost.

## `service_levels`

```sql
CREATE TABLE service_levels (
    proc_id     INTEGER NOT NULL REFERENCES procedures(id),
    level       TEXT NOT NULL,     -- LPV | LP | LNAV/VNAV | LNAV
    authorized  INTEGER NOT NULL   -- 1 = A, 0 = N
);
CREATE UNIQUE INDEX idx_svc_proc ON service_levels(proc_id, level);
```

One row per level the approach's `W` continuation names. That record is the
`PF` continuation (continuation number 2 in every 2613 case) whose
application type, col 40, is `W`. From col 41 it carries 11-character
slots: Level of Service Authorized (ARINC 424 5.276), one character, `A` or
`N`, then Level of Service Name (5.275), ten characters, as CIFP spells it.

What the slots hold, from all 6,743 `W` records in CIFP 2613 (one per
approach):

| Slot | Cols | Named | Coded `N`, name blank | Blank |
|---|---|---|---:|---:|
| 1 | 41-51 | `LPV` 4,191, `LP` 719 | 1,403 | 430 |
| 2 | 52-62 | `LNAV/VNAV` 4,082 | 2,231 | 430 |
| 3 | 63-73 | `LNAV` 6,265 | 45 | 433 |
| 4 | 74-84 | never | never | 6,743 |

Slots 2 and 3 only ever name one level each, so a nameless `N` there
stands for that level: LNAV/VNAV in slot 2, LNAV in slot 3. The build
records it with `authorized` 0. Slot 1 names LPV or LP, so a nameless `N`
there could be either and is not recorded. The 430 all-blank records are
the 428 RNAV (RNP) approaches (route type `H`) and KGUC R07 and R25. They
code only RNP values further along the record, and they get no rows.

**Where the layout comes from.** The field numbers are ARINC 424's. The
ARINC 424 text itself was not in hand for this work, so the slot-to-level
mapping above is what the FAA's data shows, not a reading of the standard.
The build therefore refuses anything outside it: a name in the wrong slot, a
name it does not know (GLS, say), anything in slot 4, an authorized flag
other than `A`, `N` or blank, an `A` with no name, or a name with no flag.
It also refuses a `W` record whose approach has no legs, two rows for one
level, and a build that stores no rows at all.

Examples from the test fixture:

| Approach | `W` slots | Rows |
|---|---|---|
| KSSF R28 | `ALPV` `ALNAV/VNAV` `ALNAV` | LPV 1, LNAV/VNAV 1, LNAV 1 |
| PAMR R08-Y | `ALPV` `N` `ALNAV` | LPV 1, LNAV/VNAV 0, LNAV 1 |
| PAMR R08-Z | `ALP` `N` `ALNAV` | LP 1, LNAV/VNAV 0, LNAV 1 |
| KABQ H21-Y | all blank | none |

### Reading it

- **No rows** for an approach means the source did not say. That is every
  non-RNAV approach (ILS, VOR, ...), the RNAV (RNP) approaches, and every
  approach in a pack built before this table existed. Read it as lateral
  guidance only. Do not infer a level from a coded vertical angle.
- **`authorized` 0** is the chart's "not authorized" (`N/A`) for that line
  of minima. It is not the same as no row.
- A pack older than `schema_version` 5 has neither the column nor the
  table. A reader checks `pack_meta.schema_version` or the table list first.

## Compatibility

Additive. A full 2613 build from this branch and from `dev` gives
row-for-row identical tables apart from the one new column on `legs`. The
new objects are `service_levels`, its index and `legs.vertical_angle_deg`.
`schema_version` moves from 4 to 5.

Editions already published (2612, 2613) do not carry them. The nightly
skips an edition already in the store and runs from `main`, so the first
edition that does is the first cycle built after this change reaches `main`.
