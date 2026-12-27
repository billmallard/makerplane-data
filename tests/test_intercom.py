# SPDX-License-Identifier: Apache-2.0
"""AUD3 (makerplane-data#294): config-pull brings fix-gateway's audio panel
to the profile's intercom section.

The served ``fixgw:`` block's ``intercom: {stations, mixer}`` is checked,
staged outside maintenance mode, and in it written as three marked lines of
fix-gateway's preferences.yaml.custom: ``variables: h`` (fix-gateway #408),
``enabled: AUDIO: true`` and ``audio_mixer`` (fix-gateway #407).
``variables.yaml`` is never edited. Pure file logic against fake config dirs,
plus checks through fix-gateway's real loader when it is importable.
"""
import argparse
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from pyefis_data import config_pull

# The bench Pi's fix-gateway preferences.yaml.custom (2026-12-05), with the
# ownship line config-pull already writes.
_CUSTOM = textwrap.dedent('''\
    # Make changes to includes and enabled in this file.
    # see preferences.yaml for a list of options

    includes:
      # AER-6346 CAS3 bench: crew alerting plugin.
      CAS_CONFIG: connections/cas.yaml
      TESSERA_CONFIG: connections/tessera.yaml  # AER-6622 TESS2, board 2

    # This section is used to turn things on or off
    enabled:
      # AER-6346 CAS3 bench: crew alerting on.
      CAS: true
      XPLANE: false  # 2026-11-02 (Bill): X-Plane lives on the Beelink

      # AER-6622 TESS2 (2026-11-26): Tessera touch panel.
      TESSERA: true
    # ownship_address: set by pyefis-data config-pull from the configurator's aircraft profile.
    ownship_address: "A47474"
    ''')
_VARS = textwrap.dedent('''\
    variables:
      e: 1  # Engines
      c: 4  # Cylinders
      h: 4  # Headset stations
    ''')
_MARK = config_pull._IC_MARK
_REAL_PROBE = config_pull.fixgw_has_audio      # before the fixture stubs it
_PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n"


def _served(stations=4, mixer="none", aux_duck_db=None):
    return (_PANEL + f"fixgw:\n  intercom:\n    stations: {stations}\n    mixer: {mixer}\n"
            + (f"    aux_duck_db: {aux_duck_db}\n" if aux_duck_db is not None else ""))


def _served_ownship_only():
    return _PANEL + 'fixgw:\n  ownship_address: "A47474"\n'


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
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(fcd))
    monkeypatch.setenv("PYEFIS_CONFIG_DIR", str(cd))
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "legacy_overlay", lambda cd, scope=None: config_pull.LEGACY_NONE)
    monkeypatch.setattr(config_pull, "fixgw_has_audio", lambda: True)
    return cd, fcd


def _custom(fcd):
    return yaml.safe_load((fcd / "preferences.yaml.custom").read_text())


def _custom_text(fcd):
    return (fcd / "preferences.yaml.custom").read_text()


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
    ({"stations": 4, "mixer": "none", "aux_duck_db": 9}, "10 to 15"),
    ({"stations": 4, "mixer": "none", "aux_duck_db": 16}, "10 to 15"),
    ({"stations": 4, "mixer": "none", "aux_duck_db": 12.5}, "10 to 15"),
    ({"stations": 4, "mixer": "none", "aux_duck_db": "12"}, "10 to 15"),
    ({"stations": 4, "mixer": "none", "aux_duck_db": True}, "10 to 15"),
    ({"stations": 4, "mixer": "none", "aux_duck_db": None}, "10 to 15"),
])
def test_a_bad_section_is_refused_with_a_reason(ic, why):
    res = config_pull._served_intercom({"intercom": ic})
    assert isinstance(res, tuple) and res[0] is config_pull._MALFORMED
    assert why in res[1]


# ---- the preferences.yaml.custom edit ---------------------------------------

