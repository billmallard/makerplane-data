# SPDX-License-Identifier: Apache-2.0
"""VSLIM2 (AER-9302): config-pull delivers the autopilot's vertical-speed limits.

The profile's ``ap_max_descent_fpm`` and ``ap_max_climb_fpm`` ride the served
``fixgw:`` block, each only when set, and are written as marked top-level
lines of fix-gateway's preferences.yaml.custom, the way the glide numbers
are. Unset, nothing is written and fix-gateway keeps its own limits (VSLIM1).
"""
import yaml

from pyefis_data import config_pull
from tests.test_aircraft_ini import _served, dirs, fake_fixgw, valid  # noqa: F401

_LIMITS = {"ap_max_descent_fpm": 2200, "ap_max_climb_fpm": 1200}
_CUSTOM = "# my own settings\nenabled:\n  GLIDE: true\n"


def _served_with(limits):
    body = _served()
    lines = "".join(f"  {k}: {v}\n" for k, v in limits.items())
    return body.replace("fixgw:\n", "fixgw:\n" + lines, 1)


def _custom(fcd):
    return (fcd / "preferences.yaml.custom").read_text()


def test_the_ranges_are_the_configurators():
    # configurator/src/aircraft_profile.ts AP_VS_LIMITS; test/performance_profile
    # .test.mjs pins the same numbers on that side.
    assert config_pull._VS_LIMIT_KEYS == {"ap_max_descent_fpm": (2000, 2500),
                                          "ap_max_climb_fpm": (500, 4000)}


def test_served_limits_are_read_inside_their_ranges():
    assert config_pull._served_vs_limits(dict(_LIMITS)) == _LIMITS
    assert config_pull._served_vs_limits({"ap_max_climb_fpm": 4000}) == {"ap_max_climb_fpm": 4000}
    assert config_pull._served_vs_limits({"glide_ratio": 9}) == {}
    assert config_pull._served_vs_limits(None) == {}
    for bad in ({"ap_max_descent_fpm": 2501}, {"ap_max_descent_fpm": 1999}, {"ap_max_descent_fpm": 1500},
                {"ap_max_climb_fpm": 6000}, {"ap_max_climb_fpm": -1500},
                {"ap_max_climb_fpm": True}, {"ap_max_climb_fpm": "1500"}, []):
        assert isinstance(config_pull._served_vs_limits(bad), tuple), bad


def test_limits_are_written_as_marked_top_level_lines(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    res = config_pull._apply_vs_limits(cd, fcd, dict(_LIMITS))
    assert res == {"vs_limits": _LIMITS, "changed": True}
    text = _custom(fcd)
    assert text.startswith(_CUSTOM)
    for k, v in _LIMITS.items():
        assert f"{k}: {v}  {config_pull._VS_LIMIT_MARK}\n" in text
    assert yaml.safe_load(text) == {"enabled": {"GLIDE": True}, **_LIMITS}
    assert config_pull._apply_vs_limits(cd, fcd, dict(_LIMITS)) == \
        {"vs_limits": _LIMITS, "changed": False}


def test_an_out_of_range_limit_changes_nothing(dirs):
    cd, fcd = dirs
    (fcd / "preferences.yaml.custom").write_text(_CUSTOM)
    config_pull._apply_vs_limits(cd, fcd, dict(_LIMITS))
    before = _custom(fcd)
    res = config_pull._apply_vs_limits(cd, fcd, dict(_LIMITS, ap_max_descent_fpm=6000))
    assert res["changed"] is False and "ap_max_descent_fpm" in res["skipped"]
    assert _custom(fcd) == before


def test_install_config_writes_and_then_removes_the_limits(dirs, valid):
    cd, fcd = dirs
    s = config_pull.install_config(_served_with(_LIMITS), cd=cd, fcd=fcd)
    assert s["vs_limits"] == {"vs_limits": _LIMITS, "changed": True}
    assert {k: yaml.safe_load(_custom(fcd))[k] for k in _LIMITS} == _LIMITS
    # The profile unsets them: removed, and fix-gateway's own limits apply.
    s = config_pull.install_config(_served(), cd=cd, fcd=fcd)
    assert s["vs_limits"]["changed"] is True
    assert not set(_LIMITS) & set(yaml.safe_load(_custom(fcd)) or {})


def test_limits_and_glide_numbers_share_the_file(dirs, valid):
    cd, fcd = dirs
    glide = {"glide_ratio": 8.5}
    s = config_pull.install_config(_served_with(dict(_LIMITS, **glide)), cd=cd, fcd=fcd)
    assert s["glide"]["changed"] and s["vs_limits"]["changed"]
    doc = yaml.safe_load(_custom(fcd))
    assert doc["glide_ratio"] == 8.5 and doc["ap_max_climb_fpm"] == 1200
