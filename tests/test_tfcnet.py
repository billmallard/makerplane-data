# SPDX-License-Identifier: Apache-2.0
"""TFCNET7 (makerplane-data#442): config-pull turns on fix-gateway's tfcnet
plugin (internet traffic, fix-gateway TFCNET2) from the profile's internet
traffic section.

The served ``fixgw:`` block's ``tfcnet: {provider, radius_nm[, api_key]}`` is
checked, staged outside maintenance mode, and in it written as ``enabled:
TFCNET: true`` (marked) in fix-gateway's preferences.yaml.custom plus a
config-pull-owned connections/tfcnet.yaml.custom overlay. It is refused
beside a stratux plugin running with traffic on. Pure file logic against
fake config dirs, plus a check through fix-gateway's real config loader when
a fix-gateway with the plugin is importable.
"""
import argparse
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from pyefis_data import config_pull

_PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n"
_CUSTOM = "enabled:\n  CAS: true\n  FLIGHTPLAN: true\n"
_MARK = config_pull._TFCNET_MARK
_REAL_PROBE = config_pull.fixgw_has_tfcnet      # before the fixture stubs it


def _served(provider=None, radius=40, key=None):
    if provider is None:
        return _PANEL
    return (_PANEL + f'fixgw:\n  tfcnet:\n    provider: "{provider}"\n    radius_nm: {radius}\n'
            + (f'    api_key: "{key}"\n' if key is not None else ""))


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    cd = tmp_path / "pyefis"
    (cd / "main").mkdir(parents=True)
    (cd / "screens").mkdir()
    (cd / "main" / "default.yaml").write_text("defaultScreen: PFD\n")
    (cd / "preferences.yaml.custom").write_text("includes: {}\n")
    fcd = tmp_path / "fixgw"
    (fcd / "connections").mkdir(parents=True)
    (fcd / "preferences.yaml").write_text(
        "includes:\n  STRATUX_CONFIG: connections/stratux.yaml\n"
        "enabled:\n  STRATUX: false\n  TFCNET: false\n")
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    (fcd / "connections" / "stratux.yaml").write_text(
        "stratux:\n  load: STRATUX\n  traffic: true\n")
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(fcd))
    monkeypatch.setenv("PYEFIS_CONFIG_DIR", str(cd))
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "legacy_overlay", lambda cd, scope=None: config_pull.LEGACY_NONE)
    monkeypatch.setattr(config_pull, "fixgw_has_tfcnet", lambda: True)
    return cd, fcd


def _custom_text(fcd):
    return (fcd / "preferences.yaml.custom").read_text()


def _custom(fcd):
    return yaml.safe_load(_custom_text(fcd))


def _overlay(fcd):
    p = fcd / "connections" / "tfcnet.yaml.custom"
    return yaml.safe_load(p.read_text()) if p.exists() else None


# ---- the served section -------------------------------------------------------

def test_served_section_parses():
    assert config_pull._served_tfcnet(None) is None
    assert config_pull._served_tfcnet({}) is None
    assert config_pull._served_tfcnet({"tfcnet": {"provider": "adsb.fi", "radius_nm": 40}}) \
        == {"provider": "adsb.fi", "radius_nm": 40}
    assert config_pull._served_tfcnet(
        {"tfcnet": {"provider": "adsb.lol", "radius_nm": 250, "api_key": "a.b-c"}}) \
        == {"provider": "adsb.lol", "radius_nm": 250, "api_key": "a.b-c"}


@pytest.mark.parametrize("t", [
    "adsb.fi", [], {"provider": "adsb.one", "radius_nm": 40},
    {"provider": "adsb.fi", "radius_nm": 0}, {"provider": "adsb.fi", "radius_nm": 251},
    {"provider": "adsb.fi", "radius_nm": 40.0}, {"provider": "adsb.fi", "radius_nm": True},
    {"provider": "adsb.fi", "radius_nm": "40"},
    {"provider": "adsb.lol", "radius_nm": 40, "api_key": "a b"},
    {"provider": "adsb.lol", "radius_nm": 40, "api_key": 12345},
    {"provider": "adsb.lol", "radius_nm": 40, "api_key": ""},
    {"provider": "adsb.fi", "radius_nm": 40, "url": "https://example.invalid/{lat}"},
])
def test_a_bad_section_is_refused_with_a_reason(t):
    r = config_pull._served_tfcnet({"tfcnet": t})
    assert isinstance(r, tuple) and r[0] is config_pull._MALFORMED and r[1]


