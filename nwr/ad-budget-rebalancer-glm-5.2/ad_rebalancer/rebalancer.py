"""Budget rebalancing algorithm.

Performance definition
-----------------------
A campaign is "performing" when it is on pace to spend its total budget in
full by the campaign end date. We assume even hourly pacing between the
start and end timestamps, so for a given line item:

    expected_spend = budget * elapsed_hours / total_hours
    pacing_ratio   = spent / expected_spend           (1.0 == on pace)

Rebalancing rules (per the requirements)
----------------------------------------
1. Within each campaign, move budget from line items that are *under* pace
   to line items that are *over* pace. Over-pacing line items are the ones
   most likely to spend their allocation in full, so giving them more budget
   helps the campaign finish on pace.
2. Across DSPs: at the campaign level, the same rule applies — campaigns
   that are under-pacing donate unused budget to campaigns that are
   over-pacing. This implements "across Demand Side Platforms".
3. The total budget distributed to the line items of a campaign must never
   exceed the campaign's total budget.
4. If two line items (or two campaigns) have the same pacing ratio and
   there is no better performer to fund, the available budget is split
   evenly between them.
5. The system never creates campaigns or line items; it only adjusts the
   ``budget`` field on existing ones. New line items added by another
   process between runs are picked up automatically because we re-read the
   full campaign state at the start of every run.

Surplus-based algorithm
-----------------------
Each line item is asked: "given what you've spent so far, what total budget
do you *need* to finish on pace?" The answer is ``needed = spent /
elapsed_share``. Anything a line item holds above that needed amount is
*surplus* — budget it cannot spend in time at its current rate. Surplus is
pooled from all under-pacers and given to over-pacers weighted by how far
over pace they are (``pacing_ratio - 1``). Over-pacers never lose budget
they need; under-pacers only release what they can't use. Ties (equal
pacing) share the pool evenly because proportional allocation with equal
weights is an even split. The same logic runs twice: Phase 1 within each
campaign (line items), Phase 2 across campaigns/DSPs (treating each
campaign's pacing ratio the same way, with total advertiser budget
conserved).

Worked example
~~~~~~~~~~~~~~
Campaign $10,000, 10-day flight, now at day 5 (50% elapsed):

    Line item | Budget | Spent | Expected@50% | Pacing | Needed     | Surplus
              |        |       |              |        | (spent/.5) |
    ----------|--------|-------|--------------|--------|------------|--------
    Display   | $6,000 | $5,000| $3,000       | 1.67   | $10,000 -> | $0
              |        |       |              | (over) | cap $6,000 |
    Video     | $4,000 | $1,000| $2,000       | 0.50   | $2,000     | $2,000
              |        |       |              | (under)|            |

Step 1 - keep what's needed:
    Display keeps $6,000 (needs $10k but only holds $6k -> keeps it all)
    Video   keeps $2,000, releases $2,000 surplus

Step 2 - redistribute the $2,000 surplus to over-pacers:
    only Display is over pace -> absorbs the full surplus
    Display $6,000 -> $8,000
    Video   $4,000 -> $2,000
    (sum still $10,000; Display was going to run out, Video to underspend)
"""
from __future__ import annotations

from datetime import datetime, timezone

from .models import Campaign, LineItem


# --------------------------------------------------------------------------- #
# Pacing helpers
# --------------------------------------------------------------------------- #
def campaign_pacing_ratio(campaign: Campaign, now: datetime) -> float:
    """1.0 == campaign is on pace to spend total_budget by end_date."""
    active = [li for li in campaign.line_items if li.is_active(now)]
    if not active:
        return 0.0
    expected = sum(li.expected_spend(now) for li in active)
    spent = sum(li.spent for li in active)
    if expected <= 0:
        return 0.0
    return spent / expected


def _elapsed_share(li: LineItem, now: datetime) -> float:
    """Fraction of the line-item flight that has elapsed (0..1)."""
    total = (li.end_date - li.start_date).total_seconds()
    if total <= 0:
        return 1.0
    elapsed = (min(now, li.end_date) - li.start_date).total_seconds()
    return min(max(elapsed / total, 0.0), 1.0)


