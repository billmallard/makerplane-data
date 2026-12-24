# SPDX-License-Identifier: Apache-2.0
"""GLIDE4 (AER-8850): config-pull delivers the profile's glide numbers.

fix-gateway's glide plugin draws nothing until IAS.Vg and three numbers are
set, none with a default. Best glide rides aircraft.ini as ``IAS.Vg``; the
glide ratio, arrival height and turn bank ride the served ``fixgw:`` block
and are written as top-level lines of fix-gateway's preferences.yaml.custom,
where the plugin reads them. A fix-gateway older than GLIDE2 has no Vg aux
and refuses the whole aircraft.ini on it, so config-pull asks the device's
own fix-gateway first and leaves that one line out.
"""
import argparse
import hashlib

import pytest
import yaml

from pyefis_data import config_pull
from tests.test_aircraft_ini import (_INI, _MAIN, _served, dirs, fake_fixgw,  # noqa: F401
                                     older_fixgw, valid)

_VG_INI = _INI.replace("IAS.Vne = 160\n", "IAS.Vg = 68.5\nIAS.Vne = 160\n")
_GLIDE = {"glide_ratio": 8.5, "glide_arrival_height_ft": 1000, "glide_turn_bank_deg": 30}
_CUSTOM = "# my own settings\nenabled:\n  GLIDE: true\n"


def _served_with(glide=None, text=_INI):
    """_served(text) with the glide lines in its fixgw block, as the
    configurator writes them (src/device_prefs.ts)."""
    body = _served(text)
    lines = "".join(f"  {k}: {v}\n" for k, v in (glide or {}).items())
    return body.replace("fixgw:\n", "fixgw:\n" + lines, 1)


def _custom(fcd):
    return (fcd / "preferences.yaml.custom").read_text()


# ---- the glide numbers, in fix-gateway's preferences ---------------------------

def test_served_glide_reads_each_number_it_sets():
    doc = yaml.safe_load(_served_with(_GLIDE))
    assert config_pull._served_glide(doc["fixgw"]) == _GLIDE
    assert config_pull._served_glide({"glide_turn_bank_deg": 25}) == {"glide_turn_bank_deg": 25}
    assert config_pull._served_glide({"ownship_address": "AB4549"}) == {}
    assert config_pull._served_glide(None) == {}


@pytest.mark.parametrize("block", [
    {"glide_ratio": 0}, {"glide_ratio": -9}, {"glide_ratio": "9"}, {"glide_ratio": True},
    {"glide_turn_bank_deg": 90}, {"glide_arrival_height_ft": float("inf")},
    {"glide_arrival_height_ft": 1e-07}, ["glide_ratio"],
])
def test_a_glide_number_out_of_the_plugins_range_is_refused(block):
    assert isinstance(config_pull._served_glide(block), tuple)


