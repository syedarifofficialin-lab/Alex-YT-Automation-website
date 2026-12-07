"""Endless per-day IST scheduler matching the weekly upload timing table."""

from __future__ import annotations

import signal
import sys
import time

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from cli_daily import main as run_daily_once
from config_store import WEEKLY_UPLOAD_SCHEDULE_IST


def _run_job(day_label: str) -> None:
    print(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Starting scheduled {day_label} upload run...", flush=True)
    try:
        sys.argv = ["cli_daily.py"]
        run_daily_once()
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] Scheduled run failed: {exc}", flush=True)


def main() -> None:
    scheduler = BlockingScheduler(timezone="Asia/Kolkata")
    for day, spec in WEEKLY_UPLOAD_SCHEDULE_IST.items():
        scheduler.add_job(
            _run_job,
            CronTrigger(day_of_week=day, hour=spec["hour"], minute=spec["minute"], timezone="Asia/Kolkata"),
            args=[f"{day.upper()} ({spec['window']})"],
            id=f"yt_daily_{day}",
            replace_existing=True,
        )
        print(
            f"Scheduled {day.upper()} at {spec['hour']:02d}:{spec['minute']:02d} IST "
            f"({spec['window']}, Priority: {spec['priority']})",
            flush=True,
        )

    def _stop(signum: int, _frame: object) -> None:
        print(f"\nReceived signal {signum}. Stopping scheduler...", flush=True)
        scheduler.shutdown(wait=False)
        sys.exit(0)

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    print("Scheduler active in Asia/Kolkata (IST). Press Ctrl+C to stop manually.", flush=True)
    scheduler.start()


if __name__ == "__main__":
    main()
