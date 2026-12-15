# SPDX-License-Identifier: Apache-2.0
"""ACINI1 (AER-5993): config-pull delivers aircraft.ini to fix-gateway.

The served ``fixgw:`` block's ``aircraft_ini`` is hash- and line-checked,
staged, and only in maintenance mode dry-run through fix-gateway's loader,
installed as ``init_data/aircraft.ini`` and listed last in ``default.yaml``.
Pure file logic against fake config dirs; the dry run is exercised against a
stand-in ``fixgw`` package so the subprocess path is real.
"""
import argparse
import hashlib
import sys
import textwrap

import pytest
import yaml

from pyefis_data import config_pull

# The bench Pi's default.yaml head as it stands (2026-11-18): a 3-space list
# with comment lines between and after the items.
_MAIN = textwrap.dedent('''\
    # This is the main configuration file for the FIX-Gateway Server

    database file: "{CONFIG}/database.yaml"

    # Set to false if you do not want to auto-start
    auto start: true

    # If there are duplicate assignments in these files, the last
    # file listed will overwrite data in previous files
    initialization files:
       - "{CONFIG}/init_data/default.ini"
       - "{CONFIG}/init_data/tires.ini"
      # - "{CONFIG}/init_data/airplanes/cessna/c170b.ini"
      #- "{CONFIG}/init_data/engines/rotax/582.ini"
    # Make your edits in this file:
       - "{CONFIG}/init_data/custom.ini"
    # If you create a file for your engine, airplane or equipment
    # and want to share it please make a pull request on github.

    connections:
      include:
      - QUORUM_CONFIG
    ''')
_ENTRY = '   - "{CONFIG}/init_data/aircraft.ini"\n'
_INI = ("# aircraft.ini -- compiled by the pyEfis configurator\n\n"
        "IAS.Vne = 160\nIAS.Vs0 = 40\n\nOILT1.Max = 245\n")


def _block(text=_INI, sha=None):
    return {"aircraft_ini": text,
            "aircraft_ini_sha256": sha or hashlib.sha256(text.encode()).hexdigest()}


def _served(text=_INI):
    sha = hashlib.sha256(text.encode()).hexdigest()
    body = "".join("    " + l if l else "" for l in text.splitlines(keepends=True))
    return ("main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n"
            f'fixgw:\n  aircraft_ini_sha256: "{sha}"\n  aircraft_ini: |\n{body}')


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    cd = tmp_path / "pyefis"
    (cd / "main").mkdir(parents=True)
    (cd / "screens").mkdir()
    (cd / "main" / "default.yaml").write_text("defaultScreen: PFD\n")
    (cd / "preferences.yaml.custom").write_text("includes: {}\n")
    fcd = tmp_path / "fixgw"
    (fcd / "init_data").mkdir(parents=True)
    (fcd / "default.yaml").write_text(_MAIN)
    (fcd / "init_data" / "custom.ini").write_text("TACH1.Max = 3000\n")
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(fcd))
    monkeypatch.setenv("PYEFIS_CONFIG_DIR", str(cd))
    monkeypatch.setattr(config_pull, "legacy_overlay", lambda cd, scope=None: config_pull.LEGACY_NONE)
    return cd, fcd


@pytest.fixture
def valid(monkeypatch):
    seen = []
    monkeypatch.setattr(config_pull, "validate_ini",
                        lambda fcd, staged: seen.append(staged.read_text()) or (True, ""))
    return seen


# ---- the served block -------------------------------------------------------

def test_served_block_parses_back_to_the_exact_text():
    doc = yaml.safe_load(_served())
    assert config_pull._served_ini(doc["fixgw"]) == _INI


@pytest.mark.parametrize("block, why", [
    (_block(sha="0" * 64), "sha256"),
    ({"aircraft_ini": _INI}, "not a string"),
    ({"aircraft_ini": 5, "aircraft_ini_sha256": "x"}, "not a string"),
    (_block("IAS.Vne = 160\n; project: a = b\n"), "dialect"),
    (_block("IAS.Vne = fast\n"), "dialect"),
    (_block("IAS.Vne=160\nX\n"), "dialect"),
    ("fixgw", "mapping"),
])
def test_a_bad_block_is_refused_with_a_reason(block, why):
    res = config_pull._served_ini(block)
    assert isinstance(res, tuple) and res[0] is config_pull._MALFORMED
    assert why in res[1]


def test_no_file_means_not_managed():
    assert config_pull._served_ini(None) is None
    assert config_pull._served_ini({"ownship_address": "AB4549"}) is None


# ---- the default.yaml enrolment ---------------------------------------------

def test_enrol_lists_it_last_and_keeps_every_other_line():
    new = config_pull._enrol_ini(_MAIN)
    assert new.replace(_ENTRY, "", 1) == _MAIN
    assert new.index(_ENTRY) == new.index("custom.ini") + len('custom.ini"\n')
    assert yaml.safe_load(new)["initialization files"][-1] == "{CONFIG}/init_data/aircraft.ini"
    assert config_pull._enrol_ini(new) == new                    # idempotent


def test_enrol_moves_an_entry_that_is_not_last():
    early = _MAIN.replace('   - "{CONFIG}/init_data/tires.ini"\n',
                          '   - "{CONFIG}/init_data/tires.ini"\n' + _ENTRY)
    new = config_pull._enrol_ini(early)
    files = yaml.safe_load(new)["initialization files"]
    assert files.count("{CONFIG}/init_data/aircraft.ini") == 1
    assert files[-1] == "{CONFIG}/init_data/aircraft.ini"
    assert new == config_pull._enrol_ini(_MAIN)


def test_enrol_adds_the_key_when_there_is_none():
    new = config_pull._enrol_ini('database file: "{CONFIG}/database.yaml"\n')
    assert yaml.safe_load(new)["initialization files"] == ["{CONFIG}/init_data/aircraft.ini"]


