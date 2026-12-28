# Pairing and Config Delivery

A device gets its panel from the configurator over a private channel: it is
paired once, receives a token of its own, and from then on pulls the panel
saved for it, at boot. This page covers each step from both ends: the service
([`configurator/src/index.ts`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/src/index.ts))
and the device
([`pyefis_data/config_pull.py`](https://github.com/billmallard/makerplane-data/blob/dev/pyefis_data/config_pull.py)).
How this channel is trusted compared with the navigation packs is on
[[Architecture]].

## 1. Pair the device

On the dashboard, press **Pair** (or **Re-pair**) on the device. The page shows
the command to run on the device, with a code:

```bash
pyefis-data pair ABCD2345
```

- The code is 8 characters from `ABCDEFGHJKMNPQRSTUVWXYZ23456789` (no `I`,
  `L`, `O`, `0` or `1`), is valid for 15 minutes, and works once.
- `pyefis-data pair` sends it to `/device/pair` and receives a **device token**
  (32 random bytes, base64url). The service stores only the token's SHA-256,
  never the token itself.
- The device saves `configurator_url`, `device_token` and `device_id` in
  `~/.makerplane/pyefis/data.yaml` and prints
  `paired as '<name>' (device <id>); token saved to <path>`.
- A bad or expired code gets `invalid or expired code`.

To pair with a configurator other than `https://pyefis.aerocommons.org`, pass
`--configurator-url`.

**Re-pairing** replaces the token. The old token stops working when the new code
is redeemed, not when the code is shown. **Deleting the device** in the service
makes its token unknown, and the device's pulls get `401 unknown device`. There
is no separate revoke step.

## 2. Save a panel

**Save** in the Panel Editor stores the panel as a new numbered version for that
device and makes it the active version, the one the device is served. Earlier
versions are kept. **Save as draft** stores a version without making it active,
and **Activate** in the editor's **Versions** list makes any saved version
active ([[The Configurator]]). The dashboard shows `update pending` on the
device from the time a version is made active until the device next pulls.

## 3. What the device downloads

`GET /device/config`, with `Authorization: Bearer <device token>`, returns the
active version, not the newest save:

| Response | When |
|---|---|
| `200`, `application/x-yaml`, with `ETag` and `X-Config-Version` | A panel the device does not have yet |
| `304` | The `If-None-Match` the device sent matches: nothing changed |
| `404 no config yet` | No version of this device's panel is active: nothing saved, or only drafts |
| `401` | No token, or a token the service does not know |

Every request, including a `304`, updates the device's **pulled** time on the
dashboard.

The body is the panel YAML as saved, with these additions from the project's
active aircraft profile and its devices
([`configurator/src/device_prefs.ts`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/src/device_prefs.ts)):

- **Tank references resolved.** A bar or arc gauge bound to a fuel tank holds
  `tank: <tank id>` in the saved panel. The device receives `dbkey: FUELQ<slot>`
  and `name: <label>` instead. When the profile no longer has that tank, the
  device receives no `dbkey`, `unbound: true`, and the tank's last label, and
  pyEfis draws the gauge failed
  ([`configurator/public/aircraft_refs.js`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/aircraft_refs.js)).
  A panel with no tank reference keeps its saved text exactly; any blocks
  below are appended after it.
- **A `preferences:` block**, when the project has an active aircraft
  profile. `units` comes only when the profile sets an altimeter unit, and
  `nearest` only when its Performance section sets a minimum runway length
  (whole feet, rounded up). `aircraft` always comes, `fixed_wing` when the
  profile has no category:

  ```yaml
  preferences:
    units:
      Pressure: inHg      # or hPa
    nearest:
      min_runway_ft: 2500
    aircraft:
      category: fixed_wing   # or rotorcraft
  ```
- **A `fixgw:` block**, when the profile's ownship identity yields an address,
  the profile holds any parameter value, a glide number or both cruise
  numbers, or it has an Intercom section, a transponder VFR code or internet traffic turned on:

  ```yaml
  fixgw:
    ownship_address: "AB4549"   # always quoted, six upper-case hex digits
    glide_ratio: 8.5             # each glide number only when the profile sets it
    glide_arrival_height_ft: 1000
    glide_turn_bank_deg: 30
    ap_max_descent_fpm: 1500     # each autopilot limit only when the profile sets it
    ap_max_climb_fpm: 1200
    fuel:                        # only when the profile sets both cruise numbers
      cruise_ff_gph: 8.5
      cruise_tas_kt: 140
    intercom:
      stations: 4                # headset stations, 1 to 8
      mixer: none                # none, icom1 or xplane
      aux_duck_db: 12            # optional: AUX (music) duck, 10 to 15 dB
    xpdr:
      vfr_code: "1200"           # always quoted, four digits 0-7
    tfcnet:                      # only when internet traffic is on
      provider: "adsb.fi"        # or "adsb.lol"
      radius_nm: 40              # 1 to 250
      api_key: "..."             # optional: the pilot's adsb.lol key, adsb.lol only
    aircraft_ini_sha256: "8f2bc3d6..."
    aircraft_ini: |
      # aircraft.ini -- compiled by the pyEfis configurator ...

      IAS.Vne = 139
  ```
- **Display roles in `main:`**, in a project with two or more devices:
  `nodeID` (unique in the project) and `AuralEnabled` (true on one device
  only), as set on the dashboard
  ([`configurator/src/device_roles.ts`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/src/device_roles.ts)).
  They are written into the panel's own `main:` block as text (a panel with
  none gets one appended). A key that block already sets is left to the
  panel. A project with one device gets only a role set on it by hand.

  ```yaml
  main:
    nodeID: 2
    AuralEnabled: false
  ```
- **An `instrument_descriptions:` block**, when the panel uses a described
  (`user.*`) instrument: each description file saved with the panel, as
  `{<type>: {sha256, base64}}`.
- **A `profile:` block**, when the project has an active aircraft profile:
  the profile itself as a JSON document, `{schema_version, version, sha256,
  json}`.

A panel that already has its own top-level `preferences:` or `fixgw:` key does
not get a second one. The ETag is `"v<version>"` when none of these
applies, otherwise `"v<version>-p<hash>"`, the hash covering the blocks, the
resolved tank bindings, the display roles, the description files and the
profile document. So any change to the profile, or a change to a device's node
or alert tones, is a new config, while a save that changes nothing is not.
Adding or removing a device can move a sibling's automatic roles, and that
sibling then reinstalls on its next pull. The parameter values arrive as `aircraft.ini`;
see [[Aircraft Parameters]].

**Download YAML** in the Panel Editor (`GET /api/devices/:id/config/served`)
returns the active version exactly as the device's next pull would receive
it, with the same ETag.

The channel is authorised by the token over HTTPS. Unlike the navigation
catalog, the panel is not signed.

## 4. Install it: `pyefis-data config-pull`

```bash
pyefis-data config-pull                    # pull, install, restart pyEfis
pyefis-data config-pull --no-restart       # pull and install only
pyefis-data config-pull --wait-online 60   # retry every 3 s for up to 60 s with no network
pyefis-data config-pull --maintenance      # on the ground: also apply fix-gateway changes
```

**Maintenance mode.** fix-gateway is the aircraft's data bus, so `config-pull`
restarts it only with `--maintenance`: you are on the ground and say so. The
boot pull never does. A new `aircraft.ini` waits, staged, until a
maintenance-mode pull (one that finds the panel up to date still applies it),
and a new ownship address is written but read only when fix-gateway next
starts.

It runs once at every boot, after pyEfis has started, from
`pyefis-config-pull.service` (`config-pull --wait-online 60`). There is no
timer, so a pull never restarts the display in flight. The unit file is in
[`pyefis_data/systemd/`](https://github.com/billmallard/makerplane-data/tree/dev/pyefis_data/systemd).

### What it refuses

The panel is not signed, so before it writes anything `config-pull` refuses
a config that could run code on the display: one with a screen whose `module`
is not `pyefis.screens.screenbuilder` (the only module the editor writes), one
that names the `evaluate` action anywhere, as a key or a value, in any case,
or one with an `include` that names a file (a value with a `/` or a `.`)
rather than a preference token such as `HMI_ENCODER_BUTTONS`
(`config includes '<value>'; a served config may include only preference
tokens, not files`). The one file include it allows is
`screens/virtualvfr_db.yaml`, which `config-pull` adds itself (below). The installed panel is kept, and the command prints `config install
skipped: refused: ...` with the reason and exits 2.

### What it writes

The panel goes into the pyEfis config folder, `~/makerplane/pyefis/config`
(or `$PYEFIS_CONFIG_DIR`), as **managed files** beside the shipped ones. The
shipped files are never modified, and every write is atomic.

- **One screen:** written to `screens/managed.yaml` under the name of the
  device's existing boot screen (`defaultScreen` in `main/default.yaml`,
  `PANEL` if none). `preferences.yaml.custom` points that screen's include at
  the managed file, so the device boots straight into the panel.
- **Several screens:** each is written to `screens/managed_<name>.yaml`. The
  panel's default screen takes the boot screen's name. The others are added to
  a copy of the device's own screen list, `screens/managed_list.yaml`, so the
  stock screens stay available. Each screen gets a `SCREEN >` button
  (`buttons/managed-next-<name>.yaml`) that moves to the next panel screen, so a
  touch-only panel can reach them all.
- **Synthetic vision:** each synthetic-vision instrument gets the paths to the
  installed terrain, water and road data, under the updater's data root
  (`~/makerplane-data` unless `data.yaml` sets `root:`).
- **Moving maps:** each `moving_map`, on a screen or on a tab page, that names
  no `airspace_db_path` gets `airspace/current/airspace.sqlite` under the same
  data root, so its airspace layer draws the installed pack. A path you set is
  kept.
- **Older pyEfis:** before writing, `config-pull` checks the pyEfis the
  `pyefis` service runs. If that pyEfis still builds the legacy Virtual VFR
  overlay for a `virtual_vfr` instrument (always, on the oldest versions, or
  only with its synthetic vision turned off), the screen gets the stock
  `screens/virtualvfr_db.yaml` include, which that overlay needs to start. When
  it cannot tell, it adds the include; a current pyEfis keeps that file as an
  empty stub, so the include is harmless there. It never adds an include the
  config folder has no file for.
- **Units:** the `preferences:` block's units are merged into
  `preferences.yaml.custom`. A unit you set by hand is never removed; only a
  unit `config-pull` itself wrote is removed when the profile stops setting it
  (recorded in `.panel_prefs.yaml`).
- **Minimum runway:** the block's `nearest: {min_runway_ft: N}`, from the
  profile's Performance section, is merged into `preferences.yaml.custom` the
  same way; pyEfis dims nearest airports with a shorter longest runway.
- **Aircraft category:** the block's `aircraft: {category: fixed_wing}` (or
  `rotorcraft`), from the profile's Configuration card, is merged the same
  way; a fixed-wing aircraft's nearest-airport list leaves heliports off.
  A profile that never chose one is sent as fixed-wing.
