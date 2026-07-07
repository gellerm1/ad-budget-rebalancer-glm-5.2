"""Orchestrates one rebalance run across all configured DSPs."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from .config import Config
from .dsps import AmazonDSPClient, DSPClient, DSPError, GoogleDBMClient
from .models import Campaign
from .rebalancer import rebalance
from .reporting import (
    budget_changes_table,
    errors_warnings_table,
    tables_as_csv,
)


class RebalanceResult:
    """Container for a single run's outputs (returned by ``run_once``)."""

    def __init__(self, campaigns: list[Campaign], text_report: str, now: datetime):
        self.campaigns = campaigns
        self.text_report = text_report
        self.timestamp = now

    @property
    def budget_table(self) -> str:
        return self.text_report.split("=== TABLE 2")[0].split("=== TABLE 1 ===\n", 1)[1]

    @property
    def errors_table(self) -> str:
        return self.text_report.split("=== TABLE 2 ===\n", 1)[1]


def _build_clients(cfg: Config) -> list[DSPClient]:
    mock = cfg.mock_mode
    return [
        GoogleDBMClient(cfg.google_dbm(), mock_mode=mock),
        AmazonDSPClient(cfg.amazon_dsp(), mock_mode=mock),
    ]


def run_once(config_path: str = "config.json", apply: bool = True) -> RebalanceResult:
    """Execute a single rebalance and return the rendered tables.

    Parameters
    ----------
    config_path
        Path to ``config.json``.
    apply
        When True (default) the new budgets are pushed to the DSPs. Set to
        False for a dry-run that only produces the tables.
    """
    cfg = Config.load(config_path)
    now = datetime.now(timezone.utc)

    clients = _build_clients(cfg)
    all_campaigns: list[Campaign] = []
    dsp_errors: list[tuple[str, str]] = []

    # 1. Read the normalized state from every DSP.
    for client in clients:
        try:
            all_campaigns.extend(client.list_campaigns())
        except DSPError as exc:
            dsp_errors.append((client.name, str(exc)))

    # 2. Compute new budgets.
    rebalance(all_campaigns, now=now, min_line_item_budget=cfg.min_line_item_budget)

    # 3. Push the new budgets back to each DSP (grouped by dsp).
    if apply:
        for client in clients:
            updates = [li for c in all_campaigns if c.dsp == client.name
                       for li in c.line_items]
            client.apply_budgets(updates)

    # 4. Surface any DSP-level read errors as warnings on a synthetic row.
    for dsp, msg in dsp_errors:
        for c in all_campaigns:
            if c.dsp == dsp and c.line_items:
                c.line_items[0].warning = f"DSP read failure: {msg}"
                break

    # 5. Render the two required tables.
    budget_tbl = budget_changes_table(all_campaigns, now)
    errors_tbl = errors_warnings_table(all_campaigns)
    report = (
        f"Ad Budget Rebalance Report — {now.isoformat()}\n\n"
        f"=== TABLE 1 === Budget changes across DSPs\n{budget_tbl}\n\n"
        f"=== TABLE 2 === DSP errors & warnings\n{errors_tbl}\n"
    )

    # 6. Persist the report + CSV snapshots to the log directory.
    _persist(cfg, all_campaigns, now, report)

    return RebalanceResult(all_campaigns, report, now)


def _persist(cfg: Config, campaigns: list[Campaign], now: datetime, report: str) -> None:
    log_dir = cfg.log_dir
    os.makedirs(log_dir, exist_ok=True)
    stamp = now.strftime("%Y%m%d_%H%M%S")
    with open(os.path.join(log_dir, f"rebalance_{stamp}.txt"), "w") as fh:
        fh.write(report)
    budget_csv, errors_csv = tables_as_csv(campaigns, now)
    with open(os.path.join(log_dir, f"budget_changes_{stamp}.csv"), "w") as fh:
        fh.write(budget_csv)
    with open(os.path.join(log_dir, f"errors_warnings_{stamp}.csv"), "w") as fh:
        fh.write(errors_csv)
