# pyefis_data/systemd

Units and rules `pyefis-data` installs on the device.

| File | Installs to | What |
|---|---|---|
| `pyefis-data.service`, `pyefis-data.timer` | `~/.config/systemd/user/` | daily pack update (user units) |
| `pyefis-config-pull.service` | `~/.config/systemd/user/` | panel-config pull on boot (user unit) |
| `99-makerplane-data.rules` | `/etc/udev/rules.d/` | USB stick plugged in: start the import service |
| `makerplane-usb-import@.service` | `/etc/systemd/system/` | the USB import (system template unit) |
| `usb-import.sh` | `/usr/local/lib/makerplane/` | what that unit runs |
| `50-makerplane-fixgw.rules` | `/etc/polkit-1/rules.d/` | lets the pyEfis user restart a *system* fix-gateway unit |

## fix-gateway restart (PULLORD1)

`pyefis-data config-pull --maintenance` restarts fix-gateway when the pull
changed its config (an aircraft.ini, the intercom section, the ownship
address, a handed-back `variables.yaml`), checks that it stays up, and only
then restarts pyEfis. pyEfis subscribes to fix-gateway's keys when it starts,
so a pyEfis started against the old gateway shows every new key (CHT15 when the
cylinder count went from 4 to 6) as failed until it is restarted again.

If the gateway restart fails, or the gateway does not stay up on its new
config, the pull leaves pyEfis running on the panel it is showing, says so, and
exits 1.

Where fix-gateway runs decides whether it needs anything:

- **User unit** (`systemctl --user`, the Pi 5 image): nothing; the pyEfis user
  owns it.
- **System unit** (`/etc/systemd/system/fixgw.service`; the Beelink, per the
  2026-12-14 report): systemd
  refuses the restart from the unprivileged pyEfis user with "Interactive
  authentication required". Install the polkit rule, which grants start, stop
  and restart of `fixgw.service` / `fixgateway.service` to one group and
  nothing else:

  ```bash
  sudo groupadd -f makerplane-fixgw
  sudo usermod -aG makerplane-fixgw "$USER"        # the user that runs pyEfis
  sudo install -m 0644 pyefis_data/systemd/50-makerplane-fixgw.rules /etc/polkit-1/rules.d/
  # log out and in again (or reboot), then, as that user and without sudo:
  systemctl restart fixgw.service </dev/null && echo ok
  ```

  polkit reloads rules files on its own, but it checks the groups of the
  *calling process*, not the group database: until the user logs in again,
  or the device reboots, neither a shell nor the user's systemd manager (which
  runs the boot pull) carries the new group, and the restart is still refused.
  Checked on the Pi 5 (polkit 126) with a throwaway system `fixgw.service`:
  refused with no rule; with the rule, start, stop and restart allowed;
  `reload-or-restart`, `enable` and the same restart of any other unit still
  refused; refused for a process without the group even though the group
  database had it. Whatever installs a system `fixgw.service` on an image
  should install this rule beside it.
