# Aircraft Parameters (CAN-FIX)

Every aircraft has numbers that make its instruments right for that airframe
and engine: the airspeed arcs, the redline, the green and yellow bands on the
engine gauges, the fuel capacities, the electrical limits. The configurator
keeps them as the project's **Aircraft Parameter Profile**: edited as checked
forms, versioned, and turned into an `aircraft.ini` for FIX-Gateway.

Open it from the dashboard with **Aircraft parameters** on a project. The page
is
[`configurator/public/aircraft.html`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/aircraft.html);
the server rules are in
[`configurator/src/aircraft_profile.ts`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/src/aircraft_profile.ts).

![The top of the Aircraft parameters page: the template, import, download and save buttons, the Configuration card, and the Ownship identity card](images/configurator/aircraft_top.png)

## Why it is separate from the panel

A V-speed or a gauge band is not a layout choice. It is a value in the
aircraft's FIX database, which the instruments read while running. The same
airspeed tape shows different arcs on a Cub and an RV because the data differs,
not the layout. So:

- the **panel** says where instruments sit and how they look: [[The Configurator]];
- the **profile** holds the airframe and engine numbers they display.

The profile belongs to the project, so every device on the aircraft shares it.

## How the numbers are modelled

In FIX-Gateway each quantity is a **key** (`IAS` for indicated airspeed,
`OILP1` for oil pressure on engine 1) with named **aux** values. V-speeds are aux
values on `IAS`; bands are aux values on each gauge key:

- `IAS` carries `Vs0`, `Vs`, `Vfe`, `Vno`, `Vne`, `Va`, `Vx`, `Vy`, `Min`,
  `Max`, and for twins and turbines `Vmc`, `V1`, `V2`.
- A gauge key such as `OILP1` carries `Min`, `Max`, `lowWarn`, `highWarn`,
  `lowAlarm`, `highAlarm`.

The instruments derive their look from these. The airspeed tape draws white
from Vs0 to Vfe, green from Vs to Vno, yellow from Vno to Vne, and red from
Vne. A gauge colours its bands from its warn and alarm values. A blank value
means no band, and leaving a value blank is always allowed.

Which keys and aux values exist, their units and their sane ranges come from
FIX-Gateway. It generates the parameter schema the form is built from
(`aircraft_params_schema.json`, see [[Configurator Internals]]), so a key added
to FIX-Gateway appears on the form without a change here.

## The page

### Configuration

| Setting | Choices |
|---|---|
| Engines | 1 to 4 |
| Cylinders per engine | 1 to 28 |
| Airspeed entry unit | knots (default), mph, km/h |
| Altimeter setting units | inHg (default), hPa / mb |
| Aircraft category | Fixed-wing (default), Rotorcraft |
| Twin / turbine speeds | Hide or show Vmc, V1 and V2 |

Values are stored in the FIX database's own units. The airspeed entry unit only
converts what you type (1 kt = 1.15078 mph = 1.852 km/h), so a POH in mph can be
entered as printed. The altimeter unit and the aircraft category are also sent
to the aircraft's displays (below); a fixed-wing display leaves heliports off
its nearest-airport list. A profile saved before the category existed loads as
fixed-wing.

### The groups

The groups come from the schema: **Airspeeds** (`IAS`), **Engine** per engine
(tach, manifold pressure, oil pressure and temperature, fuel flow and
pressure), **Cylinders** per engine (CHT and EGT bands, set once and applied
to every cylinder, and the hottest-cylinder keys described below), **Fuel tanks**, **Electrical** (volts, amps), **Air /
environment** (OAT, CAT) and **AOA**, which is a placeholder until the AOA
integration settles its values. The only engine type today is piston.

The Cylinders group has two sections per engine for each of CHT and EGT.
**CHT, every cylinder (engine 1)** is one band set that applies to each of
cylinders 1 to the profile's count. **Hottest cylinder (CHTMAX1)** sets the
limits of the key FIX-Gateway computes as the hottest of those cylinders; a
gauge bound to it uses them. A blank hottest-cylinder field takes the
every-cylinder value, and shows it greyed out as "(same)". Type a value to
override that one limit; clear it to follow again. The page and the save
check the order of the limits as they will be written, so an override that
lands above the alarm it sits beside blocks Save. EGTMAX1 gets the same
section even where the schema does not list it.