@pytest.mark.parametrize("text", [
    "initialization files: []\n",                    # a flow form the edit does not know
    "initialization files: nope\n",
    "- a list\n",
    "key: [unclosed\n",
])
def test_enrol_refuses_what_it_cannot_edit_safely(text):
    assert config_pull._enrol_ini(text) is None


# ---- stage, then install in maintenance mode --------------------------------

def test_outside_maintenance_it_is_only_staged(dirs, valid):
    cd, fcd = dirs
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd)
    assert s["aircraft_ini"]["state"] == "pending"
    assert s["aircraft_ini"]["changed"] is False
    assert not (fcd / "init_data" / "aircraft.ini").exists()
    assert (fcd / "default.yaml").read_text() == _MAIN            # fix-gateway reads nothing new
    assert config_pull.pending_ini(cd, fcd) == hashlib.sha256(_INI.encode()).hexdigest()
    assert valid == []                                            # no dry run either


def test_maintenance_installs_enrols_and_asks_for_a_restart(dirs, valid):
    cd, fcd = dirs
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["aircraft_ini"]["changed"]
    assert valid == [_INI]                                        # dry-run before the swap
    assert (fcd / "init_data" / "aircraft.ini").read_text() == _INI
    assert (fcd / "default.yaml").read_text() == config_pull._enrol_ini(_MAIN)
    assert config_pull.pending_ini(cd, fcd) is None
    assert not (fcd / "init_data" / "aircraft.ini.pending").exists()
    # The same file again: nothing changes, so no fix-gateway restart.
    again = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"] == {"state": "unchanged", "changed": False,
                                     "sha256": s["aircraft_ini"]["sha256"]}
    assert valid == [_INI]


def test_a_staged_file_installs_on_a_later_maintenance_run(dirs, valid):
    cd, fcd = dirs
    config_pull.install_config(_served(), cd=cd, fcd=fcd)
    res = config_pull.install_pending_ini(cd, fcd)
    assert res["state"] == "installed"
    assert (fcd / "init_data" / "aircraft.ini").read_text() == _INI


def test_a_file_fixgw_would_refuse_is_dropped_and_nothing_installed(dirs, monkeypatch):
    cd, fcd = dirs
    monkeypatch.setattr(config_pull, "validate_ini",
                        lambda fcd, staged: (False, "fix-gateway would refuse: FUELQ4.Max"))
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["changed"] is False
    assert "FUELQ4" in s["aircraft_ini"]["skipped"]
    assert not (fcd / "init_data" / "aircraft.ini").exists()
    assert (fcd / "default.yaml").read_text() == _MAIN
    assert config_pull.pending_ini(cd, fcd) is None


def test_a_file_that_could_not_be_checked_stays_staged(dirs, monkeypatch):
    cd, fcd = dirs
    monkeypatch.setattr(config_pull, "validate_ini",
                        lambda fcd, staged: (None, "no fix-gateway service found"))
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "pending"
    assert not (fcd / "init_data" / "aircraft.ini").exists()
    assert config_pull.pending_ini(cd, fcd) is not None


def test_a_torn_staged_file_does_not_count(dirs, valid):
    cd, fcd = dirs
    config_pull.install_config(_served(), cd=cd, fcd=fcd)
    (fcd / "init_data" / "aircraft.ini.pending").write_text("IAS.Vne = 16")
    assert config_pull.pending_ini(cd, fcd) is None
    assert config_pull.install_pending_ini(cd, fcd)["state"] is None


def test_an_unlistable_default_yaml_installs_nothing(dirs, valid):
    cd, fcd = dirs
    (fcd / "default.yaml").write_text("initialization files: []\n")
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "pending" and "safely" in s["aircraft_ini"]["skipped"]
    assert not (fcd / "init_data" / "aircraft.ini").exists()


def test_rollback_puts_both_files_back(dirs, valid):
    cd, fcd = dirs
    config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert not (fcd / "init_data" / "aircraft.ini").exists()
    assert (fcd / "default.yaml").read_text() == _MAIN
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is False


def test_rollback_restores_the_previous_file_over_a_new_one(dirs, valid):
    cd, fcd = dirs
    config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    newer = _INI.replace("160", "165")
    config_pull.install_config(_served(newer), cd=cd, fcd=fcd, maintenance=True)
    assert (fcd / "init_data" / "aircraft.ini").read_text() == newer
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert (fcd / "init_data" / "aircraft.ini").read_text() == _INI
    assert (fcd / "default.yaml").read_text() == config_pull._enrol_ini(_MAIN)


def test_rollback_never_deletes_default_yaml(dirs):
    cd, fcd = dirs
    (fcd / "default.yaml").unlink()
    config_pull.snapshot(cd, fcd)
    (fcd / "default.yaml").write_text(_MAIN)                     # appeared since
    config_pull.rollback_fixgw(cd=cd, fcd=fcd)
    assert (fcd / "default.yaml").read_text() == _MAIN


# ---- the dry run, against a stand-in fixgw package --------------------------

_FAKE_FIXGW = {
    "__init__.py": "",
    "cfg.py": textwrap.dedent('''\
        import yaml
        def from_yaml(fs, preferences=None):
            with open(fs) as f:
                return yaml.safe_load(f)
        '''),
    # Mirrors fixgw.database.write: an unknown key or aux is a KeyError, a
    # value the type refuses is a ValueError -- both stop fix-gateway. A key
    # ending in a lower-case letter expands over database/variables.yaml, as
    # FUELQt does over t.
    "database.py": textwrap.dedent('''\
        import os, yaml
        _db = {}
        def init(f):
            v = os.path.join(os.path.dirname(f), "database", "variables.yaml")
            variables = {}
            if os.path.exists(v):
                with open(v) as fh:
                    variables = yaml.safe_load(fh)["variables"]
            with open(f) as fh:
                for line in fh:
                    if line.strip():
                        k, kind = line.split()
                        name, dot, aux = k.partition(".")
                        if name[-1].islower():
                            for i in range(variables[name[-1]]):
                                _db[name[:-1] + str(i + 1) + dot + aux] = kind
                        else:
                            _db[k] = kind
        def write(key, value):
            kind = _db[key]
            {"int": int, "float": float}[kind](value)
        '''),
}


