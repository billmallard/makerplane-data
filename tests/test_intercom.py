# SPDX-License-Identifier: Apache-2.0
"""AUD3 (makerplane-data#294): config-pull sets fix-gateway's headset
station count ``h`` from the profile's intercom section.

The served ``fixgw:`` block's ``intercom: {stations, mixer}`` is checked,
staged outside maintenance mode, and in it written as ``h`` in fix-gateway's
``database/variables.yaml`` -- the line added when the device's copy of the
config predates ``h``. Pure file logic against fake config dirs, plus one
check through fix-gateway's real database loader when it is importable.
"""
import argparse
import os
import subprocess
import sys
import textwrap

import pytest
import yaml

from pyefis_data import config_pull

# The bench Pi's variables.yaml shape (2026-12-05): no h, comments after
# the values. fix-gateway skips every key templated on a missing variable.
_VARS = textwrap.dedent('''\
    # This is where you define how many engines you have and such
    # You could also add additional variables too
    variables:
      e: 1  # Engines
      c: 4  # Cylinders
      t: 3  # Fuel Tanks
      k: 32 # ADS-B traffic slots
    ''')
_H_LINE = f"  h: 4  # {config_pull._VARS_H_COMMENT}\n"
_PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n"


def _served(stations=4, mixer="none"):
    return _PANEL + f"fixgw:\n  intercom:\n    stations: {stations}\n    mixer: {mixer}\n"


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    cd = tmp_path / "pyefis"
    (cd / "main").mkdir(parents=True)
    (cd / "screens").mkdir()
    (cd / "main" / "default.yaml").write_text("defaultScreen: PFD\n")
    (cd / "preferences.yaml.custom").write_text("includes: {}\n")
    fcd = tmp_path / "fixgw"
    (fcd / "database").mkdir(parents=True)
    (fcd / "database" / "variables.yaml").write_text(_VARS)
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(fcd))
    monkeypatch.setenv("PYEFIS_CONFIG_DIR", str(cd))
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "legacy_overlay", lambda cd, scope=None: config_pull.LEGACY_NONE)
    return cd, fcd


def _h(fcd):
    return yaml.safe_load((fcd / "database" / "variables.yaml").read_text())["variables"].get("h")


# ---- the served block -------------------------------------------------------

def test_served_section_parses():
    doc = yaml.safe_load(_served(4, "icom1"))
    assert config_pull._served_intercom(doc["fixgw"]) == {"stations": 4, "mixer": "icom1"}


def test_no_section_means_not_managed():
    assert config_pull._served_intercom(None) is None
    assert config_pull._served_intercom({"ownship_address": "AB4549"}) is None


@pytest.mark.parametrize("ic, why", [
    ({"stations": 9, "mixer": "none"}, "1 to 8"),
    ({"stations": 0, "mixer": "none"}, "1 to 8"),
    ({"stations": "4", "mixer": "none"}, "1 to 8"),
    ({"stations": True, "mixer": "none"}, "1 to 8"),
    ({"stations": 4, "mixer": "digital"}, "mixer"),
    ({"stations": 4}, "mixer"),
    (4, "mapping"),
])
def test_a_bad_section_is_refused_with_a_reason(ic, why):
    res = config_pull._served_intercom({"intercom": ic})
    assert isinstance(res, tuple) and res[0] is config_pull._MALFORMED
    assert why in res[1]


# ---- the variables.yaml edit ------------------------------------------------

def test_put_var_adds_h_after_the_last_variable_keeping_every_line():
    new = config_pull._put_var(_VARS, "h", 4, config_pull._VARS_H_COMMENT)
    assert new == _VARS + _H_LINE
    assert yaml.safe_load(new)["variables"] == {"e": 1, "c": 4, "t": 3, "k": 32, "h": 4}


def test_put_var_edits_an_existing_h_in_place():
    have = _VARS + "  h: 4  # Headset stations\n"
    assert config_pull._put_var(have, "h", 2, "x") == _VARS + "  h: 2  # Headset stations\n"
    assert config_pull._put_var(have, "h", 4, "x") == have


