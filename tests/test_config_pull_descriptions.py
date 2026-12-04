# SPDX-License-Identifier: Apache-2.0
"""INS11 (AER-7019): a described instrument reaches the device with its design.

The served config is the committed fixture
``tests/fixtures/served_described_instrument.yaml``, byte for byte what the
Worker's ``serveDeviceConfig`` sends for a panel using ``user.test_dial``
(``configurator/test/instrument_descriptions.test.mjs`` fails when they
differ). config-pull must write the description where pyEfis loads it,
remove one the panel stops using, and roll it back with the screen when the
new panel crashes pyEfis.
"""
import argparse
import base64
import hashlib
from pathlib import Path

import yaml

from pyefis_data import cli, config_pull
from pyefis_data.config import Config, write_config
from tests.test_config_pull import _config_dir, _served

ROOT = Path(__file__).resolve().parents[1]
SERVED = (ROOT / "tests/fixtures/served_described_instrument.yaml").read_text("utf-8")
DIAL = (ROOT / "configurator/test/fixtures/described_test_dial.yaml").read_text("utf-8")
INSTALLED = "instruments/managed_user.test_dial.yaml"


def _block(**files):
    """A served ``instrument_descriptions:`` block for ``{type: text}``."""
    entries = {t.replace("__", "."): {
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "base64": base64.b64encode(text.encode()).decode()} for t, text in files.items()}
    return yaml.safe_dump({"instrument_descriptions": entries}, sort_keys=False)


def _screen_types(cd):
    doc = yaml.safe_load((cd / "screens" / "managed.yaml").read_text("utf-8"))
    return [i["type"] for i in next(iter(doc.values()))["instruments"]]


def test_the_served_description_is_installed_where_pyefis_loads_it(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(SERVED, cd=cd)
    assert (cd / INSTALLED).read_bytes() == DIAL.encode("utf-8")
    assert summary["instruments"] == {"types": ["user.test_dial"]}
    assert "user.test_dial" in _screen_types(cd)


def test_a_crash_after_install_rolls_the_description_back_with_the_screen(tmp_path, monkeypatch):
    cd = _config_dir(tmp_path)
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4, "config_etag": '"v4"'})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=True, wait_online=0)
    # v5: a working panel with no described instrument.
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _served("PFD_AI_ONLY"), '"v5"'))
    assert cli.cmd_config_pull(args) == 0
    good_screen = (cd / "screens" / "managed.yaml").read_text("utf-8")
    assert not (cd / INSTALLED).exists()

    # v6: the panel with the described instrument, and pyEfis crashes on it.
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 6, SERVED, '"v6-pabc"'))
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: config_pull.RESTART_CRASHED)
    monkeypatch.setattr(config_pull, "restart_pyefis", lambda **kw: True)
    args.no_restart = False
    assert cli.cmd_config_pull(args) == 1
    assert (cd / "screens" / "managed.yaml").read_text("utf-8") == good_screen
    assert not (cd / INSTALLED).exists(), "the description went back with the screen"
    assert Config.load(data).config_version == 5


def test_a_crash_restores_the_previous_text_of_a_changed_description(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    changed = DIAL.replace("label: Test dial", "label: Test dial 2")
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_block(user__test_dial=changed)), cd=cd)
    assert (cd / INSTALLED).read_text("utf-8") == changed
    assert config_pull.rollback(cd) == "previous panel"
    assert (cd / INSTALLED).read_text("utf-8") == DIAL


def test_a_description_the_panel_stops_using_is_removed_and_the_builders_kept(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    mine = cd / "instruments" / "mine.yaml"
    mine.write_text("hand placed\n", encoding="utf-8")
    hand_managed_name = cd / "instruments" / "managed.txt"
    hand_managed_name.write_text("not a description\n", encoding="utf-8")
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    assert summary["instruments"] == {"types": []}
    assert not (cd / INSTALLED).exists()
    assert mine.read_text("utf-8") == "hand placed\n"
    assert hand_managed_name.exists()


def test_a_damaged_block_changes_nothing(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    good = _block(user__test_dial=DIAL)
    bad_blocks = {
        "sha256": good.replace(hashlib.sha256(DIAL.encode()).hexdigest(), "0" * 64),
        "base64": yaml.safe_dump({"instrument_descriptions": {
            "user.test_dial": {"sha256": "x", "base64": "not base64!"}}}),
        "type": yaml.safe_dump({"instrument_descriptions": {
            "Arc_Gauge": {"sha256": hashlib.sha256(DIAL.encode()).hexdigest(),
                          "base64": base64.b64encode(DIAL.encode()).decode()}}}),
        "shape": "instrument_descriptions: [1, 2]\n",
    }
    for why, block in bad_blocks.items():
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=block), cd=cd)
        assert summary["instruments"]["types"] == [], why
        assert summary["instruments"]["skipped"], why
        assert (cd / INSTALLED).read_text("utf-8") == DIAL, why


def test_a_panel_with_no_described_instrument_writes_no_folder(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    assert not (cd / "instruments").exists()
