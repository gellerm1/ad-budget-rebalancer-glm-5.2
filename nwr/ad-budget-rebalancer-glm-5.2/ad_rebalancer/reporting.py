"""Rebalance reporting — produces the two required output tables."""
from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Iterable

from .models import Campaign


def _fmt_money(v: float | None) -> str:
    if v is None:
        return "-"
    return f"${v:,.2f}"


def _fmt_pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _fmt_change(before: float, after: float | None) -> str:
    if after is None:
        return "-"
    delta = after - before
    sign = "+" if delta >= 0 else ""
    return f"{sign}{_fmt_money(delta)}"


# --------------------------------------------------------------------------- #
# Table 1 — before / after state of campaigns & line items across DSPs
# --------------------------------------------------------------------------- #
def budget_changes_table(campaigns: Iterable[Campaign], now: datetime) -> str:
    rows: list[list[str]] = []
    header = [
        "DSP", "Campaign ID", "Campaign Name", "Campaign Budget",
        "Campaign Pacing", "Line Item ID", "Line Item Name",
        "Budget Before", "Budget After", "Change", "Spent", "Pacing",
    ]
    for c in campaigns:
        camp_pacing = _summarize_campaign_pacing(c, now)
        for li in c.line_items:
            pacing = li.pacing_ratio(now) if li.is_active(now) else 0.0
            rows.append([
                li.dsp, c.campaign_id, c.name, _fmt_money(c.total_budget),
                camp_pacing, li.line_item_id, li.name,
                _fmt_money(li.budget), _fmt_money(li.new_budget),
                _fmt_change(li.budget, li.new_budget),
                _fmt_money(li.spent), _fmt_pct(pacing),
            ])
    return _render_table(header, rows)


def _summarize_campaign_pacing(c: Campaign, now: datetime) -> str:
    active = [li for li in c.line_items if li.is_active(now)]
    if not active:
        return "n/a"
    expected = sum(li.expected_spend(now) for li in active)
    spent = sum(li.spent for li in active)
    if expected <= 0:
        return "n/a"
    return _fmt_pct(spent / expected)


# --------------------------------------------------------------------------- #
# Table 2 — errors & warnings returned by the DSPs
# --------------------------------------------------------------------------- #
def errors_warnings_table(campaigns: Iterable[Campaign]) -> str:
    header = [
        "DSP", "Campaign ID", "Line Item ID", "Line Item Name",
        "Severity", "Message",
    ]
    rows: list[list[str]] = []
    for c in campaigns:
        for li in c.line_items:
            if li.error:
                rows.append([li.dsp, c.campaign_id, li.line_item_id, li.name,
                             "ERROR", li.error])
            if li.warning:
                rows.append([li.dsp, c.campaign_id, li.line_item_id, li.name,
                             "WARNING", li.warning])
    if not rows:
        rows.append(["-", "-", "-", "-", "INFO",
                     "No errors or warnings reported by DSPs."])
    return _render_table(header, rows)


# --------------------------------------------------------------------------- #
# Shared rendering helpers (plain-text fixed-width table + CSV writer)
# --------------------------------------------------------------------------- #
def _render_table(header: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in header]
    for r in rows:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(cell))

    def fmt_row(r: list[str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r))

    sep = "  ".join("-" * w for w in widths)
    out = [fmt_row(header), sep]
    out.extend(fmt_row(r) for r in rows)
    return "\n".join(out)


def tables_as_csv(
    campaigns: Iterable[Campaign], now: datetime
) -> tuple[str, str]:
    """Return (budget_csv, errors_csv) for machine consumers."""
    return (
        _budget_changes_csv(campaigns, now),
        _errors_warnings_csv(campaigns),
    )


def _budget_changes_csv(campaigns: Iterable[Campaign], now: datetime) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["dsp", "campaign_id", "campaign_name", "campaign_budget",
                "campaign_pacing", "line_item_id", "line_item_name",
                "budget_before", "budget_after", "change",
                "spent", "pacing_ratio"])
    for c in campaigns:
        for li in c.line_items:
            pacing = li.pacing_ratio(now) if li.is_active(now) else 0.0
            w.writerow([li.dsp, c.campaign_id, c.name, c.total_budget,
                        round(_campaign_pacing(c, now), 4),
                        li.line_item_id, li.name, li.budget,
                        li.new_budget,
                        round((li.new_budget or 0) - li.budget, 2),
                        li.spent, round(pacing, 4)])
    return buf.getvalue()


def _errors_warnings_csv(campaigns: Iterable[Campaign]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["dsp", "campaign_id", "line_item_id", "line_item_name",
                "severity", "message"])
    for c in campaigns:
        for li in c.line_items:
            if li.error:
                w.writerow([li.dsp, c.campaign_id, li.line_item_id, li.name,
                            "ERROR", li.error])
            if li.warning:
                w.writerow([li.dsp, c.campaign_id, li.line_item_id, li.name,
                            "WARNING", li.warning])
    return buf.getvalue()


def _campaign_pacing(c: Campaign, now: datetime) -> float:
    active = [li for li in c.line_items if li.is_active(now)]
    if not active:
        return 0.0
    expected = sum(li.expected_spend(now) for li in active)
    spent = sum(li.spent for li in active)
    return spent / expected if expected > 0 else 0.0
