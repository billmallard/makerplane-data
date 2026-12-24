<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# The bench login: agents save bench-device designs on pyefis-dev (BENCHAUTH1)

An agent checking a design on a bench device used to stop on a card asking Bill
to open the editor and press Save, because no agent could sign in to the
configurator. Twice in two days (AER-7019) that was the card's whole content, and
the first save landed on the wrong device. This page describes the dev-only
login that removes the mechanical save. It does not remove the glass check: how
a saved design looks is still Bill's call.

Rulings (Bill): the login exists on **pyefis-dev only**, never on qa or prod
(2026-12-23). This narrows `docs/environments.md` section 9.6, which had
proposed auto-login on DEV and QA. The bench projects **stay Bill's**, and the
service user reaches them through a grant (2026-12-24: "keep both projects mine
and give agents shared access"). That replaces the first plan, which moved them
to a project of the service user's own and would have taken them out of Bill's
login.

## What it is

`POST /auth/bench/session` (`configurator/src/bench_auth.ts`) mints a one-hour
session for one fixed user, `bench agent` (`bench-agent@bench.invalid`). It
refuses with a 404 unless both of these hold:

1. **`ENV` is exactly `dev`.** If `ENV` is unset the Worker is prod, and `qa`
   is refused too.
2. **The request sends the `DEV_AUTH` secret** as `Authorization: Bearer
   <DEV_AUTH>`, and `DEV_AUTH` is set on the Worker and at least 32 characters
   long. It is a `wrangler secret` on the dev Worker only. It is never a var in
   `wrangler.jsonc`; a test fails if it ever appears there.

The service user is an ordinary user row. Its address is in the reserved
`.invalid` domain, so no magic link can reach it and no Google account can carry
it. The Google and magic-link logins are unchanged.

## What it reaches: project grants

The bench devices sit in two of Bill's dev projects, and they stay separate,
because the aircraft profile belongs to the project: merged, one bench would get
the other's V-speeds and engine limits.

| Project | Bench device | Profile |
|---|---|---|
| 1 `dev-panel1` | 1 `dev-pfd` (Pi 5); also 3 never-paired `placeholder_device` | N38636 |
| 2 `beelink_linux` | 2 `dev-pfd-beelink` | N734B |

A row in `project_grants` (`configurator/migrations/0004_project_grants.sql`,
`configurator/src/project_grants.ts`) shares one project with one user, and
`projects.user_id` stays Bill's. With a grant the service user can:

- list the project (`GET /api/projects` marks it `granted: true`) and its devices;
- read a device's saved config, its served config, its preferences and its
  instrument files, and read the project's active profile and references;
- save a new config version on a device (`PUT /api/devices/:id/config`).

Everything else stays the owner's, and is refused with a 404: deleting the
project, deleting, adding or editing a device, saving or activating a profile,
and pairing. There is no route that renames or re-owns a project at all. Those
routes were not changed; they still scope to the caller's own `user_id`, so they
refuse the service user as they refuse anyone who does not own the project. It
cannot reach a project of Bill's without a grant either.

**A grant counts only when `ENV` is exactly `dev`.** The table is migrated into
every environment, but on qa and prod the Worker ignores its rows, so a grant
that reached one would do nothing.

Tests, all through the real Worker (`configurator/test/support/worker.mjs` runs
the bundled Worker under node with SQLite standing in for D1):
`configurator/test/bench_auth.test.mjs` (every login gate),
`configurator/test/project_grants.test.mjs` (what a grant opens and refuses, a
project without a grant, the grant inert on qa and prod, the owner unaffected)
and `configurator/test/bench_save.test.mjs` (the CLI).

## Saving a design (agents)

The secret is in the Paperclip vault as `pyefis_dev_auth`, granted to
AVIONICS-DATA and AVIONICS. The CLI reads it from the environment only and never
prints it. Keep it out of commits, logs and board comments.

```bash
cd makerplane-data/configurator
export PYEFIS_DEV_AUTH="$PYEFIS_DEV_AUTH_FROM_VAULT"
node tools/bench_save.mjs devices                     # every granted project's devices, latest version, last pull
node tools/bench_save.mjs save dev-pfd design.yaml \
     --instrument user_dial.yaml                      # one --instrument per user.* type the design uses
#   saved v45 on device 1 "dev-pfd" (project 1 "dev-panel1", https://pyefis-dev.aerocommons.org)
```

A device is named by its id or its exact name, searched across every project
granted to the service user. A name that matches nothing, or more than one
device, is refused rather than guessed: `placeholder_device` names three devices,
so it is refused, and they are reached by id if ever needed. The CLI cannot add,
pair or delete a device; those stay with the owner, in the editor. The
Worker re-validates every description file, as it does for the editor's Save.
Then pull on the device (under the bench lock, `processes/bench_deploy.md`):

```bash
flock -w 900 /tmp/pyefis-bench.lock pyefis-data config-pull   # reports the new version
```

`--base http://localhost:<port>` points the CLI at a local `wrangler dev`; any
host other than pyefis-dev or localhost is refused.

## Setting it up (once, by a session holding the Cloudflare credential)

An agent cannot do these steps: they need `wrangler` with the account
credential, and the secret must be generated where it will be stored. Steps 1
and 2 were done on 2026-12-24 (AER-8853); they are here for a rotation.

1. **Generate the secret into a file, and set it on the dev Worker only**
   (from `configurator/`). Keep the value in the file: step 2 needs the same
   one, and a pipe straight into wrangler would lose it.

   ```bash
   umask 077; f=$(mktemp)
   openssl rand -base64 48 | tr -d '\n' > "$f"
   npx wrangler secret put DEV_AUTH --env dev < "$f"
   ```

   Never `--env qa`, never without `--env`.
2. **Store the same value** in the Paperclip vault as `pyefis_dev_auth` (an
   agent receives it as `PYEFIS_DEV_AUTH`), granted to AVIONICS-DATA and
   AVIONICS. A vault key does nothing until the agent is granted it (AER-6756).
   Then `shred -u "$f"`.
3. **Wait for the dev deploy that carries migration 0004** (the merge of
   makerplane-data#459 to `dev`; the deploy applies the migration).
4. **Grant the service user projects 1 and 2.** First check the two projects are the bench
   projects named above, and still Bill's:

   ```bash
   npx wrangler d1 execute makerplane_configurator_dev --env dev --remote --command \
     "SELECT p.id, p.name, u.email AS owner, d.id AS device, d.name AS device_name
        FROM projects p JOIN users u ON u.id = p.user_id
        LEFT JOIN devices d ON d.project_id = p.id
       WHERE p.id IN (1, 2) ORDER BY p.id, d.id"
   ```

   Then grant them. The statement creates the service user if no agent has
   logged in yet; the login finds the same row by its address.

   ```bash
   npx wrangler d1 execute makerplane_configurator_dev --env dev --remote --command \
     "INSERT OR IGNORE INTO users (email, name) VALUES ('bench-agent@bench.invalid', 'bench agent');
      INSERT OR IGNORE INTO project_grants (project_id, user_id)
      SELECT p.id, u.id FROM projects p, users u
       WHERE p.id IN (1, 2) AND u.email = 'bench-agent@bench.invalid'"
   ```

   It inserts two grant rows. `configurator/test/project_grants.test.mjs` runs
   this statement, read from this page, before the first bench login.
   Nothing about the projects changes: devices, pairing tokens, version history,
   profiles and display roles stay as they are, and nothing is touched on the Pi.
5. **Check it:** `bench_save.mjs devices` lists `dev-pfd`, the three
   placeholders and `dev-pfd-beelink`, with their latest versions.

To withdraw a grant, delete its row:

```bash
npx wrangler d1 execute makerplane_configurator_dev --env dev --remote --command \
  "DELETE FROM project_grants WHERE project_id = <id> AND user_id =
     (SELECT id FROM users WHERE email = 'bench-agent@bench.invalid')"
```

Bill keeps editing both projects in the browser under his own login. A save by
the service user shows there as the next version, like any other.
