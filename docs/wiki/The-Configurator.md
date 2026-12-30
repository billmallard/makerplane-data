# The Configurator

The configurator, at [pyefis.aerocommons.org](https://pyefis.aerocommons.org),
is where a builder designs the panel and the aircraft parameters, and where a
device gets them from. This page describes the editor in depth, control by
control. For the walkthrough of designing a first panel, start with
[Designing Your Panel](https://github.com/billmallard/pyEfis/wiki/Designing-Your-Panel)
in the pyEfis manual.

| Page | Covers |
|---|---|
| This page | Sign-in, projects and devices, the Panel Editor |
| [[Pairing and Config Delivery]] | Pairing a device, what it downloads, and how `config-pull` installs it |
| [[Configurator Internals]] | How the service runs: the Worker, storage, sign-in, the API, environments |
| [[Aircraft Parameters]] | V-speeds, gauge bands, fuel tanks and the `aircraft.ini` file |

The code is in
[`configurator/`](https://github.com/billmallard/makerplane-data/tree/dev/configurator).

## Signing in

![The sign-in card: Sign in with Google, or a magic link by email](images/configurator/signin.png)

Sign in with Google, or enter an email address and use the link that arrives.
A link works once and expires after 15 minutes. You can see and change only
your own projects and devices.

## Projects and devices

![The dashboard: one project and its two devices. The PFD is paired, pulled 3 hours ago and shows a pairing code; each device has its Alert tones and Node row, both on auto: the PFD plays the tones as node 1, the MFD is silent as node 2](images/configurator/dashboard.png)

A **project** is one aircraft, or one panel design. It holds the aircraft's
parameters and its **devices**. A device is one display, such as a PFD or an
MFD, and has its own panel.

- **Create** adds a project; **Open** lists its devices.
- **Aircraft parameters** opens the project's profile. See
  [[Aircraft Parameters]].
- **Add device** adds a display. Each device row shows whether it is paired,
  when it last pulled its panel (`pulled 3 h ago`, `never pulled`), and
  `update pending` when a version was made active after the device last
  pulled. A draft does not count until it is activated.
- **Pair** (or **Re-pair**) shows a one-time code and the command to run on the
  device. See [[Pairing and Config Delivery]].
- **Edit panel** opens the Panel Editor for that device.
- **Alert tones** and **Node** set the device's display roles. Alert tones
  play from one display per aircraft, the aural host, so two displays into
  one intercom do not both sound every tone; each display also needs its own
  node number. `auto` shows the value the device is served: the first device
  created plays the tones and the others are silent, and nodes follow
  creation order. Setting one device to `plays them` makes every `auto`
  device silent. Node is 1 to 5, and a number another device has set is
  refused. A project with one device is served only what you set here. See
  [[Pairing and Config Delivery]].

The dashboard has no delete buttons.

## The Panel Editor

![The Panel Editor: the instrument palette on the left; the screens bar with PFD and ENGINE, marked with an amber ! because it has no CAS window or marker; the layout advisory bar with one warning; a 1280x800 PFD on the canvas with a CAS marker at the top and a tab section on the right; the layer list; and the YAML pane below, opening with the advisory comments](images/configurator/editor.png)

The editor lays out one device's screens on pyEfis's own grid and saves them as
pyEfis screen YAML. What you place is what the device loads.

### The toolbar

| Control | What it does |
|---|---|
| **Screen** | The display resolution: 800x480, 1024x600, 1280x800, 1280x1024, 1920x1080, 1920x1200, or Custom. Default 1280x800 |
| **Size** | The diagonal: 5, 7, 8, 10.1, 11.6, 15.6, 21.5, 23.8 or 27 inches, or Custom (1 to 120). Default 10.1. The readout beside it shows the aspect ratio and DPI |
| **Grid** | Shows the grid |
| **Snap** | Snaps placement to 10 grid cells |
| **Knob order** | Numbers each instrument the knob can reach, in the order a turn visits it (below) |
| **Guides** | Overlays: `center`, `thirds`, `golden φ`, `basic-T` (attitude, airspeed, altimeter, HSI and heading boxes) or `PFD + EMS (⅔)` |
| **Theme** | What colour tokens preview as (below). One theme today: `pyEfis built-in` |
| **Code** | Shows the YAML pane |
| *version note* | Which version is open and which one the device runs: `draft v3, device runs v2`, amber while a draft is open |
| **Versions** | Every saved version: open one, see what it changes against the active one, activate it (below) |
| **Save as draft** | Saves a new version the device is not served until you activate it |
| **Save** | Saves a new version and makes it the one the device is served at its next pull |
| **Download YAML** | Downloads the active version exactly as the device's next pull receives it, aircraft-profile additions included ([[Pairing and Config Delivery]]) |
| **Done** | Back to the dashboard |

While you drag, an instrument aligns to the edges and centres of the canvas,
the guides and other instruments when it comes within 6 pixels of one. The
editor has no undo.

### Screens

Each screen is a tab above the canvas. **+ Screen** adds one, **Rename**
renames it, **Set default** makes it the screen the device boots to (marked
with a star), and **Delete** removes it. Names are upper case letters, digits
and `_`. A new panel starts with one screen, `PANEL`.

A screen is a grid of 110 rows by 200 columns, whatever the display's
resolution, so a layout keeps its proportions on a different display. The
canvas takes the shape of the chosen screen.

### Placing instruments

Drag an instrument or a group from the palette onto the canvas. The palette
lists **groups** first (ready-made clusters such as `CHT — 4 cyl` or
`Engine — 4 cyl (CHT+EGT)`), then every instrument by category.

Select an instrument to edit it in the inspector on the right:

- **Layers (top = front)** sets the drawing order: ⤒ bring to front, ↑ forward,
  ↓ backward, ⤓ send to back. `]` and `[` do the same from the keyboard, and
  Delete removes the selected instrument.
- **row, column, span rows, span cols** place it on the grid. The inspector
  also shows its size in millimetres on the chosen screen.
- **Options** lists the instrument's options. Option names, types, defaults
  and help come from pyEfis itself (see [[Configurator Internals]]).
  - Where pyEfis marks a few options as **basic**, the list opens on those
    alone, and **Show all** lists the rest. The count beside the buttons says
    how many of the instrument's options are showing.
  - Where pyEfis sorts options into sections (Data, Scale, Display, Text,
    Colour, Layers, Behaviour, Controls), the list has a heading per section.
    The basic options show every section open; under Show all only the first
    is open. A section you open or close stays so for that instrument type.
  - **Search options** finds an option by any word of its name or its help,
    basic or not. **Changed** lists only the options this panel sets.
  - An option that needs a switch that is off (a layer's range while the
    layer is off) is hidden. A search or Changed still lists it, marked
    `Needs <switch> on`.
  - The ⓘ icon opens the option's help under its name, with the unit, the
    range, the default and a link to the manual page when pyEfis names one.
    A click or a tap opens it, so it works on a touch screen.
  - **Reset** beside an option's name, shown while the panel sets it, unsets
    it, so the device uses the instrument's own default.
  - A checkbox or list put back to what it showed when the panel opened
    restores the option as it was, so an option that was unset stays unset
    rather than becoming an explicit copy of the default. On the moving map,
    each layer's range options (`<layer>_max_nm`, such as `airports_max_nm`)
    are listed indented under that layer's `layer_<layer>` switch.

  None of this changes what is saved: it changes only what the list shows.
  An instrument whose options pyEfis has not yet sorted lists every option,
  in one list, as before.

### Fuel gauges bound to a tank

A bar or arc gauge that pyEfis allows to read a fuel tank has a **Tank** field:
a list of the tanks on the [[Aircraft Parameters]] page, each shown with its
slot (`L TIP - FUELQ3`). Choosing one saves the tank's id in the panel
(`tank: <id>`) in place of a FIX key and name; the device receives the tank's
current slot and label with each pull, so renaming or rewiring a tank needs no
panel edit. **Not bound (plain FIX key)** turns it back into a plain gauge,
keeping the key and name it was receiving.

A gauge whose tank has been removed from the profile is outlined red, its Tank
field reads `<last label> - removed`, and its preview shows the failed look the
device draws. A stock fuel bar still reading `FUELQn` with the name `Tank n` is
offered **Bind to <label>** when the aircraft has a tank in that slot; nothing
changes until you press it, and hovering it previews the new label.

A group shows as one item with an **Ungroup** button. pyEfis has no groups, so
on save a group is written out as its separate instruments.

### Colours

![The inspector for the HSI, left, showing colours left on Default (with the token each resolves to), one set to the nav.course token, and one set to Custom with its colour picker; and for a tab section, right, with its Map and Engine tabs](images/configurator/editor_properties.png)

Every colour option offers three kinds of choice:

- **Default**: the instrument's own colour. When the option is tied to a colour
  token, the choice reads `Default (<token>)`, for example
  `Default (ink.primary)`, and the field says `Follows the theme: <token>`.
  A Custom colour on such an option says the theme's token no longer applies.
- **A token**, such as `nav.course` or `state.caution`: a named role. It is
  saved in the YAML by name, and the device resolves it to a colour.
- **Custom…**: a colour picker, saved as a hex value.

There are 19 tokens, in groups: `surface`, `ink`, `line`, `accent`, `state`,
`nav` and `map`. A theme can change what a token looks like, except the `nav`
and `state` groups, whose colours carry meaning. The swatch beside each choice
shows the colour the device would paint.

### Tab sections

A **Tab Section** is a container with tabs, each its own small screen. Select
it to manage its tabs in the inspector: ✎ rename, ↑ ↓ reorder, ✕ delete (one
tab must remain), and **+ Add tab**. **Tab bar edge** puts the tab bar on any
side, and **Default tab** chooses the tab shown first.

With the tab section selected, an instrument dropped inside it goes into the
active tab. Select a nested instrument to edit it; **‹ Back to** returns to the
container, **Move out of tab** puts it back on the screen, and **Remove from
tab** deletes it. A tab section cannot be placed inside another.

An instrument already on the screen can be dragged onto a tab section: the
showing tab is outlined, and on release the instrument moves into that tab
where it sits on the glass. Dragging a tab's instrument past the tab's edge
puts it back on the screen. The **Layers** list shows each tab section's tabs
with their instruments under them; clicking one shows its tab and selects
it, and the layer buttons then reorder it within its tab.

### Buttons and bound controls

A **Button** instrument has a **Behaviour** section. Conditions are checked top
to bottom; when one matches, its actions run and checking stops, unless
**Keep checking** is ticked.

- **Bind a control** is the short path: pick a target instrument on the same
  screen and one of its bindable settings, such as a moving map's range. The
  button then toggles it, cycles it or steps it. The editor suggests a FIX key
  for it (such as `MAPRANGE`), and an on/off setting can colour the button
  green when on. A range button steps the map one rung of its own range
  ladder (`step value: MAPRANGE, 1`).
- **Every moving map follows `MAPRANGE`**, its range in nautical miles, so
  the panel's RANGE keys and an external knob reach it without a binding. Two
  maps on one screen zoom together. It also follows the other map keys: its
  layers (`layer_keys: MAP`, so `MAPAIRPORTS` and the rest), its style
  (`MAPSTYLE`), radar (`MAPRADAR`), METAR dots (`MAPMETAR`), orientation
  (`orientation_key: MAPORIENT`) and ND mode (`nd_mode_key: MAPNDMODE`). A key
  you set on the map is kept.
- **Conditions (advanced)** gives the full form: each **When** card compares
  FIX values (is true, is false, =, ≠, <, ≤, >, ≥, contains), joined with AND
  or OR, and runs actions: set a FIX value, change screen, change appearance,
  change an instrument mode, open a menu. `change value wrap` has a third,
  optional field, the period: `HEADBUG, -1, 360` steps 000 to 359.

A new button gets an unused `TSBTN` key automatically. It skips the keys pyEfis
binds to panel commands on every screen (`TSBTN` 1 to 11, 27 to 33 and 36 to
39), because a button on one of them switches that panel command off. A loaded
panel keeps the keys it has.

### Annunciator lamps

An **annunciator** is a block of lamps. Select it and its **Tiles** section
edits it tile by tile: ↑ ↓ reorder (tiles fill the grid row by row), ✕
deletes, and **+ Add tile** adds one. Each tile has a label, a FIX key from the
type-ahead list, and **Lit when**: the value is true, a condition (the
Button's When editor, or raw text), one of the key's own flags, or a
value-to-text map. Then its level, its on and off text, and **Flash on change
(s)**. The fields, flags and levels come from pyEfis's schema.

Red and amber (warning and caution) are offered only when the tile follows the
key's own annunciate flag, so the limit is set once, in fix-gateway. A tile
asking for them on any other binding is drawn at the fallback level on the
device, and the editor says so on the tile (`Drawn at advisory on the device,
not caution.`). YAML typed into the Code pane is kept as written, and the pane
names each such tile instead. **Preview tiles as** shows every tile lit, off
or stale on the canvas only; it is not saved.

### The knob (rotary encoder)

The knob is a physical rotary encoder with a push: turn it to step through
the instruments on a screen, push to take control of one. It has no picture
on the glass, so the editor shows its **ring** instead: a numbered badge on
each instrument it can reach, in the order a turn visits them.

- **Knob / encoder** in the inspector, under the layers, belongs to the screen.
  **The knob drives this screen** writes the screen's `encoder` (rotation) and
  `encoder_button` (push) keys, chosen from the encoder and button keys in the
  FIX catalogue (default `ENC3` and `BTN3`), and `encoder_timeout`, the
  milliseconds before the highlight clears (default 10000). Unticked, the
  knob does nothing on the device on this screen, and the badges are drawn
  hollow. A screen that gets its keys from the device's `HMI_ENCODER_BUTTONS`
  include says so.
- The **ring** list below it shows the reachable instruments in order. Drag an
  entry, or use ↑ ↓, to reorder it; click one to select it.
- A selected instrument the knob can reach has a **Knob** section with
  **Reachable by knob**. Ticking it adds the instrument at the end of the ring.
- Under it, **Knob edit** sets how a turn changes the value, for the
  instrument types that take these settings: the key the knob writes
  (`encoder_set_key`), the step per detent (`encoder_multiplier`), whether
  each detent is written as the knob turns (`encoder_set_real_time`), and
  whether a digit-mask entry needs a final confirming push
  (`encoder_num_require_confirm`). Which ones appear comes from pyEfis's list
  for that type; today the arc, bar and numeric gauges take them, and a type
  that takes none shows no Knob edit fields.

The editor writes the order as `encoder_order` integers (10, 20, 30 ...), so
you never type them. Adding an instrument keeps the numbers already there, as
in a panel written by hand; reordering renumbers the ring. The raw number is
under **Advanced** for matching an existing panel. Digit-by-digit and radio
tuning (`encoder_num_mask` and the settings that go with it) are in the
instrument's **Options** list. Instruments inside a tab section are still set
in the YAML; see
[Customizing Beyond the Configurator](https://github.com/billmallard/pyEfis/wiki/Customizing-Beyond-the-Configurator)
in the pyEfis manual.

### The YAML pane

**YAML — edits apply live** shows the panel as pyEfis YAML and works both ways:
the YAML follows every change on the canvas, and typing in the pane updates the
canvas after a short pause, once the YAML is valid. An error shows as
`Parse error: …`, or `Expected a pyEfis config with a 'screens:' block.`

A screen-level key the editor has no control for, such as `include:` or the
knob's `encoder:` settings, is kept as loaded and written back on every save,
so it can be added here and survives later edits. `module` and `title` are
always regenerated. The same holds for an instrument's keys the editor has no
control for, such as `move`, `disabled` or `display_state`, and for layout
keys beyond `rows` and `columns`, such as `draw_grid`: each is written back as
loaded.

### Crew alerts and the layout advisory

Once pyEfis's schema has the crew alerting window and marker (`cas_window`,
`cas_marker`), the editor checks where crew alerts can show:

- **A screen with no window or marker**, in a panel that has one somewhere,
  gets `!` on its tab and a note under the screens bar. pyEfis raises
  `CAS NOT SHOWN` on such a screen. Only an instrument always on the screen
  counts, not one on a tab page.
- **Layout advisory**, above the canvas, lists warnings and notes from a short
  rule list
  ([`configurator/public/layout_advisory.js`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/layout_advisory.js)):
  in a panel that has a window or marker, a screen with none always showing,
  naming the alerts that have no other cue there; a window or marker that runs past its screen's grid,
  has no size, or is disabled; and a panel with none at all. It also states
  the installation requirement (a window or marker, and any annunciator lamp
  that can show a warning or caution, in the primary field of view of every
  screen you fly from) and that alert tones play only from the aural host
  (see the device's **Alert tones** above).

The advisory never blocks a save. It is saved as YAML comments at the head of
the file, so the Code pane, **Download YAML** and the device's pull carry the
text as it was when that version was saved. pyEfis ignores comments.

### Saving

**Save** stores the panel as a new version for the device, makes it the version
the device is served, and reports `Saved vN: the device installs it at its next
pull.` **Save as draft** stores the new version without changing what the
device is served and reports `Saved draft vN: the device still runs vM.` Every
save is kept. What is saved is native pyEfis YAML: a `main`
block with the screen size, diagonal and default screen, and one
`pyefis.screens.screenbuilder` screen per tab. Positions are rounded to one
decimal place, groups are expanded, and number fields typed as text are saved
as numbers. A panel whose moving map follows the map keys (its `layer_keys`,
`map_style_key`, `nexrad_key`, `flight_category_key`, `orientation_key` or
`nd_mode_key`) also carries, as a top-level `databindings:` list, the
bindings for the MAP page buttons that write each key a map follows, so the
buttons and the map arrive together. The list is worked out again at every
save: a `databindings:` typed into the YAML pane is not kept. The editor refuses to save an option value pyEfis's schema rules
out, a value outside the option's list or a number outside its range, on a
screen or in a tab, and names each one:
`Not saved: <screen>, <type>: <option> <value> is not allowed (<allowed>).` The
device would only warn and use such a value. The service runs the same check
on every save, so a panel sent to it directly, not through the editor, is
refused the same way, with a `422` naming each value. It also checks the
description files of any described instruments (below); the device checks that
pyEfis starts with it, and rolls it back if not
([[Pairing and Config Delivery]]).

### Drafts and versions

The editor opens the newest save, which may be a draft; the version note beside
**Versions** says so (`draft v3, device runs v2`). **Versions** lists every
saved version, newest first, as `active` (what the device is served), `draft`
(saved after the active one) or `earlier`. Each row has:

- **Open**: puts that version on the canvas, so a draft can be looked at in
  the live previews before it goes anywhere. If the canvas has unsaved edits
  the editor asks first. A save after opening makes a new version from it.
- **Diff**: the version's saved YAML against the active version's, line by
  line, with three lines of context and the unchanged runs folded.
- **Activate**: makes that version the one the device is served. The device
  installs it at its next pull. Activating an earlier version is a rollback.

## Instrument previews

The canvas draws instruments the way the device draws them. The previews are
browser copies of the pyEfis widgets, built to match what pyEfis renders, and
they follow every option as you change it. When pyEfis changes how an
instrument looks, its preview is changed to match.

These have live previews: the attitude indicator, moving map, synthetic
vision, airspeed, altimeter and heading tapes, the trend tapes, the HSI, the
airspeed, altimeter and VSI dials, the turn coordinator, the PFD VSI, the wind
display, the airspeed box, the autopilot panel (`autopilot_panel`),
the autopilot mode annunciator (`ap_annunciator`), the COM and NAV radios
(`com_radio`, `nav_radio`), the audio panel (`audio_panel`), the
transponder (`xpdr`), the annunciator lamps
(`annunciator`), the crew alerting window and marker (`cas_window`,
`cas_marker`, with sample alerts), the button, the arc and bar
gauges, the DATA flag, and the text instruments. A tab section draws its active tab. Anything else shows its
palette picture. An instrument outlined in amber is one pyEfis cannot draw
off-screen when it generates the editor's pictures, for example synthetic
vision, which renders with the GPU; treat its preview as an approximation.

The HSI preview is heading-up only, as the device draws it. An HSI option
`orientation` left in an older panel is dropped on save. The device boots with
every bearing pointer Off, so the HSI's inspector has **Preview bearing
pointers as**: `At boot (all Off)`, `On, ADF receiving`, `On, ADF no station`,
`On, ADF in ANT` and `On, ADF switched OFF`. It changes the canvas only and is
not saved. Which receiver each pointer follows is the HSI's
`bearing1_source` (`vor1` or `adf1`) and `bearing2_source` (`vor2` or `adf1`)
option.

A bar gauge with `bar_style: trim` previews as a trim indicator, at a sample
position a little nose up of neutral. When the device's aircraft profile sets
both takeoff trim ends for the gauge's key, the preview draws the green takeoff
band the device will ([[Aircraft Parameters]]).

The synthetic vision preview draws the scene in the palette its
`svs_scene_palette` option names (`day` or `night`). When pyEfis's schema
has the `svs_follow_dimmer` option, the inspector has **Preview at panel
dimmer**: 100%, 75%, 50%, 25% or 0%, the panel dimmer (FIX key `DIM`) the
scene is drawn at while that option is on. It changes the canvas only and is
not saved.

**Add instrument file...** in the palette loads a described instrument, a
`makerplane.instrument/1` file. It is checked against pyEfis's rules and
refused with the rule it breaks; a valid one becomes a palette entry whose
options are the file's own, previewed live, bad, old or failed against a
sample key (**Preview as**). **Save** sends the file with the design: the
server checks it again and refuses the save with the rule it breaks, and
stores it beside the panel, so it comes back when the editor opens the
design and reaches the device with its next pull. A design whose described
instrument has no file on the page is not saved.

**Face art.** A described instrument's properties carry **Add art from
SVG...**: an SVG face, drawn in Inkscape for example, becomes the file's `art`,
a picture drawn under the live parts. The face is converted in the browser
(pyEfis `docs/instrument_art_spec.md` section 2 is what it accepts) and the SVG
itself is never kept or sent: only the converted art is saved, in the file. A
face outside the subset is refused with the rule and the element that stopped
it, and nothing changes. A converted face is previewed under the live parts,
live and failed side by side, with what the converter did (the font of each
text, the canvas scaling) and a reminder: art never moves, so a needle, a
painted limit arc or a printed value left in it would lie, and on a failed
gauge a painted needle is the only needle. Red and amber are refused in art: a
limit marking comes from the key's limits. A device whose pyEfis cannot draw
art shows `INVALID INSTRUMENT` in place of the gauge, and the panel names the
release it needs. Until a released pyEfis draws art, the upload is offered on
the dev and qa configurators only.

The instrument list, options and pictures come from pyEfis, not from this
repository. To add or change an instrument, change pyEfis and regenerate its
editor assets; see [[Configurator Internals]].
