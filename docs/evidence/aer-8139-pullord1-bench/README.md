# AER-8139 (PULLORD1) bench evidence

A pull that raises the cylinder count from 4 to 6, on the Pi 5, without
editing the bench's aircraft profile: `make_served.py` takes the config the
configurator serves the Pi (v42), adds CHT15/16 to its aircraft.ini (with a
fresh `aircraft_ini_sha256`) and CHT15/16 and EGT15/16 gauges to the Engine
screen. `serve.py` serves that as `/device/config` on 127.0.0.1, and `run.sh`
points `config-pull --configurator-url` at it.

`bench_2026-12-15.txt` is the output, in three steps:

1. **Control.** A boot-mode pull installs the panel and restarts pyEfis but
   not fix-gateway: the order the bug produced. pyEfis logs CHT15, CHT16,
   EGT15 and EGT16 "not in the database; shown as failed".
2. **The fix.** A `--maintenance` pull with this branch installs the
   aircraft.ini, sets `c` to 6, restarts fix-gateway (new PID), then pyEfis.
   The new pyEfis PID logs none of those warnings, counted by the grep that
   found the four in step 1.
3. **Restore.** A real `--maintenance` pull from the configurator puts the
   Pi back on v42 with `c: 4`.

This proves the order on a user-scope fix-gateway. The Pi's fix-gateway is a
user unit, so it says nothing about the polkit rule. That rule was checked
separately on the same Pi with a throwaway system unit (see
`pyefis_data/systemd/README.md`). The Beelink run (system fixgw.service) is
not here: this agent holds no Beelink key.

Reproduce (bench lock held; `served_v42.yaml` is the Pi's current
`/device/config` body, fetched with its device token and no If-None-Match):

```bash
scp -r pyefis_data pi:bench-scratch/aer8139/code/
scp make_served.py serve.py run.sh pi:bench-scratch/aer8139/
ssh pi 'flock -w 300 /tmp/pyefis-bench.lock sh ~/bench-scratch/aer8139/run.sh'
```
