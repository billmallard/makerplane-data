# SPDX-License-Identifier: Apache-2.0
"""magmodel pack: the World Magnetic Model coefficients (MAGVAR2a, AER-7892).

fix-gateway computes magnetic variation from position with a WMM built into
it. A ``magmodel`` pack delivers a newer model, and fix-gateway uses the
pack's model when it is newer than its own (MAGVAR2, AER-7889; fix-gateway
``fixgw/magmodel``, documented in its ``doc/plugins/compute.rst`` under
``magvar``). The consumer decides; this module only builds the document.

The source is NCEI's coefficient zip, ``WMM<year>COF.zip``. It holds the
``.COF`` file and NCEI's test values, ``<model>_TestValues.txt``. The pack is
one JSON document, schema ``mp-magmodel/1`` (docs/magmodel.md): the ``.COF``
verbatim, its sha256, the model's name, epoch and validity, and every test
value row as a check the device can rerun.

The build is fail-closed. It refuses a zip whose ``.COF`` header, file names
and epoch disagree, a ``.COF`` that is truncated or repeats a coefficient,
and a model that does not reproduce every one of NCEI's test values within
:data:`CHECK_TOLERANCE`. The last check runs this module's own synthesis of
the model (:class:`Model`), written from the WMM technical report and not
from fix-gateway's, so the two implementations check each other.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import io
import json
import math
import re
import zipfile
from pathlib import Path

SCHEMA = "mp-magmodel/1"
MODEL = "WMM"

COF_ZIP_URL = "https://www.ncei.noaa.gov/sites/default/files/2024-12/WMM2025COF.zip"
NCEI_WMM_URL = "https://www.ncei.noaa.gov/products/world-magnetic-model"
USER_AGENT = "makerplane-data-packtools (+https://navdata.aerocommons.org)"

# NCEI's WMM page: "The WMM source code is in the public domain and not
# licensed or under copyright. The information and software may be used
# freely by the public." 17 U.S.C. 403 asks a work built mostly from US
# government material to say so, which the attribution does.
ATTRIBUTION = ("World Magnetic Model: NOAA National Centers for Environmental Information "
               "and the British Geological Survey, for the US NGA and the UK DGC. US "
               "government material, not subject to copyright protection in the US.")
LICENSE = "LicenseRef-US-Government-Work"
LICENSE_URL = NCEI_WMM_URL

#: A WMM is valid for five years from its epoch.
VALID_YEARS = 5.0
#: NCEI prints declination to 0.01 deg; a check passes within 0.006 deg, the
#: same bound fix-gateway's ``load_pack`` applies on the device.
CHECK_TOLERANCE = 0.006
#: fix-gateway refuses a pack with fewer checks than this.
MIN_CHECKS = 10

# WGS-84 and the model's reference radius, km (WMM2025 report, section 1.2).
_WGS84_A = 6378.137
_WGS84_F = 1 / 298.257223563
_WGS84_E2 = _WGS84_F * (2 - _WGS84_F)
_REF_RADIUS = 6371.2

_NAME = re.compile(r"^WMM-?(\d{4})(v\d+)?$")


class MagmodelError(ValueError):
    """The upstream data failed a check; nothing may be built from it."""


def version_of(name: str) -> str:
    """NCEI's model name without the ``.COF`` header's hyphen: WMM-2025 is
    WMM2025, WMM2025v2 stays. MagmodelError for anything else (WMMHR and
    EMM are out of scope)."""
    m = _NAME.match(name)
    if m is None:
        raise MagmodelError(f"{name!r} is not a WMM model name (WMM<year>, WMM<year>v<n>)")
    return f"WMM{m.group(1)}{m.group(2) or ''}"


def year_to_date(year: float) -> _dt.date:
    """The calendar date a decimal year falls on (2025.0 is 2025-01-01)."""
    whole = int(math.floor(year))
    start = _dt.date(whole, 1, 1)
    days = (_dt.date(whole + 1, 1, 1) - start).days
    return start + _dt.timedelta(days=int(round((year - whole) * days)))


# --------------------------------------------------------------------------
# the .COF file
# --------------------------------------------------------------------------

class Model:
    """One ``.COF`` file, parsed strictly, and the main-field synthesis.

    ``epoch`` and ``name`` come from the header line; ``coef[(n, m)]`` is
    ``(g, h, gdot, hdot)`` in nT and nT/year."""

    def __init__(self, cof: str):
        lines = cof.splitlines()
        if not lines:
            raise MagmodelError(".COF is empty")
        head = lines[0].split()
        if len(head) < 2:
            raise MagmodelError(f".COF header {lines[0]!r} has no epoch and name")
        try:
            self.epoch = float(head[0])
        except ValueError:
            raise MagmodelError(f".COF header epoch {head[0]!r} is not a number") from None
        self.name = head[1]
        self.version = version_of(self.name)
        self.coef: dict[tuple[int, int], tuple[float, float, float, float]] = {}
        trailer = False
        for i, line in enumerate(lines[1:], start=2):
            if not line.strip():
                continue
            if set(line.strip()) == {"9"}:
                trailer = True
                break
            parts = line.split()
            if len(parts) != 6:
                raise MagmodelError(f".COF line {i}: {len(parts)} fields, expected 6")
            try:
                n, m = int(parts[0]), int(parts[1])
                vals = tuple(float(p) for p in parts[2:])
            except ValueError:
                raise MagmodelError(f".COF line {i}: {line.strip()!r} does not parse") from None
            if (n, m) in self.coef:
                raise MagmodelError(f".COF line {i}: coefficient ({n}, {m}) repeated")
            self.coef[(n, m)] = vals
        if not trailer:
            raise MagmodelError(".COF has no 9999... trailer: truncated")
        self.nmax = max((n for n, _m in self.coef), default=0)
        want = {(n, m) for n in range(1, self.nmax + 1) for m in range(n + 1)}
        if self.nmax < 1 or set(self.coef) != want:
            missing = sorted(want - set(self.coef))
            raise MagmodelError(f".COF coefficients are incomplete (missing {missing[:5]}, "
                                f"or orders outside 0..n)")
        for (n, m), (_g, h, _gd, hd) in self.coef.items():
            if m == 0 and (h or hd):
                raise MagmodelError(f".COF coefficient ({n}, 0) has a non-zero h")

    def declination(self, lat: float, lon: float, alt_km: float, year: float) -> float:
        """Declination, degrees east of true north, at geodetic ``lat``,
        ``lon`` (degrees), ``alt_km`` above the WGS-84 ellipsoid, decimal
        ``year``.

        WMM2025 technical report, section 1.2: geodetic to geocentric
        spherical coordinates (eq. 7), the time-adjusted Gauss coefficients
        (eq. 9), the field in spherical components from Schmidt
        semi-normalised associated Legendre functions (eq. 10-12, with the
        derivative of eq. 16), and the rotation back to the ellipsoid (eq. 17).
        """
        phi = math.radians(lat)
        lam = math.radians(lon)
        r_c = _WGS84_A / math.sqrt(1 - _WGS84_E2 * math.sin(phi) ** 2)
        p = (r_c + alt_km) * math.cos(phi)
        z = (r_c * (1 - _WGS84_E2) + alt_km) * math.sin(phi)
        r = math.hypot(p, z)
        phi_c = math.asin(z / r)
        mu, cos_c = math.sin(phi_c), math.cos(phi_c)

        pnm = _schmidt_legendre(self.nmax + 1, mu, cos_c)
        dt = year - self.epoch
        x_s = y_s = z_s = 0.0
        for n in range(1, self.nmax + 1):
            scale = (_REF_RADIUS / r) ** (n + 2)
            for m in range(n + 1):
                g0, h0, gd, hd = self.coef[(n, m)]
                g, h = g0 + dt * gd, h0 + dt * hd
                cm, sm = math.cos(m * lam), math.sin(m * lam)
                # dP/dphi' (eq. 16): no recursion on the derivative.
                dp = ((n + 1) * mu * pnm[n][m]
                      - math.sqrt((n + 1) ** 2 - m * m) * pnm[n + 1][m]) / cos_c
                x_s -= scale * (g * cm + h * sm) * dp
                y_s += scale * m * (g * sm - h * cm) * pnm[n][m] / cos_c
                z_s -= (n + 1) * scale * (g * cm + h * sm) * pnm[n][m]
        rot = phi_c - phi
        x = x_s * math.cos(rot) - z_s * math.sin(rot)
        return math.degrees(math.atan2(y_s, x))


def _schmidt_legendre(nmax: int, mu: float, nu: float) -> list[list[float]]:
    """``P[n][m]``, the Schmidt semi-normalised associated Legendre functions
    of ``mu`` = sin(geocentric latitude), ``nu`` = its cosine, for
    0 <= m <= n <= nmax. Built unnormalised (Ferrers, no Condon-Shortley
    phase) by the three-term recurrence in n, then scaled by
    sqrt(2 (n-m)! / (n+m)!) for m > 0."""
    p = [[0.0] * (nmax + 1) for _ in range(nmax + 1)]
    for m in range(nmax + 1):
        # P_m^m = (2m-1)!! nu^m
        pmm = 1.0
        for k in range(1, m + 1):
            pmm *= (2 * k - 1) * nu
        p[m][m] = pmm
        if m + 1 <= nmax:
            p[m + 1][m] = (2 * m + 1) * mu * pmm
        for n in range(m + 2, nmax + 1):
            p[n][m] = ((2 * n - 1) * mu * p[n - 1][m] - (n + m - 1) * p[n - 2][m]) / (n - m)
    for n in range(nmax + 1):
        for m in range(1, n + 1):
            p[n][m] *= math.sqrt(2 * math.factorial(n - m) / math.factorial(n + m))
    return p


# --------------------------------------------------------------------------
# NCEI's test values
# --------------------------------------------------------------------------

def parse_test_values(text: str) -> list[dict]:
    """The rows of ``<model>_TestValues.txt`` as pack checks: fields 1-5
    (decimal year, altitude km, geodetic lat, lon, declination). Every
    non-comment row must have NCEI's 18 numeric fields."""
    out = []
    for i, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 18:
            raise MagmodelError(f"test values line {i}: {len(parts)} fields, expected 18")
        try:
            f = [float(x) for x in parts[:5]]
        except ValueError:
            raise MagmodelError(f"test values line {i}: {line.strip()!r} does not parse") from None
        out.append({"year": f[0], "alt_km": f[1], "lat": f[2], "lon": f[3], "decl": f[4]})
    return out