@pytest.fixture
def fake_fixgw(tmp_path, monkeypatch, dirs):
    cd, fcd = dirs
    pkg = tmp_path / "site" / "fixgw"
    pkg.mkdir(parents=True)
    for name, src in _FAKE_FIXGW.items():
        (pkg / name).write_text(src)
    (fcd / "preferences.yaml").write_text("enabled: {}\n")
    (fcd / "database.yaml").write_text("IAS.Vne float\nIAS.Vs0 float\nOILT1.Max float\n"
                                       "TACH1.Max int\n")
    for f in ("default.ini", "tires.ini"):
        (fcd / "init_data" / f).write_text("")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "site"))
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: ("fixgw", "user"))
    monkeypatch.setattr(config_pull, "_fixgw_python", lambda scope, unit: (sys.executable, None))
    return fcd


def test_dry_run_accepts_what_fixgw_would_load(fake_fixgw, tmp_path):
    staged = tmp_path / "ok.ini"
    staged.write_text(_INI)
    assert config_pull.validate_ini(fake_fixgw, staged) == (True, "")


def test_dry_run_names_each_line_fixgw_would_refuse(fake_fixgw, tmp_path):
    staged = tmp_path / "bad.ini"
    staged.write_text("IAS.Vne = 160\nFUELQ4.Max = 9\nTACH1.Max = 2700.5\n")
    ok, why = config_pull.validate_ini(fake_fixgw, staged)
    assert ok is False
    assert "bad.ini:2: FUELQ4.Max = 9 (KeyError" in why
    assert "bad.ini:3: TACH1.Max = 2700.5 (ValueError" in why


def test_dry_run_expands_a_templated_key_as_fixgw_does(fake_fixgw, tmp_path):
    # fix-gateway#199: load_init_file expands CHTec over variables.yaml before
    # writing, and the stock default.ini has such lines (the bench Pi's does).
    # A dry run writing the raw key refused every aircraft.ini on that device.
    (fake_fixgw / "database").mkdir()
    (fake_fixgw / "database" / "variables.yaml").write_text("variables:\n  c: 4\n")
    with open(fake_fixgw / "database.yaml", "a") as f:
        f.write("CHT1c.Max float\n")
    (fake_fixgw / "init_data" / "default.ini").write_text("CHT1c.Max = 315.5\n")
    db = fake_fixgw.parent / "site" / "fixgw" / "database.py"
    db.write_text(db.read_text() + textwrap.dedent('''\
        def expand_key(key):
            name, dot, aux = key.partition(".")
            if not name[-1].islower():
                return [key]
            v = os.path.join(_cfg, "database", "variables.yaml")
            with open(v) as fh:
                n = yaml.safe_load(fh)["variables"][name[-1]]
            return [name[:-1] + str(i + 1) + dot + aux for i in range(n)]
        '''))
    db.write_text(db.read_text().replace("def init(f):\n", "def init(f):\n    global _cfg\n    _cfg = os.path.dirname(f)\n"))
    staged = tmp_path / "ok.ini"
    staged.write_text(_INI)
    assert config_pull.validate_ini(fake_fixgw, staged) == (True, "")
    staged.write_text(_INI + "CHT1c.Max = 300\nCHT15.Max = 300\n")
    ok, why = config_pull.validate_ini(fake_fixgw, staged)
    assert ok is False and "CHT15.Max = 300 (KeyError" in why and "CHT1c" not in why


def test_dry_run_replaces_the_live_file_with_the_staged_one(fake_fixgw, tmp_path):
    (fake_fixgw / "init_data" / "aircraft.ini").write_text("NOPE.Max = 1\n")
    (fake_fixgw / "default.yaml").write_text(config_pull._enrol_ini(_MAIN))
    staged = tmp_path / "ok.ini"
    staged.write_text(_INI)
    assert config_pull.validate_ini(fake_fixgw, staged) == (True, "")


def test_dry_run_that_cannot_run_is_not_a_refusal(fake_fixgw, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "nowhere"))
    staged = tmp_path / "ok.ini"
    staged.write_text(_INI)
    ok, why = config_pull.validate_ini(fake_fixgw, staged)
    assert ok is None and "could not run" in why
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: None)
    assert config_pull.validate_ini(fake_fixgw, staged)[0] is None


def test_fixgw_python_reads_the_scripts_shebang(tmp_path, monkeypatch):
    script = tmp_path / "fixgw"
    script.write_text(f"#!{sys.executable}\nimport fixgw\n")
    monkeypatch.setattr(config_pull, "_systemctl_show", lambda prop, scope, unit="pyefis": {
        "ExecStart": f"{{ path={script} ; argv[]={script} --config-file x }}",
        "WorkingDirectory": "/w"}[prop])
    assert config_pull._fixgw_python("user", "fixgw") == (sys.executable, "/w")


def test_fixgw_python_strips_systemds_missing_ok_marker(tmp_path, monkeypatch):
    # What the bench Pi's fixgw unit shows (2026-11-18); passed through as a
    # cwd it made the dry run fail to start.
    script = tmp_path / "fixgw"
    script.write_text(f"#!{sys.executable}\n")
    monkeypatch.setattr(config_pull, "_systemctl_show", lambda prop, scope, unit="pyefis": {
        "ExecStart": f"{{ path={script} ; argv[]={script} }}",
        "WorkingDirectory": "!/home/wpballard"}[prop])
    assert config_pull._fixgw_python("user", "fixgw") == (sys.executable, "/home/wpballard")


