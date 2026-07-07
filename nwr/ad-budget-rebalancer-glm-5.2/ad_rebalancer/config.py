"""Configuration loader for the ad budget rebalancer."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any


@dataclass
class Config:
    raw: dict[str, Any]

    @classmethod
    def load(cls, path: str = "config.json") -> "Config":
        if not os.path.exists(path):
            raise FileNotFoundError(f"config file not found: {path}")
        with open(path) as fh:
            return cls(json.load(fh))

    # section accessors ---------------------------------------------------
    def google_dbm(self) -> dict[str, Any]:
        return self.raw.get("google_dbm", {})

    def amazon_dsp(self) -> dict[str, Any]:
        return self.raw.get("amazon_dsp", {})

    def rebalancer_cfg(self) -> dict[str, Any]:
        return self.raw.get("rebalancer", {})

    # convenience ---------------------------------------------------------
    @property
    def mock_mode(self) -> bool:
        return bool(self.rebalancer_cfg().get("mock_mode", False))

    @property
    def schedule_time(self) -> str:
        return self.rebalancer_cfg().get("schedule_time", "18:00")

    @property
    def timezone(self) -> str:
        return self.rebalancer_cfg().get("timezone", "America/New_York")

    @property
    def min_line_item_budget(self) -> float:
        return float(self.rebalancer_cfg().get("min_line_item_budget", 1.0))

    @property
    def log_dir(self) -> str:
        return self.rebalancer_cfg().get("log_dir", "logs")
