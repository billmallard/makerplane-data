# SPDX-License-Identifier: Apache-2.0
"""pyefis_data.config_pull -- the on-Pi panel install (single + multi-screen #72).

Exercises the pure-Python install/rollback logic against a fake pyEfis config
dir (no Qt, no Pi). The restart/verify helpers are systemd-bound and tested on
the device, not here.
"""
import argparse
import textwrap
from pathlib import Path

import pytest
import yaml

from pyefis_data import cli, config_pull
from pyefis_data.config import write_config


@pytest.fixture(autouse=True)
def _no_real_fixgw(tmp_path, monkeypatch):
    """Point fix-gateway's config dir at a path that does not exist, so no
    test can touch a developer's real ~/makerplane/fixgw/config."""
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(tmp_path / "no-fixgw"))


def _config_dir(tmp_path, default_screen="PFD_AI_ONLY", custom=None):
    """A minimal pyEfis config dir: a main/ with a defaultScreen and an existing
    preferences.yaml.custom (so the pristine-backup + merge paths are real)."""
    cd = tmp_path / "config"
    (cd / "main").mkdir(parents=True)
    (cd / "screens").mkdir()
    (cd / "buttons").mkdir()
    # Mirrors the real device file: a uniformly-indented mapping with no
    # column-0 key, so yaml.safe_load yields defaultScreen at the top level
    # (that's what _device_default_screen reads).
    (cd / "main" / "default.yaml").write_text(
        f"  nodeID: 1\n  defaultScreen: {default_screen}\n", encoding="utf-8")
    custom = custom if custom is not None else {
        "style": {"basic": True},
        "includes": {"SCREEN_PFD_AI_ONLY": "screens/stock.yaml"},
    }
    (cd / "preferences.yaml.custom").write_text(
        yaml.safe_dump(custom, sort_keys=False), encoding="utf-8")
    # Stock base preferences + screen list, so _stock_screen_tokens reads real
    # data (multi-screen keeps this full list loaded as GL-safe ballast).
    (cd / "preferences.yaml").write_text(
        "includes:\n  SCREENS_CONFIG: screens/default_list.yaml\n", encoding="utf-8")
    (cd / "screens" / "default_list.yaml").write_text(yaml.safe_dump({"include": [
        "SCREEN_DATA_STATUS", "SCREEN_PFD", "SCREEN_PFD_AI_ONLY",
        "SCREEN_RADIO", "SCREEN_EMS", "SCREEN_EMS2"]}, sort_keys=False), encoding="utf-8")
    return cd


def _doc(*screen_names, vfr_on=None):
    """A native editor config with the given screens; vfr_on names a screen that
    carries a virtual_vfr instrument."""
    screens = {}
    for n in screen_names:
        insts = [{"type": "altimeter_tape", "row": 0, "column": 184,
                  "span": {"rows": 110, "columns": 16}}]
        if n == vfr_on:
            insts.insert(0, {"type": "virtual_vfr", "row": 0, "column": 0,
                             "span": {"rows": 110, "columns": 200}})
        screens[n] = {"module": "pyefis.screens.screenbuilder", "title": n,
                      "layout": {"rows": 110, "columns": 200}, "instruments": insts}
    return {"main": {"defaultScreen": screen_names[0]}, "screens": screens}


def _read(cd, rel):
    return yaml.safe_load((cd / rel).read_text("utf-8"))


# --- single screen: proven full-stock-list path -------------------------------

def test_single_screen_keeps_stock_list(tmp_path):
    cd = _config_dir(tmp_path)
    doc = _doc("PANEL", vfr_on="PANEL")
    summary = config_pull.install_config(yaml.safe_dump(doc), cd=cd)

    assert summary["mode"] == "single"
    assert summary["boot_screen"] == "PFD_AI_ONLY"     # device default, not "PANEL"
    assert summary["screens"] == 1

    managed = _read(cd, "screens/managed.yaml")
    assert "PFD_AI_ONLY" in managed                     # keyed by the device default
    inc = _read(cd, "preferences.yaml.custom")["includes"]
    assert inc["SCREEN_PFD_AI_ONLY"] == "screens/managed.yaml"
    assert "SCREENS_CONFIG" not in inc                  # stock screen list kept
    assert not (cd / "screens" / "managed_list.yaml").exists()


def test_non_stock_boot_screen_is_woven_into_the_loaded_list(tmp_path):
    """If the device boots into a NON-stock screen name (a prior managed config or
    bench testing left defaultScreen there), the repurposed SCREEN_<boot> maps a
    file but is never in the loaded SCREENS_CONFIG -- so gui.showScreen KeyErrors
    on the DataStatus continue and the device crash-loops. Weave the boot token
    into the list so the screen loads."""
    cd = _config_dir(tmp_path, default_screen="MAP_CTL_TEST")   # non-stock boot
    summary = config_pull.install_config(yaml.safe_dump(_doc("PANEL")), cd=cd)

    assert summary["boot_screen"] == "MAP_CTL_TEST"
    inc = _read(cd, "preferences.yaml.custom")["includes"]
    assert inc["SCREEN_MAP_CTL_TEST"] == "screens/managed.yaml"
    # a managed_list override must now exist AND include the boot token
    assert inc["SCREENS_CONFIG"] == "screens/managed_list.yaml"
    loaded = _read(cd, "screens/managed_list.yaml")["include"]
    assert "SCREEN_MAP_CTL_TEST" in loaded               # <- would KeyError without this
    assert "SCREEN_PFD_AI_ONLY" in loaded                # stock ballast still kept


def test_single_screen_injects_svs_without_cifp_include(tmp_path):
    """An SVS-enabled virtual_vfr is pulled WITHOUT screens/virtualvfr_db.yaml
    when the device's config dir has no such file (a missing include is a hard
    error in pyEfis), whatever pyEfis it runs (AER-4354, AER-5675)."""
    cd = _config_dir(tmp_path)
    config_pull.install_config(yaml.safe_dump(_doc("PANEL", vfr_on="PANEL")), cd=cd)
    screen = _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]
    vfr = next(i for i in screen["instruments"] if i["type"] == "virtual_vfr")
    assert vfr["options"]["svs"]["enabled"] is True
    assert "screens/virtualvfr_db.yaml" not in (screen.get("include") or [])


def _vfr_screen_with(options):
    return {"instruments": [{"type": "virtual_vfr", "options": options}]}


def test_svs_off_gets_no_cifp_include():
    """On a pyEfis with #457 (VVFR1, the default) a panel that turns SVS off is
    pulled WITHOUT screens/virtualvfr_db.yaml: the legacy CIFP overlay is gone,
    so nothing reads the include's dbpath (AER-5421). Covers both the flat
    editor key and an explicit nested svs block, and the flat key overriding
    the nested one."""
    for opts in ({"svs_enabled": False}, {"svs": {"enabled": False}},
                 {"svs": {"enabled": True}, "svs_enabled": False}):
        out = config_pull._prep_screen(_vfr_screen_with(opts))
        assert "screens/virtualvfr_db.yaml" not in (out.get("include") or []), opts
        assert "include" not in out, opts


def test_svs_off_panel_installs_without_cifp_include(tmp_path):
    """End to end through install_config: an SVS-off virtual_vfr lands in
    screens/managed.yaml with its flat svs_enabled kept and no CIFP include."""
    cd = _config_dir(tmp_path)
    doc = _doc("PANEL", vfr_on="PANEL")
    for inst in doc["screens"]["PANEL"]["instruments"]:
        if inst["type"] == "virtual_vfr":
            inst.setdefault("options", {})["svs_enabled"] = False
    config_pull.install_config(yaml.safe_dump(doc), cd=cd)
    screen = _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]
    vfr = next(i for i in screen["instruments"] if i["type"] == "virtual_vfr")
    assert vfr["options"]["svs_enabled"] is False
    assert "screens/virtualvfr_db.yaml" not in (screen.get("include") or [])


def test_explicit_svs_block_is_kept():
    """setdefault: a panel's own svs block is not replaced by the injected one."""
    own = {"enabled": False, "tile_path": "/elsewhere"}
    out = config_pull._prep_screen(_vfr_screen_with({"svs": own}))
    assert out["instruments"][0]["options"]["svs"] == own


def test_existing_include_is_left_alone_and_not_duplicated():
    """An include a pulled screen already lists stays; pyEfis keeps the file
    as an empty stub, so it still loads."""
    screen = _vfr_screen_with({"svs_enabled": False})
    screen["include"] = ["screens/virtualvfr_db.yaml", "screens/other.yaml"]
    out = config_pull._prep_screen(screen)
    assert out["include"] == ["screens/virtualvfr_db.yaml", "screens/other.yaml"]


# --- the legacy CIFP include follows the device's pyEfis (AER-5675) ----------
#
# makerplane-data 0.5.0 dropped the include for SVS-on panels and 0.6.0 for
# all, each gated on a pyEfis change (#349, #457) that pyEfis qa/master did not
# carry. On a pyEfis before #349 the overlay's first resize raised on a None
# dbpath and PyQt6 aborted the process. config-pull now reads the installed
# pyEfis instead of assuming it. The pyEfis trees below are minimal stand-ins
# carrying only the markers the probe reads -- no pyEfis source is copied.

_DB = "screens/virtualvfr_db.yaml"


def _fake_pyefis(root, vvfr=None):
    """A ``pyefis`` package dir under ``root``: ``vvfr`` None means no
    VirtualVfr.py (#457 on); otherwise its text."""
    ai = root / "pyefis" / "instruments" / "ai"
    ai.mkdir(parents=True)
    for d in (root / "pyefis", root / "pyefis" / "instruments", ai):
        (d / "__init__.py").write_text("", encoding="utf-8")
    if vvfr is not None:
        (ai / "VirtualVfr.py").write_text(vvfr, encoding="utf-8")
    return root / "pyefis"