def test_the_three_lines_join_the_pi_file_keeping_every_other_line(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(2, "xplane"), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"] == {"state": "installed", "changed": True, "stations": 2,
                             "mixer": "xplane"}
    text = _custom_text(fcd)
    assert text == (_CUSTOM.replace("  TESSERA: true\n", f"  TESSERA: true\n  AUDIO: true  {_MARK}\n")
                    + f"variables:\n  h: 2  {_MARK}\n" + f'audio_mixer: "xplane"  {_MARK}\n')
    want = yaml.safe_load(_CUSTOM)
    want["enabled"]["AUDIO"] = True
    want["variables"] = {"h": 2}
    want["audio_mixer"] = "xplane"
    assert _custom(fcd) == want
    # variables.yaml is a shipped file: editing it stops fix-gateway updating it.
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_an_empty_file_gets_the_three_lines(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").unlink()
    config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert _custom(fcd) == {"variables": {"h": 4}, "enabled": {"AUDIO": True}, "audio_mixer": "none"}


def test_a_second_pull_changes_nothing(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    before = _custom_text(fcd)
    again = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert again["intercom"]["state"] == "unchanged" and again["intercom"]["changed"] is False
    assert _custom_text(fcd) == before


def test_a_new_count_and_mixer_replace_the_lines_in_place(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(8, "none"), cd=cd, fcd=fcd, maintenance=True)
    first = _custom_text(fcd)
    config_pull.install_config(_served(2, "icom1"), cd=cd, fcd=fcd, maintenance=True)
    assert _custom_text(fcd) == first.replace("h: 8", "h: 2").replace('"none"', '"icom1"')


def test_existing_variables_and_mixer_lines_are_taken_over(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(
        _CUSTOM + "variables:\n  c: 6\n  h: 3\naudio_mixer: icom1\n")
    config_pull.install_config(_served(4, "none"), cd=cd, fcd=fcd, maintenance=True)
    doc = _custom(fcd)
    assert doc["variables"] == {"c": 6, "h": 4} and doc["audio_mixer"] == "none"
    lines = _custom_text(fcd).splitlines()
    assert sum(l.startswith("  h:") for l in lines) == 1
    assert sum(l.startswith("audio_mixer:") for l in lines) == 1


@pytest.mark.parametrize("extra", [
    "variables: {h: 3}\n",                        # a flow form the edit does not know
    "audio_mixer:\n  nested: 1\n",
])
def test_a_form_it_cannot_edit_safely_keeps_the_change_staged(dirs, extra):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM + extra)
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "pending" and "safely" in s["intercom"]["skipped"]
    assert _custom_text(fcd) == _CUSTOM + extra
    assert config_pull.pending_intercom(cd) == {"stations": 4, "mixer": "none"}


@pytest.mark.parametrize("maintenance", [False, True])
def test_a_malformed_section_changes_nothing_and_keeps_earlier_lines(dirs, maintenance):
    # A bad served section is not "no section": read that way, it would
    # remove config-pull's lines and turn the audio plugin off.
    cd, fcd = dirs
    config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd, maintenance=True)
    custom_before = _custom_text(fcd)
    vars_before = (fcd / "database" / "variables.yaml").read_text()
    assert _custom(fcd)["enabled"]["AUDIO"] is True
    s = config_pull.install_config(_served(9, "icom1"), cd=cd, fcd=fcd, maintenance=maintenance)
    assert s["intercom"]["state"] is None and s["intercom"]["changed"] is False
    assert "1 to 8" in s["intercom"]["skipped"]
    assert _custom_text(fcd) == custom_before
    assert (fcd / "database" / "variables.yaml").read_text() == vars_before
    assert config_pull.pending_intercom(cd) is None              # nothing staged to remove them
    again = config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd, maintenance=True)
    assert again["intercom"]["state"] == "unchanged"


# ---- maintenance mode, and the device's fix-gateway -------------------------

def test_outside_maintenance_it_is_only_staged(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd)
    assert s["intercom"]["state"] == "pending" and s["intercom"]["changed"] is False
    assert _custom_text(fcd) == _CUSTOM
    assert config_pull.pending_intercom(cd) == {"stations": 4, "mixer": "none"}
    res = config_pull.install_pending_intercom(cd, fcd)
    assert res["state"] == "installed" and res["changed"] is True
    assert _custom(fcd)["variables"] == {"h": 4}
    assert config_pull.pending_intercom(cd) is None


