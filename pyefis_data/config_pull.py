# SPDX-License-Identifier: Apache-2.0
"""Device panel-config pull + install (#65 P3, multi-screen #72).

A paired device fetches its latest panel config (native pyEfis YAML) from the
configuration manager (``pyefis.aerocommons.org``) and installs it into the
pyEfis config dir, then restarts pyEfis. Uses the device token stored by
``pyefis-data pair``.

The pulled config is one or more screenbuilder ``screen`` blocks (plus a ``main``
block). There are two install shapes, chosen by how many screens the panel has:

**Single screen** (least surgery, the original P3 path):
  * write the screen as a *managed* file named after the device's EXISTING
    ``main/default.yaml`` ``defaultScreen`` -- so the boot screen flips to the
    panel without editing ``main/`` at all;
  * activate by overriding ONLY that screen's include
    (``SCREEN_<defaultScreen>`` -> ``screens/managed.yaml``) and KEEPING the
    device's stock ``SCREENS_CONFIG`` screen list.

**Multiple screens** (#72):
  * write each editor screen as ``screens/managed_<name>.yaml``. The default
    screen takes the device's existing ``defaultScreen`` name (so boot still
    needs no ``main/`` edit); the rest keep their editor names;
  * write a clean ``screens/managed_list.yaml`` listing exactly those screens
    and override ``SCREENS_CONFIG`` to it -- the editor is the whole panel;
  * inject a small "SCREEN >" button (``buttons/managed-next.yaml`` ->
    ``show next screen``) onto each screen so a touchscreen-only panel can
    cycle between them (the encoder/key screen-switch bindings aren't assumed).

A short clean screen list used to segfault the eglfs ``QOpenGLCompositor`` with
SVS; that was the AI redraw-before-resize bug (pyEfis #274), now fixed, so a
clean editor-only list is safe (verified on the Pi 5). The single-screen path
still keeps the full stock list -- it's the proven, untouched original.

**Aircraft preferences** (#108): the served YAML may carry a top-level
``preferences:`` block derived from the project's aircraft profile, today only
``units: {Pressure: inHg|hPa}``. Its ``units`` are merged into
``preferences.yaml.custom`` (pyEfis starts every unit-switching instrument in
the group's unit), leaving every other key there alone. Which unit groups
config-pull set is recorded in ``.panel_prefs.yaml``, so when the profile stops
setting one (the block is absent) only a key config-pull itself wrote is
removed -- a hand-set unit is never touched. A malformed block changes nothing.
The block may also carry ``nearest: {min_runway_ft: N}`` (NRSTRWY1,
billmallard/pyEfis#778), the profile's minimum runway in whole feet; pyEfis
dims a nearest airport whose longest runway is shorter. It is merged into
``preferences.yaml.custom``'s top-level ``nearest:`` mapping and recorded the
same way, so it is removed when the profile stops setting it, a value
config-pull did not write is never touched, and a malformed ``nearest`` changes
nothing (the ``units`` beside it still apply). The aircraft category rides the
same way as ``aircraft: {category: fixed_wing|rotorcraft}`` (NRSTHELI1,
billmallard/pyEfis#849): merged into the top-level ``aircraft:`` mapping, where
pyEfis leaves heliports off the nearest-airport list of a fixed-wing aircraft.

**fix-gateway settings** (P3f, AER-5458): the served YAML may also carry a
top-level ``fixgw:`` block, today only ``ownship_address: "<6 hex>"``, the
aircraft's own 24-bit ADS-B address. That one key is written as a top-level
``ownship_address:`` line in fix-gateway's ``preferences.yaml.custom``, where
the stratux traffic writer uses it when its connection's own value is blank.
The file is edited as text, so every other line and comment there is kept
byte-for-byte, and the edit is checked by re-parsing before it is written.
The value written is recorded in ``.panel_prefs.yaml``; a blank address
removes only a line config-pull wrote. fix-gateway's file is snapshotted with
the panel, and a crashed install restores it. fix-gateway is restarted only
when its file changed.

**Glide numbers** (GLIDE4, AER-8850): the ``fixgw:`` block may also carry
``glide_ratio``, ``glide_arrival_height_ft`` and ``glide_turn_bank_deg``, the
profile's Performance numbers fix-gateway's glide plugin reads from its
top-level preferences. Each is written the same way, as a marked top-level
line in ``preferences.yaml.custom``, recorded, and removed only while it holds
the recorded value. No default and no margin: a number the profile does not
set is not written. The fourth, best glide, is ``IAS.Vg`` in aircraft.ini.

**Cruise numbers** (FUELRING3, makerplane-data#454): the ``fixgw:`` block may
carry ``fuel: {cruise_ff_gph, cruise_tas_kt}``, both or neither, the profile's
planned cruise flow and TAS that fix-gateway's fuel plugin reads from its
connection config (FUELRING2). They are written into
``connections/fuel.yaml.custom``, the overlay fix-gateway lays over the shipped
connection file, so that file stays unedited. config-pull owns the overlay
whole; one it did not write is never replaced. As for the glide numbers, the
overlay is written on any pull and applies when fix-gateway next starts. A
profile that no longer sets them removes the overlay, unless it was edited
since config-pull wrote it.

**aircraft.ini** (ACINI1, AER-5993; docs/canfix_configurator.md section 7):
the ``fixgw:`` block may carry ``aircraft_ini``, the aircraft profile's values
compiled into fix-gateway's init_data dialect, with ``aircraft_ini_sha256``.
The text is checked against its hash and line by line, then staged as
``init_data/aircraft.ini.pending``. Installing it is a fix-gateway change, so
it happens only in maintenance mode (``config-pull --maintenance``: a person
on the ground says so; Bill's ruling on AER-5973, roadmap AVI-CON-4). There
the staged file is dry-run through fix-gateway's own database and init-file
loader, since one key or value its database refuses stops fix-gateway at
startup, then written as ``init_data/aircraft.ini``, listed last under
``initialization files`` in ``default.yaml`` (idempotent, edited as text and
re-parsed, like the ownship line), and fix-gateway is restarted and checked.
If fix-gateway does not stay up, both files are put back. A file setting
``IAS.Vg`` is first checked against the device's own fix-gateway: one older
than GLIDE2 has no Vg aux and would refuse the whole file on it, so that line
is left out, the rest installed, and the pull says so (GLIDE4). Outside maintenance
mode nothing fix-gateway reads changes; the staged file waits for the next
``config-pull --maintenance``. Both writes are fsynced: a ``default.yaml``
lost to a power cut stops fix-gateway.

**Tank count** (FUEL1h, AER-6135; docs/fuel_provider_model.md section 4):
fix-gateway has keys only for fuel tanks FUELQ1..FUELQ<t>, ``t`` from its
``database/variables.yaml``, and an aircraft.ini naming a higher slot stops
it at startup. So before the dry run, the install raises ``t`` to the
highest slot the file names. It never lowers ``t``, so a slot a served
config uses always exists. Where the counts are written is below.

**Cylinder count** (CYL3, AER-7230): the same for ``c``, the cylinder count.
fix-gateway has CHT1<n>/EGT1<n> only for n up to ``c``, and pyEfis's stock
EMS screens draw one bar per cylinder it defines (CYL2, pyEfis #635). So the
install sets ``c`` to the highest cylinder slot the file names, raising or
lowering it (Bill's ruling on AER-7212): a 4-cylinder profile on a stock
``c: 6`` shows four bars, and a 9-cylinder one loads at all. Lowering it is
safe only on a fix-gateway that drops a plugin write to a slot its database
lacks rather than raising (``database.plugin_write``, fix-gateway #382), so
the device's own fix-gateway is asked first; on an older one ``c`` is only
raised, and the pull says so. A file naming no cylinder slot leaves ``c``
alone.

**Where the counts go** (AER-7525): fix-gateway stops updating a shipped
config file once it is edited (its mtime is the mark) and ships each later
version beside it as ``.dist``, so a count written into
``database/variables.yaml`` freezes the whole file. On a fix-gateway that
applies a ``variables:`` block in its preferences over variables.yaml
(fix-gateway #408, asked of the device's own fix-gateway first), ``t`` and
``c`` are set there instead, as marked lines in preferences.yaml.custom
edited as text and re-parsed, and variables.yaml is not edited. A
variables.yaml an earlier config-pull edited, which differs from
fix-gateway's ``variables.yaml.dist`` only in ``t``, ``c`` and the AUD3
``h:`` line, is handed back: the counts it held move into the preferences,
so fix-gateway's values do not change, and the shipped copy is written with
fix-gateway's unedited mark. Any other difference is someone's edit and is
left alone. On an older fix-gateway the number on the one line in
variables.yaml is edited, as before. Every file is snapshotted with the
others (variables.yaml with its mtime) and put back on rollback.

**Headset stations** (AUD3, makerplane-data#294): the ``fixgw:`` block may
carry ``intercom: {stations, mixer}``, the profile's intercom section, and
in it an optional ``aux_duck_db`` (AUD3b).
fix-gateway has the per-station audio keys (AUD1RX..AUD<h>RX and the rest)
only for stations up to ``h``. The install writes three marked lines into
fix-gateway's preferences.yaml.custom: ``variables: h`` (fix-gateway #408
applies it over ``database/variables.yaml``), ``enabled: AUDIO: true`` (load
the ``audio`` plugin) and ``audio_mixer`` (the plugin's mixer, fix-gateway
#407). A section with ``aux_duck_db`` adds a fourth, ``audio_aux_duck``
(fix-gateway AUD0e, ``AUDAUXDUCK``); without it nothing is written and the
gateway's default holds. ``variables.yaml`` itself is never edited: fix-gateway stops updating
a shipped file once it is edited. The ``h:`` line an earlier config-pull
added there is removed. The file is edited as text and re-parsed, as for the
ownship line, and the lines need a fix-gateway that has the plugin and the
override, so the device's own fix-gateway is asked first. Staged outside
maintenance mode. A profile with no section removes the lines config-pull
recorded writing, where they still hold that value.

**Internet traffic** (TFCNET7, makerplane-data#442): the ``fixgw:`` block
carries ``tfcnet: {provider, radius_nm[, api_key]}`` when the profile turns
internet traffic on. The install writes ``enabled: TFCNET: true``, marked,
into fix-gateway's preferences.yaml.custom and the three settings into
``connections/tfcnet.yaml.custom``, the overlay fix-gateway lays over the
shipped connection file, so that file stays unedited. config-pull owns the
overlay whole and writes it owner-only (it can hold the pilot's adsb.lol
key); one it did not write is never replaced. One traffic source per
installation: beside a stratux plugin that runs with ``traffic: true`` the
install is refused, as fix-gateway refuses it at start. A default.yaml
fix-gateway no longer updates (config-pull's own aircraft.ini entry edits
it) lacks the connection's ``TFCNET_CONFIG`` entry, so the install adds it
there, marked, and removes it again with the flag. Staged outside
maintenance mode; the device's own fix-gateway is asked first whether it has
the plugin and overlays. A profile with internet traffic off removes the
flag and the overlay config-pull wrote.

Every fix-gateway restart, including the one the ownship address asks for,
happens only in maintenance mode.

**Display roles** (DSP1, AER-6686): in a project with more than one device the
served ``main:`` block also carries ``nodeID`` (unique in the project) and
``AuralEnabled`` (true on one device only), so two displays on one intercom do
not both play every alert tone. They are written to ``main/managed.yaml``,
which includes the device's own main config and then sets just those keys, and
``MAIN_CONFIG`` is pointed at it in preferences.yaml.custom. Every other
``main:`` key stays the device's. A served block without them (a one-device
project) removes the override only if config-pull wrote it.

**Instrument descriptions** (INS11, AER-7019): a panel that uses a described
``user.*`` instrument is served with a top-level ``instrument_descriptions:``
block, ``{<type>: {sha256, base64}}``, the description file stored with the
design. Each is written to ``instruments/managed_<type>.yaml``, the folder
pyEfis (INS9) loads at startup, and a ``managed_*.yaml`` there that the panel
no longer serves is removed. The files are part of the panel snapshot, so a
crashed install rolls them back with the screens. A file without the
``managed_`` prefix is the builder's and is never touched. The device's pyEfis
validates each file again and draws ``INVALID INSTRUMENT`` for one it refuses,
so config-pull checks only that each file arrived intact; a block that did not
changes nothing.

**The aircraft profile** (WEB5, makerplane-data#334; docs/canfix_configurator.md
section 8a): the served YAML may carry a top-level ``profile:`` block,
``{schema_version, version, sha256, json}``, the project's active profile as a
JSON document. It is checked against its hash, parsed as a JSON object whose
own ``schema_version`` is the block's, and written as ``aircraft_profile.json``
in the pyEfis config dir, byte for byte as served. A served config without the
block removes the file; a malformed block changes nothing. The file is part of
the panel snapshot, so a crashed install restores the one it replaced, or
removes one it created. Nothing fix-gateway reads changes, so it needs no
maintenance mode. The device never edits the file: the configurator is its
editor, and the next pull replaces it.

**Panel data bindings** (BINDPANEL1, makerplane-data#331): the served YAML may
carry a top-level ``databindings:`` list, the bindings the panel implies (the
Tessera MAP page bindings, when a moving map follows their keys), in pyEfis's
binding record form with ``{id}`` left for pyEfis to fill in. They are written
to ``databindings/managed.yaml`` as the ``panel`` layer, and
``DATABINDING_MANAGED`` is pointed at it in preferences.yaml.custom; pyEfis
loads that layer after its stock bindings and before the builder's
``DATABINDING_CONFIG``, the later layer winning on a key. A served config with
no bindings removes both the file and the token. The file is part of the panel
snapshot, so a crashed install restores the one it replaced, or removes one it
created. A malformed list changes nothing.

The shipped config files are never modified. Before each install the current
panel state is snapshotted to ``.panel_backup/`` so a config that crashes pyEfis
is rolled back to the last working panel. Every write is atomic (temp +
``os.replace``).
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import stat
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

# A real UA: Cloudflare's edge 403s the default "Python-urllib/*".
_UA = "pyefis-data/0.1 (+https://github.com/billmallard/makerplane-data)"
_DEFAULT_PYEFIS_CONFIG = "~/makerplane/pyefis/config"

# Snapshot dir (under the config dir) holding the pre-install panel state, used
# by rollback() to restore the last working panel after a failed swap.
_BACKUP_DIR = ".panel_backup"

# Record of the unit groups (and nearest and aircraft keys) config-pull last wrote into
# preferences.yaml.custom (from the served preferences block), so one the
# profile no longer sets is removed without touching one the user set by hand.
# Snapshotted with the panel.
_PREFS_RECORD = ".panel_prefs.yaml"

# The display-role overlay (DSP1): the pyEfis main: keys config-pull manages,
# the file that sets them over the device's own main config, and the stock
# include it falls back to when the base preferences.yaml names none.
_MAIN_KEYS = ("nodeID", "AuralEnabled")
_MAIN_MANAGED = "main/managed.yaml"
_MAIN_STOCK = "main/default.yaml"

# fix-gateway's user config dir (its server copies the package config here and
# merges preferences.yaml.custom over preferences.yaml) and the one key
# config-pull writes there. The snapshot copy lives under .panel_backup/.
_DEFAULT_FIXGW_CONFIG = "~/makerplane/fixgw/config"
_FIXGW_CUSTOM = "preferences.yaml.custom"
_FIXGW_KEY = "ownship_address"
_FIXGW_BACKUP = "fixgw/preferences.yaml.custom"
_FIXGW_MARK = ("# ownship_address: set by pyefis-data config-pull from the "
               "configurator's aircraft profile.")
# The glide numbers (GLIDE4): the top-level preference names fix-gateway's
# glide plugin reads (plugins/glide PERF_SETTINGS), each a marked line in its
# preferences.yaml.custom. Written as plain decimals, which every YAML reads
# as a number.
_GLIDE_KEYS = ("glide_ratio", "glide_arrival_height_ft", "glide_turn_bank_deg")
_GLIDE_MARK = "# GLIDE4: set by pyefis-data config-pull from the aircraft profile"
_GLIDE_NUMBER = re.compile(r"\d+(\.\d+)?")
# The autopilot's vertical-speed limits (VSLIM2): top-level preference names
# in the same file, written the way the glide numbers are, each inside its
# range (the configurator's AP_VS_LIMITS). Unset, fix-gateway keeps its own
# limits (VSLIM1).
_VS_LIMIT_KEYS = {"ap_max_descent_fpm": (2000, 2500), "ap_max_climb_fpm": (500, 4000)}
_VS_LIMIT_MARK = "# VSLIM2: set by pyefis-data config-pull from the aircraft profile"
# The cruise numbers (FUELRING3; fix-gateway plugins/fuel, FUELRING2): the
# names the fuel plugin reads from its connection config, both or neither,
# in the overlay fix-gateway lays over connections/fuel.yaml, which
# config-pull owns whole.
_FUEL_KEYS = ("cruise_ff_gph", "cruise_tas_kt")
_FUEL_REL = "connections/fuel.yaml.custom"
_FUEL_BACKUP = "fixgw/fuel.yaml.custom"
_FUEL_HEADER = (
    "# The planned cruise numbers (FUELRING3), written by pyefis-data config-pull\n"
    "# from the configurator's aircraft profile; fix-gateway lays them over\n"
    "# connections/fuel.yaml. config-pull replaces or removes this file:\n"
    "# change the profile, not this file.\n")

# aircraft.ini (ACINI1): where it goes, how default.yaml lists it, where it
# waits for maintenance mode, and its snapshot copies under .panel_backup/.
_FIXGW_MAIN = "default.yaml"
_INI_REL = "init_data/aircraft.ini"
_INI_PENDING_REL = "init_data/aircraft.ini.pending"
_INI_ENTRY = "{CONFIG}/init_data/aircraft.ini"
_INI_BACKUP = "fixgw/aircraft.ini"
_MAIN_BACKUP = "fixgw/default.yaml"
# The only lines the configurator's compiler writes (public/aircraft_ini.js):
# blank, '#' comment, or a plain FIX key (with aux) and a number.
_INI_LINE = re.compile(
    r"[A-Za-z0-9]+(\.[A-Za-z0-9]+)? = [-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?")
# Best-glide IAS (GLIDE4), an aux fix-gateway has only since GLIDE2; an
# older one refuses the whole file on it.
_INI_VG = re.compile(r"^[ \t]*IAS\.Vg = (\S+)[ \t]*(\n|$)", re.M)

# fix-gateway's database variables (FUEL1h, brief F8): ``t`` is the tank
# count, and FUELQ1..FUELQ<t> are the only tank keys its database has. An
# aircraft.ini naming a higher slot is a KeyError that stops fix-gateway.
_VARS_REL = "database/variables.yaml"
_VARS_BACKUP = "fixgw/variables.yaml"
# ``c`` is the cylinder count the same way (CYL3): CHT<e><n>/EGT<e><n> exist
# for n in 1..c, and config-pull sets it to exactly the highest n named.
# On a fix-gateway with the ``variables:`` override (#408) both are set in
# preferences.yaml.custom, marked, and variables.yaml is left as shipped
# (AER-7525).
_COUNT_KEYS = ("t", "c")
_COUNT_MARK = "# aircraft.ini: set by pyefis-data config-pull from the aircraft profile"
# fix-gateway's mark for a shipped config file it may still replace
# (server.py create_config_dir): that mtime. A file with any other mtime is
# edited; fix-gateway leaves it alone and writes the shipped copy beside it
# as <name>.dist, with the mark.
_FIXGW_UNEDITED = 350039106.789
_VARS_DIST_REL = _VARS_REL + ".dist"
_INI_TANK = re.compile(r"FUELQ(\d+)(\.[A-Za-z0-9]+)? =")
_INI_CYL = re.compile(r"(?:CHT|EGT)[1-9](\d+)(\.[A-Za-z0-9]+)? =")
# ``h`` is the headset station count (AUD3): AUD1RX..AUD<h>RX and the other
# per-station audio keys exist for stations 1..h. Set from the profile's
# intercom section; the range and mixers are fix-gateway's
# (doc/audio_panel_keys.md sections 2.1 and 5.3).
_INTERCOM_MAX = 8
_INTERCOM_MIXERS = ("none", "icom1", "xplane")
# AUDAUXDUCK's range as fix-gateway ships it (AUD0e, doc/plugins/audio.md
# "Configuration"), the optional ``aux_duck_db`` (AUD3b).
_INTERCOM_AUX_DUCK = (10, 15)
# The comment on the ``h:`` line makerplane-data #302 added to variables.yaml,
# so the install can recognise that line and remove it.
_VARS_H_COMMENT = "Headset stations (set by pyefis-data config-pull from the aircraft profile)"


# The X-Plane transponder adapter's VFR code (XPDR4; fix-gateway
# plugins/xplane/xpdr.py, doc/transponder_control_spec.md section 6): the
# code its VFR verb sets, ``vfr_code`` in the ``xpdr:`` block of the
# ``xplane:`` connection. Not a FIX key and not a preference, so it is written
# in the connection file itself, on the one line, marked. Written quoted:
# fix-gateway's SafeLoader reads an unquoted 0017 as the octal number 15.
_XPLANE_REL = "connections/xplane.yaml"
_XPLANE_BACKUP = "fixgw/xplane.yaml"
_XPDR_MARK = "# XPDR4: set by pyefis-data config-pull from the aircraft profile"
_XPDR_CODE = re.compile(r"[0-7]{4}")

# Internet traffic (TFCNET7; fix-gateway plugins/tfcnet, doc/plugins/tfcnet.md):
# the ``tfcnet`` plugin's enable flag, marked, in preferences.yaml.custom, and
# its provider, radius and key in the overlay fix-gateway lays over the
# shipped connection file (cfg.py, <file>.custom), which config-pull owns
# whole. The overlay can hold the pilot's adsb.lol key, so it is written
# owner-only. The provider names, radius range and key alphabet are the
# configurator's (public/internet_traffic.js).
_TFCNET_REL = "connections/tfcnet.yaml.custom"
_TFCNET_BACKUP = "fixgw/tfcnet.yaml.custom"
_TFCNET_MARK = "# TFCNET7: set by pyefis-data config-pull from the aircraft profile"
# The connection's entry in default.yaml's ``connections: include:``, which an
# edited copy of default.yaml never gets from fix-gateway.
_TFCNET_INCLUDE = "TFCNET_CONFIG"
_TFCNET_PROVIDERS = ("adsb.fi", "adsb.lol")
_TFCNET_RADIUS = (1, 250)
_TFCNET_KEY = re.compile(r"[A-Za-z0-9._~+/=:-]{1,256}")
_TFCNET_HEADER = (
    "# Internet traffic settings (TFCNET7), written by pyefis-data config-pull\n"
    "# from the configurator's aircraft profile; fix-gateway lays them over\n"
    "# connections/tfcnet.yaml. config-pull replaces or removes this file:\n"
    "# change the profile, not this file.\n")
# The one other traffic source (fix-gateway doc/plugins/tfcnet.md, "One
# traffic source per installation"): its connection file.
_STRATUX_REL = "connections/stratux.yaml"


def _vars_line(key: str) -> re.Pattern:
    return re.compile(r"([ \t]+" + key + r"[ \t]*:[ \t]*)(\d+)([ \t]*(#.*)?)$")

# Instrument descriptions (INS11): the folder pyEfis loads ``user.*`` types
# from (pyefis.screens.instrument_table.DESCRIPTIONS_DIR), the prefix of the
# files config-pull owns there, and the type names it accepts (the spec's
# ``user.<name>``, lower case, digits and ``_``).
_DESC_DIR = "instruments"
_DESC_PREFIX = "managed_"
_DESC_TYPE = re.compile(r"user\.[a-z0-9_]+")

# The aircraft profile document (WEB5), beside the panel config. Readers:
# docs/panel_config_format.md, "The aircraft profile document".
_PROFILE_REL = "aircraft_profile.json"

# The panel's data bindings (BINDPANEL1): the file config-pull owns, the
# preference token pyEfis includes it through (between DATABINDING_STOCK and
# DATABINDING_CONFIG), its layer name, and the fields a served record may
# carry (pyEfis hmi/data.py's binding record; an ``include`` is not one).
_BINDINGS_MANAGED = "databindings/managed.yaml"
_BINDINGS_TOKEN = "DATABINDING_MANAGED"
_BINDINGS_LAYER = "panel"
_BINDING_FIELDS = {"key", "condition", "action", "args", "repeat_delay", "repeat_interval"}

# Where the makerplane-data updater installs each pack, relative to its data
# root (data.yaml `root:`, default ~/makerplane-data; /data/makerplane-data on
# the standard image). Injected into a virtual_vfr instrument so it renders
# terrain, mirroring the stock includes/ahrs/svs.yaml block. A device with a
# usable GPU + this data shows synthetic vision; without, SVS self-disables to
# sky/ground + an "SVS UNAVAIL" flag (never fatal). Needs pyEfis #71's AI redraw
# guard. The paths are built from the same root the updater installed under, so
# a device with any `root:` gets paths that exist (makerplane-data#390).
_SVS_PATHS = {
    "tile_path": "terrain/tiles",
    "nasr_db_path": "navdata/current/airports.sqlite",
    "airport_provider_dir": "airports",
    "dof_db_path": "obstacles/current/obstacles.sqlite",
    "water_db_path": "water/current/water.sqlite",
    "highway_db_path": "highways/current/highways.sqlite",
}

# Pack paths a moving_map gets under the data root when it names none: the
# airspace pack (the updater installs it here, AER-7599) and the rivers pack
# (makerplane-data#16). pyEfis's airspace and rivers layers are on by default
# but draw nothing without a path (AIRSP4), and a builder has no reason to know
# where the device keeps the pack. A path whose pack is not installed draws
# nothing and raises nothing (pyEfis's readers construct without raising).
_MAP_PATHS = {
    "airspace_db_path": "airspace/current/airspace.sqlite",
    "river_db_path": "rivers/current/rivers.sqlite",
}


def _svs_opts(data_root: Path) -> dict:
    """The svs options block for a virtual_vfr, pointing at ``data_root``."""
    opts = {"enabled": True, "range_nm": 30}
    opts.update({k: str(Path(data_root) / v) for k, v in _SVS_PATHS.items()})
    opts["water_max_vertices"] = 1024
    return opts


# Touchscreen-button fixids are TSBTN<node><suffix>, PRE-REGISTERED in the FIX
# database from the template key `TSBTNns` over n=1..NODES, s=1..TS_BUTTONS (the
# fixgw database/variables.yaml ranges -- default n:5, s:40). A button's dbkey
# must name one that EXISTS: the button does get_item() WITHOUT create=True, so
# an out-of-range suffix is a fatal KeyError at screen-build time. The stock
# buttons use suffixes up to ~28, so the switch buttons take the TOP of the range
# (40, 39, ...) -- in range and clear of the stock set.
_TS_BUTTON_MAX = 40                 # fixgw variables.yaml `s:` (touchscreen buttons)


def _switch_button_cfg(suffix: int, target: str) -> str:
    """The screen-switch button definition (one per managed screen). A plain
    touchscreen button whose click fires the HMI "show screen" action to jump to
    ``target`` -- an EXPLICIT jump (not "show next screen") so it cycles only the
    editor's screens, skipping the stock screens we keep loaded as GL ballast.
    {id} -> node id at build time; ``suffix`` selects a distinct registered TSBTN
    slot so two screens' buttons don't share a key."""
    return (
        "# Managed-panel screen-switch button (written by pyefis-data config-pull).\n"
        "# Tapping it jumps to the next screen you designed in the editor, so a\n"
        "# touchscreen-only panel can move between them.\n"
        "type: simple\n"
        'text: "SCREEN >"\n'
        f"dbkey: TSBTN{{id}}{suffix}\n"
        "conditions:\n"
        '  - when: "True"\n'
        "    actions:\n"
        '      - set bg color: "#222b3ad0"\n'
        '      - set fg color: "#f0f0f0"\n'
        "    continue: true\n"
        '  - when: "CLICKED eq true"\n'
        "    actions:\n"
        f"      - show screen: {target}\n"
    )


def config_dir() -> Path:
    return Path(os.path.expanduser(
        os.environ.get("PYEFIS_CONFIG_DIR", _DEFAULT_PYEFIS_CONFIG)))


def fixgw_config_dir() -> Path:
    return Path(os.path.expanduser(
        os.environ.get("FIXGW_CONFIG_DIR", _DEFAULT_FIXGW_CONFIG)))


def fetch_config(cfg) -> tuple[str, int | None, str | None]:
    """GET <configurator>/device/config with the device token.

    Returns ``(status, version, yaml_text, etag)`` where status is one of
    ``updated`` (new config in yaml_text), ``up-to-date`` (304), ``none`` (404),
    ``unpaired`` (no token), or ``error:<msg>``. ``etag`` is the server's ETag
    for an ``updated`` response (else None); store it and it is sent back as
    If-None-Match. It covers the aircraft-preferences block as well as the panel
    version (#108), so a profile-only change is not a 304.
    """
    if not cfg.device_token:
        return ("unpaired", None, None, None)
    headers = {"Authorization": f"Bearer {cfg.device_token}", "User-Agent": _UA}
    if cfg.config_etag:
        headers["If-None-Match"] = cfg.config_etag
    elif cfg.config_version:                 # installed before ETags were stored
        headers["If-None-Match"] = f'"v{cfg.config_version}"'
    url = f"{cfg.configurator_url.rstrip('/')}/device/config"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                    timeout=30) as resp:
            text = resp.read().decode("utf-8")
            ver = resp.headers.get("X-Config-Version")
            return ("updated", int(ver) if ver else None, text,
                    resp.headers.get("ETag"))
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return ("up-to-date", cfg.config_version, None, None)
        if e.code == 404:
            return ("none", None, None, None)
        return (f"error:HTTP {e.code}", None, None, None)
    except Exception as e:                       # network / TLS / timeout
        return (f"error:{e}", None, None, None)


def _atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    """Write ``text`` to ``path`` through a temp file and a rename. ``mode``,
    when given, is set on the temp file before anything is written to it
    (0o600 for a file that can hold the internet traffic key, TFCKEY1)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        if mode is not None:
            os.fchmod(f.fileno(), mode)
        f.write(text)
    os.replace(tmp, path)


def _copy_text(src: Path, dst: Path) -> None:
    """Copy ``src``'s text to ``dst`` at ``src``'s mode, so a backup of an
    owner-only file stays owner-only."""
    _atomic_write(dst, src.read_text("utf-8"), mode=stat.S_IMODE(src.stat().st_mode))


def _durable_write(path: Path, text: str, mode: int | None = None) -> None:
    """_atomic_write that also survives a power cut: fsync the temp file
    before the rename and the directory after it (docs: crash consistency).
    Used for the fix-gateway files, where a lost or empty default.yaml stops
    fix-gateway at the next start. ``mode``, when given, is set on the temp
    file before anything is written to it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        if mode is not None:
            os.fchmod(f.fileno(), mode)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        fd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return                                # no directory fsync on this OS
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _device_default_screen(cd: Path) -> str:
    """The device's current ``defaultScreen`` (so the managed boot screen can
    take its name and the boot screen flips without touching ``main/``). Defaults
    to PANEL if unset/unreadable."""
    import yaml
    try:
        main = yaml.safe_load((cd / "main" / "default.yaml").read_text("utf-8")) or {}
        ds = main.get("defaultScreen")
        if isinstance(ds, str) and ds.strip():
            return ds.strip()
    except Exception:
        pass
    return "PANEL"


def _sanitize(name: str) -> str:
    """A screen name safe for a screenbuilder screen key / include token / file
    name (letters, digits, underscore; never leading-digit)."""
    s = re.sub(r"[^A-Za-z0-9_]", "_", (name or "").strip()) or "SCREEN"
    if s[0].isdigit():
        s = "S_" + s
    return s


# The legacy CIFP Virtual VFR overlay and the stock include carrying its
# screen-level ``dbpath``. Which pyEfis the device runs decides whether a
# ``virtual_vfr`` needs it (AER-5675), so config-pull reads the installed
# pyEfis rather than assuming its version:
#   * LEGACY_ALWAYS -- before pyEfis #349: the overlay is always built and its
#     first resize raises on a ``None`` dbpath, so every ``virtual_vfr`` needs
#     the include.
#   * LEGACY_SVS_SKIP -- #349 (CIFP1) to #457: the overlay is skipped when SVS
#     is on, so only an SVS-off ``virtual_vfr`` needs it.
#   * LEGACY_NONE -- #457 (VVFR1) on: the overlay is gone; nothing reads it.
_VVFR_DB_INCLUDE = "screens/virtualvfr_db.yaml"
LEGACY_ALWAYS = "always"
LEGACY_SVS_SKIP = "svs-skip"
LEGACY_NONE = "none"


def _svs_enabled(opts: dict) -> bool:
    """Whether a ``virtual_vfr``'s SVS is on, resolved the way pyEfis's
    ``screenbuilder_factory`` does: the nested ``svs:`` dict overlaid by the
    flat ``svs_*`` editor options, so an explicit ``svs_enabled: false`` wins
    over the injected block. A missing ``enabled`` counts as off."""
    svs = opts.get("svs")
    cfg = dict(svs) if isinstance(svs, dict) else {}
    cfg.update({k[4:]: v for k, v in opts.items() if k.startswith("svs_")})
    return bool(cfg.get("enabled"))


def _overlay_mode(pkg: Path | None) -> str | None:
    """Classify an installed ``pyefis`` package directory by its legacy
    overlay: LEGACY_NONE when ``VirtualVfr.py`` is gone (#457), LEGACY_SVS_SKIP
    when it carries the #349 SVS skip (``_svs_owns_view``), LEGACY_ALWAYS when
    it predates #349. None when the directory isn't a recognisable pyEfis."""
    if pkg is None:
        return None
    ai = pkg / "instruments" / "ai"
    if not ai.is_dir():
        return None
    vvfr = ai / "VirtualVfr.py"
    if not vvfr.is_file():
        return LEGACY_NONE
    try:
        text = vvfr.read_text("utf-8", errors="replace")
    except OSError:
        return None
    return LEGACY_SVS_SKIP if "_svs_owns_view" in text else LEGACY_ALWAYS


def _pyefis_package_dir(scope: str | None = None) -> Path | None:
    """The ``pyefis`` package directory the pyEfis service actually runs: ask
    the unit's own interpreter (``ExecStart`` ``path=``) where ``pyefis`` lives,
    from the unit's ``WorkingDirectory``, without importing it. Falls back to a
    source checkout's ``src/pyefis`` under that directory. None if neither
    answers. Never raises."""
    scope = _resolve_scope(scope)
    workdir = _systemctl_show("WorkingDirectory", scope) or None
    m = re.search(r"path=(\S+)", _systemctl_show("ExecStart", scope))
    if m:
        try:
            out = subprocess.run(
                [m.group(1), "-c",
                 "import importlib.util as u; s = u.find_spec('pyefis'); "
                 "print(list(s.submodule_search_locations)[0] if s else '')"],
                cwd=workdir, capture_output=True, text=True, timeout=30)
            loc = out.stdout.strip()
            if out.returncode == 0 and loc and Path(loc).is_dir():
                return Path(loc)
        except Exception:
            pass
    if workdir and (Path(workdir) / "src" / "pyefis").is_dir():
        return Path(workdir) / "src" / "pyefis"
    return None


def legacy_overlay(cd: Path, scope: str | None = None) -> str:
    """Which legacy-overlay case this device is in (see LEGACY_*), probed once
    per install. When the installed pyEfis can't be located or read, answer
    LEGACY_ALWAYS: the include is then added to every ``virtual_vfr``, which
    every pyEfis accepts (#457 keeps the file as an empty stub for exactly
    this). When the device's config dir has no such file, answer LEGACY_NONE:
    a missing include is a hard error, so it must never be written."""
    if not (cd / _VVFR_DB_INCLUDE).is_file():
        return LEGACY_NONE
    return _overlay_mode(_pyefis_package_dir(scope)) or LEGACY_ALWAYS


def _prep_screen(screen_def: dict, legacy: str = LEGACY_NONE,
                 data_root: Path | None = None) -> dict:
    """Inject the device-side bits the editor can't know into one screen:

    * a ``virtual_vfr`` gets an ``svs`` options block (terrain/airport/water data
      paths) so it renders synthetic vision, unless it already carries one.
    * a ``virtual_vfr`` that the device's pyEfis would build the legacy CIFP
      overlay for (``legacy``, from legacy_overlay()) gets the stock
      ``screens/virtualvfr_db.yaml`` include. That overlay raises on a ``None``
      dbpath on its first resize, which aborts pyEfis (AER-5675). On a pyEfis
      with #457 (VVFR1) nothing is added (AER-5421).
    * a ``moving_map``, top level or in a ``tab_section`` page, gets the
      airspace and rivers packs' ``airspace_db_path`` and ``river_db_path``,
      each unless it names one (_prep_maps).

    The data paths are built under ``data_root``, the updater's data root
    (default: the updater's default root). An include a screen already lists
    is left alone. Returns a new screen dict (the input is not mutated)."""
    from .config import _default_root
    root = Path(data_root) if data_root is not None else _default_root()
    screen_def = dict(screen_def)
    needs_db = False
    insts = []
    for inst in screen_def.get("instruments", []):
        if isinstance(inst, dict) and inst.get("type") == "virtual_vfr":
            inst = dict(inst)
            opts = dict(inst.get("options") or {})
            opts.setdefault("svs", _svs_opts(root))   # keep an explicit svs if present
            inst["options"] = opts
            if legacy == LEGACY_ALWAYS or (
                    legacy == LEGACY_SVS_SKIP and not _svs_enabled(opts)):
                needs_db = True
        insts.append(_prep_maps(inst, root))
    screen_def["instruments"] = insts
    if needs_db:
        inc = list(screen_def.get("include") or [])
        if _VVFR_DB_INCLUDE not in inc:
            inc.append(_VVFR_DB_INCLUDE)
        screen_def["include"] = inc
    return screen_def


def _prep_maps(inst, data_root: Path):
    """Give a ``moving_map`` each pack path in ``_MAP_PATHS`` under
    ``data_root`` that it names none for, also inside a ``tab_section``'s
    pages. Returns a new dict when it changes one; an explicit path is kept."""
    if not isinstance(inst, dict):
        return inst
    if inst.get("type") == "moving_map":
        opts = dict(inst.get("options") or {})
        for key, rel in _MAP_PATHS.items():
            if not opts.get(key):
                opts[key] = str(Path(data_root) / rel)
        return {**inst, "options": opts}
    if inst.get("type") == "tab_section" and isinstance(inst.get("tabs"), list):
        tabs = []
        for tab in inst["tabs"]:
            if isinstance(tab, dict) and isinstance(tab.get("instruments"), list):
                tab = {**tab, "instruments": [_prep_maps(i, data_root) for i in tab["instruments"]]}
            tabs.append(tab)
        return {**inst, "tabs": tabs}
    return inst


def _switch_button(button_cfg: str) -> dict:
    """A small bottom-centre "next screen" button instrument referencing the
    given per-screen button config file. Bottom-centre (cols 88-112 of 200)
    clears the airspeed/altitude tapes that hug the screen edges on a PFD; a
    user can reposition it in the editor."""
    return {
        "type": "button",
        "row": 102,
        "column": 88,
        "span": {"rows": 6, "columns": 24},
        "options": {"config": button_cfg},
    }


def _managed_rel_paths(cd: Path) -> list[str]:
    """Config-relative paths of every file an install writes (the override + all
    managed screen/button files), for snapshot/restore."""
    rels = ["preferences.yaml.custom", _PREFS_RECORD]
    sd = cd / "screens"
    if sd.is_dir():
        rels += [f"screens/{p.name}" for p in sorted(sd.glob("managed*.yaml"))]
    bd = cd / "buttons"
    if bd.is_dir():
        rels += [f"buttons/{p.name}" for p in sorted(bd.glob("managed-next*.yaml"))]
    if (cd / _MAIN_MANAGED).exists():
        rels.append(_MAIN_MANAGED)
    rels += _managed_descriptions(cd)
    if (cd / _PROFILE_REL).exists():
        rels.append(_PROFILE_REL)
    if (cd / _BINDINGS_MANAGED).exists():
        rels.append(_BINDINGS_MANAGED)
    return rels


def _managed_descriptions(cd: Path) -> list[str]:
    """Config-relative paths of the instrument descriptions config-pull
    installed (``instruments/managed_*.yaml``)."""
    dd = cd / _DESC_DIR
    if not dd.is_dir():
        return []
    return [f"{_DESC_DIR}/{p.name}" for p in sorted(dd.glob(f"{_DESC_PREFIX}*.yaml"))]


def _served_descriptions(block):
    """The files of a served ``instrument_descriptions:`` block,
    ``{type: text}``.

    ``{}`` when the block is absent (the panel uses no described
    instrument); ``(_MALFORMED, reason)`` when it is not a mapping of
    ``user.<name>`` to ``{sha256, base64}`` whose bytes decode as UTF-8 and
    match the hash. One bad entry spoils the block. Never raises."""
    import base64
    import binascii
    if block is None:
        return {}
    if not isinstance(block, dict):
        return (_MALFORMED, "instrument_descriptions is not a mapping")
    out = {}
    for t, entry in block.items():
        if not (isinstance(t, str) and _DESC_TYPE.fullmatch(t)):
            return (_MALFORMED, f"{t!r} is not a user.<name> type")
        if not (isinstance(entry, dict) and isinstance(entry.get("base64"), str)
                and isinstance(entry.get("sha256"), str)):
            return (_MALFORMED, f"{t}: base64 or sha256 is not a string")
        try:
            raw = base64.b64decode(entry["base64"], validate=True)
        except (binascii.Error, ValueError):
            return (_MALFORMED, f"{t}: not base64")
        if hashlib.sha256(raw).hexdigest() != entry["sha256"].strip().lower():
            return (_MALFORMED, f"{t}: does not match its sha256")
        try:
            out[t] = raw.decode("utf-8")
        except UnicodeDecodeError:
            return (_MALFORMED, f"{t}: not UTF-8")
    return out


def _apply_descriptions(cd: Path, block) -> dict:
    """Write each served description to ``instruments/managed_<type>.yaml``
    and remove a ``managed_*.yaml`` the panel no longer serves. Returns
    ``{"types": [...]}`` (the types now installed), plus ``skipped`` when a
    malformed block changed nothing."""
    served = _served_descriptions(block)
    if isinstance(served, tuple):
        return {"types": [], "skipped": served[1]}
    dd = cd / _DESC_DIR
    want = {f"{_DESC_PREFIX}{t}.yaml": text for t, text in served.items()}
    for name, text in want.items():
        if _read_text(dd / name) != text:
            _atomic_write(dd / name, text)
    for rel in _managed_descriptions(cd):
        if Path(rel).name not in want:
            (cd / rel).unlink(missing_ok=True)
    return {"types": sorted(served)}


def _positive_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def _served_profile(block):
    """The served ``profile:`` block as ``{schema_version, version, json}``.

    None when the block is absent (no active profile); ``(_MALFORMED,
    reason)`` when it is not a mapping whose ``json`` matches its
    ``sha256`` and parses as a JSON object carrying the block's
    ``schema_version``. Never raises."""
    import json
    if block is None:
        return None
    if not isinstance(block, dict):
        return (_MALFORMED, "profile is not a mapping")
    text, digest = block.get("json"), block.get("sha256")
    if not (isinstance(text, str) and isinstance(digest, str)):
        return (_MALFORMED, "json or sha256 is not a string")
    sv, version = block.get("schema_version"), block.get("version")
    if not (_positive_int(sv) and _positive_int(version)):
        return (_MALFORMED, "schema_version or version is not a positive integer")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest.strip().lower():
        return (_MALFORMED, "json does not match its sha256")
    try:
        doc = json.loads(text)
    except ValueError:
        return (_MALFORMED, "json does not parse")
    if not isinstance(doc, dict):
        return (_MALFORMED, "json is not an object")
    if doc.get("schema_version") != sv:
        return (_MALFORMED, "the document's schema_version is not the block's")
    return {"schema_version": sv, "version": version, "json": text}


def _apply_profile(cd: Path, block) -> dict:
    """Write the served profile document as ``aircraft_profile.json``, or
    remove the file when the served config carries none. Returns
    ``{"installed": bool, "changed": bool}``, plus ``version`` and
    ``schema_version`` when installed, or ``skipped`` when a malformed block
    changed nothing."""
    path = cd / _PROFILE_REL
    served = _served_profile(block)
    if isinstance(served, tuple):
        return {"installed": path.exists(), "changed": False, "skipped": served[1]}
    if served is None:
        if not path.exists():
            return {"installed": False, "changed": False}
        path.unlink()
        return {"installed": False, "changed": True}
    changed = _read_text(path) != served["json"]
    if changed:
        _atomic_write(path, served["json"], mode=0o600)   # can hold the traffic key
    else:
        os.chmod(path, 0o600)                 # one written before TFCKEY1
    return {"installed": True, "changed": changed, "version": served["version"],
            "schema_version": served["schema_version"]}


def _served_databindings(block):
    """The records of a served ``databindings:`` list.

    ``[]`` when the list is absent or empty (the panel implies no binding);
    ``(_MALFORMED, reason)`` when it is not a list of mappings, each with a
    string ``key`` and ``action`` and no field outside _BINDING_FIELDS. One
    bad record spoils the list. Never raises."""
    if block is None:
        return []
    if not isinstance(block, list):
        return (_MALFORMED, "databindings is not a list")
    for i, rec in enumerate(block):
        if not isinstance(rec, dict):
            return (_MALFORMED, f"binding {i} is not a mapping")
        extra = sorted(str(k) for k in rec if k not in _BINDING_FIELDS)
        if extra:
            return (_MALFORMED, f"binding {i} carries {', '.join(extra)}")
        if not (isinstance(rec.get("key"), str) and rec["key"]
                and isinstance(rec.get("action"), str) and rec["action"]):
            return (_MALFORMED, f"binding {i}: key or action is not a string")
    return list(block)


def _apply_databindings(cd: Path, block) -> dict:
    """Write the served bindings as ``databindings/managed.yaml`` (the
    ``panel`` layer) and point DATABINDING_MANAGED at it, or remove both when
    the served config carries none. Returns ``{"bindings": n, "changed":
    bool}``, or ``{"changed": False, "skipped": reason}`` when a malformed
    list changed nothing."""
    import yaml
    path = cd / _BINDINGS_MANAGED
    served = _served_databindings(block)
    custom = _load_custom(cd)
    inc = custom.get("includes") if isinstance(custom.get("includes"), dict) else {}
    if isinstance(served, tuple):
        return {"changed": False, "skipped": served[1]}
    if not served:
        changed = path.exists() or _BINDINGS_TOKEN in inc
        path.unlink(missing_ok=True)
        if inc.pop(_BINDINGS_TOKEN, None) is not None:
            _write_custom(cd, custom)
        return {"bindings": 0, "changed": changed}
    text = ("# The panel's data bindings, written by pyefis-data config-pull from\n"
            "# the configurator (BINDPANEL1). Replaced at every pull: edit your\n"
            "# own bindings in databindings/default.yaml, which loads after this.\n"
            + yaml.safe_dump({"layer": _BINDINGS_LAYER, "items": served}, sort_keys=False))
    changed = _read_text(path) != text or inc.get(_BINDINGS_TOKEN) != _BINDINGS_MANAGED
    if _read_text(path) != text:
        _atomic_write(path, text)
    if inc.get(_BINDINGS_TOKEN) != _BINDINGS_MANAGED:
        inc[_BINDINGS_TOKEN] = _BINDINGS_MANAGED
        custom["includes"] = inc
        _write_custom(cd, custom)
    return {"bindings": len(served), "changed": changed}


def _snapshot(cd: Path, fcd: Path | None = None) -> None:
    """Snapshot the current panel state to ``.panel_backup/`` so a failed swap
    can be rolled back to the last working panel. Taken before any install write,
    so it captures the PREVIOUS (working) config."""
    bk = cd / _BACKUP_DIR
    shutil.rmtree(bk, ignore_errors=True)
    bk.mkdir(parents=True, exist_ok=True)
    present = []
    for rel in _managed_rel_paths(cd):
        src = cd / rel
        if src.exists():
            _copy_text(src, bk / rel)
            present.append(rel)
    (bk / "manifest.txt").write_text("\n".join(present), encoding="utf-8")
    _snapshot_fixgw(bk, fcd)
    # Keep a one-time PRISTINE override (pre-ANY-panel) as the ultimate fallback.
    custom = cd / "preferences.yaml.custom"
    prepanel = cd / "preferences.yaml.custom.prepanel"
    if custom.exists() and not prepanel.exists():
        _atomic_write(prepanel, custom.read_text("utf-8"))


def snapshot(cd: Path | None = None, fcd: Path | None = None) -> None:
    """Snapshot the working panel and fix-gateway files now, for a change
    made outside install_config (a staged aircraft.ini installed on a pull
    that found the panel up to date)."""
    _snapshot(cd or config_dir(), fcd or fixgw_config_dir())


def _snapshot_fixgw(bk: Path, fcd: Path | None) -> None:
    """Add the fix-gateway files config-pull writes (preferences.yaml.custom,
    init_data/aircraft.ini, default.yaml, database/variables.yaml,
    connections/xplane.yaml, connections/tfcnet.yaml.custom,
    connections/fuel.yaml.custom) to the snapshot: each one's text (and mtime, which fix-gateway reads as its
    edited mark), or an ``absent`` marker when there is none, so rollback
    can remove a file the failed install created. Nothing when fix-gateway
    has no config dir here."""
    if fcd is None or not fcd.is_dir():
        return
    for rel, saved in ((_FIXGW_CUSTOM, _FIXGW_BACKUP), (_INI_REL, _INI_BACKUP),
                       (_FIXGW_MAIN, _MAIN_BACKUP), (_VARS_REL, _VARS_BACKUP),
                       (_XPLANE_REL, _XPLANE_BACKUP), (_TFCNET_REL, _TFCNET_BACKUP),
                       (_FUEL_REL, _FUEL_BACKUP)):
        src = fcd / rel
        dst = bk / saved
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.exists():
            _copy_text(src, dst)
            st = src.stat()                   # fix-gateway's edited mark
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        else:
            (bk / (saved + ".absent")).write_text("", encoding="utf-8")


def _load_custom(cd: Path) -> dict:
    import yaml
    p = cd / "preferences.yaml.custom"
    try:
        c = yaml.safe_load(p.read_text("utf-8")) or {}
    except Exception:
        c = {}
    return c if isinstance(c, dict) else {}


def _write_custom(cd: Path, custom: dict) -> None:
    import yaml
    _atomic_write(cd / "preferences.yaml.custom",
                  yaml.safe_dump(custom, sort_keys=False))


_MALFORMED = object()


def _served_units(prefs):
    """The ``units`` mapping of a served ``preferences:`` block.

    ``{}`` when the block is absent or sets no units (the profile does not
    manage any unit group); ``_MALFORMED`` when it is present but not a mapping
    of non-empty string group -> non-empty string unit. Never raises."""
    if prefs is None:
        return {}
    if not isinstance(prefs, dict):
        return _MALFORMED
    units = prefs.get("units")
    if units is None:
        return {}
    if not isinstance(units, dict):
        return _MALFORMED
    for g, u in units.items():
        if not (isinstance(g, str) and g.strip() and isinstance(u, str) and u.strip()):
            return _MALFORMED
    return {g.strip(): u.strip() for g, u in units.items()}


def _load_record(cd: Path) -> dict:
    import yaml
    try:
        rec = yaml.safe_load((cd / _PREFS_RECORD).read_text("utf-8")) or {}
    except Exception:
        return {}
    return rec if isinstance(rec, dict) else {}


def _update_record(cd: Path, key: str, value) -> None:
    """Set (or, for None, drop) one key of the record, keeping the others."""
    import yaml
    rec = _load_record(cd)
    if value is None:
        rec.pop(key, None)
    else:
        rec[key] = value
    _atomic_write(cd / _PREFS_RECORD, yaml.safe_dump(rec, sort_keys=False),
                  mode=0o600)                 # a pending tfcnet holds the traffic key


def _served_nearest(prefs):
    """The ``nearest`` mapping of a served ``preferences:`` block (NRSTRWY1).

    ``{}`` when the block or its ``nearest`` is absent (the profile sets no
    minimum runway); ``_MALFORMED`` when ``nearest`` is present but not a
    mapping holding only ``min_runway_ft`` as a number above 0. Never raises."""
    if not isinstance(prefs, dict):
        return {} if prefs is None else _MALFORMED
    nearest = prefs.get("nearest")
    if nearest is None:
        return {}
    if not isinstance(nearest, dict) or set(nearest) != {"min_runway_ft"}:
        return _MALFORMED
    v = nearest["min_runway_ft"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not (0 < v < float("inf")):
        return _MALFORMED
    return {"min_runway_ft": v}


AIRCRAFT_CATEGORIES = ("fixed_wing", "rotorcraft")


def _served_aircraft(prefs):
    """The ``aircraft`` mapping of a served ``preferences:`` block (NRSTHELI1).

    ``{}`` when the block or its ``aircraft`` is absent (the profile sets no
    category); ``_MALFORMED`` when ``aircraft`` is present but not a mapping
    holding only ``category`` as one of ``AIRCRAFT_CATEGORIES``. Never raises."""
    if not isinstance(prefs, dict):
        return {} if prefs is None else _MALFORMED
    aircraft = prefs.get("aircraft")
    if aircraft is None:
        return {}
    if not isinstance(aircraft, dict) or set(aircraft) != {"category"}:
        return _MALFORMED
    if aircraft["category"] not in AIRCRAFT_CATEGORIES:
        return _MALFORMED
    return {"category": aircraft["category"]}


def _load_prefs_record(cd: Path, key: str = "units") -> list[str]:
    groups = _load_record(cd).get(key)
    return [g for g in groups if isinstance(g, str)] if isinstance(groups, list) else []


def _merge_managed(cd: Path, custom: dict, key: str, served: dict) -> None:
    """Merge ``served`` into the ``key`` mapping of ``custom`` and record which
    of its keys config-pull wrote. A key is removed only if the record says
    config-pull wrote it; every other key under ``key`` is left alone. A
    non-mapping value there is left when there is nothing to write or remove,
    and replaced otherwise."""
    previous = _load_prefs_record(cd, key)
    current = custom.get(key)
    if current is not None and not isinstance(current, dict):
        if not served and not previous:
            return                        # nothing to do; leave the user's value
        current = None                    # an unreadable value is replaced
    current = dict(current or {})
    for k in previous:
        if k not in served:
            current.pop(k, None)
    current.update(served)
    if current:
        custom[key] = current
    else:
        custom.pop(key, None)
    if served or previous:
        _update_record(cd, key, sorted(served))


def _apply_preferences(cd: Path, custom: dict, prefs) -> tuple[dict, dict, dict]:
    """Merge the served preferences block's ``units``, ``nearest`` and
    ``aircraft`` into ``custom`` (the loaded preferences.yaml.custom, written
    by the caller) and update the record of the keys config-pull manages.
    Returns the units, the nearest settings and the aircraft settings now
    managed (``{}`` for none). A malformed block changes nothing at all; a
    malformed ``units``, ``nearest`` or ``aircraft`` leaves only that one alone.

    Only ``units.<group>``, ``nearest.<key>`` and ``aircraft.<key>`` keys are
    written, and one is only removed if the record says config-pull wrote it --
    every other key in the file, and a value the user set by hand, is left
    alone."""
    if prefs is not None and not isinstance(prefs, dict):
        return {}, {}, {}
    managed = []
    for key, served in (("units", _served_units(prefs)),
                        ("nearest", _served_nearest(prefs)),
                        ("aircraft", _served_aircraft(prefs))):
        if served is _MALFORMED:
            served = {}
        else:
            _merge_managed(cd, custom, key, served)
        managed.append(served)
    return tuple(managed)


def _served_main_roles(main) -> dict:
    """The display-role keys of a served ``main:`` block (DSP1): ``nodeID`` as
    a positive int, ``AuralEnabled`` as a bool. A key that is absent or not of
    that type is left out, so a typo leaves the device's own value. Never
    raises."""
    if not isinstance(main, dict):
        return {}
    out = {}
    node = main.get("nodeID")
    if isinstance(node, int) and not isinstance(node, bool) and node > 0:
        out["nodeID"] = node
    aural = main.get("AuralEnabled")
    if isinstance(aural, bool):
        out["AuralEnabled"] = aural
    return out


def _base_main_include(cd: Path) -> str:
    """The device's own ``MAIN_CONFIG`` from the BASE preferences.yaml (not the
    custom override, which may already point at the managed file)."""
    import yaml
    try:
        prefs = yaml.safe_load((cd / "preferences.yaml").read_text("utf-8")) or {}
        rel = (prefs.get("includes") or {}).get("MAIN_CONFIG")
        if isinstance(rel, str) and rel.strip() and rel.strip() != _MAIN_MANAGED:
            return rel.strip()
    except Exception:
        pass
    return _MAIN_STOCK


def _apply_main(cd: Path, custom: dict, main) -> dict:
    """Set the served display roles over the device's main config (DSP1).

    Writes ``main/managed.yaml`` = ``include:`` the device's own main file,
    then the served keys (pyEfis's loader lets a later key win, so they come
    after the include), and points ``MAIN_CONFIG`` in ``custom`` at it.
    With no served roles, an override config-pull wrote is removed and a
    ``MAIN_CONFIG`` the user set is left. Returns the roles now set."""
    import yaml
    roles = _served_main_roles(main)
    inc = custom.setdefault("includes", {})
    if not roles:
        if inc.get("MAIN_CONFIG") == _MAIN_MANAGED:
            del inc["MAIN_CONFIG"]
        return {}
    doc = {"include": _base_main_include(cd), **roles}
    _atomic_write(cd / _MAIN_MANAGED,
                  "# Display roles from the configurator (pyefis-data config-pull):\n"
                  "# the device's own main config, then this device's node and\n"
                  "# whether it plays the alert tones.\n"
                  + yaml.safe_dump(doc, sort_keys=False))
    inc["MAIN_CONFIG"] = _MAIN_MANAGED
    return roles


def _served_ownship(block):
    """The ``ownship_address`` of a served ``fixgw:`` block, upper case.

    None when the block is absent or sets no address (the profile does not
    manage it); ``_MALFORMED`` when it is present but not a mapping, or the
    address is not a quoted six-hex-digit string other than 000000. Never
    raises."""
    if block is None:
        return None
    if not isinstance(block, dict):
        return _MALFORMED
    addr = block.get(_FIXGW_KEY)
    if addr is None or addr == "":
        return None
    if not (isinstance(addr, str) and re.fullmatch(r"[0-9A-Fa-f]{6}", addr.strip())
            and int(addr, 16) != 0):
        return _MALFORMED
    return addr.strip().upper()


def _ownship_lines_removed(text: str) -> str:
    """``text`` without config-pull's marker comment and any top-level
    ``ownship_address:`` line."""
    out = [l for l in text.splitlines(keepends=True)
           if l.rstrip("\r\n") != _FIXGW_MARK
           and not re.match(r"ownship_address[ \t]*:", l)]
    return "".join(out)


def _apply_fixgw(cd: Path, fcd: Path | None, block) -> dict:
    """Write the served ``fixgw:`` block's ownship address into fix-gateway's
    preferences.yaml.custom, as one top-level line. Returns
    ``{"ownship_address": <now managed, or None>, "changed": bool}`` plus a
    ``skipped`` reason when nothing could be done.

    The file is edited as text, never re-dumped, so its comments and layout
    survive; the result must parse to exactly the old mapping with only this
    key changed, or nothing is written. A blank address removes the line only
    if it still holds the value config-pull recorded writing -- one the user
    changed by hand is left. A malformed block changes nothing."""
    import yaml
    served = _served_ownship(block)
    if served is _MALFORMED:
        return {"ownship_address": None, "changed": False, "skipped": "malformed fixgw block"}
    previous = _load_record(cd).get("fixgw_ownship_address")
    previous = previous if isinstance(previous, str) else None
    result = {"ownship_address": served, "changed": False}
    if served is None and previous is None:
        return result
    if fcd is None or not fcd.is_dir():
        result["skipped"] = "no fix-gateway config dir"
        return result
    path = fcd / _FIXGW_CUSTOM
    try:
        text = path.read_text("utf-8") if path.exists() else ""
        old = yaml.safe_load(text) if text.strip() else {}
    except Exception:
        old = None
    if not isinstance(old, dict):
        result["skipped"] = f"{path} is not a readable YAML mapping"
        return result
    current = old.get(_FIXGW_KEY)
    if served is None and current != previous:
        _update_record(cd, "fixgw_ownship_address", None)   # not ours any more
        return result
    new_text = _ownship_lines_removed(text)
    want = {k: v for k, v in old.items() if k != _FIXGW_KEY}
    if served is not None:
        if new_text and not new_text.endswith("\n"):
            new_text += "\n"
        new_text += f'{_FIXGW_MARK}\n{_FIXGW_KEY}: "{served}"\n'
        want[_FIXGW_KEY] = served
    try:
        ok = (yaml.safe_load(new_text) or {}) == want
    except Exception:
        ok = False
    if not ok:
        result["skipped"] = f"could not edit {path} safely"
        return result
    if new_text != text:
        _atomic_write(path, new_text)
        result["changed"] = True
    _update_record(cd, "fixgw_ownship_address", served)
    return result


def _served_top(block, keys, in_range, what):
    """The numbers of a served ``fixgw:`` block named by ``keys``, as
    ``{name: number}`` for each it sets: {} when it sets none or there is no
    block (the profile does not manage them). ``(_MALFORMED, reason)`` when
    one is not a plain decimal number for which ``in_range(name, value)``
    holds. Never raises."""
    if block is None:
        return {}
    if not isinstance(block, dict):
        return (_MALFORMED, "fixgw block is not a mapping")
    out = {}
    for k in keys:
        v = block.get(k)
        if v is None:
            continue
        if (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                or not in_range(k, v) or not _GLIDE_NUMBER.fullmatch(repr(v))):
            return (_MALFORMED, f"{k} is not a number in {what}: {v!r}")
        out[k] = v
    return out


def _glide_in_range(k, v):
    return v > 0 and not (k == "glide_turn_bank_deg" and v >= 90)


def _served_glide(block):
    """The glide numbers of a served ``fixgw:`` block (GLIDE4), in the range
    the glide plugin takes: above 0, and a bank below 90 (_served_top)."""
    return _served_top(block, _GLIDE_KEYS, _glide_in_range, "the glide plugin's range")


def _served_vs_limits(block):
    """The autopilot's vertical-speed limits of a served ``fixgw:`` block
    (VSLIM2), each inside its range in _VS_LIMIT_KEYS (_served_top)."""
    return _served_top(block, tuple(_VS_LIMIT_KEYS),
                       lambda k, v: _VS_LIMIT_KEYS[k][0] <= v <= _VS_LIMIT_KEYS[k][1],
                       "the autopilot limit's range")


def _apply_top(cd: Path, fcd: Path | None, served, keys, mark: str, record: str,
               name: str) -> dict:
    """Write ``served`` (from _served_top) into fix-gateway's
    preferences.yaml.custom, one line each under ``mark``, for the top-level
    preference ``keys``. Returns ``{name: {key: value now served}, "changed":
    bool}`` plus a ``skipped`` reason when nothing could be done.

    As for the ownship address: the file is edited as text and must re-parse
    to exactly the old mapping with only these keys changed, or nothing is
    written. A number the profile no longer sets is removed only while the
    file still holds the value config-pull recorded writing (under
    ``record``); one changed by hand is left. No default and no margin: each
    is written as served. A malformed block changes nothing."""
    import yaml
    if isinstance(served, tuple):
        return {name: {}, "changed": False, "skipped": served[1]}
    ours = _load_record(cd).get(record)
    ours = ours if isinstance(ours, dict) else {}
    res = {name: served, "changed": False}
    if not served and not ours:
        return res
    if fcd is None or not fcd.is_dir():
        return dict(res, skipped="no fix-gateway config dir")
    path = fcd / _FIXGW_CUSTOM
    cur = _custom_doc(fcd)
    if cur is None:
        return dict(res, skipped=f"{path} is not a readable YAML mapping")
    text, doc = cur
    new, want = text, dict(doc)
    for k in keys:
        if k in served:
            if doc.get(k) != served[k] and new is not None:
                new = _text_set_top(new, k, repr(served[k]), mark)
            want[k] = served[k]
        elif k in ours and k in doc and doc[k] == ours[k] and new is not None:
            new = _text_drop_top(new, k)
            want.pop(k)
    try:
        ok = new is not None and (yaml.safe_load(new) or {}) == want
    except Exception:
        ok = False
    if not ok:
        return dict(res, skipped=f"could not edit {path} safely")
    if new != text:
        _durable_write(path, new)
        res["changed"] = True
    _update_record(cd, record, served or None)
    return res


def _apply_glide(cd: Path, fcd: Path | None, block) -> dict:
    """Write the served glide numbers (GLIDE4) into fix-gateway's
    preferences.yaml.custom, where its glide plugin reads them when its
    connection file sets none (_apply_top). Returns ``{"glide": {name: value
    now served}, "changed": bool}`` plus a ``skipped`` reason."""
    return _apply_top(cd, fcd, _served_glide(block), _GLIDE_KEYS, _GLIDE_MARK,
                      "fixgw_glide", "glide")


def _apply_vs_limits(cd: Path, fcd: Path | None, block) -> dict:
    """Write the served autopilot vertical-speed limits (VSLIM2) into
    fix-gateway's preferences.yaml.custom, the way the glide numbers are
    written (_apply_top). Returns ``{"vs_limits": {name: value now served},
    "changed": bool}`` plus a ``skipped`` reason."""
    return _apply_top(cd, fcd, _served_vs_limits(block), tuple(_VS_LIMIT_KEYS),
                      _VS_LIMIT_MARK, "fixgw_vs_limits", "vs_limits")


def _served_fuel(block):
    """The ``fuel`` section of a served ``fixgw:`` block (FUELRING3), as
    ``{"cruise_ff_gph": n, "cruise_tas_kt": n}``. The configurator serves it
    only when the profile sets both.

    None when the block is absent or carries no section (the profile does
    not set them); ``(_MALFORMED, reason)`` when it is not a mapping of
    exactly the two, each a plain decimal number above 0. Never raises."""
    if block is None:
        return None
    if not isinstance(block, dict):
        return (_MALFORMED, "fixgw block is not a mapping")
    f = block.get("fuel")
    if f is None:
        return None
    if not isinstance(f, dict):
        return (_MALFORMED, "fuel is not a mapping")
    if set(f) != set(_FUEL_KEYS):
        return (_MALFORMED, f"fuel does not carry exactly {' and '.join(_FUEL_KEYS)}")
    for k in _FUEL_KEYS:
        v = f[k]
        if (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                or v <= 0 or not _GLIDE_NUMBER.fullmatch(repr(v))):
            return (_MALFORMED, f"fuel {k} is not a number above 0: {v!r}")
    return {k: f[k] for k in _FUEL_KEYS}


def _fuel_overlay(want: dict) -> str:
    """The connections/fuel.yaml.custom config-pull writes for ``want``."""
    return _FUEL_HEADER + "fuel:\n" + "".join(f"  {k}: {want[k]!r}\n" for k in _FUEL_KEYS)


def _apply_fuel(cd: Path, fcd: Path | None, block) -> dict:
    """Write the served cruise numbers (FUELRING3) into fix-gateway's
    connections/fuel.yaml.custom, where its fuel plugin reads them. Returns
    ``{"fuel": {name: value now served}, "changed": bool}`` plus a
    ``skipped`` reason when nothing could be done.

    config-pull owns the overlay whole and records the sha256 of what it
    wrote: an overlay it did not write is never replaced, and one edited
    since is left in place when the profile no longer sets the numbers. No
    default and no margin: each is written as served. A malformed block
    changes nothing."""
    served = _served_fuel(block)
    if isinstance(served, tuple):
        return {"fuel": {}, "changed": False, "skipped": served[1]}
    rec = _load_record(cd).get("fixgw_fuel")
    ours = rec.get("sha256") if isinstance(rec, dict) and isinstance(rec.get("sha256"), str) else None
    res = {"fuel": served or {}, "changed": False}
    if served is None and ours is None:
        return res
    if fcd is None or not fcd.is_dir():
        return dict(res, skipped="no fix-gateway config dir")
    path = fcd / _FUEL_REL
    now = _read_text(path)
    mine = now is not None and ours is not None and _ini_sha(now) == ours
    if served is None:
        if mine:
            path.unlink()
            res["changed"] = True
        _update_record(cd, "fixgw_fuel", None)
        return res
    want = _fuel_overlay(served)
    if now == want:
        if ours != _ini_sha(want):
            _update_record(cd, "fixgw_fuel", {"sha256": _ini_sha(want)})
        return res
    if now is not None and not mine:
        return dict(res, skipped=f"{path} was not written by config-pull; move it aside "
                                 "to let the profile set the cruise numbers")
    path.parent.mkdir(parents=True, exist_ok=True)
    _durable_write(path, want)
    _update_record(cd, "fixgw_fuel", {"sha256": _ini_sha(want)})
    return dict(res, changed=True)


def _served_ini(block):
    """The ``aircraft_ini`` text of a served ``fixgw:`` block.

    None when the block is absent or carries no file (the profile does not
    manage it); ``(_MALFORMED, reason)`` when the text is not a string, does
    not match ``aircraft_ini_sha256``, or holds a line the configurator's
    compiler never writes. Never raises."""
    if block is None:
        return None
    if not isinstance(block, dict):
        return (_MALFORMED, "fixgw block is not a mapping")
    text = block.get("aircraft_ini")
    if text is None:
        return None
    want = block.get("aircraft_ini_sha256")
    if not isinstance(text, str) or not isinstance(want, str):
        return (_MALFORMED, "aircraft_ini or its sha256 is not a string")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != want.strip().lower():
        return (_MALFORMED, "aircraft_ini does not match its sha256")
    bad = _ini_bad_line(text)
    if bad:
        return (_MALFORMED, f"aircraft_ini line not in the init_data dialect: {bad!r}")
    return text


def _ini_bad_line(text: str) -> str | None:
    """The first line of ``text`` that is not blank, a '#' comment, or a
    ``KEY[.aux] = <number>`` assignment; None when every line is one."""
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#") and not _INI_LINE.fullmatch(s):
            return line
    return None


def _ini_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _ini_tanks(text: str) -> int:
    """The highest fuel tank slot ``text`` names (``FUELQ5.Max = ...`` -> 5);
    0 when it names none. FUELQT, the total, is not a slot."""
    return _ini_highest(text, _INI_TANK)


def _ini_cylinders(text: str) -> int:
    """The highest cylinder slot ``text`` names (``CHT19.Max = ...`` -> 9,
    ``EGT14 = ...`` -> 4); 0 when it names none."""
    return _ini_highest(text, _INI_CYL)


def _ini_highest(text: str, pat: re.Pattern) -> int:
    slots = [int(m.group(1)) for line in text.splitlines()
             for m in [pat.match(line.strip())] if m]
    return max(slots, default=0)


def _vars_tanks(text: str | None) -> int | None:
    """``variables: t`` of a fix-gateway variables.yaml, or None when there
    is no file, it does not parse, or ``t`` is not a whole number."""
    return _vars_int(text, "t")


def _vars_int(text: str | None, key: str) -> int | None:
    """``variables: <key>`` of a fix-gateway variables.yaml, or None when
    there is no file, it does not parse, or the value is not a whole number."""
    import yaml
    try:
        doc = yaml.safe_load(text) if text is not None else None
    except Exception:
        return None
    var = doc.get("variables") if isinstance(doc, dict) else None
    v = var.get(key) if isinstance(var, dict) else None
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _raise_tanks(text: str, need: int) -> str | None:
    """variables.yaml ``text`` with ``t`` at least ``need``: ``text`` itself
    when it already is (``t`` is never lowered), the edited text otherwise,
    or None when it cannot be edited safely."""
    have = _vars_int(text, "t")
    if have is None:
        return None
    return _set_var(text, "t", max(have, need))


def _set_var(text: str, key: str, n: int) -> str | None:
    """variables.yaml ``text`` with ``variables: <key>`` set to ``n``:
    ``text`` itself when it already is, the edited text otherwise, or None
    when it cannot be edited safely. Only the number on the one ``<key>:``
    line changes; the result must re-parse to the same mapping with only
    ``variables: <key>`` different."""
    import yaml
    have = _vars_int(text, key)
    if have is None:
        return None
    if have == n:
        return text
    pat = _vars_line(key)
    lines = text.splitlines(keepends=True)
    hits = [i for i, l in enumerate(lines) if pat.match(l.rstrip("\r\n"))]
    if len(hits) != 1:
        return None
    i = hits[0]
    body = lines[i].rstrip("\r\n")
    m = pat.match(body)
    lines[i] = m.group(1) + str(n) + m.group(3) + lines[i][len(body):]
    new = "".join(lines)
    want = yaml.safe_load(text)
    want["variables"] = dict(want["variables"], **{key: n})
    try:
        ok = yaml.safe_load(new) == want
    except Exception:
        ok = False
    return new if ok else None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _enrol_ini(text: str) -> str | None:
    """``default.yaml`` text with ``{CONFIG}/init_data/aircraft.ini`` listed
    LAST under ``initialization files`` -- last wins, so the profile
    overrides the shipped defaults and custom.ini without touching them.

    Returns ``text`` itself when it is already so (idempotent), the edited
    text otherwise, or None when the file cannot be edited safely. Edited as
    text so every other line and comment is kept; an entry already listed
    elsewhere is moved, and the result must re-parse to exactly the old
    mapping with only that list changed."""
    import yaml
    try:
        doc = yaml.safe_load(text) if text.strip() else {}
    except Exception:
        return None
    if not isinstance(doc, dict):
        return None
    files = doc.get("initialization files")
    if files is None:
        files = []
    if not (isinstance(files, list) and all(isinstance(f, str) for f in files)):
        return None
    want_files = [f for f in files if f != _INI_ENTRY] + [_INI_ENTRY]
    if files == want_files:
        return text
    want = dict(doc)
    want["initialization files"] = want_files

    lines = text.splitlines(keepends=True)
    head = [i for i, l in enumerate(lines)
            if re.match(r"initialization files[ \t]*:[ \t]*(#.*)?$", l.rstrip("\r\n"))]
    entry = f'"{_INI_ENTRY}"'
    if not head:
        if "initialization files" in doc:
            return None                       # a form this edit does not know
        new = "".join(lines)
        if new and not new.endswith("\n"):
            new += "\n"
        new += f"initialization files:\n  - {entry}\n"
    else:
        h = head[0]
        items, end = [], h + 1
        while end < len(lines):
            s = lines[end].strip()
            if s and not s.startswith("#") and not re.match(r"[ \t]*- ", lines[end]):
                break
            if re.match(r"[ \t]*- ", lines[end]):
                items.append(end)
            end += 1
        ours = []
        for i in items:
            try:
                if yaml.safe_load(lines[i].strip()[2:]) == _INI_ENTRY:
                    ours.append(i)
            except Exception:
                return None
        indent = re.match(r"([ \t]*)- ", lines[items[0]]).group(1) if items else "  "
        keep = [i for i in items if i not in ours]
        at = (keep[-1] + 1) if keep else h + 1
        new_lines = list(lines)
        if not new_lines[at - 1].endswith("\n"):
            new_lines[at - 1] += "\n"
        new_lines.insert(at, f"{indent}- {entry}\n")
        for i in sorted(ours, reverse=True):
            new_lines.pop(i if i < at else i + 1)
        new = "".join(new_lines)
    try:
        ok = yaml.safe_load(new) == want
    except Exception:
        ok = False
    return new if ok else None


# Run by fix-gateway's own interpreter, ahead of the scripts below: build its
# database from its own config the way fixgw/server.py does at startup.
# Returns the main config and its directory.
_DB_LOAD = r"""
import os, sys, logging
logging.disable(logging.CRITICAL)


def load_db(cfg_file):
    import inspect
    import yaml
    from fixgw import cfg, database
    path = os.path.dirname(cfg_file)
    def merge(a, b):
        for k, v in (b or {}).items():
            if isinstance(v, dict) and isinstance(a.get(k), dict):
                merge(a[k], v)
            else:
                a[k] = v
    with open(os.path.join(path, "preferences.yaml")) as f:
        prefs = yaml.safe_load(f) or {}
    custom = os.path.join(path, "preferences.yaml.custom")
    if os.path.exists(custom):
        with open(custom) as f:
            merge(prefs, yaml.safe_load(f))
    config = cfg.from_yaml(cfg_file, preferences=prefs)
    # A variables: block in the preferences overrides variables.yaml, as
    # fixgw/server.py passes it, since fix-gateway #408 (an older one has
    # no overrides argument and no such block).
    dbfile = config["database file"].format(CONFIG=path)
    if "overrides" in inspect.signature(database.init).parameters:
        database.init(dbfile, overrides=prefs.get("variables"))
    else:
        database.init(dbfile)
    return config, path
"""

# Then load every init file it lists, with the live aircraft.ini swapped for
# the staged one. Prints one line per assignment fix-gateway would refuse
# (each one would stop it).
_DRY_RUN = _DB_LOAD + r"""
cfg_file, staged, live = sys.argv[1:4]
bad = 0
try:
    from fixgw import database
    config, path = load_db(cfg_file)
    files = [f.format(CONFIG=path) for f in (config.get("initialization files") or [])]
    files = [f for f in files if os.path.realpath(f) != os.path.realpath(live)] + [staged]
    # load_init_file expands a templated key (CHTec -> CHT11..CHT1c) first,
    # since fix-gateway#199; an older fix-gateway has no expand_key.
    expand = getattr(database, "expand_key", lambda k: [k])
    for fn in files:
        with open(fn) as f:
            for n, line in enumerate(f, 1):
                l = line.strip()
                if l and l[0] != "#":
                    x = l.split("=")
                    if len(x) >= 2:
                        try:
                            for key in expand(x[0].strip()):
                                database.write(key, x[1].strip())
                        except Exception as e:
                            bad += 1
                            print("%s:%d: %s (%s: %s)" % (os.path.basename(fn), n, l,
                                                          type(e).__name__, e))
except Exception as e:
    print("dry run could not run: %s: %s" % (type(e).__name__, e))
    sys.stdout.flush()
    os._exit(2)
sys.stdout.flush()
os._exit(1 if bad else 0)
"""


def _fixgw_python(scope: str, unit: str) -> tuple[str, str | None] | None:
    """fix-gateway's interpreter (the shebang of the unit's ExecStart script,
    or the script itself when it is python) and the unit's WorkingDirectory.
    None when it cannot be found. Never raises."""
    show = lambda prop: _systemctl_show(prop, scope, unit)
    m = re.search(r"path=(\S+)", show("ExecStart"))
    if not m:
        return None
    exe = m.group(1)
    # systemd marks a missing-ok WorkingDirectory with a leading "!" (the Pi's
    # fixgw unit shows "!/home/wpballard"); "-" is the unit-file spelling.
    workdir = show("WorkingDirectory").lstrip("!-") or None
    if re.search(r"python[\d.]*$", Path(exe).name):
        return exe, workdir
    try:
        with open(exe, "rb") as f:
            first = f.readline().decode("utf-8", "replace").strip()
    except OSError:
        return None
    if not first.startswith("#!"):
        return None
    interp = first[2:].strip().split()[0]
    return (interp, workdir) if Path(interp).is_file() else None


def validate_ini(fcd: Path, staged: Path) -> tuple[bool | None, str]:
    """Dry-run ``staged`` through fix-gateway's own loader (see _DRY_RUN).

    ``(True, "")`` when fix-gateway would load it, ``(False, why)`` when it
    would refuse a line (and so stop at startup), ``(None, why)`` when the
    check could not run here -- no fix-gateway service, or its interpreter
    cannot be found. Never raises."""
    found = _fixgw_unit()
    if found is None:
        return (None, "no fix-gateway service found to check aircraft.ini against")
    py = _fixgw_python(found[1], found[0])
    if py is None:
        return (None, "could not find fix-gateway's python to check aircraft.ini")
    try:
        out = subprocess.run(
            [py[0], "-c", _DRY_RUN, str(fcd / _FIXGW_MAIN), str(staged), str(fcd / _INI_REL)],
            cwd=py[1], capture_output=True, text=True, timeout=120)
    except Exception as e:
        return (None, f"fix-gateway dry run failed to start: {e}")
    msg = " | ".join(l for l in out.stdout.splitlines() if l.strip())[-600:]
    if out.returncode == 0:
        return (True, "")
    if out.returncode == 1:
        return (False, "fix-gateway would refuse: " + msg)
    return (None, msg or f"fix-gateway dry run exited {out.returncode}")


# Or write one key: exit 0 when the database takes it, 1 when it has no such
# key or aux (the KeyError that stops fix-gateway at startup), 2 when that
# could not be found out.
_KEY_PROBE = _DB_LOAD + r"""
cfg_file, key, value = sys.argv[1:4]
try:
    from fixgw import database
    load_db(cfg_file)
except Exception as e:
    print("probe could not run: %s: %s" % (type(e).__name__, e))
    sys.stdout.flush()
    os._exit(2)
try:
    database.write(key, value)
except KeyError:
    os._exit(1)
except Exception as e:
    print("%s: %s" % (type(e).__name__, e))
    sys.stdout.flush()
    os._exit(2)
os._exit(0)
"""


def fixgw_has_key(fcd: Path, key: str, value: str) -> bool | None:
    """Whether this device's fix-gateway database has ``key`` (an aux too,
    ``IAS.Vg``), its database built from ``fcd`` as fix-gateway builds it:
    True when it takes ``value`` there, False when it has no such key or
    aux, None when that cannot be found out here. Never raises."""
    found = _fixgw_unit()
    py = _fixgw_python(found[1], found[0]) if found is not None else None
    if py is None:
        return None
    try:
        out = subprocess.run([py[0], "-c", _KEY_PROBE, str(fcd / _FIXGW_MAIN), key, value],
                             cwd=py[1], capture_output=True, text=True, timeout=120)
    except Exception:
        return None
    return {0: True, 1: False}.get(out.returncode)


def _ini_without_vg(text: str) -> str:
    """``text`` without its ``IAS.Vg`` line, for a fix-gateway that has no
    such aux; ``text`` itself when it has none."""
    if not _INI_VG.search(text):
        return text
    out = re.sub(r"\n{3,}", "\n\n", _INI_VG.sub("", text))
    return out.rstrip("\n") + "\n" if out.strip() else ""


def _vg_absent(fcd: Path, text: str) -> bool:
    """True when ``text`` sets IAS.Vg and this device's fix-gateway has no
    Vg aux (one older than GLIDE2), which would refuse the whole file. False
    when it has one, or when that cannot be found out: the dry run then
    decides, as for any other line."""
    m = _INI_VG.search(text)
    return m is not None and fixgw_has_key(fcd, "IAS.Vg", m.group(1)) is False


_DROPS_PROBE = ("import sys\nfrom fixgw import database\n"
                "sys.exit(0 if callable(getattr(database, 'plugin_write', None)) else 1)\n")


def fixgw_drops_cylinder_writes() -> bool:
    """True when this device's fix-gateway drops a plugin write to a cylinder
    slot past ``c`` instead of raising (fix-gateway #382), so ``c`` may be
    lowered. False when it does not, or when that cannot be found out here.
    Never raises."""
    found = _fixgw_unit()
    py = _fixgw_python(found[1], found[0]) if found is not None else None
    if py is None:
        return False
    try:
        out = subprocess.run([py[0], "-c", _DROPS_PROBE], cwd=py[1],
                             capture_output=True, text=True, timeout=60)
    except Exception:
        return False
    return out.returncode == 0


def _cylinders_to_set(have: int | None, cyls: int) -> int:
    """The ``c`` to write for a file naming ``cyls`` cylinders over a current
    ``have``: ``cyls``, unless that lowers ``c`` on a fix-gateway that would
    raise on a plugin write past it, when ``have`` stays."""
    if have is not None and cyls < have and not fixgw_drops_cylinder_writes():
        return have
    return cyls


_OVERRIDES_PROBE = ("import sys, inspect\nfrom fixgw import database\n"
                    "sys.exit(0 if 'overrides' in inspect.signature(database.init).parameters "
                    "else 1)\n")


def fixgw_takes_overrides() -> bool:
    """True when this device's fix-gateway applies a ``variables:`` block in
    its preferences over database/variables.yaml (fix-gateway #408), so a
    count can be set without editing the shipped file. False when it does
    not, or when that cannot be found out here. Never raises."""
    found = _fixgw_unit()
    py = _fixgw_python(found[1], found[0]) if found is not None else None
    if py is None:
        return False
    try:
        out = subprocess.run([py[0], "-c", _OVERRIDES_PROBE], cwd=py[1],
                             capture_output=True, text=True, timeout=60)
    except Exception:
        return False
    return out.returncode == 0


def _prefs_var(fcd: Path, key: str) -> int | None:
    """``variables: <key>`` as fix-gateway's preferences set it
    (preferences.yaml.custom over preferences.yaml), or None."""
    import yaml
    v = None
    for rel in ("preferences.yaml", _FIXGW_CUSTOM):
        try:
            doc = yaml.safe_load(_read_text(fcd / rel) or "")
        except Exception:
            continue
        var = doc.get("variables") if isinstance(doc, dict) else None
        if isinstance(var, dict) and key in var:
            v = var[key]
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _var_now(fcd: Path, vars_text: str | None, key: str) -> int | None:
    """The count fix-gateway uses for ``key``: the preferences' override
    when there is one, else variables.yaml's."""
    v = _prefs_var(fcd, key)
    return v if v is not None else _vars_int(vars_text, key)


def _restorable_vars(fcd: Path) -> str | None:
    """The shipped variables.yaml (fix-gateway's variables.yaml.dist) when
    the device's copy is marked edited but differs from it only in the
    counts config-pull sets (``t``, ``c``) and the ``h:`` line an earlier
    config-pull added, so it can be handed back to fix-gateway's updater;
    None otherwise. Any other difference is someone's edit, and stays."""
    cur, dist = _read_text(fcd / _VARS_REL), _read_text(fcd / _VARS_DIST_REL)
    if cur is None or dist is None:
        return None
    if cur == dist:
        try:
            edited = os.path.getmtime(fcd / _VARS_REL) != _FIXGW_UNEDITED
        except OSError:
            return None
        return dist if edited else None
    x = _drop_stale_h(cur)
    for k in _COUNT_KEYS:
        want = _vars_int(dist, k)
        if want is not None and x is not None:
            x = _set_var(x, k, want)
    return dist if x == dist else None


def _set_counts(text: str, doc: dict, counts: dict) -> str | None:
    """preferences.yaml.custom ``text`` with ``variables:`` holding
    ``counts``, marked, every other line kept; None when the result would
    not re-parse to exactly that."""
    import yaml
    var = doc.get("variables", {})
    if not isinstance(var, dict):
        return None
    want = dict(doc, variables=dict(var, **counts))
    new = text
    for k, n in counts.items():
        if var.get(k) != n and new is not None:
            new = _text_set_child(new, "variables", k, str(n), mark=_COUNT_MARK)
    if new is None:
        return None
    try:
        ok = (yaml.safe_load(new) or {}) == want
    except Exception:
        ok = False
    return new if ok else None


def _kept_counts(fcd: Path, old_vars: str | None, restore: str) -> dict:
    """The counts an edited variables.yaml (``old_vars``) sets differently
    from the shipped ``restore`` and the preferences do not override: they
    move into the preferences, so handing the shipped file back changes
    nothing fix-gateway uses."""
    kept = {}
    for k in _COUNT_KEYS:
        mine = _vars_int(old_vars, k)
        if _prefs_var(fcd, k) is None and mine is not None and mine != _vars_int(restore, k):
            kept[k] = mine
    return kept


def variables_to_hand_back(fcd: Path | None = None) -> bool:
    """True when fix-gateway's variables.yaml is an edited copy config-pull
    can hand back (see _restorable_vars). Reads files only. Never raises."""
    fcd = fcd or fixgw_config_dir()
    return fcd is not None and _restorable_vars(fcd) is not None


def hand_back_variables(fcd: Path | None = None) -> dict:
    """Hand an edited variables.yaml back to fix-gateway's updater, on a pull
    that installs no aircraft.ini (maintenance mode only -- the caller
    decides that, and snapshots first): the counts it held move into
    preferences.yaml.custom, then the shipped copy is written with
    fix-gateway's unedited mark. ``{"changed": bool}``, plus ``counts`` (the
    ones kept) or a ``skipped`` reason. Nothing on a fix-gateway without
    the ``variables:`` override."""
    fcd = fcd or fixgw_config_dir()
    restore = _restorable_vars(fcd) if fcd is not None else None
    if restore is None:
        return {"changed": False}
    if not fixgw_takes_overrides():
        return {"changed": False, "skipped": "this device's fix-gateway has no variables: "
                                             "override (fix-gateway #408)"}
    vars_path, custom_path = fcd / _VARS_REL, fcd / _FIXGW_CUSTOM
    counts = _kept_counts(fcd, _read_text(vars_path), restore)
    if counts:
        cur = _custom_doc(fcd)
        new_custom = _set_counts(cur[0], cur[1], counts) if cur is not None else None
        if new_custom is None:
            return {"changed": False, "skipped": f"could not set the counts in {custom_path} "
                                                 "safely"}
        if new_custom != cur[0]:
            _durable_write(custom_path, new_custom)
    _write_vars(vars_path, restore, _FIXGW_UNEDITED)
    return {"changed": True, "counts": counts}


def _write_vars(path: Path, text: str, mtime: float | None) -> None:
    """Write variables.yaml, then give it ``mtime`` (None: now). fix-gateway
    reads its mtime as the edited mark."""
    _durable_write(path, text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def _stage_ini(cd: Path, fcd: Path, text: str) -> None:
    _durable_write(fcd / _INI_PENDING_REL, text)
    _update_record(cd, "fixgw_aircraft_ini_pending", _ini_sha(text))


def _drop_pending(cd: Path, fcd: Path) -> None:
    (fcd / _INI_PENDING_REL).unlink(missing_ok=True)
    if "fixgw_aircraft_ini_pending" in _load_record(cd):
        _update_record(cd, "fixgw_aircraft_ini_pending", None)


def pending_ini(cd: Path | None = None, fcd: Path | None = None) -> str | None:
    """The sha256 of the aircraft.ini staged for maintenance mode, or None.
    A staged file whose text no longer matches the recorded hash (a torn
    write) does not count. Never raises."""
    cd = cd or config_dir()
    fcd = fcd or fixgw_config_dir()
    want = _load_record(cd).get("fixgw_aircraft_ini_pending")
    text = _read_text(fcd / _INI_PENDING_REL)
    if isinstance(want, str) and text is not None and _ini_sha(text) == want:
        return want
    return None


def _apply_aircraft_ini(cd: Path, fcd: Path | None, block, maintenance: bool) -> dict:
    """Stage the served aircraft.ini, and in maintenance mode install it.
    Returns ``{"state": ..., "changed": bool}`` (plus ``sha256``, and a
    ``skipped`` reason when nothing could be done). ``state`` is None (not
    managed), ``unchanged``, ``pending`` (staged, waiting for maintenance
    mode) or ``installed``. ``changed`` means fix-gateway must restart."""
    served = _served_ini(block)
    if served is None:
        return {"state": None, "changed": False}
    if isinstance(served, tuple):
        return {"state": None, "changed": False, "skipped": served[1]}
    if fcd is None or not fcd.is_dir():
        return {"state": None, "changed": False, "skipped": "no fix-gateway config dir"}
    sha = _ini_sha(served)
    main = _read_text(fcd / _FIXGW_MAIN)
    need = _ini_tanks(served)
    cyls = _ini_cylinders(served)
    vars_text = _read_text(fcd / _VARS_REL)
    tanks_ok = not need or (_var_now(fcd, vars_text, "t") or 0) >= need
    have_c = _var_now(fcd, vars_text, "c")
    live = _read_text(fcd / _INI_REL)
    if ((live == served or (live != served and live == _ini_without_vg(served)
                            and _vg_absent(fcd, served)))
            and main is not None
            and _enrol_ini(main) == main and tanks_ok
            and (not cyls or have_c == cyls or (
                have_c is not None and _cylinders_to_set(have_c, cyls) == have_c))
            and (_restorable_vars(fcd) is None or not fixgw_takes_overrides())):
        _drop_pending(cd, fcd)
        return {"state": "unchanged", "changed": False, "sha256": sha}
    _stage_ini(cd, fcd, served)
    if not maintenance:
        return {"state": "pending", "changed": False, "sha256": sha}
    return install_pending_ini(cd, fcd)


def install_pending_ini(cd: Path | None = None, fcd: Path | None = None) -> dict:
    """Install the staged aircraft.ini (maintenance mode only -- the caller
    decides that). Same result shape as _apply_aircraft_ini, plus ``tanks``
    when fix-gateway's tank count was raised and ``cylinders`` when its
    cylinder count was set. The staged file is checked against its recorded
    hash; fix-gateway's ``t`` is raised to the highest FUELQ slot it names
    (never lowered) and its ``c`` set to the highest CHT/EGT cylinder slot
    (raised, or lowered when fix-gateway can take it), as overrides in
    preferences.yaml.custom where fix-gateway reads them (an edited
    variables.yaml is handed back, ``variables_restored``) or else in
    variables.yaml; it is dry-run through fix-gateway's loader, which so
    sees the new counts; then written in place and listed in default.yaml,
    in that order (a default.yaml naming a missing file stops fix-gateway).
    The new counts alone load with the old files, and are put back when
    the install goes no further. A file fix-gateway would refuse is dropped;
    one that could not be checked stays staged."""
    cd = cd or config_dir()
    fcd = fcd or fixgw_config_dir()
    sha = pending_ini(cd, fcd)
    if sha is None:
        return {"state": None, "changed": False}
    staged = fcd / _INI_PENDING_REL
    vars_path = fcd / _VARS_REL
    custom_path = fcd / _FIXGW_CUSTOM
    old_vars = _read_text(vars_path)
    old_custom = _read_text(custom_path)
    try:
        old_mtime = os.path.getmtime(vars_path)
    except OSError:
        old_mtime = None
    text = staged.read_text("utf-8")
    omit = {}
    if _vg_absent(fcd, text):
        # GLIDE4: install the rest; the glide ring reads NO PERF until
        # fix-gateway has the aux and the file is pulled again.
        text = _ini_without_vg(text)
        _stage_ini(cd, fcd, text)
        sha = _ini_sha(text)
        omit = {"omitted": ["IAS.Vg"]}
    need = _ini_tanks(text)
    cyls = _ini_cylinders(text)
    t_was, c_was = _var_now(fcd, old_vars, "t"), _var_now(fcd, old_vars, "c")
    new_vars, new_custom, want_c = old_vars, old_custom, cyls
    keep = lambda why: {"state": "pending", "changed": False, "sha256": sha, "skipped": why,
                        **omit}
    restore = _restorable_vars(fcd)
    if (need or cyls or restore is not None) and fixgw_takes_overrides():
        counts = {}
        if restore is not None:
            counts = _kept_counts(fcd, old_vars, restore)
            new_vars = restore
        if need and t_was is None:
            return keep(f"aircraft.ini names fuel tank {need}; fix-gateway sets no t "
                        f"in {vars_path} to raise")
        if need and need > t_was:
            counts["t"] = need
        if cyls and c_was is None:
            return keep(f"aircraft.ini names cylinder {cyls}; fix-gateway sets no c "
                        f"in {vars_path} to set")
        if cyls:
            want_c = _cylinders_to_set(c_was, cyls)
            if want_c != c_was:
                counts["c"] = want_c
        if counts:
            cur = _custom_doc(fcd)
            new_custom = _set_counts(cur[0], cur[1], counts) if cur is not None else None
            if new_custom is None:
                return keep(f"aircraft.ini needs {', '.join(f'{k}: {n}' for k, n in counts.items())}; "
                            f"could not set that in {custom_path} safely")
    else:
        # A fix-gateway without the override: the counts go in variables.yaml,
        # which fix-gateway then no longer updates.
        restore = None
        if need:
            new_vars = _raise_tanks(old_vars, need) if old_vars is not None else None
            if new_vars is None:
                return keep(f"aircraft.ini names fuel tank {need}; could not set "
                            f"t: {need} in {vars_path} safely")
        if cyls:
            want_c = _cylinders_to_set(_vars_int(new_vars, "c"), cyls)
            new_vars = _set_var(new_vars, "c", want_c) if new_vars is not None else None
            if new_vars is None:
                return keep(f"aircraft.ini names cylinder {cyls}; could not set "
                            f"c: {cyls} in {vars_path} safely")
    vars_written = new_vars != old_vars or restore is not None
    if new_custom != old_custom:
        _durable_write(custom_path, new_custom)
    if vars_written:
        _write_vars(vars_path, new_vars, _FIXGW_UNEDITED if restore is not None else None)
    t_now, c_now = _var_now(fcd, new_vars, "t"), _var_now(fcd, new_vars, "c")

    def stopped(res: dict) -> dict:
        res.update(omit)
        if new_custom != old_custom:
            if old_custom is None:
                custom_path.unlink(missing_ok=True)
            else:
                _durable_write(custom_path, old_custom)
        if vars_written:
            _write_vars(vars_path, old_vars, old_mtime)
        return res

    ok, why = validate_ini(fcd, staged)
    if ok is False:
        _drop_pending(cd, fcd)
        return stopped({"state": None, "changed": False, "sha256": sha, "skipped": why})
    if ok is None:
        return stopped({"state": "pending", "changed": False, "sha256": sha, "skipped": why})
    main = _read_text(fcd / _FIXGW_MAIN)
    new_main = _enrol_ini(main) if main is not None else None
    if new_main is None:
        return stopped({"state": "pending", "changed": False, "sha256": sha,
                        "skipped": f"could not list aircraft.ini in {fcd / _FIXGW_MAIN} safely"})
    _durable_write(fcd / _INI_REL, staged.read_text("utf-8"))
    if new_main != main:
        _durable_write(fcd / _FIXGW_MAIN, new_main)
    _drop_pending(cd, fcd)
    res = {"state": "installed", "changed": True, "sha256": sha, **omit}
    if t_now != t_was:
        res["tanks"] = need
    if c_now != c_was:
        res["cylinders"] = want_c
    if want_c != cyls:
        res["cylinders_kept"] = {"c": want_c, "profile": cyls}
    if restore is not None:
        res["variables_restored"] = True
    return res


def _served_intercom(block):
    """The ``intercom`` section of a served ``fixgw:`` block (AUD3), as
    ``{"stations": 1..8, "mixer": "none"|"icom1"|"xplane"}``, plus
    ``"aux_duck_db": 10..15`` when the section sets it (AUD3b).

    None when the block is absent or carries no section (the profile does
    not manage the audio panel); ``(_MALFORMED, reason)`` when it is not a
    mapping of an in-range whole ``stations``, a known ``mixer`` and, when
    present, an in-range whole ``aux_duck_db``. Never raises."""
    if block is None:
        return None
    if not isinstance(block, dict):
        return (_MALFORMED, "fixgw block is not a mapping")
    ic = block.get("intercom")
    if ic is None:
        return None
    if not isinstance(ic, dict):
        return (_MALFORMED, "intercom is not a mapping")
    n = ic.get("stations")
    if not (isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= _INTERCOM_MAX):
        return (_MALFORMED, f"intercom stations is not a whole number from 1 to {_INTERCOM_MAX}")
    if ic.get("mixer") not in _INTERCOM_MIXERS:
        return (_MALFORMED, f"intercom mixer is not one of {', '.join(_INTERCOM_MIXERS)}")
    out = {"stations": n, "mixer": ic["mixer"]}
    if "aux_duck_db" in ic:
        d, (lo, hi) = ic["aux_duck_db"], _INTERCOM_AUX_DUCK
        if not (isinstance(d, int) and not isinstance(d, bool) and lo <= d <= hi):
            return (_MALFORMED, f"intercom aux_duck_db is not a whole number from {lo} to {hi}")
        out["aux_duck_db"] = d
    return out


# The lines config-pull owns in fix-gateway's preferences.yaml.custom for the
# intercom (AUD3; fix-gateway connections/audio.yaml and #408): the station
# count as a ``variables:`` override, the ``audio`` plugin's enable flag and
# its mixer, and the AUX duck depth when the profile sets one (AUD3b). Each
# carries this mark, so a reader can tell them from the
# builder's own lines.
_IC_MARK = "# AUD3: set by pyefis-data config-pull from the aircraft profile"


def _top_header(lines: list[str], key: str) -> list[int]:
    return [i for i, l in enumerate(lines)
            if re.match(re.escape(key) + r"[ \t]*:([ \t].*)?$", l.rstrip("\r\n"))]


def _block_children(lines: list[str], head: int) -> tuple[list[int], int]:
    """The indented, non-comment lines under the top-level line ``head``,
    and the index just past the block (comments and blank lines inside it
    included)."""
    kids, end = [], head + 1
    while end < len(lines):
        body = lines[end].rstrip("\r\n")
        if body.strip() and not re.match(r"[ \t]", body):
            break
        if body.strip() and not body.lstrip().startswith("#"):
            kids.append(end)
        end += 1
    return kids, end


def _text_set_top(text: str, key: str, value: str, mark: str = _IC_MARK) -> str | None:
    """``text`` with the top-level ``key:`` holding ``value`` (YAML text),
    marked. An existing scalar line is replaced in place; a block form is
    refused (None)."""
    lines = text.splitlines(keepends=True)
    hits = _top_header(lines, key)
    line = f"{key}: {value}  {mark}\n"
    if len(hits) > 1:
        return None
    if hits:
        i = hits[0]
        if _block_children(lines, i)[0]:
            return None
        lines[i] = line
        return "".join(lines)
    new = "".join(lines)
    if new and not new.endswith("\n"):
        new += "\n"
    return new + line


def _text_drop_top(text: str, key: str) -> str | None:
    lines = text.splitlines(keepends=True)
    hits = _top_header(lines, key)
    if len(hits) != 1 or _block_children(lines, hits[0])[0]:
        return None
    del lines[hits[0]]
    return "".join(lines)


def _text_set_child(text: str, section: str, key: str, value: str,
                    mark: str = _IC_MARK) -> str | None:
    """``text`` with ``section: {key: value}`` set (YAML text), marked,
    keeping every sibling line. The section is added when absent; a flow
    form is refused (None)."""
    lines = text.splitlines(keepends=True)
    hits = _top_header(lines, section)
    line_for = lambda indent: f"{indent}{key}: {value}  {mark}\n"
    if len(hits) > 1:
        return None
    if not hits:
        new = "".join(lines)
        if new and not new.endswith("\n"):
            new += "\n"
        return new + f"{section}:\n" + line_for("  ")
    h = hits[0]
    if not re.match(re.escape(section) + r"[ \t]*:[ \t]*(#.*)?$", lines[h].rstrip("\r\n")):
        return None                       # a value on the header line: not a block
    kids, _ = _block_children(lines, h)
    mine = [i for i in kids if re.match(r"[ \t]+" + re.escape(key) + r"[ \t]*:", lines[i])]
    if len(mine) > 1:
        return None
    indent = re.match(r"([ \t]+)", lines[kids[0]]).group(1) if kids else "  "
    if mine:
        lines[mine[0]] = line_for(indent)
    else:
        at = (kids[-1] if kids else h)
        if not lines[at].endswith("\n"):
            lines[at] += "\n"
        lines.insert(at + 1, line_for(indent))
    return "".join(lines)


def _text_drop_child(text: str, section: str, key: str) -> str | None:
    """``text`` without ``section``'s ``key:`` line, and without the
    section header too when that leaves it empty (an empty ``enabled:``
    reads as None, which fix-gateway cannot index)."""
    lines = text.splitlines(keepends=True)
    hits = _top_header(lines, section)
    if len(hits) != 1:
        return None
    kids, _ = _block_children(lines, hits[0])
    mine = [i for i in kids if re.match(r"[ \t]+" + re.escape(key) + r"[ \t]*:", lines[i])]
    if len(mine) != 1:
        return None
    del lines[mine[0]]
    if len(kids) == 1:
        del lines[hits[0]]
    return "".join(lines)


def _intercom_doc(doc: dict, want: dict | None, ours: dict | None) -> dict:
    """The preferences mapping ``doc`` with the intercom lines set to
    ``want`` ({stations, mixer[, aux_duck_db]}), or, for None, with the ones
    config-pull recorded writing (``ours``) removed where they still hold
    that value. The ``audio_aux_duck`` line config-pull wrote goes the same
    way when ``want`` no longer sets a depth; one it did not write stays."""
    new = dict(doc)
    def child(section):
        v = new.get(section)
        return dict(v) if isinstance(v, dict) else {}
    if want is not None:
        new["variables"] = dict(child("variables"), h=want["stations"])
        new["enabled"] = dict(child("enabled"), AUDIO=True)
        new["audio_mixer"] = want["mixer"]
        if "aux_duck_db" in want:
            new["audio_aux_duck"] = want["aux_duck_db"]
        elif ours and "aux_duck_db" in ours and new.get("audio_aux_duck") == ours["aux_duck_db"]:
            new.pop("audio_aux_duck", None)
        return new
    if not ours:
        return new
    for section, key, value in (("variables", "h", ours.get("stations")),
                                ("enabled", "AUDIO", True)):
        sec = child(section)
        if key in sec and sec[key] == value:
            del sec[key]
            if sec:
                new[section] = sec
            else:
                new.pop(section, None)
    if new.get("audio_mixer") == ours.get("mixer"):
        new.pop("audio_mixer", None)
    if "aux_duck_db" in ours and new.get("audio_aux_duck") == ours["aux_duck_db"]:
        new.pop("audio_aux_duck", None)
    return new


def _intercom_text(text: str, doc: dict, want: dict | None, ours: dict | None) -> str | None:
    """preferences.yaml.custom ``text`` edited to _intercom_doc's mapping,
    as text, so every other line and comment is kept. None when the result
    would not re-parse to exactly that mapping."""
    import yaml
    target = _intercom_doc(doc, want, ours)
    new = text
    if want is not None:
        for step in (lambda t: _text_set_child(t, "variables", "h", str(want["stations"])),
                     lambda t: _text_set_child(t, "enabled", "AUDIO", "true"),
                     lambda t: _text_set_top(t, "audio_mixer", f'"{want["mixer"]}"')):
            new = step(new) if new is not None else None
        if "aux_duck_db" in want and new is not None:
            new = _text_set_top(new, "audio_aux_duck", str(want["aux_duck_db"]))
    else:
        for section, key in (("variables", "h"), ("enabled", "AUDIO")):
            if key in (doc.get(section) or {}) and key not in (target.get(section) or {}):
                new = _text_drop_child(new, section, key) if new is not None else None
        if "audio_mixer" in doc and "audio_mixer" not in target:
            new = _text_drop_top(new, "audio_mixer") if new is not None else None
    if "audio_aux_duck" in doc and "audio_aux_duck" not in target:
        new = _text_drop_top(new, "audio_aux_duck") if new is not None else None
    if new is None:
        return None
    try:
        ok = (yaml.safe_load(new) or {}) == target
    except Exception:
        ok = False
    return new if ok else None


def _drop_stale_h(text: str | None) -> str | None:
    """variables.yaml ``text`` without the ``h:`` line an earlier config-pull
    (makerplane-data #302) added with its comment, or ``text`` itself when
    there is none. That copy stays edited, so fix-gateway no longer updates
    it; the count now lives in preferences.yaml.custom."""
    if text is None:
        return None
    lines = text.splitlines(keepends=True)
    keep = [l for l in lines
            if not re.match(r"[ \t]+h[ \t]*:[ \t]*\d+[ \t]*# " + re.escape(_VARS_H_COMMENT) + r"$",
                            l.rstrip("\r\n"))]
    return "".join(keep)


def _custom_doc(fcd: Path) -> tuple[str, dict] | None:
    import yaml
    path = fcd / _FIXGW_CUSTOM
    try:
        text = path.read_text("utf-8") if path.exists() else ""
        doc = yaml.safe_load(text) if text.strip() else {}
    except Exception:
        return None
    return (text, doc) if isinstance(doc, dict) else None


def _intercom_now(doc: dict) -> dict | None:
    """The intercom fix-gateway's preferences.yaml.custom sets now, as
    {stations, mixer}, or None when it does not set all three lines."""
    var, en = doc.get("variables"), doc.get("enabled")
    h = var.get("h") if isinstance(var, dict) else None
    if not (isinstance(en, dict) and en.get("AUDIO") is True and isinstance(h, int)
            and doc.get("audio_mixer") in _INTERCOM_MIXERS):
        return None
    return {"stations": h, "mixer": doc["audio_mixer"]}


_AUDIO_PROBE = ("import sys, inspect\nfrom fixgw import database\n"
                "import fixgw.plugins.audio\n"
                "sys.exit(0 if 'overrides' in inspect.signature(database.init).parameters "
                "else 1)\n")


def fixgw_has_audio() -> bool | None:
    """True when this device's fix-gateway has the ``audio`` plugin and reads
    a ``variables:`` override from its preferences (fix-gateway #407, #408);
    False when it lacks either; None when that cannot be found out here.
    Never raises."""
    found = _fixgw_unit()
    py = _fixgw_python(found[1], found[0]) if found is not None else None
    if py is None:
        return None
    try:
        out = subprocess.run([py[0], "-c", _AUDIO_PROBE], cwd=py[1],
                             capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    return out.returncode == 0


def _audio_listed(fcd: Path) -> bool | None:
    """Whether fix-gateway's default.yaml lists the audio connection
    (``AUDIO_CONFIG``, or a path to ``audio.yaml``) under ``connections:
    include:``; None when the file cannot be read. fix-gateway adds it to an
    unedited copy itself; an edited one (a hand edit, or config-pull's own
    aircraft.ini entry) is never updated, so the plugin cannot load there."""
    return _connection_listed(fcd, "AUDIO_CONFIG", "audio.yaml")


def _connection_listed(fcd: Path, key: str, name: str) -> bool | None:
    """Whether fix-gateway's default.yaml lists a connection (``key``, or a
    path ending in ``name``) under ``connections: include:``; None when the
    file cannot be read."""
    import yaml
    try:
        doc = yaml.safe_load(_read_text(fcd / _FIXGW_MAIN) or "")
    except Exception:
        return None
    inc = ((doc or {}).get("connections") or {}).get("include") if isinstance(doc, dict) else None
    if not isinstance(inc, list):
        return None
    return any(e == key or (isinstance(e, str) and e.endswith(name)) for e in inc)


def pending_intercom(cd: Path | None = None) -> dict | None:
    """The intercom change staged for maintenance mode: ``{stations,
    mixer}`` to set, ``{"off": True}`` to remove config-pull's lines, or
    None. Never raises."""
    p = _load_record(cd or config_dir()).get("fixgw_intercom_pending")
    if isinstance(p, dict) and p.get("off") is True:
        return {"off": True}
    if isinstance(p, dict) and not isinstance(_served_intercom({"intercom": p}), tuple):
        return _served_intercom({"intercom": p})
    return None


def _ours_intercom(cd: Path) -> dict | None:
    rec = _load_record(cd).get("fixgw_intercom")
    return rec if isinstance(rec, dict) else None


def _apply_intercom(cd: Path, fcd: Path | None, block, maintenance: bool) -> dict:
    """Bring fix-gateway's audio panel to the served intercom section (AUD3):
    in its preferences.yaml.custom, ``variables: h`` (the station count),
    ``enabled: AUDIO: true`` (load the ``audio`` plugin) and ``audio_mixer``,
    plus ``audio_aux_duck`` when the section sets ``aux_duck_db`` (AUD3b).
    A profile with no section removes the lines config-pull wrote. Staged
    outside maintenance mode, written in it. Returns ``{"state": ...,
    "changed": bool}`` plus ``stations`` and ``mixer`` when the profile has a
    section, and a ``skipped`` reason when nothing could be done. ``state``
    is None (not managed), ``unchanged``, ``pending``, ``installed`` or
    ``removed``."""
    served = _served_intercom(block)
    if isinstance(served, tuple):
        return {"state": None, "changed": False, "skipped": served[1]}
    ours = _ours_intercom(cd)
    if served is None and ours is None:
        if pending_intercom(cd) is not None:
            _update_record(cd, "fixgw_intercom_pending", None)
        return {"state": None, "changed": False}
    res = {"state": None, "changed": False, **(served or {})}
    if fcd is None or not fcd.is_dir():
        return dict(res, skipped="no fix-gateway config dir")
    cur = _custom_doc(fcd)
    stale = _drop_stale_h(_read_text(fcd / _VARS_REL)) != _read_text(fcd / _VARS_REL)
    if (cur is not None and not stale and served is not None
            and _intercom_now(cur[1]) is not None
            and _intercom_doc(cur[1], served, ours) == cur[1]):
        _update_record(cd, "fixgw_intercom_pending", None)
        if ours != served:
            _update_record(cd, "fixgw_intercom", served)
        return dict(res, state="unchanged")
    _update_record(cd, "fixgw_intercom_pending", served or {"off": True})
    if not maintenance:
        return dict(res, state="pending")
    return dict(res, **install_pending_intercom(cd, fcd))


def install_pending_intercom(cd: Path | None = None, fcd: Path | None = None) -> dict:
    """Write the staged intercom change into fix-gateway's
    preferences.yaml.custom (maintenance mode only -- the caller decides
    that). Same result shape as _apply_intercom. Setting it needs a
    fix-gateway with the ``audio`` plugin and the ``variables:`` override,
    asked of the device's own fix-gateway first; without one, or a file
    that cannot be edited safely, the change stays staged. The ``h:`` line
    an earlier config-pull added to variables.yaml is removed."""
    cd = cd or config_dir()
    fcd = fcd or fixgw_config_dir()
    want = pending_intercom(cd)
    if want is None:
        return {"state": None, "changed": False}
    on = "off" not in want
    res = {"state": "pending", "changed": False, **(want if on else {})}
    if on:
        has = fixgw_has_audio()
        if not has:
            return dict(res, skipped="this device's fix-gateway has no audio plugin or "
                                     "variables: override (fix-gateway AUD1); update it, "
                                     "then pull again in maintenance mode" if has is False
                        else "could not ask this device's fix-gateway whether it has the "
                             "audio plugin")
    path = fcd / _FIXGW_CUSTOM
    cur = _custom_doc(fcd)
    new = _intercom_text(cur[0], cur[1], want if on else None, _ours_intercom(cd)) \
        if cur is not None else None
    if new is None:
        return dict(res, skipped=f"could not edit {path} safely")
    vars_path = fcd / _VARS_REL
    old_vars = _read_text(vars_path)
    new_vars = _drop_stale_h(old_vars)
    if new != cur[0]:
        _durable_write(path, new)
    if new_vars != old_vars:
        _durable_write(vars_path, new_vars)
    _update_record(cd, "fixgw_intercom", want if on else None)
    _update_record(cd, "fixgw_intercom_pending", None)
    res = dict(res, state="installed" if on else "removed",
               changed=new != cur[0] or new_vars != old_vars)
    if on and _audio_listed(fcd) is False:
        res["warning"] = (f"{fcd / _FIXGW_MAIN} does not list AUDIO_CONFIG under connections, "
                          "so fix-gateway will not load the audio plugin; that copy was "
                          "edited, and fix-gateway no longer updates it. The station count "
                          "still applies")
    return res


def _served_xpdr(block):
    """The ``xpdr`` section of a served ``fixgw:`` block (XPDR4), as
    ``{"vfr_code": "dddd"}``. None when the block is absent or carries no
    section (the profile does not manage the code); ``(_MALFORMED, reason)``
    when it is not a mapping of a four-digit 0-7 string. Never raises."""
    if block is None:
        return None
    if not isinstance(block, dict):
        return (_MALFORMED, "fixgw block is not a mapping")
    x = block.get("xpdr")
    if x is None:
        return None
    if not isinstance(x, dict):
        return (_MALFORMED, "xpdr is not a mapping")
    code = x.get("vfr_code")
    if not (isinstance(code, str) and _XPDR_CODE.fullmatch(code)) or set(x) != {"vfr_code"}:
        return (_MALFORMED, "xpdr vfr_code is not four digits 0-7")
    return {"vfr_code": code}


def _xpdr_lines(lines: list[str]) -> tuple[int, int, list[int]] | None:
    """Where the ``xpdr:`` block of the ``xplane:`` connection sits in
    xplane.yaml's ``lines``: (its header's index, the index of its last
    child line, the indices of its ``vfr_code:`` lines). None when there is
    no such block, or more than one, or it is not a plain block mapping
    with children (a flow form, a value on the header line)."""
    tops = _top_header(lines, "xplane")
    if len(tops) != 1:
        return None
    kids, _ = _block_children(lines, tops[0])
    if not kids:
        return None
    ind = lambda i: len(lines[i]) - len(lines[i].lstrip(" \t"))
    child = ind(kids[0])
    heads = [i for i in kids if ind(i) == child
             and re.match(r"[ \t]+xpdr[ \t]*:", lines[i])]
    if len(heads) != 1:
        return None
    h = heads[0]
    if not re.match(r"[ \t]+xpdr[ \t]*:[ \t]*(#.*)?$", lines[h].rstrip("\r\n")):
        return None
    under = []
    for i in kids[kids.index(h) + 1:]:
        if ind(i) <= child:
            break
        under.append(i)
    if not under:
        return None
    grand = ind(under[0])
    if any(ind(i) < grand for i in under):
        return None
    codes = [i for i in under if ind(i) == grand
             and re.match(r"[ \t]+vfr_code[ \t]*:", lines[i])]
    return h, under[-1], codes


def _xplane_doc(text: str | None):
    import yaml
    try:
        doc = yaml.safe_load(text) if text and text.strip() else None
    except Exception:
        return None
    return doc if isinstance(doc, dict) else None


def _xpdr_block(doc) -> dict | None:
    x = doc.get("xplane") if isinstance(doc, dict) else None
    x = x.get("xpdr") if isinstance(x, dict) else None
    return x if isinstance(x, dict) else None


def _xpdr_code_of(value) -> str | None:
    """A ``vfr_code`` value as fix-gateway's adapter reads it (``int()``,
    then four digits 0-7), as the code string; None when it reads none."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    code = "%04d" % n if 0 <= n <= 7777 else ""
    return code if _XPDR_CODE.fullmatch(code) else None


def _xpdr_now(fcd: Path) -> dict | None:
    """The X-Plane transponder adapter's settings in fix-gateway's
    connections/xplane.yaml: ``{"enabled": bool, "code": "dddd" | None,
    "line": the vfr_code line or None}``. None when the file or its
    ``xpdr:`` block cannot be read."""
    text = _read_text(fcd / _XPLANE_REL)
    blk = _xpdr_block(_xplane_doc(text))
    at = _xpdr_lines(text.splitlines(keepends=True)) if blk is not None else None
    if at is None or len(at[2]) > 1:
        return None
    line = text.splitlines(keepends=True)[at[2][0]] if at[2] else None
    return {"enabled": blk.get("enabled", False) is True,
            "code": _xpdr_code_of(blk.get("vfr_code", 1200)), "line": line}


def _xpdr_text(text: str, line: str | None) -> str | None:
    """xplane.yaml ``text`` with the ``xpdr:`` block's ``vfr_code:`` line
    replaced by ``line`` (added after the block's last line when there is
    none), or removed for None, keeping every other line and comment. None
    when the block cannot be edited safely or the result would not re-parse
    to the same mapping with only that one value changed."""
    import yaml
    lines = text.splitlines(keepends=True)
    at = _xpdr_lines(lines)
    if at is None or len(at[2]) > 1:
        return None
    _h, last, codes = at
    if line is not None and not line.endswith("\n"):
        line += "\n"
    if codes:
        if line is None:
            del lines[codes[0]]
        else:
            lines[codes[0]] = line
    elif line is not None:
        if not lines[last].endswith("\n"):
            lines[last] += "\n"
        lines.insert(last + 1, line)
    new = "".join(lines)
    old_doc, new_doc = _xplane_doc(text), _xplane_doc(new)
    if old_doc is None or new_doc is None:
        return None
    want = yaml.safe_load(line.strip()) if line is not None else {}
    if not isinstance(want, dict) or set(want) - {"vfr_code"}:
        return None
    import copy
    target = copy.deepcopy(old_doc)
    blk = _xpdr_block(target)
    blk.pop("vfr_code", None)
    blk.update(want)
    return new if new_doc == target else None


def _xpdr_line_for(text: str, code: str) -> str:
    """The marked ``vfr_code:`` line for ``code``, at the indent of the
    ``xpdr:`` block's children in ``text`` (which _xpdr_lines must find)."""
    lines = text.splitlines(keepends=True)
    h, last, _codes = _xpdr_lines(lines)
    first = next(l for l in lines[h + 1:last + 1]
                 if l.strip() and not l.lstrip().startswith("#"))
    indent = first[:len(first) - len(first.lstrip(" \t"))]
    return f'{indent}vfr_code: "{code}"  {_XPDR_MARK}\n'


def _xpdr_idle(fcd: Path, now: dict) -> str | None:
    """Why the code is not written although the profile sets one: the
    adapter is off in a copy fix-gateway still marks as shipped. The code
    does nothing there, and an edit would stop fix-gateway updating the
    file. None when it may be written."""
    path = fcd / _XPLANE_REL
    try:
        unedited = os.path.getmtime(path) == _FIXGW_UNEDITED
    except OSError:
        return None
    if unedited and not now["enabled"]:
        return (f"the X-Plane transponder adapter is off ({path} as shipped, "
                "xpdr: enabled: false); the code is written once it is on")
    return None


def _xpdr_ours_now(ours: dict | None, now: dict | None) -> bool:
    """True when the ``vfr_code:`` line is still the one config-pull wrote."""
    return (ours is not None and now is not None and now["line"] is not None
            and _XPDR_MARK in now["line"] and now["code"] == ours["vfr_code"])


def pending_xpdr(cd: Path | None = None) -> dict | None:
    """The VFR code change staged for maintenance mode: ``{"vfr_code":
    "dddd"}`` to set, ``{"off": True}`` to put back the line config-pull
    replaced, or None. Never raises."""
    p = _load_record(cd or config_dir()).get("fixgw_xpdr_pending")
    if isinstance(p, dict) and p.get("off") is True:
        return {"off": True}
    if isinstance(p, dict) and not isinstance(_served_xpdr({"xpdr": p}), tuple):
        return _served_xpdr({"xpdr": p})
    return None


def _ours_xpdr(cd: Path) -> dict | None:
    """What config-pull last wrote: ``{"vfr_code": ..., "was": the line it
    replaced or None, "was_sha256", "unedited": bool}``."""
    rec = _load_record(cd).get("fixgw_xpdr")
    return rec if isinstance(rec, dict) and isinstance(rec.get("vfr_code"), str) else None


def _apply_xpdr(cd: Path, fcd: Path | None, block, maintenance: bool) -> dict:
    """Bring the X-Plane transponder adapter's VFR code to the served
    ``xpdr`` section (XPDR4): ``vfr_code`` in the ``xpdr:`` block of
    fix-gateway's connections/xplane.yaml. A profile with no section puts
    back the line config-pull replaced. Staged outside maintenance mode,
    written in it. Returns ``{"state": ..., "changed": bool}`` plus
    ``vfr_code`` when the profile has a section, and a ``skipped`` reason
    when nothing could be done. ``state`` is None (not managed),
    ``unchanged``, ``pending``, ``installed`` or ``removed``."""
    served = _served_xpdr(block)
    if isinstance(served, tuple):
        return {"state": None, "changed": False, "skipped": served[1]}
    ours = _ours_xpdr(cd)
    if served is None and ours is None:
        if pending_xpdr(cd) is not None:
            _update_record(cd, "fixgw_xpdr_pending", None)
        return {"state": None, "changed": False}
    res = {"state": None, "changed": False, **(served or {})}
    if fcd is None or not fcd.is_dir():
        return dict(res, skipped="no fix-gateway config dir")
    now = _xpdr_now(fcd)
    if served is not None and now is not None:
        if now["code"] == served["vfr_code"]:
            _update_record(cd, "fixgw_xpdr_pending", None)
            return dict(res, state="unchanged")
        idle = _xpdr_idle(fcd, now)
        if idle:
            _update_record(cd, "fixgw_xpdr_pending", None)
            return dict(res, skipped=idle)
    if served is None and not _xpdr_ours_now(ours, now):
        # The line is no longer the one config-pull wrote: someone's edit.
        _update_record(cd, "fixgw_xpdr_pending", None)
        _update_record(cd, "fixgw_xpdr", None)
        return res
    _update_record(cd, "fixgw_xpdr_pending", served or {"off": True})
    if not maintenance:
        return dict(res, state="pending")
    return dict(res, **install_pending_xpdr(cd, fcd))


def install_pending_xpdr(cd: Path | None = None, fcd: Path | None = None) -> dict:
    """Write the staged VFR code into fix-gateway's connections/xplane.yaml
    (maintenance mode only -- the caller decides that). Same result shape
    as _apply_xpdr. A file without an ``xpdr:`` block (a fix-gateway older
    than XPDR1, or a copy edited before it), or one that cannot be edited
    safely, keeps the change staged. A copy fix-gateway still marks unedited
    whose adapter is off is left alone: the code does nothing there, and an
    edit would stop fix-gateway updating the file."""
    cd = cd or config_dir()
    fcd = fcd or fixgw_config_dir()
    want = pending_xpdr(cd)
    if want is None:
        return {"state": None, "changed": False}
    on = "off" not in want
    res = {"state": "pending", "changed": False, **(want if on else {})}
    path = fcd / _XPLANE_REL
    text = _read_text(path)
    now = _xpdr_now(fcd) if text is not None else None
    if now is None:
        return dict(res, skipped=f"{path} has no xpdr: block config-pull can edit "
                                 "(fix-gateway XPDR1 ships one)")
    ours = _ours_xpdr(cd)
    if on:
        idle = _xpdr_idle(fcd, now)
        if idle:
            _update_record(cd, "fixgw_xpdr_pending", None)
            return dict(res, state=None, skipped=idle)
        new = _xpdr_text(text, _xpdr_line_for(text, want["vfr_code"]))
    elif not _xpdr_ours_now(ours, now):
        _update_record(cd, "fixgw_xpdr_pending", None)
        _update_record(cd, "fixgw_xpdr", None)
        return {"state": None, "changed": False}
    else:
        new = _xpdr_text(text, ours.get("was"))
    if new is None:
        return dict(res, skipped=f"could not edit {path} safely")
    unedited = os.path.getmtime(path) == _FIXGW_UNEDITED
    changed = new != text
    if changed:
        _durable_write(path, new)
    if on:
        # A line config-pull wrote before, for another code: keep what it replaced.
        keep = ours is not None and now["line"] is not None and _XPDR_MARK in now["line"]
        _update_record(cd, "fixgw_xpdr", {
            "vfr_code": want["vfr_code"],
            "was": ours.get("was") if keep else now["line"],
            "was_sha256": ours.get("was_sha256") if keep else _ini_sha(text),
            "unedited": bool(ours.get("unedited")) if keep else unedited})
    else:
        if ours.get("unedited") and _ini_sha(new) == ours.get("was_sha256"):
            os.utime(path, (_FIXGW_UNEDITED, _FIXGW_UNEDITED))   # shipped again
        _update_record(cd, "fixgw_xpdr", None)
    _update_record(cd, "fixgw_xpdr_pending", None)
    res = dict(res, state="installed" if on else "removed", changed=changed)
    if on and changed and unedited:
        res["warning"] = (f"{path} was as fix-gateway shipped it; now edited, "
                          "fix-gateway no longer updates it (it writes the shipped "
                          "copy beside it as xplane.yaml.dist)")
    return res


def _served_tfcnet(block):
    """The ``tfcnet`` section of a served ``fixgw:`` block (TFCNET7), as
    ``{"provider": "adsb.fi"|"adsb.lol", "radius_nm": 1..250}`` plus
    ``"api_key"`` when the section carries one. The configurator serves the
    section only when the profile turns internet traffic on.

    None when the block is absent or carries no section (internet traffic
    is off, or not managed); ``(_MALFORMED, reason)`` when it is not a
    mapping of a known provider, an in-range whole radius and, when
    present, a key in the configurator's alphabet. Never raises."""
    if block is None:
        return None
    if not isinstance(block, dict):
        return (_MALFORMED, "fixgw block is not a mapping")
    t = block.get("tfcnet")
    if t is None:
        return None
    if not isinstance(t, dict):
        return (_MALFORMED, "tfcnet is not a mapping")
    if t.get("provider") not in _TFCNET_PROVIDERS:
        return (_MALFORMED, f"tfcnet provider is not one of {', '.join(_TFCNET_PROVIDERS)}")
    r, (lo, hi) = t.get("radius_nm"), _TFCNET_RADIUS
    if not (isinstance(r, int) and not isinstance(r, bool) and lo <= r <= hi):
        return (_MALFORMED, f"tfcnet radius_nm is not a whole number from {lo} to {hi}")
    out = {"provider": t["provider"], "radius_nm": r}
    if "api_key" in t:
        k = t["api_key"]
        if not (isinstance(k, str) and _TFCNET_KEY.fullmatch(k)):
            return (_MALFORMED, "tfcnet api_key is not up to 256 letters, digits and . _ ~ + / = : -")
        out["api_key"] = k
    if set(t) - {"provider", "radius_nm", "api_key"}:
        return (_MALFORMED, "tfcnet carries a setting config-pull does not write")
    return out


def _tfcnet_overlay(want: dict) -> str:
    """The connections/tfcnet.yaml.custom config-pull writes for ``want``.
    Quoted, so a provider or key is always read back as a string."""
    text = _TFCNET_HEADER + "tfcnet:\n" + f'  provider: "{want["provider"]}"\n' \
        + f"  radius_nm: {want['radius_nm']}\n"
    if "api_key" in want:
        text += f'  api_key: "{want["api_key"]}"\n'
    return text


def _write_tfcnet(path: Path, text: str) -> None:
    _durable_write(path, text, mode=0o600)


def _tfcnet_public(want: dict | None) -> dict:
    """What a result may carry of ``want``: never the key itself, which
    the CLI prints from the result."""
    if not want or "off" in want:
        return {}
    return {"provider": want["provider"], "radius_nm": want["radius_nm"],
            "key": "api_key" in want}


def _merge_over(base, over):
    """``over`` laid over ``base`` as fix-gateway's cfg.merge_dict does:
    mappings merge key by key, anything else replaces."""
    if not (isinstance(base, dict) and isinstance(over, dict)):
        return over
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge_over(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def _with_overlay(fcd: Path, rel: str):
    """fix-gateway's config file ``rel`` with its ``.custom`` overlay laid
    over it, parsed, or None when either cannot be read or parsed."""
    import yaml
    try:
        doc = yaml.safe_load(_read_text(fcd / rel) or "") or {}
        over = yaml.safe_load(_read_text(fcd / (rel + ".custom")) or "") or {}
    except Exception:
        return None
    return _merge_over(doc, over) if isinstance(doc, dict) and isinstance(over, dict) else None


def _stratux_traffic(fcd: Path) -> str | None:
    """Why the tfcnet plugin cannot be turned on here, or None: fix-gateway's
    stratux plugin is enabled with ``traffic`` on (its default), and it loads
    first, so it holds the traffic block and the tfcnet plugin would only log
    why it stays off (fix-gateway doc/plugins/tfcnet.md, "One traffic source
    per installation"). The files that cannot be read are taken as no stratux
    traffic: fix-gateway's own check at start still holds."""
    prefs = _with_overlay(fcd, "preferences.yaml")
    en = prefs.get("enabled") if isinstance(prefs, dict) else None
    if not (isinstance(en, dict) and en.get("STRATUX") is True):
        return None
    inc = prefs.get("includes")
    rel = inc.get("STRATUX_CONFIG") if isinstance(inc, dict) else None
    conn = _with_overlay(fcd, rel if isinstance(rel, str) and rel else _STRATUX_REL)
    st = conn.get("stratux") if isinstance(conn, dict) else None
    if isinstance(st, dict) and st.get("traffic", True) is False:
        return None
    return ("fix-gateway's stratux plugin is on with traffic: true, and there is one "
            "traffic source per installation: set traffic: false on its stratux "
            "connection, or turn internet traffic off in the configurator")


def _tfcnet_on(doc: dict) -> bool:
    en = doc.get("enabled")
    return isinstance(en, dict) and en.get("TFCNET") is True


_TFCNET_PROBE = ("import sys\nimport fixgw.plugins.tfcnet\nfrom fixgw import cfg\n"
                 "sys.exit(0 if getattr(cfg, 'OVERLAY_SUFFIX', None) == '.custom' else 1)\n")


def fixgw_has_tfcnet() -> bool | None:
    """True when this device's fix-gateway has the ``tfcnet`` plugin and
    lays a ``.custom`` overlay over each config file (fix-gateway TFCNET2
    and its cfg overlays); False when it lacks either; None when that cannot
    be found out here. Never raises."""
    found = _fixgw_unit()
    py = _fixgw_python(found[1], found[0]) if found is not None else None
    if py is None:
        return None
    try:
        out = subprocess.run([py[0], "-c", _TFCNET_PROBE], cwd=py[1],
                             capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    return out.returncode == 0


def pending_tfcnet(cd: Path | None = None) -> dict | None:
    """The internet traffic change staged for maintenance mode: the served
    section to set, ``{"off": True}`` to remove what config-pull wrote, or
    None. Never raises."""
    p = _load_record(cd or config_dir()).get("fixgw_tfcnet_pending")
    if isinstance(p, dict) and p.get("off") is True:
        return {"off": True}
    if isinstance(p, dict) and not isinstance(_served_tfcnet({"tfcnet": p}), tuple):
        return _served_tfcnet({"tfcnet": p})
    return None


def _ours_tfcnet(cd: Path) -> dict | None:
    """What config-pull last installed: ``{"sha256": the overlay it wrote}``."""
    rec = _load_record(cd).get("fixgw_tfcnet")
    return rec if isinstance(rec, dict) and isinstance(rec.get("sha256"), str) else None


def _apply_tfcnet(cd: Path, fcd: Path | None, block, maintenance: bool) -> dict:
    """Bring fix-gateway's tfcnet plugin to the served ``tfcnet`` section
    (TFCNET7): ``enabled: TFCNET: true`` in its preferences.yaml.custom and
    the provider, radius and key in connections/tfcnet.yaml.custom. A profile
    with no section (internet traffic off) removes what config-pull wrote.
    Refused beside a stratux plugin with traffic on. Staged outside
    maintenance mode, written in it. Returns ``{"state": ..., "changed":
    bool}`` plus ``provider``, ``radius_nm`` and ``key`` (whether a key is
    set, never the key) when the profile turns it on, and a ``skipped``
    reason when nothing could be done. ``state`` is None (not managed),
    ``unchanged``, ``pending``, ``installed`` or ``removed``."""
    served = _served_tfcnet(block)
    if isinstance(served, tuple):
        return {"state": None, "changed": False, "skipped": served[1]}
    ours = _ours_tfcnet(cd)
    if served is None and ours is None:
        if pending_tfcnet(cd) is not None:
            _update_record(cd, "fixgw_tfcnet_pending", None)
        return {"state": None, "changed": False}
    res = {"state": None, "changed": False, **_tfcnet_public(served)}
    if fcd is None or not fcd.is_dir():
        return dict(res, skipped="no fix-gateway config dir")
    cur = _custom_doc(fcd)
    if served is not None:
        busy = _stratux_traffic(fcd)
        if busy:
            _update_record(cd, "fixgw_tfcnet_pending", None)
            return dict(res, skipped=busy)
        want = _tfcnet_overlay(served)
        if (cur is not None and _tfcnet_on(cur[1]) and _read_text(fcd / _TFCNET_REL) == want
                and _connection_listed(fcd, _TFCNET_INCLUDE, "tfcnet.yaml") is not False):
            _update_record(cd, "fixgw_tfcnet_pending", None)
            if ours is None or ours["sha256"] != _ini_sha(want):
                _update_record(cd, "fixgw_tfcnet", {"sha256": _ini_sha(want)})
            return dict(res, state="unchanged")
    elif not _tfcnet_left(fcd, cur, ours):
        # Nothing config-pull wrote is still there: someone's edit.
        _update_record(cd, "fixgw_tfcnet_pending", None)
        _update_record(cd, "fixgw_tfcnet", None)
        return res
    _update_record(cd, "fixgw_tfcnet_pending", served or {"off": True})
    if not maintenance:
        return dict(res, state="pending")
    return dict(res, **install_pending_tfcnet(cd, fcd))


def _tfcnet_left(fcd: Path, cur, ours: dict | None) -> bool:
    """Whether anything config-pull wrote for the tfcnet plugin is still in
    place: the enable flag, or the overlay as it wrote it."""
    text = _read_text(fcd / _TFCNET_REL)
    return bool((cur is not None and _tfcnet_on(cur[1]))
                or (ours and text is not None and _ini_sha(text) == ours["sha256"]))


def _tfcnet_include(text: str, add: bool) -> str | None:
    """default.yaml ``text`` with ``TFCNET_CONFIG`` appended, marked, to
    ``connections: include:`` (``add``), or with the line config-pull added
    removed. ``text`` itself when there is nothing to do; None when the file
    cannot be edited safely. fix-gateway adds the entry to an unedited copy
    itself; a copy edited before (config-pull's own aircraft.ini entry is
    one) is never updated, so without this the plugin never loads there.
    Edited as text and re-parsed, like _enrol_ini."""
    import yaml
    try:
        doc = yaml.safe_load(text) if text.strip() else {}
    except Exception:
        return None
    con = doc.get("connections") if isinstance(doc, dict) else None
    inc = con.get("include") if isinstance(con, dict) else None
    if not isinstance(inc, list):
        return None
    lines = text.splitlines(keepends=True)
    if add:
        if _TFCNET_INCLUDE in inc:
            return text
        tops = _top_header(lines, "connections")
        if len(tops) != 1:
            return None
        kids, _ = _block_children(lines, tops[0])
        heads = [i for i in kids
                 if re.match(r"[ \t]+include[ \t]*:[ \t]*(#.*)?$", lines[i].rstrip("\r\n"))]
        if len(heads) != 1:
            return None
        hind = len(lines[heads[0]]) - len(lines[heads[0]].lstrip(" \t"))
        items = []
        for i in range(heads[0] + 1, len(lines)):
            body = lines[i].rstrip("\r\n")
            if not body.strip() or body.lstrip().startswith("#"):
                continue
            m = re.match(r"([ \t]*)- ", body)
            if not m or len(m.group(1)) < hind:
                break
            items.append(i)
        indent = re.match(r"([ \t]*)- ", lines[items[0]]).group(1) if items else " " * (hind + 2)
        at = (items[-1] if items else heads[0]) + 1
        new_lines = list(lines)
        if not new_lines[at - 1].endswith("\n"):
            new_lines[at - 1] += "\n"
        new_lines.insert(at, f"{indent}- {_TFCNET_INCLUDE}  {_TFCNET_MARK}\n")
        want = inc + [_TFCNET_INCLUDE]
    else:
        ours = [i for i, l in enumerate(lines)
                if _TFCNET_MARK in l and re.match(r"[ \t]*- " + _TFCNET_INCLUDE + r"[ \t]+#", l)]
        if not ours:
            return text
        if len(ours) != 1 or inc.count(_TFCNET_INCLUDE) != 1:
            return None
        new_lines = [l for i, l in enumerate(lines) if i != ours[0]]
        want = [e for e in inc if e != _TFCNET_INCLUDE]
    new = "".join(new_lines)
    target = dict(doc, connections=dict(con, include=want))
    try:
        ok = yaml.safe_load(new) == target
    except Exception:
        ok = False
    return new if ok else None


def install_pending_tfcnet(cd: Path | None = None, fcd: Path | None = None) -> dict:
    """Write the staged internet traffic change (maintenance mode only --
    the caller decides that). Same result shape as _apply_tfcnet. Turning
    it on needs a fix-gateway with the tfcnet plugin and config overlays,
    asked of the device's own fix-gateway first, and no stratux traffic
    source; an overlay config-pull did not write is never replaced. Without
    those, or a preferences file that cannot be edited safely, the change
    stays staged (a stratux refusal is dropped: the next pull asks again).
    Turning it off removes the enable flag and the overlay config-pull
    wrote; an overlay someone has since edited stays. The ``TFCNET_CONFIG``
    entry is added to a default.yaml that lacks it, and removed with the
    flag."""
    cd = cd or config_dir()
    fcd = fcd or fixgw_config_dir()
    want = pending_tfcnet(cd)
    if want is None:
        return {"state": None, "changed": False}
    on = "off" not in want
    res = {"state": "pending", "changed": False, **_tfcnet_public(want)}
    ours = _ours_tfcnet(cd)
    over = fcd / _TFCNET_REL
    over_now = _read_text(over)
    if on:
        has = fixgw_has_tfcnet()
        if not has:
            return dict(res, skipped="this device's fix-gateway has no tfcnet plugin or config "
                                     "overlays (fix-gateway TFCNET2); update it, then pull "
                                     "again in maintenance mode" if has is False
                        else "could not ask this device's fix-gateway whether it has the "
                             "tfcnet plugin")
        busy = _stratux_traffic(fcd)
        if busy:
            _update_record(cd, "fixgw_tfcnet_pending", None)
            return dict(res, state=None, skipped=busy)
        if over_now is not None and not (ours and _ini_sha(over_now) == ours["sha256"]):
            return dict(res, skipped=f"{over} was not written by config-pull; move it aside "
                                     "to let the profile set internet traffic")
    path = fcd / _FIXGW_CUSTOM
    cur = _custom_doc(fcd)
    new = None
    if cur is not None:
        import yaml
        text, doc = cur
        if on:
            new = _text_set_child(text, "enabled", "TFCNET", "true", mark=_TFCNET_MARK)
            target = dict(doc, enabled=dict(doc.get("enabled") or {}, TFCNET=True)) \
                if isinstance(doc.get("enabled") or {}, dict) else None
        elif _tfcnet_on(doc):
            new = _text_drop_child(text, "enabled", "TFCNET")
            en = {k: v for k, v in doc["enabled"].items() if k != "TFCNET"}
            target = dict(doc, enabled=en) if en else {k: v for k, v in doc.items() if k != "enabled"}
        else:
            new, target = text, doc
        try:
            if new is not None and (yaml.safe_load(new) or {}) != target:
                new = None
        except Exception:
            new = None
    if new is None:
        return dict(res, skipped=f"could not edit {path} safely")
    main = fcd / _FIXGW_MAIN
    main_now = _read_text(main)
    main_new = main_now
    if main_now is not None and (on or _TFCNET_MARK in main_now):
        main_new = _tfcnet_include(main_now, on)
        if main_new is None:
            if on:
                return dict(res, skipped=f"{main} does not list TFCNET_CONFIG under "
                                         "connections, and config-pull could not add it safely")
            main_new = main_now                   # off: the flag alone keeps it from loading
    over_new = _tfcnet_overlay(want) if on else None
    changed = new != cur[0]
    if on and over_now != over_new:
        _write_tfcnet(over, over_new)
        changed = True
    elif not on and over_now is not None and ours and _ini_sha(over_now) == ours["sha256"]:
        over.unlink()
        changed = True
    if main_new != main_now:
        _durable_write(main, main_new)
        changed = True
    if new != cur[0]:
        _durable_write(path, new)
    _update_record(cd, "fixgw_tfcnet", {"sha256": _ini_sha(over_new)} if on else None)
    _update_record(cd, "fixgw_tfcnet_pending", None)
    res = dict(res, state="installed" if on else "removed", changed=changed)
    if on and main_new != main_now:
        res["include_added"] = True
    return res


def _clear_managed_includes(inc: dict, boot: str) -> None:
    """Drop any include keys a prior install (single OR multi) added, so the two
    shapes can switch cleanly and a shrinking screen set leaves no stale entries.
    Only removes OUR ``SCREENS_CONFIG`` (the managed list) -- never a user's."""
    if inc.get("SCREENS_CONFIG") == "screens/managed_list.yaml":
        del inc["SCREENS_CONFIG"]
    inc.pop("SCREEN_MANAGED", None)
    inc.pop(f"SCREEN_{boot}", None)
    for k in [k for k in inc if k.startswith("SCREEN_M_")]:
        del inc[k]


_SCREEN_MODULE = "pyefis.screens.screenbuilder"
# pyEfis's HMI action that runs eval() on its argument. Its action names are
# matched lowercased (hmi/actionclass.py), and a config names one as a dict
# key (a button's ``actions: [{evaluate: ...}]``) or a string (a binding's
# ``action: evaluate``, a menu button's action).
_EVAL_ACTION = "evaluate"


def _finds_evaluate(node, seen: set | None = None) -> bool:
    """True if ``evaluate`` appears anywhere in ``node`` as a mapping key or a
    string, ignoring case and surrounding space. ``seen`` stops a YAML alias
    cycle."""
    seen = set() if seen is None else seen
    if isinstance(node, str):
        return node.strip().lower() == _EVAL_ACTION
    if not isinstance(node, (dict, list)) or id(node) in seen:
        return False
    seen.add(id(node))
    if isinstance(node, dict):
        return any(_finds_evaluate(k, seen) or _finds_evaluate(v, seen)
                   for k, v in node.items())
    return any(_finds_evaluate(v, seen) for v in node)


def _include_paths(node, seen: set | None = None) -> list:
    """Every ``include`` value in ``node`` that is not a preference token
    (SERVINC1). pyEfis's cfg.from_yaml merges the named file in wherever an
    ``include`` key sits, a string or a list, at any depth or as a list item;
    a value with ``/`` or ``.`` is a file path, and config-pull writes served
    bytes into files (the instrument descriptions), so a path could pull a
    foreign ``module`` or ``evaluate`` into a screen past _code_in_config.
    The editor writes only tokens (``HMI_ENCODER_BUTTONS``), which resolve
    through the device's own preferences; _VVFR_DB_INCLUDE is the one path
    the installer adds itself, to a device stub no pull writes, so a screen
    already listing it passes. ``seen`` stops a YAML alias cycle."""
    seen = set() if seen is None else seen
    if not isinstance(node, (dict, list)) or id(node) in seen:
        return []
    seen.add(id(node))
    found = []
    if isinstance(node, dict):
        if "include" in node:
            inc = node["include"]
            for v in inc if isinstance(inc, list) else [inc]:
                if v != _VVFR_DB_INCLUDE and not (
                        isinstance(v, str) and v and "/" not in v and "." not in v):
                    found.append(v)
        children = node.values()
    else:
        children = node
    for v in children:
        found += _include_paths(v, seen)
    return found


def _code_in_config(doc: dict) -> str | None:
    """Why a served config is refused for carrying code, or None (SERVCODE1).

    A screen's ``module`` is imported by name in the display process, and
    the ``evaluate`` action is eval() there; the pull is not signed, so a
    panel written in the account could run code on the display. The editor
    only ever writes the screenbuilder module and never ``evaluate``. A
    screen with no ``module`` imports nothing (pyEfis fails on the missing
    key, and the pull rolls back), so it is left to that path -- unless an
    ``include`` could supply the module, which _include_paths refuses."""
    for name, screen in doc["screens"].items():
        if not isinstance(screen, dict) or "module" not in screen:
            continue
        module = screen["module"]
        if module != _SCREEN_MODULE:
            return (f"screen {name!r} names module {module!r}; only "
                    f"{_SCREEN_MODULE} is installed")
    if _finds_evaluate(doc):
        return "config uses the 'evaluate' action, which runs Python on the display"
    paths = _include_paths(doc)
    if paths:
        return (f"config includes {paths[0]!r}; a served config may include "
                "only preference tokens, not files")
    return None


def install_config(yaml_text: str, cd: Path | None = None,
                   fcd: Path | None = None, scope: str | None = None,
                   maintenance: bool = False, data_root: Path | None = None) -> dict:
    """Install a pulled native config ({main, screens}) as the managed panel.

    ``data_root`` is the updater's data root (data.yaml ``root:``); the pack
    paths injected into the panel are built under it (_prep_screen).

    ``maintenance`` (the aircraft is on the ground and a person said so)
    lets a served aircraft.ini and headset station count be installed;
    without it they are only staged. Returns a summary dict (always with
    ``boot_screen`` + ``screens``, ``glide`` from _apply_glide,
    ``fuel`` from _apply_fuel,
    ``intercom`` from _apply_intercom,
    ``xpdr`` from _apply_xpdr, ``tfcnet`` from _apply_tfcnet,
    ``aircraft_ini`` from _apply_aircraft_ini and ``variables`` from
    hand_back_variables). Raises
    ValueError if the config isn't native form (e.g. an old design blob), so the
    caller can tell the user to re-save, or if it carries code (a foreign
    screen module, the ``evaluate`` action, or an ``include`` of a file,
    _code_in_config); either way
    nothing on the device has been changed.
    """
    import yaml
    cd = cd or config_dir()
    fcd = fcd or fixgw_config_dir()
    doc = yaml.safe_load(yaml_text)
    if not isinstance(doc, dict) or not isinstance(doc.get("screens"), dict) or not doc["screens"]:
        raise ValueError("config is not native pyEfis form (no 'screens:' block) -- "
                         "re-save the panel in the editor")
    refused = _code_in_config(doc)
    if refused:                         # before the snapshot: nothing is touched
        raise ValueError(f"refused: {refused}")
    screens = doc["screens"]
    prefs = doc.get("preferences")
    default_name = (doc.get("main") or {}).get("defaultScreen")
    if default_name not in screens:
        default_name = next(iter(screens))
    boot = _device_default_screen(cd)
    legacy = legacy_overlay(cd, scope)  # which pyEfis: does virtual_vfr need dbpath?

    _snapshot(cd, fcd)                  # capture the working state for rollback
    main = doc.get("main")
    if len(screens) == 1:
        summary = _install_single(cd, screens[default_name], boot, prefs, legacy, main,
                                  data_root)
    else:
        summary = _install_multi(cd, screens, default_name, boot, prefs, legacy, main,
                                 data_root)
    summary["instruments"] = _apply_descriptions(cd, doc.get("instrument_descriptions"))
    summary["profile"] = _apply_profile(cd, doc.get("profile"))
    summary["databindings"] = _apply_databindings(cd, doc.get("databindings"))
    summary["fixgw"] = _apply_fixgw(cd, fcd, doc.get("fixgw"))
    summary["glide"] = _apply_glide(cd, fcd, doc.get("fixgw"))
    summary["vs_limits"] = _apply_vs_limits(cd, fcd, doc.get("fixgw"))
    summary["fuel"] = _apply_fuel(cd, fcd, doc.get("fixgw"))
    # Before aircraft.ini: its dry run builds fix-gateway's database on the
    # preferences' ``variables:``, and h decides which station keys exist.
    summary["intercom"] = _apply_intercom(cd, fcd, doc.get("fixgw"), maintenance)
    summary["xpdr"] = _apply_xpdr(cd, fcd, doc.get("fixgw"), maintenance)
    summary["tfcnet"] = _apply_tfcnet(cd, fcd, doc.get("fixgw"), maintenance)
    summary["aircraft_ini"] = _apply_aircraft_ini(cd, fcd, doc.get("fixgw"), maintenance)
    # After it: an install that already handed variables.yaml back leaves nothing.
    summary["variables"] = (hand_back_variables(fcd) if maintenance and fcd is not None
                            else {"changed": False})
    summary["config_dir"] = str(cd)
    summary["legacy_overlay"] = legacy
    return summary


def _install_single(cd: Path, screen_def: dict, boot: str, prefs=None,
                    legacy: str = LEGACY_NONE, main=None,
                    data_root: Path | None = None) -> dict:
    """Original proven path: one managed screen named after the device's
    defaultScreen, activated by overriding only that screen's include while
    KEEPING the device's stock screen list."""
    import yaml
    screen_def = _prep_screen(screen_def, legacy, data_root)
    _atomic_write(cd / "screens" / "managed.yaml",
                  yaml.safe_dump({boot: screen_def}, sort_keys=False))
    custom = _load_custom(cd)
    inc = custom.setdefault("includes", {})
    _clear_managed_includes(inc, boot)
    inc[f"SCREEN_{boot}"] = "screens/managed.yaml"
    _ensure_boot_loaded(cd, inc, boot)   # boot may be a non-stock name
    units, nearest, aircraft = _apply_preferences(cd, custom, prefs)
    roles = _apply_main(cd, custom, main)
    _write_custom(cd, custom)
    return {"mode": "single", "boot_screen": boot, "screens": 1,
            "screen_names": [boot], "units": units, "nearest": nearest,
            "aircraft": aircraft, "main": roles}


_STOCK_SCREEN_LIST = "screens/default_list.yaml"
# Fallback stock screen list if the device's can't be read (the shipped default).
_STOCK_FALLBACK_TOKENS = [
    "SCREEN_DATA_STATUS", "SCREEN_PFD", "SCREEN_PFD_AI_ONLY",
    "SCREEN_RADIO", "SCREEN_EMS", "SCREEN_EMS2",
]


def _stock_screen_tokens(cd: Path) -> list[str]:
    """The device's STOCK screen-list tokens (from the BASE ``preferences.yaml``
    ``SCREENS_CONFIG``, not any custom override). Multi-screen keeps this full
    list loaded so the eglfs SVS-GL compositor doesn't segfault on a short list,
    and so every stock screen stays intact (no broken nav references)."""
    import yaml
    rel = _STOCK_SCREEN_LIST
    try:
        prefs = yaml.safe_load((cd / "preferences.yaml").read_text("utf-8")) or {}
        rel = (prefs.get("includes") or {}).get("SCREENS_CONFIG", rel)
    except Exception:
        pass
    try:
        lst = yaml.safe_load((cd / rel).read_text("utf-8")) or {}
        toks = [t for t in (lst.get("include") or []) if isinstance(t, str)]
        if toks:
            return toks
    except Exception:
        pass
    return list(_STOCK_FALLBACK_TOKENS)


def _ensure_boot_loaded(cd: Path, inc: dict, boot: str) -> None:
    """Guarantee ``SCREEN_<boot>`` is in the loaded ``SCREENS_CONFIG`` list.

    Both install paths repurpose the device's ``defaultScreen`` slot -- which is
    normally a STOCK screen already in the list. But if a prior managed config (or
    bench testing) left the device booting into a NON-stock screen name, the
    repurposed ``SCREEN_<boot>`` maps a file yet is never instantiated, and
    ``gui.showScreen`` raises ``KeyError: Screen <boot> Not Found`` on the
    DataStatus continue -> crash-loop. Weave the boot token into the list so the
    screen always loads."""
    import yaml
    boot_token = f"SCREEN_{boot}"
    stock = _stock_screen_tokens(cd)
    if boot_token in stock:
        return
    merged = list(stock) + [boot_token]
    _atomic_write(cd / "screens" / "managed_list.yaml",
                  yaml.safe_dump({"include": merged}, sort_keys=False))
    inc["SCREENS_CONFIG"] = "screens/managed_list.yaml"


def _install_multi(cd: Path, screens: dict, default_name: str, boot: str,
                   prefs=None, legacy: str = LEGACY_NONE, main=None,
                   data_root: Path | None = None) -> dict:
    """Multi-screen path (#72). The hard constraint: a SHORT screen list + the
    SVS GL widget segfaults the eglfs ``QOpenGLCompositor`` (a real eglfs bug that
    correlates with screen count, independent of pyEfis #274). So we KEEP the full
    stock screen list loaded -- it's GL-safe and proven -- and weave the editor's
    screens into it:

      * the DEFAULT editor screen takes the device's ``defaultScreen`` *name* by
        overriding ``SCREEN_<defaultScreen>`` (so boot needs no ``main/`` edit;
        that slot is the device's boot choice, not a nav-button target, so
        repurposing it breaks nothing);
      * each ADDITIONAL editor screen is APPENDED as a new ``SCREEN_M_<name>``
        token onto a copy of the stock list (``managed_list.yaml``), leaving every
        stock screen intact. The list only ever GROWS, so it stays GL-safe.

    Screens are keyed by their file's top-level name (gui.initialize), so the
    editor's own names are preserved for ``show screen`` navigation. Switching is
    an EXPLICIT ``show screen: <next editor screen>`` on each injected button, so
    it cycles only the editor's screens and never lands on the stock ballast."""
    import yaml
    ordered = [default_name] + [n for n in screens if n != default_name]
    used: set[str] = set()
    on_names: list[str] = []
    for n in ordered:
        on_name = boot if n == default_name else _sanitize(n)
        while on_name in used:          # keep on-device screen names unique
            on_name += "_2"
        used.add(on_name)
        on_names.append(on_name)

    custom = _load_custom(cd)
    inc = custom.setdefault("includes", {})
    _clear_managed_includes(inc, boot)

    stock_tokens = _stock_screen_tokens(cd)
    extra_tokens: list[str] = []
    for i, n in enumerate(ordered):
        on_name = on_names[i]
        # switch button -> the NEXT editor screen (wraps); explicit jump.
        nxt = on_names[(i + 1) % len(on_names)]
        suffix = _TS_BUTTON_MAX - (i % _TS_BUTTON_MAX)
        btn_cfg = f"buttons/managed-next-{on_name}.yaml"
        _atomic_write(cd / btn_cfg, _switch_button_cfg(suffix, nxt))

        sdef = _prep_screen(screens[n], legacy, data_root)
        sdef["instruments"] = list(sdef.get("instruments") or []) + [_switch_button(btn_cfg)]
        fname = f"managed_{on_name}.yaml"
        _atomic_write(cd / "screens" / fname,
                      yaml.safe_dump({on_name: sdef}, sort_keys=False))

        if i == 0:
            # repurpose the device's default screen slot (keeps the stock list)
            inc[f"SCREEN_{boot}"] = f"screens/{fname}"
        else:
            token = f"SCREEN_M_{on_name}"
            inc[token] = f"screens/{fname}"
            extra_tokens.append(token)

    boot_token = f"SCREEN_{boot}"
    need_boot = boot_token not in stock_tokens   # boot slot may be a non-stock name
    if extra_tokens or need_boot:
        # extend (never shrink) the stock list with the boot slot (if non-stock)
        # + the additional editor screens
        merged = list(stock_tokens)
        if need_boot:
            merged.append(boot_token)
        merged += [t for t in extra_tokens if t not in merged]
        _atomic_write(cd / "screens" / "managed_list.yaml",
                      yaml.safe_dump({"include": merged}, sort_keys=False))
        inc["SCREENS_CONFIG"] = "screens/managed_list.yaml"
    # (boot is stock + no additional screens -> keep the stock SCREENS_CONFIG)

    units, nearest, aircraft = _apply_preferences(cd, custom, prefs)
    roles = _apply_main(cd, custom, main)
    _write_custom(cd, custom)
    return {"mode": "multi", "boot_screen": boot, "screens": len(screens),
            "screen_names": on_names, "units": units, "nearest": nearest,
            "aircraft": aircraft, "main": roles}


# The systemd unit that runs pyEfis. The Raspberry Pi image runs it as a
# `systemctl --user` service; an x86 appliance (the Beelink) or a hand-rolled
# install may run it as a *system* service. Guessing the scope wrong used to
# look like a panel crash -- the `--user` restart failed, restart_and_verify
# returned False, and config-pull rolled back a perfectly good panel (#23). We
# detect the scope that actually has a loaded pyefis unit, overridable via
# `pyefis_unit_scope` in data.yaml.
_UNIT = "pyefis"

# restart_and_verify outcomes -- a tri-state so the caller can tell a broken
# restart *mechanism* (do not roll back) from a *crashed* panel (roll back).
RESTART_OK = "ok"
RESTART_CRASHED = "crashed"
RESTART_FAILED = "restart-failed"


def _systemctl_base(scope: str) -> tuple[list[str], dict]:
    """The ``systemctl`` argv prefix + environment for ``scope`` ('user' or
    'system'). A headless/boot user-scope invocation needs ``XDG_RUNTIME_DIR``
    to reach the per-user bus; a system-scope one does not (and must not assume
    a uid exists -- ``os.getuid`` is POSIX-only)."""
    env = dict(os.environ)
    if scope == "user":
        if hasattr(os, "getuid"):
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        return (["systemctl", "--user"], env)
    return (["systemctl"], env)


def _unit_loaded(scope: str, unit: str = _UNIT) -> bool:
    """True if ``unit`` (default pyefis) is loaded in ``scope`` (LoadState is
    'loaded', not 'not-found'/'masked'/empty). Never raises -- a missing
    systemctl or unreachable bus reads as 'not loaded here'."""
    base, env = _systemctl_base(scope)
    try:
        out = subprocess.run(base + ["show", unit, "-p", "LoadState", "--value"],
                             env=env, capture_output=True, text=True, timeout=10)
    except Exception:
        return False
    return out.stdout.strip() == "loaded"


def _detect_scope() -> str:
    """The systemctl scope that actually manages pyEfis. Prefer 'user' (the Pi
    default); fall back to 'user' if neither scope answers so behaviour on a
    normal Pi is unchanged when systemd probing is unavailable."""
    for scope in ("user", "system"):
        if _unit_loaded(scope):
            return scope
    return "user"


def _resolve_scope(override: str | None = None) -> str:
    """Honour an explicit ``pyefis_unit_scope`` from data.yaml; otherwise detect."""
    if override in ("user", "system"):
        return override
    return _detect_scope()


def restart_pyefis(timeout: int = 120, scope: str | None = None) -> bool:
    """Restart the pyEfis service in the managing systemd scope. Returns True
    iff the restart *command* ran successfully (exit 0) -- NOT whether pyEfis
    then stayed up (that is restart_and_verify's job). A False here means the
    restart *mechanism* failed (wrong scope, no bus, systemctl missing), which
    the caller must NOT treat as a crashed panel (#23).

    The timeout exceeds systemd's stop timeout: an SVS/GL pyEfis can hang on
    SIGTERM for up to its TimeoutStopSec (~90s) before systemd SIGKILLs it, so a
    restart that has to stop a running GL panel can legitimately take that long.
    A too-short timeout would raise and look like a failed restart (a spurious
    rollback)."""
    base, env = _systemctl_base(_resolve_scope(scope))
    try:
        subprocess.run(base + ["restart", _UNIT],
                       check=True, env=env, timeout=timeout,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


# fix-gateway's unit: `fixgw` on the Pi image (a venv build), `fixgateway` as
# fix-gateway's own extras/fixgateway.service names it.
_FIXGW_UNITS = ("fixgw", "fixgateway")


def _fixgw_unit() -> tuple[str, str] | None:
    """``(unit, scope)`` of the loaded fix-gateway service, or None."""
    for unit in _FIXGW_UNITS:
        for scope in ("user", "system"):
            if _unit_loaded(scope, unit):
                return unit, scope
    return None


def restart_fixgw(timeout: int = 60) -> bool | None:
    """Restart fix-gateway so it re-reads its config. True on a successful
    restart command, False if it failed, None if no fix-gateway unit is
    loaded in either scope (nothing to restart here). Never raises.

    The caller restarts fix-gateway only in maintenance mode."""
    found = _fixgw_unit()
    if found is None:
        return None
    base, env = _systemctl_base(found[1])
    try:
        subprocess.run(base + ["restart", found[0]], check=True, env=env,
                       timeout=timeout, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def restart_fixgw_and_verify(wait_s: int = 10) -> str | None:
    """Restart fix-gateway and say whether it stayed up: RESTART_OK,
    RESTART_CRASHED (it exited and systemd respawned it, or it is not
    active -- an init file it refuses does exactly this), RESTART_FAILED (the
    restart command failed), or None (no fix-gateway service here)."""
    ok = restart_fixgw()
    if ok is not True:
        return None if ok is None else RESTART_FAILED
    unit, scope = _fixgw_unit() or (_FIXGW_UNITS[0], "user")
    p0 = _systemctl_show("MainPID", scope, unit)
    time.sleep(wait_s)
    p1 = _systemctl_show("MainPID", scope, unit)
    if p0 and p0 != "0" and p0 == p1 and _systemctl_show("ActiveState", scope, unit) == "active":
        return RESTART_OK
    return RESTART_CRASHED


def _systemctl_show(prop: str, scope: str, unit: str = _UNIT) -> str:
    base, env = _systemctl_base(scope)
    try:
        out = subprocess.run(base + ["show", unit, "-p", prop, "--value"],
                             env=env, capture_output=True, text=True, timeout=10)
        return out.stdout.strip()
    except Exception:
        return ""


def _status_log(scope: str, pid: str = "") -> str:
    """Recent service log lines (via ``systemctl status`` -- the user journal
    isn't always reachable through ``journalctl`` here, but the manager surfaces
    the tail). Scoped to ``pid`` when given (lines are ``python[PID]: ...``)."""
    base, env = _systemctl_base(scope)
    try:
        out = subprocess.run(
            base + ["status", _UNIT, "-n", "300", "--no-pager"],
            env=env, capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return ""
    if pid:
        return "\n".join(l for l in out.splitlines() if f"[{pid}]" in l)
    return out


def restart_and_verify(wait_s: int = 16, scope: str | None = None) -> str:
    """Restart pyEfis and classify the outcome as one of:

    * ``RESTART_OK`` -- restarted and the GUI is up (stable active PID, no
      traceback in the log).
    * ``RESTART_CRASHED`` -- the restart command ran, but the new config makes
      pyEfis exit or throw on load; the caller should roll the panel back.
    * ``RESTART_FAILED`` -- the restart *command* itself could not run (the
      pyEfis service is in a systemd scope we can't reach, no bus, or systemctl
      is missing). The panel installed fine; the caller must NOT roll back on
      this -- a broken restart mechanism is not a broken panel (#23).

    pyEfis is Type=simple + Restart=always, so a config that makes it *exit* on
    load shows up as a CHANGED Main PID (systemd respawns it). But a screen-build
    exception does NOT exit the process -- a non-daemon FIX thread keeps it alive
    with a stable PID while the GUI never shows. So PID stability alone is a false
    positive; we also reject a ``Traceback`` logged by the current PID. Returns
    ``RESTART_OK`` only if the PID is stable, active, AND its log is
    traceback-free."""
    scope = _resolve_scope(scope)
    if not restart_pyefis(scope=scope):
        return RESTART_FAILED
    p0 = _systemctl_show("MainPID", scope)
    time.sleep(wait_s)
    p1 = _systemctl_show("MainPID", scope)
    if not (p0 and p0 != "0" and p0 == p1 and _systemctl_show("ActiveState", scope) == "active"):
        return RESTART_CRASHED
    # A *segfault* kills the process, so a stable PID already rules it out; a
    # *screen-build exception* does not (a non-daemon FIX thread lingers), so also
    # reject any of these crash signatures logged by the current PID.
    log = _status_log(scope, p1)
    if any(sig in log for sig in (
        "Traceback (most recent call last)",
        "Fatal Python error",
        "Segmentation fault",
        "Unable to load module",
    )):
        return RESTART_CRASHED
    return RESTART_OK


def rollback(cd: Path | None = None) -> str:
    """Revert to the last working config after a failed swap: restore every file
    captured in the pre-install ``.panel_backup/`` snapshot (the override + all
    managed screen/button files, instrument descriptions, the profile
    document and the panel bindings), and remove a description, profile
    document or panel bindings file the failed install added. Falls back to the pristine (stock) override if
    there's no snapshot. The caller restarts pyEfis afterwards."""
    cd = cd or config_dir()
    manifest = cd / _BACKUP_DIR / "manifest.txt"
    if manifest.exists():
        rels = [r.strip() for r in manifest.read_text("utf-8").splitlines() if r.strip()]
        # pyEfis loads every file in instruments/, so a description the failed
        # install added goes too, not only the ones it changed.
        for rel in _managed_descriptions(cd):
            if rel not in rels:
                (cd / rel).unlink(missing_ok=True)
        # And a profile document or panel bindings the failed install created.
        if _PROFILE_REL not in rels:
            (cd / _PROFILE_REL).unlink(missing_ok=True)
        if _BINDINGS_MANAGED not in rels:
            (cd / _BINDINGS_MANAGED).unlink(missing_ok=True)
        restored_any = False
        for rel in rels:
            src = cd / _BACKUP_DIR / rel
            if src.exists():
                _copy_text(src, cd / rel)
                restored_any = True
        if restored_any:
            # A preferences record the failed install created (none before it)
            # would claim unit groups the restored override no longer has.
            if _PREFS_RECORD not in rels:
                (cd / _PREFS_RECORD).unlink(missing_ok=True)
            return "previous panel"
    prepanel = cd / "preferences.yaml.custom.prepanel"
    if prepanel.exists():
        _atomic_write(cd / "preferences.yaml.custom", prepanel.read_text("utf-8"))
        return "stock config"
    return "nothing to restore"


def rollback_fixgw(cd: Path | None = None, fcd: Path | None = None) -> bool:
    """Put the fix-gateway files config-pull writes back as the pre-install
    snapshot holds them (removing one the failed install created):
    default.yaml first, so it never lists an aircraft.ini that is then
    removed, then aircraft.ini, then variables.yaml, so the tank and
    cylinder counts only drop once no file names the higher slots, then
    connections/xplane.yaml, then connections/tfcnet.yaml.custom and
    connections/fuel.yaml.custom, then preferences.yaml.custom.
    Returns True if any file changed, so the caller knows to restart
    fix-gateway."""
    cd = cd or config_dir()
    fcd = fcd or fixgw_config_dir()
    bk = cd / _BACKUP_DIR
    changed = False
    for rel, saved_rel, write in ((_FIXGW_MAIN, _MAIN_BACKUP, _durable_write),
                                  (_INI_REL, _INI_BACKUP, _durable_write),
                                  (_VARS_REL, _VARS_BACKUP, _durable_write),
                                  (_XPLANE_REL, _XPLANE_BACKUP, _durable_write),
                                  (_TFCNET_REL, _TFCNET_BACKUP, _write_tfcnet),
                                  (_FUEL_REL, _FUEL_BACKUP, _durable_write),
                                  (_FIXGW_CUSTOM, _FIXGW_BACKUP, _atomic_write)):
        path = fcd / rel
        saved = bk / saved_rel
        if saved.exists():
            text = saved.read_text("utf-8")
            if not path.exists() or path.read_text("utf-8") != text:
                write(path, text)
                if rel in (_VARS_REL, _XPLANE_REL):   # and its edited mark with it
                    st = saved.stat()
                    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
                changed = True
        elif (bk / (saved_rel + ".absent")).exists() and path.exists() \
                and rel not in (_FIXGW_MAIN, _VARS_REL, _XPLANE_REL):   # config-pull never creates these
            path.unlink()
            changed = True
    return changed