_PRE_349 = "class VirtualVfr(AI):\n    def resizeEvent(self, event):\n        pass\n"
_WITH_349 = _PRE_349 + "    def _svs_owns_view(self):\n        return True\n"


def test_overlay_mode_classifies_each_pyefis(tmp_path):
    assert config_pull._overlay_mode(_fake_pyefis(tmp_path / "a", _PRE_349)) \
        == config_pull.LEGACY_ALWAYS
    assert config_pull._overlay_mode(_fake_pyefis(tmp_path / "b", _WITH_349)) \
        == config_pull.LEGACY_SVS_SKIP
    assert config_pull._overlay_mode(_fake_pyefis(tmp_path / "c")) \
        == config_pull.LEGACY_NONE
    (tmp_path / "d").mkdir()
    assert config_pull._overlay_mode(tmp_path / "d") is None      # not a pyEfis
    assert config_pull._overlay_mode(None) is None


def test_prep_screen_include_matrix():
    """The include goes exactly where that pyEfis would build the overlay."""
    expect = {
        (config_pull.LEGACY_ALWAYS, True): True,
        (config_pull.LEGACY_ALWAYS, False): True,
        (config_pull.LEGACY_SVS_SKIP, True): False,
        (config_pull.LEGACY_SVS_SKIP, False): True,
        (config_pull.LEGACY_NONE, True): False,
        (config_pull.LEGACY_NONE, False): False,
    }
    for (legacy, svs_on), want in expect.items():
        out = config_pull._prep_screen(
            _vfr_screen_with({"svs_enabled": svs_on}), legacy)
        assert (_DB in (out.get("include") or [])) is want, (legacy, svs_on)


def test_prep_screen_without_virtual_vfr_gets_no_include():
    screen = {"instruments": [{"type": "altimeter_tape"}]}
    out = config_pull._prep_screen(screen, config_pull.LEGACY_ALWAYS)
    assert "include" not in out


_AIRSPACE = "/data/makerplane-data/airspace/current/airspace.sqlite"
_RIVERS = "/data/makerplane-data/rivers/current/rivers.sqlite"
_MAP = {"airspace_db_path": _AIRSPACE, "river_db_path": _RIVERS}


def test_prep_screen_points_moving_maps_at_the_airspace_pack():
    """A configurator-built map gets the path the updater installs the
    airspace kind at (AER-7599), at top level and inside a tab page; a map
    that names its own path keeps it, and other instruments are untouched."""
    own = "/media/usb/airspace.sqlite"
    screen = {"instruments": [
        {"type": "moving_map", "options": {"navaid_db_path": "n.sqlite"}},
        {"type": "moving_map"},
        {"type": "moving_map", "options": {"airspace_db_path": own}},
        {"type": "tab_section", "tabs": [
            {"label": "Map", "instruments": [{"type": "moving_map", "options": {}}]},
            {"label": "Plan", "instruments": [{"type": "flight_plan", "options": {}}]},
        ]},
        {"type": "altimeter_tape", "options": {}},
    ]}
    out = config_pull._prep_screen(screen, data_root=Path("/data/makerplane-data"))
    i = out["instruments"]
    assert i[0]["options"] == {"navaid_db_path": "n.sqlite", **_MAP}
    assert i[1]["options"] == _MAP
    assert i[2]["options"] == {**_MAP, "airspace_db_path": own}
    assert i[3]["tabs"][0]["instruments"][0]["options"] == _MAP
    assert i[3]["tabs"][1]["instruments"][0]["options"] == {}
    assert i[4]["options"] == {}
    assert screen["instruments"][1] == {"type": "moving_map"}       # input not mutated
    assert screen["instruments"][3]["tabs"][0]["instruments"][0]["options"] == {}


def test_prep_screen_points_moving_maps_at_the_rivers_pack():
    """The moving map draws rivers from the rivers pack with no hand edit
    (makerplane-data#16): a map with no river_db_path gets the path the
    updater installs the rivers kind at, a map with its own keeps it, and the
    synthetic vision block gets no river path (SVSRIV1 is separate)."""
    own = "/media/usb/rivers.sqlite"
    screen = {"instruments": [
        {"type": "moving_map", "options": {}},
        {"type": "moving_map", "options": {"river_db_path": own}},
        {"type": "virtual_vfr", "options": {}},
    ]}
    out = config_pull._prep_screen(screen, data_root=Path("/data/makerplane-data"))
    i = out["instruments"]
    assert i[0]["options"]["river_db_path"] == _RIVERS
    assert i[1]["options"]["river_db_path"] == own
    assert "river_db_path" not in i[2]["options"]
    assert "river_db_path" not in i[2]["options"]["svs"]


# --- the injected pack paths follow the updater's data root (#390) ------------

_PACK_PATHS = ("tile_path", "nasr_db_path", "airport_provider_dir", "dof_db_path",
               "water_db_path", "highway_db_path")


def _pulled_paths(tmp_path, monkeypatch, data_yaml: dict) -> dict:
    """Run `pyefis-data config-pull` on a panel with a virtual_vfr and a
    moving_map, with data.yaml as given; return the injected pack paths."""
    cd = _config_dir(tmp_path)
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", **data_yaml})
    doc = _doc("PANEL", vfr_on="PANEL")
    doc["screens"]["PANEL"]["instruments"].append(
        {"type": "moving_map", "row": 0, "column": 0, "span": {"rows": 10, "columns": 10}})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, yaml.safe_dump(doc), '"v5"'))
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=True, wait_online=0)
    assert cli.cmd_config_pull(args) == 0
    insts = _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]["instruments"]
    svs = next(i for i in insts if i["type"] == "virtual_vfr")["options"]["svs"]
    amap = next(i for i in insts if i["type"] == "moving_map")["options"]
    return {**{k: svs[k] for k in _PACK_PATHS},
            "airspace_db_path": amap["airspace_db_path"],
            "river_db_path": amap["river_db_path"]}


def test_config_pull_builds_pack_paths_from_the_configured_root(tmp_path, monkeypatch):
    """A device whose data.yaml sets `root:` gets synthetic-vision and airspace
    paths under that root, where the updater installed the packs, not under a
    fixed /data/makerplane-data that may not exist (makerplane-data#390)."""
    root = tmp_path / "packs"
    got = _pulled_paths(tmp_path, monkeypatch, {"root": str(root)})
    assert got == {
        "tile_path": str(root / "terrain/tiles"),
        "nasr_db_path": str(root / "navdata/current/airports.sqlite"),
        "airport_provider_dir": str(root / "airports"),
        "dof_db_path": str(root / "obstacles/current/obstacles.sqlite"),
        "water_db_path": str(root / "water/current/water.sqlite"),
        "highway_db_path": str(root / "highways/current/highways.sqlite"),
        "airspace_db_path": str(root / "airspace/current/airspace.sqlite"),
        "river_db_path": str(root / "rivers/current/rivers.sqlite"),
    }