def verify_checks(model: Model, checks: list[dict]) -> float:
    """The largest |declination error| over ``checks``; MagmodelError when
    there are too few or any one misses by more than CHECK_TOLERANCE."""
    if len(checks) < MIN_CHECKS:
        raise MagmodelError(f"{len(checks)} test values, fewer than {MIN_CHECKS}")
    worst = 0.0
    for c in checks:
        d = model.declination(c["lat"], c["lon"], c["alt_km"], c["year"])
        err = abs(d - c["decl"])
        if err > CHECK_TOLERANCE:
            raise MagmodelError(
                f"{model.version} does not reproduce NCEI's test value at {c['year']}, "
                f"{c['alt_km']} km, {c['lat']}, {c['lon']}: NCEI {c['decl']:.2f}, "
                f"the model {d:.3f} deg")
        worst = max(worst, err)
    return worst


# --------------------------------------------------------------------------
# the zip and the document
# --------------------------------------------------------------------------

def read_cof_zip(data: bytes) -> dict:
    """``{"cof": text, "test_values": text, "stem": "WMM2025"}`` from NCEI's
    coefficient zip. The named ``<stem>.COF`` and ``<stem>_TestValues.txt``
    must both be there; a ``WMM.COF`` beside them (NCEI ships one, to drop
    into older software) must be byte-identical to the named one."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise MagmodelError(f"not a zip: {e}") from None
    files = {Path(n).name: n for n in z.namelist() if not n.endswith("/")}
    stems = sorted(n[:-4] for n in files if n.upper().endswith(".COF") and n != "WMM.COF")
    if len(stems) != 1:
        raise MagmodelError(f"expected one named <model>.COF in the zip, found {stems or 'none'}")
    stem = stems[0]
    tv = f"{stem}_TestValues.txt"
    if tv not in files:
        raise MagmodelError(f"the zip has {stem}.COF but no {tv}")
    cof_bytes = z.read(files[f"{stem}.COF"])
    if "WMM.COF" in files and z.read(files["WMM.COF"]) != cof_bytes:
        raise MagmodelError(f"WMM.COF and {stem}.COF in the zip differ")
    try:
        return {"cof": cof_bytes.decode("ascii"),
                "test_values": z.read(files[tv]).decode("ascii"), "stem": stem}
    except UnicodeDecodeError as e:
        raise MagmodelError(f"{stem} files are not ASCII: {e}") from None


def build(data: bytes, *, url: str, retrieved: str) -> dict:
    """The ``mp-magmodel/1`` document from NCEI's coefficient zip ``data``.

    Refused (MagmodelError) when the ``.COF`` header's name disagrees with the
    zip's file names, its epoch disagrees with the year in the name, or the
    model misses any of NCEI's test values."""
    got = read_cof_zip(data)
    model = Model(got["cof"])
    named = version_of(got["stem"])
    if model.version != named:
        raise MagmodelError(f".COF header names {model.name}, the zip's files name {named}")
    year = int(_NAME.match(named).group(1))
    if model.epoch != float(year):
        raise MagmodelError(f".COF header epoch {model.epoch} disagrees with {named}")
    checks = parse_test_values(got["test_values"])
    off = sorted({c["year"] for c in checks
                  if not model.epoch <= c["year"] < model.epoch + VALID_YEARS})
    if off:
        raise MagmodelError(f"test values at {off} fall outside {named}'s validity")
    verify_checks(model, checks)
    cof = got["cof"]
    return {
        "schema": SCHEMA,
        "model": MODEL,
        "version": model.version,
        "epoch": model.epoch,
        "valid_until": model.epoch + VALID_YEARS,
        "cof": cof,
        "cof_sha256": hashlib.sha256(cof.encode("utf-8")).hexdigest(),
        "checks": checks,
        "license": LICENSE,
        "license_url": LICENSE_URL,
        "attribution": ATTRIBUTION,
        "sources": [{"url": url, "sha256": hashlib.sha256(data).hexdigest(),
                     "retrieved": retrieved}],
    }


def currency(doc: dict) -> tuple[str, str, str]:
    """(cycle, effective, expires) for a document: the model's name, and its
    validity as dates. A WMM is replaced every five years, so its pack is
    current for the model's whole life, not a short cycle."""
    return (doc["version"], year_to_date(doc["epoch"]).isoformat(),
            year_to_date(doc["valid_until"]).isoformat())


def dumps(doc: dict) -> bytes:
    """Canonical bytes: sorted keys, fixed separators, trailing newline, so the
    same inputs give the same pack."""
    return (json.dumps(doc, sort_keys=True, indent=1, separators=(",", ": "))
            + "\n").encode("utf-8")


def write(doc: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dumps(doc))
    return path
