# SPDX-License-Identifier: Apache-2.0
"""Upstream data sources — the FAA URLs, cycle-aware.

One place for every upstream URL so that when the FAA moves a path (it
does), there is a single edit. URLs are built from a :class:`cycles.Cycle`
so current-and-next are derived, never hard-coded.

All URLs verified live 2026-06-14:
  * NASR APT CSV   nfdc.faa.gov/webContent/28DaySub/extra/<DD_Mon_YYYY>_APT_CSV.zip
  * CIFP           aeronav.faa.gov/Upload_313-d/cifp/CIFP_<YYMMDD>.zip
  * DOF (daily)    aeronav.faa.gov/Obst_Data/DAILY_DOF_CSV.ZIP
  * VFR charts     aeronav.faa.gov/visual/<MM-DD-YYYY>/All_Files/{Sectional,Terminal}.zip
                   (verified live 2026-12-12 for 10-29-2026 and 12-24-2026)

Date formatting is locale-independent on purpose (we format month names
ourselves) so a CI runner in any locale builds the same URL.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote

from . import gnss as _gnss
from .cycles import Cycle

# Explicit English month abbreviations — do NOT use strftime('%b'); that is
# locale-dependent and would silently break URLs on a non-English runner.
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _faa_day(d: _dt.date) -> str:
    """FAA NASR 'extra' filename date stamp, e.g. 04_Sep_2025 / 11_Jun_2026."""
    return f"{d.day:02d}_{_MON[d.month - 1]}_{d.year}"


def nasr_apt_csv_url(c: Cycle) -> str:
    return (f"https://nfdc.faa.gov/webContent/28DaySub/extra/"
            f"{_faa_day(c.effective)}_APT_CSV.zip")


def nasr_navaid_csv_urls(c: Cycle) -> tuple[str, str, str, str]:
    """The four 28DaySub 'extra' zips a navaids pack is built from
    (navaids, fixes, airways, holding patterns). Same URL family as APT,
    verified live 2026-07-04 for the 11_Jun_2026 cycle; HPF verified live
    2026-11-22 for the 29_Oct_2026 cycle (docs/hpf_holds.md)."""
    base = "https://nfdc.faa.gov/webContent/28DaySub/extra/"
    day = _faa_day(c.effective)
    return (f"{base}{day}_NAV_CSV.zip",
            f"{base}{day}_FIX_CSV.zip",
            f"{base}{day}_AWY_CSV.zip",
            f"{base}{day}_HPF_CSV.zip")


def cifp_url(c: Cycle) -> str:
    return (f"https://aeronav.faa.gov/Upload_313-d/cifp/"
            f"CIFP_{c.effective:%y%m%d}.zip")


def dof_url(c: Cycle) -> str:
    # The DOF "DAILY" product is always the latest; we snapshot it on the
    # 56-day cycle boundary and tag it with that cycle for expiry purposes.
    return "https://aeronav.faa.gov/Obst_Data/DAILY_DOF_CSV.ZIP"


def vfr_chart_urls(c: Cycle) -> tuple[str, str]:
    """The whole-edition Sectional and TAC zips for one VFR edition.

    The builder does not fetch these: ``make_charts`` pulls the per-chart
    zips (:func:`vfr_chart_zip_url`) that the crop table names, so a region
    build fetches only its own charts rather than ~4 GB."""
    base = f"https://aeronav.faa.gov/visual/{c.effective:%m-%d-%Y}/All_Files/"
    return (f"{base}Sectional.zip", f"{base}Terminal.zip")


def vfr_chart_zip_url(c: Cycle, product: str, zip_stem: str) -> str:
    """One chart's zip in one VFR edition. ``product`` is ``"sectional"`` or
    ``"tac"``; ``zip_stem`` is the crop table's ``zip`` (``Denver_TAC``)."""
    folder = {"sectional": "sectional-files", "tac": "tac-files"}[product]
    return (f"https://aeronav.faa.gov/visual/{c.effective:%m-%d-%Y}/{folder}/"
            f"{quote(zip_stem)}.zip")