- **Ownship address:** the `fixgw:` block's address is written as one
  top-level `ownship_address:` line in fix-gateway's
  `~/makerplane/fixgw/config/preferences.yaml.custom` (or `$FIXGW_CONFIG_DIR`).
  The file is edited as text, so its other lines and comments are kept, and
  nothing is written unless the result parses to the old contents with only
  that key changed. fix-gateway's stratux connection uses the address when
  its own `ownship_address` setting is blank. A line you changed by hand is
  never removed. fix-gateway (unit `fixgw` or `fixgateway`) is restarted only
  when the file changed, in maintenance mode, and a rollback restores the
  file too.
- **Glide numbers:** the `fixgw:` block's `glide_ratio`,
  `glide_arrival_height_ft` and `glide_turn_bank_deg` are written the same
  way, each a marked top-level line in fix-gateway's
  `preferences.yaml.custom`, where its glide plugin reads them. A number the
  profile no longer sets is removed only while it holds the value config-pull
  wrote. fix-gateway reads them when it next starts, or at once in
  maintenance mode.
- **Autopilot limits:** the `fixgw:` block's `ap_max_descent_fpm` and
  `ap_max_climb_fpm` (VSLIM2) are written the same way as the glide numbers,
  marked `VSLIM2`. Unset, nothing is written and fix-gateway keeps its own
  limits, 2,500 fpm down and 4,000 fpm up.