# ---- the install --------------------------------------------------------------

def test_it_turns_the_plugin_on_and_writes_the_overlay(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served("adsb.fi", 60), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"] == {"state": "installed", "changed": True, "provider": "adsb.fi",
                           "radius_nm": 60, "key": False}
    assert _custom(fcd)["enabled"] == {"CAS": True, "FLIGHTPLAN": True, "TFCNET": True}
    assert f"  TFCNET: true  {_MARK}\n" in _custom_text(fcd)
    assert _custom_text(fcd).startswith(_CUSTOM)                  # every other line kept
    assert _overlay(fcd) == {"tfcnet": {"provider": "adsb.fi", "radius_nm": 60}}


def test_the_overlay_is_owner_only_and_carries_the_key_as_a_string(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served("adsb.lol", 40, "1234567"), cd=cd, fcd=fcd,
                                   maintenance=True)
    assert s["tfcnet"]["key"] is True and "1234567" not in repr(s["tfcnet"])   # never in the result
    assert _overlay(fcd)["tfcnet"]["api_key"] == "1234567"
    mode = stat.S_IMODE(os.stat(fcd / "connections" / "tfcnet.yaml.custom").st_mode)
    assert mode == 0o600


def test_a_second_pull_changes_nothing(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    before = (_custom_text(fcd), _overlay(fcd))
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "unchanged" and s["tfcnet"]["changed"] is False
    assert (_custom_text(fcd), _overlay(fcd)) == before


def test_a_new_provider_rewrites_the_overlay_and_drops_the_key(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.lol", 40, "k1"), cd=cd, fcd=fcd, maintenance=True)
    s = config_pull.install_config(_served("adsb.fi", 25), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "installed" and s["tfcnet"]["changed"]
    assert _overlay(fcd) == {"tfcnet": {"provider": "adsb.fi", "radius_nm": 25}}
    assert _custom_text(fcd).count("  TFCNET:") == 1


def test_outside_maintenance_it_is_only_staged(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd)
    assert s["tfcnet"]["state"] == "pending"
    assert _custom_text(fcd) == _CUSTOM and _overlay(fcd) is None
    assert config_pull.pending_tfcnet(cd) == {"provider": "adsb.fi", "radius_nm": 40}
    r = config_pull.install_pending_tfcnet(cd, fcd)
    assert r["state"] == "installed" and _custom(fcd)["enabled"]["TFCNET"] is True
    assert config_pull.pending_tfcnet(cd) is None


def test_off_removes_the_flag_and_the_overlay_and_is_staged_too(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd)
    assert s["tfcnet"]["state"] == "pending" and _custom(fcd)["enabled"]["TFCNET"] is True
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"] == {"state": "removed", "changed": True}
    assert _custom_text(fcd) == _CUSTOM and _overlay(fcd) is None
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"] == {"state": None, "changed": False}


def test_no_section_and_nothing_written_touches_nothing(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"] == {"state": None, "changed": False}
    assert _custom_text(fcd) == _CUSTOM and _overlay(fcd) is None


def test_a_builders_own_flag_is_left_when_config_pull_wrote_nothing(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM + "  TFCNET: true\n")
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] is None
    assert _custom(fcd)["enabled"]["TFCNET"] is True


def test_an_overlay_config_pull_did_not_write_is_never_replaced(dirs):
    cd, fcd = dirs
    own = "tfcnet:\n  url: https://example.invalid/v2/point/{lat}/{lon}/{nm}\n"
    (fcd / "connections" / "tfcnet.yaml.custom").write_text(own)
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert "was not written by config-pull" in s["tfcnet"]["skipped"]
    assert (fcd / "connections" / "tfcnet.yaml.custom").read_text() == own
    assert _custom_text(fcd) == _CUSTOM
    assert config_pull.pending_tfcnet(cd) is not None              # stays staged


def test_an_overlay_edited_since_is_kept_when_turned_off(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    p = fcd / "connections" / "tfcnet.yaml.custom"
    p.write_text(p.read_text() + "  timeout_s: 8\n")
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "removed"
    assert "TFCNET" not in _custom(fcd)["enabled"] and p.exists()


def test_a_malformed_section_changes_nothing(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    before = (_custom_text(fcd), _overlay(fcd))
    s = config_pull.install_config(_served("adsb.fi", 400), cd=cd, fcd=fcd, maintenance=True)
    assert "radius_nm" in s["tfcnet"]["skipped"] and s["tfcnet"]["changed"] is False
    assert (_custom_text(fcd), _overlay(fcd)) == before


@pytest.mark.parametrize("text", ["enabled: {CAS: true}\n", "enabled: [CAS]\n"])
def test_a_preferences_file_it_cannot_edit_safely_keeps_the_change_staged(dirs, text):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(text)
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert "could not edit" in s["tfcnet"]["skipped"]
    assert _custom_text(fcd) == text and _overlay(fcd) is None
    assert config_pull.pending_tfcnet(cd) is not None


# ---- one traffic source per installation --------------------------------------

def test_refused_beside_stratux_traffic(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM + "  STRATUX: true\n")
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert "stratux plugin is on with traffic: true" in s["tfcnet"]["skipped"]
    assert "TFCNET" not in _custom(fcd)["enabled"] and _overlay(fcd) is None
    assert config_pull.pending_tfcnet(cd) is None                  # asked again next pull


def test_stratux_traffic_set_false_in_its_overlay_lets_it_on(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM + "  STRATUX: true\n")
    (fcd / "connections" / "stratux.yaml.custom").write_text("stratux:\n  traffic: false\n")
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "installed"


def test_stratux_traffic_defaults_on_and_follows_its_include(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(
        _CUSTOM + "  STRATUX: true\nincludes:\n  STRATUX_CONFIG: connections/my_stratux.yaml\n")
    (fcd / "connections" / "my_stratux.yaml").write_text("stratux:\n  load: STRATUX\n")
    assert "traffic: true" in config_pull._stratux_traffic(fcd)
    (fcd / "connections" / "my_stratux.yaml").write_text("stratux:\n  traffic: false\n")
    assert config_pull._stratux_traffic(fcd) is None


def test_the_stratux_check_is_made_again_when_the_staged_change_installs(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd)     # staged
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM + "  STRATUX: true\n")
    r = config_pull.install_pending_tfcnet(cd, fcd)
    assert r["state"] is None and "stratux" in r["skipped"]
    assert "TFCNET" not in _custom(fcd)["enabled"]


# ---- the device's fix-gateway -------------------------------------------------

@pytest.mark.parametrize("has", [False, None])
def test_without_the_plugin_the_change_stays_staged(dirs, monkeypatch, has):
    cd, fcd = dirs
    monkeypatch.setattr(config_pull, "fixgw_has_tfcnet", lambda: has)
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert "tfcnet plugin" in s["tfcnet"]["skipped"]
    assert _custom_text(fcd) == _CUSTOM and config_pull.pending_tfcnet(cd) is not None


def test_the_probe_asks_the_device_fixgw(tmp_path, monkeypatch):
    site = tmp_path / "site" / "fixgw"
    (site / "plugins").mkdir(parents=True)
    (site / "__init__.py").write_text("")
    (site / "plugins" / "__init__.py").write_text("")
    (site / "cfg.py").write_text("")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "site"))
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: ("fixgw", "user"))
    monkeypatch.setattr(config_pull, "_fixgw_python", lambda scope, unit: (sys.executable, None))
    assert _REAL_PROBE() is False                                  # no tfcnet plugin
    (site / "plugins" / "tfcnet.py").write_text("")
    assert _REAL_PROBE() is False                                  # no overlays
    (site / "cfg.py").write_text('OVERLAY_SUFFIX = ".custom"\n')
    assert _REAL_PROBE() is True
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: None)
    assert _REAL_PROBE() is None


# A default.yaml config-pull's aircraft.ini entry edited (the bench Pi's,
# 2026-12-24): fix-gateway never adds TFCNET_CONFIG to it.
_MAIN = """\
# Comments survive.
connections:
  include:
  - NETFIX_CONFIG
  - STRATUX_CONFIG
  - MGL_CONFIG
initialization files:
   - "{CONFIG}/init_data/default.ini"
   - "{CONFIG}/init_data/aircraft.ini"
"""


def _main(fcd):
    return (fcd / "default.yaml").read_text()


def test_an_edited_default_yaml_gets_tfcnet_config_and_loses_it_again(dirs, capsys):
    cd, fcd = dirs
    (fcd / "default.yaml").write_text(_MAIN)
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "installed" and s["tfcnet"]["include_added"] is True
    doc = yaml.safe_load(_main(fcd))
    assert doc["connections"]["include"] == ["NETFIX_CONFIG", "STRATUX_CONFIG", "MGL_CONFIG",
                                             "TFCNET_CONFIG"]
    assert f"  - TFCNET_CONFIG  {_MARK}\n" in _main(fcd)
    assert _main(fcd).startswith("# Comments survive.\n")
    assert doc["initialization files"][-1] == "{CONFIG}/init_data/aircraft.ini"
    from pyefis_data import cli
    cli._report_tfcnet(s["tfcnet"])
    assert "added TFCNET_CONFIG to fix-gateway's default.yaml" in capsys.readouterr().out
    # Again: listed now, so nothing changes.
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "unchanged"
    # Off: the line config-pull added goes with the flag; every other line stays.
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "removed" and _main(fcd) == _MAIN


def test_a_listed_entry_is_left_alone_on_and_off(dirs):
    cd, fcd = dirs
    shipped = _MAIN.replace("  - MGL_CONFIG\n", "  - MGL_CONFIG\n  - TFCNET_CONFIG\n")
    (fcd / "default.yaml").write_text(shipped)
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert "include_added" not in s["tfcnet"] and _main(fcd) == shipped
    config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert _main(fcd) == shipped                       # not config-pull's line


def test_an_install_already_made_without_the_entry_adds_it_on_the_next_pull(dirs):
    # A device that pulled with #450's code, which only warned.
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    (fcd / "default.yaml").write_text(_MAIN)
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert s["tfcnet"]["state"] == "installed" and "TFCNET_CONFIG" in _main(fcd)


@pytest.mark.parametrize("main", ["connections: {include: [NETFIX_CONFIG]}\n",
                                  "connections:\n  include: NETFIX_CONFIG\n"])
def test_a_default_yaml_it_cannot_edit_safely_keeps_the_change_staged(dirs, main):
    cd, fcd = dirs
    (fcd / "default.yaml").write_text(main)
    s = config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert "does not list TFCNET_CONFIG" in s["tfcnet"]["skipped"]
    assert _main(fcd) == main and _custom_text(fcd) == _CUSTOM and _overlay(fcd) is None
    assert config_pull.pending_tfcnet(cd) is not None


def test_rollback_puts_default_yaml_back(dirs):
    cd, fcd = dirs
    (fcd / "default.yaml").write_text(_MAIN)
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert config_pull.rollback_fixgw(cd, fcd) is True
    assert _main(fcd) == _MAIN


# ---- rollback -----------------------------------------------------------------

def test_rollback_removes_the_overlay_the_failed_install_created(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert _overlay(fcd) is not None
    assert config_pull.rollback_fixgw(cd, fcd) is True
    assert _overlay(fcd) is None and _custom_text(fcd) == _CUSTOM


def test_rollback_puts_the_previous_overlay_back_owner_only(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("adsb.lol", 40, "k1"), cd=cd, fcd=fcd, maintenance=True)
    before = (fcd / "connections" / "tfcnet.yaml.custom").read_text()
    config_pull.install_config(_served("adsb.fi"), cd=cd, fcd=fcd, maintenance=True)
    assert config_pull.rollback_fixgw(cd, fcd) is True
    p = fcd / "connections" / "tfcnet.yaml.custom"
    assert p.read_text() == before and stat.S_IMODE(os.stat(p).st_mode) == 0o600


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
                        lambda: restarts.append(_overlay(fcd)) or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_and_verify", lambda **kw: config_pull.RESTART_OK)
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)

    def args(maintenance=False):
        return argparse.Namespace(config=str(data), configurator_url=None, no_restart=False,
                                  wait_online=0, maintenance=maintenance)

    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _served("adsb.lol", 30, "k1"), '"v5-p1"'))
    assert cli.cmd_config_pull(args()) == 0
    out = capsys.readouterr()
    assert restarts == [] and _custom_text(fcd) == _CUSTOM
    assert "internet traffic (adsb.lol, 30 nm, with your key) is staged" in out.err
    assert "--maintenance" in out.err and "k1" not in out.err + out.out
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("up-to-date", 5, None, None))
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == [{"tfcnet": {"provider": "adsb.lol", "radius_nm": 30, "api_key": "k1"}}]
    assert "fix-gateway's tfcnet plugin on (adsb.lol, 30 nm, with your key)" in capsys.readouterr().out
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert len(restarts) == 1


