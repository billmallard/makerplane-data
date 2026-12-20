# SPDX-License-Identifier: Apache-2.0
"""XPDR4 (makerplane-data#422): config-pull writes the profile's transponder
VFR code as ``vfr_code`` in the ``xpdr:`` block of fix-gateway's
connections/xplane.yaml (fix-gateway plugins/xplane/xpdr.py, XPDR1).

The served ``fixgw:`` block's ``xpdr: {vfr_code: "dddd"}`` is checked,
staged outside maintenance mode, and in it written on the one line, quoted
and marked, keeping every other line. Dropping the section puts back the
line it replaced. Pure file logic against fake config dirs, plus a check
through fix-gateway's real loader and adapter when they are importable.
"""
import argparse
import os
import textwrap
from pathlib import Path

import pytest
import yaml

from pyefis_data import config_pull

# The head of fix-gateway's shipped connections/xplane.yaml and its nav,
# xpdr and audio blocks (fix-gateway dev 5db01c51), trimmed.
_XPLANE = textwrap.dedent('''\
    # ONE KEY, ONE WRITER. X-Plane writes the same attitude, air data and position
    xplane:
        load: XPLANE
        module: fixgw.plugins.xplane

        ipaddress: 127.0.0.1
        udp_in:  49001

        nav:
            enabled: true
            radios: [1, 2]
            frequency_scale: 10.0

        # ---------------------------------------------------------------------
        # X-Plane as the transponder (XPDR1, doc/transponder_keys.md). Off by
        # default.
        #   vfr_code: the code VFR sets, four digits 0-7 (1200; AIM 4-1-20.a.5
        #             names 1202, 1255 and 1277 for other flights). Another
        #             value keeps the adapter off.
        # ---------------------------------------------------------------------
        xpdr:
            enabled: false
            vfr_code: 1200

        # ---------------------------------------------------------------------
        # X-Plane as the audio panel's mixer (AUD1, database/audio_panel.yaml).
        # ---------------------------------------------------------------------
        audio:
            # enabled: true
    ''')
_ON = _XPLANE.replace("enabled: false\n        vfr_code", "enabled: true\n        vfr_code")
_MARK = config_pull._XPDR_MARK
_PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n"


def _served(code=None):
    return _PANEL + (f'fixgw:\n  xpdr:\n    vfr_code: "{code}"\n' if code is not None else "")


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    cd = tmp_path / "pyefis"
    (cd / "main").mkdir(parents=True)
    (cd / "screens").mkdir()
    (cd / "main" / "default.yaml").write_text("defaultScreen: PFD\n")
    (cd / "preferences.yaml.custom").write_text("includes: {}\n")
    fcd = tmp_path / "fixgw"
    (fcd / "connections").mkdir(parents=True)
    (fcd / "connections" / "xplane.yaml").write_text(_ON)   # a builder turned it on
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(fcd))
    monkeypatch.setenv("PYEFIS_CONFIG_DIR", str(cd))
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "legacy_overlay", lambda cd, scope=None: config_pull.LEGACY_NONE)
    return cd, fcd


def _text(fcd):
    return (fcd / "connections" / "xplane.yaml").read_text()


def _xpdr(fcd):
    return yaml.safe_load(_text(fcd))["xplane"]["xpdr"]


def _shipped(fcd, text=_XPLANE):
    p = fcd / "connections" / "xplane.yaml"
    p.write_text(text)
    os.utime(p, (config_pull._FIXGW_UNEDITED, config_pull._FIXGW_UNEDITED))


# ---- the served section -------------------------------------------------------

def test_served_section_parses():
    assert config_pull._served_xpdr({"xpdr": {"vfr_code": "0017"}}) == {"vfr_code": "0017"}
    assert config_pull._served_xpdr(None) is None
    assert config_pull._served_xpdr({"ownship_address": "A47474"}) is None


@pytest.mark.parametrize("x", [{"vfr_code": 1200}, {"vfr_code": "1280"}, {"vfr_code": "120"},
                               {"vfr_code": "1200", "mode": "ALT"}, "1200", {}])
def test_a_bad_section_is_refused_with_a_reason(x):
    r = config_pull._served_xpdr({"xpdr": x})
    assert isinstance(r, tuple) and r[0] is config_pull._MALFORMED and r[1]


# ---- writing it ---------------------------------------------------------------