- **Cruise numbers:** the `fixgw:` block's `fuel:` section, the profile's
  planned cruise fuel flow and true airspeed, is written as
  `connections/fuel.yaml.custom`, the overlay fix-gateway lays over its
  shipped `connections/fuel.yaml`, where its fuel plugin reads them.
  config-pull owns that overlay whole and never replaces one it did not
  write (`... was not written by config-pull; move it aside ...`). Like the
  glide numbers it is written on any pull, and fix-gateway reads it when it
  next starts, or at once in maintenance mode. A profile that no longer sets both removes the overlay, unless it
  was edited since config-pull wrote it, and a rollback puts it back.
- **aircraft.ini:** the `fixgw:` block's file is checked against its sha256
  and staged as `init_data/aircraft.ini.pending` in fix-gateway's config
  folder. In maintenance mode, when the file names a fuel tank slot above
  fix-gateway's tank count (`t`), the count is raised to that slot first. It is never lowered. The cylinder count (`c`)
  is set to the highest cylinder slot the file names (`CHT1<n>`/`EGT1<n>`),
  up or down, so the EMS screens draw one bar per cylinder; a file naming
  no cylinder leaves it alone. It is lowered only on a fix-gateway that
  drops a plugin write to a cylinder slot it lacks; on an older one the count
  is only raised, and the pull says so. Both counts are written as marked
  `variables:` lines in fix-gateway's `preferences.yaml.custom`, which
  fix-gateway applies over `database/variables.yaml`, so the shipped
  `variables.yaml` is not edited and keeps getting fix-gateway's updates. A
  `variables.yaml` an earlier `config-pull` edited only in those counts is
  put back to fix-gateway's shipped copy, with the counts it held kept in
  the preferences. On a fix-gateway too old for that, the counts are edited
  in `variables.yaml`, which fix-gateway then stops updating. The file is then run
  through fix-gateway's own loader, which refuses a key its database lacks
  or a value of the wrong type: either one would stop fix-gateway at
  startup. A file setting `IAS.Vg` (the best-glide speed) is first checked
  against your fix-gateway: one older than GLIDE2 has no `Vg` slot and would
  refuse the whole file, so that one line is left out, the rest installed,
  and the pull says so; the glide ring reads NO PERF until fix-gateway is
  updated. Then it is installed as `init_data/aircraft.ini` and listed last
  under `initialization files` in `default.yaml`, once, keeping every other
  line. fix-gateway is restarted and checked; if it does not stay up,
  `default.yaml`, `aircraft.ini`, `variables.yaml` and
  `preferences.yaml.custom` are put back.