def test_config_pull_without_a_root_uses_the_updater_default(tmp_path, monkeypatch):
    """No `root:` in data.yaml: the paths sit under ~/makerplane-data, the
    updater's default root, the same place `pyefis-data update` installs."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    got = _pulled_paths(tmp_path, monkeypatch, {})
    home = tmp_path / "home" / "makerplane-data"
    assert got["tile_path"] == str(home / "terrain/tiles")
    assert got["airspace_db_path"] == str(home / "airspace/current/airspace.sqlite")
    assert all(v.startswith(str(home) + "/") for v in got.values()), got


def _pin_pyefis(monkeypatch, pkg):
    # raising=False so the same test runs (and fails) on a config_pull that has
    # no probe at all -- the pre-fix baseline.
    monkeypatch.setattr(config_pull, "_pyefis_package_dir",
                        lambda scope=None: pkg, raising=False)


def test_pre_349_pyefis_svs_on_panel_gets_the_include(tmp_path, monkeypatch):
    """The AER-5675 crash case: an SVS-on panel on a pyEfis before #349 must be
    pulled WITH the include, or the overlay aborts pyEfis on its first resize."""
    cd = _config_dir(tmp_path)
    (cd / _DB).write_text("dbpath: ~/makerplane/pyefis/CIFP/FAACIFP18\n", encoding="utf-8")
    _pin_pyefis(monkeypatch, _fake_pyefis(tmp_path / "py", _PRE_349))
    summary = config_pull.install_config(
        yaml.safe_dump(_doc("PANEL", vfr_on="PANEL")), cd=cd)
    screen = _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]
    assert _DB in (screen.get("include") or [])
    assert summary["legacy_overlay"] == config_pull.LEGACY_ALWAYS


def test_349_pyefis_includes_only_the_svs_off_screen(tmp_path, monkeypatch):
    """Multi-screen on a pyEfis with #349 but not #457: only the SVS-off
    virtual_vfr screen gets the include; the SVS-on one and a screen with no
    virtual_vfr do not."""
    cd = _config_dir(tmp_path)
    (cd / _DB).write_text("dbpath: x\n", encoding="utf-8")
    _pin_pyefis(monkeypatch, _fake_pyefis(tmp_path / "py", _WITH_349))
    doc = _doc("ON", "OFF", "EMS", vfr_on="ON")
    off = _doc("OFF", vfr_on="OFF")["screens"]["OFF"]
    off["instruments"][0]["options"] = {"svs_enabled": False}
    doc["screens"]["OFF"] = off
    summary = config_pull.install_config(yaml.safe_dump(doc, sort_keys=False), cd=cd)
    names = dict(zip(["ON", "OFF", "EMS"], summary["screen_names"]))

    def inc(name):
        f = f"screens/managed_{names[name]}.yaml"
        return _read(cd, f)[names[name]].get("include") or []
    assert _DB not in inc("ON")
    assert _DB in inc("OFF")
    assert _DB not in inc("EMS")


def test_vvfr1_pyefis_gets_no_include(tmp_path, monkeypatch):
    """pyEfis #457 on (dev today): no include, SVS on or off, even though the
    config dir still carries the empty stub file."""
    cd = _config_dir(tmp_path)
    (cd / _DB).write_text("{}\n", encoding="utf-8")
    _pin_pyefis(monkeypatch, _fake_pyefis(tmp_path / "py"))
    doc = _doc("PANEL", vfr_on="PANEL")
    doc["screens"]["PANEL"]["instruments"][0]["options"] = {"svs_enabled": False}
    config_pull.install_config(yaml.safe_dump(doc), cd=cd)
    screen = _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]
    assert _DB not in (screen.get("include") or [])


def test_unlocatable_pyefis_falls_back_to_the_include(tmp_path, monkeypatch):
    """If the probe can't find pyEfis, add the include: every pyEfis accepts
    it (#457 keeps the file as an empty stub for this), and a pre-#349 one
    needs it."""
    cd = _config_dir(tmp_path)
    (cd / _DB).write_text("{}\n", encoding="utf-8")
    _pin_pyefis(monkeypatch, None)
    assert config_pull.legacy_overlay(cd) == config_pull.LEGACY_ALWAYS


def test_missing_include_file_is_never_written(tmp_path, monkeypatch):
    """No screens/virtualvfr_db.yaml in the config dir: never list it, even for
    a pre-#349 pyEfis -- a missing include is a hard error in pyEfis."""
    cd = _config_dir(tmp_path)
    _pin_pyefis(monkeypatch, _fake_pyefis(tmp_path / "py", _PRE_349))
    assert config_pull.legacy_overlay(cd) == config_pull.LEGACY_NONE


def test_package_dir_asks_the_units_own_interpreter(tmp_path, monkeypatch):
    """_pyefis_package_dir runs ExecStart's interpreter from WorkingDirectory
    and reports where it finds ``pyefis`` (the Pi 5's real ExecStart shape)."""
    import sys
    work = tmp_path / "pyEfis"
    work.mkdir()
    pkg = _fake_pyefis(work, _WITH_349)
    props = {
        "ExecStart": (f"{{ path={sys.executable} ; argv[]={sys.executable} pyEfis.py ;"
                      " ignore_errors=no ; pid=1 ; code=(null) ; status=0/0 }"),
        "WorkingDirectory": str(work),
    }
    monkeypatch.setattr(config_pull, "_systemctl_show", lambda p, s: props.get(p, ""))
    assert config_pull._pyefis_package_dir("user").resolve() == pkg.resolve()


def test_package_dir_falls_back_to_a_source_checkout(tmp_path, monkeypatch):
    work = tmp_path / "pyEfis"
    pkg = _fake_pyefis(work / "src", _PRE_349)
    props = {"ExecStart": "", "WorkingDirectory": str(work)}
    monkeypatch.setattr(config_pull, "_systemctl_show", lambda p, s: props.get(p, ""))
    assert config_pull._pyefis_package_dir("user") == pkg


def test_package_dir_none_when_nothing_answers(tmp_path, monkeypatch):
    monkeypatch.setattr(config_pull, "_systemctl_show", lambda p, s: "")
    assert config_pull._pyefis_package_dir("user") is None


def test_stock_screen_tokens_fallback_matches_shipped_default(tmp_path):
    """_stock_screen_tokens falls back to _STOCK_FALLBACK_TOKENS when the
    device's screens/default_list.yaml can't be read (corrupt install, or a
    fresh device before its first successful pull). Nothing else in this suite
    reaches that except branch, so pin the fallback against the same tokens the
    fixture mirrors from pyEfis's shipped default_list.yaml -- this is the
    coverage gap that let the fallback silently drift out of sync (AER-481)."""
    cd = _config_dir(tmp_path)
    (cd / "screens" / "default_list.yaml").unlink()

    assert config_pull._stock_screen_tokens(cd) == config_pull._STOCK_FALLBACK_TOKENS
    assert config_pull._STOCK_FALLBACK_TOKENS == [
        "SCREEN_DATA_STATUS", "SCREEN_PFD", "SCREEN_PFD_AI_ONLY",
        "SCREEN_RADIO", "SCREEN_EMS", "SCREEN_EMS2",
    ]


# --- multi screen: clean managed list + switch buttons (#72) ------------------

def test_multi_screen_keeps_stock_list(tmp_path):
    cd = _config_dir(tmp_path)
    doc = _doc("PANEL", "ROUND_DIALS", vfr_on="PANEL")
    summary = config_pull.install_config(yaml.safe_dump(doc), cd=cd)

    assert summary["mode"] == "multi"
    assert summary["screens"] == 2
    # default screen takes the device's defaultScreen name; the other keeps its own
    assert summary["screen_names"] == ["PFD_AI_ONLY", "ROUND_DIALS"]

    inc = _read(cd, "preferences.yaml.custom")["includes"]
    # the default editor screen repurposes the device's default slot...
    assert inc["SCREEN_PFD_AI_ONLY"] == "screens/managed_PFD_AI_ONLY.yaml"
    # ...the additional screen is a NEW token appended to the stock list
    assert inc["SCREEN_M_ROUND_DIALS"] == "screens/managed_ROUND_DIALS.yaml"
    assert inc["SCREENS_CONFIG"] == "screens/managed_list.yaml"

    lst = _read(cd, "screens/managed_list.yaml")["include"]
    # every stock screen is preserved (GL ballast + no broken nav), extra appended
    assert lst[:6] == ["SCREEN_DATA_STATUS", "SCREEN_PFD",
                       "SCREEN_PFD_AI_ONLY", "SCREEN_RADIO", "SCREEN_EMS", "SCREEN_EMS2"]
    assert lst[-1] == "SCREEN_M_ROUND_DIALS"
    assert len(lst) >= 6         # never shorter than stock (avoids the GL segfault)


def test_multi_screen_injects_switch_button_on_each(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(
        yaml.safe_dump(_doc("PANEL", "ROUND_DIALS", vfr_on="PANEL")), cd=cd)

    dbkeys = []
    # each screen's button does an explicit "show screen: <next editor screen>"
    for fname, key, btn, target in [
            ("managed_PFD_AI_ONLY.yaml", "PFD_AI_ONLY",
             "buttons/managed-next-PFD_AI_ONLY.yaml", "ROUND_DIALS"),
            ("managed_ROUND_DIALS.yaml", "ROUND_DIALS",
             "buttons/managed-next-ROUND_DIALS.yaml", "PFD_AI_ONLY")]:
        assert (cd / btn).exists()
        screen = _read(cd, f"screens/{fname}")[key]
        buttons = [i for i in screen["instruments"]
                   if i.get("type") == "button"
                   and i.get("options", {}).get("config") == btn]
        assert len(buttons) == 1, f"{fname} should have exactly one switch button"

        cfg = _read(cd, btn)
        actions = [a for c in cfg["conditions"] for a in c.get("actions", [])]
        assert {"show screen": target} in actions, f"{btn} should jump to {target}"
        dbkeys.append(cfg["dbkey"])

    # registered TSBTN range is 1..40; suffixes must be in range and DISTINCT so
    # the two screens' buttons don't share a key
    suffixes = [int(k.replace("TSBTN{id}", "")) for k in dbkeys]
    assert all(1 <= s <= 40 for s in suffixes), suffixes
    assert len(set(suffixes)) == len(suffixes), f"switch-button keys must differ: {dbkeys}"


def test_multi_then_single_clears_managed_list(tmp_path):
    """Re-deploying a 1-screen panel after a multi must drop the managed-list
    override so the stock screen set loads again."""
    cd = _config_dir(tmp_path)
    config_pull.install_config(
        yaml.safe_dump(_doc("PANEL", "ROUND_DIALS", vfr_on="PANEL")), cd=cd)
    config_pull.install_config(yaml.safe_dump(_doc("PANEL", vfr_on="PANEL")), cd=cd)

    inc = _read(cd, "preferences.yaml.custom")["includes"]
    assert "SCREENS_CONFIG" not in inc
    assert not any(k.startswith("SCREEN_M_") for k in inc)
    assert inc["SCREEN_PFD_AI_ONLY"] == "screens/managed.yaml"


# --- rollback -----------------------------------------------------------------

def test_rollback_restores_previous_panel(tmp_path):
    cd = _config_dir(tmp_path)
    # First install a single-screen panel (the "working" one), then a multi.
    config_pull.install_config(yaml.safe_dump(_doc("PANEL", vfr_on="PANEL")), cd=cd)
    good_custom = (cd / "preferences.yaml.custom").read_text("utf-8")
    good_managed = (cd / "screens" / "managed.yaml").read_text("utf-8")

    config_pull.install_config(
        yaml.safe_dump(_doc("PANEL", "ROUND_DIALS", vfr_on="PANEL")), cd=cd)
    # the multi install changed the override away from the single-screen one
    assert (cd / "preferences.yaml.custom").read_text("utf-8") != good_custom

    where = config_pull.rollback(cd=cd)
    assert where == "previous panel"
    assert (cd / "preferences.yaml.custom").read_text("utf-8") == good_custom
    assert (cd / "screens" / "managed.yaml").read_text("utf-8") == good_managed


def test_rollback_without_snapshot_uses_pristine(tmp_path):
    cd = _config_dir(tmp_path)
    pristine = (cd / "preferences.yaml.custom").read_text("utf-8")
    # Simulate the very first install having stamped a pristine backup, then a
    # bad override, with no usable snapshot manifest.
    (cd / "preferences.yaml.custom.prepanel").write_text(pristine, encoding="utf-8")
    (cd / "preferences.yaml.custom").write_text("includes: {bad: x}\n", encoding="utf-8")
    where = config_pull.rollback(cd=cd)
    assert where == "stock config"
    assert (cd / "preferences.yaml.custom").read_text("utf-8") == pristine


def test_rejects_non_native_config(tmp_path):
    cd = _config_dir(tmp_path)
    import pytest
    with pytest.raises(ValueError):
        config_pull.install_config(yaml.safe_dump({"design": {"instruments": []}}), cd=cd)


# --- SERVCODE1: a served config cannot carry code ----------------------------

def _install_then_refuse(tmp_path, bad):
    """Install a good panel, then a bad one: the bad one must raise and leave
    every file the good one wrote byte-for-byte as it was."""
    cd = _config_dir(tmp_path)
    config_pull.install_config(yaml.safe_dump(_doc("PANEL")), cd=cd)
    before = {p: p.read_bytes() for p in cd.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="refused"):
        config_pull.install_config(yaml.safe_dump(bad), cd=cd)
    after = {p: p.read_bytes() for p in cd.rglob("*") if p.is_file()}
    assert after == before
    assert _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]["title"] == "PANEL"


def test_a_screen_naming_a_foreign_module_is_refused(tmp_path):
    bad = _doc("PANEL", "SECOND")
    bad["screens"]["SECOND"]["module"] = "antigravity"
    _install_then_refuse(tmp_path, bad)


def test_a_null_module_is_refused(tmp_path):
    bad = _doc("PANEL")
    bad["screens"]["PANEL"]["module"] = None
    _install_then_refuse(tmp_path, bad)


def test_a_screen_naming_no_module_imports_nothing_and_is_installed(tmp_path):
    cd = _config_dir(tmp_path)
    doc = _doc("PANEL")
    del doc["screens"]["PANEL"]["module"]
    assert config_pull.install_config(yaml.safe_dump(doc), cd=cd)["screens"] == 1


def test_a_button_with_the_evaluate_action_is_refused(tmp_path):
    bad = _doc("PANEL")
    bad["screens"]["PANEL"]["instruments"].append(
        {"type": "button", "row": 0, "column": 0, "options": {"config": {
            "conditions": [{"when": True, "actions": [
                {"Evaluate": "__import__('os').system('true')"}]}]}}})
    _install_then_refuse(tmp_path, bad)


def test_a_binding_with_the_evaluate_action_is_refused(tmp_path):
    bad = _doc("PANEL")
    bad["main"]["keybindings"] = [{"key": "X", "action": " EVALUATE ",
                                   "args": "print(1)"}]
    _install_then_refuse(tmp_path, bad)


def test_evaluate_as_part_of_a_longer_string_is_installed(tmp_path):
    cd = _config_dir(tmp_path)
    doc = _doc("PANEL")
    doc["screens"]["PANEL"]["title"] = "evaluate fuel"
    config_pull.install_config(yaml.safe_dump(doc), cd=cd)
    assert _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]["title"] == "evaluate fuel"


