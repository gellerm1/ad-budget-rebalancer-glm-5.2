"""Normalized data model shared across all Demand Side Platforms."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional


@dataclass
class LineItem:
    """A single line item within an ad campaign (normalized across DSPs)."""

    dsp: str
    campaign_id: str
    line_item_id: str
    name: str
    budget: float                       # current budget allocated to this line item
    spent: float                        # spend to date
    start_date: datetime
    end_date: datetime
    status: str = "ACTIVE"             # ACTIVE / PAUSED / ENDED
    new_budget: Optional[float] = None  # filled in by the rebalancer
    error: Optional[str] = None         # filled in if the DSP rejects the update
    warning: Optional[str] = None       # filled in if the DSP flags a warning

    # ---- pacing helpers -------------------------------------------------
    def expected_spend(self, now: datetime) -> float:
        """Even pacing: budget should be spent linearly across the campaign."""
        total_hours = max(
            (self.end_date - self.start_date).total_seconds() / 3600.0, 1e-9
        )
        elapsed_hours = max(
            (min(now, self.end_date) - self.start_date).total_seconds() / 3600.0, 0.0
        )
        share = min(max(elapsed_hours / total_hours, 0.0), 1.0)
        return self.budget * share

    def pacing_ratio(self, now: datetime) -> float:
        """1.0 == on pace. >1 over-pacing, <1 under-pacing."""
        expected = self.expected_spend(now)
        if expected <= 0:
            return 0.0
        return self.spent / expected

    def is_active(self, now: datetime) -> bool:
        if self.status.upper() not in {"ACTIVE", "LIVE"}:
            return False
        return self.start_date <= now <= self.end_date

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("start_date", "end_date"):
            d[k] = d[k].isoformat()
        return d


@dataclass
class Campaign:
    """An ad campaign with one or more line items (normalized across DSPs)."""

    dsp: str
    campaign_id: str
    name: str
    total_budget: float                 # campaign-level budget cap
    line_items: list[LineItem] = field(default_factory=list)

    def current_line_item_budget_sum(self) -> float:
        return sum(li.budget for li in self.line_items)

    def total_spent(self) -> float:
        return sum(li.spent for li in self.line_items)

    def available_budget(self) -> float:
        """Budget that can still be distributed to line items."""
        return self.total_budget - self.current_line_item_budget_sum()