# ---- the CLI: the fix-gateway restart is maintenance mode only --------------

def test_cli_stages_on_boot_and_installs_and_restarts_in_maintenance(dirs, valid, tmp_path,
                                                                      monkeypatch, capsys):
    from pyefis_data import cli
    from pyefis_data.config import write_config
    cd, fcd = dirs
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    restarts = []
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify",
                        lambda: restarts.append((fcd / "default.yaml").read_text()) or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_fixgw", lambda: restarts.append("plain") or True)
    monkeypatch.setattr(config_pull, "restart_and_verify", lambda **kw: config_pull.RESTART_OK)
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)

    def args(maintenance=False):
        return argparse.Namespace(config=str(data), configurator_url=None, no_restart=False,
                                  wait_online=0, maintenance=maintenance)

    # The boot pull: staged, fix-gateway untouched.
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("updated", 5, _served(), '"v5-p1"'))
    assert cli.cmd_config_pull(args()) == 0
    assert restarts == []
    assert not (fcd / "init_data" / "aircraft.ini").exists()
    assert "--maintenance" in capsys.readouterr().err
    # Next pull is a 304; still not maintenance: nothing.
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("up-to-date", 5, None, None))
    assert cli.cmd_config_pull(args()) == 0
    assert restarts == []
    # On the ground, by hand: installed, listed, then fix-gateway restarted.
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == [config_pull._enrol_ini(_MAIN)]
    assert (fcd / "init_data" / "aircraft.ini").read_text() == _INI
    # Again: nothing pending, nothing restarted.
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert len(restarts) == 1


def test_cli_puts_fixgw_files_back_when_fixgw_does_not_stay_up(dirs, valid, tmp_path,
                                                              monkeypatch, capsys):
    from pyefis_data import cli
    from pyefis_data.config import write_config
    cd, fcd = dirs
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    outcomes = [config_pull.RESTART_CRASHED, config_pull.RESTART_OK]
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify", lambda: outcomes.pop(0))
    monkeypatch.setattr(config_pull, "restart_and_verify", lambda **kw: config_pull.RESTART_OK)
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("updated", 5, _served(), '"v5-p1"'))
    a = argparse.Namespace(config=str(data), configurator_url=None, no_restart=False,
                           wait_online=0, maintenance=True)
    assert cli.cmd_config_pull(a) == 1
    assert outcomes == []                                         # restarted on the old files
    assert not (fcd / "init_data" / "aircraft.ini").exists()
    assert (fcd / "default.yaml").read_text() == _MAIN
    assert "previous config" in capsys.readouterr().err


# ---- FUEL1h (AER-6135): fix-gateway's tank count covers every FUELQ slot -----

# fix-gateway's stock database/variables.yaml as shipped (fix-gateway master
# c53ce89, 2026-11-20), trimmed to the lines that matter here.
_VARS = textwrap.dedent('''\
    # This is where you define how many engines you have and such
    # You could also add additional variables too
    variables:
      e: 1  # Engines
      c: 6  # Cylinders
      t: 3  # Fuel Tanks
      n: 5  # Nodes
      s: 40 # Touchscreen buttons
    ''')
_INI5 = _INI + "\nFUELQ1.Max = 20\nFUELQ5.Max = 12\nFUELQ5.lowWarn = 3\nFUELQT.Max = 70\n"


@pytest.fixture
def tanks(dirs):
    cd, fcd = dirs
    (fcd / "database").mkdir()
    (fcd / "database" / "variables.yaml").write_text(_VARS)
    return cd, fcd


def _t(fcd):
    return yaml.safe_load((fcd / "database" / "variables.yaml").read_text())["variables"]["t"]


def test_ini_tanks_is_the_highest_slot_named():
    assert config_pull._ini_tanks(_INI5) == 5
    assert config_pull._ini_tanks(_INI) == 0
    assert config_pull._ini_tanks("FUELQT.Max = 70\n# FUELQ9.Max = 1\n") == 0


def test_raise_tanks_changes_only_the_number():
    new = config_pull._raise_tanks(_VARS, 5)
    assert new == _VARS.replace("  t: 3  # Fuel Tanks", "  t: 5  # Fuel Tanks")
    assert config_pull._raise_tanks(new, 5) == new                # idempotent


def test_raise_tanks_never_lowers():
    assert config_pull._raise_tanks(_VARS, 2) == _VARS
    assert config_pull._raise_tanks(_VARS, 3) == _VARS


@pytest.mark.parametrize("text", [
    "variables:\n  e: 1\n",                          # no t to raise
    "variables:\n  t: three\n",
    "variables: {t: 3}\n",                           # a flow form the edit does not know
    "variables:\n  t: 3\nother:\n  t: 3\n",          # two t lines
    "key: [unclosed\n",
])
def test_raise_tanks_refuses_what_it_cannot_edit_safely(text):
    assert config_pull._raise_tanks(text, 5) is None


def test_maintenance_raises_t_before_the_dry_run(tanks, monkeypatch):
    cd, fcd = tanks
    seen = []
    monkeypatch.setattr(config_pull, "validate_ini",
                        lambda fcd, staged: seen.append(_t(fcd)) or (True, ""))
    s = config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["aircraft_ini"]["tanks"] == 5
    assert seen == [5]                                            # the dry run saw t: 5
    assert _t(fcd) == 5
    # The same file again: nothing changes.
    again = config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"]["state"] == "unchanged"