def test_cli_reports_a_stratux_refusal(capsys):
    from pyefis_data import cli
    cli._report_tfcnet({"state": None, "changed": False, "provider": "adsb.fi",
                        "radius_nm": 40, "key": False, "skipped": "fix-gateway's stratux plugin ..."})
    assert "internet traffic not applied: fix-gateway's stratux" in capsys.readouterr().err


# ---- fix-gateway's own loader -------------------------------------------------

def _fixgw_python():
    """An interpreter that imports a fix-gateway with the tfcnet plugin and
    config overlays, and that fix-gateway's shipped config dir; None when
    there is none (CI). FIXGW_PYTHON, else this interpreter."""
    py = os.environ.get("FIXGW_PYTHON") or sys.executable
    out = subprocess.run(
        [py, "-c", "import os, fixgw, fixgw.plugins.tfcnet\nfrom fixgw import cfg\n"
                   "assert cfg.OVERLAY_SUFFIX == '.custom'\n"
                   "print(os.path.join(os.path.dirname(fixgw.__file__), 'config'))"],
        capture_output=True, text=True)
    return (py, Path(out.stdout.strip())) if out.returncode == 0 else None


_LOAD = """\
import json, sys
from fixgw import cfg
d = sys.argv[1]
prefs, _ = cfg.load_file(d + "/preferences.yaml")
config = cfg.from_yaml(d + "/default.yaml", preferences=prefs)
con = config["connections"].get("tfcnet")
if con is None:
    print(json.dumps({"listed": False})); sys.exit()
print(json.dumps({"on": prefs["enabled"].get(con["load"], False),
                  "provider": con["provider"], "radius_nm": con["radius_nm"],
                  "api_key": con["api_key"], "timeout_s": con["timeout_s"]}))
"""