def test_put_var_adds_before_a_following_mapping():
    text = "variables:\n  e: 1\n\n# more\nother: 1\n"
    new = config_pull._put_var(text, "h", 3, "c")
    assert yaml.safe_load(new) == {"variables": {"e": 1, "h": 3}, "other": 1}
    assert new.startswith("variables:\n  e: 1\n  h: 3  # c\n")


@pytest.mark.parametrize("text", [
    "variables: {e: 1}\n",                       # a flow form the edit does not know
    "variables:\n  h: four\n",
    "- a list\n",
    "key: [unclosed\n",
    "other: 1\n",                                # no variables mapping at all
])
def test_put_var_refuses_what_it_cannot_edit_safely(text):
    assert config_pull._put_var(text, "h", 4, "c") is None


# ---- stage, then install in maintenance mode --------------------------------

def test_a_four_station_profile_gives_fixgw_h_4_in_maintenance(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"] == {"state": "installed", "changed": True, "stations": 4, "mixer": "none"}
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS + _H_LINE
    assert _h(fcd) == 4
    again = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert again["intercom"]["state"] == "unchanged" and again["intercom"]["changed"] is False


def test_outside_maintenance_h_is_only_staged(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd)
    assert s["intercom"]["state"] == "pending" and s["intercom"]["changed"] is False
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    assert config_pull.pending_intercom(cd) == 4
    res = config_pull.install_pending_intercom(cd, fcd)
    assert res == {"state": "installed", "changed": True, "stations": 4}
    assert _h(fcd) == 4 and config_pull.pending_intercom(cd) is None


def test_h_is_lowered_as_well_as_raised(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(8), cd=cd, fcd=fcd, maintenance=True)
    assert _h(fcd) == 8
    config_pull.install_config(_served(2), cd=cd, fcd=fcd, maintenance=True)
    assert _h(fcd) == 2
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS + _H_LINE.replace("h: 4", "h: 2")


def test_no_section_leaves_h_alone_and_drops_a_staged_count(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(6), cd=cd, fcd=fcd)
    assert config_pull.pending_intercom(cd) == 6
    s = config_pull.install_config(_PANEL, cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"] == {"state": None, "changed": False}
    assert config_pull.pending_intercom(cd) is None
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_a_count_matching_h_drops_the_staged_one(dirs):
    cd, fcd = dirs
    (fcd / "database" / "variables.yaml").write_text(_VARS + _H_LINE)
    config_pull._update_record(cd, "fixgw_stations_pending", 6)
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd)
    assert s["intercom"]["state"] == "unchanged"
    assert config_pull.pending_intercom(cd) is None


def test_a_malformed_section_changes_nothing(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(9), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] is None and "1 to 8" in s["intercom"]["skipped"]
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_an_h_that_cannot_be_set_stays_staged(dirs):
    cd, fcd = dirs
    (fcd / "database" / "variables.yaml").write_text("variables: {e: 1}\n")
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "pending" and "h: 4" in s["intercom"]["skipped"]
    assert config_pull.pending_intercom(cd) == 4
    assert (fcd / "database" / "variables.yaml").read_text() == "variables: {e: 1}\n"


def test_rollback_puts_h_back(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert _h(fcd) == 4
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_h_lands_before_the_aircraft_ini_dry_run(dirs, monkeypatch):
    # The dry run builds fix-gateway's database, which has no per-station
    # audio keys while h is missing; so the count is written first.
    import hashlib
    cd, fcd = dirs
    (fcd / "init_data").mkdir()
    (fcd / "default.yaml").write_text('initialization files:\n  - "{CONFIG}/init_data/default.ini"\n')
    seen = []
    monkeypatch.setattr(config_pull, "validate_ini", lambda fcd, staged: seen.append(_h(fcd)) or (True, ""))
    ini = "IAS.Vne = 160\n"
    sha = hashlib.sha256(ini.encode()).hexdigest()
    text = (_served(4) + f'  aircraft_ini_sha256: "{sha}"\n  aircraft_ini: |\n    IAS.Vne = 160\n')
    s = config_pull.install_config(text, cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["intercom"]["state"] == "installed"
    assert seen == [4]


# ---- the CLI ------------------------------------------------------------------

def test_cli_stages_on_boot_and_installs_and_restarts_in_maintenance(dirs, tmp_path,
                                                                      monkeypatch, capsys):
    from pyefis_data import cli
    from pyefis_data.config import write_config
    cd, fcd = dirs
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4})
    restarts = []
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify",
                        lambda: restarts.append(_h(fcd)) or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_and_verify", lambda **kw: config_pull.RESTART_OK)
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)

    def args(maintenance=False):
        return argparse.Namespace(config=str(data), configurator_url=None, no_restart=False,
                                  wait_online=0, maintenance=maintenance)

    # The boot pull: staged, fix-gateway untouched.
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _served(4, "icom1"), '"v5-p1"'))
    assert cli.cmd_config_pull(args()) == 0
    err = capsys.readouterr().err
    assert restarts == [] and _h(fcd) is None
    assert "headset station count 4 is staged" in err and "--maintenance" in err
    assert "audio mixer 'icom1' not applied" in err
    # Next pull is a 304, on the ground: the staged count is installed and
    # fix-gateway restarted on it.
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("up-to-date", 5, None, None))
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == [4]
    assert "set fix-gateway's headset station count to 4" in capsys.readouterr().out
    # Again: nothing pending, nothing restarted.
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == [4]