def _described(type_, text):
    import base64
    import hashlib
    raw = text.encode("utf-8")
    return {type_: {"sha256": hashlib.sha256(raw).hexdigest(),
                    "base64": base64.b64encode(raw).decode("ascii")}}


def test_a_screen_including_a_served_description_is_refused(tmp_path):
    # SERVINC1: the screen names no module, but pyEfis merges the include
    # over it, and config-pull writes this description verbatim to
    # instruments/managed_user.gauge.yaml -- so the module and the evaluate
    # action would arrive from the file, out of _code_in_config's sight.
    bad = _doc("PANEL")
    del bad["screens"]["PANEL"]["module"]
    bad["screens"]["PANEL"]["include"] = "../instruments/managed_user.gauge.yaml"
    bad["instrument_descriptions"] = _described("user.gauge", yaml.safe_dump({
        "module": "antigravity",
        "instruments": [{"type": "button", "options": {"config": {"conditions": [
            {"when": True, "actions": [{"Evaluate": "print(1)"}]}]}}}]}))
    _install_then_refuse(tmp_path, bad)


def test_a_list_item_including_a_file_is_refused(tmp_path):
    bad = _doc("PANEL")
    bad["screens"]["PANEL"]["instruments"].append({"include": "other.yaml"})
    _install_then_refuse(tmp_path, bad)


def test_a_non_string_include_is_refused(tmp_path):
    bad = _doc("PANEL")
    bad["screens"]["PANEL"]["include"] = [{"x": 1}]
    _install_then_refuse(tmp_path, bad)


def test_a_preference_token_include_is_installed(tmp_path):
    cd = _config_dir(tmp_path)
    doc = _doc("PANEL")
    doc["screens"]["PANEL"]["include"] = ["HMI_ENCODER_BUTTONS"]
    config_pull.install_config(yaml.safe_dump(doc), cd=cd)
    assert "HMI_ENCODER_BUTTONS" in _read(cd, "screens/managed.yaml")["PFD_AI_ONLY"]["include"]


def test_the_installers_own_vfr_db_include_is_installed(tmp_path):
    cd = _config_dir(tmp_path)
    doc = _doc("PANEL")
    doc["screens"]["PANEL"]["include"] = ["screens/virtualvfr_db.yaml"]
    assert config_pull.install_config(yaml.safe_dump(doc), cd=cd)["screens"] == 1


def test_a_yaml_alias_cycle_is_walked_without_recursing_forever(tmp_path):
    text = yaml.safe_dump(_doc("PANEL")) + "loop: &a [*a]\n"
    cd = _config_dir(tmp_path)
    assert config_pull.install_config(text, cd=cd)["screens"] == 1


# --- config-pull --wait-online network-race handling -------------------------

def _cp_args(wait_online=0):
    import argparse
    return argparse.Namespace(config="/no/such/data.yaml", configurator_url=None,
                              no_restart=True, wait_online=wait_online)


def test_wait_online_retries_until_network_up(monkeypatch):
    """A transient DNS failure is retried until it clears (the boot race)."""
    from pyefis_data import cli, config_pull
    calls = {"n": 0}

    def fake_fetch(cfg):
        calls["n"] += 1
        if calls["n"] < 3:
            return ("error:<urlopen error [Errno -3] Temporary failure "
                    "in name resolution>", None, None)
        return ("up-to-date", 7, None)

    monkeypatch.setattr(config_pull, "fetch_config", fake_fetch)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert cli.cmd_config_pull(_cp_args(wait_online=30)) == 0
    assert calls["n"] == 3            # retried twice, then up-to-date


def test_wait_online_gives_up_clean_when_offline(monkeypatch):
    """Boot path: a parked aircraft with no network gives up gracefully after
    the window (exit 0, current panel kept) -- not a failed unit every boot."""
    from pyefis_data import cli, config_pull
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("error:name resolution", None, None))
    monkeypatch.setattr("time.sleep", lambda _s: None)
    clock = {"t": 0.0}
    monkeypatch.setattr("time.monotonic",
                        lambda: clock.__setitem__("t", clock["t"] + 5.0) or clock["t"])
    assert cli.cmd_config_pull(_cp_args(wait_online=10)) == 0


def test_manual_pull_fails_fast_without_wait(monkeypatch):
    """No --wait-online (manual run): a network error fails immediately."""
    from pyefis_data import cli, config_pull
    calls = {"n": 0}

    def fake_fetch(cfg):
        calls["n"] += 1
        return ("error:name resolution", None, None)

    monkeypatch.setattr(config_pull, "fetch_config", fake_fetch)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert cli.cmd_config_pull(_cp_args(wait_online=0)) == 2
    assert calls["n"] == 1            # one attempt, no retry loop


# --- restart scope detection + no false rollback (#23) -----------------------

def _fake_systemd(scope_with_unit="user", healthy=True, restartable=True):
    """A fake ``subprocess.run`` standing in for systemd. ``scope_with_unit`` is
    the scope ('user'/'system'/None) whose pyefis unit is loaded and (if
    ``restartable``) restartable; ``healthy`` controls whether the running unit
    verifies as up. Records the scope each restart used in ``.restarts``."""
    import subprocess as sp
    log = {"restarts": []}

    def run(argv, **kw):
        is_user = "--user" in argv
        scope = "user" if is_user else "system"
        def done(out=""):
            return sp.CompletedProcess(argv, 0, stdout=out, stderr="")
        if "show" in argv and "LoadState" in argv:
            return done("loaded" if scope == scope_with_unit else "not-found")
        if "restart" in argv:
            log["restarts"].append(scope)
            if scope == scope_with_unit and restartable:
                return done()
            raise sp.CalledProcessError(5, argv)   # no unit / unreachable here
        if "show" in argv and "MainPID" in argv:
            return done("4242" if healthy else "0")
        if "show" in argv and "ActiveState" in argv:
            return done("active" if healthy else "failed")
        if "status" in argv:
            return done("pyefis.service: running clean\nno errors here")
        return done()

    return run, log


