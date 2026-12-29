<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AER-9302 (VSLIM2) bench evidence: the autopilot VS limits, pulled onto the Pi 5

Run on the Pi 5 bench (`10.110.10.199`, device `dev-pfd` in the pyefis-dev
Bench project) on 2026-12-29, under the bench lock. Software on the bench, from
`bench-deploy.sh --bench pi5 --currency`: fix-gateway `dev@f801821`
(fix-gateway#846, which reads the limits), makerplane-data `dev@aff159c`
(#506), pyEfis `dev@b648b81`.

## What the first pull found

The bench profile was saved as v5 on pyefis-dev with
`meta.performance.ap_max_descent_fpm: 2200` and `ap_max_climb_fpm: 1200`. The
same save with 1,500 down was refused with HTTP 422. The pull installed profile
v5, but wrote no limit into `preferences.yaml.custom`. The served `fixgw:`
block had no `ap_max_*` line: `deviceFixgw` computed both, and
`serveDeviceConfig` never wrote them. The configurator change on this branch
fixes that; its test reads the served body and fails on `dev`.

## What the stand-in run shows (`stand_in.sh`, output `bench_2026-12-29.txt`)

The Worker fix is not deployed until this branch merges. So `stand_in.sh` takes
the body pyefis-dev serves the Pi, adds the two lines the fix writes, and
serves it on 127.0.0.1 to `config-pull --maintenance --configurator-url`:

- **A, 2,200 down and 1,200 up.** config-pull printed `fix-gateway autopilot
  limits: ap_max_descent_fpm 2200, ap_max_climb_fpm 1200`, wrote both lines
  marked `VSLIM2`, and restarted fix-gateway.
- **The gateway reports them.** Guidance is off on this bench and its log level
  is WARNING, so the running service never prints the INFO line. With the
  service stopped, fix-gateway ran for 25 s in the foreground from a scratch
  copy of its config. That copy had `GUIDANCE: true` and the root level at
  INFO. It logged `guidance: VS limits 2,200 fpm down (profile), 1,200 fpm up
  (profile)`. The service was then started again.
- **B, 1,500 down.** config-pull refused the pair (`not a number in the
  autopilot limit's range: 1500`) and left the last good values in place.
- **C, restore.** A real pull from pyefis-dev removed both lines (`fix-gateway
  autopilot limits: removed`); both services active.

This proves config-pull and fix-gateway against the body the fix serves, not
the deployed Worker. After the merge, a real pull from pyefis-dev is the last
step.

## Reproduce

```bash
# bench lock held; the stand-ins are built on the Pi from its own served body
ssh -i "$TMPDIR/pi5_key" wpballard@10.110.10.199 'flock -o -w 900 /tmp/pyefis-bench.lock bash -s' \
  < docs/evidence/aer-9302-vslim2-bench/stand_in.sh
```
