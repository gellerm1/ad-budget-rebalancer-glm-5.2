# Ad Budget Rebalancer

Rebalances ad campaign budgets across **Google DoubleClick Bid Manager**
(Display & Video 360) and **Amazon DSP** so that budget flows from
under-pacing line items to over-pacing ones — both within a campaign and
across DSPs at the campaign level.

## Model

- An **ad campaign** has a `total_budget` and 1 or more **line items**.
- The sum of line-item budgets must never exceed the campaign budget.
- The system normalizes both DSPs into a single `Campaign` / `LineItem`
  shape (see `ad_rebalancer/models.py`).
- The system never creates campaigns or line items; it only adjusts the
  `budget` field on existing ones. Line items added by another person or
  process between runs are picked up automatically because the full state
  is re-read at the start of every run.

## Performance definition

A line item is *on pace* when its spend tracks even hourly pacing from
`start_date` to `end_date`:

```
expected_spend = budget * elapsed_hours / total_hours
pacing_ratio   = spent / expected_spend      (1.0 == on pace)
```

The rebalancer moves budget from line items with `pacing_ratio < 1` to
line items with `pacing_ratio > 1`, weighted by pacing ratio. When two
line items tie and there is no better performer, budget is split evenly
(the proportional allocator naturally does this).

## Running

```bash
# one-shot rebalance (writes the two tables to stdout and to logs/)
python3 -m ad_rebalancer run --config config.json

# dry run — compute new budgets but don't push to DSPs
python3 -m ad_rebalancer run --dry-run

# daily scheduler — fires at config.rebalancer.schedule_time (default 18:00)
# every day, including weekends and holidays
python3 -m ad_rebalancer schedule

# on-demand HTTP API — POST /rebalance to trigger a run
python3 -m ad_rebalancer api --port 8080
```

> Note: use `python3` (not `python`) — the app targets Python 3.9+ and
> many systems do not ship a `python` shim.

## Configuration

All DSP credentials live in `config.json` (see the shipped template). The
`rebalancer.mock_mode` flag lets the app run end-to-end with deterministic
mock data so the two output tables can be inspected without live API
access. To enable live API access, drop your OAuth token files at the
paths referenced by `oauth_token_ref` and implement the real REST calls
in `ad_rebalancer/dsps/*.py` (the stubs raise `DSPError` with a clear
message until you do).

## Output

Every run prints / persists two tables:

1. **Budget changes table** — before & after state of every campaign and
   line item across both DSPs, highlighting the budget delta, spend, and
   pacing ratio.
2. **Errors & warnings table** — any errors or warnings returned by the
   DSPs while processing the budget-update requests (e.g. rate limits,
   invalid budgets, auth failures).

Text + CSV snapshots are written to `logs/` for each run.
