# The hangar write path: decision brief (WEB3)

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

**Status: BRIEF 2026-12-10 (WEB3, AER-7735, makerplane-data#333).** A decision
brief for Bill. Nothing is built. No auth scheme and no sync rule is chosen
here: both are recommended and left for Bill (sections 2 and 4.3). It follows
the product spike `makerplane/briefs/aircraft_web_page.md` (section 4) and
Architecture's placement on AER-7626 (register 7.19). Revised 2026-12-11 on
Bill's reading of the 91.411 pitot-static check: there is no idle timeout and
no in-flight guard, and HWP-3 is a residual he accepted (sections 1 and 8).

The question: with no internet in the hangar, how does a builder get a signed
pack, a panel config, or an aircraft-profile change onto the airplane from a
phone or laptop on the aircraft's Wi-Fi, without opening a path by which a
stranger on that Wi-Fi, or a bad file, changes how the airplane starts?

Every code reference below is to makerplane-data `dev` at `b2b6c5c`
(2026-12-10) unless it names another repo.

---

## 0. Recommendations, up front

1. **Maintenance mode is declared by a person, on the panel, and is never
   inferred from a sensor.** It is a state file written by `pyefis-data`, not
   a FIX key. It is shown on the panel for as long as it is held, and it ends
   when someone leaves it or at the next power-up. There is no idle timeout,
   so a pitot-static or transponder check can run in it (section 1; Bill,
   2026-12-11).
2. **A configuration write authenticates with a short code shown on the
   panel** when maintenance mode is declared, typed on the phone. The Wi-Fi
   password alone is not enough, and the pairing `device_token` is the wrong
   credential for this. **This is Bill's decision** (section 2).
3. **Two writes first: a signed pack set handed to `pyefis-data import`, and
   a panel-config file handed to a new `pyefis-data config-install`**, both
   run by a separate maintenance service in makerplane-data that listens only
   while maintenance mode is held. fix-gateway never receives an upload
   (section 3).
4. **Local profile editing comes third.** It edits WEB5's
   `aircraft_profile.json` against WEB5's JSON Schema and the params schema,
   and compiles `aircraft.ini` on the device with a **Python port** of the
   configurator's validator and compiler, held equal to the Worker by a
   shared fixture set. The recommended sync rule: **nothing is merged; the
   cloud never silently overwrites a local edit; a conflict is shown on both
   sides and a person picks.** The rule is **Bill's decision** (section 4).
5. **Outside maintenance mode the read page shows every write control,
   greyed, with the reason and how to declare the mode.** Nothing is hidden,
   and reads and pilot-accepted requests stay ungated (section 5).
6. **Three FHA rows are proposed** for pyEfis
   `docs/safety/fha_avionics_stack.md`: a stranger on the Wi-Fi, a bad
   upload, and maintenance mode left on into flight (section 6).
7. **Eight build rows**, each S or M, plus calibration (puck#17) as a named
   follow-on (section 7).

---

## Ground truth today

What the brief builds on, read from the code:

| What | Where | What it means here |
|---|---|---|
| Offline pack install | `pyefis-data import <dir>` (`pyefis_data/cli.py:439`); the USB udev path (`pyefis_data/systemd/`) | The full trust chain runs on a local directory: manifest signature, per-pack sha256, refusal of an older catalog (CERT3), stage, then atomic swap. Trust comes from the file, not from who handed it over. |
| The notice gate | `_require_acceptance` (`cli.py:70`) | An unattended import proceeds only on a recorded accept. A caller that showed the notice itself passes `--accept-notice`, as the on-device picker does. |
| Config install | `config_pull.install_config(yaml_text, maintenance=...)` (`config_pull.py:1977`) | Snapshots first, installs the panel, and only stages `aircraft.ini` and the intercom change unless `maintenance` is set (`:1447`, `:1883`). |
| Install, restart, roll back | `cmd_config_pull` (`cli.py:785-940`) | All of this lives in the CLI, after the fetch: the CERT17 panel-change record, the fix-gateway restart only in maintenance mode, the pyEfis restart, and a rollback if the new panel crashes pyEfis. `install_config` alone does none of it. |
| Maintenance today | `config-pull --maintenance` (`cli.py:1112`; `config_pull.py:56-70`) | A flag on one invocation: "a person on the ground says so" (Bill's ruling on AER-5973, AVI-CON-4). There is no held state. |
| The `aircraft.ini` check | `_served_ini` and `_ini_bad_line` (`config_pull.py:934-967`); `_INI_LINE` (`:205`) | The sha256 travels inside the same document, so it proves the text arrived whole, not who wrote it. The dialect admits any `KEY[.aux] = <number>` line, including an initial value such as `PITCHSET = 10`. |
| Device credential | `cmd_pair` (`cli.py:610`); `fetch_config` (`config_pull.py:319`) | A bearer token for the cloud, held in `data.yaml`. The Worker keeps only its hash (`configurator/src/db.ts:242`). |
| Panel-change cue | `pyefis_data/panel_change.py` (CERT17) | Any changed panel stays on the Data Status screen until a person acknowledges that exact config hash. |
| Profile validation and compile | `configurator/src/aircraft_profile.ts` (112 lines), `fuel_profile.ts`, `ownship.ts`, `public/intercom.js`; `public/aircraft_ini.js` (62 lines, pure, no imports); `src/device_prefs.ts:84` `deviceFixgw` | Worker and browser only. Nothing on the device can check a profile or compile one. All are AGPL-3.0-or-later. |
| Profile on the device | WEB5, makerplane-data#334, in progress | Delivers `aircraft_profile.json` beside the panel config, with a JSON Schema (`docs/aircraft_profile.schema.json`) and a fixture set shared with the Worker's tests. |

---

## 1. Maintenance mode: entered, shown, left

**A use case it has to support: the ground tests of the pitot-static system
and the transponder.** Under 14 CFR 91.411 a technician runs the pitot-static
system with a test set every 24 calendar months. The 91.413 transponder check
is the same situation. During the check the aircraft is on the ground, the
panel is in maintenance mode, and the panel shows a live indicated airspeed.
The panel can sit for a long time with no write. Bill expects the panel to be
in maintenance mode during this check (2026-12-11).

So maintenance mode gates only the write path. It never changes what the panel
displays, and no sensor reading, airspeed included, enters, ends or restricts
it. A later change that breaks either property breaks this check.

### 1.1 Entered

**Recommendation: on the panel, by a person, with a confirm.** The Data
Status screen (or the system menu) gets a "Declare maintenance mode" control.
pyEfis runs `pyefis-data maintenance enter --via panel`, the same way the Data
Status screen already runs `pyefis-data panel-ack --yes --hash H`. A shell
user can run `pyefis-data maintenance enter` directly.

**Reason.** The gate means "someone is at the airplane, on the ground, and
says so". A control in the cockpit is the closest thing to that. Bill's ruling
on AER-5973 put the gate on a person, not on airspeed, so no sensor fault can
lock a builder out of their own airplane.

Rejected:
- **From the web page itself.** The page is the thing being gated. If it can
  open its own gate, the gate is only the Wi-Fi password (section 2).
- **Inferred from a sensor** (airspeed, ground speed, weight on wheels, engine
  off). A failed sensor would then either lock a builder out or open the
  write path. The issue rules this out.
- **A physical maintenance switch** on a discrete input. It is a good later
  option for an installer who wants one. It needs a FIX key and wiring, so it
  is a contract change. Named, not proposed.

### 1.2 How the state is held

**Recommendation: a state file, not a FIX key.**
`$XDG_STATE_HOME/makerplane/maintenance.json`, written atomically by
`pyefis-data` and carrying who declared it (`panel` or `shell`), when, and
the boot it was declared in. `pyefis-data status --json` gains a `maintenance` block in
`status.json`, so the panel and the read page see it the way they already see
pack currency.

**Reason.** Architecture left this open (AER-7626): if maintenance mode
became a FIX key, that would be a contract change. A key would also be
writable by every netfix client until PROV5 (fix-gateway#322) lands. That is
exactly the hole CERT14 (fix-gateway #164) closed for flight keys. A file that
only `pyefis-data` writes keeps the gate off the bus entirely.

`config-pull` should treat a held maintenance mode as `--maintenance` (build
row HWP1), so there is one notion of maintenance, not two.

**What this does not cover.** If the hub and the display become separate
boxes, the state file sits on the display's disk. The read page on the hub
then reports the maintenance state as "unknown", the same caveat Architecture
gave for pack currency. This is a contract question for later, not for WEB3.

### 1.3 Shown

**Recommendation: a persistent MAINT annunciation on every screen** of the
panel while the mode is held, beside the DATA flag, plus the panel code
(section 2) on the Data Status screen. The read page shows a banner with who
declared it and when.

**Reason.** It costs nothing and makes a mode someone forgot to leave visible
at the first glance at the panel. Bill has accepted the remaining risk of
flying in it (FHA row HWP-3).

### 1.4 Left

**Recommendation: any of three things ends it.** A person leaves it on the
panel or the page. A shell user runs `pyefis-data maintenance exit`. The box
powers up: the state file is ignored if it was declared in an earlier boot.

**No idle timeout** (Bill, 2026-12-11). The first draft of this brief proposed
ending the mode after 30 minutes with no write. A pitot-static check makes no
writes, so that timeout would drop the mode partway through the check.

When it ends, the maintenance service finishes the job it is running and
then stops listening. An install is never cut off between verify and swap,
because those steps are atomic already. It refuses any new upload.

**Reason.** Power-up clears it, so every flight starts outside maintenance
mode however the last session ended.

**The design uses no sensor, and that is chosen** (Bill, 2026-12-11). No
airspeed reading ends maintenance mode, and nothing refuses a fix-gateway
restart while airspeed is alive. Both would break the pitot-static check,
where airspeed is alive on the ground. Bill judged that maintenance mode will
be used rarely, and that leaving it on by accident "is not a substantial
risk". HWP-3 records that residual as accepted, with no interlock.

---

## 2. How a configuration write authenticates: Bill's decision

Applies to class 3 only (configuration writes). Reads (class 1) and
pilot-accepted requests (class 2) stay ungated, as the spike requires.

| Option | For | Against |
|---|---|---|
| **A. The Wi-Fi password alone** | Nothing to build. It is the same boundary Dynon uses for its Wi-Fi link (an EFB data link, not a configuration path). | A WPA2-PSK password is shared with passengers, an FBO and the previous owner, and is often on a sticker. Anyone holding it could install a panel or an `aircraft.ini`. That file can set V-speeds, limits and an initial `PITCHSET` (section 6, HWP-1: Catastrophic by GW-5). Proves nothing about presence at the airplane. |
| **B. The pairing `device_token`** | It exists, it is per-device, and the cloud already trusts it. | It is the device's credential to the cloud. To use it here, the phone would have to hold a copy, so every phone becomes a way to pull this aircraft's config from the cloud. A never-paired aircraft, the hangar-with-no-internet case this brief serves, has no token at all. The Worker keeps only its hash (`db.ts:242`), so it cannot derive a second key from the token for the phone either, without a new per-device secret. |
| **C. A code shown on the panel** | Proves someone can see the panel, which is the same presence maintenance mode asks for. It works offline and on an unpaired aircraft. It follows the pattern builders already know from the configurator's claim code and from Bluetooth pairing. | Needs a pyEfis change to display it (HWP2). A short code needs a rate limit and a lockout. Over plain HTTP on the LAN, a session cookie can be read by another member of the same WPA2 network who captured the handshake. |

**Recommendation: C, with A as the outer boundary.** The detail:

- A new code each time maintenance mode is declared. 6 digits, shown only on
  the Data Status screen.
- Typing it on the page opens a session that ends when maintenance mode ends.
- 5 wrong tries end maintenance mode. A person has to declare it again at the
  panel, which shows a new code.

**Reason:** it is the only option that ties a configuration write to presence
at the airplane, and the only one that works for an aircraft that has never
seen the internet.

**What C does not cover**, stated for Bill to price: the session is sniffable
by another WPA2 member during the session, and HTTPS on a box with no domain
name means a self-signed certificate warning. Options, in rising cost:
- Accept it: the window is a maintenance session in a hangar.
- Sign each upload with a key derived from the code on the phone, so the code
  never crosses the air. A captured upload could still be brute-forced offline
  against 6 digits.
- A PAKE or mTLS (AC-DP-001 section 5 already discloses "token/mTLS").

The recommendation is to accept the residual for the first build and record
it as open on HWP-1.

**Bill decides:** A, B or C, and whether the residual is acceptable.

---

## 3. Which writes come first

Placement is Architecture's (AER-7626): a **separate maintenance service** in
makerplane-data (`pyefis-maintenance.service`, a user unit). It listens only
while maintenance mode is held, so outside maintenance mode there is no
listener at all. It runs the existing CLIs in their own processes and reports
their output. fix-gateway never receives an upload, and it gains no
dependency on makerplane-data.

### 3.1 First: a signed pack set, to `pyefis-data import`

The page takes one archive with the same layout as the USB stick:
`manifest.json`, `manifest.json.minisig`, and the packs. The service:

1. Streams it into a staging directory, under a size cap, refusing when free
   space falls below a floor.
2. Unpacks it, refusing absolute paths, `..`, links and special files.
3. Runs `pyefis-data import <dir> --accept-notice`, but only after the page
   has shown the software notice and the person has accepted it there. The
   picker does the same today (`cli.py:76-80`).
4. Returns `import`'s per-pack lines.

**Reason it is first.** All the trust is already in the file. Signature,
sha256, the CERT3 refusal of an older catalog, and the atomic swap behave
exactly as they do from USB. Who uploaded it changes nothing about what gets
installed. Authentication here guards the disk and the selection, not the data.

### 3.2 Second: a panel-config file, to `pyefis-data config-install`

The file is the served config the configurator produces: `screens:`, `main:`,
`preferences:`, and the `fixgw:` block with `aircraft_ini`. A builder
downloads it from the configurator at home and carries it to the hangar.

`install_config` alone is not enough. The rollback, the CERT17 record and
both restarts live in `cmd_config_pull` after the fetch (`cli.py:845-940`).
So the first build row (HWP3) factors that post-fetch path out into
`pyefis-data config-install <file> [--maintenance]`. `config-pull` and the
service then share one install path.

The CERT17 record gains a third `trigger` value, `hangar`, so the Data Status
screen says the panel came from a local file, not from a pull.

**Reason it is second, not first.** Nothing signs this file.
`aircraft_ini_sha256` is inside the same document, so a hand-built file passes
the check (section 6, HWP-1). The cloud path has TLS and the device token
behind it; a carried file has only the authentication in section 2.

**Option for later: a provenance check on a carried file.** The configurator
could sign a downloaded config with a per-device key, so the device can check
offline that the file came from its own account. That needs a new per-device
secret: the token cannot serve, since the cloud holds only its hash. Named
here, not recommended for the first build.

### 3.3 Not first

- **Local profile edits.** They come third, after a compiler exists on the
  device (section 4).
- **Calibration.** It needs the puck and a named netfix client (PROV5), and
  it is the follow-on in section 7.
- **fix-gateway files other than through `config-install`.** No raw upload
  of `default.yaml` or `preferences.yaml.custom`. Every fix-gateway change
  goes through the existing dry run and rollback, or it does not happen.
- **Anything that sets a flight key.** No "set value" form, ever (CERT14).

---

## 4. Editing the aircraft profile locally

### 4.1 What is edited

WEB5 puts `aircraft_profile.json` on the device, with its JSON Schema
(`docs/aircraft_profile.schema.json`). fix-gateway's
`export_param_schema.py` already produces the params schema. The local editor
is a small form served by the maintenance service and rendered from those two
schemas. The configurator's aircraft page renders its forms the same way
(`docs/canfix_configurator.md` section 4: "the form code never hardcodes
keys").

**Recommendation: a new small page, not a copy of the configurator's
`aircraft.html`.** The cloud page is written against the Worker's project and
D1 endpoints. A local form that depends only on the two schema files is
smaller than adapting it. It also keeps the AGPL network-service source offer
off a service that otherwise runs Apache-2.0 code.

### 4.2 Compiled on the device: port, not share

The device needs two things the Worker has:
- **The validator.** `aircraft_profile.ts`, `fuel_profile.ts`, `ownship.ts`
  and `intercom.js`. Its cross-field orderings (`Vs0 <= Vs < Vno < Vne`, the
  alarm bands) are H4, the mitigation FHA row CFG-1 credits, and JSON Schema
  cannot express them.
- **The compiler.** `aircraft_ini.js` and `deviceFixgw`.

| Option | For | Against |
|---|---|---|
| **Port to Python** in `pyefis_data/` | No new runtime on the Pi. The compiler is 62 lines, pure, with no imports. The device enforces H4 itself. WEB5's shared fixture set already exists to hold two implementations equal. | Two implementations to keep equal. |
| **Run the JS on the Pi** (Node or QuickJS) | One implementation. | A new runtime dependency on the avionics box, which is Bill's call by rule. |
| **Compile in the phone's browser** with the same JS module | No port, no new runtime. | The device would install what a phone computed. It could recheck the dialect and dry-run through fix-gateway, but not H4, so CFG-1 would lose its mitigation on this path. |

**Recommendation: port.** The reason is H4. A local edit is the one path
where the device is the server, so it has to refuse an out-of-order profile
itself. Drift is caught the way the instrument twins are caught (INS4,
`docs/schema_twin_check.md`). The fixture set WEB5 builds runs in both test
suites, gaining compiled `aircraft.ini` outputs, and a difference fails CI on
whichever side changed.

**Licence, flagged:** the TypeScript and JS are AGPL-3.0-or-later and
`pyefis_data/` is Apache-2.0. A port is a re-implementation of logic the
project wrote. Publishing it under Apache-2.0 is the copyright holder's call;
`docs/LICENSE-AUDIT.md` should record it when HWP5 lands.

After a local edit, the device writes the profile, compiles `aircraft.ini`,
and installs it through the same staged, dry-run, restart and roll-back path
`config-pull --maintenance` uses. Maintenance mode is held by definition, so
fix-gateway can restart.

### 4.3 Reconciling a local edit with the cloud: Bill's decision

Today the cloud always wins. When `/device/config`'s ETag differs, the next
pull installs the cloud's version (`cli.py:785`). A local edit would be
silently overwritten whenever the cloud has changed since. If the cloud has
not changed, the edit survives, but the cloud never learns of it. Neither
outcome is acceptable once a local edit exists.

**Use versions, not timestamps.** A Pi with no network has no NTP, and the
Pi 5's clock does not hold without a battery fitted. "Newest edit wins" by
clock is not dependable here.

The local edit records the cloud version it started from (`base`). The device
already stores `config_version`. On the next contact:

| Cloud now | Device | Outcome |
|---|---|---|
| still `base` | local edit | The device offers its edit up. The cloud stores it as a new version, marked as made on the aircraft. Nothing is lost. |
| moved past `base` | no local edit | Today's behaviour: the device pulls. |
| moved past `base` | local edit | **Conflict.** The device keeps flying its own installed config and installs nothing. The configurator shows both versions side by side, per value. A person picks one, or edits a third. The device pulls the result in the next maintenance mode. |

**Recommendation: as in the table. Never merge values automatically**, not
even ones that do not overlap. A merged set of V-speeds and limits is a
profile nobody reviewed as a whole, and CFG-1 rests on a person checking the
profile against the POH.

The conflict shows in three places:
- The configurator's aircraft page.
- The Data Status screen ("local profile edit not in the cloud" or "profile
  conflict").
- `pyefis-data status`.

**What this needs.** The device sends its edit up. That is a new
device-to-cloud write, `POST /device/profile`, authenticated with the device
token. It is a push of the device's own data to the cloud, so it does not
breach the posture AC-DP-001 section 5 discloses: the device still never
accepts an unsolicited push from the cloud. An unpaired aircraft never syncs,
and its local profile simply is the profile.

**Bill decides:** this rule, or "the cloud wins, with a local edit shown as a
temporary override until it is re-entered in the configurator". The second
is cheaper (no device-to-cloud write) and loses edits only where a person was
told it would.

---

## 5. What the page shows outside maintenance mode

The read page is WEB1's plugin in fix-gateway (billmallard/fix-gateway#442),
and it stays read-only. Outside maintenance mode the maintenance service is
not listening at all, so the read page is where the controls show.

**Recommendation.** The read page shows every class-3 control:
- Upload packs.
- Install a panel config.
- Edit the aircraft profile.

Each is greyed, with one line:

> Unavailable: maintenance mode is not declared. Declare it on the panel
> (Data Status, Maintenance) and enter the code shown there.

The read page learns the state from `status.json`'s `maintenance` block
(section 1.2). When that block cannot be read, it says "maintenance state
unknown on this box" and the controls stay greyed.

**Reason.** Annunciate, never hide. A builder who cannot find the control
assumes it does not exist. Class 1 (reads) and class 2 (flight-plan and route
requests the pilot accepts on the panel) are unchanged and available in every
phase.

---

## 6. FHA rows (proposed for pyEfis `docs/safety/fha_avionics_stack.md`)

Proposed here for Safety and Compliance to place in section 3.4. That file is
in pyEfis, not here. Severity follows the document's method (AC 23.1309-1E
Appendix 1, IFR Class I). Each mitigation is planned, not built, and is not
credited until it has a test.

| ID | Failure | Effect | Sev. | Mitigation (planned) | Open |
|---|---|---|---|---|---|
| HWP-1 | A stranger on the aircraft Wi-Fi makes a configuration write | At the next start: wrong V-speeds or limits (CFG-1); a gauge made editable (CFG-2); a wrong initial `PITCHSET` through an `aircraft.ini` line the dialect admits (GW-5); an unwanted but validly signed pack selection | Cat, by GW-5 | No listener outside maintenance mode. Maintenance mode is declared only on the panel. A panel code gates each session (section 2, option C). The CERT17 cue holds a changed panel on the Data Status screen until acknowledged, with trigger `hangar`. Packs keep their signature, sha256 and CERT3 checks. An append-only log records each write | The session is sniffable by another WPA2 member (section 2). A carried config file has no provenance (section 3.2). The CERT17 cue covers the panel, not `aircraft.ini` values. Auth is Bill's decision |
| HWP-2 | A bad upload: corrupt, tampered, truncated, oversized or malformed | Packs: none, as PKG-1 and PKG-2. Config: none if fix-gateway or pyEfis refuses it. A config that loads but is wrong is CFG-1 or CFG-2 | as CFG-1, CFG-2 | Packs: the unchanged verify-then-swap chain. Config: `install_config` refuses a non-native file. The fix-gateway dry run refuses a bad `aircraft.ini`. A config that crashes pyEfis rolls back. A local profile edit is checked against H4 on the device (section 4.2). Staging has a size cap and a free-space floor, and unpacking refuses unsafe paths. An interrupted upload touches only staging | A config that loads cleanly with wrong values is caught only by a person (CFG-1 open item) |
| HWP-3 | Maintenance mode is still held in flight | The write path stays open in flight. An install that restarts fix-gateway loses every PFD function for the restart (GW-1) | Cat, by GW-1 | MAINT annunciation on every screen. Power-up clears the mode | No interlock, by design: a sensor-based interlock would break the 91.411 pitot-static check (section 1). Residual accepted by Bill, 2026-12-11: maintenance mode is used rarely, and leaving it on by accident "is not a substantial risk" |

---

## 7. Build rows

Drafted for Product to carry into `makerplane/BACKLOG.md` as `needs-Bill`.
Every row carries AVI-CON-2 (no internet-reachable listener) and AVI-CON-4
(configuration writes only on the ground, in maintenance mode).

| Row | What | Owner, repo | Size | Architecture | Depends on |
|---|---|---|---|---|---|
| HWP1 | Maintenance state: `pyefis-data maintenance enter\|exit\|status`, the state file with boot-clearing and no idle timeout, the `status.json` block, and `config-pull` treating a held mode as `--maintenance` | AVIONICS-DATA, makerplane-data | S | A state file `pyefis-data` writes. Not a FIX key, no bus change. No sensor input (section 1) | none |
| HWP2 | Panel side: declare and leave on the Data Status screen, the MAINT annunciation, and display of the code | AVIONICS, pyEfis | M | pyEfis runs `pyefis-data` as it does for `panel-ack`, and reads `status.json`. No FIX key | HWP1 |
| HWP3 | `pyefis-data config-install <file> [--maintenance]`: the post-fetch install, restart, roll-back and CERT17 path factored out of `cmd_config_pull`, with trigger `hangar` | AVIONICS-DATA, makerplane-data | S | A refactor inside the CLI. `config-pull` calls the same path | none |
| HWP4 | The maintenance service: listens only while the mode is held, authenticates (section 2), takes pack uploads for `import` and config uploads for `config-install`, staging limits, an append-only write log | AVIONICS-DATA, makerplane-data | M | A new user unit in makerplane-data, out of fix-gateway's process. It runs the CLIs as subprocesses. No new runtime dependency beyond Python's standard library | HWP1, HWP3, Bill's section 2 ruling |
| HWP5 | Python port of the profile validator and `aircraft.ini` compiler, held equal to the Worker by WEB5's shared fixtures, with compiled outputs added | AVIONICS-DATA, makerplane-data | M | A new `pyefis_data` module. The fixtures run in both test suites | WEB5 (#334) |
| HWP6 | The local profile editor page, rendered from the profile and params schemas. Validate, compile, and install through the maintenance path | AVIONICS-DATA, makerplane-data | M | Served by the HWP4 service. No configurator code reused | HWP4, HWP5 |
| HWP7 | Sync: the local edit records `base`, `POST /device/profile`, conflict shown in the configurator and on Data Status | AVIONICS-DATA, makerplane-data (Worker and `pyefis_data`) | M | A new device-to-cloud write on the device token, plus a D1 column marking an aircraft-made version. The cloud still never pushes | HWP6, Bill's section 4.3 ruling |
| HWP8 | The read page shows the class-3 controls greyed with the reason (section 5) | AVIONICS, fix-gateway | S | Read-only. It reads `status.json`. Its name stays out of `writers()` | WEB1 (fix-gateway#442), HWP1 |

FHA rows HWP-1 to HWP-3 go to Safety and Compliance for pyEfis's FHA
document. That is not a build row.

**Named follow-on, not drafted: calibration pages**
(billmallard/canfix-compass-smart-puck#17). They use the same write path:
maintenance mode, the panel code, served by the HWP4 service. They also need a
named netfix client (PROV5, fix-gateway#322) to command the puck, and a puck
to calibrate. Draft them when the puck exists.

---

## 8. Bill's decisions, collected

Open:

1. **Authentication** (section 2): A, B or C, and whether C's sniffable
   session is an acceptable residual for the first build.
2. **Sync rule** (section 4.3): no automatic merge, with a conflict shown on
   both sides; or the cloud wins, with a local edit as a marked temporary
   override.
3. **Licence of the port** (section 4.2): publish the Python validator and
   compiler under Apache-2.0.

Settled by Bill, 2026-12-11, on his reading of the 91.411 pitot-static check:

- **No idle timeout.** A person or a power-up ends maintenance mode
  (section 1.4).
- **No in-flight guard.** The design uses no sensor, and HWP-3 is a residual
  he accepted, with no interlock.

The rest of section 1 (declared on the panel, held as a state file, not a FIX
key) was not raised as a decision. It stands as the design for HWP1.