@dataclass(frozen=True)
class Source:
    """A cyclical dataset: how to name its pack, fetch it, and build it.

    ``url_for`` may return one URL or a tuple of URLs; multi-URL sources
    (navaids = NAV + FIX + AWY) have every archive extracted into the same
    input directory before the builder runs."""
    pack_id: str
    kind: str                       # packmeta kind
    cadence: str                    # 'airac' | 'dof' | 'vfr' | 'static' ('static':
                                     # non-cyclical, re-issued by edition tag
                                     # like terrain/water -- never fed to
                                     # cycles.current_and_next(), see
                                     # AIRSPACE_SOURCES below)
    url_for: Callable[[Cycle], "str | tuple[str, ...]"]
    builder: str                    # key into packtools.build.BUILDERS
    attribution: str
    # license/license_url: additive, machine-checkable counterpart to
    # attribution (free text) -- see packmeta.PackMeta. "" means unspecified.
    license: str = ""
    license_url: str = ""
    regions: tuple[str, ...] = ("conus",)
    # zip member to feed the builder, or "" if the archive is the input dir
    archive_member: str = ""
    implemented: bool = True        # False: registered but held, not built daily
    # The publish gate's origin label (report.ORIGINS). "" lets the report
    # default it by kind, which is wrong when one kind has sources of two
    # pedigrees: airspace is openAIP (community) or FAA CIFP (federal).
    origin: str = ""


# The cyclical sources the daily pipeline builds. Pack ids are stable and
# user-facing (they appear in the manifest and on the Pi).
# FAA sources are US Government works: no copyright attaches, so "public
# domain" isn't actually a license grant with text to cite -- license_url is
# left empty on purpose rather than pointing at something that isn't one.
_FAA_PUBLIC_DOMAIN = "LicenseRef-us-public-domain"

SOURCES: dict[str, Source] = {
    "airports-conus": Source(
        pack_id="airports-conus", kind="navdata", cadence="airac",
        url_for=nasr_apt_csv_url, builder="airports",
        # Runway profiles come from USGS 3DEP (SVSRWY2, packtools/runway_profile.py).
        attribution="FAA NASR; USGS 3DEP (public domain)",
        license=_FAA_PUBLIC_DOMAIN,
    ),
    "obstacles-conus": Source(
        pack_id="obstacles-conus", kind="obstacles", cadence="dof",
        url_for=dof_url, builder="obstacles",
        attribution="FAA DOF (public domain)",
        license=_FAA_PUBLIC_DOMAIN,
    ),
    "navaids-conus": Source(
        pack_id="navaids-conus", kind="navaids", cadence="airac",
        url_for=nasr_navaid_csv_urls, builder="navaids",
        attribution="FAA NASR (public domain)",
        license=_FAA_PUBLIC_DOMAIN,
    ),
    # Not the "cifp" pack kind: that names the pyAvTools spatial-index shape
    # VirtualVfr consumed (airports/runways/navaids only, no procedures), and
    # nothing builds it (its deferred cifp-conus source and stub builder were
    # retired with faa-cifp-data, AER-8028). "procedures" is
    # SIDs/STARs/approaches/airways from a permissive parser written for
    # this repo (packtools/arinc424.py, AER-1600/PA1).
    #
    # implemented=True (AER-1702) -- published, but not yet verified. The
    # original gate here asked for a human to spot-check a built pack's
    # procedures against real published charts without saying how, which
    # wasn't actionable. It is replaced by a better check: Bill flying this
    # pack against ForeFlight's data (which he pays for) as an independent
    # authoritative source -- a real differential on fixes, sequence,
    # altitude constraints, and airway legs, not eyeballing charts.
    # Publishing early is what makes that check possible; the pack itself
    # is still unverified until he reports back, and nothing consumes it
    # yet (PA5/AER-1604 and PA7/AER-1606, procedure lookup and selection,
    # are both backlog) so a wrong pack can't mislead anyone in the
    # meantime. Do not read this flip as "verified" -- it isn't.
    "procedures-conus": Source(
        pack_id="procedures-conus", kind="procedures", cadence="airac",
        url_for=cifp_url, builder="procedures",
        attribution="FAA CIFP (public domain)",
        license=_FAA_PUBLIC_DOMAIN,
    ),
    # Class B/C/D (UC) and special-use (UR) airspace from the same CIFP zip
    # (AER-4445/AIRSP1); builder packtools/build/airspace_cifp.py. Same kind
    # as the openAIP packs below, so one pyEfis reader serves both.
    #
    # Implemented on Bill's first-publish approval (AER-4495/AIRSP2). airspace
    # left report.UNGATED when QA accepted ASP-001..004 (AER-7394, AER-7408),
    # so the gate decides each edition. ACC-001 opens it with pyEfis's
    # airspace reader (AIRSP4b; it was exempt until AIRSP4). ASP-004 needs this
    # run's airports-conus of the same cycle (run_cyclical.AIRSPACE_REFERENCE).
    "airspace-conus": Source(
        pack_id="airspace-conus", kind="airspace", cadence="airac",
        url_for=cifp_url, builder="airspace-cifp",
        attribution="FAA CIFP (public domain)",
        license=_FAA_PUBLIC_DOMAIN,
        origin="federal",
    ),
    # The GPS almanac and active NANUs from USCG NAVCEN (RAIM1, docs/gnss.md),
    # built every day (cadence "daily"): NANUs change daily, so it is not
    # held to the AIRAC boundary (Bill, 2026-11-27). Not a fetch-and-build
    # through BUILDERS: gnss.build walks NAVCEN's NANU numbers itself, so
    # run_cyclical builds it from the kind's own builder (packtools/gnss.py).
    # url_for names the almanac only, for the plan. Global, so no regions.
    "gnss-global": Source(
        pack_id="gnss-global", kind="gnss", cadence="daily",
        url_for=lambda _c: _gnss.YUMA_URL, builder="gnss",
        attribution=_gnss.ATTRIBUTION, license=_gnss.LICENSE,
        license_url=_gnss.LICENSE_URL, regions=(),
    ),
    # FAA VFR raster charts (SECT1 brief, docs/vfr_sectional_spike.md), held
    # until SECT6 recorded the kind. Not cyclical: implemented=False keeps it
    # out of the daily run, because a region build needs most of a hosted
    # runner for half an hour. charts.yml builds and publishes it, dispatched
    # once per 56-day edition (packtools/make_charts.py, docs/charts.md).
    # Cadence "vfr", not "dof": same 56 days, opposite phase
    # (cycles.vfr_cycle). The builder emits one pack per region
    # (charts-<region>); this key names the source, not a manifest pack id.
    "charts-vfr": Source(
        pack_id="charts-vfr", kind="charts", cadence="vfr",
        url_for=vfr_chart_urls, builder="vfr-charts",
        attribution="FAA VFR Raster Charts (Sectional, TAC), AeroNav Products",
        license=_FAA_PUBLIC_DOMAIN,
        regions=("us-west", "us-central", "us-east", "us-south", "alaska"),
        implemented=False,
    ),
}