def test_the_settings_reach_the_plugin_through_fixgws_real_loader(dirs):
    found = _fixgw_python()
    if found is None:
        pytest.skip("a fix-gateway with the tfcnet plugin is not importable here")
    py, shipped = found
    cd, fcd = dirs
    shutil.rmtree(fcd)
    shutil.copytree(shipped, fcd)                 # the shipped config, as a device has it
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    # As on the bench: default.yaml edited by config-pull's aircraft.ini entry
    # before fix-gateway shipped TFCNET_CONFIG, so it was never added.
    main = (fcd / "default.yaml").read_text()
    main = "".join(l for l in main.splitlines(keepends=True) if l.strip() != "- TFCNET_CONFIG")
    (fcd / "default.yaml").write_text(main)
    load = lambda: yaml.safe_load(subprocess.run([py, "-c", _LOAD, str(fcd)], capture_output=True,
                                                 text=True, check=True).stdout)
    assert load() == {"listed": False}                             # never loaded here
    s = config_pull.install_config(_served("adsb.lol", 75, "0123456789"), cd=cd, fcd=fcd,
                                   maintenance=True)
    assert s["tfcnet"]["state"] == "installed", s["tfcnet"]
    assert load() == {"on": True, "provider": "adsb.lol", "radius_nm": 75,
                      "api_key": "0123456789", "timeout_s": 5}     # the rest as shipped
    config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert load() == {"listed": False}                             # the entry went too
    assert (fcd / "default.yaml").read_text() == main
