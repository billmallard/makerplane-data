# SPDX-License-Identifier: Apache-2.0
"""WEB5 (makerplane-data#334): the aircraft profile reaches the device as a file.

The served config is the committed fixture
``tests/fixtures/served_profile_config.yaml``, byte for byte what the Worker's
``serveDeviceConfig`` sends for a profile at version 7
(``configurator/test/device_profile.test.mjs`` fails when they differ).
config-pull must verify the ``profile:`` block, write its ``json`` as
``aircraft_profile.json`` beside the panel config, remove the file when the
served config stops carrying one, and restore it when a new panel crashes
pyEfis. Nothing fix-gateway reads changes.
"""
import argparse
import hashlib
import json
from pathlib import Path

import yaml

from pyefis_data import cli, config_pull
from pyefis_data.config import Config, write_config
from tests.test_config_pull import _config_dir, _served

ROOT = Path(__file__).resolve().parents[1]
SERVED = (ROOT / "tests/fixtures/served_profile_config.yaml").read_text("utf-8")
SERVED_JSON = yaml.safe_load(SERVED)["profile"]["json"]
FILE = "aircraft_profile.json"


def _block(doc, version=8, schema_version=None, sha=None, text=None):
    """A served ``profile:`` block for the profile ``doc``."""
    text = text if text is not None else json.dumps(doc, indent=2) + "\n"
    return yaml.safe_dump({"profile": {
        "schema_version": doc.get("schema_version") if schema_version is None else schema_version,
        "version": version,
        "sha256": sha or hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "json": text}}, sort_keys=False)


def test_the_served_profile_is_written_byte_for_byte(tmp_path):
    cd = _config_dir(tmp_path)
    fcd = tmp_path / "fixgw"
    fcd.mkdir()
    summary = config_pull.install_config(SERVED, cd=cd, fcd=fcd)
    assert summary["profile"] == {"installed": True, "changed": True,
                                  "version": 7, "schema_version": 1}
    raw = (cd / FILE).read_bytes()
    served = yaml.safe_load(SERVED)["profile"]
    assert hashlib.sha256(raw).hexdigest() == served["sha256"]
    doc = json.loads(raw)
    assert doc["schema_version"] == 1
    assert doc["meta"]["fuel"]["tanks"][0]["label"] == "Réservoir G"
    assert doc["meta"]["fuel"]["tanks"][1]["label"] == "R\u0085 "
    assert list(fcd.iterdir()) == [], "nothing fix-gateway reads changes"


def test_a_repeat_pull_rewrites_nothing(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    mtime = (cd / FILE).stat().st_mtime_ns
    summary = config_pull.install_config(SERVED, cd=cd)
    assert summary["profile"]["changed"] is False
    assert (cd / FILE).stat().st_mtime_ns == mtime


def test_a_config_without_the_block_removes_the_file(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    assert summary["profile"] == {"installed": False, "changed": True}
    assert not (cd / FILE).exists()
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    assert summary["profile"] == {"installed": False, "changed": False}


def test_a_damaged_block_changes_nothing(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    doc = json.loads(SERVED_JSON)
    bad_blocks = {
        "sha256": _block(doc, sha="0" * 64),
        "not json": _block(doc, text="{not json\n"),
        "array": _block(doc, schema_version=1, text="[1]\n"),
        "schema mismatch": _block(doc, schema_version=2),
        "version": _block(doc, version=0),
        "bool version": _block(doc, version=True),
        "shape": "profile: [1, 2]\n",
        "missing json": "profile: {schema_version: 1, version: 3, sha256: x}\n",
    }
    for why, block in bad_blocks.items():
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=block), cd=cd)
        assert summary["profile"]["skipped"], why
        assert summary["profile"]["changed"] is False, why
        assert (cd / FILE).read_text("utf-8") == SERVED_JSON, why


def test_a_crash_restores_the_previous_profile(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    doc = json.loads(SERVED_JSON)
    doc["meta"]["fuel"]["tanks"][0]["label"] = "Left"
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_block(doc)), cd=cd)
    assert json.loads((cd / FILE).read_text("utf-8"))["meta"]["fuel"]["tanks"][0]["label"] == "Left"
    assert config_pull.rollback(cd) == "previous panel"
    assert (cd / FILE).read_text("utf-8") == SERVED_JSON


def test_a_crash_restores_a_profile_the_failed_install_removed(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(SERVED, cd=cd)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    assert not (cd / FILE).exists()
    assert config_pull.rollback(cd) == "previous panel"
    assert (cd / FILE).read_text("utf-8") == SERVED_JSON


def test_a_crash_through_the_cli_removes_a_profile_the_install_created(tmp_path, monkeypatch):
    cd = _config_dir(tmp_path)
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4, "config_etag": '"v4"'})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=True, wait_online=0)
    # v5: a working panel, no profile.
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _served("PFD_AI_ONLY"), '"v5"'))
    assert cli.cmd_config_pull(args) == 0
    assert not (cd / FILE).exists()

    # v6: the profile arrives with a panel that crashes pyEfis.
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 6, SERVED, '"v6-pabc"'))
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: config_pull.RESTART_CRASHED)
    monkeypatch.setattr(config_pull, "restart_pyefis", lambda **kw: True)
    args.no_restart = False
    assert cli.cmd_config_pull(args) == 1
    assert not (cd / FILE).exists(), "the profile went back with the panel"
    assert Config.load(data).config_version == 5


def test_the_cli_reports_the_installed_version(tmp_path, monkeypatch, capsys):
    cd = _config_dir(tmp_path)
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t"})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 6, SERVED, '"v6-pabc"'))
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=True, wait_online=0)
    assert cli.cmd_config_pull(args) == 0
    assert "aircraft profile: version 7 (schema 1)" in capsys.readouterr().out