- **Intercom:** the `fixgw:` block's `intercom:` section (the aircraft
  profile's Intercom card) turns on fix-gateway's audio panel. config-pull
  writes three marked lines into fix-gateway's `preferences.yaml.custom`:
  `variables: h` (the headset stations, 1 to 8; fix-gateway applies it over
  `database/variables.yaml`), `enabled: AUDIO: true` (load the `audio`
  plugin) and `audio_mixer` (`none`, `icom1` or `xplane`), and a fourth,
  `audio_aux_duck`, when the section sets `aux_duck_db` (how far the AUX
  music input drops under radio traffic, 10 to 15 dB; without it nothing is
  written and fix-gateway's default, 12 dB, holds). fix-gateway has
  the per-station audio keys (`AUD1RX` and the rest) only up to `h`.
  `variables.yaml` itself is never edited, because fix-gateway stops
  updating a shipped file once it has been edited; an `h:` line an earlier
  `config-pull` added there is removed. When fix-gateway's `default.yaml`
  does not list `AUDIO_CONFIG` under `connections:`, the pull warns that the
  plugin will not load there (the station count still applies). The lines need a
  fix-gateway with the `audio` plugin, which config-pull asks for first.
  They are staged outside maintenance mode, written before the aircraft.ini
  dry run in it, and put back with the file. A profile with no Intercom
  section removes the lines config-pull wrote, unless they were changed by
  hand.
- **Transponder VFR code:** the `fixgw:` block's `xpdr:` section (the
  aircraft profile's Transponder card) sets the code the transponder's VFR
  key sets. It is a setting of fix-gateway's X-Plane transponder adapter, not
  a FIX key, so config-pull writes it as `vfr_code` in the `xpdr:` block of
  fix-gateway's `connections/xplane.yaml`: that one line, quoted (an
  unquoted `0017` reads as the octal number 15) and marked, keeping every
  other line. A copy fix-gateway still marks as shipped whose adapter is off
  (`enabled: false`) is left alone, since the code does nothing there and an
  edit would stop fix-gateway updating the file; turned on in a shipped copy,
  the code is written and the pull warns that fix-gateway no longer updates
  it. A file without an `xpdr:` block (an older fix-gateway) keeps
  the change staged. Staged outside maintenance mode, written in it, and put
  back with the file on a rollback. A profile with no code puts back the
  line config-pull replaced, unless it was changed by hand.
