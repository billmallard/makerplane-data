# SPDX-License-Identifier: Apache-2.0
"""The README opens with the manifest notice, verbatim (BRF72).

The same experimental-use, as-is words every manifest entry carries
(packtools.manifest.NOTICE) head the repo README, as they do the pyEfis and
fix-gateway READMEs. This fails if either side is edited without the other.
"""

from pathlib import Path

from packtools.manifest import NOTICE

README = Path(__file__).resolve().parent.parent / "README.md"


def test_readme_opens_with_manifest_notice():
    lines = [ln for ln in README.read_text(encoding="utf-8").splitlines()
             if ln.strip()]
    assert lines[0].startswith("# "), "README should start with its title"
    # The first line after the title is the notice, as one blockquote line.
    assert lines[1] == "> " + NOTICE