def test_detect_prefers_user_then_system(monkeypatch):
    """Scope detection: user unit wins when present; otherwise system; else the
    historical 'user' default when neither scope answers."""
    from pyefis_data import config_pull
    run, _ = _fake_systemd(scope_with_unit="user")
    monkeypatch.setattr(config_pull.subprocess, "run", run)
    assert config_pull._detect_scope() == "user"

    run, _ = _fake_systemd(scope_with_unit="system")
    monkeypatch.setattr(config_pull.subprocess, "run", run)
    assert config_pull._detect_scope() == "system"

    run, _ = _fake_systemd(scope_with_unit=None)   # loaded nowhere
    monkeypatch.setattr(config_pull.subprocess, "run", run)
    assert config_pull._detect_scope() == "user"


def test_system_service_verifies_without_false_crash(monkeypatch):
    """The #23 case: pyEfis is a *system* service. restart_and_verify must detect
    the system scope, restart THAT unit, and report OK -- never a spurious crash
    just because `systemctl --user` has no pyefis unit."""
    from pyefis_data import config_pull
    run, log = _fake_systemd(scope_with_unit="system", healthy=True)
    monkeypatch.setattr(config_pull.subprocess, "run", run)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert config_pull.restart_and_verify(wait_s=0) == config_pull.RESTART_OK
    assert log["restarts"] == ["system"]        # detected + restarted the system unit


def test_explicit_scope_override_is_honoured(monkeypatch):
    """An explicit ``pyefis_unit_scope`` skips detection and restarts that scope."""
    from pyefis_data import config_pull
    run, log = _fake_systemd(scope_with_unit="system", healthy=True)
    monkeypatch.setattr(config_pull.subprocess, "run", run)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert config_pull.restart_and_verify(wait_s=0, scope="system") == config_pull.RESTART_OK
    assert log["restarts"] == ["system"]


def test_unreachable_service_is_restart_failed_not_crashed(monkeypatch):
    """A restart command that cannot run in ANY scope is RESTART_FAILED (broken
    mechanism), never RESTART_CRASHED (broken panel) -- so the caller won't roll
    back a good panel."""
    from pyefis_data import config_pull
    run, _ = _fake_systemd(scope_with_unit=None, restartable=False)
    monkeypatch.setattr(config_pull.subprocess, "run", run)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert config_pull.restart_and_verify(wait_s=0) == config_pull.RESTART_FAILED


def test_crashed_panel_still_reports_crashed(monkeypatch):
    """A restart that runs but leaves pyEfis down (PID 0 / inactive) is still
    RESTART_CRASHED so the crash-rollback path is preserved."""
    from pyefis_data import config_pull
    run, _ = _fake_systemd(scope_with_unit="user", healthy=False)
    monkeypatch.setattr(config_pull.subprocess, "run", run)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert config_pull.restart_and_verify(wait_s=0) == config_pull.RESTART_CRASHED


def test_traceback_in_log_reports_crashed(monkeypatch):
    """A stable, active PID whose log carries a Traceback is a screen-build
    exception, still RESTART_CRASHED (the lingering-FIX-thread false 'up')."""
    from pyefis_data import config_pull
    import subprocess as sp

    def run(argv, **kw):
        def done(out=""):
            return sp.CompletedProcess(argv, 0, stdout=out, stderr="")
        if "show" in argv and "LoadState" in argv:
            return done("loaded" if "--user" in argv else "not-found")
        if "restart" in argv:
            return done()
        if "show" in argv and "MainPID" in argv:
            return done("999")
        if "show" in argv and "ActiveState" in argv:
            return done("active")
        if "status" in argv:
            return done("python[999]: Traceback (most recent call last):\n"
                        "python[999]:   KeyError: Screen FOO Not Found")
        return done()

    monkeypatch.setattr(config_pull.subprocess, "run", run)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert config_pull.restart_and_verify(wait_s=0) == config_pull.RESTART_CRASHED


def test_cli_restart_failed_keeps_panel_and_does_not_roll_back(tmp_path, monkeypatch):
    """End-to-end #23 regression: install succeeds, the restart MECHANISM fails
    (unreachable service). The good panel must be KEPT (no rollback), exit 1 with
    a 'restart it manually' message -- not the old false 'crashed; rolled back'."""
    import argparse
    from pyefis_data import cli, config_pull

    cd = _config_dir(tmp_path)
    doc_text = yaml.safe_dump(_doc("PFD_AI_ONLY"))
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, doc_text))
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: config_pull.RESTART_FAILED)
    rolled = {"called": False}
    monkeypatch.setattr(config_pull, "rollback",
                        lambda *a, **k: rolled.__setitem__("called", True) or "x")

    args = argparse.Namespace(config=str(tmp_path / "data.yaml"),
                              configurator_url=None, no_restart=False, wait_online=0)
    rc = cli.cmd_config_pull(args)
    assert rc == 1
    assert rolled["called"] is False                        # a good panel is kept
    assert (cd / "screens" / "managed.yaml").exists()       # the install stuck


# --- aircraft preferences: units (#108, AER-3917) ----------------------------

# Exactly what GET /device/config appends for a profile with baro_unit hPa
# (configurator/src/device_prefs.ts serveDeviceConfig).
_SERVED_HPA = (
    "# Aircraft preferences from the configurator's aircraft profile (not part\n"
    "# of the panel design); pyefis-data config-pull merges these into\n"
    "# preferences.yaml.custom.\n"
    "preferences:\n  units:\n    Pressure: hPa\n")


def _served(*screens, prefs=_SERVED_HPA):
    return yaml.safe_dump(_doc(*screens), sort_keys=False) + (prefs or "")


def test_served_units_merge_into_custom_and_leave_the_rest(tmp_path):
    cd = _config_dir(tmp_path, custom={
        "style": {"basic": True},
        "includes": {"SCREEN_PFD_AI_ONLY": "screens/stock.yaml"},
        "units": {"Temperature": "°C"},          # set by hand; must survive
    })
    summary = config_pull.install_config(_served("PFD_AI_ONLY"), cd=cd)
    custom = _read(cd, "preferences.yaml.custom")
    assert custom["units"] == {"Temperature": "°C", "Pressure": "hPa"}
    assert custom["style"] == {"basic": True}
    assert custom["includes"]["SCREEN_PFD_AI_ONLY"] == "screens/managed.yaml"
    assert summary["units"] == {"Pressure": "hPa"}
    assert _read(cd, ".panel_prefs.yaml") == {"units": ["Pressure"]}