def _needed_budget(li: LineItem, now: datetime) -> float:
    """Budget the line item needs to finish on pace, given spend so far.

    ``needed = spent / elapsed_share``. If the line item has spent nothing
    yet, its needed budget is 0 (it has nothing at risk). We clamp to the
    current budget so an over-pacer's "needed" figure never exceeds what
    it already has — over-pacers are funded from the surplus pool, not by
    inflating their own requirement.
    """
    share = _elapsed_share(li, now)
    if share <= 0:
        return 0.0
    return max(li.spent / share, 0.0)


# --------------------------------------------------------------------------- #
# Core redistribution primitive
# --------------------------------------------------------------------------- #
def _redistribute_by_surplus(
    items: list[LineItem],
    pool_budget: float,
    now: datetime,
    min_budget: float,
) -> None:
    """Set ``new_budget`` on each item using the surplus algorithm.

    ``pool_budget`` is the total budget available to this group of items
    (a campaign's budget for the within-campaign phase, or the advertiser
    total for the cross-campaign phase). The sum of ``new_budget`` will
    equal ``pool_budget`` exactly (subject to cent rounding).
    """
    if not items:
        return

    # 1. Each item keeps the budget it needs to finish on pace; the rest
    #    is released as surplus. An item that has spent nothing has a
    #    needed budget of 0, so it releases everything (it's effectively
    #    under-pacing with no sunk spend).
    needed = [_needed_budget(li, now) for li in items]
    kept = [min(n, li.budget) for li, n in zip(items, needed)]
    surplus = sum(li.budget - k for li, k in zip(items, kept))
    surplus = max(surplus, 0.0)

    # The pool the items draw from is (kept + surplus) which equals the
    # original sum of budgets capped at pool_budget. Cap the total we can
    # distribute to pool_budget.
    distributable = min(sum(kept) + surplus, pool_budget)

    # 2. Identify which items are over-pacing (pacing_ratio > 1) — these
    #    are the recipients of the surplus. Under-pacers keep only `kept`.
    pacing = [li.pacing_ratio(now) for li in items]
    over_indices = [i for i, r in enumerate(pacing) if r > 1.0 + 1e-9]

    if not over_indices or surplus <= 0:
        # Nobody to fund, or nothing to release. Items keep their needed
        # budget; any leftover (because pool_budget > sum(kept)) is split
        # evenly among all items so the pool is fully distributed.
        leftover = max(pool_budget - sum(kept), 0.0)
        if leftover > 0 and items:
            even = leftover / len(items)
            kept = [k + even for k in kept]
        for li, k in zip(items, kept):
            li.new_budget = round(max(k, min_budget), 2)
        _fix_rounding(items, pool_budget, min_budget)
        return

    # 3. Distribute the surplus to over-pacers weighted by how much they
    #    are over pace. Equal pacing ratios -> equal shares.
    weights = [max(pacing[i] - 1.0, 0.0) for i in over_indices]
    if sum(weights) <= 0:
        # all "over" by an equal, tiny margin — split evenly
        extra = surplus / len(over_indices)
        for i in over_indices:
            kept[i] += extra
    else:
        for i, w in zip(over_indices, weights):
            kept[i] += surplus * (w / sum(weights))

    # 4. If pool_budget < sum(kept) (campaign has less budget than the
    #    line items currently hold), scale everyone down proportionally so
    #    the invariant holds. Floor at min_budget.
    total_kept = sum(kept)
    if total_kept > pool_budget and total_kept > 0:
        scale = pool_budget / total_kept
        kept = [max(k * scale, min_budget) for k in kept]
    # If pool_budget > sum(kept) (budget was added to the campaign since
    # the last run, or a line item was added), distribute the remainder
    # to over-pacers by weight, or evenly if none.
    leftover = pool_budget - sum(kept)
    if leftover > 0.01:
        if over_indices and sum(weights) > 0:
            for i, w in zip(over_indices, weights):
                kept[i] += leftover * (w / sum(weights))
        elif items:
            even = leftover / len(items)
            kept = [k + even for k in kept]

    for li, k in zip(items, kept):
        li.new_budget = round(max(k, min_budget), 2)
    _fix_rounding(items, pool_budget, min_budget)


