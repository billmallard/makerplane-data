# Navigation Data Currency

The navdata service keeps the reference data on an EFIS current: airports,
navaids, procedures, obstacles, airspace, terrain, water and roads. Packs are built from
public sources, tested, signed, and served at
[navdata.aerocommons.org](https://navdata.aerocommons.org). On the aircraft,
`pyefis-data` installs them and tells the pilot when one is out of date.

The pilot's side of this (the Data Status screen and the DATA annunciation) is
in the pyEfis manual:
[Data Status, Updates and Notices](https://github.com/billmallard/pyEfis/wiki/Data-Status-Updates-and-Notices).
For the trust model, read [[Architecture]] first.

## The pages in this section

| Page | Covers |
|---|---|
| [[The navdata Website]] | The catalog, the pack inspector, the test reports and the format pages, with pictures. |
| [[Pack Format and the Manifest]] | What is inside a pack, every `manifest.json` field, and the signature. |
| [[Building and Publishing Packs]] | The daily build, the hand-started builds, the checks every pack must pass, signing, and taking a pack down. |
| [[Pack Reports and Testing]] | The test record each pack carries, what each check can and cannot catch, and how to report a data problem. |
| [[The On-Device Updater]] | `pyefis-data`: commands, `data.yaml`, the timer, USB import, `status.json`, the software notice and the advisory feed. |

## What a pack is

A pack is one file holding one dataset for one cycle or edition, for example the
US airports for AIRAC 2612. Each pack carries its own header (`pack_meta`) with
its id, kind, cycle, dates and attribution, so a pack on a USB stick still says
what it is. See [[Pack Format and the Manifest]].

A pack id names the dataset and its coverage (`airports-conus`,
`terrain-us-west`). A cycle names the edition: an AIRAC id such as `2612`, an
FAA obstacle date such as `261001`, or an edition tag such as `2024edr4`.

## Pack kinds

These kinds are in the live catalog
([`packtools/sources.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/sources.py),
[`packtools/packmeta.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/packmeta.py)):

| Kind | Pack ids | Contents | Source | Cadence | Terms | On the device |
|---|---|---|---|---|---|---|
| `navdata` | `airports-conus` | Airports and runways, with the surface profile along each surveyed runway | FAA NASR; USGS 3DEP for the profiles | AIRAC, 28 days | Public domain | Tracked by default |
| `navaids` | `navaids-conus` | VORs, NDBs, fixes and airways | FAA NASR | AIRAC | Public domain | Tracked by default |
| `procedures` | `procedures-conus` | Instrument procedures, airways, MSAs and grid MORAs | FAA CIFP | AIRAC | Public domain | Tracked by default |
| `obstacles` | `obstacles-conus` | Towers, antennas and other obstacles | FAA Digital Obstacle File | 56 days | Public domain | Tracked by default |
| `airspace` | `airspace-conus` | Class B, C and D and special-use airspace | FAA CIFP | AIRAC | Public domain | Tracked by default |
| `airports` | `airports-canada` | Airports outside the US | OurAirports | Edition | Public domain | Add it by id |
| `terrain` | `terrain-<region>`, `terrain-mosaic` | Elevation tiles for synthetic vision | Copernicus GLO-30 | Edition | Redistribution permitted | Opt in by region |
| `water` | `water-na` | Coastlines and inland water | OpenStreetMap, Natural Earth | Edition | ODbL, attribution | Opt in by region |
| `highways` | `highways-conus` | Motorways and trunk roads | OpenStreetMap | Edition | ODbL, attribution | Opt in by region |

- **Procedures** is published, but no source independent of the FAA has yet
  been compared against it. Its test report says so (check `PROC-DIFF-001`,
  not run).
- **Airspace** is drawn by pyEfis's moving map. `config-pull` gives each
  moving map that names no `airspace_db_path` the installed pack's path; see
  [[Pairing and Config Delivery]].
- **The terrain mosaic** is a small, coarse whole-continent pack. The updater
  adds it automatically when any terrain region is selected
  ([`pyefis_data/core.py`](https://github.com/billmallard/makerplane-data/blob/dev/pyefis_data/core.py)).
- **Sizes** run from a few MB for the FAA packs to several GB for each terrain
  region and for water. The catalog on the website lists each one.

These kinds are defined but not published, or not yet installed on the device:

| Kind | State |
|---|---|
| `cifp` | Deferred. The raw CIFP indexer is GPL-licensed and these tools are permissively licensed. The `procedures` pack is built from the same FAA file instead. |
| `plates` | FAA d-TPP approach plates and airport diagrams, one SQLite pack per region, `plates-<region>`. `plates.yml` builds and publishes each AIRAC cycle from `main` before it takes effect, once a region has been published by hand. None is published yet. The updater installs them, opt-in by region; see [Approach plates](#approach-plates). |
| `rivers` | Reserved. There is no builder. |
| `charts` | FAA VFR Sectional and TAC tiles, one zip pack per region, `charts-<region>`. `packtool make-charts` builds them, and `charts.yml` publishes them only when started by hand with `publish` from `main`. The publish refuses the kind until `main` records it. The updater installs them, opt-in by region, once one is published; see [[Building and Publishing Packs]]. |
| `gnss` | The GPS almanac and the active NANUs from the US Coast Guard Navigation Center (NAVCEN), one JSON file, for RAIM prediction. The daily `cyclical.yml` run builds it and publishes it through the gate, one new pack a day, current for 14 days. The updater tracks it by default. |
| `magmodel` | The World Magnetic Model's coefficients from NOAA NCEI, one JSON file. fix-gateway uses it for magnetic variation when it is newer than the model built into fix-gateway. `packtool make-magmodel` builds it by hand; `build-pack --upload` refuses the kind. The updater tracks it by default and installs it once one is published. |

## Regions

Large datasets are split by region
([`packtools/regions.yaml`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/regions.yaml)).
Each region is a box, `[lat_min, lon_min, lat_max, lon_max]`:

| Region | Name | Box |
|---|---|---|
| `conus` | Continental US | 24, -125, 50, -66 |
| `us-west` | US West | 31, -125, 49, -102 |
| `us-central` | US Central | 25, -104, 49, -90 |
| `us-east` | US East | 24, -90, 49, -66 |
| `us-south` | US South | 24, -107, 37, -75 |
| `alaska` | Alaska | 51, -177, 72, -129 |
| `canada-west` | Canada West | 48, -140, 72, -100 |
| `canada-east` | Canada East | 42, -100, 72, -52 |
| `mexico-central-america` | Mexico & Central America | 7, -118, 33, -77 |

The regions overlap. A pack lists the regions it covers, and the manifest
carries the region table, so the device can match a selection to packs.

## Cycles

The cycle dates come from
[`packtools/cycles.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/cycles.py):

- **AIRAC** cycles are 28 days on a fixed grid, anchored at 2024-04-18 (AIRAC
  2404). The id is `YYNN`: the year, then the cycle's number within that year.
  A cycle is valid from its effective date up to, but not including, the next
  one.
- **Obstacle (DOF)** packs use a 56-day grid from the same anchor. The id is
  the effective date as `YYMMDD`.
- **Edition** packs (terrain, water, roads, OurAirports) have no expiry. The
  tag names the build, for example `2026q4r1`.
- **GNSS** packs are rebuilt from the day's data. The cycle is the build date
  as `YYMMDD`, and the pack expires 14 days later.

The FAA posts the next AIRAC cycle before it takes effect. The daily build
publishes it as soon as it appears, and the updater downloads it ahead of time,
so the change of cycle needs no network on the day.

## What the device installs, and where

By default a device tracks `navdata`, `navaids`, `obstacles`, `procedures` and
`airspace` for the continental US, `gnss`, and `magmodel` once one is published. Everything else is opt-in: by region for terrain,
water, roads, plates and VFR charts, and by pack id for any pack. The updater stores packs under
its data root, `~/makerplane-data` unless `data.yaml` sets `root:`:

| Kind | Path under the data root |
|---|---|
| `navdata` | `navdata/current/airports.sqlite` |
| `navaids` | `navaids/current/navaids.sqlite` |
| `obstacles` | `obstacles/current/obstacles.sqlite` |
| `procedures` | `procedures/current/procedures.sqlite` |
| `airspace` | `airspace/current/airspace.sqlite` |
| `water` | `water/current/water.sqlite` |
| `highways` | `highways/current/highways.sqlite` |
| `airports` | `airports/<pack id>/current/airports.sqlite` |
| `plates` | `plates/<pack id>/current/plates.sqlite`, one per region |
| `charts` | `charts/<pack id>/current/charts.pack`, one per region, kept as a zip |
| `gnss` | `gnss/current/gnss.json` |
| `magmodel` | `magmodel/current/magmodel.json` |
| `terrain` | `terrain/tiles/`, one tree shared by every region |

`current` is a symlink to the folder for the installed cycle. `terrain/tiles`
is a symlink too: each terrain install builds a new merged tree beside the
live one, with hard links to the tiles it keeps, and then swaps the link, so
a cancelled or failed install leaves the live tiles untouched. To install
terrain, the data root must be on a filesystem that supports hard links;
there is no copy fallback
([`pyefis_data/core.py`](https://github.com/billmallard/makerplane-data/blob/dev/pyefis_data/core.py)).
Selection, commands and status are on [[The On-Device Updater]].

## The currency flag

The EFIS informs the pilot; it never restricts. Each pack's status (current,
update available, expiring within 7 days, expired, missing) goes into
`status.json`. pyEfis shows it on its Data Status screen and raises the DATA
annunciation when something needs attention. It never refuses to run on old
data. That is the pilot's call.

## Approach plates

The Flight Plan page's CHARTS key opens the plate for the approach you have
loaded, from a `plates` pack. To turn it on:

1. Pick a region: add it to `regions:` in `data.yaml` (`regions: [us-east]`)
   or choose it in the on-device pack picker. Plates are large (us-east is
   about 1.7 GB, Alaska 0.15 GB), so nothing downloads until you do. Each new
   cycle is downloaded and staged beside the current one before it takes
   effect.
2. In the panel editor, set the Flight Plan instrument's `plates_path` to
   `/data/makerplane-data/plates`. That loads every region you install. Left
   blank, the CHARTS key is hidden.
3. Load an approach and press CHARTS. If the approach does not match exactly
   one chart, the page lists the airport's charts instead.

Plates cover the five US regions, the lower 48 and Alaska. Hawaii, Puerto
Rico, the US Virgin Islands and the Pacific territories are in no region yet. Details:
[`docs/plates.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/plates.md).