def test_served_units_multi_screen_path(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(_served("PFD", "EMS"), cd=cd)
    assert summary["mode"] == "multi"
    assert _read(cd, "preferences.yaml.custom")["units"] == {"Pressure": "hPa"}


def test_unit_change_and_profile_unset_remove_only_what_we_wrote(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY"), cd=cd)
    config_pull.install_config(_served("PFD_AI_ONLY",
        prefs="preferences:\n  units:\n    Pressure: inHg\n"), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["units"] == {"Pressure": "inHg"}
    # Profile no longer sets a unit -> the block is absent -> our key goes,
    # and an empty units: is not left behind.
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    custom = _read(cd, "preferences.yaml.custom")
    assert "units" not in custom
    assert custom["style"] == {"basic": True}
    assert _read(cd, ".panel_prefs.yaml") == {"units": []}


def test_absent_block_never_touches_a_hand_set_unit(tmp_path):
    cd = _config_dir(tmp_path, custom={"units": {"Pressure": "hPa"}})
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["units"] == {"Pressure": "hPa"}
    assert not (cd / ".panel_prefs.yaml").exists()


def test_malformed_block_changes_nothing(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY"), cd=cd)     # managed hPa
    for bad in ("preferences: hPa\n",
                "preferences:\n  units: hPa\n",
                "preferences:\n  units:\n    Pressure: 1013\n",
                "preferences:\n  units:\n    Pressure: ''\n",
                "preferences:\n  units:\n    - Pressure\n"):
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=bad), cd=cd)
        assert _read(cd, "preferences.yaml.custom")["units"] == {"Pressure": "hPa"}, bad
        assert _read(cd, ".panel_prefs.yaml") == {"units": ["Pressure"]}, bad
        assert summary["units"] == {}


def test_rollback_restores_previous_units_and_drops_a_new_record(tmp_path):
    cd = _config_dir(tmp_path, custom={"units": {"Pressure": "inHg"}})
    before = (cd / "preferences.yaml.custom").read_text("utf-8")
    config_pull.install_config(_served("PFD_AI_ONLY"), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["units"] == {"Pressure": "hPa"}
    assert config_pull.rollback(cd=cd) == "previous panel"
    assert (cd / "preferences.yaml.custom").read_text("utf-8") == before
    assert not (cd / ".panel_prefs.yaml").exists()


# NRSTRWY1 (billmallard/pyEfis#778): the profile's minimum runway rides in the
# same preferences block as nearest.min_runway_ft, with the same bookkeeping.

_SERVED_RWY = "preferences:\n  units:\n    Pressure: hPa\n  nearest:\n    min_runway_ft: 2500\n"


def test_served_min_runway_merges_into_custom_and_leaves_the_rest(tmp_path):
    cd = _config_dir(tmp_path, custom={"style": {"basic": True},
                                       "nearest": {"radius_nm": 50}})   # by hand
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    custom = _read(cd, "preferences.yaml.custom")
    assert custom["nearest"] == {"radius_nm": 50, "min_runway_ft": 2500}
    assert custom["units"] == {"Pressure": "hPa"}
    assert custom["style"] == {"basic": True}
    assert summary["nearest"] == {"min_runway_ft": 2500}
    assert _read(cd, ".panel_prefs.yaml") == {"units": ["Pressure"], "nearest": ["min_runway_ft"]}


def test_served_min_runway_alone_multi_screen_path(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(_served("PFD", "EMS",
        prefs="preferences:\n  nearest:\n    min_runway_ft: 1800\n"), cd=cd)
    assert summary["mode"] == "multi"
    custom = _read(cd, "preferences.yaml.custom")
    assert custom["nearest"] == {"min_runway_ft": 1800}
    assert "units" not in custom
    assert summary["units"] == {}


def test_min_runway_change_and_unset_remove_only_what_we_wrote(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    config_pull.install_config(_served("PFD_AI_ONLY",
        prefs=_SERVED_RWY.replace("2500", "3000")), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["nearest"] == {"min_runway_ft": 3000}
    # The profile stops setting it: our key goes, no empty nearest: is left,
    # and the units beside it stay.
    config_pull.install_config(_served("PFD_AI_ONLY"), cd=cd)
    custom = _read(cd, "preferences.yaml.custom")
    assert "nearest" not in custom
    assert custom["units"] == {"Pressure": "hPa"}
    assert _read(cd, ".panel_prefs.yaml") == {"units": ["Pressure"], "nearest": []}


def test_unset_min_runway_keeps_the_rest_of_a_hand_made_nearest(tmp_path):
    cd = _config_dir(tmp_path, custom={"nearest": {"radius_nm": 50}})
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["nearest"] == {"radius_nm": 50}


def test_absent_block_never_touches_a_hand_set_min_runway(tmp_path):
    cd = _config_dir(tmp_path, custom={"nearest": {"min_runway_ft": 2200}})
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    config_pull.install_config(_served("PFD_AI_ONLY"), cd=cd)     # units only
    assert _read(cd, "preferences.yaml.custom")["nearest"] == {"min_runway_ft": 2200}
    assert "nearest" not in _read(cd, ".panel_prefs.yaml")


def test_malformed_nearest_changes_nothing_and_units_still_apply(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    for bad in ("  nearest: 2500\n",
                "  nearest:\n    min_runway_ft: 0\n",
                "  nearest:\n    min_runway_ft: -2500\n",
                "  nearest:\n    min_runway_ft: '2500'\n",
                "  nearest:\n    min_runway_ft: true\n",
                "  nearest:\n    min_runway_ft: .inf\n",
                "  nearest:\n    min_runway_ft: .nan\n",
                "  nearest:\n    min_runway_ft: 2500\n    radius_nm: 9\n",
                "  nearest:\n  - 2500\n"):
        prefs = "preferences:\n  units:\n    Pressure: inHg\n" + bad
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=prefs), cd=cd)
        custom = _read(cd, "preferences.yaml.custom")
        assert custom["nearest"] == {"min_runway_ft": 2500}, bad
        assert custom["units"] == {"Pressure": "inHg"}, bad
        assert _read(cd, ".panel_prefs.yaml")["nearest"] == ["min_runway_ft"], bad
        assert summary["nearest"] == {}, bad


def test_malformed_block_keeps_a_managed_min_runway(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    for bad in ("preferences: 2500\n", "preferences:\n- nearest\n"):
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=bad), cd=cd)
        custom = _read(cd, "preferences.yaml.custom")
        assert custom["nearest"] == {"min_runway_ft": 2500}, bad
        assert custom["units"] == {"Pressure": "hPa"}, bad
        assert summary["units"] == {} and summary["nearest"] == {}, bad


def test_rollback_restores_previous_min_runway(tmp_path):
    cd = _config_dir(tmp_path, custom={"nearest": {"min_runway_ft": 2000}})
    before = (cd / "preferences.yaml.custom").read_text("utf-8")
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["nearest"] == {"min_runway_ft": 2500}
    assert config_pull.rollback(cd=cd) == "previous panel"
    assert (cd / "preferences.yaml.custom").read_text("utf-8") == before
    assert not (cd / ".panel_prefs.yaml").exists()


# NRSTHELI1 (billmallard/pyEfis#849): the profile's aircraft category rides in
# the same preferences block as aircraft.category, with the same bookkeeping.

_SERVED_CAT = ("preferences:\n  units:\n    Pressure: hPa\n  nearest:\n    min_runway_ft: 2500\n"
               "  aircraft:\n    category: fixed_wing\n")


def test_served_category_merges_into_custom_and_leaves_the_rest(tmp_path):
    cd = _config_dir(tmp_path, custom={"style": {"basic": True},
                                       "aircraft": {"name": "N825V"}})   # by hand
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_CAT), cd=cd)
    custom = _read(cd, "preferences.yaml.custom")
    assert custom["aircraft"] == {"name": "N825V", "category": "fixed_wing"}
    assert custom["nearest"] == {"min_runway_ft": 2500}
    assert custom["units"] == {"Pressure": "hPa"}
    assert custom["style"] == {"basic": True}
    assert summary["aircraft"] == {"category": "fixed_wing"}
    assert summary["nearest"] == {"min_runway_ft": 2500}
    assert _read(cd, ".panel_prefs.yaml") == {"units": ["Pressure"], "nearest": ["min_runway_ft"],
                                              "aircraft": ["category"]}


def test_served_category_alone_multi_screen_path(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(_served("PFD", "EMS",
        prefs="preferences:\n  aircraft:\n    category: rotorcraft\n"), cd=cd)
    assert summary["mode"] == "multi"
    custom = _read(cd, "preferences.yaml.custom")
    assert custom["aircraft"] == {"category": "rotorcraft"}
    assert "units" not in custom and "nearest" not in custom
    assert summary["units"] == {} and summary["nearest"] == {}


def test_category_change_and_unset_remove_only_what_we_wrote(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_CAT), cd=cd)
    config_pull.install_config(_served("PFD_AI_ONLY",
        prefs=_SERVED_CAT.replace("fixed_wing", "rotorcraft")), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["aircraft"] == {"category": "rotorcraft"}
    # The profile stops setting it: our key goes, no empty aircraft: is left,
    # and the nearest beside it stays.
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    custom = _read(cd, "preferences.yaml.custom")
    assert "aircraft" not in custom
    assert custom["nearest"] == {"min_runway_ft": 2500}
    assert _read(cd, ".panel_prefs.yaml")["aircraft"] == []


def test_absent_block_never_touches_a_hand_set_category(tmp_path):
    cd = _config_dir(tmp_path, custom={"aircraft": {"category": "rotorcraft"}})
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_RWY), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["aircraft"] == {"category": "rotorcraft"}
    assert "aircraft" not in _read(cd, ".panel_prefs.yaml")


def test_malformed_aircraft_changes_nothing_and_the_rest_still_applies(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_CAT), cd=cd)
    for bad in ("  aircraft: fixed_wing\n",
                "  aircraft:\n    category: glider\n",
                "  aircraft:\n    category: FIXED_WING\n",
                "  aircraft:\n    category: 1\n",
                "  aircraft:\n    category:\n",
                "  aircraft:\n    category: fixed_wing\n    engines: 1\n",
                "  aircraft:\n  - fixed_wing\n"):
        prefs = "preferences:\n  nearest:\n    min_runway_ft: 3000\n" + bad
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=prefs), cd=cd)
        custom = _read(cd, "preferences.yaml.custom")
        assert custom["aircraft"] == {"category": "fixed_wing"}, bad
        assert custom["nearest"] == {"min_runway_ft": 3000}, bad
        assert _read(cd, ".panel_prefs.yaml")["aircraft"] == ["category"], bad
        assert summary["aircraft"] == {}, bad


def test_malformed_block_keeps_a_managed_category(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_CAT), cd=cd)
    for bad in ("preferences: fixed_wing\n", "preferences:\n- aircraft\n"):
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=bad), cd=cd)
        assert _read(cd, "preferences.yaml.custom")["aircraft"] == {"category": "fixed_wing"}, bad
        assert summary["aircraft"] == {}, bad


def test_rollback_restores_previous_category(tmp_path):
    cd = _config_dir(tmp_path, custom={"aircraft": {"category": "rotorcraft"}})
    before = (cd / "preferences.yaml.custom").read_text("utf-8")
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_CAT), cd=cd)
    assert _read(cd, "preferences.yaml.custom")["aircraft"] == {"category": "fixed_wing"}
    assert config_pull.rollback(cd=cd) == "previous panel"
    assert (cd / "preferences.yaml.custom").read_text("utf-8") == before
    assert not (cd / ".panel_prefs.yaml").exists()


class _FakeResp:
    def __init__(self, body, headers):
        self._body, self.headers = body, headers

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_fetch_sends_stored_etag_and_returns_the_new_one(monkeypatch):
    from dataclasses import replace
    from pyefis_data.config import Config
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["inm"] = req.get_header("If-none-match")
        return _FakeResp(b"main: {}\n", {"X-Config-Version": "7",
                                        "ETag": '"v7-pabcdef012345"'})

    monkeypatch.setattr(config_pull.urllib.request, "urlopen", fake_urlopen)
    cfg = replace(Config(), device_token="t", config_version=7,
                  config_etag='"v7-p000000000000"')
    assert config_pull.fetch_config(cfg) == (
        "updated", 7, "main: {}\n", '"v7-pabcdef012345"')
    assert seen["inm"] == '"v7-p000000000000"'
    # A device installed before ETags were stored still sends "v<n>".
    config_pull.fetch_config(replace(cfg, config_etag=None))
    assert seen["inm"] == '"v7"'