def test_t_is_never_lowered_by_a_profile_with_fewer_tanks(tanks, valid):
    cd, fcd = tanks
    config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    two = _INI + "FUELQ2.Max = 20\n"
    s = config_pull.install_config(_served(two), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and "tanks" not in s["aircraft_ini"]
    assert _t(fcd) == 5


def test_a_file_within_t_leaves_variables_untouched(tanks, valid):
    cd, fcd = tanks
    s = config_pull.install_config(_served(_INI + "FUELQ3.Max = 9\n"), cd=cd, fcd=fcd,
                                   maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and "tanks" not in s["aircraft_ini"]
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_outside_maintenance_t_is_not_touched(tanks, valid):
    cd, fcd = tanks
    config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd)
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


@pytest.mark.parametrize("verdict, state", [
    ((False, "fix-gateway would refuse: X"), None),
    ((None, "no fix-gateway service found"), "pending"),
])
def test_t_is_put_back_when_the_install_stops(tanks, monkeypatch, verdict, state):
    cd, fcd = tanks
    monkeypatch.setattr(config_pull, "validate_ini", lambda fcd, staged: verdict)
    s = config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == state
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_t_is_put_back_when_default_yaml_cannot_list_the_file(tanks, valid):
    cd, fcd = tanks
    (fcd / "default.yaml").write_text("initialization files: []\n")
    s = config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "pending"
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_no_variables_file_keeps_a_tank_file_staged(dirs, valid):
    cd, fcd = dirs
    s = config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "pending"
    assert "fuel tank 5" in s["aircraft_ini"]["skipped"]
    assert valid == []
    assert not (fcd / "init_data" / "aircraft.ini").exists()


def test_rollback_puts_t_back(tanks, valid):
    cd, fcd = tanks
    config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    assert not (fcd / "init_data" / "aircraft.ini").exists()


def test_rollback_never_deletes_variables_yaml(dirs):
    cd, fcd = dirs
    config_pull.snapshot(cd, fcd)                                 # no variables.yaml then
    (fcd / "database").mkdir()
    (fcd / "database" / "variables.yaml").write_text(_VARS)
    config_pull.rollback_fixgw(cd=cd, fcd=fcd)
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_a_lowered_t_is_raised_again_on_the_next_maintenance_pull(tanks, valid):
    cd, fcd = tanks
    config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    (fcd / "database" / "variables.yaml").write_text(_VARS)       # t: 3 by hand
    s = config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["aircraft_ini"]["tanks"] == 5
    assert _t(fcd) == 5


def test_a_five_tank_file_passes_fixgws_own_loader(fake_fixgw, dirs):
    # The brief's F8 failure, through the real dry-run subprocess: with t: 3
    # FUELQ5.Max is a KeyError (fix-gateway would not start); the install
    # raises t first, so the same loader accepts it.
    cd, fcd = dirs
    (fcd / "database").mkdir()
    (fcd / "database" / "variables.yaml").write_text(_VARS)
    with open(fcd / "database.yaml", "a") as f:
        f.write("FUELQt.Max float\nFUELQt.lowWarn float\nFUELQT.Max float\n")
    staged = fcd / "five.ini"
    staged.write_text(_INI5)
    ok, why = config_pull.validate_ini(fcd, staged)
    assert ok is False and "FUELQ5.Max = 12 (KeyError" in why
    s = config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed", s["aircraft_ini"]
    assert _t(fcd) == 5


# ---- CYL3 (AER-7230): fix-gateway's cylinder count is the profile's ----------

def _cyl_ini(n):
    return _INI + "".join(f"\nCHT1{i}.Max = 230\nEGT1{i}.Max = 870\n" for i in range(1, n + 1))


def _c(fcd):
    return yaml.safe_load((fcd / "database" / "variables.yaml").read_text())["variables"]["c"]


@pytest.fixture
def drops(monkeypatch):
    """This device's fix-gateway drops a plugin write past c (fix-gateway #382)."""
    monkeypatch.setattr(config_pull, "fixgw_drops_cylinder_writes", lambda: True)


def test_ini_cylinders_is_the_highest_slot_named():
    assert config_pull._ini_cylinders(_cyl_ini(9)) == 9
    assert config_pull._ini_cylinders(_cyl_ini(4)) == 4
    assert config_pull._ini_cylinders("EGT13 = 800\nCHT12.Max = 230\n") == 3
    assert config_pull._ini_cylinders(_INI) == 0
    assert config_pull._ini_cylinders("# CHT19.Max = 1\nCHTX.Max = 2\n") == 0


def test_set_var_changes_only_the_number():
    assert config_pull._set_var(_VARS, "c", 4) == _VARS.replace("  c: 6  # Cylinders",
                                                               "  c: 4  # Cylinders")
    assert config_pull._set_var(_VARS, "c", 9) == _VARS.replace("  c: 6  # Cylinders",
                                                               "  c: 9  # Cylinders")
    assert config_pull._set_var(_VARS, "c", 6) == _VARS


@pytest.mark.parametrize("text", [
    "variables:\n  e: 1\n",                          # no c to set
    "variables:\n  c: six\n",
    "variables: {c: 6}\n",
    "variables:\n  c: 6\nother:\n  c: 6\n",
])
def test_set_var_refuses_what_it_cannot_edit_safely(text):
    assert config_pull._set_var(text, "c", 4) is None


def test_maintenance_raises_c_before_the_dry_run(tanks, monkeypatch):
    cd, fcd = tanks
    seen = []
    monkeypatch.setattr(config_pull, "validate_ini",
                        lambda fcd, staged: seen.append(_c(fcd)) or (True, ""))
    s = config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["aircraft_ini"]["cylinders"] == 9
    assert seen == [9]
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS.replace(
        "  c: 6  # Cylinders", "  c: 9  # Cylinders")
    again = config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"]["state"] == "unchanged"


def test_a_four_cylinder_profile_lowers_c(tanks, valid, drops):
    cd, fcd = tanks
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["aircraft_ini"]["cylinders"] == 4
    assert _c(fcd) == 4
    assert "tanks" not in s["aircraft_ini"]


def test_tanks_and_cylinders_in_one_file_edit_both_lines(tanks, valid, drops):
    cd, fcd = tanks
    text = _INI5 + _cyl_ini(4)[len(_INI):]
    s = config_pull.install_config(_served(text), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["tanks"] == 5 and s["aircraft_ini"]["cylinders"] == 4
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS.replace(
        "c: 6", "c: 4").replace("t: 3", "t: 5")


def test_a_file_with_no_cylinder_lines_leaves_c_alone(tanks, valid):
    cd, fcd = tanks
    s = config_pull.install_config(_served(_INI), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and "cylinders" not in s["aircraft_ini"]
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_a_file_matching_c_leaves_variables_untouched(tanks, valid):
    cd, fcd = tanks
    s = config_pull.install_config(_served(_cyl_ini(6)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and "cylinders" not in s["aircraft_ini"]
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_outside_maintenance_c_is_not_touched(tanks, valid):
    cd, fcd = tanks
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd)
    assert s["aircraft_ini"]["state"] == "pending"
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


@pytest.mark.parametrize("verdict, state", [
    ((False, "fix-gateway would refuse: X"), None),
    ((None, "no fix-gateway service found"), "pending"),
])
def test_c_is_put_back_when_the_install_stops(tanks, monkeypatch, verdict, state, drops):
    cd, fcd = tanks
    monkeypatch.setattr(config_pull, "validate_ini", lambda fcd, staged: verdict)
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == state
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_a_c_that_cannot_be_set_keeps_the_file_staged(tanks, valid):
    cd, fcd = tanks
    (fcd / "database" / "variables.yaml").write_text("variables:\n  e: 1\n  t: 3\n")
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "pending"
    assert "cylinder 4" in s["aircraft_ini"]["skipped"]
    assert valid == []
    assert (fcd / "database" / "variables.yaml").read_text() == "variables:\n  e: 1\n  t: 3\n"


def test_rollback_puts_c_back(tanks, valid, drops):
    cd, fcd = tanks
    config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert _c(fcd) == 4
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_a_hand_edited_c_is_set_again_on_the_next_maintenance_pull(tanks, valid, drops):
    cd, fcd = tanks
    config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    (fcd / "database" / "variables.yaml").write_text(_VARS)       # c: 6 by hand
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["aircraft_ini"]["cylinders"] == 4
    assert _c(fcd) == 4


def test_a_nine_cylinder_file_passes_fixgws_own_loader(fake_fixgw, dirs):
    # The radial: with c: 6, CHT17.Max is a KeyError (fix-gateway would not
    # start); the install raises c first, so the same loader accepts it.
    cd, fcd = dirs
    (fcd / "database").mkdir()
    (fcd / "database" / "variables.yaml").write_text(_VARS)
    with open(fcd / "database.yaml", "a") as f:
        f.write("CHT1c.Max float\nEGT1c.Max float\n")
    staged = fcd / "nine.ini"
    staged.write_text(_cyl_ini(9))
    ok, why = config_pull.validate_ini(fcd, staged)
    assert ok is False and "CHT17.Max = 230 (KeyError" in why
    s = config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed", s["aircraft_ini"]
    assert _c(fcd) == 9


def test_c_is_not_lowered_on_a_fixgw_that_would_raise(tanks, valid, monkeypatch):
    # A device whose fix-gateway predates #382: a lowered c would make a plugin
    # writing CHT15/16 by name throw, so c stays and the pull says so.
    cd, fcd = tanks
    monkeypatch.setattr(config_pull, "fixgw_drops_cylinder_writes", lambda: False)
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed"
    assert s["aircraft_ini"]["cylinders_kept"] == {"c": 6, "profile": 4}
    assert "cylinders" not in s["aircraft_ini"]
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    # Pulled again on the same fix-gateway: nothing to do, no restart.
    again = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"]["state"] == "unchanged"
    # Once fix-gateway is updated, the next maintenance pull lowers c.
    monkeypatch.setattr(config_pull, "fixgw_drops_cylinder_writes", lambda: True)
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and s["aircraft_ini"]["cylinders"] == 4
    assert _c(fcd) == 4


def test_raising_c_needs_no_fixgw_check(tanks, valid, monkeypatch):
    cd, fcd = tanks
    monkeypatch.setattr(config_pull, "fixgw_drops_cylinder_writes",
                        lambda: pytest.fail("asked fix-gateway to raise c"))
    s = config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["cylinders"] == 9


def test_the_drop_check_asks_the_device_fixgw(fake_fixgw):
    # The stand-in fixgw has no plugin_write (as before fix-gateway #382).
    assert config_pull.fixgw_drops_cylinder_writes() is False
    db = fake_fixgw.parent / "site" / "fixgw" / "database.py"
    db.write_text(db.read_text() + "def plugin_write(key, value):\n    pass\n")
    assert config_pull.fixgw_drops_cylinder_writes() is True


def test_no_fixgw_found_means_c_is_not_lowered(monkeypatch):
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: None)
    assert config_pull.fixgw_drops_cylinder_writes() is False


# ---- AER-7525: on a fix-gateway with the variables: override, the counts ----
# ---- go in preferences.yaml.custom and variables.yaml stays as shipped -------

_REAL_OVERRIDES_PROBE = config_pull.fixgw_takes_overrides


@pytest.fixture(autouse=True)
def older_fixgw(monkeypatch):
    """Every test above runs against a fix-gateway without the override
    (before #408), the path that edits variables.yaml; never ask the host."""
    monkeypatch.setattr(config_pull, "fixgw_takes_overrides", lambda: False)


@pytest.fixture
def overrides(monkeypatch):
    monkeypatch.setattr(config_pull, "fixgw_takes_overrides", lambda: True)


def _custom_vars(fcd):
    p = fcd / "preferences.yaml.custom"
    return (yaml.safe_load(p.read_text()) or {}).get("variables") if p.exists() else None


def _edited(fcd, text):
    """variables.yaml holding ``text``, marked edited (a fresh mtime), with
    fix-gateway's shipped copy beside it as .dist, marked unedited."""
    v = fcd / "database" / "variables.yaml"
    v.write_text(text)
    d = fcd / "database" / "variables.yaml.dist"
    d.write_text(_VARS)
    os_utime = __import__("os").utime
    os_utime(d, (config_pull._FIXGW_UNEDITED,) * 2)


def _mtime(fcd):
    return __import__("os").path.getmtime(fcd / "database" / "variables.yaml")


def test_counts_go_in_preferences_and_variables_stays_shipped(tanks, overrides, drops,
                                                              monkeypatch):
    cd, fcd = tanks
    seen = []
    monkeypatch.setattr(config_pull, "validate_ini", lambda fcd, staged: seen.append(
        (_custom_vars(fcd), (fcd / "database" / "variables.yaml").read_text())) or (True, ""))
    text = _INI5 + _cyl_ini(4)[len(_INI):]
    s = config_pull.install_config(_served(text), cd=cd, fcd=fcd, maintenance=True)
    a = s["aircraft_ini"]
    assert a["state"] == "installed" and a["tanks"] == 5 and a["cylinders"] == 4
    assert seen == [({"t": 5, "c": 4}, _VARS)]                    # the dry run saw both
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    custom = (fcd / "preferences.yaml.custom").read_text()
    assert f"  t: 5  {config_pull._COUNT_MARK}\n" in custom
    assert f"  c: 4  {config_pull._COUNT_MARK}\n" in custom
    again = config_pull.install_config(_served(text), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"]["state"] == "unchanged"


def test_an_override_keeps_the_builders_lines(tanks, overrides, valid):
    cd, fcd = tanks
    mine = "# mine\nenabled:\n  CAS: true\nvariables:\n  s: 62  # my buttons\n"
    (fcd / "preferences.yaml.custom").write_text(mine)
    config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    custom = (fcd / "preferences.yaml.custom").read_text()
    assert custom.startswith(mine)
    assert yaml.safe_load(custom) == {"enabled": {"CAS": True},
                                      "variables": {"s": 62, "c": 9}}


def test_override_t_is_never_lowered(tanks, overrides, valid):
    cd, fcd = tanks
    config_pull.install_config(_served(_INI5), cd=cd, fcd=fcd, maintenance=True)
    s = config_pull.install_config(_served(_INI + "FUELQ2.Max = 20\n"), cd=cd, fcd=fcd,
                                   maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and "tanks" not in s["aircraft_ini"]
    assert _custom_vars(fcd) == {"t": 5}


def test_a_file_within_the_counts_writes_no_override(tanks, overrides, valid):
    cd, fcd = tanks
    s = config_pull.install_config(_served(_cyl_ini(6) + "FUELQ3.Max = 9\n"), cd=cd, fcd=fcd,
                                   maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed"
    assert not (fcd / "preferences.yaml.custom").exists()
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_outside_maintenance_no_override_is_written(tanks, overrides, valid):
    cd, fcd = tanks
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd)
    assert s["aircraft_ini"]["state"] == "pending"
    assert not (fcd / "preferences.yaml.custom").exists()


@pytest.mark.parametrize("verdict, state", [
    ((False, "fix-gateway would refuse: X"), None),
    ((None, "no fix-gateway service found"), "pending"),
])
def test_the_override_is_put_back_when_the_install_stops(tanks, overrides, drops, monkeypatch,
                                                        verdict, state):
    cd, fcd = tanks
    (fcd / "preferences.yaml.custom").write_text("enabled:\n  CAS: true\n")
    monkeypatch.setattr(config_pull, "validate_ini", lambda fcd, staged: verdict)
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == state
    assert (fcd / "preferences.yaml.custom").read_text() == "enabled:\n  CAS: true\n"


def test_an_override_that_cannot_be_written_keeps_the_file_staged(tanks, overrides, valid):
    cd, fcd = tanks
    (fcd / "preferences.yaml.custom").write_text("variables: {s: 62}\n")   # a flow form
    s = config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "pending" and "c: 9" in s["aircraft_ini"]["skipped"]
    assert valid == []
    assert (fcd / "preferences.yaml.custom").read_text() == "variables: {s: 62}\n"


def test_an_edited_variables_yaml_is_handed_back_to_fixgw(tanks, overrides, drops, valid):
    # The bench Pi 5 (AER-7522): an earlier config-pull wrote c: 4 into
    # variables.yaml, so fix-gateway stopped updating it. Its own count moves
    # into the preferences and the shipped copy goes back, marked unedited.
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("c: 6", "c: 4"))
    s = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    a = s["aircraft_ini"]
    assert a["state"] == "installed" and a["variables_restored"] is True
    assert "cylinders" not in a                                   # c was 4 and stays 4
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    assert _mtime(fcd) == config_pull._FIXGW_UNEDITED
    assert _custom_vars(fcd) == {"c": 4}
    again = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"]["state"] == "unchanged"


def test_a_handed_back_count_keeps_its_value_when_the_file_names_none(tanks, overrides, valid):
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("c: 6", "c: 4").replace("t: 3", "t: 5"))
    config_pull.install_config(_served(_INI), cd=cd, fcd=fcd, maintenance=True)
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    assert _custom_vars(fcd) == {"t": 5, "c": 4}                  # what fix-gateway used


def test_the_stale_h_line_goes_back_with_the_rest(tanks, overrides, valid):
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("c: 6", "c: 4") + f"  h: 2  # {config_pull._VARS_H_COMMENT}\n")
    config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS


def test_an_identical_copy_marked_edited_gets_its_mark_back(tanks, overrides, valid):
    cd, fcd = tanks
    _edited(fcd, _VARS)
    s = config_pull.install_config(_served(_INI), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["variables_restored"] is True
    assert _mtime(fcd) == config_pull._FIXGW_UNEDITED
    assert not (fcd / "preferences.yaml.custom").exists()


def test_any_other_edit_to_variables_yaml_is_left_alone(tanks, overrides, drops, valid):
    cd, fcd = tanks
    theirs = _VARS.replace("c: 6", "c: 4").replace("s: 40", "s: 62")
    _edited(fcd, theirs)
    before = _mtime(fcd)
    s = config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and "variables_restored" not in s["aircraft_ini"]
    assert (fcd / "database" / "variables.yaml").read_text() == theirs
    assert _mtime(fcd) == before
    assert _custom_vars(fcd) == {"c": 9}


def test_an_older_fixgw_leaves_an_edited_copy_and_does_not_reinstall(tanks, drops, valid):
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("c: 6", "c: 4"))
    config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS.replace("c: 6", "c: 4")
    again = config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"]["state"] == "unchanged"


def test_a_failed_hand_back_restores_the_edited_copy_and_its_mark(tanks, overrides, monkeypatch):
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("c: 6", "c: 4"))
    before = _mtime(fcd)
    monkeypatch.setattr(config_pull, "validate_ini", lambda fcd, staged: (None, "no service"))
    config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd)          # staged
    s = config_pull.install_pending_ini(cd, fcd)
    assert s["state"] == "pending"
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS.replace("c: 6", "c: 4")
    assert _mtime(fcd) == before
    assert not (fcd / "preferences.yaml.custom").exists()


