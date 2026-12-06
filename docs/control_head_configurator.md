<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# The Tessera control head in the configurator (design brief)

Status: **DECIDED** (Bill, 2026-12-04, on AER-7224, cards f40a2d8d and
36941338). D2-D8 were accepted as recommended. D1 changed to up to two heads
per device (section 5). D9 changed: no rail tap moves pyEfis's knob, on
either head, and focus changes only on an explicit focus key (section 5.3).
Bill also asked for a new item: the gear toggles the menu (section 10). Written 2026-12-03 as TESS8 (makerplane-data#280, board AER-7224). No
code. The code items in section 12 are drafts, each still waiting on its own
promotion.

The backlog row named `makerplane/briefs/control_head_configurator.md` as the
home. That directory is in maos-workspace, outside this repo's write
boundary, and the work it plans lands here, so the brief lives in `docs/` beside
[knob_encoder_configurator.md](knob_encoder_configurator.md) and
[fuel_provider_model.md](fuel_provider_model.md).

Direction (Bill, 2026-11-26): end users build the head they want, within
restrictions. The rail choices are modules, and a module such as Autopilot
comes with the buttons we specify.

Ground truth was read on these heads, 2026-12-03:
fix-gateway `dev` `71a2153`, pyEfis `dev` `69ffd95`, makerplane-data `dev`
`301da7f`. The two-head and gear-toggle sections were read again on
2026-12-04: fix-gateway `dev` `c0e1970`, pyEfis `dev` `96d2df1`.

## 1. What exists today

The head works. Nothing about it is configurable from the configurator.

| Piece | Where | What it does |
|---|---|---|
| The plugin | fix-gateway `src/fixgw/plugins/tessera/` | Drives a GUITION JC1060P470C (7 in, 1024x600, ESP32-P4) on the open Tessera firmware over USB serial. Pages of keys show FIX values; a press writes FIX keys (TESS1-TESS7). |
| The page list | fix-gateway `config/connections/tessera.yaml` `pages:` | Up to 7 pages in rail order, each `{file, icon}`. The first page is the rail's grid button and the swipe-right target, and takes no icon (TESS3). |
| A page | fix-gateway `config/tessera/*.yaml`, loaded by `page.py` `Page` | `name`, optional `focus` (a bool key pulsed when the rail opens the page; D9 removes it, section 5.3), and up to 18 `keys`, each `id` 1-18 (6 across, 3 down), `label`, `show`/`text`/`icon`, `format`, `enum`, `press`, `color`, `confirm`, or `mode`. |
| Shipped pages | `page.yaml` (SPIKE), `map.yaml` (MAP), `autopilot.yaml` (AUTOPILOT), `flightplan.yaml` (FPL) | Every page puts the system-menu gear on key 18 (MENU1b; Bill kept it there, card c8079936). |
| Delivery | makerplane-data `src/device_prefs.ts`, `pyefis_data/config_pull.py` | The served config already carries a `fixgw:` block (ownship address, `aircraft_ini`). Anything fix-gateway reads is installed only in maintenance mode (`config-pull --maintenance`), dry-run through fix-gateway's own loader first, and rolled back if fix-gateway does not stay up (ACINI1). |
| The glass twin | pyEfis `instruments/autopilot/__init__.py`, `autopilot_panel` | The same AFC requests (`APCMD`, `APCMDSEQ`) and the same lamp table as the head's autopilot page. Its `buttons` option lists the keys shown; YD is dropped for an airplane with no yaw damper. |

How the head reaches pyEfis matters for everything below. Except for the
autopilot mode keys, **no shipped key writes a pilot value**. Each press pulses
a pyEfis touchscreen button key, `TSBTN<node><n>`, and pyEfis's stock data
bindings (`config/databindings/default.yaml`, DSP2) run that button's command on
any screen. So the head asks pyEfis to do what a touch on the glass would, and
pyEfis stays the one writer of `HEADBUG`, `BARO` and the rest.

## 2. The module catalogue

A rail slot holds one module. The catalogue is ours; a builder picks from it
and orders it.

| Module | Rail | Keys | Built | Recommendation |
|---|---|---|---|---|
| **Keys** (the free page) | first slot (grid icon, swipe right) | the builder's, within section 4 | page model yes, editor no | **Editable.** The one page a builder lays out. |
| **Map** | any later slot | MAP RANGE, RANGE -/+, DECLUTTER | TESS3, DCLTR2 | **Locked.** Include or leave out. |
| **Autopilot** | any later slot | HDG/ALT/VS/IAS SEL, AP, FD, HDG, ALT, VS, IAS, YD, LVL, NAV, APR | TESS5 | **Locked layout; the key set follows the aircraft** (section 8). |
| **Flight Plan** | any later slot | six launchers (FPL, D->, PROC, CATALOG, ADD WPT, MENU) | TESS7 | **Locked.** |
| **Radios** | any later slot | COM active/standby, flip-flop | not yet (TESS6 needs a standby-set key) | **Locked when it exists.** Greyed in the palette until then. |
| **Audio** | any later slot | mode ISO / CREW / ALL, SEAT (station 1 to `h`), AUDIO PATH, and two views: LISTEN (MIC 1, MIC 2, COM 1, COM 2, RADIOS, ICS, NAV 1, NAV 2, ADF, MKR, ALERTS) and LEVELS (volume, alert level and squelch with - and +) | AUD2 (fix-gateway#393, AER-7458) | **Locked.** Shown only when the profile's intercom section loads the audio plugin (AUD3; AUD0 brief 6.2). Writes only `AUDCMD`. |
| **Settings** | not a rail slot | the gear on key 18 of every page | MENU1b | **Locked on every page, the free one included.** |

"Locked" means the module's page file is ours, shipped with fix-gateway, and the
configurator writes only whether it is on the rail and where. A builder who wants
a different map page puts its keys on the free page.

Why lock the AP page in particular: its keys are a safety surface with rules a
builder cannot see from the editor. No key sends `DISC` (AFC brief 5.7), LVL is
one press with no hold and no focus, a key lights only from reported state, and
stale data greys every key. The plugin already refuses `mode: DISC`. Letting a
builder rearrange mode keys would also break the one-to-one placement with the
glass panel that makes the head readable without looking twice.

The Audio module (added 2026-12-06, AER-7468) is locked because its page,
`tessera/audio.yaml` (rail icon `lc:e0f1`, Lucide headphones), writes a command
channel, `AUDCMD`, which D3 keeps off the free page, as Autopilot's `APCMD` is.
On two heads, both control the whole aircraft (Bill's ruling 4 on AUD2); the
seat and the view are each head's own choice and are never written, so the
module needs no per-head setting. Its page brings fields the validator twin
(code item 1) will meet: `views`, `stations`, `health`, the key fields `view`,
`station`, `only`, `fixed` and `caution`, and the press forms `{command, verb,
from[, value]}`, `{command, turn_on, turn_off, from[, value]}` and `{view}`
(fix-gateway `doc/plugins/tessera.md` on the AER-7458 branch). The free page
still may not use them (D3). The shipped page list, with the audio page, is
seven pages and fills the rail exactly; the rule below is unchanged.

Rail rules the editor enforces: at most 7 slots (firmware `DECK_RAIL_MAX`), each
module at most once, the free page always first (decision D2), page names unique
and at most 31 bytes, and the rail icons are ours per module (a Lucide
codepoint from the firmware's own pack; anything else draws as the grid).

## 3. Rules the editor enforces

Two kinds. **Hard** rules are what the plugin or firmware would refuse, so the
editor refuses them first and the device never sees them. **Guard** rules are
our human-factors rules (CAP-1107, CAP-1108): the editor enforces them on the
free page, and the locked modules meet them by construction or are named below
where they do not.

### 3.1 Hard rules (mirroring `page.py` and the firmware)

| Rule | Limit | Source |
|---|---|---|
| Keys per page | 18, ids 1-18 once each | `protocol.MAX_KEYS`, `deck_model.h DECK_MAX_BUTTONS` |
| Label | 1-24 characters | `LABEL_MAX` |
| Centre text | 7 characters after `format` | `GAUGE_TEXT_MAX` |
| Page name | 1-31 bytes, unique | `CONTEXT_TEXT_MAX` |
| `show` xor `text`; `icon` excludes both; `enum` needs `show` | | `page.py` `Key` |
| Icon names | the 20 the firmware draws (`settings`, `ok`, ...) | `page.py` `ICONS` |
| `press` | `{pulse: KEY}` on a bool key, or `{set: KEY, value: V}` | `page.py` `_press` |
| Every named key exists in the device's database | | plugin start check |
| Page layout | 8,192 bytes | `LAYOUT_MAX`, `TOO_BIG 8192` |

The 8 KB limit does not bind in practice. An 18-key page at every field limit
is a 1,678-byte layout (fix-gateway `doc/plugins/tessera.md`, "What a full page
costs", pinned by `test_full_page_size_and_wire_time`). The editor checks it
anyway, computed by the plugin's own `protocol.layout_payload`, so a future
field cannot slip past it.

These rules must not be a hand port that drifts. The editor's validator is a
twin of `page.py`, tested against fixtures generated by running the real
`Page` loader over a set of good and bad pages (the oracle pattern the map
range-ring twin used). And the device dry-runs the delivered pages through the
plugin's own loader before it installs them (section 6), so the twin is a
convenience for the builder, never the gate.

### 3.2 Touch target size (CAP-1107)

CAP-1107's evidence: 5 mm targets erred 47%, under 10 mm "dramatically
elevated", 20 mm about 3% under transition-phase vibration on a fixed display.

The firmware draws a fixed 6 x 3 grid whatever the page holds, so **the 20 mm
rule does not cap keys per page on this head**: a page with 4 keys has the same
tile size as a page with 18. Measured on the firmware's own render
(`rail_map.png`, 1024x600):

| Target | Pixels | mm, assuming a 154.2 x 85.9 mm active area | Meets 20 mm |
|---|---|---|---|
| Key tile | 138 x 160, pitch 150 x 172 | 20.8 x 22.9 | yes, by 0.8 mm |
| Gap between tiles | 12 | 1.8 | (not a target) |
| Rail button | about 54 x 54 | about 8 x 8 | **no** |

The millimetres rest on an assumption: 154.2 x 85.9 mm is the usual active
area of a 7 in 1024x600 panel, not a figure read from this board's datasheet.
With 0.8 mm of margin it has to be measured (section 13).

So what the editor can enforce is narrower than the backlog row expected:

- **Nothing about count.** The free page may use all 17 non-gear keys.
- **Adjacency, as a guard.** With a 1.8 mm gap, a miss lands on the
  neighbour. The editor warns when two adjacent keys write opposite or
  conflicting things (BARO - beside BARO +, HDG - beside HDG +), and suggests a
  blank tile or `confirm` (the panel's 600 ms hold). Whether that is a warning or
  a refusal is decision D4.
- **The rail fails the rule, and the editor cannot fix it.** The rail is the
  firmware's (`ui.cpp build_rail`). The mitigations inside our reach: fewer rail
  slots (the editor shows the rail size against the rule), and the swipe right
  that opens the first page. A larger rail is a change to the Tessera firmware,
  which goes through Bill.

### 3.3 Legibility (CAP-1108)

Also measured on the firmware's render: a label's capitals are about 12 px tall
(about 1.7 mm), the centre value about 18 px (about 2.6 mm). Fonts are the
firmware's; the editor cannot size them.

| Text | Height | At 500 mm | At 650 mm |
|---|---|---|---|
| Label | 1.7 mm | 11.7 arcmin | 9.0 arcmin |
| Centre value | 2.6 mm | 17.9 arcmin | 13.8 arcmin |

Human-factors guidance commonly puts minimum character height near 16 arcmin
(a figure recalled from FAA HF-STD-001, not yet checked against that
document's text, so it is not yet a rule). On that figure the labels are small at
any armrest distance, and the values pass only when the head is close. That
argues for the console mount (section 9), and for putting the key's meaning in
the centre text, not only in the label.

What the editor can enforce:

- **Label fit.** 24 characters is the protocol limit, but the tile shows about
  12 at the firmware's font ("UNAVAILABLE", 11, fits; the measure is the
  renderer, section 7). The editor flags a label the renderer would clip.
- **Colour.** The free page's `color` comes from a fixed palette, each with its
  contrast against the tile (`#0D1316`) checked. Measured: white 18.7:1, amber
  `#FFB000` 10.2:1, green `#00FF00` 13.6:1, cyan 14.9:1, red `#FF3030` 5.1:1,
  LVL blue `#4D8DFF` 5.9:1. Amber and red mean stale and bad on this head, so the
  palette leaves them out of a key's resting colour.
- **Not enforceable here:** dimming. CAP-1108's "legends readable at zero
  backlight" is a keycap rule; an LCD has no legend without its backlight. The
  LCD equivalent is that the head's brightness follows the panel's dimmer. The
  plugin lists brightness and dimming as out of scope today, so that is a code
  item for AVIONICS (section 12), not an editor rule.

## 4. Which FIX keys a free page may write

ARCHG3 (Bill, 2026-11-26) narrowed one-key-one-writer by class: (a) a sensed
value has one writer; (b) the 7 pilot-setting keys may have the panel plus
external writers, each under the echo rule; (c) a command channel is
seq-arbitrated. fix-gateway's register already lists `tessera` as a writer of
`APCMD` and `APCMDSEQ` (class c, Elon's grant).

The check that enforces this, `tools/check_key_writers.py`, scans the pages
**in fix-gateway's repo** (`config/tessera/`). A page the configurator writes
lives on the device and never passes through that scan. So for user pages, the
allowlist has to be enforced at runtime by the plugin, and mirrored in the
editor.

Recommendation (decision D3):

| A free-page key may | Why |
|---|---|
| `show` any key in the device's database | Reading changes nothing. |
| `press: {pulse: TSBTN<node><n>}` for a catalogued pyEfis button | The stock-bound buttons (baro, trim, dimmer, heading bug, CDI source, the focus buttons, map range and declutter, the flight plan launchers): pyEfis runs the command and stays the writer. |
| `press: {pulse: SYSMENU}` | Only on key 18, which is locked anyway. |

| A free-page key may not | Why |
|---|---|
| `press: {set: ...}` on anything | A `set` makes the head a direct writer. On a setting key (class b) the head would be an external writer with no echo rule, which ARCHG3b's check fails; on a sensed key (class a) it is wrong outright. |
| write `APCMD`/`APCMDSEQ`, `FPLCMD`, `AUDCMD` or any command key | Command keys belong to the locked modules, whose sequencing is reviewed. |
| `mode:` keys | They belong to the locked Autopilot module. |

The catalogue of pulse targets is data, not a list typed into the editor: each
entry is a pyEfis button file with a stock binding, its `TSBTN` suffix, and a
short name ("Baro +", "Map range focus"). The `{node}` in the key is the nodeID
of the display the head drives, which the configurator already assigns per
device (DSP1). The shipped pages hard-code node 1 (`TSBTN132`), so on a
two-display project today the head can only drive node 1.

## 5. What the configurator stores, and two heads on one device

### 5.1 The stored shape

Per device that runs fix-gateway: a list of **at most two** heads (D1, Bill,
2026-12-04). One head is the default; a device with no head has an empty
list. The editor refuses a third, and config-pull's dry run refuses one too,
so a hand-edited config cannot slip a third past the editor.

```yaml
control_heads:              # 0, 1 or 2 entries
  - role: pilot             # pilot | copilot; a label. The first entry is head 1
    port: /dev/serial/by-id/usb-Espressif_..._A1B2C3-if00   # unique per head
    mounting: console       # console | panel (section 9)
    drives_node: 1          # the display whose TSBTN keys it pulses
    rail: [keys, map, autopilot, fpl]   # module ids; the first is always keys
    keys_page:
      name: KEYS
      keys:
        - {id: 1, label: BARO, show: BARO, format: "{:.2f}", press: baro-focus}
        - {id: 2, label: BARO, text: "-", press: baro-down}
  - role: copilot
    port: /dev/serial/by-id/usb-Espressif_..._D4E5F6-if00
    mounting: console
    drives_node: 1
    rail: [keys, map, fpl]
    keys_page: {...}        # its own page (D8)
```

Catalogue names, not raw `TSBTN` keys: the node is resolved when the config is
served, so moving a head to another display is one field.

**Ports are by-id paths, and they must differ.** Two identical boards on one
hub enumerate as `ttyACM0` and `ttyACM1` in whatever order USB finds them, so
a `ttyACM` path can swap the pilot's and co-pilot's pages after a reboot. The
`/dev/serial/by-id/` name carries the board's USB serial number and does not
swap. The editor asks for the by-id path, refuses two heads on one port, and
warns on a bare `ttyACM` path. Each board is identified on the bench once, by
unplugging one and watching which by-id name goes. Power: TESS2P measured one
board within the Pi's USB budget only with the 5 A supply. Two boards on one
hub need a powered hub, and the editor says so when a second head is added.

### 5.2 One free page or two (D8)

**Recommendation: each head has its own free page**, and the editor offers
"start from the other head's page" as a one-time copy, not a link. The
reasons:

- The two seats want different things. On a side-by-side airplane the pilot's
  head carries what the pilot flies (heading bug, baro, autopilot), and the
  co-pilot's carries what is shared out (map, flight plan, later the radios).
  One shared page forces both into one compromise.
- A link has a quiet failure: editing the pilot's page changes the
  co-pilot's, and the co-pilot learns it in flight. A copy changes nothing
  that was not edited.
- The cost is small. The stored shape above already holds a page per head,
  and the adjacency guard (section 3.2) runs per head, against that head's
  own mounting.

The alternative, one page shared by both heads, makes a builder's job one
page shorter, and suits a builder who wants identical heads. With a copy
command, that builder copies once and gets the same result.

### 5.3 Two plugin instances: what they share, and the guards

On fix-gateway, a second head is a second connection entry with `module:
fixgw.plugins.tessera`, its own name (say `tessera2`), its own `load:` flag
and its own port and pages. fix-gateway already builds one plugin object per
connection entry (`server.py` `load_plugin`, `plugins[name] = ...Plugin(name,
...)`), so nothing new is needed to load two. They do share one Python module,
one FIX database and one pyEfis. Each thing they could fight over:

| Shared thing | What happens with two heads | Guard |
|---|---|---|
| Each head's page, rail and link state | Held per instance (`MainThread`: the shown page, the accepted layout, the boot id). Nothing is shared. | none needed |
| `SYSMENU` (key 18 on every page) | Both heads pulse it. pyEfis acts on the rising edge, so one tap on either head is one edge. With the toggle (section 10), a tap on the second head closes a menu the first head opened, as Bill asked, with no extra code. Two taps whose pulses interleave (A true, B true, A false, B false) make a single edge, so they act as one tap. | **pulse lock** (below), so two taps are two taps |
| Pulse keys (`TSBTN...`) | The same: interleaved pulses from two heads merge into one edge, and one press is lost. For a step (BARO +) that is a missing step the pilot sees. For a cycle key (CDI SRC, DECLUTTER) the result depends on timing. | **pulse lock** |
| `APCMD` + `APCMDSEQ` | `autopilot.request_writes` reads the counter and writes counter + 1. Two heads pressing at once can both read N and both write N + 1. The source then sees one request, carrying whichever `APCMD` landed last. That is the gap AER-7036 recorded between the head and pyEfis, now inside one process. | **request lock**: the read and both writes under one module-level lock, shared by every instance. The head-to-glass race (AER-7036) stays as it is |
| pyEfis's knob focus | One knob per compute device, so one focus. Today a rail tap pulses the page's `focus` key, so the co-pilot opening their map page would take the knob from the heading bug the pilot is turning. | **No rail tap moves focus** (D9, Bill 2026-12-04), and the **focus tie-break** below |
| `APMSG` banner, the UTC clock | Each head shows them. Nothing is written. | none needed |
| The key-writer register | Both instances are the module `tessera`, already listed as a writer of `APCMD` and `APCMDSEQ`. A second instance is not a new writer class. | none needed |

The **pulse lock** is one module-level lock that each instance holds from its
pulse's true until its false, so the two pulses reach the bus one after the
other and pyEfis sees two edges. The pulse is two database writes, so the lock
is held for microseconds and never across the serial link. The **request
lock** is the same lock or a second one: AVIONICS's call.

**Focus (D9, Bill 2026-12-04).** No rail tap moves pyEfis's knob focus, on
either head. The page `focus` field goes, from the plugin and from the
shipped pages (`page.yaml`, `map.yaml`, `autopilot.yaml`), and this reverses
TESS3's "the knob follows the page" even on a one-head device. Focus changes
only when a pilot presses an explicit focus key: HDG SEL, ALT SEL, VS SEL,
IAS SEL, MAP RANGE, BARO, or anything in the catalogue marked as a focus
button (`*-focus` and `release-focus`). Either head may press one.

**The focus tie-break.** pyEfis cannot tell which head pulsed a key, so the
tie-break lives in the plugin, in module state shared by the two instances.
The plugin records the time and head of the last focus pulse. If head 2's
focus press comes within about 250 ms of head 1's, it is dropped, and head 2
gets the red flash a press that wrote nothing gets today. Outside that
window the latest press wins, which also means a head-1 press just after
head 2's wins. Head 1 is the first entry in `control_heads`. AVIONICS tunes
the window on the bench. A touch on the glass is outside this tie-break,
because it never passes through the plugin. Two compute devices each keep
their own knob and focus. How they collide on the bus is AFC9's concern, not
this brief's.

Keys that need a per-head guard, then: key 18 and every pulse key (the pulse
lock), the autopilot mode keys (the request lock), and the focus keys (the
tie-break). The editor has no focus setting to offer and no focus warning to
give.

## 6. Delivery: the config pack and config-pull

The path exists; it does not know the head. Proposed, following ACINI1
exactly:

1. `/device/config` serves each head in the `fixgw:` block: its free page as
   a YAML file and its rail as a page list, each with a sha256, as
   `aircraft_ini` is served today.
2. config-pull checks the hashes and stages the files per head, as
   `tessera/managed_keys_1.yaml` and `tessera/managed_keys_2.yaml` with a
   managed page list each, beside the device's own `connections/tessera.yaml`,
   which it never edits. The second head's connection entry (`tessera2`, its
   port, its `load:` flag and its include in `default.yaml`) is written by
   config-pull as a managed file, and removed if the served config drops the
   second head. The locked modules are referenced by their shipped file names;
   nothing of theirs is written.
3. **Only in maintenance mode** (a change to what fix-gateway reads, Bill's
   ruling on AER-5973): dry-run the staged pages through the plugin's own
   `Page` loader and the device's database, as the plugin's start check does,
   then install, restart fix-gateway, and roll back if it does not stay up.
   "Refused" (drop the staged file and say why) stays separate from "could not
   check" (keep it staged).
4. If the device's fix-gateway lacks a module the rail names (an older
   checkout with no `flightplan.yaml`), the dry run refuses the whole change. A
   partial rail would move every later button and break the pilot's spatial
   memory.

How the managed page list reaches the plugin (an include, a second config file
the plugin merges, or a `pages_file` option) is AVIONICS's call; section 12 has
it as a plugin item.

## 7. Preview

The plugin doc's images come from Tessera's own renderer:
`tests/native/render_screens.cpp`, the firmware's real UI code and LVGL 9.6,
built natively (`doc/plugins/images/tessera/README.md`). A Worker cannot run
that, but a browser can run it compiled to WebAssembly: LVGL builds under
Emscripten, and both it and Tessera are MIT, so the build may ship with the AGPL
configurator.

Recommendation (decision D5): a spike that builds `render_screens` to WASM,
renders the four shipped pages in the browser, and compares them pixel for
pixel with the native PNGs in fix-gateway. If they match, the editor previews
with the firmware's own code, and label clipping (section 3.3) is measured
by it rather than estimated. If the spike fails, the fallback is an HTML twin of
a fixed 6 x 3 grid, tested against native renders as fixtures. The grid is
simple enough that a twin is cheap, but it would not show the firmware's own
truncation and font, which is what the preview is for.

The preview draws the page with sample values, the rail with the module icons,
and on the Autopilot page the four states the plugin doc shows (flying, captured,
unavailable, no data), so a builder sees what NO DATA looks like before flight.

## 8. One aircraft's autopilot setup drives both

The glass `autopilot_panel` and the head's AUTOPILOT page already share the
FIX contract and the lamp table. What differs is how each learns which modes the
airplane has: the panel through its `buttons` option, set per instrument; the
head not at all (its page is fixed).

Recommendation (decision D6): one field in the aircraft profile, **autopilot
modes** (from AP, FD, YD, LVL, HDG, TRK, NAV, APR, IAS, VNAV, VS, ALT), and
both surfaces derive from it:

- `autopilot_panel`'s `buttons` defaults to the profile's list; an instrument
  may still narrow it.
- The head's AUTOPILOT page keeps every key in its fixed position, and a mode the
  airplane lacks leaves its tile blank. Positions never move, so a pilot who
  flies two airplanes finds HDG in the same place in both.

Keep this separate from `APCAPS`. The profile says what the airplane has and
hides a mode for good; `APCAPS` says what the autopilot can fly right now and
greys a key, never hiding it. That is the rule the glass panel already follows
("a key the autopilot cannot fly is greyed, never hidden").

Two cross-surface rules the editor can check, because it knows every screen:
VS SEL and IAS SEL focus only when an `autopilot_panel` is on the showing screen
(plugin doc), so the editor warns if the head's Autopilot module is on the rail
and no screen of the driven display carries the panel; and the heading-bug
focus needs an HSI or the panel.

## 9. Mounting

Bill expects most pilots to fit the head in a centre armrest or console with a
hand supported, not to reach for it on the panel. CAP-1107's evidence argues
the same way: a hand-held device erred 15% against 20% for a fixed display,
because a held device moves with the hand and cancels the common-mode
vibration a panel mount does not. A head under a supported hand is not a
held device, so this is an inference rather than a measurement, but the
mechanism (hand and target sharing one support) is the same one. The
legibility figures in section 3.3 favour the console too: close is the only
distance at which the values pass 16 arcmin.

The configurator's part: each head carries a **mounting**
field (console or panel), shown in the preview, and the adjacency guard of
section 3.2 is a refusal for a panel mount and a warning for a console mount
(decision D4).

## 10. Found on the way

**config-pull's screen-switch buttons sit on the slots pyEfis now binds.**
`config_pull.py:205` sets `_TS_BUTTON_MAX = 40`, and the managed switch buttons
take suffixes 40, 39, 38 and down (`config_pull.py:1379`). fix-gateway has since
raised `s` to 50, and pyEfis's stock bindings now run commands on those slots on
any screen: 36 baro-focus, 37 and 38 map range, 39 map-range-focus, 40
release-focus. A Tessera press that pulses `TSBTN139` reaches whatever else is
on that key. This is from reading the code, not reproduced: how a bound key
and a button on the same key interact ("a button on a bound key leaves the key
to its binding", `databindings/default.yaml`) decides whether it misfires.
Drafted as code item 6.

**The gear toggles the menu** (Bill, 2026-12-04). One tap on key 18 opens the
system menu; a second tap closes it if it is open. Bill expects the gear to be
hit by accident a lot, so the undo must be one tap. With two heads, the
second head's gear closes a menu the first head opened.

Today pyEfis does the opposite on purpose. `system_menu.py` `on_key` opens on
the rising edge of `SYSMENU` and ignores a rising edge while the menu shows:
"a press while the menu is open does nothing, so nothing on the bus can keep the
overlay up" (Safety and Compliance's conditions on hazard row MNU-1). The toggle
keeps what that condition protects: a close can only shorten the menu, never
keep it up, and a key held true still makes no new edge. But it changes what a
bus writer can do (it can now close the menu), so Safety and Compliance should
see the change against MNU-1 before it merges.

The change is in pyEfis: a rising edge while the menu shows calls
`close_menu()`. fix-gateway needs nothing for one head, because the plugin
already pulses `SYSMENU` true then false on every tap. For two heads it needs
the pulse lock of section 5.3, without which two near-simultaneous taps make
one edge. A second tap only closes the **menu overlay**. If the pilot has
already gone from the menu to Data Status or About, the menu is closed, and
the gear opens it again. Those screens keep their own Back. That reading is
the recommendation, and it is the one place the behaviour could have gone
the other way. Drafted as code item 8.

## 11. Decisions (Bill, 2026-12-04)

Bill ruled on all nine on 2026-12-04, on AER-7224: D1-D7 on card f40a2d8d
(D2-D7 as recommended, D1 changed), D8 and D9 on card 36941338 (D8 as
recommended, D9 changed).

- **D1. Up to two heads per device** (Bill: changed from one). A pilot head
  and a co-pilot head on one Pi through a USB hub, most likely on smaller VFR
  airplanes. One head is the default, and a third is refused (section 5).
- **D2. The free Keys page is always first** (grid button, swipe right).
  Recommend yes. A builder who wants no free page gets a Keys page holding only
  the gear; the swipe always lands somewhere predictable.
- **D3. A free page writes only by pulsing catalogued pyEfis buttons**
  (section 4): no `set`, no command keys, no mode keys, enforced by the plugin
  as well as the editor. Recommend yes.
- **D4. The adjacency guard** (opposite-acting keys side by side): a warning
  on a console mount, a refusal on a panel mount. Recommend yes. The cheaper
  alternative is a warning everywhere.
- **D5. Preview by the firmware's own renderer in WASM**, after a spike that
  proves it matches the native render; an HTML twin only if the spike fails.
  Recommend yes.
- **D6. Autopilot modes are an aircraft-profile field** feeding both
  `autopilot_panel` and the head; an absent mode leaves a blank tile, never
  a moved key. Recommend yes.
- **D7. Locked modules are locked**: Map, Autopilot, Flight Plan, Radios, and
  the gear on key 18, edited only as rail entries. Recommend yes. The issue
  proposed exactly this split; it is here so the answer is on the record.
  Audio (AUD2, added 2026-12-06 after this ruling, AER-7468) is locked on the
  same terms, since its page writes the `AUDCMD` command channel (D3).
- **D8. Each head has its own free page** (section 5.2), with a one-time
  copy from the other head. Accepted as recommended (Bill, 2026-12-04).
- **D9. No rail tap moves pyEfis's knob focus, on either head** (Bill,
  2026-12-04, changed from "only the pilot head's rail taps"). Focus changes
  only on an explicit focus key, from either head. One focus per compute
  device; if both heads press a focus key within about 250 ms, head 1 wins,
  and otherwise the latest press wins (section 5.3).

## 12. Code items, drafted

None is promoted by this brief. Sizes are estimates.

| # | Item | Repo / owner | Size | Depends on |
|---|---|---|---|---|
| 1 | **Head settings and page model in the editor**: the device's `control_heads` list (at most two; per head the role, by-id port, mounting, driven node and rail; no focus setting), a free-page grid editor per head with the copy command, the page validator twin with oracle fixtures from `page.py`, and the section 3 guards run per head. | makerplane-data / AVIONICS-DATA | M | D1-D4, D7, D8; item 2's catalogue; item 10 (the page loses `focus`) |
| 2 | **The plugin takes managed pages and enforces the free-page allowlist**: a managed page list beside the shipped one, user pages limited to the section 4 writes at load, and the module and pulse catalogue published as a data file the configurator reads. | fix-gateway / AVIONICS | S | D3 |
| 3 | **Delivery**: `/device/config` serves each head's files with hashes; config-pull stages them, writes the second head's managed connection entry, dry-runs everything through the plugin's own loader in maintenance mode (refusing a third head), installs, restarts and rolls back (section 6). | makerplane-data / AVIONICS-DATA | M | items 1, 2, 9 |
| 4 | **Renderer spike**: `render_screens` to WASM; the four shipped pages match the native PNGs. | makerplane-data / AVIONICS-DATA | S | D5 |
| 5 | **Autopilot modes in the aircraft profile**: the field, `autopilot_panel`'s `buttons` default from it, the head's blank tiles. | makerplane-data, with a small pyEfis/fix-gateway part / AVIONICS-DATA + AVIONICS | S each side | D6 |
| 6 | **Defect: switch-button slots collide with bound TSBTN slots** (section 10). Reproduce on a two-screen managed panel, then move the switch buttons clear of pyEfis's bound range, with a test that fails first. | makerplane-data / AVIONICS-DATA | S | none |
| 7 | **The head's brightness follows the panel dimmer** (CAP-1108). The plugin sends brightness; whether the firmware takes it over the protocol decides whether a firmware change is needed. | fix-gateway / AVIONICS (firmware through Bill) | S | none |
| 8 | **The gear toggles the system menu** (section 10, Bill 2026-12-04): a rising edge of `SYSMENU` while the menu shows closes it. A test drives two pulses and sees open then closed, and one drives a held-true key and sees no second change. The MNU-1 conditions are checked with Safety and Compliance. | pyEfis / AVIONICS | S | none (for two heads, item 9's pulse lock) |
| 9 | **Two Tessera instances on one fix-gateway** (section 5.3): a module-level lock around each pulse and around the `APCMD`/`APCMDSEQ` read and bump; the focus tie-break (head 2's focus press within about 250 ms of head 1's is dropped with the red flash, otherwise the latest wins, the window a setting tuned on the bench); a second shipped connection entry, off by default, as the pattern. A test runs two scripted panels on two ptys: two simultaneous pulses give two edges, two mode presses give two counter steps, and focus presses 100 ms apart keep head 1's while 400 ms apart keep the later one. | fix-gateway / AVIONICS | S | item 2's catalogue (which keys are focus keys) |
| 10 | **Rail taps stop moving focus** (D9): remove the page `focus` field from `page.py` and the shipped pages, and update the plugin doc's "the knob follows the page". A page file that still names `focus` loads with a warning in the log that the field is ignored and why. Refusing the page instead would take a working head off the panel because of one stale line, and the warning is enough to find it; AVIONICS may choose otherwise. A test shows a rail tap writes nothing. Applies to one-head devices too. | fix-gateway / AVIONICS | S | none |

Item 6 is a defect with a file and line and could take the fast lane once
reproduced. Items 8 and 10 are Bill's own rulings, so they need no further
decision; item 8 still needs the MNU-1 check. No decision in this brief is
open.

## 13. What this brief did not verify

- **The millimetres.** Every mm and arcmin figure rests on a 154.2 x 85.9 mm
  active area assumed for a 7 in 1024x600 panel. One ruler on the bench panel
  settles it; the key tile's 0.8 mm margin over 20 mm depends on it.
- **The 16 arcmin figure** is from memory of FAA HF-STD-001, not read from the
  document.
- **The eye distance** of a console-mounted head is not measured; 500 and
  650 mm bracket it.
- **Section 10's slot collision** is read from the code and not reproduced.
- **Two heads** are designed from the code, not run. Nobody has put two boards
  on one hub, so the by-id names, the hub's power, and two instances' link
  timing are all unmeasured.
- **The WASM renderer** is a plan; nobody has built it.
- **Glove touch, sunlight, and press-to-glass latency** on the real panel are
  still open from TESS2 and are not this brief's to close.