def test_cli_stores_etag_and_rollback_restores_the_old_one(tmp_path, monkeypatch):
    import argparse
    from pyefis_data import cli
    from pyefis_data.config import Config, write_config
    cd = _config_dir(tmp_path)
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4, "config_etag": '"v4"'})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 5, _served("PFD_AI_ONLY"), '"v5-pabc"'))
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=True, wait_online=0)
    assert cli.cmd_config_pull(args) == 0
    cfg = Config.load(data)
    assert (cfg.config_version, cfg.config_etag) == (5, '"v5-pabc"')

    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: config_pull.RESTART_CRASHED)
    monkeypatch.setattr(config_pull, "restart_pyefis", lambda **kw: True)
    monkeypatch.setattr(config_pull, "fetch_config",
                        lambda cfg: ("updated", 6, _served("PFD_AI_ONLY"), '"v6-pdef"'))
    args.no_restart = False
    assert cli.cmd_config_pull(args) == 1
    cfg = Config.load(data)
    assert (cfg.config_version, cfg.config_etag) == (5, '"v5-pabc"')


# --- display roles: nodeID + AuralEnabled (DSP1, AER-6686) -----------------

def _served_roles(*screens, **roles):
    doc = _doc(*screens)
    doc["main"].update(roles)
    return yaml.safe_dump(doc, sort_keys=False)


def test_served_roles_overlay_the_devices_own_main(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(
        _served_roles("PFD_AI_ONLY", nodeID=2, AuralEnabled=False), cd=cd)
    assert summary["main"] == {"nodeID": 2, "AuralEnabled": False}
    custom = _read(cd, "preferences.yaml.custom")
    assert custom["includes"]["MAIN_CONFIG"] == "main/managed.yaml"
    assert custom["style"] == {"basic": True}
    managed = _read(cd, "main/managed.yaml")
    assert managed == {"include": "main/default.yaml", "nodeID": 2, "AuralEnabled": False}
    # pyEfis's loader lets a later key win: the include must come first.
    assert list(managed) == ["include", "nodeID", "AuralEnabled"]
    # The device's own main file is never edited.
    assert _read(cd, "main/default.yaml") == {"nodeID": 1, "defaultScreen": "PFD_AI_ONLY"}


def test_served_roles_multi_screen_path(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(
        _served_roles("PFD", "EMS", nodeID=3, AuralEnabled=True), cd=cd)
    assert summary["mode"] == "multi"
    assert _read(cd, "preferences.yaml.custom")["includes"]["MAIN_CONFIG"] == "main/managed.yaml"
    assert _read(cd, "main/managed.yaml")["nodeID"] == 3


def test_overlay_includes_the_base_main_config_not_the_override(tmp_path):
    cd = _config_dir(tmp_path)
    (cd / "preferences.yaml").write_text(
        "includes:\n  SCREENS_CONFIG: screens/default_list.yaml\n"
        "  MAIN_CONFIG: main/cockpit.yaml\n", encoding="utf-8")
    config_pull.install_config(_served_roles("PFD_AI_ONLY", nodeID=2), cd=cd)
    config_pull.install_config(_served_roles("PFD_AI_ONLY", nodeID=2), cd=cd)  # no self-include
    assert _read(cd, "main/managed.yaml")["include"] == "main/cockpit.yaml"


def test_one_device_project_removes_only_our_override(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served_roles("PFD_AI_ONLY", nodeID=2, AuralEnabled=False), cd=cd)
    summary = config_pull.install_config(_served_roles("PFD_AI_ONLY"), cd=cd)
    assert summary["main"] == {}
    assert "MAIN_CONFIG" not in _read(cd, "preferences.yaml.custom")["includes"]
    # A MAIN_CONFIG the user set by hand is not ours to remove.
    cd2 = _config_dir(tmp_path / "b", custom={"includes": {"MAIN_CONFIG": "main/mine.yaml"}})
    config_pull.install_config(_served_roles("PFD_AI_ONLY"), cd=cd2)
    assert _read(cd2, "preferences.yaml.custom")["includes"]["MAIN_CONFIG"] == "main/mine.yaml"


def test_malformed_roles_are_left_to_the_device(tmp_path):
    cd = _config_dir(tmp_path)
    for bad in ({"nodeID": "2"}, {"nodeID": 0}, {"nodeID": True},
                {"AuralEnabled": "no"}, {"AuralEnabled": 0}):
        summary = config_pull.install_config(_served_roles("PFD_AI_ONLY", **bad), cd=cd)
        assert summary["main"] == {}, bad
        assert "MAIN_CONFIG" not in _read(cd, "preferences.yaml.custom")["includes"], bad
    summary = config_pull.install_config(
        _served_roles("PFD_AI_ONLY", nodeID=2, AuralEnabled="no"), cd=cd)
    assert summary["main"] == {"nodeID": 2}


def test_rollback_restores_the_previous_roles(tmp_path):
    cd = _config_dir(tmp_path)
    config_pull.install_config(_served_roles("PFD_AI_ONLY", nodeID=2, AuralEnabled=False), cd=cd)
    config_pull.install_config(_served_roles("PFD_AI_ONLY", nodeID=3, AuralEnabled=True), cd=cd)
    assert config_pull.rollback(cd) == "previous panel"
    assert _read(cd, "main/managed.yaml")["nodeID"] == 2
    assert _read(cd, "main/managed.yaml")["AuralEnabled"] is False
    # A first install's overlay rolls back to no override at all.
    cd2 = _config_dir(tmp_path / "b")
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd2)
    config_pull.install_config(_served_roles("PFD_AI_ONLY", nodeID=2), cd=cd2)
    config_pull.rollback(cd2)
    assert "MAIN_CONFIG" not in _read(cd2, "preferences.yaml.custom")["includes"]


# --- fix-gateway ownship address (P3f, AER-5458) ------------------------------

# Exactly what GET /device/config appends for a profile with registration
# N825V (configurator/src/device_prefs.ts serveDeviceConfig).
_SERVED_N825V = (
    "# fix-gateway settings from the aircraft profile; pyefis-data config-pull\n"
    "# writes them into fix-gateway's preferences.yaml.custom.\n"
    "fixgw:\n"
    '  ownship_address: "AB4549"\n')

# The bench Pi's fix-gateway override, comments and all: they must survive.
_FIXGW_CUSTOM = (
    "# Make changes to includes and enabled in this file.\n"
    "# see preferences.yaml for a list of options\n"
    "\n"
    "includes:\n"
    "  STRATUX_CONFIG: connections/stratux.yaml\n"
    "\n"
    "# This section is used to turn things on or off\n"
    "enabled:\n"
    "  GARMIN_GNX375: false  # hardware bench: on only when a GNX is under test\n"
    "  STRATUX: true\n")


def _fixgw_dir(tmp_path, text=_FIXGW_CUSTOM):
    fcd = tmp_path / "fixgw"
    fcd.mkdir()
    if text is not None:
        (fcd / "preferences.yaml.custom").write_text(text, encoding="utf-8")
    return fcd


def _fixgw_text(fcd):
    return (fcd / "preferences.yaml.custom").read_text("utf-8")


def _merged(fcd):
    """What fix-gateway's server sees: preferences.yaml.custom loaded."""
    return yaml.safe_load(_fixgw_text(fcd))


def test_ownship_written_as_one_line_and_the_rest_kept_byte_for_byte(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    summary = config_pull.install_config(
        _served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    text = _fixgw_text(fcd)
    assert text.startswith(_FIXGW_CUSTOM)
    assert text[len(_FIXGW_CUSTOM):].count("\n") == 2      # marker + the key
    assert 'ownship_address: "AB4549"\n' in text
    merged = _merged(fcd)
    assert merged["ownship_address"] == "AB4549"
    assert merged["enabled"] == {"GARMIN_GNX375": False, "STRATUX": True}
    assert summary["fixgw"] == {"ownship_address": "AB4549", "changed": True}
    assert _read(cd, ".panel_prefs.yaml") == {"fixgw_ownship_address": "AB4549"}
    # The pyEfis override gets no such key.
    assert "ownship_address" not in _read(cd, "preferences.yaml.custom")


def test_ownship_repull_is_a_no_op_and_a_change_replaces_the_line(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    served = _served("PFD_AI_ONLY", prefs=_SERVED_N825V)
    config_pull.install_config(served, cd=cd, fcd=fcd)
    first = _fixgw_text(fcd)
    assert config_pull.install_config(served, cd=cd, fcd=fcd)["fixgw"]["changed"] is False
    assert _fixgw_text(fcd) == first
    other = _SERVED_N825V.replace("AB4549", "C0FFEE")
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=other), cd=cd, fcd=fcd)
    assert summary["fixgw"] == {"ownship_address": "C0FFEE", "changed": True}
    assert _fixgw_text(fcd).count("ownship_address:") == 2   # marker comment + key
    assert _merged(fcd)["ownship_address"] == "C0FFEE"


def test_blank_address_removes_only_our_line(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd, fcd=fcd)
    assert _fixgw_text(fcd) == _FIXGW_CUSTOM                 # back byte-for-byte
    assert summary["fixgw"] == {"ownship_address": None, "changed": True}
    assert "fixgw_ownship_address" not in _read(cd, ".panel_prefs.yaml")


def test_blank_address_leaves_a_hand_edited_value(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    p = fcd / "preferences.yaml.custom"
    p.write_text(_fixgw_text(fcd).replace("AB4549", "A00001"), encoding="utf-8")
    hand = _fixgw_text(fcd)
    summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=None), cd=cd, fcd=fcd)
    assert _fixgw_text(fcd) == hand
    assert summary["fixgw"]["changed"] is False
    assert "fixgw_ownship_address" not in _read(cd, ".panel_prefs.yaml")


def test_no_block_and_no_record_never_reads_fixgw(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path, text="{not: [valid\n")
    summary = config_pull.install_config(_served("PFD_AI_ONLY"), cd=cd, fcd=fcd)
    assert summary["fixgw"] == {"ownship_address": None, "changed": False}
    assert _read(cd, ".panel_prefs.yaml") == {"units": ["Pressure"]}


def test_malformed_fixgw_block_changes_nothing(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    good = _fixgw_text(fcd)
    for bad in ("fixgw: AB4549\n",
                "fixgw:\n  ownship_address: 123456\n",          # unquoted -> int
                'fixgw:\n  ownship_address: "AB454"\n',
                'fixgw:\n  ownship_address: "000000"\n',
                'fixgw:\n  ownship_address: "GHIJKL"\n'):
        summary = config_pull.install_config(_served("PFD_AI_ONLY", prefs=bad), cd=cd, fcd=fcd)
        assert _fixgw_text(fcd) == good, bad
        assert summary["fixgw"]["changed"] is False, bad
        assert summary["fixgw"]["skipped"] == "malformed fixgw block", bad
        assert _read(cd, ".panel_prefs.yaml")["fixgw_ownship_address"] == "AB4549", bad


def test_no_fixgw_install_is_skipped_and_not_recorded(tmp_path):
    cd = _config_dir(tmp_path)
    summary = config_pull.install_config(
        _served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=tmp_path / "absent")
    assert summary["fixgw"]["skipped"] == "no fix-gateway config dir"
    assert not (tmp_path / "absent").exists()
    assert not (cd / ".panel_prefs.yaml").exists()


def test_unreadable_fixgw_custom_is_left_alone(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path, text="- a list\n- not a map\n")
    summary = config_pull.install_config(
        _served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    assert _fixgw_text(fcd) == "- a list\n- not a map\n"
    assert "not a readable YAML mapping" in summary["fixgw"]["skipped"]


def test_missing_fixgw_custom_is_created(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path, text=None)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    assert _merged(fcd) == {"ownship_address": "AB4549"}


def test_units_and_ownship_share_the_record(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    config_pull.install_config(
        _served("PFD_AI_ONLY", prefs=_SERVED_HPA + _SERVED_N825V), cd=cd, fcd=fcd)
    assert _read(cd, ".panel_prefs.yaml") == {
        "units": ["Pressure"], "fixgw_ownship_address": "AB4549"}
    assert _read(cd, "preferences.yaml.custom")["units"] == {"Pressure": "hPa"}
    # Dropping the unit keeps the address, and the other way round.
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    assert _read(cd, ".panel_prefs.yaml") == {"units": [], "fixgw_ownship_address": "AB4549"}
    assert _merged(fcd)["ownship_address"] == "AB4549"


def test_rollback_fixgw_restores_the_previous_file(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    assert config_pull.rollback(cd=cd) == "previous panel"
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert _fixgw_text(fcd) == _FIXGW_CUSTOM
    assert not (cd / ".panel_prefs.yaml").exists()           # record of the failed install
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is False   # nothing left to undo


def test_rollback_fixgw_removes_a_file_the_failed_install_created(tmp_path):
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path, text=None)
    config_pull.install_config(_served("PFD_AI_ONLY", prefs=_SERVED_N825V), cd=cd, fcd=fcd)
    assert (fcd / "preferences.yaml.custom").exists()
    assert config_pull.rollback_fixgw(cd=cd, fcd=fcd) is True
    assert not (fcd / "preferences.yaml.custom").exists()


def test_cli_restarts_fixgw_on_change_and_rolls_it_back_on_a_crash(tmp_path, monkeypatch):
    import argparse
    from pyefis_data import cli
    from pyefis_data.config import write_config
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(fcd))
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: (
        "updated", 5, _served("PFD_AI_ONLY", prefs=_SERVED_N825V), '"v5-p1"'))
    calls = []
    monkeypatch.setattr(config_pull, "restart_fixgw",
                        lambda: calls.append(_merged(fcd).get("ownship_address")) or True)
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify",
                        lambda: calls.append(_merged(fcd).get("ownship_address"))
                        or config_pull.RESTART_OK)
    monkeypatch.setattr(config_pull, "restart_pyefis", lambda **kw: True)
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: config_pull.RESTART_OK)
    # The boot pull (no --maintenance) writes the address but never restarts
    # fix-gateway (ACINI1: fix-gateway restarts in maintenance mode only).
    boot = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=False, wait_online=0, maintenance=False)
    assert cli.cmd_config_pull(boot) == 0
    assert calls == []
    assert _merged(fcd)["ownship_address"] == "AB4549"
    (cd / ".panel_prefs.yaml").unlink()                  # start the rest over
    (fcd / "preferences.yaml.custom").write_text(_FIXGW_CUSTOM, encoding="utf-8")
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=False, wait_online=0, maintenance=True)
    assert cli.cmd_config_pull(args) == 0
    assert calls == ["AB4549"]                       # restarted with the new key
    # Same address again (a panel-only change): no fix-gateway restart.
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: (
        "updated", 6, _served("PFD_AI_ONLY", prefs=_SERVED_N825V), '"v6-p1"'))
    assert cli.cmd_config_pull(args) == 0
    assert calls == ["AB4549"]
    # Blank address, and the new panel crashes pyEfis: the removal is undone.
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: (
        "updated", 7, _served("PFD_AI_ONLY", prefs=None), '"v7"'))
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: config_pull.RESTART_CRASHED)
    assert cli.cmd_config_pull(args) == 1
    assert calls == ["AB4549", None, "AB4549"]      # removed, then rolled back
    assert _merged(fcd)["ownship_address"] == "AB4549"
    assert _read(cd, ".panel_prefs.yaml")["fixgw_ownship_address"] == "AB4549"


