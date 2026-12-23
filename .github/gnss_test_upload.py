# SPDX-License-Identifier: Apache-2.0
"""ONE-OFF (AER-8775): upload a throwaway-signed gnss test build to R2
test-fixtures/gnss/. Used only by gnss-test-upload.yml; never merged.

    python .github/gnss_test_upload.py STORE PUB [--dry-run]

STORE is the LocalStore a CyclicalRunner wrote; PUB is the throwaway public
key that signed its manifest. Every key written is under test-fixtures/gnss/;
a key outside it, or one already present in the bucket, stops the run before
anything is written.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from packtools import signing
from packtools.upload import LocalStore, R2Store

PREFIX = "test-fixtures/gnss/"
SERVED = "https://navdata.aerocommons.org/"


def plan(store: Path, pub: Path) -> list[tuple[str, Path, str]]:
    """(key, local file, content type) for each object, checked."""
    cat_bytes = (store / "manifest.json").read_bytes()
    sig = (store / "manifest.json.minisig").read_text()
    signing.verify(cat_bytes, sig, pub.read_text())
    packs = [p for p in json.loads(cat_bytes)["packs"] if p["kind"] == "gnss"]
    if len(packs) != 1:
        raise SystemExit(f"expected one gnss pack in the test catalog, found {len(packs)}")
    p = packs[0]
    pack = store / "packs" / f"{p['id']}-{p['cycle']}.pack"
    report = store / "reports" / p["id"] / p["cycle"] / "report.json"
    if pack.stat().st_size != p["bytes"] or hashlib.sha256(pack.read_bytes()).hexdigest() != p["sha256"]:
        raise SystemExit(f"{pack}: bytes/sha256 differ from the signed catalog")
    if hashlib.sha256(report.read_bytes()).hexdigest() != p["report_sha256"]:
        raise SystemExit(f"{report}: sha256 differs from the signed catalog")
    out = []
    for url, path, ctype in ((p["url"], pack, "application/octet-stream"),
                             (p["report_url"], report, "application/json")):
        if not url.startswith(SERVED):
            raise SystemExit(f"{url}: not served from {SERVED}")
        out.append((url[len(SERVED):], path, ctype))
    d = f"{PREFIX}{p['cycle']}/"
    out += [(d + "gnss-test-catalog.json", store / "manifest.json", "application/json"),
            (d + "gnss-test-catalog.json.minisig", store / "manifest.json.minisig", "text/plain"),
            (d + "minisign.pub", pub, "text/plain")]
    for key, _, _ in out:
        if not key.startswith(PREFIX) or key.rsplit("/", 1)[-1] == "manifest.json":
            raise SystemExit(f"{key}: refused, outside {PREFIX}")
    return out


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    store, pub = Path(args[0]), Path(args[1])
    objects = plan(store, pub)
    r2 = LocalStore(store.parent / "dry-run-r2") if dry else R2Store.from_env()
    present = [k for k, _, _ in objects if r2.exists(k)]
    if present:
        raise SystemExit(f"refused, already in the bucket: {', '.join(present)}")
    for key, path, ctype in objects:
        r2.put_file(key, path, ctype)
        data = path.read_bytes()
        print(f"{SERVED}{key}  {len(data)} B  sha256 {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