def cyclical_sources(include_deferred: bool = False) -> list[Source]:
    return [s for s in SOURCES.values() if s.implemented or include_deferred]


# --- held sources whose kind is not recorded yet (SECT2) --------------------
#
# Kept out of SOURCES on purpose: every SOURCES kind must be a recorded kind
# (packmeta.KIND_RECORDS, tests/test_kinds.py), and recording a new kind is
# Bill's call. A source registered ahead of that decision waits here, where
# neither cyclical_sources() nor any kind-keyed table can see it. When its
# kind is recorded, the entry moves into SOURCES (test_kinds fails until it
# does).
#
HELD_SOURCES: dict[str, Source] = {}


# --- openAIP airspace (AER-547) -------------------------------------------
#
# Kept out of SOURCES/cyclical_sources() on purpose: airspace is static-first
# and non-cyclical (docs/openaip_evaluation.md), and Source.cadence here
# ('static') is not a value cycles.current_and_next() understands -- feeding
# these through run_cyclical.py's CyclicalRunner would raise on the first
# cycle lookup and take the nightly cron down, the exact class of incident
# CLAUDE.md's "a new pack kind must merge before its first R2 publish" rule
# exists to prevent. Build with packtools.build.airspace.build_airspace(),
# then packtool build-pack --kind airspace, entirely by hand, until there is
# a verified automated fetch path.

# openAIP's own listing/FAQ pages sit behind a JS shell that 403s scripted
# fetches (re-confirmed 2026-08-23, see docs/openaip_evaluation.md), so the
# static per-country export URL pattern is NOT independently verified. Do not
# invent one here; download exports by hand until it is.
def openaip_static_export_url(_cycle=None) -> str:
    raise NotImplementedError(
        "openAIP's static per-country export URL pattern is unverified live "
        "-- see docs/openaip_evaluation.md 'Refresh cadence'. Download the "
        "country's GeoJSON export by hand from https://www.openaip.net/data "
        "and pass the directory straight to "
        "packtools.build.airspace.build_airspace(); do not wire this into an "
        "automated fetch until the URL is confirmed.")