@pytest.mark.parametrize("has, why", [(False, "no audio plugin"), (None, "could not ask")])
def test_a_fixgw_without_the_audio_plugin_keeps_it_staged(dirs, monkeypatch, has, why):
    cd, fcd = dirs
    monkeypatch.setattr(config_pull, "fixgw_has_audio", lambda: has)
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "pending" and why in s["intercom"]["skipped"]
    assert _custom_text(fcd) == _CUSTOM
    # Updated, the next maintenance pull applies it.
    monkeypatch.setattr(config_pull, "fixgw_has_audio", lambda: True)
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "installed"


def test_the_audio_probe_asks_the_device_fixgw(tmp_path, monkeypatch):
    site = tmp_path / "site" / "fixgw"
    (site / "plugins").mkdir(parents=True)
    (site / "__init__.py").write_text("")
    (site / "plugins" / "__init__.py").write_text("")
    (site / "database.py").write_text("def init(f):\n    pass\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "site"))
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: ("fixgw", "user"))
    monkeypatch.setattr(config_pull, "_fixgw_python", lambda scope, unit: (sys.executable, None))
    assert config_pull.fixgw_has_audio() is False              # no audio plugin
    (site / "plugins" / "audio.py").write_text("")
    assert config_pull.fixgw_has_audio() is False              # no variables: override
    (site / "database.py").write_text("def init(f, overrides=None):\n    pass\n")
    assert config_pull.fixgw_has_audio() is True
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: None)
    assert config_pull.fixgw_has_audio() is None


# ---- the AUX duck depth (AUD3b) ----------------------------------------------

def test_aux_duck_db_is_served_through():
    for d in (10, 12, 15):
        doc = yaml.safe_load(_served(4, "icom1", d))
        assert config_pull._served_intercom(doc["fixgw"]) == {
            "stations": 4, "mixer": "icom1", "aux_duck_db": d}


def test_aux_duck_db_writes_audio_aux_duck(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(2, "xplane", 13), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"] == {"state": "installed", "changed": True, "stations": 2,
                             "mixer": "xplane", "aux_duck_db": 13}
    assert _custom_text(fcd).endswith(f'audio_mixer: "xplane"  {_MARK}\n'
                                      f"audio_aux_duck: 13  {_MARK}\n")
    assert _custom(fcd)["audio_aux_duck"] == 13
    again = config_pull.install_config(_served(2, "xplane", 13), cd=cd, fcd=fcd, maintenance=True)
    assert again["intercom"]["state"] == "unchanged"
    config_pull.install_config(_served(2, "xplane", 10), cd=cd, fcd=fcd, maintenance=True)
    lines = _custom_text(fcd).splitlines()
    assert [l for l in lines if l.startswith("audio_aux_duck:")] == [f"audio_aux_duck: 10  {_MARK}"]


def test_a_profile_without_aux_duck_db_writes_nothing(dirs):
    # The gateway's own default (12 dB) then holds.
    cd, fcd = dirs
    config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd, maintenance=True)
    assert "audio_aux_duck" not in _custom(fcd)
    assert "audio_aux_duck" not in _custom_text(fcd)


def test_dropping_aux_duck_db_removes_only_config_pulls_line(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(4, "icom1", 14), cd=cd, fcd=fcd, maintenance=True)
    s = config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd)
    assert s["intercom"]["state"] == "pending"
    s = config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "installed"
    doc = _custom(fcd)
    assert "audio_aux_duck" not in doc and doc["audio_mixer"] == "icom1"
    again = config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd, maintenance=True)
    assert again["intercom"]["state"] == "unchanged"


def test_a_hand_set_aux_duck_is_left_when_the_profile_sets_none(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM + "audio_aux_duck: 14\n")
    config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd, maintenance=True)
    assert _custom(fcd)["audio_aux_duck"] == 14
    again = config_pull.install_config(_served(4, "icom1"), cd=cd, fcd=fcd)
    assert again["intercom"]["state"] == "unchanged"
    config_pull.install_config(_PANEL, cd=cd, fcd=fcd, maintenance=True)
    assert _custom(fcd)["audio_aux_duck"] == 14


def test_dropping_the_section_removes_the_aux_duck_line_too(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(4, "none", 11), cd=cd, fcd=fcd, maintenance=True)
    config_pull.install_config(_PANEL, cd=cd, fcd=fcd, maintenance=True)
    assert _custom_text(fcd) == _CUSTOM