# ---- fix-gateway's own loader -------------------------------------------------

# Run by an interpreter that can import fix-gateway: build its database from
# a config dir holding our variables.yaml and an AUDhRX template entry (the
# AUD0 brief's per-station key), and print which station keys exist.
_LOADER = r"""
import os, sys, logging
logging.disable(logging.CRITICAL)
from fixgw import database
database.init(os.path.join(sys.argv[1], "database.yaml"))
have = set(database.listkeys())
print(" ".join(k for k in ["AUD%dRX" % n for n in range(1, 10)] if k in have))
sys.stdout.flush()
os._exit(0)
"""


def _fixgw_python():
    """An interpreter that imports fix-gateway, or None: FIXGW_PYTHON, else
    this one."""
    py = os.environ.get("FIXGW_PYTHON") or sys.executable
    ok = subprocess.run([py, "-c", "import fixgw.database"], capture_output=True).returncode == 0
    return py if ok else None


def test_four_stations_through_fixgws_real_loader(dirs):
    # The revised done-when: a 4-station profile gives the gateway h: 4, so
    # AUD1RX to AUD4RX exist and AUD5RX does not. Skipped where fix-gateway
    # cannot be imported (CI); run with FIXGW_PYTHON or fix-gateway's src on
    # PYTHONPATH.
    py = _fixgw_python()
    if py is None:
        pytest.skip("fix-gateway is not importable here")
    cd, fcd = dirs
    (fcd / "database.yaml").write_text(
        "include:\n- database/variables.yaml\nentries:\n- include: database/audio.yaml\n")
    (fcd / "database" / "audio.yaml").write_text(
        "items:\n- key: AUDhRX\n  description: Station %h radio listen\n  type: bool\n"
        "  initial: true\n  tol: 0\n")

    def keys():
        out = subprocess.run([py, "-c", _LOADER, str(fcd)], capture_output=True, text=True,
                             timeout=60)
        assert out.returncode == 0, out.stderr
        return out.stdout.split()

    assert keys() == []                     # the device's own copy: no h, no station keys
    config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert keys() == ["AUD1RX", "AUD2RX", "AUD3RX", "AUD4RX"]
    config_pull.install_config(_served(8), cd=cd, fcd=fcd, maintenance=True)
    assert keys() == [f"AUD{n}RX" for n in range(1, 9)]
