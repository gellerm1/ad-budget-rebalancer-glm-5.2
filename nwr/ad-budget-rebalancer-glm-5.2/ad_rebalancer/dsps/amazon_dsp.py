"""Amazon DSP adapter.

Amazon DSP exposes campaigns and line items via the Amazon Advertising API
(TGDP / DSP endpoints). As with the Google adapter we normalize into the
shared model and provide a mock mode for end-to-end runs without live creds.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Any

from ..models import Campaign, LineItem
from .base import DSPClient, DSPError


def _mock_state(now: datetime) -> list[Campaign]:
    start = now - timedelta(days=3, hours=12)
    end = now + timedelta(days=7, hours=12)
    return [
        Campaign(
            dsp="amazon_dsp",
            campaign_id="a-camp-2001",
            name="Q3 ATD - Display",
            total_budget=8000.0,
            line_items=[
                LineItem(
                    dsp="amazon_dsp", campaign_id="a-camp-2001",
                    line_item_id="a-li-21001", name="ATD - DSP Display",
                    budget=3000.0, spent=900.0,              # under-pacing
                    start_date=start, end_date=end,
                ),
                LineItem(
                    dsp="amazon_dsp", campaign_id="a-camp-2001",
                    line_item_id="a-li-21002", name="ATD - DSP Video",
                    budget=5000.0, spent=3200.0,             # over-pacing
                    start_date=start, end_date=end,
                ),
            ],
        ),
        Campaign(
            dsp="amazon_dsp",
            campaign_id="a-camp-2002",
            name="Q3 Sponsored Brands Boost",
            total_budget=4000.0,
            line_items=[
                LineItem(
                    dsp="amazon_dsp", campaign_id="a-camp-2002",
                    line_item_id="a-li-22001", name="SB Boost A",
                    budget=2000.0, spent=1000.0,             # tied
                    start_date=start, end_date=end,
                ),
                LineItem(
                    dsp="amazon_dsp", campaign_id="a-camp-2002",
                    line_item_id="a-li-22002", name="SB Boost B",
                    budget=2000.0, spent=1000.0,             # tied
                    start_date=start, end_date=end,
                ),
            ],
        ),
    ]


class AmazonDSPClient(DSPClient):
    name = "amazon_dsp"

    def __init__(self, cfg: dict[str, Any], mock_mode: bool = False):
        self.advertiser_id = cfg.get("advertiser_id")
        self.api_key = cfg.get("api_key")
        self.oauth_token_ref = cfg.get("oauth_token_ref")
        self.region = cfg.get("region", "NA")
        self.mock_mode = mock_mode
        self._token: str | None = None

    def _load_token(self) -> str:
        if self.mock_mode:
            return "mock-token"
        import json, os
        if not self.oauth_token_ref or not os.path.exists(self.oauth_token_ref):
            raise DSPError("Amazon DSP OAuth token file not found")
        with open(self.oauth_token_ref) as fh:
            return json.load(fh).get("access_token", "")

    def list_campaigns(self) -> list[Campaign]:
        if self.mock_mode:
            return _mock_state(datetime.now(timezone.utc))
        raise DSPError(
            "Live Amazon DSP API access not configured. Set rebalancer.mock_mode=true "
            "in config.json to exercise the rebalancer with mock data."
        )

    def update_line_item_budget(self, line_item: LineItem, new_budget: float) -> None:
        if self.mock_mode:
            if new_budget < 0:
                raise DSPError("INVALID_BUDGET: budget must be >= 0")
            if random.random() < 0.05:
                raise DSPError("HTTP 429: TOO_MANY_REQUESTS (rate limited)")
            line_item.budget = new_budget
            return

        if not self._token:
            self._token = self._load_token()
        raise DSPError(
            "Live Amazon DSP budget write not implemented. Configure a real "
            "Amazon Advertising API client to enable writes."
        )