- **Internet traffic:** the `fixgw:` block's `tfcnet:` section (the aircraft
  profile's Internet traffic card, sent only while it is on) turns on
  fix-gateway's `tfcnet` plugin, which polls an internet ADS-B aggregator for
  traffic round ownship. config-pull writes `enabled: TFCNET: true`, marked,
  in fix-gateway's `preferences.yaml.custom`, and the provider, radius and any
  key in `connections/tfcnet.yaml.custom`, the overlay fix-gateway lays over
  its shipped `connections/tfcnet.yaml`, so the shipped file keeps its
  updates. config-pull owns that overlay whole, writes it readable by its
  owner only (it can hold the pilot's key), and never replaces one it did not
  write. Every other file that can hold the key is owner only too: the
  pending record `.panel_prefs.yaml`, `aircraft_profile.json`, and their
  copies in `.panel_backup/`, which keep the mode of the file they back up. There is one traffic source per installation: while fix-gateway's
  `stratux` plugin is on with `traffic: true`, the pull refuses
  (`internet traffic not applied: fix-gateway's stratux plugin is on ...`) and
  asks again on the next pull, as fix-gateway itself would keep the plugin off
  at start. A `default.yaml` fix-gateway no longer updates (config-pull's own
  `aircraft.ini` entry edits it) never gets the connection's `TFCNET_CONFIG`
  entry, so the pull adds it under `connections: include:`, marked, and
  removes it again when internet traffic goes off. It needs a fix-gateway
  with the plugin and config overlays, which
  config-pull asks for first. Staged outside maintenance mode, written in it,
  and put back on a rollback. Turned off in the profile, the pull removes the
  flag and the overlay config-pull wrote. adsb.fi data is for personal,
  non-commercial use: **Traffic data: adsb.fi, https://adsb.fi**.
- **Display roles:** a served `nodeID` or `AuralEnabled` is written to
  `main/managed.yaml`, which includes the device's own main config (the base
  `preferences.yaml` `MAIN_CONFIG`, else `main/default.yaml`) and then sets
  just those keys. `preferences.yaml.custom` points `MAIN_CONFIG` at it, so
  every other `main:` key stays the device's. A pull with no roles removes
  that override only if `config-pull` wrote it. The file is backed up and
  rolled back with the panel.
