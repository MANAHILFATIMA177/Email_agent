"""The part that removes "run it every time": jobs that fire on their own."""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app import gmail, notify, queries
from app.config import settings
from app.models import get_state, set_state, utcnow
from app.triage import run_triage

log = logging.getLogger(__name__)


def _alert_once(key: str, text: str, every_hours: int = 12) -> None:
    """Tell the owner about a problem, but not on every 5-minute tick."""
    last = get_state(f"alert:{key}")
    if last and utcnow() - datetime.fromisoformat(last) < timedelta(hours=every_hours):
        return
    set_state(f"alert:{key}", utcnow().isoformat(timespec="seconds"))
    notify.send(text)


def triage_job() -> None:
    try:
        stats = run_triage()
        if stats["processed"] or stats["errors"]:
            log.info("Triage run: %s", stats)
    except gmail.AUTH_ERRORS as exc:
        log.error("Google login needs renewing: %s", exc)
        _alert_once(
            "auth",
            "Email agent: Google login expired. Run `python -m app.gmail auth` on the "
            "machine where the agent lives, then it resumes by itself.",
        )
    except Exception:
        # Network blips etc. The next tick simply tries again.
        log.exception("Scheduled triage failed")


def digest_job() -> None:
    try:
        rows = [r.model_dump() for r in queries.digest(24)]
        notify.send(notify.format_digest(rows))
    except Exception:
        log.exception("Digest job failed")


def build_scheduler() -> BackgroundScheduler:
    tz = ZoneInfo(settings.timezone)
    sched = BackgroundScheduler(
        timezone=tz,
        job_defaults={
            "coalesce": True,  # if the PC slept, run once, not once per missed tick
            "max_instances": 1,  # never two triage jobs at the same time
            "misfire_grace_time": 600,
        },
    )
    sched.add_job(
        triage_job,
        "interval",
        minutes=settings.poll_interval_minutes,
        id="triage",
        next_run_time=datetime.now(tz) + timedelta(seconds=5),
    )
    if 0 <= settings.digest_hour <= 23 and notify.enabled():
        sched.add_job(digest_job, CronTrigger(hour=settings.digest_hour, minute=0, timezone=tz), id="digest")
    return sched
