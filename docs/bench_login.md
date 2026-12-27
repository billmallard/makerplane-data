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
proposed auto-login on DEV and QA. The service user's own **Bench** project holds
**the Pi 5 only** (2026-12-24: "the Pi 5 device can be fully bench owned"). The
Beelink, project 2 `beelink_linux` with device 2, stays in Bill's login, because
it is the bench he works at. The bench login cannot see that project or save to
it, by design.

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

The secret is in the Paperclip vault as `PYEFIS_DEV_AUTH` (key
`pyefis_dev_auth`), bound to AVIONICS-DATA and AVIONICS. It reaches an agent's run
as the environment variable `PYEFIS_DEV_AUTH`, which is the name the CLI reads, so
there is nothing to export. The CLI never prints it. Keep it out of commits, logs
and board comments.

```bash
cd makerplane-data/configurator
node tools/bench_save.mjs devices                     # the Bench project's devices, latest and active version, last pull
node tools/bench_save.mjs save dev-pfd design.yaml \
     --instrument user_dial.yaml                      # one --instrument per user.* type the design uses
#   saved v45 on device 1 "dev-pfd" (project 1 "Bench", https://pyefis-dev.aerocommons.org)
node tools/bench_save.mjs save dev-pfd design.yaml --draft   # stored, not served
node tools/bench_save.mjs activate dev-pfd 46                # served at the next pull
```

A save goes live at the device's next pull, as the editor's Save does. With
`--draft` it is stored and the device keeps the version it is served until
`activate` names the new one (AGCFG1c).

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

Except step 3, which an agent runs, these steps need `wrangler` with the account
credential, and the secret must be generated where it will be stored. Steps 1
and 2 were done on 2026-12-24 (AER-8853); they are kept here for a rotation.

1. **Generate the secret once, into a file, and set it on the dev Worker only**
   (from `configurator/`). Piping `openssl` straight into wrangler would lose the
   value that step 2 needs.

   ```bash
   umask 077; f=$(mktemp)
   openssl rand -base64 48 | tr -d '\n' > "$f"
   npx wrangler secret put DEV_AUTH --env dev < "$f"
   ```

   Never `--env qa`, never without `--env`.
2. **Store the same value**, the contents of `"$f"`, in the Paperclip vault as
   `PYEFIS_DEV_AUTH` (key `pyefis_dev_auth`), bound to AVIONICS-DATA and
   AVIONICS. A vault key does nothing until the agent is granted it (AER-6756).
   Then `shred -u "$f"`.
3. **Create the service user:** after the dev deploy, an agent runs
   `node tools/bench_save.mjs devices` once. The first login creates
   `bench agent` and an empty Bench project.
4. **Hand project 1, the Pi 5's, to the service user.** This keeps device 1's
   id, pairing token, version history, aircraft profile (N38636) and display
   roles, and touches nothing on the Pi. Project 2 (`beelink_linux`, the
   Beelink) is not touched. First check project 1:

   ```bash
   npx wrangler d1 execute makerplane_configurator_dev --env dev --remote --command \
     "SELECT p.id, p.name, p.user_id, d.id AS device, d.name AS device_name,
             d.claimed_at, (SELECT COUNT(*) FROM configs c WHERE c.device_id = d.id) AS saves
        FROM projects p JOIN devices d ON d.project_id = p.id
       WHERE p.id = 1 ORDER BY d.id"
   ```

   It should list exactly two devices: device 1 `dev-pfd`, the Pi 5, and
   device 3 `placeholder_device`, with no `claimed_at` and 0 saves. If it lists
   anything else, stop and ask. Bill has approved deleting device 3. Then delete
   it, delete the empty Bench project that step 3 made, and move project 1 and
   rename it. The device delete only goes through if device 3 is still unpaired
   with no saves:

   ```bash
   npx wrangler d1 execute makerplane_configurator_dev --env dev --remote --command \
     "DELETE FROM devices WHERE id = 3 AND project_id = 1 AND name = 'placeholder_device'
         AND claimed_at IS NULL AND NOT EXISTS (SELECT 1 FROM configs WHERE device_id = 3);
      DELETE FROM projects WHERE name = 'Bench' AND user_id =
        (SELECT id FROM users WHERE email = 'bench-agent@bench.invalid');
      UPDATE projects SET name = 'Bench', user_id =
        (SELECT id FROM users WHERE email = 'bench-agent@bench.invalid')
       WHERE id = 1"
   ```

   Saved versions keep their R2 keys (`configs-dev/<old user>/<device>/v<n>.yaml`),
   which D1 holds, so they still serve. New saves are written under the service
   user's id.

   If the project also holds a non-bench device, do not move it. Re-pair
   instead, under the bench lock: `bench_save.mjs add-device`, then
   `bench_save.mjs pair`, then `pyefis-data pair <code>` on the device. The
   device then starts again at v1 in a project with no aircraft profile, so copy
   the profile first.

5. **Check it:** `bench_save.mjs devices` lists project 1 "Bench" with
   device 1 `dev-pfd` alone, at its latest version.

After the move, Bill's own login no longer shows project 1. There is no project
sharing, and the Beelink's project stays his. To edit the Pi 5's design by hand,
use the bench login. There is no sign-in
button for it either: `curl -X POST -H "Authorization: Bearer ..."` the endpoint,
then put the returned `sid` cookie into the browser for pyefis-dev. It lasts an
hour.