OPENAIP_ATTRIBUTION = "openAIP (CC BY-NC 4.0)"
OPENAIP_LICENSE = "CC-BY-NC-4.0"
OPENAIP_LICENSE_URL = "https://creativecommons.org/licenses/by-nc/4.0/"

# Small, defensible starting set -- not all ~243 ICAO countries in one pass
# (AER-547 scope). Each entry closes a concrete gap rather than padding the
# list: Canada shares the CONUS border, the most immediate "just past the
# edge" gap every FAA-only pack in this repo leaves today; the UK/Germany/
# France are the largest GA communities europe_coverage.md already flagged
# as the demand signal for going past CONUS at all.
OPENAIP_COUNTRIES: dict[str, str] = {
    "ca": "Canada",
    "gb": "United Kingdom",
    "de": "Germany",
    "fr": "France",
}


def openaip_airspace_sources(countries: dict[str, str] | None = None) -> dict[str, Source]:
    """One Source per country. The repetition across countries is data (a
    code), not structure, so a generator replaces what would otherwise be a
    hand-written Source literal per country -- see AER-547's own steer to
    "prefer deleting the repetition"."""
    countries = OPENAIP_COUNTRIES if countries is None else countries
    return {
        f"airspace-{cc}": Source(
            pack_id=f"airspace-{cc}", kind="airspace", cadence="static",
            url_for=openaip_static_export_url, builder="airspace",
            attribution=OPENAIP_ATTRIBUTION,
            license=OPENAIP_LICENSE, license_url=OPENAIP_LICENSE_URL,
            regions=(cc,),
            # Not deferred for a licensing/tooling reason (cf. CIFP) -- the
            # fetch URL simply isn't verified yet. Never reached through
            # cyclical_sources() regardless; see module note above.
            implemented=False,
        )
        for cc in countries
    }


#: Registered per-country airspace sources. Deliberately separate from
#: SOURCES -- see the module note above.
AIRSPACE_SOURCES: dict[str, Source] = openaip_airspace_sources()


# --------------------------------------------------------------------------
# Licenses for the non-cyclical (one-off / dispatch-built) data sources, which
# have no Source entry above. Same convention: `license` is the short
# machine-checkable tag, `license_url` the canonical text (docs/LICENSE-AUDIT.md).

OSM_LICENSE = "ODbL-1.0"
OSM_LICENSE_URL = "https://opendatacommons.org/licenses/odbl/1-0/"
# Copernicus DEM has no SPDX id; this LicenseRef names the ESA licence for the
# free-and-open GLO-30 instance, which the URL is the text of.
COPERNICUS_DEM_LICENSE = "LicenseRef-copernicus-dem-glo30"
COPERNICUS_DEM_LICENSE_URL = ("https://documentation.dataspace.copernicus.eu/APIs/"
                              "SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf")
# OurAirports: "All data is released to the Public Domain" (ourairports.com/data).
# A dedication rather than a US Government work, hence not _FAA_PUBLIC_DOMAIN.
OURAIRPORTS_LICENSE = "LicenseRef-public-domain"
OURAIRPORTS_LICENSE_URL = "https://ourairports.com/data/"

#: Attribution prefix -> (license, license_url). The attribution string is the
#: per-pack record of which upstream a pack came from, so it is what a blank
#: license is recovered from (backfill_licenses). First match wins.
LICENSE_BY_ATTRIBUTION: tuple[tuple[str, str, str], ...] = (
    ("FAA ", _FAA_PUBLIC_DOMAIN, ""),
    ("OurAirports", OURAIRPORTS_LICENSE, OURAIRPORTS_LICENSE_URL),
    ("Copernicus", COPERNICUS_DEM_LICENSE, COPERNICUS_DEM_LICENSE_URL),
    ("OpenStreetMap", OSM_LICENSE, OSM_LICENSE_URL),
    (OPENAIP_ATTRIBUTION, OPENAIP_LICENSE, OPENAIP_LICENSE_URL),
)


def license_for_attribution(attribution: str) -> tuple[str, str] | None:
    """(license, license_url) for a pack's attribution, or None if no known
    upstream matches -- never a guess."""
    for prefix, lic, url in LICENSE_BY_ATTRIBUTION:
        if attribution.startswith(prefix):
            return lic, url
    return None
