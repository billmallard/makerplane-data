<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# Fuel imbalance rules in the aircraft profile (design record)

Status: **ACCEPTED** (Bill, 2026-12-26, on AER-8968: all seven
recommendations in section 13, as written). Written 2026-12-25 as FUELIMB1
(makerplane-data#464, AER-8968, CAP-304). No code. The build is drafted as
rows in section 12, each still waiting on its own promotion. Reviewed by Safety and Compliance (AER-8989, PR
comment 8077675426) and AVIONICS (AER-8991, PR comment 8077714441); their
findings are folded in, and section 15 lists where each landed.

Direction (Bill, 2026-12-25): "we should consider an aircraft profile
addition of max fuel imbalance warning rules. These can be complex or very
simple depending on the aircraft and number of tanks. And we should consider
the rules in gallons or pounds." And, on the example set: "We cannot
accommodate all of these scenarios, especially the flight phase
requirements."

This record extends the FUEL1 tank model (`fuel_provider_model.md`,
`meta.fuel` schema 2). It is the input FUELMM5 (fix-gateway#587) was drafted
without: FUELMM5 carried a list of tank pairs and one limit per pair in
gallons, written into the gateway. Here the limit is the airplane's, typed
once on the aircraft page as the handbook states it.

Sources read for this record, on 2026-12-25: makerplane-data `dev` 8b4f5b0,
fix-gateway `dev` da7b71a8, pyEfis `dev` 11523f04, and maos-workspace
`main` 3c2af99 (the brief `makerplane/briefs/fuel_imbalance_rule_examples.md`,
supplied by Bill in session). Handbook pages are cited in section 2.

## 1. What exists today

| Piece | Where | State |
|---|---|---|
| Tanks | `meta.fuel` schema 2, `configurator/src/fuel_profile.ts` | `id`, `label`, `role`, `slot`, `feeds`, `capacity`, `unusable`, at most 8 tanks. The JSON Schema's `fuel2` object allows other keys (`docs/aircraft_profile.schema.json`, `$defs/fuel2` has no `additionalProperties: false`). |
| Tank values on the bus | fix-gateway `database/misc.yaml`, `FUELQt` | Usable US gallons, `tol` 2000 ms, aux `[Min,Max,lowWarn,lowAlarm,redDepth]` (FUEL1 D2). |
| An imbalance limit | nowhere | Neither the profile nor the gateway holds one. |
| Fuel density | nowhere | No fuel type, no density. Every fuel key is in gallons; "other units and mass are display conversions" (fix-gateway `doc/fuel_keys.md`). |
| The profile on the device | `pyefis_data/config_pull.py`, "The aircraft profile" | Delivered as `aircraft_profile.json` outside maintenance mode. fix-gateway reads it for unusable fuel and re-reads it every 5 s (`src/fixgw/fuel_tanks.py`, `RECHECK_S`), but only for sources that report tank contents (X-Plane, FlightGear). |
| Gateway settings | `config_pull.py`, `fixgw:` block | Glide numbers, `aircraft.ini`, intercom, internet traffic: each staged outside maintenance mode and installed only in it (`config-pull --maintenance`, Bill's ruling on AER-5973, roadmap AVI-CON-4). |
| CAS | fix-gateway `doc/plugins/cas.md` | "CAS has no limit logic of its own. It reads the key's annunciate flag." A line is `LEVEL\|ACK\|ID\|TEXT\|DETAIL`. |
| A tank's own no-data line | `cas.md`, `FUELQ<n>ND` | `FUEL QTY <n> NO DATA`, caution, only for a tank **never written** 30 s after start, and only for tanks listed in `fuel_no_data_tanks`. A sender that fails later raises no CAS line; the gauge's fail state (`xxx`, bad colours) is the cue. |

The last row matters for section 7: the issue's proposal, "the tank's own
no-data message carries it", is true today only for a sender that never
reported. It is not true for one that fails in flight.

## 2. What real limits look like

Every number this record relies on is cited to a manufacturer's flight
manual or an FAA type certificate data sheet, with one government operator's
manual where no manufacturer page was reachable. How each page was read is
stated, because it differs:

- **PDF text**: the PDF was downloaded and its text extracted here.
- **Relayed**: the page was read through manualslib.com, which refuses a
  plain download, by a fetch tool that passes the text through a model. The
  SR22, DA40 p. 2-23 and DA42 lines were seen by two separate fetches, the
  others by one. Check each against the page image before a build relies
  on it.

### 2a. The limits

| Id | Aircraft | Limit, as printed | Document and page | Read |
|---|---|---|---|---|
| SR22 | Cirrus SR22, serials 22-3915 and subsequent | "Maximum Allowable Fuel Imbalance ............. 10.0 U.S. Gallon (37.9 L)" | Cirrus SR22 POH/AFM, P/N 13772-004, Original Issue (01 Feb 2013), section 2, Fuel Limits, p. 2-17 | Relayed. Matches the 10 US gal Bill gave. |
| SR20 | Cirrus SR20 | "Maximum Allowable Fuel Imbalance.......................7.5 U.S. gallons (28.4 L)" | Cirrus SR20 POH/AFM, P/N 11934-005, Reissue A (15 Jan 2020), p. 2-17 | PDF text |
| DA40 | Diamond DA40, standard tanks | "Max. permissible difference between right and left tank: 10 US gal (app. 38 liter)" | Diamond DA 40 AFM, Doc. # 6.01.01-E, Rev. 8, 01-Dec-2010, section 2.14, p. 2-22 | Relayed |
| DA40-LR | Diamond DA40, Long Range Tank | "Max. permissible difference between right and left tank: 8 US gal (app. 30 liter)"; the same page gives "Indicated quantity auxiliary fuel tank: 0 to 9 US gal ... per tank" | Same AFM, p. 2-23 (placard repeated p. 2-26) | Relayed |
| DA42 | Diamond DA42, main and auxiliary tanks | Under Main Tanks: "Max. permissible difference LH/RH: 5.0 US gal (18.9 liter)". The Auxiliary Tanks rows (2 x 13.2 US gal usable) carry no difference limit. | Diamond DA 42 AFM, Doc. No. 7.01.05-E, Rev. 8, 15-Dec-2017, section 2.14, p. 2-26 | Relayed |
| C-12 | US Army C-12R/T3/F3 (King Air 200/B200 family) | "Maximum allowable fuel imbalance is 1000 pounds." | TM 1-1510-225-10, para 5-10.b, p. 5-10 | Relayed (tpub.com copy). A government operator's manual, not a Beechcraft POH. |
| VIKING | Bellanca 17-30/17-31 | **No imbalance limit** in the data sheet. Auxiliary tanks placarded "use in level flight only" (items 104-106, 112, 113). | FAA TCDS 1A3, Rev. 40, 5 Mar 2024, NOTE 2, pp. 18-19 of 19 | PDF text, all 19 pages. TCDS A18CE was not read. |

Not found: a primary page for any tip-tank airplane (Learjet, Cheyenne,
MU-2, Cessna twins); a light-aircraft limit stated as a fraction of a tank
("1/4 tank" appears only in forum snippets, and not on the SR20 or SR22
page); a light-aircraft limit that varies with the quantity in the heavier
tank; any limit stated as a moment (section 6). The search was not
exhaustive.

### 2b. Corrections to the example brief

- **C400 (Columbia 400, 10 US gal):** the brief rates it High, citing
  `x-aviation.com/downloads/C400_POH.pdf`. That file's title page reads
  "Designed Exclusively for X-Plane by Laminar Research" (JGX-Designs,
  Rev. 101002-01): it is a simulator add-on's manual, not the
  manufacturer's. The figure may be right, but it is not cited here. The
  SR22 serves as the simple baseline instead.
- **VIKING-EARLY:** the brief's "limit unknown" stands for TCDS 1A3. The
  brief's own placard detail is confirmed (item 113: "Left auxiliary tank 17
  gal. - use in level flight only ...").
- The A320, 727, 737NG and MU-2 rows stay secondary. They are used below only
  for their shapes, as the brief intends.

### 2c. What a certified display already does with one of these limits

The SR20 handbook documents Cirrus's own imbalance annunciation, which is
the nearest thing to a precedent for this record. P/N 11934-005, p. 7-46
(PDF text):

> "A white Advisory message is generated when the imbalance between tanks is
> greater than 5.5 gallons. An amber Caution message is generated when the
> imbalance between tanks is greater than 7.5 gallons. A red Warning message
> is generated when the imbalance between tanks is greater than 9.5
> gallons."

And for each, "message will remain until sensed imbalance is less than" the
same figure (pp. 3-25, 3A-10, 3A-11). Three things follow:

- the **caution sits exactly at the handbook limit** (7.5 gal, p. 2-17), with
  "greater than", so exactly at the limit is within it;
- an advisory leads the limit by 2 gal and a warning trails it by 2 gal;
- the handbook states no time delay and no clear margin. Whatever filtering
  the avionics does is not in the handbook.

Section 10 recommends the caution at the limit and leaves the lead and trail
lines as a later option (D2).

### 2d. Each example in the proposed schema

Tank ids are shortened to the label for reading (`"L"` for the tank whose
label is `L`); in a real profile they are generated ids. `fluid` is shown
only where a rule needs it.

```json
// SR22: the one-line case
{"id": "ib_1", "a": ["L"], "b": ["R"], "state": "limit",
 "limit": {"value": 10.0, "unit": "gal_us"},
 "source": "Cirrus SR22 POH P/N 13772-004, p. 2-17"}

// SR20
{"id": "ib_1", "a": ["L"], "b": ["R"], "state": "limit",
 "limit": {"value": 7.5, "unit": "gal_us"},
 "source": "Cirrus SR20 POH P/N 11934-005 Reissue A, p. 2-17"}

// DA40, standard tanks
{"id": "ib_1", "a": ["LH"], "b": ["RH"], "state": "limit",
 "limit": {"value": 10, "unit": "gal_us"},
 "source": "DA 40 AFM 6.01.01-E Rev. 8, p. 2-22"}

// DA40 Long Range Tank, where the installation has a sender for each
// main and auxiliary section, so each side is two profile tanks. Whether
// the limit applies to the sum per side is the reading of "difference
// between right and left tank" for a tank that has two sections: an
// inference, so the owner confirms it from the airplane.
{"id": "ib_1", "a": ["LH MAIN", "LH AUX"], "b": ["RH MAIN", "RH AUX"],
 "state": "limit", "limit": {"value": 8, "unit": "gal_us"},
 "label": "LH / RH", "source": "DA 40 AFM 6.01.01-E Rev. 8, p. 2-23"}

// DA42: four tanks, one rule. The auxiliary tanks are in no rule, because
// the handbook sets no limit on them.
{"id": "ib_1", "a": ["L MAIN"], "b": ["R MAIN"], "state": "limit",
 "limit": {"value": 5.0, "unit": "gal_us"},
 "source": "DA 42 AFM 7.01.05-E Rev. 8, p. 2-26"}

// C-12 / King Air 200 family, in pounds: jet fuel, density from the
// handbook's own weight and balance section (the figure below is a
// placeholder for the owner's).
"fluid": {"type": "jet", "lb_per_gal": 6.7, "source": "<handbook W&B page>"},
{"id": "ib_1", "a": ["L WING"], "b": ["R WING"], "state": "limit",
 "limit": {"value": 1000, "unit": "lb"},
 "source": "TM 1-1510-225-10 para 5-10.b, p. 5-10"}
// compiles to limit_gal = 1000 / 6.7 = 149.3

// Bellanca Viking: no limit in the data sheet, no handbook to hand
{"id": "ib_1", "a": ["L MAIN", "L AUX"], "b": ["R MAIN", "R AUX"],
 "state": "unknown", "source": "TCDS 1A3 Rev. 40: none stated"}

// A handbook that says outright there is no limit
{"id": "ib_1", "a": ["L"], "b": ["R"], "state": "none",
 "source": "<handbook section 2 page>"}

// Shapes from the brief's secondary rows, each recorded, none evaluated:
{"id": "ib_1", "a": ["L INNER"], "b": ["R INNER"], "state": "not_covered",
 "note": "Limit varies with the heavier inner tank's quantity (A320 shape)"}
{"id": "ib_2", "a": ["L OUTER"], "b": ["R OUTER"], "state": "not_covered",
 "note": "Allowed only if the inner tanks offset it (A320 outer shape)"}
{"id": "ib_1", "a": ["L TIP"], "b": ["R TIP"], "state": "not_covered",
 "note": "Max quantity in each tip for landing (MU-2 shape)"}
```

The constant 727 No. 1 / No. 3 limit (1,000 lb) is a plain `limit` rule in
`lb` whose sides leave out tank No. 2, the same form as the DA42's. The
737NG's random-imbalance limit is too; its planned limit and its
centre-tank condition are `not_covered`.

### 2e. Test cases

Each follows from a row above, at default `delay_s` and `clear_pct`, with
every tank valid and the condition held for the delay.

| Rule | Input (contents) | Expected |
|---|---|---|
| SR22 | L 30.0, R 40.0 gal | Not raised: exactly at 10.0 is within it |
| SR22 | L 6.1, R 16.1 gal | Not raised: 10.0 at 0.01 gal resolution (a plain float compare gives 10.000000000000002) |
| SR22 | L 30.0, R 40.1 gal | Raised |
| SR22 | Raised, then L 31.0, R 40.0 (9.0) | Clears: at or below 90 % of 10.0 |
| SR22 | Raised, then L 30.5, R 40.0 (9.5) | Holds raised: between the thresholds |
| SR22 | L 30.0, R 40.1 for 59 s, then 9.0 | Never raised |
| DA40-LR | LH MAIN 20, LH AUX 9, RH MAIN 20, RH AUX 0 (29 vs 20) | Raised: 9 > 8 |
| DA40-LR | LH AUX failed, anything else | Not raised, "not evaluable" bit set |
| DA42 | L MAIN 20, R MAIN 25, L AUX 0, R AUX 13 | Not raised: 5.0 is within it; the auxiliaries are in no rule |
| C-12 | L 120 gal, R 270 gal at 6.7 lb/gal (1005 lb) | Raised: 150 > 149.3 gal |
| VIKING | Any | Nothing evaluated; the aircraft page shows "limit unknown" |

## 3. The rule shape

A **rule** compares two **sides**. A side is one tank, or the sum of several.
The rule holds a constant limit on the difference between the two sides'
contents, in the unit the handbook uses, and the place in the handbook it
came from. That is the whole of what is evaluated.

| Shape | Verdict | Why |
|---|---|---|
| Constant limit between two tanks (SR22, SR20, DA40, DA42, C-12; 727 No. 1/No. 3) | **In** | The common case. One line in the editor. |
| Constant limit between two summed groups (left main + left tip against right main + right tip) | **In** | Same comparison over sums. Needed for any airplane with tip or auxiliary tanks that the handbook treats as one side. |
| The unit and source with each rule | **In** | The owner types the number the handbook prints, so it can be checked against the page. |
| "Unknown" (no limit found), distinct from "no limit stated" and from zero | **In**, as a rule state | Section 3a. |
| A rule the profile cannot express | **In**, as a rule state, `not_covered`, with the owner's note | Section 3a. The owner has a way to record it instead of a simplified number, and the editor asks (section 11). The schema cannot tell a real constant from a simplified one. |
| Limit interpolated from the heavier tank's quantity (A320 inner tanks) | **Out** for the first build; recorded as `not_covered` | Section 3b. |
| Maximum quantity per tank (MU-2 tips at landing) | **Out**; recorded as `not_covered` | Section 3b. |
| Limit that changes with flight phase (A320 takeoff vs flight) | **Out** (Bill) | Needs a phase on the bus the stack does not have, and a wrong phase silently moves the limit. |
| Limit that depends on other tanks (A320 outer tanks, 737NG centre tank) | **Out** | A condition over a third quantity; every case found is transport category. |
| Planned against actual limits (737NG) | **Out** | Dispatch planning, not something a display monitors. |
| Tank use restricted by flight condition (early Viking auxiliaries, level flight only) | **Out** | A placard about use, not a quantity limit. The checklist is the place for it. |
| Fuel-feed procedures (727 centre tank) | **Out** | Procedure, not a limit; and selector advice is out of scope. |

### 3a. Rule states

Each rule has a `state`:

- `limit`: the handbook states a constant limit. The rule is evaluated.
- `none`: the handbook says there is no limit, or the owner has read the
  limitations section and found none stated. Nothing is evaluated. This is a
  positive statement, with a source, and the aircraft page shows it as "no
  limit stated in <source>", never as a bare "no limit", which reads as
  "imbalance does not matter on this airplane".
- `unknown`: no handbook was available, or the owner could not tell (the early
  Viking). Nothing is evaluated, and the aircraft page says so in amber:
  "imbalance not monitored: limit unknown".
- `not_covered`: the handbook has a rule this schema cannot express. The owner
  writes what it says in `note`. Nothing is evaluated, and the aircraft page
  says "imbalance not monitored: the handbook rule is not supported", with the
  note.

A limit of zero is refused, not stored. A zero limit would fire on any
sender noise, and "planned imbalance must be zero" (737NG) is a dispatch rule.
An aircraft with no `imbalance` object has not been set up; the aircraft page
shows "no imbalance rule" as a plain note on an aircraft with two or more
tanks. That is a third distinct state from `none` and `unknown`, and it needs
no stored value.

Nothing ships a limit for any airplane. The owner types it from the handbook.

### 3b. Why the two "weigh" shapes are out for now

**Interpolated limits.** The only cited case is the A320 inner tanks, from a
secondary source, and section 2 found no light-aircraft handbook that uses
one. A table needs an editor of its own, a rule for outside the table (the
A320 "no limit below 2,250 kg" is itself an `unknown`-like hole), and tests
for each segment. The schema leaves room: `limit` is an object, so a later
`{table: [[q, l], ...], unit}` form adds a key and changes nothing stored. If
an owner's handbook has one, the rule is `not_covered` until then.

**A maximum quantity per tank.** The cited case (MU-2, 400 lb in each tip for
landing) depends on flight phase, which is out. Without the phase, a
per-tank maximum is exceeded only by fuelling, and the tank's own `Max` and
the gauge already show a full tank. Record it as `not_covered`.

## 4. The profile schema

`meta.fuel` stays **schema 2**. The two new keys are optional, and the
existing `fuel2` schema already accepts them. A bump to 3 would make
fix-gateway's `profile_tanks` (`fuel_tanks.py`, `fuel.get("schema") != 2`)
stop reading unusable fuel from every new profile, for no gain.

```json
"fuel": {
  "schema": 2,
  "tanks": [
    {"id": "tk_7f3a", "label": "L MAIN", "role": "main", "slot": 1,
     "feeds": [{"to": "engine", "n": 1}], "capacity": 46.0, "unusable": 1.0},
    {"id": "tk_9b21", "label": "R MAIN", "role": "main", "slot": 2,
     "feeds": [{"to": "engine", "n": 1}], "capacity": 46.0, "unusable": 1.0}
  ],
  "fluid": {"type": "avgas", "lb_per_gal": 6.0, "source": "POH 6-4"},
  "imbalance": {
    "rules": [
      {"id": "ib_51c0", "a": ["tk_7f3a"], "b": ["tk_9b21"], "state": "limit",
       "limit": {"value": 10, "unit": "gal_us"},
       "source": "Cirrus SR22 POH P/N 13772-004, p. 2-17"}
    ]
  }
}
```

The limit is the SR22's (section 2a). The tank capacities and the density
are illustrative.

**`fluid`**, once for the fuel system, not inside a rule (WTBAL1, pyEfis#997,
needs the same density for fuel weight):

| Field | Meaning | Rule |
|---|---|---|
| `type` | `avgas`, `mogas`, `jet`, or `other` | Descriptive. Picking `avgas` on the page fills `lb_per_gal` with 6.0 (Pilot's Handbook of Aeronautical Knowledge, ch. 10, the FAA's 2016 chapter file `12_phak_ch10.pdf`, FAA-H-8083-25B, PDF text; p. 10-2: "Gasoline has considerable weight—6 pounds per gallon"; p. 10-7: "aviation gas (AVGAS) weighs 6 pounds per gallon"). The others fill nothing: the owner types the handbook's figure. |
| `lb_per_gal` | Density the conversions use, lb per US gal | Above 0. Required when any rule's unit is a weight; otherwise optional. The page says to use the figure the handbook's weight and balance section uses, so a pound limit converts the way the manufacturer converted it. |
| `source` | Where the figure came from | Free text. |

The density is stored in lb per US gal whatever the rule units are; a kg rule
converts through 0.45359237 kg/lb, a litre rule through 3.785411784 L/US gal.
Those two constants are definitions, not data.

**`imbalance`**:

| Field | Meaning | Rule |
|---|---|---|
| `rules` | The list, at most 8 | Order is display order only. |
| `delay_s` | Seconds the condition must hold before the line raises, and before it clears | Optional, default 60, 10 to 300 (section 8). One value for the aircraft. |
| `clear_pct` | The line clears below `limit` minus this percentage of it | Optional, default 10, 0 to 50 (section 8). |

**A rule**:

| Field | Meaning | Rule |
|---|---|---|
| `id` | Stable identity, made when the rule is created | As a tank id: 1-32 of `[A-Za-z0-9_-]`, unique. |
| `a`, `b` | The two sides: lists of tank **ids** | Each non-empty, every id an existing tank, no tank on both sides, no tank twice. Ids, never slots: rewiring a tank to another `FUELQn` does not touch the rule. |
| `state` | `limit`, `none`, `unknown`, `not_covered` | Section 3a. |
| `limit` | `{value, unit}`, only with `state: limit` | `value` above 0, finite. `unit` one of `gal_us`, `l`, `lb`, `kg`. Stored as typed: never converted in the profile. |
| `source` | The handbook document and page | Required, non-empty, for `limit` and `none`. Optional otherwise. |
| `note` | What the handbook says, in the owner's words | Required for `not_covered`. |
| `label` | The text CAS shows as the line's detail | Optional, at most 20 characters. Default: the sides' tank labels, `+` within a side, ` / ` between (`L MAIN / R MAIN`, `L MAIN+L TIP / R MAIN+R TIP`, the latter cut to 20 by the page with a prompt to type a shorter one). |

No left, centre or right is inferred from a role, a slot or a label, as FUEL1
section 8 requires. The owner says which tanks are on which side.

## 5. Gallons or pounds

- **Stored as the handbook states it**, per rule (`gal_us`, `l`, `lb`, `kg`).
  The aircraft page shows the gallon equivalent beside a weight or litre
  entry ("120 lb = 20.0 US gal at 6.0 lb/gal"), so the owner sees the number
  the airplane will use.
- **Converted once, when the profile is compiled for the device** (section
  9), to US gallons, the unit of every `FUELQn`. The gateway compares gallons
  with gallons and never holds a density.
- **Temperature: not modelled.** Measurement Canada's volume correction
  table for all grades of aviation gasoline (January 2016, density at 15 C
  710 kg/m3, table 54B) gives a factor of 1.0450 at -20 C and 0.9671 at
  40 C: fuel at -20 C is 4.5 % denser than at 15 C. So a pound limit
  converted at a 15 C density lets the gallon difference run up to 4.5 %
  past the true limit in cold fuel before the line raises, 0.45 gal on a
  10 gal equivalent, and raises up to 3.3 % early in hot fuel. That bound
  holds only down to -20 C: the table's slope is about 0.13 % per degree, so
  fuel at -40 C would be about 7 % denser (an extrapolation, not a table
  value). The table is for avgas; the only weight limit in section 2a, the
  C-12's, is turbine fuel, whose coefficient differs. A limit stated in
  gallons or litres has no temperature error at all. Temperature is not the
  largest error in any case: section 8a is. If Bill wants the
  conservative side, the compile can add 4.5 % to the density for weight
  rules only; I do not recommend it (D4), because it makes the converted
  figure disagree with the handbook's own conversion, which uses one
  density.
- **The message shows no number.** The CAS line is `FUEL IMBALANCE` with the
  rule's label as detail. The pilot's next move is to read the two gauges,
  which are in gallons; a line in pounds beside gauges in gallons would ask
  for a conversion in flight. So the unit question does not reach the glass
  at all (D3).

## 6. Weight and arm

**Out.** Every limit section 2 found is a quantity, by volume or weight,
between two tanks or sides. None is a moment, so none needs tip fuel to
count for more than inboard fuel. A tip tank's fuel does produce more rolling
moment per pound, which is presumably why handbooks that have tips limit the
tips on their own, and the summed-group rule covers that only as far as the
handbook does. A handbook that states a lateral moment limit is
`not_covered`. WTBAL1 brings arms into the profile (longitudinal, for the
envelope); a lateral arm per tank can be added there if a real moment limit
turns up.

## 7. Bad data

A side's quantity is the sum of its tanks' **contents**: `FUELQn` (usable)
plus that tank's `unusable` from the profile. The handbook's limit is on the
fuel in the tanks. When both sides hold the same unusable fuel the result is
the same as differencing usable fuel; when they do not, contents is the
physical imbalance.

A rule is **evaluable** only when every tank on both sides has been written
since the gateway started and is not `old`, `bad` or `fail`. A rule that is
not evaluable:

- raises nothing, and drops any line it had raised;
- resets its delay timer, so it needs a full `delay_s` of good data to raise;
- sets its bit in the "not evaluable" half of the key (section 10). That
  bit is for logs, tests and any later page; **nothing shows it to the
  pilot**. The pilot's cue is the tank's own line, below.

Why silent rather than its own line: a sum with one tank missing, counted as
zero, is a false imbalance as often as a hidden one. And a second CAS line
for one failed sender doubles the alert for one fault. The cue for the
failed tank is the tank's own:

- a sender that **never reported** raises `FUEL QTY <n> NO DATA` when its tank
  is listed in `fuel_no_data_tanks`. The build should list every tank a rule
  names there (row IMB3), so that case is never silent;
- a sender that **fails in flight** (written, then old, bad or failed)
  raises no CAS line today. Its gauge shows the failed state, and **imbalance
  monitoring is lost without annunciation**. Safety and Compliance's
  mechanism (R1): once the caution exists, a pilot can stop timing tank
  changes and wait for it; the sender on the tank in use fails; nothing
  raises; the tank runs dry with fuel on the other side, the accident this
  feature is meant to prevent. So the fix is a dependency of the build, not
  an open note: row IMB4 extends the tank's own line to a sender that was
  written and has been old, bad or failed for 30 s (`FUEL QTY <n> FAIL`,
  caution, for listed tanks). That one line covers both the gauge and the
  lost monitoring, and IMB3 does not ship without it.

**The evaluator stopping.** `FUELIMB` goes `old` 2 s after the plugin stops
writing it. Nothing shows that to the pilot either, and this record does not
propose a line for it: it is an accepted silent loss of a supplementary cue,
recorded for the FHA row Safety and Compliance adds when IMB3 is built. The
gauges, the totalizer and timed tank changes remain, as before the feature.

**A simulator coupling (AVIONICS).** On a simulator source, `fuel_tanks.py`
subtracts unusable fuel from the live `aircraft_profile.json`, while the
evaluator adds back the `unusable_gal` installed in maintenance mode. A pull
in flight that changes a tank's unusable fuel leaves that side's contents
off by the change until the next maintenance install. It affects simulators
only and needs no change. A real tank source must never take up that live
re-read for a value an alert limit depends on.

A tank that is **not fitted** cannot appear in a rule: the rule names tank
ids, and a tank not in the profile is refused (section 11).

## 8. Nuisance

Imbalance builds slowly. Running one tank at 15 gal/hr opens a difference of
1 gal in 4 minutes, so a rule that waits 60 s before it raises is at most
0.25 gal late, short of a leak. What moves quickly is the reading: fuel
sloshes outboard in a turn and to the low wing in a sideslip, and a float
sender follows it for seconds to a minute (FUELMM1 noted the slip case and
left it to this record). So:

- **Raise** when the difference has stayed **above** the limit for `delay_s`
  (default 60 s). Exactly at the limit is within it: the brief's 727 case,
  9,000 and 10,000 lb against a 1,000 lb limit, is "allowed".
- **Clear** when the difference has stayed at or below `limit * (1 -
  clear_pct / 100)` (default 90 % of the limit) for `delay_s`. Between the
  two, the state holds. This stops a difference sitting on the limit from
  chattering the line.
- **No filtering of `FUELQn` itself.** The delay is on the decision, not the
  value, so the gauges and the rule read the same numbers.
- **Compare at a stated resolution: 0.01 gal.** Each side's sum, the
  difference, `limit_gal` and `clear_gal` are rounded to 0.01 gal before
  comparing (AVIONICS). A plain `diff > limit` breaks "exactly at the limit
  is within it" for ordinary readings: 16.1 - 6.1 is 10.000000000000002 in
  binary floating point, so a 10.0 limit would raise. AVIONICS counted 40
  such pairs among tenth-of-a-gallon readings from 0.0 to 49.9; the 30.0 /
  40.0 case in section 2e is exact and would hide the bug, so 2e now carries
  6.1 / 16.1 as well.
- **A gateway restart resets the timers**, so a raised rule needs a full
  `delay_s` of good data to raise again. That is intended.

What the pilot sees after correcting: with the default 90 % clear, the line
stays up for about 5 minutes after the tank change, 4 minutes for a 10 gal
limit to come down to 9 gal at 0.25 gal/min, plus the 60 s delay. That is
expected, not a fault.

The SR20 handbook states neither a delay nor a margin for its own line: it
raises above the figure and clears below the same figure (section 2c).
Whatever its avionics filter is not published, so these numbers are
reasoned, not copied. The defaults are a recommendation for Bill (D5). A
per-rule delay was considered and left out: the noise is the senders' and
the airframe's, the same for every pair. A long slip, or a twin on one engine
with sideslip, can hold a false reading past 60 s; that is a nuisance, not a
hazard (Safety and Compliance). A `FUELQ` log through a sustained slip on
real senders would settle the 60 s; it is worth a field row later, not a
gate.

### 8a. The caution is at the measured limit

The rule compares what the senders read. The error that matters is the
error of the measured difference, the sum of two senders' errors, and no
figure for it is known here: "Aircraft certification rules require accuracy
in fuel gauges only when they read 'empty.' Any reading other than 'empty'
should be verified" (FAA-H-8083-25C, ch. 7, p. 7-26, as quoted by Safety and
Compliance; not re-read for this record). So the true difference can pass
the handbook limit by up to the combined sender error before the line
raises. On a 5 gal limit (DA42) even modest errors are a large fraction of
it. The mitigation, if a measured sender error turns out to be large, is an
advisory lead ahead of the limit, as Cirrus has (section 2c); it is not in
the first build.

## 9. Delivery: the `fixgw:` block, compiled, installed on the ground

Two candidates:

1. **Read the rules from `aircraft_profile.json`**, which fix-gateway already
   parses (`fuel_tanks.py`). No new delivery. But that file is installed
   outside maintenance mode, and the gateway re-reads it every 5 s. A pull
   in flight would change an alert limit while the airplane is flying, and
   the gateway would have to resolve ids to slots and convert units itself.
2. **A compiled `fuel_imbalance` entry in the `fixgw:` block**, staged
   outside maintenance mode and installed only in it, as `aircraft.ini`, the
   glide numbers, the intercom and internet traffic are.

**Recommendation: 2.** An imbalance limit is an alert limit, the same kind of
value as the `aircraft.ini` bands, and those change only on the ground (Bill's
ruling on AER-5973). The Worker compiles the rules when it serves the config,
so the gateway gets only what it needs: slots, gallons, the unusable fuel to
add back, and the detail text. The profile stays the one source; the compiled
form is a derivative, as `aircraft.ini` is.

```yaml
fixgw:
  fuel_imbalance:
    delay_s: 60
    rules:
      - n: 1
        detail: "L MAIN / R MAIN"
        a: [{slot: 1, unusable_gal: 1.0}]
        b: [{slot: 2, unusable_gal: 1.0}]
        limit_gal: 10.0
        clear_gal: 9.0
        source: "10 gal_us, Cirrus SR22 POH P/N 13772-004, p. 2-17"
```

- Only rules with `state: limit` compile. `n` is the rule's 1-based position
  among them, which is its bit and its CAS id; it is reassigned on each
  compile, and the gateway reads it only at start.
- A weight or litre limit is converted with `fluid.lb_per_gal` (section 5);
  `source` keeps the typed value and unit for the log.
- No rules, or no `imbalance` object: the entry is absent, and config-pull
  removes what it wrote, as for the other `fixgw:` entries.
- **Where it lands (AVIONICS's choice, section 9 of their review):**
  `connections/fuel_imbalance.yaml.custom`, owned whole by config-pull, as
  the internet-traffic overlay is (TFCNET7): staged outside maintenance
  mode, installed only in it, snapshotted and put back on rollback, removed
  when the profile has no rules. Before installing, config-pull asks the
  device's own fix-gateway whether it has the plugin; an older gateway gets
  a skip and a message, not a file nothing reads. A marked block in
  `preferences.yaml.custom` does not fit: those are top-level scalars edited
  as text, not a nested list.
- **Who reads it:** a new plugin, `fixgw.plugins.fuel_imbalance`, the only
  writer of `FUELIMB`, with its own enable flag shipped **true**. With no
  rules it does nothing. It is not part of `fuel` (which loads only under
  `FUEL: true`, and `FUEL: false` ships) or `compute` (whose function list an
  overlay would replace whole). So an airplane with tank senders and no flow
  sender still gets the line.
- **CAS reads the same file**, through a new option such as
  `fuel_imbalance_config`, and builds one `FUELIMB<n>` entry per rule with
  that rule's detail, as it builds `FUELQ<n>ND` from `fuel_no_data_tanks`
  today. It also treats each rule's slots as listed in `fuel_no_data_tanks`,
  as a union with the site's own list. config-pull never writes a
  `cas.yaml.custom` overlay: an overlay list replaces the site's
  `fuel_no_data_tanks` or the shipped `entries` whole.

The 5 s re-read of `aircraft_profile.json` was confirmed by AVIONICS as
simulator-only; section 7 states the one coupling it leaves.

## 10. FIX key and CAS line

The gateway needs to tell CAS which rule is exceeded. Proposed, for a roadmap
section 9.1 block that AVIONICS carries to Bill:

| Key | Type | Range | tol | Writer | Meaning |
|---|---|---|---|---|---|
| `FUELIMB` | int | 0 to 65535 | 2000 ms | the imbalance evaluator (IMB3) | Bit `n-1`: rule `n` raised. Bit `8+n-1`: rule `n` not evaluable (section 7). Written once a second. |

One key rather than one per rule, because the rule count is per airplane and
the database would otherwise need a new variable (`r` is taken, by the
encoder count). Bits for rules past the compiled count are always 0; with no
rules the key is never written. `FUELSTAT`'s GAP bit is the precedent for a
data-quality fact carried as a value bit. AVIONICS carries the block;
Architecture drafts it under ORG-019 once Bill has ruled on section 13. `tol` turns it `old` when
the evaluator stops, as the fuel computer's keys do.

The CAS catalogue gains `FUELIMB<n>`, `FUEL IMBALANCE`, detail the rule's
label, raised while bit `n-1` is set. Level: **caution** (D2), at the
handbook limit, which is where Cirrus puts its own amber caution (section
2c), and at the limit **as measured** (section 8a). Not a warning: the
condition builds over minutes, and the response is not immediate.

**The response is a cross-check, not a reflex** (Safety and Compliance, R4).
The caution is computed from the same two senders the pilot then reads to
choose a tank. A sender on the low tank that reads high without being
flagged (a stuck float, an open circuit on a sender wired to read full) makes
an apparent imbalance; selecting the tank the gauge shows as fuller then
selects the nearly empty one. And a stuck sender on the tank in use holds the
difference steady while that tank drains, so nothing raises. The line is
supplementary: before selecting, cross-check fuel used and time on each tank
against the gauges. Checklist wording is the owner's POH; this record only
declines to describe the response as a tank selection. Safety and
Compliance adds both mechanisms to the FHA when IMB3 is built. Cirrus's white advisory
2 gal before the limit and red warning 2 gal past it are not proposed for the
first build. Either can be added later as an optional per-rule `lead` or
`trail` quantity without changing anything stored.

CAS reads a value bit, not an annunciate flag. Today `value:` takes only
`< <= == != > >=` (`cas.py` `OPERATORS`), so `FUELIMB & 1` is refused. IMB3
adds an `&` operator, true when the result is non-zero, refused on a non-int
key, with its own test. FUELMM5's own Architecture line already allowed "a
CAS `value:` entry".

## 11. The editor

**One line for the simple case.** On the aircraft page's Fuel card, under the
tanks: "Imbalance". With exactly two tanks and no rule, it shows one empty
row prefilled with those two tanks:

```
[L MAIN v]  vs  [R MAIN v]   max [ 10 ] [US gal v]   source [POH 2-17      ]   [limit v]
```

The SR22 is that row, filled in. A summed side is the same row with a
multi-select (chips) in place of a single tank. "Add rule" adds a row. The
state select at the end offers `limit`, `no limit stated`, `unknown`, `not
supported`; the last swaps the number for a note box.

**The question at the number** (Safety and Compliance, R2). The row opens on
`limit`, so the easy path is to type a number. When the owner first types a
value, the page shows beside the row: "Is this one fixed number in the
handbook, the same in every phase of flight and at every fuel load, with no
condition on another tank? If not, choose 'not supported' and copy what it
says." The required `source` makes the owner open the page; this sentence is
the other half.

**Validation**, client and server alike, as the FUEL1 checks are
(`fuelCheck` and its copy in `aircraft.html`, held equal by
`test/fuel_profile.test.mjs`). Errors refuse the save with a 422:

- a side empty, a tank on both sides, a tank twice, an id that is not a tank;
- two rules with the same two sides (in either order);
- `state: limit` without a value above 0, or with a unit outside the four;
- a weight unit with no `fluid.lb_per_gal`;
- `state: limit` or `none` without a source; `not_covered` without a note;
- more than 8 rules; a `label` over 20 characters; `delay_s` or `clear_pct`
  out of range.

Warnings, shown and saved:

- a limit at or above the smaller side's whole capacity: it can never raise;
- a fluid density outside 5.0 to 7.5 lb/gal (a typo check, not a judgement
  of the fuel);
- two or more tanks and no rule: "imbalance not monitored".

**Removing a tank a rule names.** The tank's Remove asks first, listing the
rules: "L TIP is in 1 imbalance rule (L MAIN+L TIP / R MAIN+R TIP). Remove the
tank and the rule?" Cancel keeps both. The rule is removed, never edited:
taking a tank out of a summed side changes what the limit means, and the
handbook number no longer applies to the smaller sum. The save also refuses
a rule that names a missing tank, so a hand-edited or API-saved profile
cannot hold one. A rewire (new `slot`) does not touch the rule.

**The twin.** The editor's CAS preview is not affected: it draws lines from
the catalogue, and the condition needs live tank values.

## 12. The build, as rows

Each row is one repo and one PR. None is promoted until Bill has read this.

They are drafted in the workspace backlog as FUELIMB2 (IMB1), FUELIMB3 (IMB2)
and FUELIMB4 (IMB4), each `needs-Bill`. IMB3 is FUELMM5 itself
(fix-gateway#587), rewritten as section 14 says.

| Row | Size | Repo | What | Depends on |
|---|---|---|---|---|
| IMB1 | M | makerplane-data | `meta.fuel.fluid` and `meta.fuel.imbalance` in the profile: JSON Schema, `fuelCheck` (both copies), the Fuel card's rows, the tank-removal prompt, the fixture cases. Tests include each section 2 example as a valid profile, and the refusal of a rule naming a removed tank. | D1 |
| IMB2 | S | makerplane-data | The compile into `fixgw: fuel_imbalance` in the served config, and config-pull's staged, maintenance-only install of `connections/fuel_imbalance.yaml.custom` with the capability check, removal and rollback. | IMB1, IMB3 |
| IMB3 | S | fix-gateway | FUELMM5, rewritten (section 14): the `fuel_imbalance` plugin, `FUELIMB`, CAS's `&` operator and its entries and no-data tanks built from the same file. Applying the rewrite to fix-gateway#587 is AER-8997 (AVIONICS). | 9.1 block, D2, IMB4 |
| IMB4 | S | fix-gateway | (D7) A listed tank written and then old, bad or failed for 30 s raises `FUEL QTY <n> FAIL`, caution (section 7, Safety and Compliance R1). Owner AVIONICS. IMB3 does not ship before it. | D7 |

## 13. Decisions (accepted by Bill, 2026-12-26)

Bill accepted each recommendation below as written.

- **D1: the rule shape** of section 3: constant limits between two tanks or
  two summed sides, four states, and the rest recorded as `not_covered`. I
  recommend it: it covers every light-aircraft limit section 2 found, and
  says plainly what it does not cover.
- **D2: the line**, `FUEL IMBALANCE` as a caution at the handbook limit,
  detail the two sides. I recommend one caution, as Cirrus raises its amber
  line at the limit; its advisory and warning tiers can follow. The line
  raises at the limit as the senders measure it, which can be late by their
  combined error (section 8a); an advisory lead is the mitigation if that
  error proves large. Whether it is worth a line at all was already yours
  on FUELMM5.
- **D3: no number on the line.** I recommend it, because the gauges are the
  number and they are in gallons.
- **D4: temperature not modelled** for weight limits. I recommend it: the
  error is under half a gallon on a 10 gal equivalent, from -20 C to 40 C, and smaller than the senders' own.
- **D5: 60 s delay and a 10 % clear margin**, owner-adjustable within 10 to
  300 s and 0 to 50 %.
- **D6: delivery through the `fixgw:` block, installed on the ground only**
  (section 9). I recommend it, because a limit should not change in flight.
- **D7: a new tank line, `FUEL QTY <n> FAIL`**, caution, for a listed tank
  whose sender was written and has been old, bad or failed for 30 s (row
  IMB4), shipped before the imbalance line. I recommend it, because
  otherwise a sender failing in flight silently ends the imbalance
  monitoring a pilot may have come to rely on (section 7). It is a new
  safety cue, so it is yours.

## 14. FUELMM5, rewritten to consume the rules

The text below replaces FUELMM5's definition of done and Architecture once
Bill has ruled on section 13. It is AVIONICS's item, in fix-gateway; this
record proposes it, and AVIONICS applies it.

> Definition of done:
> - `fixgw.plugins.fuel_imbalance` reads `connections/fuel_imbalance.yaml`
>   (+ `.custom`), the compiled rules (makerplane-data
>   `docs/fuel_imbalance_rules.md` section 9), at start; with none, it writes
>   nothing and raises nothing. Its enable flag ships true.
> - "Written since start" means CAS's `seen()`: a plugin made the write, or
>   it came after start. A value from an ini file is not a reading.
> - A rule naming a slot with no `FUELQn` key is refused at start and logged
>   by name; its not-evaluable bit stays set and the other rules run. A
>   malformed file is logged and nothing is written, never a crash.
> - Sums, difference and thresholds are compared at 0.01 gal.
> - Each side's contents is the sum of `FUELQn + unusable_gal` over its
>   slots. A rule raises after the difference stays above `limit_gal` for
>   `delay_s`, and clears after it stays at or below `clear_gal` for
>   `delay_s`. A rule with any tank unwritten, old, bad or failed raises
>   nothing, drops a raised line, restarts its timer and sets its "not
>   evaluable" bit.
> - `FUELIMB` (roadmap 9.1 block) carries both halves; CAS shows
>   `FUELIMB<n>` `FUEL IMBALANCE`, caution, detail from the rule.
> - CAS builds `FUELIMB<n>` (`value: FUELIMB & 2^(n-1)`, caution, detail
>   the rule's) and treats each rule's slots as listed in
>   `fuel_no_data_tanks`, from the same compiled file, as a union with the
>   site's list; `value:` gains `&`, int keys only.
> - A gateway restart resets the timers.
> - Tests: raised, held between the thresholds, cleared; exactly at the limit
>   not raised, including the non-exact pair 6.1 / 16.1 against 10.0; silent
>   and flagged when one tank of a summed side fails; runs with `FUEL:
>   false`; each section 2 example as a fixture.
>
> Architecture: the evaluator is not the fuel computer and does not need it
> enabled. It never reads `aircraft_profile.json`; the compiled entry is
> installed in maintenance mode only.
>
> Depends on IMB4: a sender that fails in flight raises `FUEL QTY <n>
> FAIL`. Until IMB4 lands, imbalance monitoring is lost without annunciation
> when a sender fails in flight, so this item does not ship before it.

## 15. Review findings and where they landed

| Finding | From | Where |
|---|---|---|
| R1: a sender failing in flight loses imbalance monitoring with no line | Safety and Compliance | Section 7, row IMB4, section 14 "Depends on IMB4" |
| R1: name a reader for the not-evaluable bit and for `FUELIMB` going old | Safety and Compliance | Section 7: logs and tests; an accepted silent loss, for the FHA |
| R2: the states allow an honest record but do not prevent a simplified number | Safety and Compliance | Section 3 table reworded; section 11 "The question at the number"; `none` shown with its source |
| R3: the error budget compared the wrong terms | Safety and Compliance | Sections 5 and 8a; D2 and D4 |
| R4: the caution directs a tank selection from the same senders | Safety and Compliance | Section 10, "The response is a cross-check" |
| 5-minute clear after a correction | Safety and Compliance | Section 8 |
| Plugin, file and CAS wiring | AVIONICS | Section 9, rows IMB2 and IMB3, section 14 |
| CAS `value:` needs `&` | AVIONICS | Section 10, section 14 |
| `r` is the encoder count | AVIONICS | Section 10 |
| Float comparison at the limit | AVIONICS | Section 8 (0.01 gal), section 2e, section 14 |
| Restart resets timers; a slot with no key; `seen()` | AVIONICS | Sections 8 and 14 |
| Simulator coupling of the 5 s re-read | AVIONICS | Section 7 |
