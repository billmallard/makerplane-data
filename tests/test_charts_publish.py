# SPDX-License-Identifier: Apache-2.0
"""SECT6: the ``charts`` production publish (``make_charts.publish_packs``,
``packtool make-charts --upload``).

The packs are the synthetic Sectional of tests/test_chart_registration.py,
built by the real ``make_charts.run``. The gate's own checks on them are in
tests/test_charts_report.py; here the reporter is the stand-in, so these
tests are about the manifest entry, the signed write and the refusals.
"""

import zipfile

import pytest

from packtools import cli, gate, make_charts as mc, signing
from packtools.manifest import Manifest
from packtools.upload import LocalStore
from tests.gatefake import standin_reporter
from tests.test_charts_report import _west, built_pack, small_tiles  # noqa: F401 (fixtures)

GEN = "2026-12-20T00:00:00Z"
quiet = dict(log=lambda *a: None)


# --- the publish -------------------------------------------------------------------------

def test_the_manifest_entry_names_the_region_and_its_cells(built_pack):
    result, _ = built_pack
    p = _west(result)
    e = mc.manifest_entry(p, url_base="https://navdata.example/packs/")
    assert (e.id, e.kind, e.cycle) == (p.pack_id, "charts", "261029")
    assert e.regions == [p.region] and e.url == f"https://navdata.example/packs/{p.path.name}"
    assert (e.bytes, e.sha256) == (p.bytes, p.sha256)
    with zipfile.ZipFile(p.path) as z:
        cells = {n.split("/")[2] for n in z.namelist() if n.count("/") == 3}
    assert "N39W106" in cells
    assert e.tiles_bbox == [38, -107, 40, -103]


def test_publish_signs_each_region_into_the_manifest_once(built_pack, tmp_path):
    result, _ = built_pack
    store = LocalStore(tmp_path / "r2")
    secret, pub = signing.generate_keypair()
    opts = gate.Options(reporter=standin_reporter)
    failed = mc.publish_packs(store, secret, result.packs, url_base="https://x/packs",
                              generated=GEN, gate=opts, **quiet)
    assert failed == []
    raw = store.get_bytes("manifest.json")
    signing.verify(raw, store.get_bytes("manifest.json.minisig").decode(), pub)
    m = Manifest.from_bytes(raw)
    got = {(e.id, e.cycle, e.kind) for e in m.packs}
    assert got == {(p.pack_id, "261029", "charts") for p in result.packs}
    for p in result.packs:
        assert store.get_bytes(f"packs/{p.path.name}") == p.path.read_bytes()
    # A published (id, cycle) is immutable: the same packs again are refused.
    again = mc.publish_packs(store, secret, result.packs, url_base="https://x/packs",
                             generated=GEN, gate=opts, **quiet)
    assert again == [p.pack_id for p in result.packs]


def test_a_smoke_build_is_never_published(tmp_path, built_pack):
    result, _ = built_pack
    p = result.packs[0]
    partial = p.path.with_name(p.path.name.replace(".pack", "-partial.pack"))
    p.path.rename(partial)
    p.path = partial
    with pytest.raises(ValueError, match="smoke build"):
        mc.publish_packs(LocalStore(tmp_path / "r2"), signing.generate_keypair()[0], [p],
                         url_base="https://x/packs", generated=GEN, **quiet)


@pytest.mark.parametrize("extra, msg", [
    (["--sign-test"], "cannot be combined"),
    (["--sign-test", "--upload-test"], "cannot be combined"),
    (["--charts", "Denver"], "never published"),
    (["--skip-registration"], "needs the registration check"),
])
def test_the_cli_refuses_an_upload_that_is_a_test_build(extra, msg):
    args = cli.build_parser().parse_args(["make-charts", "--upload", "--airports", "a.pack",
                                          *extra])
    if "--skip-registration" in extra:
        args.airports = None
    with pytest.raises(SystemExit, match=msg):
        args.func(args)
