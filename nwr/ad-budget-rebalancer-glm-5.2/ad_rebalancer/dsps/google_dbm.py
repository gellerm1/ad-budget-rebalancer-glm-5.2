"""Google DoubleClick Bid Manager (Display & Video 360) adapter.

The real DV360 API exposes Line Items under Insertion Orders under Campaigns.
For the purposes of this rebalancer we flatten Insertion-Order + Line-Item
into the normalized :class:`LineItem` model. The adapter is split into a
*real* client and a *mock* client so the application can run end-to-end
without live credentials (see ``config.json -> rebalancer.mock_mode``).
"""
from __future__ import annotations

import json
import os
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from ..models import Campaign, LineItem
from .base import DSPClient, DSPError


# --------------------------------------------------------------------------- #
# Mock data — deterministic-ish fixtures so the rebalance tables are readable
# --------------------------------------------------------------------------- #
def _mock_state(now: datetime) -> list[Campaign]:
    start = now - timedelta(days=4, hours=6)
    end = now + timedelta(days=6, hours=18)
    return [
        Campaign(
            dsp="google_dbm",
            campaign_id="g-camp-1001",
            name="Q3 Prospecting - US",
            total_budget=10000.0,
            line_items=[
                LineItem(
                    dsp="google_dbm", campaign_id="g-camp-1001",
                    line_item_id="g-li-11001", name="US - Display",
                    budget=6000.0, spent=4800.0,            # over-pacing
                    start_date=start, end_date=end,
                ),
                LineItem(
                    dsp="google_dbm", campaign_id="g-camp-1001",
                    line_item_id="g-li-11002", name="US - Video",
                    budget=4000.0, spent=1800.0,            # under-pacing
                    start_date=start, end_date=end,
                ),
            ],
        ),
        Campaign(
            dsp="google_dbm",
            campaign_id="g-camp-1002",
            name="Q3 Retargeting - EU",
            total_budget=5000.0,
            line_items=[
                LineItem(
                    dsp="google_dbm", campaign_id="g-camp-1002",
                    line_item_id="g-li-12001", name="EU - Retargeting",
                    budget=5000.0, spent=1200.0,            # under-pacing
                    start_date=start, end_date=end,
                ),
            ],
        ),
    ]


class GoogleDBMClient(DSPClient):
    name = "google_dbm"

    def __init__(self, cfg: dict[str, Any], mock_mode: bool = False):
        self.advertiser_id = cfg.get("advertiser_id")
        self.partner_id = cfg.get("partner_id")
        self.api_key = cfg.get("api_key")
        self.oauth_token_ref = cfg.get("oauth_token_ref")
        self.mock_mode = mock_mode
        self._token: str | None = None

    # -- auth -------------------------------------------------------------
    def _load_token(self) -> str:
        if self.mock_mode:
            return "mock-token"
        if not self.oauth_token_ref or not os.path.exists(self.oauth_token_ref):
            raise DSPError("Google DBM OAuth token file not found")
        with open(self.oauth_token_ref) as fh:
            return json.load(fh).get("access_token", "")

    # -- reads ------------------------------------------------------------
    def list_campaigns(self) -> list[Campaign]:
        if self.mock_mode:
            return _mock_state(datetime.now(timezone.utc))
        # Real implementation would call
        #   GET https://displayvideo.googleapis.com/v2/advertisers/{id}/lineItems
        # and group the line items by campaignId. Left as a stub that surfaces
        # a clear warning so the rebalance still completes.
        raise DSPError(
            "Live Google DBM API access not configured. Set rebalancer.mock_mode=true "
            "in config.json to exercise the rebalancer with mock data."
        )

    # -- writes -----------------------------------------------------------
    def update_line_item_budget(self, line_item: LineItem, new_budget: float) -> None:
        if self.mock_mode:
            # Simulate an occasional platform-side rejection so the
            # warnings/errors table has something to show.
            if new_budget < 0:
                raise DSPError("INVALID_BUDGET: budget must be >= 0")
            if random.random() < 0.05:               # 5 % transient failure
                raise DSPError("HTTP 503: SERVICE_UNAVAILABLE (try again later)")
            line_item.budget = new_budget
            return

        if not self._token:
            self._token = self._load_token()
        # Real call:
        #   PATCH https://displayvideo.googleapis.com/v2/advertisers/{adv}/lineItems/{id}
        #   body: { "budget": { "budgetUnit": "CURRENCY", "budgetAmountMicros": ... }}
        raise DSPError(
            "Live Google DBM budget write not implemented. Configure a real "
            "DV360 service-account client to enable writes."
        )