def test_glide_numbers_are_written_as_marked_top_level_lines(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    res = config_pull._apply_glide(cd, fcd, dict(_GLIDE))
    assert res == {"glide": _GLIDE, "changed": True}
    text = _custom(fcd)
    assert text.startswith(_CUSTOM)                       # every other line kept
    for k, v in _GLIDE.items():
        assert f"{k}: {v}  {config_pull._GLIDE_MARK}\n" in text
    assert yaml.safe_load(text) == {"enabled": {"GLIDE": True}, **_GLIDE}
    # The same numbers again: nothing changes, so no fix-gateway restart.
    assert config_pull._apply_glide(cd, fcd, dict(_GLIDE)) == {"glide": _GLIDE, "changed": False}
    # One changed: that line only.
    res = config_pull._apply_glide(cd, fcd, dict(_GLIDE, glide_ratio=9.2))
    assert res["changed"] and yaml.safe_load(_custom(fcd))["glide_ratio"] == 9.2
    assert _custom(fcd).count("glide_ratio:") == 1


def test_each_number_is_independent_and_none_has_a_default(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    config_pull._apply_glide(cd, fcd, {"glide_turn_bank_deg": 25})
    doc = yaml.safe_load(_custom(fcd))
    assert doc["glide_turn_bank_deg"] == 25
    assert "glide_ratio" not in doc and "glide_arrival_height_ft" not in doc


def test_no_glide_numbers_and_none_written_before_touches_nothing(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    assert config_pull._apply_glide(cd, fcd, {"ownship_address": "AB4549"}) == \
        {"glide": {}, "changed": False}
    assert config_pull._apply_glide(cd, fcd, None) == {"glide": {}, "changed": False}
    assert _custom(fcd) == _CUSTOM


def test_a_number_the_profile_unsets_is_removed_only_while_it_is_ours(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    config_pull._apply_glide(cd, fcd, dict(_GLIDE))
    # By hand, someone sets their own bank.
    text = _custom(fcd).replace(f"glide_turn_bank_deg: 30  {config_pull._GLIDE_MARK}",
                                "glide_turn_bank_deg: 20")
    (fcd / "preferences.yaml.custom").write_text(text)
    res = config_pull._apply_glide(cd, fcd, {})
    assert res["changed"]
    assert yaml.safe_load(_custom(fcd)) == {"enabled": {"GLIDE": True}, "glide_turn_bank_deg": 20}
    # Not ours any more: a later pull leaves it too.
    assert config_pull._apply_glide(cd, fcd, {})["changed"] is False
    assert "glide_turn_bank_deg: 20" in _custom(fcd)


def test_a_malformed_glide_number_changes_nothing(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    config_pull._apply_glide(cd, fcd, dict(_GLIDE))
    before = _custom(fcd)
    res = config_pull._apply_glide(cd, fcd, dict(_GLIDE, glide_turn_bank_deg=95))
    assert res["changed"] is False and "glide_turn_bank_deg" in res["skipped"]
    assert _custom(fcd) == before


def test_a_file_that_cannot_be_edited_safely_is_left(dirs):
    cd, fcd = dirs
    block = "glide_ratio:\n  clean: 9\n"                  # a block form: not ours to edit
    (fcd / "preferences.yaml.custom").write_text(block)
    res = config_pull._apply_glide(cd, fcd, dict(_GLIDE))
    assert res["changed"] is False and "safely" in res["skipped"]
    assert _custom(fcd) == block


def test_install_config_writes_the_glide_numbers_without_maintenance(dirs, valid):
    # Like the ownship address: written at once, read when fix-gateway next
    # starts; restarted only in maintenance mode (the CLI's call).
    cd, fcd = dirs
    s = config_pull.install_config(_served_with(_GLIDE), cd=cd, fcd=fcd)
    assert s["glide"] == {"glide": _GLIDE, "changed": True}
    assert {k: yaml.safe_load(_custom(fcd))[k] for k in _GLIDE} == _GLIDE
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd)
    assert s["glide"]["changed"] is True
    assert not set(_GLIDE) & set(yaml.safe_load(_custom(fcd)) or {})


def test_rollback_puts_fixgws_preferences_back(dirs, valid):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    config_pull.install_config(_served_with(_GLIDE), cd=cd, fcd=fcd)
    assert _custom(fcd) != _CUSTOM
    config_pull.rollback_fixgw(cd=cd, fcd=fcd)
    assert _custom(fcd) == _CUSTOM


# ---- IAS.Vg, against a stand-in fix-gateway with and without the slot --------

def _with_vg(fcd):
    with open(fcd / "database.yaml", "a") as f:
        f.write("IAS.Vg float\n")


def test_a_gateway_without_the_vg_slot_still_installs_the_rest(fake_fixgw, dirs):
    # Before GLIDE2 fix-gateway has no Vg aux, and one line it lacks refuses
    # the whole file (and would stop it at startup). The stand-in's database
    # has IAS.Vne and IAS.Vs0, not IAS.Vg.
    cd, fcd = dirs
    s = config_pull.install_config(_served(_VG_INI), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed", s["aircraft_ini"]
    assert s["aircraft_ini"]["changed"] is True
    live = (fcd / "init_data" / "aircraft.ini").read_text()
    assert "IAS.Vg" not in live
    assert live == _INI                                   # every other line, as served
    assert (fcd / "default.yaml").read_text() == config_pull._enrol_ini(_MAIN)


def test_the_omitted_line_is_reported_and_a_repull_changes_nothing(fake_fixgw, dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(_VG_INI), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["omitted"] == ["IAS.Vg"]
    assert s["aircraft_ini"]["sha256"] == hashlib.sha256(_INI.encode()).hexdigest()
    again = config_pull.install_config(_served(_VG_INI), cd=cd, fcd=fcd, maintenance=True)
    assert again["aircraft_ini"]["state"] == "unchanged"   # no fix-gateway restart loop
    # Once fix-gateway has the slot, the same file installs whole.
    _with_vg(fcd)
    s = config_pull.install_config(_served(_VG_INI), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed" and "omitted" not in s["aircraft_ini"]
    assert (fcd / "init_data" / "aircraft.ini").read_text() == _VG_INI


@pytest.mark.parametrize("text, glide", [(_VG_INI, _GLIDE), (_INI, None)])
def test_dry_run_passes_with_and_without_the_glide_fields(fake_fixgw, dirs, text, glide):
    cd, fcd = dirs
    _with_vg(fcd)
    s = config_pull.install_config(_served_with(glide, text), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed", s["aircraft_ini"]
    assert "omitted" not in s["aircraft_ini"]
    assert (fcd / "init_data" / "aircraft.ini").read_text() == text
    assert s["glide"]["glide"] == (glide or {})
    staged = fcd / "check.ini"
    staged.write_text(text)
    assert config_pull.validate_ini(fcd, staged) == (True, "")


def test_the_vg_probe_asks_the_device_fixgw(fake_fixgw, dirs):
    cd, fcd = dirs
    assert config_pull.fixgw_has_key(fcd, "IAS.Vne", "160") is True
    assert config_pull.fixgw_has_key(fcd, "IAS.Vg", "68.5") is False
    _with_vg(fcd)
    assert config_pull.fixgw_has_key(fcd, "IAS.Vg", "68.5") is True


def test_no_fixgw_found_keeps_the_line_for_the_dry_run(monkeypatch, tmp_path):
    monkeypatch.setattr(config_pull, "_fixgw_unit", lambda: None)
    assert config_pull.fixgw_has_key(tmp_path, "IAS.Vg", "68.5") is None
    assert config_pull._vg_absent(tmp_path, _VG_INI) is False


def test_without_a_vg_line_the_gateway_is_not_asked(dirs, valid, monkeypatch):
    cd, fcd = dirs
    monkeypatch.setattr(config_pull, "fixgw_has_key",
                        lambda *a: pytest.fail("asked fix-gateway about IAS.Vg"))
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["aircraft_ini"]["state"] == "installed"
    config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)


def test_ini_without_vg_drops_only_that_line():
    assert config_pull._ini_without_vg(_VG_INI) == _INI
    assert config_pull._ini_without_vg(_INI) == _INI
    only = "# h\n\nIAS.Vg = 70\n\nOILT1.Max = 245\n"
    assert config_pull._ini_without_vg(only) == "# h\n\nOILT1.Max = 245\n"
    assert config_pull._ini_without_vg("# h\n\nIAS.Vg = 70\n") == "# h\n"


# ---- the CLI says what it did ----------------------------------------------

def _cli(tmp_path, monkeypatch, cd, fcd, served):
    from pyefis_data import cli
    from pyefis_data.config import write_config
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    restarts = []
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify",
                        lambda: restarts.append("fixgw") or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_and_verify", lambda **kw: config_pull.RESTART_OK)
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("updated", 5, served, '"v5-p1"'))

    def run(maintenance=False):
        return cli.cmd_config_pull(argparse.Namespace(
            config=str(data), configurator_url=None, no_restart=False, wait_online=0,
            maintenance=maintenance))
    return run, restarts


def test_cli_reports_the_glide_numbers_and_restarts_fixgw_only_in_maintenance(
        dirs, valid, tmp_path, monkeypatch, capsys):
    cd, fcd = dirs
    run, restarts = _cli(tmp_path, monkeypatch, cd, fcd, _served_with(_GLIDE))
    assert run() == 0
    out = capsys.readouterr()
    assert "fix-gateway glide numbers: glide_ratio 8.5, glide_arrival_height_ft 1000, " \
           "glide_turn_bank_deg 30" in out.out
    assert "the glide numbers apply when it next starts" in out.err
    assert restarts == []
    (fcd / "preferences.yaml.custom").write_text("")
    assert run(maintenance=True) == 0
    assert restarts == ["fixgw"]


def test_cli_says_when_it_left_ias_vg_out(fake_fixgw, dirs, tmp_path, monkeypatch, capsys):
    cd, fcd = dirs
    run, restarts = _cli(tmp_path, monkeypatch, cd, fcd, _served(_VG_INI))
    assert run(maintenance=True) == 0
    err = capsys.readouterr().err
    assert "left out IAS.Vg (best-glide speed)" in err and "NO PERF" in err
    assert restarts == ["fixgw"]