![The Cylinders group on 4 cylinders: CHT and EGT every-cylinder sections, each followed by its hottest-cylinder section showing the followed values](images/configurator/aircraft_cylinders.png)

![The Airspeeds group filled from the Cessna 170B template, with the arc preview: Vs0 45, Vs 50, Vfe 87, Vno 122, Vne 139](images/configurator/aircraft_speeds.png)

The Airspeeds group draws the arcs as you type. It also has the **on-ground IAS
limit**: oil pressure, oil temperature and volts alarms stay quiet with the
engine stopped only while IAS is below it (default 40 kt, range 10 to 100). The
page warns when it is not below Vs0.

The Engine group no longer has a **low CHT/EGT alarm warm-up**. FIX-Gateway
stopped reading `TACH<engine>.warmup` in fix-gateway #679: each cylinder's low
cylinder head and exhaust gas temperature alarm now waits after engine start
until that cylinder is warm, or until IAS reaches the on-ground limit above.
FIX-Gateway's schema marks the setting retired, and the page does not offer a
setting so marked. A warm-up value in a saved profile or an imported file is
dropped, so neither the download nor config-pull carries it once the profile is
saved again. A profile saved earlier still writes the line until then, and
FIX-Gateway accepts it. A schema from before the change still shows the field
(0 to 600 whole seconds, blank for FIX-Gateway's 30 s); setting it there does
nothing on a FIX-Gateway with #679.

### Fuel tanks

A fuel system is a set of tanks and where each one feeds. Each tank has a
label (up to 12 characters), a role (`main`, `aux`, `tip`, `header`,
`transfer`), the fuel sender slot it reads (`FUELQ1` to `FUELQ8`), its
capacity and unusable fuel in gallons, and what it feeds: an engine, or another
tank. Up to 8 tanks
([`configurator/src/fuel_profile.ts`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/src/fuel_profile.ts)).

A label must also fit the fuel bar on pyEfis's stock engine screen at every
stock resolution, measured against the real widget: `L MAIN`, `L TIP`, `AUX`
and `Tank 1` fit, `HEADER` does not. A label that does not fit is refused with
what the device would show instead; `R TIP AUX` gets `label too wide for the
stock tank bar: the device shows only "R TIP"`
([`configurator/public/fuel_label.js`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/fuel_label.js)).

Each tank with a capacity writes its slot's `Min` (0) and `Max` (capacity
minus unusable). When the unusable fuel exceeds the greater of 1 gallon or 5%
of capacity, it also writes `FUELQn.redDepth`, the unusable fuel, the depth
of the red band the gauge draws below `Min`; otherwise no `redDepth` is
written.

The **Total** row, `FUELQT`, sets the total fuel gauge. When every tank has a
capacity, `FUELQT.Min` is 0 and `FUELQT.Max` the sum of the capacities. Its
`lowWarn` and `lowAlarm` are optional: a blank one is written as the sum of
the tanks' values when every tank has one. Until every tank has a capacity,
none of these is written from the tanks, and FIX-Gateway keeps its stock
total limits.

These block saving: a missing, duplicate or too-wide label, a duplicate slot, a capacity
of zero, unusable fuel not less than capacity, a slot's `Max` that is not
capacity minus unusable, a `redDepth` that does not follow the rule above, a
`FUELQT.Max` that is not the sum of the capacities, and a feed to an engine or tank that does not exist, or
to the tank itself. These are warnings that still save: a header tank that
feeds no engine, a tip or transfer tank that feeds no tank, an engine no tank
feeds, a feed loop, and fuel values on a slot no tank uses.

Each tank keeps a stable id, so a fuel gauge in the Panel Editor can be bound
to the tank rather than to a slot (see [[The Configurator]]). A renamed or
rewired tank then reaches every bound gauge on the device's next pull. Saving
a profile that removes a tank a saved panel still shows asks first: the page
lists each device and gauge affected, and saves only if you confirm. On the
device such a gauge draws as failed (`xxx`) under its last label until it is
bound to another tank.

### Ownship identity

**Registration** (up to 10 letters, digits and hyphens) and an optional **ICAO
address override** (six hex digits, not `000000`) name the 24-bit address
whose ADS-B reports the traffic display hides as your own aircraft. The address
is the override if set, otherwise the one derived from a US N-number, otherwise
none, in which case only the receiver's own ownship report is filtered. A
registration starting with `N` must be a valid N-number. Other countries'
registrations do not derive an address; enter the hex from the registration or
the transponder
([`configurator/src/ownship.ts`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/src/ownship.ts)).

