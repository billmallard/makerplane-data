<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# CRSVAR1 evidence: the variation the courses were charted in (AER-9632)

Both runs use FAA CIFP cycle 2613 (`CIFP_261224.zip`, member `FAACIFP18`),
built twice with `packtools.build.procedures.build_procedures`: once on
`dev` before this change (261f17c, `base`) and once on this branch (`new`).

## `measure_2613.txt`: which variation explains the coded finals

The output of `scripts/crsvar_measure.py` on the `new` build; every number in
[docs/course_variation.md](../../course_variation.md) comes from it.

```bash
python3 -c "from packtools.build.procedures import build_procedures; \
    build_procedures('<dir holding FAACIFP18>', 'new.pack')"
python3 scripts/crsvar_measure.py new.pack > measure_2613.txt
```

## `readers_diff_2613.txt`: the current readers see no change

`readers_diff.py` opens a pack with the readers as they are on `dev` today,
pyEfis 5d89912 and fix-gateway 64019be, and hashes everything they return:
`pack_reader.open_pack`; for every procedure, `ProcedureIndex` procedures,
runways, transitions and legs, and `proc_load.assemble` for up to three
transitions and two runways; for every approach, fix-gateway's
`procedures_pack.look_up` of its common route as a loaded plan. One digest
per reader.

- `base` and `new` give the same two digests over 14,326 procedures,
  36,708 assemblies (3,458 refusals, the same ones) and 10,165 look-ups.
- `pert` is `new` with one leg changed, KHKY I24's RW24 leg: course 241.0
  to 242.0, vertical angle -3.00 to -3.10. Both digests change, so the check
  sees a one-leg difference in either reader.

Each pack had `pack_meta` embedded first, as a published pack does:

```bash
python3 -c "from packtools import packmeta; from packtools.packmeta import PackMeta; \
    packmeta.embed_sqlite('new.pack', PackMeta(id='procedures-conus', kind='procedures', cycle='2613'))"
python3 docs/evidence/crsvar1/readers_diff.py new.pack <dir holding pyEfis/ and fix-gateway/>
```

The run used this script with the two checkouts at a fixed path; the
committed copy takes that path as its second argument and is otherwise the
same.
