"""Demand Side Platform adapter interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Iterable

from ..models import Campaign, LineItem


class DSPError(Exception):
    """Raised when a DSP returns an error that should be logged, not raised."""


class DSPClient(ABC):
    """Common interface every DSP adapter implements.

    The rebalancer only ever talks to a DSP through this interface so that the
    Google DoubleClick Bid Manager and Amazon DSP APIs are normalized into the
    same shape (see :class:`ad_rebalancer.models.Campaign`).
    """

    name: str = "base"

    @abstractmethod
    def list_campaigns(self) -> list[Campaign]:
        """Return every active campaign owned by the configured advertiser."""

    @abstractmethod
    def update_line_item_budget(self, line_item: LineItem, new_budget: float) -> None:
        """Push a new budget to a single line item.

        Implementations should raise :class:`DSPError` when the platform
        rejects the request so the caller can record it in the warnings /
        errors table instead of aborting the whole rebalance.
        """

    # convenience helper used by both adapters
    def apply_budgets(self, updates: Iterable[LineItem]) -> None:
        for li in updates:
            if li.new_budget is None or li.new_budget == li.budget:
                continue
            try:
                self.update_line_item_budget(li, float(li.new_budget))
            except DSPError as exc:
                li.error = str(exc)