The address goes to every paired display of the aircraft with its next
`pyefis-data config-pull`, which writes it into FIX-Gateway's
`preferences.yaml.custom`. FIX-Gateway's stratux connection uses it when its
own `ownship_address` setting is blank; see [[Pairing and Config Delivery]].

### Intercom

The **Intercom** card sets the audio panel's **Headset stations**, 1 to 8.
Station 1 is the pilot and station 2 the copilot; the rest are passengers.
**Audio mixer** is `None yet (no audio hardware)` (`none`), `ICOM1 audio
panel` (`icom1`) or `X-Plane (sim bench)` (`xplane`). A new section starts at
4 stations and `none`. **AUX duck (dB)** is how far the AUX (music) input
drops at a seat while a radio that seat hears carries traffic: 10 to 15 dB,
or blank for FIX-Gateway's default of 12 dB. **No intercom section**, the default, leaves the
aircraft's audio unmanaged. Volumes, alert levels and squelch are set from
the audio panel in flight, not here
([`configurator/public/intercom.js`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/intercom.js)).

With its next `pyefis-data config-pull --maintenance`, each paired display
turns on FIX-Gateway's `audio` plugin with that mixer and sets its headset
station count and any AUX duck. Removing the section turns the plugin off
again; see [[Pairing and Config Delivery]].

### Transponder

The **Transponder** card sets the **VFR code**, the code the transponder's VFR
key sets: four digits, each 0 to 7. Blank, the default, leaves FIX-Gateway's
1200. The code, the mode and IDENT are the pilot's in flight, not settings
here. The code is saved as `meta.transponder.vfr_code`, a string, so leading
zeros are kept
([`configurator/public/transponder.js`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/transponder.js)).

With its next `pyefis-data config-pull --maintenance`, each paired display
writes it as `vfr_code` in FIX-Gateway's X-Plane connection settings; see
[[Pairing and Config Delivery]].

### Internet traffic

The **Internet traffic** card turns on traffic from an internet ADS-B
aggregator, for a display whose network reaches the internet. It is late (a
second or more), holds only aircraft a ground station hears, stops when the
link does, and never raises a traffic alert: it is not a substitute for a
traffic receiver. **Internet traffic** is Off by default. **Provider** is
adsb.fi, the default, or adsb.lol, the backup. **Radius (nm)** is the query
radius round ownship, 1 to 250 (40 by default); the display keeps the 32
nearest. **adsb.lol key** is your own key from adsb.lol: without one adsb.lol
allows a poll every 173 s, too slow to show traffic. It is kept with adsb.fi
but not sent, since adsb.fi takes none. The section is saved as
`meta.internet_traffic`; turning it Off keeps your choices
([`configurator/public/internet_traffic.js`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/internet_traffic.js)).

**Traffic data: adsb.fi, https://adsb.fi.** adsb.fi open data is for
personal, non-commercial use only; adsb.lol is open data under the ODbL. Each
provider's terms are yours to accept, and the provider learns the aircraft's
position at every poll.

With its next `pyefis-data config-pull --maintenance`, each paired display
turns on FIX-Gateway's `tfcnet` plugin with these settings, or turns it off
again. A display whose FIX-Gateway runs the stratux plugin with traffic on
refuses: there is one traffic source per aircraft. See
[[Pairing and Config Delivery]].

### Performance

The **Performance** card holds twelve numbers for in-flight features. Every
field is optional: blank means unset, and none has a default. Take each from
the POH, or from flight testing for an experimental amateur-built aircraft.
They are saved as `meta.performance` in the profile
([`configurator/src/aircraft_profile.ts`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/src/aircraft_profile.ts)).