def test_rollback_puts_the_hand_back_and_the_override_back(tanks, overrides, drops, valid):
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("c: 6", "c: 4"))
    before = _mtime(fcd)
    config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS.replace("c: 6", "c: 4")
    assert _mtime(fcd) == before
    assert not (fcd / "preferences.yaml.custom").exists()


def test_rollback_keeps_the_unedited_mark_of_the_shipped_copy(tanks, valid, drops):
    # An older fix-gateway: the install edits variables.yaml; rolling back
    # must leave the shipped copy marked unedited, as it found it.
    cd, fcd = tanks
    v = fcd / "database" / "variables.yaml"
    __import__("os").utime(v, (config_pull._FIXGW_UNEDITED,) * 2)
    config_pull.install_config(_served(_cyl_ini(4)), cd=cd, fcd=fcd, maintenance=True)
    assert _c(fcd) == 4
    config_pull.rollback_fixgw(cd=cd, fcd=fcd)
    assert v.read_text() == _VARS and _mtime(fcd) == config_pull._FIXGW_UNEDITED


def test_a_nine_cylinder_override_passes_fixgws_own_loader(fake_fixgw, dirs, monkeypatch):
    # Through the real probe and dry-run subprocess, against a stand-in
    # fix-gateway with #408's override: c: 9 reaches its database from the
    # preferences, and variables.yaml is never written.
    cd, fcd = dirs
    db = fake_fixgw.parent / "site" / "fixgw" / "database.py"
    db.write_text(db.read_text().replace(
        "def init(f):\n", "def init(f, overrides=None):\n").replace(
        "    with open(f) as fh:\n",
        "    variables.update(overrides or {})\n    with open(f) as fh:\n", 1))
    monkeypatch.setattr(config_pull, "fixgw_takes_overrides", _REAL_OVERRIDES_PROBE)
    monkeypatch.setattr(config_pull, "fixgw_drops_cylinder_writes", lambda: True)
    (fcd / "database").mkdir()
    (fcd / "database" / "variables.yaml").write_text(_VARS)
    with open(fcd / "database.yaml", "a") as f:
        f.write("CHT1c.Max float\nEGT1c.Max float\n")
    assert config_pull.fixgw_takes_overrides() is True
    s = config_pull.install_config(_served(_cyl_ini(9)), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed", s["aircraft_ini"]
    assert s["aircraft_ini"]["cylinders"] == 9
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    assert _custom_vars(fcd) == {"c": 9}


def test_an_up_to_date_maintenance_pull_hands_variables_back(tanks, overrides, tmp_path,
                                                             monkeypatch, capsys):
    # The bench Pi 5 as it stands: panel up to date, nothing staged, an
    # edited variables.yaml. Only a maintenance pull hands it back.
    from pyefis_data import cli
    from pyefis_data.config import write_config
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("c: 6", "c: 4"))
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 5})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    restarts = []
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify",
                        lambda: restarts.append(_custom_vars(fcd)) or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: restarts.append("pyefis") or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("up-to-date", 5, None, None))
    args = lambda m: argparse.Namespace(config=str(data), configurator_url=None,
                                        no_restart=False, wait_online=0, maintenance=m)
    assert cli.cmd_config_pull(args(False)) == 0
    assert restarts == [] and _mtime(fcd) != config_pull._FIXGW_UNEDITED
    assert cli.cmd_config_pull(args(True)) == 0
    # Restarted on the new files, then pyEfis after it (PULLORD1).
    assert restarts == [{"c": 4}, "pyefis"]
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    assert _mtime(fcd) == config_pull._FIXGW_UNEDITED
    assert "c: 4 kept in preferences.yaml.custom" in capsys.readouterr().out
    assert cli.cmd_config_pull(args(True)) == 0
    assert len(restarts) == 2                                     # nothing left to do


def test_a_served_config_with_no_ini_hands_variables_back_in_maintenance(tanks, overrides):
    cd, fcd = tanks
    _edited(fcd, _VARS.replace("t: 3", "t: 5"))
    doc = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n"
    s = config_pull.install_config(doc, cd=cd, fcd=fcd)
    assert s["variables"] == {"changed": False}
    s = config_pull.install_config(doc, cd=cd, fcd=fcd, maintenance=True)
    assert s["variables"] == {"changed": True, "counts": {"t": 5}}
    assert (fcd / "database" / "variables.yaml").read_text() == _VARS
    assert _custom_vars(fcd) == {"t": 5}
