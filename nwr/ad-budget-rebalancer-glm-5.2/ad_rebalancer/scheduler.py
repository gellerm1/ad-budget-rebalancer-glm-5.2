"""Scheduler and on-demand API for the ad budget rebalancer.

The scheduler fires the rebalance at the configured local time every day,
including weekends and holidays (per the requirements). It uses a simple
"sleep until next fire time" loop so no external cron dependency is
required. An optional HTTP API exposes an on-demand trigger.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from .orchestrator import run_once


# --------------------------------------------------------------------------- #
# Scheduler
# --------------------------------------------------------------------------- #
class RebalanceScheduler:
    """Run :func:`run_once` once per day at ``schedule_time`` local tz."""

    def __init__(self, config_path: str = "config.json", schedule_time: str = "18:00",
                 tz_name: str = "America/New_York"):
        self.config_path = config_path
        self.hh, self.mm = (int(x) for x in schedule_time.split(":"))
        self.tz = ZoneInfo(tz_name)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def next_fire(hh: int, mm: int, tz: ZoneInfo, now: datetime | None = None) -> datetime:
        """Next local fire time (always tomorrow if today's already passed)."""
        now = now or datetime.now(tz)
        today_fire = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now >= today_fire:
            return today_fire + timedelta(days=1)
        return today_fire

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            now = datetime.now(self.tz)
            nxt = self.next_fire(self.hh, self.mm, self.tz, now)
            wait = (nxt - now).total_seconds()
            # wake up at most every 60s to check for stop signals
            while wait > 0 and not self._stop.is_set():
                time.sleep(min(wait, 60))
                wait = (nxt - datetime.now(self.tz)).total_seconds()
            if self._stop.is_set():
                break
            try:
                run_once(self.config_path)
            except Exception as exc:  # noqa: BLE001
                print(f"[scheduler] rebalance failed: {exc}")
            # Avoid double-fire if the run finishes within the same minute.
            time.sleep(60)


# --------------------------------------------------------------------------- #
# On-demand HTTP API (stdlib only)
# --------------------------------------------------------------------------- #
def start_api(config_path: str = "config.json", host: str = "127.0.0.1",
              port: int = 8080) -> None:
    """Start a tiny stdlib HTTP server exposing:

        POST /rebalance        -> trigger a rebalance run, returns the report
        GET  /health           -> liveness probe
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str = "text/plain") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                self._send(200, b"ok")
            else:
                self._send(404, b"not found")

        def do_POST(self):  # noqa: N802
            if self.path == "/rebalance":
                try:
                    result = run_once(config_path)
                    self._send(200, result.text_report.encode())
                except Exception as exc:  # noqa: BLE001
                    self._send(500, f"rebalance failed: {exc}".encode())
            else:
                self._send(404, b"not found")

        def log_message(self, fmt, *args):  # silence default logging
            pass

    server = HTTPServer((host, port), Handler)
    print(f"[api] listening on http://{host}:{port}  (POST /rebalance)")
    server.serve_forever()