- **Panel bindings:** a panel whose moving map follows the map keys carries
  a top-level `databindings:` list, the editor's bindings for the MAP page
  buttons that write those keys (see Saving on [[The Configurator]]).
  config-pull writes it to `databindings/managed.yaml` and points
  `DATABINDING_MANAGED` at it in `preferences.yaml.custom`. pyEfis loads that
  layer after its stock bindings and before your own `DATABINDING_CONFIG`,
  so a binding of yours on the same key wins. A panel with no bindings
  removes the file and the pointer; a malformed list changes nothing. The
  file is backed up and rolled back with the panel.
- **Described instruments:** a panel that uses a described (`user.*`)
  instrument is served with its description file, in an
  `instrument_descriptions:` block (base64, with its sha256). Each is written
  to `instruments/managed_<type>.yaml`, the folder pyEfis loads described
  types from at startup, and a `managed_*.yaml` there the panel no longer
  uses is removed. A file in that folder without the `managed_` prefix is
  yours and is never touched. The files are backed up and rolled back with
  the panel, including one the failed install added. pyEfis checks each file
  again and draws `INVALID INSTRUMENT` for one it refuses; a block that
  arrived damaged changes nothing.
- **The aircraft profile:** the `profile:` block's JSON is checked against its
  sha256 and written as `aircraft_profile.json` in the pyEfis config dir
  (`~/makerplane/pyefis/config/aircraft_profile.json` by default), so the
  aircraft carries its own definition. A config without the block removes the
  file. It is backed up and rolled back with the panel, needs no maintenance
  mode, and is never edited on the device: the next pull replaces it.
- **The change record:** a pull that changed the panel is recorded for the
  Data Status screen until someone acknowledges it; see
  [[The On-Device Updater]].

### Backup, restart, rollback

1. **Before writing**, the current panel files are copied to `.panel_backup/`
   in the config folder. The very first install also keeps the original
   `preferences.yaml.custom` as `preferences.yaml.custom.prepanel`.
2. **After writing**, pyEfis is restarted and watched for 16 seconds. It counts
   as up only if its process ID stayed the same, the service is active, and its
   log for that process shows no `Traceback`, `Fatal Python error`,
   `Segmentation fault` or `Unable to load module`. A steady process ID alone is
   not enough: a screen that fails to build can leave pyEfis running with no
   display.
3. **If it did not come up**, the backup is restored, the stored version is
   reset, pyEfis is restarted on the previous panel, and the command prints
   `new config crashed pyEfis on load; rolled back to ...` and exits 1.
4. **If the restart itself could not run** (for example the pyEfis service is
   in a systemd scope `config-pull` cannot reach), the new panel stays
   installed, the command says how to restart by hand, and exits 1.