| Field | Key | Unit |
|---|---|---|
| Best-glide speed, clean | `best_glide_kt` | Entered in the airspeed entry unit, stored in knots |
| Glide ratio, clean | `glide_ratio` | N, for N:1 |
| Glide arrival height | `glide_arrival_height_ft` | Feet above the ground, on the way and over the field |
| Glide turn bank | `glide_turn_bank_deg` | Degrees, below 90 |
| Reserve, day VFR | `reserve_day_vfr_min` | Minutes at normal cruise; 14 CFR 91.151(a)(1) is the source of 30 |
| Reserve, night VFR | `reserve_night_vfr_min` | Minutes at normal cruise; 14 CFR 91.151(a)(2) is the source of 45 |
| Reserve, IFR | `reserve_ifr_min` | Minutes at normal cruise; 14 CFR 91.167(a)(3) is the source of 45 |
| Cruise fuel flow | `cruise_ff_gph` | US gallons per hour, your planned figure |
| Cruise true airspeed | `cruise_tas_kt` | Entered in the airspeed entry unit, stored in knots |
| Alternate allowance | `alternate_allowance_gal` | US gallons for a missed approach and the climb out |
| Minimum runway length | `min_runway_ft` | Feet |
| Descent rate | `descent_fpm` | Feet per minute |
| Autopilot maximum descent rate | `ap_max_descent_fpm` | Feet per minute, 2,000 to 2,500 (the low-speed protection descends at up to 2,000); blank keeps the autopilot's 2,500 |
| Autopilot maximum climb rate | `ap_max_climb_fpm` | Feet per minute, 500 to 4,000; blank keeps the autopilot's 4,000 |

The minimum runway length reaches the display: pyEfis dims nearest airports
whose longest runway is shorter. The four glide numbers reach FIX-Gateway's
glide plugin, which draws the engine-out glide ring, an estimate of how far
the aircraft can glide; it draws no ring until all four are set, and adds no
margin. Best-glide speed goes in `aircraft.ini` as `IAS.Vg`, the other three
into FIX-Gateway's preferences (see [[Pairing and Config Delivery]]). The
two cruise numbers reach FIX-Gateway's fuel plugin, which uses them for its
range figures until the flight has settled into cruise; they go together, and
with only one set neither is sent. The reserves, the alternate allowance and
the descent rate are saved with the profile but not yet sent to the display,
and nothing on the display checks a reserve against a rule. A profile saved with the
earlier single Reserve field has that number copied into all three reserves
the next time the page opens it, and the page says so; saving keeps the copy.

### Takeoff trim

