"""Headless mode: just the scheduler, no web server.

    python -m app.worker

Handy for Windows Task Scheduler / systemd when you do not need the API or MCP over HTTP.
"""

import logging
import signal
import threading

from app.models import init_db
from app.scheduler import build_scheduler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db()
    scheduler = build_scheduler()
    scheduler.start()
    logging.getLogger(__name__).info("Worker started. Ctrl+C to stop.")

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    scheduler.shutdown(wait=False)


if __name__ == "__main__":
    main()