def _ordered_pull(tmp_path, monkeypatch, fixgw_outcomes):
    """A maintenance pull that changes the ownship address, recording the
    order of the restarts it makes (PULLORD1)."""
    import argparse
    from pyefis_data import cli
    from pyefis_data.config import write_config
    cd, fcd = _config_dir(tmp_path), _fixgw_dir(tmp_path)
    monkeypatch.setenv("FIXGW_CONFIG_DIR", str(fcd))
    data = tmp_path / "data.yaml"
    write_config(data, {"device_token": "t", "config_version": 4})
    monkeypatch.setattr(config_pull, "config_dir", lambda: cd)
    monkeypatch.setattr(config_pull, "fetch_config", lambda cfg: (
        "updated", 5, _served("PFD_AI_ONLY", prefs=_SERVED_N825V), '"v5-p1"'))
    monkeypatch.setattr(cli, "_record_panel_change", lambda write: None)
    order = []
    monkeypatch.setattr(config_pull, "restart_fixgw_and_verify",
                        lambda: order.append("fixgw") or fixgw_outcomes.pop(0))
    monkeypatch.setattr(config_pull, "restart_fixgw", lambda: order.append("fixgw") or True)
    monkeypatch.setattr(config_pull, "restart_pyefis",
                        lambda **kw: order.append("pyefis") or True)
    monkeypatch.setattr(config_pull, "restart_and_verify",
                        lambda **kw: order.append("pyefis") or config_pull.RESTART_OK)
    args = argparse.Namespace(config=str(data), configurator_url=None,
                              no_restart=False, wait_online=0, maintenance=True)
    return cli.cmd_config_pull(args), order


def test_a_good_fixgw_restart_comes_before_the_pyefis_restart(tmp_path, monkeypatch, capsys):
    rc, order = _ordered_pull(tmp_path, monkeypatch, [config_pull.RESTART_OK])
    assert rc == 0
    assert order == ["fixgw", "pyefis"]
    out = capsys.readouterr().out
    assert out.index("restarted fix-gateway -- it is up") < out.index("restarted pyEfis")


def test_a_failed_fixgw_restart_leaves_pyefis_alone(tmp_path, monkeypatch, capsys):
    # The Beelink, 2026-12-14: systemd refused the restart of a system
    # fixgw.service. pyEfis restarted anyway and showed CHT15/16 failed.
    rc, order = _ordered_pull(tmp_path, monkeypatch, [config_pull.RESTART_FAILED])
    assert rc == 1
    assert order == ["fixgw"]
    err = capsys.readouterr().err
    assert "pyEfis was not restarted" in err
    assert "restart fix-gateway, then pyEfis" in err


def test_a_crashed_fixgw_restart_leaves_pyefis_alone(tmp_path, monkeypatch, capsys):
    rc, order = _ordered_pull(tmp_path, monkeypatch,
                              [config_pull.RESTART_CRASHED, config_pull.RESTART_OK])
    assert rc == 1
    assert order == ["fixgw", "fixgw"]                # rolled back, never pyEfis
    assert "pyEfis was not restarted" in capsys.readouterr().err


def test_restart_fixgw_finds_the_loaded_unit(monkeypatch):
    import subprocess as sp
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        if "LoadState" in argv:
            loaded = argv[-4] == "fixgateway" and "--user" not in argv
            return sp.CompletedProcess(argv, 0, stdout="loaded" if loaded else "not-found")
        return sp.CompletedProcess(argv, 0, stdout="")

    monkeypatch.setattr(config_pull.subprocess, "run", run)
    assert config_pull.restart_fixgw() is True
    assert seen[-1] == ["systemctl", "restart", "fixgateway"]
    monkeypatch.setattr(config_pull.subprocess, "run",
                        lambda argv, **kw: sp.CompletedProcess(argv, 0, stdout="masked"))
    assert config_pull.restart_fixgw() is None

