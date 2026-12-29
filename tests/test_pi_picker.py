# SPDX-License-Identifier: Apache-2.0
"""On-device pack picker backend (Phase 1): the full-catalog listing the
picker shows, and persisting the user's selection to data.yaml so the picker
replaces hand-editing the file.

These are pure unit tests over a hand-built manifest (no network, no signing);
the end-to-end CLI path (--only / --source against real signed packs) lives in
test_pi_updater.py."""

import datetime as dt
from pathlib import Path

from packtools.manifest import Manifest, PackEntry
from pyefis_data.config import Config, write_config
from pyefis_data.core import Updater, detect_sources, disk_info, used_bytes

TODAY = dt.date(2026, 6, 15)


def _manifest():
    m = Manifest.new("2026-06-15T00:00:00Z")
    m.upsert(PackEntry(id="airports-conus", kind="navdata", cycle="2606",
                       bytes=5_000_000, sha256="a" * 64,
                       url="https://x/packs/airports-conus-2606.pack",
                       effective="2026-06-11", expires="2026-07-09"))
    m.upsert(PackEntry(id="obstacles-conus", kind="obstacles", cycle="260611",
                       bytes=75_000_000, sha256="a" * 64,
                       url="https://x/packs/obstacles-conus-260611.pack",
                       effective="2026-06-11", expires="2026-08-06"))
    m.upsert(PackEntry(id="terrain-us-west", kind="terrain", cycle="2024ed",
                       bytes=10_000_000_000, installed_bytes=36_000_000_000,
                       sha256="a" * 64,
                       url="https://x/packs/terrain-us-west-2024ed.pack",
                       regions=["us-west"]))
    m.upsert(PackEntry(id="water-na", kind="water", cycle="2026q2",
                       bytes=2_460_000_000, sha256="a" * 64,
                       url="https://x/packs/water-na-2026q2.pack",
                       regions=["conus", "us-west"]))
    return m


def _updater(tmp_path, **cfgkw):
    up = Updater(Config(base_url="https://x", root=tmp_path / "pi", **cfgkw),
                 "pub", today=TODAY)
    up.fetch_manifest = lambda remote=None: _manifest()   # no net / no signing
    return up


def test_catalog_lists_all_packs_with_picker_fields(tmp_path):
    rows = _updater(tmp_path).catalog()            # fresh defaults
    by = {r["id"]: r for r in rows}
    assert set(by) == {"airports-conus", "obstacles-conus",
                       "terrain-us-west", "water-na"}
    # full catalog surfaces bulk packs the default config does NOT track
    assert by["terrain-us-west"]["tracked"] is False
    assert by["airports-conus"]["tracked"] is True
    # picker metadata
    t = by["terrain-us-west"]
    assert t["bytes"] == 10_000_000_000 and t["regions"] == ["us-west"]
    # PACKSIZE1: passed through when the entry has it, None when it predates it
    assert t["installed_bytes"] == 36_000_000_000
    assert by["water-na"]["installed_bytes"] is None
    assert t["kind"] == "terrain" and t["name"] == "Terrain"
    assert by["water-na"]["name"] == "Water"
    assert all(r["installed"] is False for r in rows)      # nothing installed yet
    # grouped order: (kind, id)
    assert [r["id"] for r in rows] == [
        "airports-conus", "obstacles-conus", "terrain-us-west", "water-na"]


def test_catalog_tracked_follows_region_opt_in(tmp_path):
    by = {r["id"]: r for r in _updater(tmp_path, regions=("us-west",)).catalog()}
    assert by["terrain-us-west"]["tracked"] is True        # region opted in
    assert by["water-na"]["tracked"] is True                # water-na is tagged us-west


def test_catalog_explicit_packs_tracked(tmp_path):
    by = {r["id"]: r for r in
          _updater(tmp_path, packs=("water-na",), track_kinds=()).catalog()}
    assert by["water-na"]["tracked"] is True
    assert by["airports-conus"]["tracked"] is False        # core not tracked when overridden


def test_catalog_reflects_installed(tmp_path):
    up = _updater(tmp_path)
    up.inventory.set_current("airports-conus", "2606", "a" * 64, kind="navdata")
    by = {r["id"]: r for r in up.catalog()}
    assert by["airports-conus"]["installed"] is True
    assert by["terrain-us-west"]["installed"] is False


def test_write_config_persists_and_merges(tmp_path):
    p = tmp_path / "data.yaml"
    write_config(p, {"packs": ["airports-conus", "water-na"],
                     "track_kinds": [], "regions": []})
    cfg = Config.load(p)
    assert cfg.packs == ("airports-conus", "water-na")
    assert cfg.track_kinds == () and cfg.regions == ()
    # a later write merges, preserving earlier keys
    write_config(p, {"root": "/data/makerplane-data"})
    cfg2 = Config.load(p)
    assert cfg2.packs == ("airports-conus", "water-na")    # preserved
    assert cfg2.root == Path("/data/makerplane-data")


def test_write_config_creates_missing_file(tmp_path):
    p = tmp_path / "sub" / "data.yaml"
    write_config(p, {"packs": ["obstacles-conus"]})
    assert p.exists()
    assert Config.load(p).packs == ("obstacles-conus",)


