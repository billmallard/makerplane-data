# SPDX-License-Identifier: Apache-2.0
"""FUELRING3 (makerplane-data#454): config-pull delivers the profile's cruise
numbers to fix-gateway's fuel plugin.

The plugin reads ``cruise_ff_gph`` and ``cruise_tas_kt`` from its connection
config (fix-gateway plugins/fuel, FUELRING2), both or neither, and with them
gives FUELDEST and FUELRNG a PLANNED figure before the flight first settles.
The configurator serves them as ``fixgw: fuel: {...}`` only when the profile
sets both; config-pull writes them into connections/fuel.yaml.custom, the
overlay fix-gateway lays over the shipped connection file, and owns that
overlay whole.
"""
import argparse

import pytest
import yaml

from pyefis_data import config_pull
from tests.test_aircraft_ini import _served, dirs, valid  # noqa: F401

_FUEL = {"cruise_ff_gph": 9.5, "cruise_tas_kt": 142}
_SHIPPED = "fuel:\n  load: FUEL\n  module: fixgw.plugins.fuel\n  start_rpm: 500\n"


def _served_with(fuel=None):
    """_served() with the fuel section in its fixgw block, as the
    configurator writes it (src/device_prefs.ts)."""
    body = _served()
    if not fuel:
        return body
    lines = "  fuel:\n" + "".join(f"    {k}: {v}\n" for k, v in fuel.items())
    return body.replace("fixgw:\n", "fixgw:\n" + lines, 1)


def _overlay(fcd):
    p = fcd / config_pull._FUEL_REL
    return p.read_text() if p.exists() else None


# ---- what a served block carries ------------------------------------------

def test_served_fuel_reads_both_numbers():
    doc = yaml.safe_load(_served_with(_FUEL))
    assert config_pull._served_fuel(doc["fixgw"]) == _FUEL
    assert config_pull._served_fuel({"ownship_address": "AB4549"}) is None
    assert config_pull._served_fuel(None) is None


@pytest.mark.parametrize("fuel", [
    {"cruise_ff_gph": 9.5},                                   # one without the other
    {"cruise_tas_kt": 142},
    {"cruise_ff_gph": 9.5, "cruise_tas_kt": 142, "reserve_ifr_min": 45},
    {"cruise_ff_gph": 0, "cruise_tas_kt": 142},
    {"cruise_ff_gph": -1, "cruise_tas_kt": 142},
    {"cruise_ff_gph": "9.5", "cruise_tas_kt": 142},
    {"cruise_ff_gph": True, "cruise_tas_kt": 142},
    {"cruise_ff_gph": float("inf"), "cruise_tas_kt": 142},
    {"cruise_ff_gph": 1e-07, "cruise_tas_kt": 142},
    ["cruise_ff_gph"],
])
def test_a_section_the_plugin_would_not_take_is_refused(fuel):
    assert isinstance(config_pull._served_fuel({"fuel": fuel}), tuple)


# ---- the overlay -----------------------------------------------------------

def test_the_cruise_numbers_are_written_into_the_fuel_overlay(dirs):
    cd, fcd = dirs
    (fcd / "connections").mkdir(exist_ok=True)
    (fcd / "connections" / "fuel.yaml").write_text(_SHIPPED)
    res = config_pull._apply_fuel(cd, fcd, {"fuel": dict(_FUEL)})
    assert res == {"fuel": _FUEL, "changed": True}
    assert yaml.safe_load(_overlay(fcd)) == {"fuel": _FUEL}
    # As fix-gateway lays it over the shipped file: the plugin's config gains
    # the two numbers and keeps the rest; the shipped file is not edited.
    assert config_pull._with_overlay(fcd, "connections/fuel.yaml")["fuel"] == \
        dict(yaml.safe_load(_SHIPPED)["fuel"], **_FUEL)
    assert (fcd / "connections" / "fuel.yaml").read_text() == _SHIPPED
    # The same numbers again: nothing changes, so no fix-gateway restart.
    assert config_pull._apply_fuel(cd, fcd, {"fuel": dict(_FUEL)}) == \
        {"fuel": _FUEL, "changed": False}
    # One changed: the overlay follows.
    res = config_pull._apply_fuel(cd, fcd, {"fuel": dict(_FUEL, cruise_tas_kt=150)})
    assert res["changed"] and yaml.safe_load(_overlay(fcd))["fuel"]["cruise_tas_kt"] == 150


def test_no_section_and_none_written_before_touches_nothing(dirs):
    cd, fcd = dirs
    assert config_pull._apply_fuel(cd, fcd, {"ownship_address": "AB4549"}) == \
        {"fuel": {}, "changed": False}
    assert _overlay(fcd) is None


