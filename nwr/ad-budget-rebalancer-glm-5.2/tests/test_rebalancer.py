"""Tests for the rebalancing algorithm and reporting."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

# Make the package importable when running from the repo root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ad_rebalancer.models import Campaign, LineItem
from ad_rebalancer.rebalancer import rebalance, campaign_pacing_ratio
from ad_rebalancer.reporting import budget_changes_table, errors_warnings_table


def _now():
    return datetime(2026, 7, 7, 18, 0, tzinfo=timezone.utc)


def _li(camp_id, li_id, budget, spent, dsp="google_dbm",
        start=None, end=None, name=None):
    now = _now()
    return LineItem(
        dsp=dsp, campaign_id=camp_id, line_item_id=li_id,
        name=name or li_id, budget=budget, spent=spent,
        start_date=start or now - timedelta(days=4),
        end_date=end or now + timedelta(days=6),
    )


def _camp(camp_id, total_budget, line_items, dsp="google_dbm", name=None):
    return Campaign(
        dsp=dsp, campaign_id=camp_id, name=name or camp_id,
        total_budget=total_budget, line_items=line_items,
    )


# --------------------------------------------------------------------------- #
# Invariant: sum of line-item budgets must never exceed campaign budget
# --------------------------------------------------------------------------- #
def test_line_item_sum_never_exceeds_campaign_budget():
    camp = _camp("c1", 10000, [
        _li("c1", "l1", 6000, 5000),  # over-pacing
        _li("c1", "l2", 4000, 1000),  # under-pacing
    ])
    rebalance([camp], now=_now())
    total = sum(li.new_budget for li in camp.line_items)
    assert total <= camp.total_budget + 0.01
    assert total >= camp.total_budget - 0.01   # full budget distributed


# --------------------------------------------------------------------------- #
# Behaviour: under-pacer donates budget to over-pacer
# --------------------------------------------------------------------------- #
def test_budget_moves_from_under_to_over_pacer():
    camp = _camp("c1", 10000, [
        _li("c1", "over", 5000, spent=5000),   # over pace
        _li("c1", "under", 5000, spent=100),   # under pace
    ])
    rebalance([camp], now=_now())
    over = next(li for li in camp.line_items if li.line_item_id == "over")
    under = next(li for li in camp.line_items if li.line_item_id == "under")
    assert over.new_budget > over.budget
    assert under.new_budget < under.budget
    assert over.new_budget + under.new_budget <= camp.total_budget + 0.01


# --------------------------------------------------------------------------- #
# Requirement: tied line items (no better performer) split evenly
# --------------------------------------------------------------------------- #
def test_tied_line_items_split_evenly():
    camp = _camp("c1", 4000, [
        _li("c1", "a", 2000, spent=1000),
        _li("c1", "b", 2000, spent=1000),
    ])
    rebalance([camp], now=_now())
    a, b = camp.line_items
    assert abs(a.new_budget - b.new_budget) < 0.02
    assert abs(a.new_budget - 2000.0) < 0.02  # nothing to move


# --------------------------------------------------------------------------- #
# Requirement: another process can add a line item at any time
# --------------------------------------------------------------------------- #
def test_new_line_item_picked_up_on_next_run():
    now = _now()
    camp = _camp("c1", 10000, [
        _li("c1", "l1", 10000, spent=5000),
    ])
    rebalance([camp], now=now)
    # someone adds a new line item between runs
    camp.line_items.append(_li("c1", "l2", 0, spent=0))
    rebalance([camp], now=now)
    assert any(li.line_item_id == "l2" and li.new_budget > 0 for li in camp.line_items)
    assert sum(li.new_budget for li in camp.line_items) <= camp.total_budget + 0.01


# --------------------------------------------------------------------------- #
# Requirement: across DSPs — campaigns rebalance against each other
# --------------------------------------------------------------------------- #
def test_cross_dsp_rebalance():
    now = _now()
    g_camp = _camp("g", 10000, [_li("g", "g1", 5000, 5000)], dsp="google_dbm")
    a_camp = _camp("a", 8000, [_li("a", "a1", 8000, 100)], dsp="amazon_dsp")
    rebalance([g_camp, a_camp], now=now)
    # Google campaign over-paces, Amazon under-paces -> Google gets more budget
    assert g_camp.total_budget >= 10000 - 0.5
    # Total advertiser budget is conserved
    assert abs(g_camp.total_budget + a_camp.total_budget - 18000) < 0.5


# --------------------------------------------------------------------------- #
# Reporting: both tables are produced and contain the expected rows
# --------------------------------------------------------------------------- #
def test_reporting_tables():
    now = _now()
    camp = _camp("c1", 10000, [
        _li("c1", "l1", 6000, 5000),
        _li("c1", "l2", 4000, 1000),
    ])
    rebalance([camp], now=now)
    camp.line_items[0].error = "HTTP 503: transient"

    budget_tbl = budget_changes_table([camp], now)
    err_tbl = errors_warnings_table([camp])

    assert "TABLE 1" not in budget_tbl  # table fn returns body only
    assert "l1" in budget_tbl and "l2" in budget_tbl
    assert "Budget Before" in budget_tbl and "Budget After" in budget_tbl
    assert "HTTP 503" in err_tbl
    assert "ERROR" in err_tbl


# --------------------------------------------------------------------------- #
# Pacing helper
# --------------------------------------------------------------------------- #
def test_pacing_ratio():
    now = _now()
    li = _li("c", "l", 10000, spent=5000,
             start=now - timedelta(days=5),
             end=now + timedelta(days=5))
    # half-way through the campaign, expected spend == 5000 -> ratio 1.0
    assert abs(li.pacing_ratio(now) - 1.0) < 0.05


# --------------------------------------------------------------------------- #
# Cross-DSP budget conservation
# --------------------------------------------------------------------------- #
def test_cross_dsp_total_budget_conserved():
    now = _now()
    camps = [
        _camp("g", 10000, [_li("g", "g1", 5000, 5000)], dsp="google_dbm"),
        _camp("a", 8000,  [_li("a", "a1", 8000, 100)], dsp="amazon_dsp"),
    ]
    original_total = sum(c.total_budget for c in camps)
    rebalance(camps, now=now)
    final_total = sum(c.total_budget for c in camps)
    assert abs(final_total - original_total) < 0.02


def test_within_campaign_sum_equals_campaign_budget():
    now = _now()
    camp = _camp("c", 12000, [
        _li("c", "l1", 7000, 6000),
        _li("c", "l2", 5000, 100),
    ])
    rebalance([camp], now=now)
    total = round(sum(li.new_budget for li in camp.line_items), 2)
    assert abs(total - camp.total_budget) < 0.02