The **Takeoff trim** card sets the trim range to set for takeoff, from the POH
or your own flight testing, for pitch, roll and yaw: a low and a high end for
each. Each end is a percent of the trim's travel from neutral to the stop on
that side, -100 to 100: positive is nose up, right wing down and nose right.
Every field is optional; leave an axis blank for no band, as on an axis with
no trim sensor. A trim indicator on the panel (a bar gauge with `bar_style:
trim`) draws the range as a green band, only when both ends are set, so one
end on its own is a warning
([`configurator/public/takeoff_trim.js`](https://github.com/billmallard/makerplane-data/blob/dev/configurator/public/takeoff_trim.js)).

The values are written to `aircraft.ini` as `TRIMP.takeoffLow` and
`TRIMP.takeoffHigh`, and the same on `TRIMR` and `TRIMY`. They need a
FIX-Gateway that has those values: an older one refuses the file, and
config-pull keeps the one installed (below).

## Checks

The form marks problems as you type. Errors show as `Fix before saving: …` and
disable **Save** and **Download**; warnings show as `Check: …` and turn **Save**
amber.

![A speed order error: Vno set to 40 below Vs0, Vs and Vfe; the fields are marked and Save is disabled](images/configurator/aircraft_error.png)

Saving checks the whole profile again on the server:

- **Airspeeds:** `Vs0 ≤ Vs < Vno < Vne ≤ Max`, and `Vs0 ≤ Vfe ≤ Vno`.
- **Every other gauge:** `Min ≤ lowAlarm ≤ lowWarn ≤ highWarn ≤ highAlarm ≤ Max`.
- **Units:** the speed unit is `kt`, `mph` or `kph`; the altimeter unit `inHg` or
  `hPa`.
- **Category:** `fixed_wing` or `rotorcraft`.
- **Performance:** each field set is a number above 0, no other field is
  present, the glide turn bank is below 90 degrees, and the best-glide speed is at least Vs and at most Vno, where
  those are set.
- **Values:** every value is a number.
- **Ownship:** the rules above.
- **Intercom:** stations a whole number from 1 to 8, the mixer one of
  `none`, `icom1` or `xplane`, and the AUX duck, if set, a whole number of dB
  from 10 to 15.
- **Transponder:** the VFR code, if set, four digits, each 0 to 7.
- **Internet traffic:** on or off, the provider `adsb.fi` or `adsb.lol`, the
  radius a whole number of nm from 1 to 250, and the key, if set, up to 256
  letters, digits and `. _ ~ + / = : -`.
- **Takeoff trim:** each end set is -100 to 100, and on each axis with both
  ends set the low end is below the high end.

Every pair of filled-in values in a chain is compared, not just neighbours, so a
blank cannot hide an inversion. A pair is strict when any step between them is
strict: Vs0 against Vno is `<` even though Vs0 against Vs is `≤`. A broken rule
reads like `IAS: Vs (60) must be < Vno (55)`. The server refuses a profile that
breaks one with HTTP 422, and the page shows `not saved:` followed by each rule.

## Templates and import

**Load template…** fills the form from a starting point: **Lycoming O-320**,
**Lycoming O-360** and **Continental O-470** engine groups, or a full **Cessna
170B** example. A template is merged over what is already there, after a
confirmation.

**Import .ini** reads an existing FIX-Gateway `init_data` file, lines of the
form `KEY.aux = number`, and reports how many values it took.

## Versions

Each **Save** adds a new version of the profile and makes it active, after
the check for gauges it would orphan. **Save as draft** adds a version without
changing the active one, so no device's served config changes. Every version
is kept. The page opens the newest save; the header says which version is open
and which one the devices use (`draft v2, devices use v1`, amber while a draft
is open).

**Versions** lists every version with when it was saved. **Open** puts one in
the form (it asks first if the form has unsaved changes), **Diff** shows its
values against the active version's, line by line, and **Activate** makes it
the profile every device in the project is served at its next pull. Activate
runs the same orphaned-gauge check as Save first.

## Getting it to the aircraft

**Download aircraft.ini** writes the profile in FIX-Gateway's own `init_data`
format, with a header naming the project, the profile version and the date:

```ini
# aircraft.ini -- generated by the pyEfis configurator (Aircraft parameters)
# project: Example RV-7  profile v3  2026-11-12
# Values are FIX-database native units. VERIFY AGAINST YOUR POH.
# Install: ~/makerplane/fixgw/config/init_data/aircraft.ini, listed LAST
#          under 'initialization files' in default.yaml.

IAS.Vne = 139
...
```

Comments are `#`, the only comment FIX-Gateway's loader skips. It reads any
other line that holds an `=` as a key.

A paired display installs the same file itself (below). By hand: copy it to
`~/makerplane/fixgw/config/init_data/aircraft.ini` on the aircraft and list it
last under `initialization files` in FIX-Gateway's `default.yaml`.
FIX-Gateway loads init files in order, later ones overriding earlier ones, so
the profile overrides the shipped defaults without changing them. Cylinder
bands are written out for every cylinder (`CHT11`, `CHT12`, ...), and to
`CHTMAX1`/`EGTMAX1` for each limit the profile does not set there itself.

**With config-pull.** The profile's values ride every paired display's pull
as `aircraft.ini` (without the dated header). The boot pull only stages it.
On the ground, `pyefis-data config-pull --maintenance` checks it against the
aircraft's own FIX-Gateway database, installs it and lists it last in
`default.yaml`, and restarts FIX-Gateway, putting the old files back if
FIX-Gateway does not stay up. A key the aircraft's database does not have is
refused, by line, and nothing is installed. Fuel tanks are the exception:
when the file names a tank slot above FIX-Gateway's tank count (`FUELQ5` on
the stock three tanks, say), the install first raises the count to match. It
never lowers it. When the profile has cylinder bands, FIX-Gateway's cylinder
count is set to the profile's cylinders per engine, up or down, so the engine
screens draw one bar per cylinder; an older FIX-Gateway only has it raised,
and the pull says so. See [[Pairing and Config Delivery]].

More rides the same pull outside the file: the **altimeter setting unit**,
which every screen starts in; the **aircraft category**; the **minimum runway
length**; the **cruise numbers**, when both are set; the **ownship
address**; the **intercom**; the **transponder VFR code**; the
**internet traffic** settings, while they are on; the **label and slot of
each tank** a panel gauge is bound to; and the whole profile, written on the
display as `aircraft_profile.json`. See
[[Pairing and Config Delivery]].

## Further reading

- [`docs/canfix_configurator.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/canfix_configurator.md):
  the design and its decisions.
- [`docs/fuel_provider_model.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/fuel_provider_model.md):
  the fuel model.
