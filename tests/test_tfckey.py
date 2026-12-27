# SPDX-License-Identifier: Apache-2.0
"""TFCKEY1: every file config-pull writes that can hold the internet traffic
key is owner-only (0o600), whatever the umask.

The key reaches the panel in the served ``fixgw: tfcnet:`` section and in the
served profile document (``meta.internet_traffic.api_key``), so it lands in
the fix-gateway overlay, the pending record, ``aircraft_profile.json``, and
the ``.panel_backup/`` copies of all three. A rollback puts those back at the
backup's mode.
"""
import hashlib
import json
import os
import stat

import pytest
import yaml

from pyefis_data import config_pull
from tests.test_tfcnet import _served, dirs  # noqa: F401  (fixture)

_KEY = "k3y-0f-the-pilot"


def _profile_block(key=_KEY):
    doc = {"schema_version": 1, "meta": {"internet_traffic": {
        "enabled": True, "provider": "adsb.lol", "radius_nm": 40, "api_key": key}}}
    text = json.dumps(doc, indent=2) + "\n"
    return yaml.safe_dump({"profile": {
        "schema_version": 1, "version": 3,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "json": text}}, sort_keys=False)


def _config():
    return _served("adsb.lol", 40, _KEY) + _profile_block()


def _holding_key(*roots):
    """Every file under ``roots`` whose text holds the key, with its mode."""
    out = {}
    for root in roots:
        for p in root.rglob("*"):
            if p.is_file() and _KEY in p.read_text("utf-8", errors="replace"):
                out[str(p.relative_to(root.parent))] = stat.S_IMODE(p.stat().st_mode)
    return out


@pytest.fixture
def umask022():
    old = os.umask(0o022)
    yield
    os.umask(old)


def test_every_file_holding_the_key_is_owner_only(dirs, umask022):
    cd, fcd = dirs
    found = {}
    # Stages it (the pending record holds it), installs it, backs it up.
    for maintenance in (False, True, True):
        config_pull.install_config(_config(), cd=cd, fcd=fcd, maintenance=maintenance)
        found.update(_holding_key(cd, fcd))
    for name in ("pyefis/.panel_prefs.yaml", "pyefis/aircraft_profile.json",
                 "fixgw/connections/tfcnet.yaml.custom",
                 "pyefis/.panel_backup/fixgw/tfcnet.yaml.custom"):
        assert name in found, sorted(found)
    assert found == {name: 0o600 for name in found}


def test_a_profile_already_on_the_panel_is_made_owner_only(dirs, umask022):
    # A panel that pulled before this fix holds the profile at 0o644; the
    # next pull with the same document tightens it without rewriting it.
    cd, fcd = dirs
    config_pull.install_config(_config(), cd=cd, fcd=fcd)
    p = cd / "aircraft_profile.json"
    os.chmod(p, 0o644)
    s = config_pull.install_config(_config(), cd=cd, fcd=fcd)
    assert s["profile"]["changed"] is False
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_a_rollback_keeps_the_restored_files_owner_only(dirs, umask022):
    cd, fcd = dirs
    config_pull.install_config(_config(), cd=cd, fcd=fcd, maintenance=True)
    config_pull.install_config(_served("adsb.fi", 40) + _profile_block("other-key"),
                               cd=cd, fcd=fcd, maintenance=True)
    config_pull.rollback(cd)
    config_pull.rollback_fixgw(cd, fcd)
    found = _holding_key(cd, fcd)
    assert "pyefis/aircraft_profile.json" in found, sorted(found)
    assert found == {name: 0o600 for name in found}