def _fix_rounding(items: list[LineItem], pool_budget: float,
                  min_budget: float) -> None:
    """Adjust the largest item so sum(new_budget) == pool_budget exactly."""
    total = round(sum(li.new_budget or 0.0 for li in items), 2)
    diff = round(pool_budget - total, 2)
    if abs(diff) >= 0.01 and items:
        biggest = max(items, key=lambda li: li.new_budget or 0.0)
        biggest.new_budget = round(max((biggest.new_budget or 0.0) + diff,
                                       min_budget), 2)


# --------------------------------------------------------------------------- #
# Two-phase rebalance: (1) within campaign, (2) across campaigns/DSPs
# --------------------------------------------------------------------------- #
def rebalance(
    campaigns: list[Campaign],
    now: datetime | None = None,
    min_line_item_budget: float = 1.0,
) -> list[Campaign]:
    """Compute ``new_budget`` on every line item (and adjust campaign
    ``total_budget`` for the cross-DSP phase).

    The same LineItem objects are mutated in place so the caller can read
    both ``budget`` (before) and ``new_budget`` (after) for reporting.
    """
    now = now or datetime.now(timezone.utc)

    # Phase 1 — within each campaign.
    for camp in campaigns:
        active = [li for li in camp.line_items if li.is_active(now)]
        inactive = [li for li in camp.line_items if not li.is_active(now)]
        for li in inactive:
            li.new_budget = li.budget
        if not active:
            continue
        inactive_held = sum(li.budget for li in inactive)
        pool = max(camp.total_budget - inactive_held, 0.0)
        _redistribute_by_surplus(active, pool, now, min_line_item_budget)

    # Phase 2 — across campaigns / DSPs. Move *surplus* budget from
    # under-pacing campaigns to over-pacing campaigns, then re-run the
    # within-campaign split so the new campaign budget lands on the right
    # line items.
    _rebalance_across_campaigns(campaigns, now, min_line_item_budget)
    return campaigns


def _rebalance_across_campaigns(
    campaigns: list[Campaign],
    now: datetime,
    min_line_item_budget: float,
) -> None:
    """Move surplus budget between campaigns weighted by campaign pacing.

    Constraint: the sum of campaign ``total_budget`` values is conserved
    (no budget created or destroyed across the advertiser).
    """
    if not campaigns:
        return

    active_campaigns = [c for c in campaigns
                        if any(li.is_active(now) for li in c.line_items)]
    if not active_campaigns:
        return

    # Needed budget per campaign = what it needs to finish on pace.
    needed: list[float] = []
    for c in active_campaigns:
        active_lis = [li for li in c.line_items if li.is_active(now)]
        n = sum(max(_needed_budget(li, now), 0.0) for li in active_lis)
        needed.append(min(n, c.total_budget))
    kept = list(needed)
    surplus = max(sum(c.total_budget - k
                      for c, k in zip(active_campaigns, kept)), 0.0)

    pacing = [campaign_pacing_ratio(c, now) for c in active_campaigns]
    over = [i for i, r in enumerate(pacing) if r > 1.0 + 1e-9]

    if over and surplus > 0:
        weights = [max(pacing[i] - 1.0, 0.0) for i in over]
        wsum = sum(weights)
        if wsum <= 0:
            extra = surplus / len(over)
            for i in over:
                kept[i] += extra
        else:
            for i, w in zip(over, weights):
                kept[i] += surplus * (w / wsum)

    # Conserve total advertiser budget exactly.
    target_total = sum(c.total_budget for c in active_campaigns)
    total_kept = sum(kept)
    if total_kept > 0 and abs(total_kept - target_total) > 0.01:
        scale = target_total / total_kept
        kept = [k * scale for k in kept]

    # Apply the new campaign totals and re-split within each campaign.
    for c, new_total in zip(active_campaigns, kept):
        c.total_budget = round(new_total, 2)
        active_lis = [li for li in c.line_items if li.is_active(now)]
        if not active_lis:
            continue
        _redistribute_by_surplus(active_lis, c.total_budget, now,
                                 min_line_item_budget)
