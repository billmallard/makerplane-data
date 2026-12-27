# SPDX-License-Identifier: Apache-2.0
"""BINDPANEL1 (makerplane-data#331): the panel's data bindings ride with it.

The served config is the committed fixture
``tests/fixtures/served_panel_bindings.yaml``, byte for byte what the editor
saves for one screen with a moving map
(``configurator/test/panel_databindings.test.mjs`` fails when they differ).
config-pull must write its ``databindings:`` list as
``databindings/managed.yaml``, the ``panel`` layer, point
``DATABINDING_MANAGED`` at it, clear both when a panel implies no binding, and
restore them with the panel when a new one crashes pyEfis.
"""
import argparse

import yaml

from pyefis_data import cli, config_pull
from pyefis_data.config import Config, write_config
from tests.test_config_pull import _config_dir, _read, _served

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVED = (ROOT / "tests/fixtures/served_panel_bindings.yaml").read_text("utf-8")
SERVED_BINDINGS = yaml.safe_load(SERVED)["databindings"]
FILE = "databindings/managed.yaml"
TOKEN = "DATABINDING_MANAGED"


def _token(cd):
    return (_read(cd, "preferences.yaml.custom").get("includes") or {}).get(TOKEN)


def _without_map():
    """The editor's save of a panel with no moving map: no databindings block."""
    return _served("PFD_AI_ONLY", prefs=None)


