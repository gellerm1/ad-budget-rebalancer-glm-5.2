#!/usr/bin/env python3
"""Command-line entry point for the ad budget rebalancer.

Usage
-----
    python3 -m ad_rebalancer run [--config config.json] [--dry-run]
    python3 -m ad_rebalancer schedule [--config config.json]
    python3 -m ad_rebalancer api [--config config.json] [--port 8080]
"""
from __future__ import annotations

import argparse
import sys

from ad_rebalancer import run_once, RebalanceScheduler, start_api
from ad_rebalancer.config import Config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ad_rebalancer")
    parser.add_argument("command", choices=["run", "schedule", "api"])
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--dry-run", action="store_true",
                        help="compute new budgets but do not push to DSPs")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    if args.command == "run":
        result = run_once(args.config, apply=not args.dry_run)
        print(result.text_report)
        return 0

    if args.command == "schedule":
        cfg = Config.load(args.config)
        sched = RebalanceScheduler(
            config_path=args.config,
            schedule_time=cfg.schedule_time,
            tz_name=cfg.timezone,
        )
        nxt = RebalanceScheduler.next_fire(sched.hh, sched.mm, sched.tz)
        print(f"[schedule] daily rebalance at {cfg.schedule_time} {cfg.timezone}; "
              f"next fire: {nxt.isoformat()}")
        sched.start()
        try:
            while True:
                import time
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[schedule] stopping...")
            sched.stop()
        return 0

    if args.command == "api":
        start_api(args.config, host=args.host, port=args.port)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