def test_the_code_replaces_the_one_line_quoted_and_marked(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"] == {"state": "installed", "changed": True, "vfr_code": "1202"}
    want = _ON.replace("        vfr_code: 1200\n", f'        vfr_code: "1202"  {_MARK}\n')
    assert _text(fcd) == want
    assert _xpdr(fcd) == {"enabled": True, "vfr_code": "1202"}


def test_leading_zeros_survive_where_an_unquoted_code_would_be_octal(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("0017"), cd=cd, fcd=fcd, maintenance=True)
    assert _xpdr(fcd)["vfr_code"] == "0017"
    assert yaml.safe_load("vfr_code: 0017")["vfr_code"] == 15     # why it is quoted
    assert config_pull._xpdr_code_of(_xpdr(fcd)["vfr_code"]) == "0017"


def test_a_second_pull_changes_nothing(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    before = _text(fcd)
    s = config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "unchanged" and s["xpdr"]["changed"] is False
    assert _text(fcd) == before


def test_the_shipped_1200_is_already_the_code(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served("1200"), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "unchanged"
    assert _text(fcd) == _ON


def test_a_block_without_the_line_gets_it_at_the_childrens_indent(dirs):
    cd, fcd = dirs
    (fcd / "connections" / "xplane.yaml").write_text(_ON.replace("        vfr_code: 1200\n", ""))
    s = config_pull.install_config(_served("1255"), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "installed"
    assert f'        enabled: true\n        vfr_code: "1255"  {_MARK}\n' in _text(fcd)
    assert _xpdr(fcd) == {"enabled": True, "vfr_code": "1255"}


def test_outside_maintenance_it_is_only_staged(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served("1202"), cd=cd, fcd=fcd)
    assert s["xpdr"]["state"] == "pending"
    assert _text(fcd) == _ON
    assert config_pull.pending_xpdr(cd) == {"vfr_code": "1202"}
    s = config_pull.install_pending_xpdr(cd, fcd)
    assert s["state"] == "installed" and _xpdr(fcd)["vfr_code"] == "1202"
    assert config_pull.pending_xpdr(cd) is None


def test_a_new_code_replaces_config_pulls_line_and_keeps_what_it_replaced(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    config_pull.install_config(_served("1255"), cd=cd, fcd=fcd, maintenance=True)
    assert _xpdr(fcd)["vfr_code"] == "1255"
    assert [l for l in _text(fcd).splitlines() if l.lstrip().startswith("vfr_code:")] == \
        [f'        vfr_code: "1255"  {_MARK}']
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "removed" and s["xpdr"]["changed"] is True
    assert _text(fcd) == _ON                       # the builder's own line, byte for byte


def test_dropping_the_section_is_staged_too(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd)
    assert s["xpdr"]["state"] == "pending" and config_pull.pending_xpdr(cd) == {"off": True}
    assert _xpdr(fcd)["vfr_code"] == "1202"
    assert config_pull.install_pending_xpdr(cd, fcd)["state"] == "removed"
    assert _text(fcd) == _ON


def test_a_line_added_is_removed_again(dirs):
    cd, fcd = dirs
    bare = _ON.replace("        vfr_code: 1200\n", "")
    (fcd / "connections" / "xplane.yaml").write_text(bare)
    config_pull.install_config(_served("1255"), cd=cd, fcd=fcd, maintenance=True)
    config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert _text(fcd) == bare


def test_a_line_changed_by_hand_is_left_when_the_section_goes(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    hand = _text(fcd).replace(f'"1202"  {_MARK}', "1277  # mine")
    (fcd / "connections" / "xplane.yaml").write_text(hand)
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] is None and _text(fcd) == hand
    assert config_pull._ours_xpdr(cd) is None


def test_no_section_and_nothing_written_touches_nothing(dirs):
    cd, fcd = dirs
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"] == {"state": None, "changed": False}
    assert _text(fcd) == _ON


def test_a_malformed_section_changes_nothing_and_keeps_earlier_lines(dirs):
    cd, fcd = dirs
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    before = _text(fcd)
    s = config_pull.install_config(_PANEL + "fixgw:\n  xpdr:\n    vfr_code: 1280\n",
                                   cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["skipped"] and s["xpdr"]["changed"] is False
    assert _text(fcd) == before


# ---- what it does not edit ------------------------------------------------------

def test_a_shipped_copy_with_the_adapter_off_is_left_alone(dirs):
    # The code does nothing while the adapter is off, and an edit would stop
    # fix-gateway updating the file it still owns.
    cd, fcd = dirs
    _shipped(fcd)
    mtime = os.path.getmtime(fcd / "connections" / "xplane.yaml")
    s = config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    assert "adapter is off" in s["xpdr"]["skipped"] and s["xpdr"]["changed"] is False
    assert _text(fcd) == _XPLANE
    assert os.path.getmtime(fcd / "connections" / "xplane.yaml") == mtime
    assert config_pull.pending_xpdr(cd) is None


def test_an_edited_copy_with_the_adapter_off_gets_the_code(dirs):
    # Already edited: fix-gateway no longer updates it, so writing costs
    # nothing, and the code is ready when the adapter is turned on.
    cd, fcd = dirs
    (fcd / "connections" / "xplane.yaml").write_text(_XPLANE)
    s = config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "installed" and "warning" not in s["xpdr"]


def test_a_shipped_copy_with_the_adapter_on_is_written_with_a_warning_and_handed_back(dirs):
    cd, fcd = dirs
    _shipped(fcd, _ON)
    s = config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "installed"
    assert "no longer updates it" in s["xpdr"]["warning"]
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "removed" and _text(fcd) == _ON
    assert os.path.getmtime(fcd / "connections" / "xplane.yaml") == config_pull._FIXGW_UNEDITED


@pytest.mark.parametrize("text", [
    None,                                                          # no file
    _ON.replace("    xpdr:\n        enabled: true\n        vfr_code: 1200\n", ""),   # pre-XPDR1
    _ON.replace("    xpdr:\n        enabled: true\n        vfr_code: 1200\n",
                "    xpdr: {enabled: true, vfr_code: 1200}\n"),     # flow form
    _ON.replace("        vfr_code: 1200\n", "        vfr_code: 1200\n        vfr_code: 1202\n"),
])
def test_a_file_it_cannot_edit_safely_keeps_the_change_staged(dirs, text):
    cd, fcd = dirs
    p = fcd / "connections" / "xplane.yaml"
    if text is None:
        p.unlink()
    else:
        p.write_text(text)
    s = config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["skipped"] and s["xpdr"]["changed"] is False
    assert config_pull.pending_xpdr(cd) == {"vfr_code": "1202"}
    assert (p.read_text() if text is not None else None) == text


def test_an_xpdr_key_under_another_block_is_not_the_adapters(dirs):
    cd, fcd = dirs
    p = fcd / "connections" / "xplane.yaml"
    p.write_text(_ON.replace("        radios: [1, 2]\n",
                             "        radios: [1, 2]\n        extra:\n            vfr_code: 1\n"))
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    doc = yaml.safe_load(p.read_text())["xplane"]
    assert doc["xpdr"]["vfr_code"] == "1202" and doc["nav"]["extra"] == {"vfr_code": 1}


# ---- rollback -----------------------------------------------------------------

def test_rollback_puts_the_file_and_its_mark_back(dirs):
    cd, fcd = dirs
    _shipped(fcd, _ON)
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    assert _xpdr(fcd)["vfr_code"] == "1202"
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert _text(fcd) == _ON
    assert os.path.getmtime(fcd / "connections" / "xplane.yaml") == config_pull._FIXGW_UNEDITED


def test_rollback_never_removes_xplane_yaml(dirs):
    cd, fcd = dirs
    (fcd / "connections" / "xplane.yaml").unlink()
    config_pull.install_config(_served("1202"), cd=cd, fcd=fcd, maintenance=True)
    (fcd / "connections" / "xplane.yaml").write_text(_ON)       # fix-gateway's update
    config_pull.rollback_fixgw(cd=cd, fcd=fcd)
    assert _text(fcd) == _ON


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
                        lambda: restarts.append(_xpdr(fcd)["vfr_code"]) or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_and_verify", lambda **kw: config_pull.RESTART_OK)
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)

    def args(maintenance=False):
        return argparse.Namespace(config=str(data), configurator_url=None, no_restart=False,
                                  wait_online=0, maintenance=maintenance)

    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _served("1202"), '"v5-p1"'))
    assert cli.cmd_config_pull(args()) == 0
    err = capsys.readouterr().err
    assert restarts == [] and _text(fcd) == _ON
    assert "transponder (VFR code 1202) is staged" in err and "--maintenance" in err
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: ("up-to-date", 5, None, None))
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == ["1202"]
    assert "transponder: the VFR key sets 1202" in capsys.readouterr().out
    assert cli.cmd_config_pull(args(maintenance=True)) == 0
    assert restarts == ["1202"]


# ---- fix-gateway's own loader and adapter ---------------------------------------

def _fixgw():
    try:
        import fixgw
        from fixgw import cfg
        from fixgw.plugins.xplane import xpdr
    except Exception:
        return None
    return Path(fixgw.__file__).parent / "config", cfg, xpdr


@pytest.mark.parametrize("code", ["1202", "0017", "7777"])
def test_fixgws_loader_and_adapter_read_the_code_written(dirs, code):
    found = _fixgw()
    if found is None:
        pytest.skip("fix-gateway with the X-Plane transponder adapter is not importable here")
    shipped, cfg, xpdr = found
    cd, fcd = dirs
    text = (shipped / "connections" / "xplane.yaml").read_text()
    (fcd / "connections" / "xplane.yaml").write_text(
        text.replace("    xpdr:\n        enabled: false", "    xpdr:\n        enabled: true"))
    s = config_pull.install_config(_served(code), cd=cd, fcd=fcd, maintenance=True)
    assert s["xpdr"]["state"] == "installed", s["xpdr"]
    block = cfg.from_yaml(str(fcd / "connections" / "xplane.yaml"))["xplane"]["xpdr"]

    class _Log:
        def error(self, *a):
            raise AssertionError(a)

    class _Me:
        log = _Log()

    assert xpdr.Xpdr._vfr_code(_Me(), block["vfr_code"]) == int(code)