def test_the_served_bindings_are_written_as_the_panel_layer(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(SERVED, cd=cd)
    assert summary["databindings"] == {"bindings": 14, "changed": True}
    layer = _read(cd, FILE)
    assert layer == {"layer": "panel", "items": SERVED_BINDINGS}
    assert layer["items"][0] == {"key": "TSBTN{id}53", "condition": True,
                                 "action": "toggle bit", "args": "MAPAIRPORTS"}
    assert _token(cd) == FILE
    custom = _read(cd, "preferences.yaml.custom")
    assert custom["style"] == {"basic": True}, "the rest of the override is kept"
    assert custom["includes"]["SCREEN_MAP" if "SCREEN_MAP" in custom["includes"]
                              else "SCREEN_PFD_AI_ONLY"] == "screens/managed.yaml"


def test_a_repeat_pull_rewrites_nothing(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    mtime = (cd / FILE).stat().st_mtime_ns
    summary = config_pull.install_config(SERVED, cd=cd)
    assert summary["databindings"] == {"bindings": 14, "changed": False}
    assert (cd / FILE).stat().st_mtime_ns == mtime


def test_a_panel_without_the_map_clears_the_file_and_the_token(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    summary = config_pull.install_config(_without_map(), cd=cd)
    assert summary["databindings"] == {"bindings": 0, "changed": True}
    assert not (cd / FILE).exists()
    assert TOKEN not in _read(cd, "preferences.yaml.custom")["includes"]
    summary = config_pull.install_config(_without_map(), cd=cd)
    assert summary["databindings"] == {"bindings": 0, "changed": False}


def test_a_device_that_never_had_bindings_gets_no_token(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(_without_map(), cd=cd)
    assert summary["databindings"] == {"bindings": 0, "changed": False}
    assert not (cd / FILE).exists()
    assert _token(cd) is None


def test_the_builders_own_bindings_are_never_touched(tmp_path):
    cd = _config_dir(tmp_path)
    own = cd / "databindings" / "default.yaml"
    own.parent.mkdir()
    own.write_text("items:\n  - key: TSBTN{id}53\n    action: none\n", encoding="utf-8")
    config_pull.install_config(SERVED, cd=cd)
    config_pull.install_config(_without_map(), cd=cd)
    assert own.read_text("utf-8") == "items:\n  - key: TSBTN{id}53\n    action: none\n"


def test_a_malformed_list_changes_nothing(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    before = (cd / FILE).read_text("utf-8")
    good = dict(SERVED_BINDINGS[0])
    bad = {
        "not a list": {"key": "TSBTN{id}53"},
        "a record that is not a mapping": ["TSBTN{id}53"],
        "an include": [dict(good, include="DATABINDING_CONFIG")],
        "an unknown field": [dict(good, module="os")],
        "no key": [{k: v for k, v in good.items() if k != "key"}],
        "a key that is not a string": [dict(good, key=53)],
        "no action": [{k: v for k, v in good.items() if k != "action"}],
    }
    for why, block in bad.items():
        doc = yaml.safe_load(_without_map())
        doc["databindings"] = block
        summary = config_pull.install_config(yaml.safe_dump(doc), cd=cd)
        assert summary["databindings"]["changed"] is False, why
        assert summary["databindings"]["skipped"], why
        assert (cd / FILE).read_text("utf-8") == before, why
        assert _token(cd) == FILE, why


def test_evaluate_in_a_binding_is_refused_before_anything_is_touched(tmp_path):
    cd = _config_dir(tmp_path)
    doc = yaml.safe_load(SERVED)
    doc["databindings"][0]["action"] = "evaluate"
    custom = (cd / "preferences.yaml.custom").read_text("utf-8")
    try:
        config_pull.install_config(yaml.safe_dump(doc), cd=cd)
    except ValueError as e:
        assert "evaluate" in str(e)
    else:
        raise AssertionError("an evaluate binding was installed")
    assert not (cd / FILE).exists()
    assert (cd / "preferences.yaml.custom").read_text("utf-8") == custom


def test_the_file_is_part_of_the_panel_snapshot(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    config_pull.install_config(SERVED, cd=cd)
    manifest = (cd / ".panel_backup" / "manifest.txt").read_text("utf-8").split()
    assert FILE in manifest
    assert (cd / ".panel_backup" / FILE).read_text("utf-8") == (cd / FILE).read_text("utf-8")


def test_a_crash_restores_bindings_the_failed_install_removed(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    text = (cd / FILE).read_text("utf-8")
    config_pull.install_config(_without_map(), cd=cd)
    assert not (cd / FILE).exists()
    assert config_pull.rollback(cd) == "previous panel"
    assert (cd / FILE).read_text("utf-8") == text
    assert _token(cd) == FILE


def test_a_crash_removes_bindings_the_failed_install_created(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_without_map(), cd=cd)
    config_pull.install_config(SERVED, cd=cd)
    assert (cd / FILE).exists()
    assert config_pull.rollback(cd) == "previous panel"
    assert not (cd / FILE).exists()
    assert _token(cd) is None


def test_a_crash_through_the_cli_takes_the_bindings_back_with_the_panel(tmp_path, monkeypatch):
    cd = _config_dir(tmp_path)
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4, "config_etag": '"v4"'})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=True, wait_online=0)
    # v5: a working panel, no map.
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _without_map(), '"v5"'))
    assert cli.cmd_config_pull(args) == 0
    assert not (cd / FILE).exists()

    # v6: the map and its bindings arrive with a panel that crashes pyEfis.
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 6, SERVED, '"v6"'))
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: config_pull.RESTART_CRASHED)
    monkeypatch.setattr(config_pull, "restart_pyefis", lambda **kw: True)
    args.no_restart = False
    assert cli.cmd_config_pull(args) == 1
    assert not (cd / FILE).exists(), "the bindings went back with the panel"
    assert _token(cd) is None
    assert Config.load(data).config_version == 5


def test_the_cli_reports_the_bindings(tmp_path, monkeypatch, capsys):
    cd = _config_dir(tmp_path)
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t"})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=True, wait_online=0)
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 6, SERVED, '"v6"'))
    assert cli.cmd_config_pull(args) == 0
    assert "panel bindings: 14" in capsys.readouterr().out
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 7, _without_map(), '"v7"'))
    assert cli.cmd_config_pull(args) == 0
    assert "panel bindings: removed (the panel implies none)" in capsys.readouterr().out