def test_numbers_the_profile_unsets_remove_the_overlay_config_pull_wrote(dirs):
    cd, fcd = dirs
    config_pull._apply_fuel(cd, fcd, {"fuel": dict(_FUEL)})
    res = config_pull._apply_fuel(cd, fcd, {})
    assert res == {"fuel": {}, "changed": True}
    assert _overlay(fcd) is None
    assert "fixgw_fuel" not in config_pull._load_record(cd)


def test_an_overlay_edited_since_is_left_when_the_profile_unsets_them(dirs):
    cd, fcd = dirs
    config_pull._apply_fuel(cd, fcd, {"fuel": dict(_FUEL)})
    edited = _overlay(fcd) + "  tabs_gal: 30.0\n"
    (fcd / config_pull._FUEL_REL).write_text(edited)
    res = config_pull._apply_fuel(cd, fcd, None)
    assert res == {"fuel": {}, "changed": False}
    assert _overlay(fcd) == edited
    assert "fixgw_fuel" not in config_pull._load_record(cd)


def test_an_overlay_config_pull_did_not_write_is_never_replaced(dirs):
    cd, fcd = dirs
    (fcd / "connections").mkdir(exist_ok=True)
    mine = "fuel:\n  tabs_gal: 30.0\n"
    (fcd / config_pull._FUEL_REL).write_text(mine)
    res = config_pull._apply_fuel(cd, fcd, {"fuel": dict(_FUEL)})
    assert res["changed"] is False and "not written by config-pull" in res["skipped"]
    assert _overlay(fcd) == mine


def test_a_malformed_section_changes_nothing(dirs):
    cd, fcd = dirs
    config_pull._apply_fuel(cd, fcd, {"fuel": dict(_FUEL)})
    before = _overlay(fcd)
    res = config_pull._apply_fuel(cd, fcd, {"fuel": {"cruise_ff_gph": 9.5}})
    assert res["changed"] is False and "exactly" in res["skipped"]
    assert _overlay(fcd) == before


def test_install_config_writes_the_overlay_without_maintenance(dirs, valid):
    # Like the glide numbers: written at once, read when fix-gateway next
    # starts; restarted only in maintenance mode (the CLI's call).
    cd, fcd = dirs
    s = config_pull.install_config(_served_with(_FUEL), cd=cd, fcd=fcd)
    assert s["fuel"] == {"fuel": _FUEL, "changed": True}
    assert yaml.safe_load(_overlay(fcd)) == {"fuel": _FUEL}
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd)
    assert s["fuel"]["changed"] is True and _overlay(fcd) is None


def test_rollback_removes_an_overlay_the_failed_install_created(dirs, valid):
    cd, fcd = dirs
    config_pull.install_config(_served_with(_FUEL), cd=cd, fcd=fcd)
    assert _overlay(fcd) is not None
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd)
    assert _overlay(fcd) is None


def test_rollback_puts_a_changed_overlay_back(dirs, valid):
    cd, fcd = dirs
    config_pull.install_config(_served_with(_FUEL), cd=cd, fcd=fcd)
    before = _overlay(fcd)
    config_pull.install_config(_served_with(dict(_FUEL, cruise_ff_gph=11)), cd=cd, fcd=fcd)
    assert _overlay(fcd) != before
    config_pull.rollback_fixgw(cd=cd, fcd=fcd)
    assert _overlay(fcd) == before


# ---- the CLI says what it did ----------------------------------------------

def test_cli_reports_the_cruise_numbers_and_restarts_fixgw_only_in_maintenance(
        dirs, valid, tmp_path, monkeypatch, capsys):
    from pyefis_data import cli
    from pyefis_data.config import write_config
    cd, fcd = dirs
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    restarts = []
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify",
                        lambda: restarts.append("fixgw") or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_and_verify", lambda **kw: config_pull.RESTART_OK)
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _served_with(_FUEL), '"v5-p1"'))

    def run(maintenance=False):
        return cli.cmd_config_pull(argparse.Namespace(
            config=str(data), configurator_url=None, no_restart=False, wait_online=0,
            maintenance=maintenance))
    assert run() == 0
    out = capsys.readouterr()
    assert "fix-gateway cruise numbers: cruise_ff_gph 9.5, cruise_tas_kt 142" in out.out
    assert "the cruise numbers apply when it next starts" in out.err
    assert restarts == []
    (fcd / config_pull._FUEL_REL).unlink()
    assert run(maintenance=True) == 0
    assert restarts == ["fixgw"]
