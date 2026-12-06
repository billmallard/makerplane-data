<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AER-7361 (AUD3): the intercom on the Pi 5 bench, 2026-12-06

`bench_2026-12-06.txt` is the full output of one run on the Pi 5 bench
(`10.110.10.199`). This branch's config-pull wrote the intercom into
fix-gateway's `preferences.yaml.custom`, and the live gateway was asked which
station keys it had.

**Bench state.** pyEfis, fix-gateway and makerplane-data were on `dev`, deployed
by `bench-deploy.sh --bench pi5` at 10:3xZ. fix-gateway was at `ab29d087` (AUD1,
#407, with #408's `variables:` override). The bench's `database/variables.yaml`
was edited (CYL3 set `c`), so fix-gateway no longer updates it and it has no `h`
line. Its `default.yaml` was edited (config-pull's aircraft.ini entry), so it
does not list `AUDIO_CONFIG`.

**The served block was injected, not pulled.** `step.py` calls
`config_pull._apply_intercom` with `{"intercom": {"stations": N, "mixer": "none"}}`
in maintenance mode, and restarts fix-gateway when the file changed. The
bench's aircraft profile was not edited. The configurator side (profile, save
check, served block) is covered by `configurator/test/intercom.test.mjs`.

| Step | Station keys on the gateway (netfix `getList`) |
|---|---|
| Before | none (no `h` anywhere, so fix-gateway skips the block) |
| 2 stations | `AUD1RX AUD2RX` |
| 6 stations | `AUD1RX` .. `AUD6RX` |
| 6 again | `unchanged`, no restart |
| Section removed | none |

Two stations is the case that tells the routes apart: fix-gateway ships `h: 4`,
so a device that still reads the shipped value would show four.

After the run, `preferences.yaml.custom` was byte-identical to before (`cmp`),
`variables.yaml` kept its sha256, and `fixgw` and `pyefis` were active. The
`audio` plugin did not load, because `default.yaml` lacks `AUDIO_CONFIG`.
config-pull says so in its `warning`.

## Regenerate

Under the bench lock, with this branch's `pyefis_data` unpacked in
`/tmp/aer7361` on the Pi:

```sh
P=~/pyefis-data-venv/bin/python3; F=~/fix-gateway/.venv/bin/python
flock -o -w 900 /tmp/pyefis-bench.lock sh -c "
  $P step.py 2; sleep 3; $F probe.py
  $P step.py 6; sleep 3; $F probe.py
  $P step.py off; sleep 3; $F probe.py"
```