**fix-gateway first.** pyEfis subscribes to fix-gateway's keys when it starts,
so in maintenance mode a pull that changed fix-gateway's config restarts
fix-gateway, checks that it stays up, and only then restarts pyEfis. This
holds also for a pull that found the panel up to date but installed a staged
change. If fix-gateway could not be restarted, or did not stay up on its new
config, pyEfis is not restarted: it keeps showing its current panel, the pull
says so, and exits 1. A fix-gateway run as a system unit (`fixgw.service`)
cannot be restarted by the unprivileged pyEfis user until the polkit rule
[`50-makerplane-fixgw.rules`](https://github.com/billmallard/makerplane-data/blob/dev/pyefis_data/systemd/50-makerplane-fixgw.rules)
is installed and that user is in the `makerplane-fixgw` group; the
[`pyefis_data/systemd/` README](https://github.com/billmallard/makerplane-data/blob/dev/pyefis_data/systemd/README.md)
has the steps. A fix-gateway run as a user unit needs nothing.

`config-pull` finds the pyEfis service in the user or the system scope on its
own. `pyefis_unit_scope: user` or `system` in `data.yaml` sets it.

### What it prints

| Message | Exit |
|---|---|
| `installed panel config v<n> (boot screen: <name>)` (or `-- <k> screens ...`), then `restarted pyEfis -- panel is up` | 0 |
| `panel config up to date (v<n>)` | 0 |
| `no panel config published for this device yet` | 0 |
| `not paired -- run pyefis-data pair <code> first` | 2 |
| `config pull failed: ...` (a network error) | 2 |
| `could not reach configurator after <n>s (...); ...` (with `--wait-online`) | 0 |
| `config install skipped: ...` (the served file is not a pyEfis config, or it was refused for carrying code) | 2 |
| `config install failed: ...` (any other error while installing) | 2 |
| `installed panel config v<n>, but could not restart pyEfis ...` | 1 |
| `installed panel config v<n>; pyEfis keeps the panel it is showing until it is restarted` (maintenance mode, fix-gateway did not take its new config) | 1 |
| `new config crashed pyEfis on load; rolled back to ...` | 1 |

Before the restart it may also print `aircraft units: ...`, `minimum runway:
<n> ft`, `aircraft category: <category>`,
`instrument descriptions: <types>` (or `instrument descriptions not
installed: ...`), `panel bindings: <n>` (or `panel bindings: removed ...` or
`panel bindings not installed: ...`), `aircraft profile: version <n> (schema <n>)` (or `aircraft
profile: removed ...` or `aircraft profile not installed: ...`), `display role: node <n>, plays alert tones` (or `alert
tones off`), `fix-gateway ownship address: <address>` (or `removed`), the
intercom (`intercom: fix-gateway's audio plugin on, <n> headset stations
(variables: h), mixer <mixer>`, with `, AUX duck <n> dB` when the section sets
one, `intercom: removed from the profile; ...`,
`intercom (...) is staged ...` or `intercom not applied: ...`), the
transponder (`transponder: the VFR key sets <code> ...`, `transponder: VFR
code removed from the profile; ...`, `transponder (...) is staged ...` or
`transponder VFR code not applied: ...`), internet traffic (`internet
traffic: fix-gateway's tfcnet plugin on (<provider>, <n> nm[, with your
key])`, `internet traffic: off in the profile; ...`, `internet traffic (...)
is staged ...` or `internet traffic not applied: ...`; the key itself is
never printed), what happened
to `aircraft.ini` (`installed aircraft.ini ...`, `raised fix-gateway's fuel
tank count to <n> ...`, `set fix-gateway's cylinder count to <n> ...`, `kept
fix-gateway's cylinder count at <n> ...`, `aircraft.ini: left out IAS.Vg ...`,
`aircraft.ini ... is staged ...` or
`aircraft.ini not installed: ...`), the glide numbers (`fix-gateway glide
numbers: ...` or `... not written: ...`), the cruise numbers (`fix-gateway
cruise numbers: ...` or `... not written: ...`), `fix-gateway variables.yaml: back to
its shipped copy ...` (or `left edited ...`), and the result of restarting
fix-gateway. In maintenance
mode the command exits 1 when fix-gateway could not be restarted or did not
stay up, and, on a pull that found the panel up to date, when the staged
`aircraft.ini` could not be installed. The new panel stays installed either
way.

On success it stores the new `config_version` and `config_etag` in `data.yaml`,
so the next pull sends `If-None-Match` and gets a `304` when nothing changed.

## Further reading

- [`docs/device_deployment.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/device_deployment.md):
  the design of this channel.
- [`docs/panel_config_format.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/panel_config_format.md):
  the panel file format.