def test_detect_sources_finds_usb_layouts(tmp_path):
    # makerplane-data/ subdir layout (web-GUI sneakernet)
    a = tmp_path / "stickA" / "makerplane-data"
    a.mkdir(parents=True)
    (a / "manifest.json").write_text("{}")
    # bare-root layout
    b = tmp_path / "stickB"
    b.mkdir()
    (b / "manifest.json").write_text("{}")
    cfg = Config(base_url="https://x", root=tmp_path / "pi")
    info = detect_sources(cfg, mount_globs=[str(tmp_path / "*")],
                          network_check=lambda c: False)
    assert info["network"] is False
    assert str(a) in info["usb"] and str(b) in info["usb"]


def test_detect_sources_network_only(tmp_path):
    cfg = Config(base_url="https://x", root=tmp_path / "pi")
    info = detect_sources(cfg, mount_globs=[], network_check=lambda c: True)
    assert info["network"] is True and info["usb"] == []


def test_disk_info_walks_to_existing_parent(tmp_path):
    info = disk_info(tmp_path / "not-created-yet" / "deep")
    assert info["root"].endswith("deep")
    assert isinstance(info["free_bytes"], int) and info["free_bytes"] > 0
    assert info["total_bytes"] >= info["free_bytes"]


def _data_root(tmp_path):
    """A data root shaped like a device's: a kind tree with a ``current``
    link, a terrain tile tree whose boundary tile is hard-linked into a second
    tree (shared between packs), and a half-downloaded part in staging."""
    import os
    root = tmp_path / "data"
    nav = root / "navdata" / "2613"
    nav.mkdir(parents=True)
    (nav / "navdata.sqlite").write_bytes(os.urandom(300_000))
    (root / "navdata" / "current").symlink_to("2613")
    tiles = root / "terrain" / ".tiles.aaaa" / "N40"
    tiles.mkdir(parents=True)
    (tiles / "N40W105.hgt").write_bytes(os.urandom(1_000_000))
    other = root / "terrain" / ".tiles.bbbb" / "N40"
    other.mkdir(parents=True)
    os.link(tiles / "N40W105.hgt", other / "N40W105.hgt")
    (root / "terrain" / "tiles").symlink_to(".tiles.aaaa")
    (root / "staging").mkdir()
    (root / "staging" / "terrain-us-west-2024ed.pack").write_bytes(os.urandom(2_000_000))
    os.sync()       # ZFS reports a fresh file's blocks only once its txg commits
    return root


def test_used_bytes_matches_du_without_staging(tmp_path):
    """PACKSIZE1: the measured total is what ``du -s`` reports for the root
    with staging/ left out -- allocated blocks, a shared tile counted once,
    links not followed."""
    import shutil
    import subprocess
    root = _data_root(tmp_path)
    got = used_bytes(root)
    assert 1_300_000 <= got < 2_000_000       # the shared tile once, no staging part
    if shutil.which("du"):
        du = subprocess.run(["du", "-s", "-B1", "--exclude=./staging", "."],
                            cwd=root, capture_output=True, text=True, check=True)
        assert got == int(du.stdout.split()[0])


def test_used_bytes_counts_a_hard_link_once(tmp_path):
    import os
    root = _data_root(tmp_path)
    before = used_bytes(root)
    os.link(root / "navdata" / "2613" / "navdata.sqlite", root / "navdata" / "again.sqlite")
    assert used_bytes(root) == before


def test_used_bytes_none_when_unmeasurable(tmp_path):
    """Absent root, an unreadable directory (a partial total would read low)
    and a walk past its budget all give None, so the picker keeps its sum."""
    import os
    assert used_bytes(tmp_path / "missing") is None
    root = _data_root(tmp_path)
    assert used_bytes(root, budget_s=-1) is None
    locked = root / "navdata" / "2613"
    os.chmod(locked, 0)
    try:
        if not os.access(locked, os.R_OK):    # root reads through mode 0
            assert used_bytes(root) is None
    finally:
        os.chmod(locked, 0o755)


def test_list_drives_filters_sorts_and_flags(tmp_path):
    from pyefis_data.core import list_drives
    fixed = tmp_path / "data"
    fixed.mkdir()
    stick = tmp_path / "media" / "stick"
    stick.mkdir(parents=True)
    mounts = [
        ("proc", "/proc", "proc"),                        # non-real fs -> skip
        ("tmpfs", "/run", "tmpfs"),                       # non-real fs -> skip
        ("/dev/mmcblk0p1", str(fixed), "ext4"),           # fixed
        ("/dev/sda1", str(stick), "vfat"),                # removable
        ("/dev/sdb1", str(tmp_path / "ghost"), "ext4"),   # not a dir -> skip
    ]
    sizes = {str(fixed): (460_000_000_000, 360_000_000_000),
             str(stick): (64_000_000_000, 60_000_000_000)}
    drives = list_drives(mounts=mounts, usage=lambda mp: sizes[mp],
                         removable=lambda dev: dev == "/dev/sda1")
    assert [d["mount"] for d in drives] == [str(fixed), str(stick)]   # fixed first
    assert drives[0]["removable"] is False
    assert drives[1]["removable"] is True and drives[1]["fstype"] == "vfat"


def test_drives_cli_runs(capsys):
    import json as _j
    from pyefis_data import cli
    assert cli.main(["drives", "--json"]) == 0
    assert "drives" in _j.loads(capsys.readouterr().out)
