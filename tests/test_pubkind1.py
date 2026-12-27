# SPDX-License-Identifier: Apache-2.0
"""PUBKIND1 (AER-8411): the production publish refuses a pack whose kind is
not in ``packmeta.KINDS`` on ``main``, before anything is signed, and names
the kind and the ``main`` commit it checked. Test builds under
``test-fixtures/`` are not affected."""

import subprocess
from pathlib import Path

import pytest

from packtools import packmeta, signing
from packtools import publish as _publish
from packtools.gate import GateError
from packtools.manifest import Manifest
from packtools.publish import (KindNotOnMain, commit, kinds_in_source, publish,
                               read_main_kinds, retract)
from packtools.upload import LocalStore
from tests.gatefake import STANDIN
from tests.test_gate import GEN, _pack, quiet

ROOT = Path(__file__).resolve().parents[1]
MAIN_SHA = "1" * 40


def _main_without(kind):
    """``main`` as it was before ``kind`` was promoted to it."""
    return lambda: (MAIN_SHA, frozenset(packmeta.KINDS) - {kind})


def test_a_kind_on_main_publishes(tmp_path):
    store = LocalStore(tmp_path / "r2")
    sk, pub = signing.generate_keypair()
    entry, path = _pack(tmp_path)
    publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign, gate=STANDIN, **quiet)
    raw = store.get_bytes("manifest.json")
    signing.verify(raw, store.get_bytes("manifest.json.minisig").decode(), pub)
    assert [p.kind for p in Manifest.from_bytes(raw).packs] == ["highways"]


def test_a_kind_only_on_dev_is_refused_before_anything_is_written(tmp_path):
    _publish.main_kinds = _main_without("highways")
    store = LocalStore(tmp_path / "r2")
    sk, _ = signing.generate_keypair()
    entry, path = _pack(tmp_path)
    with pytest.raises(KindNotOnMain) as e:
        publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign,
                gate=STANDIN, **quiet)
    assert "highways" in str(e.value) and MAIN_SHA in str(e.value)
    assert isinstance(e.value, GateError)        # every publish caller reports it
    assert store.list_keys("") == []             # no record, no pack, no manifest


def test_the_manifest_write_refuses_a_new_entry_of_a_dev_only_kind(tmp_path):
    # The single write (sign_and_put) checks too, for writers that do not go
    # through publish(): the cyclical run, a retro.
    store = LocalStore(tmp_path / "r2")
    sk, _ = signing.generate_keypair()
    entry, _ = _pack(tmp_path)
    _publish.main_kinds = _main_without("highways")

    def edit(live, previous):
        m = Manifest.new(GEN)
        m.upsert(entry)
        return m

    with pytest.raises(KindNotOnMain):
        commit(store, sk, edit, sign=signing.sign, comment="t", **quiet)
    assert not store.exists("manifest.json")


def test_an_entry_already_listed_can_still_be_retracted(tmp_path):
    # A kind published by mistake must stay removable: only new entries are judged.
    store = LocalStore(tmp_path / "r2")
    sk, _ = signing.generate_keypair()
    entry, path = _pack(tmp_path)
    publish(store, sk, [(entry, path)], generated=GEN, sign=signing.sign, gate=STANDIN, **quiet)
    _publish.main_kinds = _main_without("highways")
    m = retract(store, sk, entry.id, entry.cycle, generated=GEN, sign=signing.sign, **quiet)
    assert m.packs == []


def test_a_test_build_uploads_whatever_main_knows(tmp_path):
    # Not even asked: a test build of a kind main lacks still uploads.
    from tests.test_make_charts import CYCLE, built
    from packtools import make_charts as mc

    def unreadable():
        raise AssertionError("a test build asked about main")

    _publish.main_kinds = unreadable
    result, _ = built(tmp_path)
    files = mc.sign_test_catalog(result.packs, CYCLE, tmp_path / "cat")
    store = LocalStore(tmp_path / "r2")
    keys = mc.upload_test(store, result.packs, files, "261029", "us-west", log=lambda *a: None)
    assert keys and all(k.startswith("test-fixtures/") for k in keys)


def test_kinds_are_read_from_source_without_running_it():
    src = (ROOT / "packtools" / "packmeta.py").read_text()
    assert kinds_in_source(src) == frozenset(packmeta.KINDS)
    with pytest.raises(KindNotOnMain):
        kinds_in_source("KIND_RECORDS = {}\n")


def _git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True,
                          text=True).stdout.strip()


def _record(work, kinds):
    records = "".join(f'    Kind("{k}", "sqlite"),\n' for k in kinds)
    (work / "packtools" / "packmeta.py").write_text(
        f"KIND_RECORDS = {{k.name: k for k in (\n{records})}}\n")
    _git(work, "add", ".")
    _git(work, "commit", "-q", "-m", " ".join(kinds))


def _origin(tmp_path, kinds):
    """A bare origin whose main records ``kinds``, and a shallow clone of it."""
    work = tmp_path / "work"
    (work / "packtools").mkdir(parents=True)
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.invalid")
    _git(work, "config", "user.name", "t")
    _record(work, kinds)
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(bare)], check=True)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{bare}", str(clone)],
                   check=True)
    return work, bare, clone


def test_main_is_fetched_and_read_at_its_commit(tmp_path):
    work, bare, clone = _origin(tmp_path, ["navdata", "terrain"])
    sha, kinds = read_main_kinds(clone, **quiet)
    assert sha == _git(work, "rev-parse", "HEAD") and kinds == {"navdata", "terrain"}
    # main moves on after the clone: the check fetches it rather than trusting the clone.
    _record(work, ["navdata", "terrain", "gnss"])
    _git(work, "push", "-q", str(bare), "main")
    sha, kinds = read_main_kinds(clone, **quiet)
    assert sha == _git(work, "rev-parse", "HEAD") and "gnss" in kinds


def test_no_main_to_read_refuses(tmp_path):
    with pytest.raises(KindNotOnMain, match="cannot read origin/main"):
        read_main_kinds(tmp_path, **quiet)
