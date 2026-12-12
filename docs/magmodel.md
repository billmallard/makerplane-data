<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# The `magmodel` pack: World Magnetic Model coefficients for fix-gateway

Status: **built and installable; not yet published** (MAGVAR2a, AER-7892). The
builder, the kind record and the device install are on this branch. Nothing
writes a `magmodel` pack to the live manifest: `build-pack --upload` refuses
the kind until the publish gate has checks for it, and the first publish needs
Bill's approval after the kind reaches `main`.

## What it is for

fix-gateway computes magnetic variation (`MAGVAR`) from position with the World
Magnetic Model. It ships one model built in (WMM2025 today). Bill's call on
MAGVAR2 (AER-7889): the built-in model is the fallback, and a model delivered
by data pack overrides it when the pack's model is newer. This pack is that
delivery. fix-gateway decides which model to use (`fixgw/magmodel`,
`load_pack()` and `select()`, documented in its `doc/plugins/compute.rst`
under `magvar`); this repo only builds and installs the document.

A new WMM comes out every five years (WMM2030 is due about December 2029).
NCEI has also issued an out-of-cycle release once (WMM2015v2, 2019). Either
reaches aircraft through this pack without a fix-gateway release.

## Source

NCEI's coefficient zip, `WMM<year>COF.zip`. For WMM2025:
`https://www.ncei.noaa.gov/sites/default/files/2024-12/WMM2025COF.zip`. It
holds `WMM2025.COF`, an identical `WMM.COF`, `WMM2025_TestValues.txt` (100
rows, 2025.0 to 2029.5) and a README. The builder reads the named `.COF` and
the test values, and checks that `WMM.COF` is byte-identical to the named
`.COF`.

NCEI's WMM page: "The WMM source code is in the public domain and not licensed
or under copyright. The information and software may be used freely by the
public." The pack records it as `LicenseRef-US-Government-Work`. Its
attribution names NCEI and the British Geological Survey, and says that the
material is US government material and not subject to copyright protection in
the US, as 17 U.S.C. 403 asks.

## The document (`mp-magmodel/1`)

One JSON object, written with sorted keys and fixed separators. The fields are
the ones fix-gateway's `load_pack()` reads; change one only together with
fix-gateway (on AER-7889).

| Field | Value |
|---|---|
| `schema` | `"mp-magmodel/1"` |
| `model` | `"WMM"` |
| `version` | NCEI's name without the header's hyphen: `"WMM2025"`, `"WMM2025v2"` |
| `epoch` | decimal year, the `.COF` header's (`2025.0`) |
| `valid_until` | decimal year, epoch + 5 (`2030.0`) |
| `cof` | the `.COF` file verbatim, as text |
| `cof_sha256` | hex sha256 of `cof`, UTF-8 |
| `checks` | every row of `<model>_TestValues.txt`, fields 1-5: `{year, alt_km, lat, lon, decl}` |
| `license`, `license_url`, `attribution` | as above |
| `sources` | `[{url, sha256, retrieved}]`: the zip's URL, its sha256, when it was downloaded |
| `pack_meta` | added by `build-pack` (`packmeta.embed_json`) |

## Fail-closed checks (the build)

`packtool make-magmodel` writes nothing, and exits 2, when:

- the zip has no single named `<model>.COF`, no `<model>_TestValues.txt`, or a
  `WMM.COF` that differs from the named `.COF`;
- the `.COF` header's model name is not a WMM name, or differs from the zip's
  file names (header `WMM-2030` in `WMM2025.COF`);
- the header's epoch is not the year in the model's name;
- a coefficient line does not parse, a coefficient is repeated or missing, an
  order-0 coefficient has a non-zero `h`, or the `9999...` trailer is missing;
- a test value falls outside the model's five-year validity;
- there are fewer than 10 test values, or the model misses any one of them by
  more than 0.006 deg of declination.

The last check runs this repo's own synthesis of the model
(`packtools.magmodel.Model`), written from the WMM technical report (NOAA
Technical Report NESDIS/NCEI, "The US/UK World Magnetic Model for 2025-2030",
section 1.2). fix-gateway's synthesis is GPL-2.0-or-later and is not copied
here. On WMM2025 the worst miss over NCEI's 100 rows is 0.0050 deg, which is
NCEI's own rounding to 0.01. A test value moved by 0.01 deg is therefore not
always caught (on the first row, -99.78 for -99.77 still passes); one moved by
0.02 is. The tolerance is fix-gateway's `CHECK_TOLERANCE`, so a pack this
builder accepts is one the device accepts.

## Currency

A model is current for its whole life, not for a short cycle. `build-pack
--kind magmodel` takes the pack's cycle from the document's `version`
(`WMM2025`), `effective` from its `epoch` (2025-01-01) and `expires` from its
`valid_until` (2030-01-01). A next model published before its epoch is staged
as the next cycle, and the first update run on or after its epoch makes it
current (simulated with WMM2025 and a WMM2030 stand-in on 2029-12-20 and
2030-01-02). fix-gateway also refuses a pack model whose epoch has not begun.
With no next model in the catalog, the device shows the pack as EXPIRES in the
week before 2030-01-01 and EXPIRED after it, and fix-gateway keeps computing
MAGVAR from whichever model it has.

`Manifest.select()` ranks equal effective dates by cycle string, so
`WMM2025v2` outranks `WMM2025`. Both have the epoch 2025.0.

## The device

The kind is tracked by default (`DEFAULT_TRACK_KINDS`). The updater installs a
pack after the manifest signature and pack sha256 checks, at
`<root>/magmodel/current/magmodel.json` with the `current` symlink flipped,
the same way as `gnss`. fix-gateway looks for it under `~/makerplane-data/`
first, then `/data/makerplane-data/`, every 60 s. The installed pack is a row
of `pyefis-data status` and `status.json` ("Magnetic Model").

## Building one

```bash
packtool make-magmodel --out work/magmodel/magmodel.json            # fetch WMM2025
packtool make-magmodel --zip WMM2025COF.zip --retrieved 2026-12-12T00:00:00Z \
    --out work/magmodel/magmodel.json                                # a local copy
packtool build-pack work/magmodel/magmodel.json --id magmodel-wmm --kind magmodel \
    --sec keys/minisign.sec
```

For a new model, pass its zip's NCEI URL with `--url`.

## Tests

`tests/test_magmodel.py` builds from NCEI's WMM2025 zip, recorded under
`tests/fixtures/magmodel/`, and breaks one thing at a time for each refusal.
`test_fixgw_load_pack_accepts_the_built_pack` loads the built pack with
fix-gateway's `load_pack()` and compares the two syntheses at every test
value. It needs a fix-gateway checkout (`FIXGW_SRC_DIR=<fix-gateway>/src`) and
skips without one, so CI does not run it.

## Not in scope

WMMHR and the EMM (the builder refuses their names), and simulators, which
keep their own variation.
