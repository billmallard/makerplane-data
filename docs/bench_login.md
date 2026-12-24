<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# The bench login: agents save bench-device designs on pyefis-dev (BENCHAUTH1)

An agent checking a design on a bench device used to stop on a card asking Bill
to open the editor and press Save, because no agent could sign in to the
configurator. Twice in two days (AER-7019) that was the card's whole content, and
the first save landed on the wrong device. This page describes the dev-only
login that removes the mechanical save. It does not remove the glass check: how
a saved design looks is still Bill's call.

Ruling (Bill, 2026-12-23): the bench devices belong to the service user's own
**Bench** project, and the login exists on **pyefis-dev only**, never on qa or
prod. This narrows `docs/environments.md` section 9.6, which had proposed
auto-login on DEV and QA.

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

The service user is an ordinary user row, so it reaches what every `/api` route
scopes through `user_id`: its own projects and their devices. It cannot read,
save to or pair another user's device. Its address is in the reserved `.invalid`
domain, so no magic link can reach it and no Google account can carry it. The
Google and magic-link logins are unchanged.

Tests: `configurator/test/bench_auth.test.mjs` (every gate, and the ownership
refusal, through the real Worker) and `configurator/test/bench_save.test.mjs`
(the CLI). `configurator/test/support/worker.mjs` runs the bundled Worker under
node with SQLite standing in for D1.

## Saving a design (agents)

The secret is in the Paperclip vault as `pyefis_dev_auth`, granted to
AVIONICS-DATA and AVIONICS. The CLI reads it from the environment only and never
prints it. Keep it out of commits, logs and board comments.

```bash
cd makerplane-data/configurator
export PYEFIS_DEV_AUTH="$PYEFIS_DEV_AUTH_FROM_VAULT"
node tools/bench_save.mjs devices                     # the Bench project's devices, latest version, last pull
node tools/bench_save.mjs save "<device name or id>" design.yaml \
     --instrument user_dial.yaml                      # one --instrument per user.* type the design uses
#   saved v45 on device 1 "Pi 5" (project 7 "Bench", https://pyefis-dev.aerocommons.org)
```

A device is named by its id or its exact name in the Bench project. A name that
matches nothing, or more than one device, is refused rather than guessed. The
Worker re-validates every description file, as it does for the editor's Save.
Then pull on the device (under the bench lock, `processes/bench_deploy.md`):

```bash
flock -w 900 /tmp/pyefis-bench.lock pyefis-data config-pull   # reports the new version
```

`--base http://localhost:<port>` points the CLI at a local `wrangler dev`; any
host other than pyefis-dev or localhost is refused.

## Setting it up (once, by a session holding the Cloudflare credential)

An agent cannot do these steps: they need `wrangler` with the account
credential, and the secret must be generated where it will be stored.

1. **Generate the secret and set it on the dev Worker only:**
   `openssl rand -base64 48 | npx wrangler secret put DEV_AUTH --env dev`
   (from `configurator/`). Never `--env qa`, never without `--env`.
2. **Store the same value** in the Paperclip vault as `pyefis_dev_auth` and
   grant it to AVIONICS-DATA and AVIONICS. A vault key does nothing until the
   agent is granted it (AER-6756).
3. **Create the service user:** run `node tools/bench_save.mjs devices` once.
   The first login creates `bench agent` and an empty Bench project.
4. **Give it the bench devices.** The preferred route keeps the devices' ids,
   pairing tokens, version history, aircraft profile and display roles, and
   touches nothing on the Pi. It hands the existing dev project that holds the
   bench devices to the service user. First check that this project holds only
   bench devices (device 1, the Pi 5, and the Beelink's):

   ```bash
   npx wrangler d1 execute makerplane_configurator_dev --env dev --remote --command \
     "SELECT p.id, p.name, p.user_id, d.id AS device, d.name AS device_name
        FROM projects p JOIN devices d ON d.project_id = p.id
       WHERE p.id = (SELECT project_id FROM devices WHERE id = 1)"
   ```

   If it does, delete the empty Bench project that step 3 made, then move the
   project and rename it:

   ```bash
   npx wrangler d1 execute makerplane_configurator_dev --env dev --remote --command \
     "DELETE FROM projects WHERE name = 'Bench' AND user_id =
        (SELECT id FROM users WHERE email = 'bench-agent@bench.invalid');
      UPDATE projects SET name = 'Bench', user_id =
        (SELECT id FROM users WHERE email = 'bench-agent@bench.invalid')
       WHERE id = <project id from the SELECT>"
   ```

   Saved versions keep their R2 keys (`configs-dev/<old user>/<device>/v<n>.yaml`),
   which D1 holds, so they still serve. New saves are written under the service
   user's id.

   If the project also holds a non-bench device, do not move it. Re-pair
   instead, under the bench lock: `bench_save.mjs add-device`, then
   `bench_save.mjs pair`, then `pyefis-data pair <code>` on the device. The
   device then starts again at v1 in a project with no aircraft profile, so copy
   the profile first.

5. **Check it:** `bench_save.mjs devices` lists the bench devices with their
   latest versions.

To edit a bench design by hand, use the same login. Bill's own login does not see
the Bench project, because there is no project sharing. There is no sign-in
button for it either: `curl -X POST -H "Authorization: Bearer ..."` the endpoint,
then put the returned `sid` cookie into the browser for pyefis-dev. It lasts an
hour.
