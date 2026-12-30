# Rivers

River and canal lines for the moving map (makerplane-data#16, pyEfis #92).
One sqlite pack, `kind: rivers`, id `rivers-conus`, installed at
`<root>/rivers/current/rivers.sqlite`. It uses the roads pack's
`highway_lines` schema, so pyEfis's `HighwayDB` reads it, and pyEfis's
moving-map `RiversLayer` draws it from its `river_db_path` option.
**ODbL** (OSM): attribution required in pack_meta. Synthetic vision does not
read this pack yet (SVSRIV1, pyEfis #39).

## What is in it

Every OSM `waterway=river` and `waterway=canal` line in the 48 contiguous
states and DC. Streams, drains and ditches are left out. Each line is
Douglas-Peucker simplified to 40 m by pyEfis's builder.

`highway_lines` carries two columns the roads pack does not:

| Column | What |
|---|---|
| `rank` | 1, 2 or 3, set at build time. A display keeps rank 1 at long range, the way the roads layer keeps only motorways. |
| `width_m` | The river's width in metres where it is known. **NULL on every row in this build**; see "Width" below. |

Both are additive: a reader that selects only the roads columns (every
released `HighwayDB`) reads the pack unchanged. `schema_version` 1 means this
column set (`packmeta.RIVERS_TABLE_SCHEMAS`).

### Rank

OSM gives every river the one class `river`, so the class alone has nothing
to thin by. A line's rank comes from the river it belongs to: OSM splits a
river into many ways (at bridges, confluences and edits), so a single way's
length says nothing. `packtools.make_rivers.rank_lines` joins ways that share
one non-empty `name` and meet end to end (the same OSM node) into a chain,
and sums the chain's length:

| Rank | Rule |
|---|---|
| 1 | a `river` whose named chain is at least 300 km |
| 2 | a named river or canal whose chain is at least 50 km |
| 3 | everything else: unnamed lines, and short named ones |

The same name in two places that never meet stays two rivers (there are many
Salt Rivers). A canal is never rank 1. A river whose name changes along its
course, or whose mappers left a gap in its name, ranks by the pieces.

### Width

`width_m` is in the schema now so that filling it later does not change the
schema again. The plan is the river-bank polygons Geofabrik publishes
(`gis_osm_water_a_free`, class `riverbank`): a line inside a polygon gets the
polygon's area divided by the length of line inside it. It is its own
backlog item (DL0b); this build does not attempt it.

## Build

Geofabrik **stopped serving US state shapefiles** in late 2026: each state
directory serves `<state>/<state>-latest-free.gpkg.zip` (GeoPackage), and the
`-free.shp.zip` URL the roads and water builds use 404s or redirects to a 403.
A GeoPackage is SQLite, so `make_rivers` reads the waterways layer with the
standard library and writes the single-part shapefile pyEfis's builder takes:
the builder stays pyEfis's (CLAUDE.md, "tool-sharing shim").

California still has no state bundle. Its `norcal` and `socal` subregions both
serve current GeoPackages, so the 2018 shapefile pin the August 2026 trial
build needed is gone. A way that crosses a state line is in both states'
extracts, so each OSM id is kept once, for the first state that reads it.

```bash
# 1. fetch every CONUS state's GeoPackage, build + rank rivers.sqlite.
#    PYEFIS_TOOLS_DIR must point at a pyEfis tools/ checkout.
PYEFIS_TOOLS_DIR=/path/to/pyEfis/tools \
packtool build-rivers --states conus --dest rivers.sqlite
#   --cache-dir defaults to work/geofabrik-rivers (a downloaded bundle is
#   reused). --keep-zips keeps the bundles after extraction.

# 2. pack, gate, upload (signed)
packtool build-pack rivers.sqlite \
    --id rivers-conus --kind rivers --cycle 2026q4r1 \
    --attribution "OpenStreetMap contributors (ODbL)" \
    --license "ODbL-1.0" --license-url "https://opendatacommons.org/licenses/odbl/1-0/" \
    --regions conus --url-base https://navdata.aerocommons.org/packs \
    --upload --bucket makerplane-data
```

`make_rivers` checks the builder's rows against its input lines (count,
class and first vertex) before it writes any rank, so a builder that
reordered or dropped a line stops the build instead of ranking the wrong
river. A state whose GeoPackage holds no river or canal line fails the build.

`.github/workflows/rivers.yml` runs both steps (`workflow_dispatch`), the
same shape as `roads.yml`, in two modes. With `publish` off (the default)
the `test` job builds, writes the test record, and signs a catalog with a
key made for that run; `upload_test` puts the pack, catalog, signature,
throwaway public key and record under `test-fixtures/rivers/<cycle>/`.
With `publish` on, dispatched from `main` in the `signing` Environment, it
publishes through the gate. `--upload` always writes the production
`rivers-conus` id, so a partial `states` list is for test builds only.

## The publish gate

Beyond the common, SQLite and OSM checks (OSM-001..006):

| Check | What it refuses |
|---|---|
| `RIV-001` | river or canal lines under their floor (half an observed build), or any other class (a stream leaking in from the builder's default preset). It does not catch duplicated lines |
| `RIV-002` | a line with no rank, or one outside 1-3; a rank-1 line that is not a river; and no rank-1 line within 2 km of any of eleven places on major rivers (`report.RIV_MAJOR_POINTS`). It does not judge the share of lines at each rank: a pack with every river ranked 1 passes |
| `RIV-003` | any of the 48 states or DC under its own floor, half its count in the 2026-12-29 build (`report.RIV_STATE_FLOORS`): a missing state on a first edition, which OSM-002 cannot judge. The floor scales with the state because border and coastal cells keep a neighbour's lines; with a state's own lines removed, up to 22% of its count stays binned to it |
| `IDX-001` | `highway_rtree` missing, short or inconsistent |
| `ACC-001` | pyEfis's `HighwayDB` fails to open the pack or finds no river line near St. Louis, Portland, Sacramento or Chattanooga |
| `OSM-003` | a `schema_version` that disagrees with the columns |

## Consume on a device

```yaml
# ~/.makerplane/pyefis/data.yaml
packs: [rivers-conus]          # or regions: [conus]; rivers is region-gated like water
```

`pyefis-data config-pull` sets `river_db_path` on every moving map that does
not name one, to `<root>/rivers/current/rivers.sqlite`. With no pack
installed the map draws no rivers and raises nothing.
