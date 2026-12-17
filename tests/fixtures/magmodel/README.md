<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# NCEI's WMM2025 coefficient zip

`WMM2025COF.zip` is NCEI's file as downloaded, unmodified, on 2026-12-12:

```bash
curl -sSL -o WMM2025COF.zip \
    https://www.ncei.noaa.gov/sites/default/files/2024-12/WMM2025COF.zip
sha256sum WMM2025COF.zip
# 2e76569370d081f2cd7919490218bd094ca9afde347b198eff5621e0af460d03
```

It holds `WMM2025COF/WMM2025.COF` (header `2025.0 WMM-2025 11/13/2024`), an
identical `WMM.COF`, `WMM2025_TestValues.txt` (100 rows), a PDF of the test
values and NCEI's README (dated December 17, 2024). The World Magnetic Model is
US government material and in the public domain (NCEI's WMM page).

To build the pack payload from it, as `tests/test_magmodel.py` does:

```bash
packtool make-magmodel --zip tests/fixtures/magmodel/WMM2025COF.zip \
    --retrieved 2026-12-12T00:00:00Z --out /tmp/magmodel.json
```

The values the tests expect were read from these files by hand: the header
line and the first test value row (`2025.0 28 89 -121 -99.77`).