# ---- taking it away ---------------------------------------------------------

def test_dropping_the_section_removes_only_config_pulls_lines(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    s = config_pull.install_config(_served_ownship_only(), cd=cd, fcd=fcd)
    assert s["intercom"]["state"] == "pending"                    # a fix-gateway change
    s = config_pull.install_config(_served_ownship_only(), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"] == {"state": "removed", "changed": True}
    assert _custom_text(fcd) == _CUSTOM
    again = config_pull.install_config(_served_ownship_only(), cd=cd, fcd=fcd, maintenance=True)
    assert again["intercom"] == {"state": None, "changed": False}


def test_an_enabled_block_left_empty_goes_too(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text("includes: {}\n")
    config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    config_pull.install_config(_PANEL, cd=cd, fcd=fcd, maintenance=True)
    # An empty `enabled:` would read as None, which fix-gateway cannot index.
    assert _custom(fcd) == {"includes": {}}


def test_a_line_changed_by_hand_is_left_when_the_section_goes(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(4, "none"), cd=cd, fcd=fcd, maintenance=True)
    text = _custom_text(fcd).replace(f"h: 4  {_MARK}", "h: 6").replace(
        f'audio_mixer: "none"  {_MARK}', "audio_mixer: icom1")
    (fcd / "preferences.yaml.custom").write_text(text)
    config_pull.install_config(_PANEL, cd=cd, fcd=fcd, maintenance=True)
    doc = _custom(fcd)
    assert doc["variables"] == {"h": 6} and doc["audio_mixer"] == "icom1"
    assert "AUDIO" not in doc["enabled"]


def test_no_section_and_nothing_written_touches_nothing(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_PANEL, cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"] == {"state": None, "changed": False}
    assert _custom_text(fcd) == _CUSTOM


# ---- after makerplane-data #302 ----------------------------------------------

def test_the_h_line_302_added_to_variables_yaml_is_removed(dirs):
    cd, fcd = dirs
    stale = "variables:\n  e: 1  # Engines\n  c: 4  # Cylinders\n" \
            f"  h: 4  # {config_pull._VARS_H_COMMENT}\n"
    (fcd / "database" / "variables.yaml").write_text(stale)
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "installed"
    assert (fcd / "database" / "variables.yaml").read_text() == \
        "variables:\n  e: 1  # Engines\n  c: 4  # Cylinders\n"
    # A builder's own h line, without that comment, is not ours.
    assert config_pull._drop_stale_h(_VARS) == _VARS


def test_rollback_puts_the_file_back(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert _custom(fcd)["enabled"]["AUDIO"] is True
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert _custom_text(fcd) == _CUSTOM


def test_the_intercom_lands_before_the_aircraft_ini_dry_run(dirs, monkeypatch):
    import hashlib
    cd, fcd = dirs
    (fcd / "init_data").mkdir()
    (fcd / "default.yaml").write_text('initialization files:\n  - "{CONFIG}/init_data/default.ini"\n')
    seen = []
    monkeypatch.setattr(config_pull, "validate_ini",
                        lambda fcd, staged: seen.append(_custom(fcd)["variables"]["h"]) or (True, ""))
    ini = "IAS.Vne = 160\n"
    sha = hashlib.sha256(ini.encode()).hexdigest()
    text = (_served(2) + f'  aircraft_ini_sha256: "{sha}"\n  aircraft_ini: |\n    IAS.Vne = 160\n')
    s = config_pull.install_config(text, cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["intercom"]["state"] == "installed"
    assert seen == [2]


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
                        lambda: restarts.append(_custom(fcd).get("variables")) or config_pull.RESTART_OK)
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
    assert restarts == [] and _custom_text(fcd) == _CUSTOM
    assert "intercom (4 headset stations, mixer icom1) is staged" in err and "--maintenance" in err
    # Next pull is a 304, on the ground: the staged change is written and
    # fix-gateway restarted on it.
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("up-to-date", 5, None, None))
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == [{"h": 4}]
    assert "audio plugin on, 4 headset stations (variables: h), mixer icom1" in capsys.readouterr().out
    # Again: nothing pending, nothing restarted.
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == [{"h": 4}]



def test_cli_reports_the_aux_duck_when_set(capsys):
    from pyefis_data import cli
    cli._report_intercom({"state": "installed", "changed": True, "stations": 4,
                          "mixer": "icom1", "aux_duck_db": 14})
    assert "mixer icom1, AUX duck 14 dB" in capsys.readouterr().out
    cli._report_intercom({"state": "installed", "changed": True, "stations": 4, "mixer": "icom1"})
    assert "AUX duck" not in capsys.readouterr().out

# ---- fix-gateway's own loader -------------------------------------------------

def _fixgw_python():
    """An interpreter that imports a fix-gateway with the variables:
    override, and that fix-gateway's shipped config dir; None when there is
    none (CI). FIXGW_PYTHON, else this interpreter."""
    py = os.environ.get("FIXGW_PYTHON") or sys.executable
    out = subprocess.run(
        [py, "-c", "import inspect, os, fixgw, fixgw.database as d, fixgw.plugins.audio\n"
                   "assert 'overrides' in inspect.signature(d.init).parameters\n"
                   "print(os.path.join(os.path.dirname(fixgw.__file__), 'config'))"],
        capture_output=True, text=True)
    return (py, Path(out.stdout.strip())) if out.returncode == 0 else None


@pytest.fixture
def real_fixgw(dirs, monkeypatch):
    found = _fixgw_python()
    if found is None:
        pytest.skip("a fix-gateway with the audio plugin is not importable here")
    py, shipped = found
    cd, fcd = dirs
    shutil.rmtree(fcd)
    shutil.copytree(shipped, fcd)                 # the shipped config, as a device has it
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: ("fixgw", "user"))
    monkeypatch.setattr(config_pull, "_fixgw_python", lambda scope, unit: (py, None))
    monkeypatch.setattr(config_pull, "fixgw_has_audio", _REAL_PROBE)   # ask it for real
    return cd, fcd


def test_two_stations_through_fixgws_real_loader(real_fixgw, tmp_path):
    # The revised done-when, through config-pull's own dry run of fix-gateway's
    # loader on fix-gateway's shipped config (h: 4 shipped). A 2-station
    # profile gives the gateway h: 2: AUD2RX exists and AUD3RX does not.
    cd, fcd = real_fixgw
    staged = tmp_path / "probe.ini"
    staged.write_text("AUD2RX = 1\nAUD3RX = 1\n")
    assert config_pull.validate_ini(fcd, staged) == (True, "")   # shipped h: 4
    shipped_vars = (fcd / "database" / "variables.yaml").read_text()
    s = config_pull.install_config(_served(2, "xplane"), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "installed", s["intercom"]
    ok, why = config_pull.validate_ini(fcd, staged)
    assert ok is False and "AUD3RX = 1 (KeyError" in why and "AUD2RX" not in why
    assert (fcd / "database" / "variables.yaml").read_text() == shipped_vars
    s = config_pull.install_config(_served(8, "xplane"), cd=cd, fcd=fcd, maintenance=True)
    staged.write_text("AUD8RX = 1\n")
    assert config_pull.validate_ini(fcd, staged) == (True, "")


# ---- a default.yaml fix-gateway no longer updates ------------------------------

def test_a_default_yaml_without_audio_config_is_reported(dirs):
    # The bench Pi's default.yaml was edited (config-pull's aircraft.ini
    # entry), so fix-gateway never adds AUDIO_CONFIG to it.
    cd, fcd = dirs
    (fcd / "default.yaml").write_text("connections:\n  include:\n  - NETFIX_CONFIG\n")
    s = config_pull.install_config(_served(4), cd=cd, fcd=fcd, maintenance=True)
    assert s["intercom"]["state"] == "installed"
    assert "will not load the audio plugin" in s["intercom"]["warning"]
    assert _custom(fcd)["variables"] == {"h": 4}          # the count still applies
    (fcd / "default.yaml").write_text("connections:\n  include:\n  - NETFIX_CONFIG\n  - AUDIO_CONFIG\n")
    s = config_pull.install_config(_served(2), cd=cd, fcd=fcd, maintenance=True)
    assert "warning" not in s["intercom"]
