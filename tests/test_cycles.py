# SPDX-License-Identifier: Apache-2.0
"""Cycle arithmetic — pinned against known FAA dates.

The anchor 2024-04-18 == AIRAC 2404 is confirmed against FAA CIFP filenames
and the published AIRAC schedule. These pins guard the whole 28-day grid.
"""

import datetime as dt

import pytest

from packtools import cycles


def D(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


# (effective date, expected AIRAC id) pairs from the published schedule.
AIRAC_PINS = [
    ("2024-01-25", "2401"),
    ("2024-04-18", "2404"),   # the anchor
    ("2026-01-22", "2601"),
    ("2026-05-14", "2605"),   # the local NASR data on this machine
    ("2026-06-11", "2606"),
    ("2026-07-09", "2607"),
]


@pytest.mark.parametrize("eff,expected", AIRAC_PINS)
def test_airac_id(eff, expected):
    assert cycles.airac_id(D(eff)) == expected


def test_airac_grid_is_28_day_spaced():
    a = cycles.airac_effective_on_or_before(D("2026-06-11"))
    b = cycles.airac_effective_on_or_before(D("2026-06-10"))  # day before rollover
    assert a == D("2026-06-11")
    assert (a - b).days == 28


def test_airac_effective_on_boundary_is_inclusive():
    # On an effective date, that cycle is current (not the previous one).
    assert cycles.airac_effective_on_or_before(D("2026-06-11")) == D("2026-06-11")


def test_airac_cycle_current_and_window():
    c = cycles.airac_cycle(D("2026-06-14"))   # "today" per session context
    assert c.cycle == "2606"
    assert c.effective == D("2026-06-11")
    assert c.expires == D("2026-07-09")
    assert c.covers(D("2026-06-14"))
    assert c.covers(D("2026-06-11"))          # inclusive lower bound
    assert not c.covers(D("2026-07-09"))      # exclusive upper bound


def test_current_and_next_airac_are_contiguous():
    cur, nxt = cycles.current_and_next("airac", today=D("2026-06-14"))
    assert cur.cycle == "2606"
    assert nxt.cycle == "2607"
    assert cur.expires == nxt.effective       # seamless rollover


def test_dof_is_56_day_and_aligned_to_airac_grid():
    cur, nxt = cycles.current_and_next("dof", today=D("2026-06-14"))
    assert (cur.expires - cur.effective).days == 56
    assert (nxt.effective - cur.effective).days == 56
    # DOF effective dates land on the AIRAC grid.
    assert cur.effective == cycles.airac_effective_on_or_before(cur.effective)


def test_unknown_kind_raises():
    with pytest.raises(ValueError):
        cycles.current_and_next("bogus", today=D("2026-06-14"))


def test_matches_legacy_faa_cifp_logic():
    """Reproduce faa-cifp-data/download.py's result for a sample date and
    confirm our clean reimplementation agrees."""
    today = D("2026-06-14")
    start = dt.date(2024, 4, 18)
    interval = 28
    days_diff = (start - today).days
    remainder = days_diff % interval
    legacy_current = today - dt.timedelta(days=interval - remainder)
    legacy_next = today + dt.timedelta(days=remainder)
    cur, nxt = cycles.current_and_next("airac", today=today)
    assert cur.effective == legacy_current
    assert nxt.effective == legacy_next


# --- VFR charts (SECT2) ---------------------------------------------------
# The two FAA VFR editions live on 2026-12-12 (aeronav.faa.gov/visual/
# 10-29-2026/ and 12-24-2026/, both answering 200). Next due 2027-02-18.

@pytest.mark.parametrize("day,eff,cycle_id,expires", [
    ("2026-10-29", "2026-10-29", "261029", "2026-12-24"),   # the anchor
    ("2026-12-12", "2026-10-29", "261029", "2026-12-24"),
    ("2026-12-23", "2026-10-29", "261029", "2026-12-24"),   # last day
    ("2026-12-24", "2026-12-24", "261224", "2027-02-18"),   # rollover
    ("2026-10-28", "2026-09-03", "260903", "2026-10-29"),   # day before anchor
])
def test_vfr_cycle_pinned_to_live_editions(day, eff, cycle_id, expires):
    c = cycles.vfr_cycle(D(day))
    assert (c.cycle, c.effective, c.expires) == (cycle_id, D(eff), D(expires))


def test_current_and_next_vfr_gives_both_live_editions():
    cur, nxt = cycles.current_and_next("vfr", today=D("2026-12-12"))
    assert (cur.cycle, nxt.cycle) == ("261029", "261224")
    assert cur.expires == nxt.effective


def test_vfr_editions_fall_on_airac_dates():
    for eff in ("2026-10-29", "2026-12-24"):
        assert cycles.airac_id(D(eff)) in ("2611", "2613")
        assert cycles.airac_effective_on_or_before(D(eff)) == D(eff)


@pytest.mark.parametrize("edition", ["2026-10-29", "2026-12-24"])
def test_dof_cycle_would_misdate_vfr_editions(edition):
    # Same 56 days, opposite phase: dof_cycle() would date and expire every
    # chart pack 28 days early (docs/vfr_sectional_spike.md §3.2).
    dof, vfr = cycles.dof_cycle(D(edition)), cycles.vfr_cycle(D(edition))
    assert dof.effective != vfr.effective
    assert (vfr.effective - dof.effective).days == 28
    assert (vfr.expires - dof.expires).days == 28


def test_daily_cycle_is_the_build_date_current_for_14_days():
    # gnss (RAIM1b): build-pack and run_cyclical both date the pack this way.
    cur, nxt = cycles.current_and_next("daily", today=D("2026-12-31"))
    assert (cur.cycle, cur.effective, cur.expires) == ("261231", D("2026-12-31"), D("2027-01-14"))
    assert nxt.cycle == "270101"
    assert cycles.DAILY_VALID_DAYS == 14
