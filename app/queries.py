"""Database queries shared by the REST API and the MCP server (one source of truth)."""

import json
import logging
from datetime import timedelta

from sqlalchemy import func, or_

from app import gmail
from app.config import settings
from app.models import Email, SessionLocal, get_state, utcnow
from app.schemas import EmailOut

log = logging.getLogger(__name__)


def to_out(e: Email) -> EmailOut:
    return EmailOut(
        id=e.id,
        gmail_id=e.gmail_id,
        sender=e.sender,
        subject=e.subject,
        category=e.effective_category,
        ai_category=e.category,
        corrected=e.user_category is not None,
        urgency=e.urgency,
        summary=e.summary,
        draft_id=e.draft_id,
        processed_at=e.processed_at,
    )


_effective = func.coalesce(Email.user_category, Email.category)


def list_emails(category: str | None = None, min_urgency: int = 1, limit: int = 50) -> list[EmailOut]:
    with SessionLocal() as db:
        q = db.query(Email).filter(Email.urgency >= min_urgency)
        if category:
            q = q.filter(_effective == category)
        return [to_out(e) for e in q.order_by(Email.processed_at.desc()).limit(limit).all()]


def get_email(email_id: int) -> Email | None:
    with SessionLocal() as db:
        return db.get(Email, email_id)


def digest(hours: int = 24) -> list[EmailOut]:
    since = utcnow() - timedelta(hours=hours)
    with SessionLocal() as db:
        rows = (
            db.query(Email)
            .filter(Email.processed_at >= since, _effective != "ignore")
            .order_by(Email.urgency.desc(), Email.processed_at.desc())
            .all()
        )
        return [to_out(e) for e in rows]


def search(query: str, limit: int = 20) -> list[EmailOut]:
    like = f"%{query.strip()}%"
    with SessionLocal() as db:
        rows = (
            db.query(Email)
            .filter(
                or_(
                    Email.subject.ilike(like),
                    Email.sender.ilike(like),
                    Email.summary.ilike(like),
                )
            )
            .order_by(Email.processed_at.desc())
            .limit(limit)
            .all()
        )
        return [to_out(e) for e in rows]


def correct_category(email_id: int, category: str) -> EmailOut | None:
    """Record your correction (it becomes a learning example) and fix the Gmail label."""
    with SessionLocal() as db:
        e = db.get(Email, email_id)
        if e is None:
            return None
        e.user_category = category
        e.corrected_at = utcnow()
        db.commit()
        gmail_id = e.gmail_id
        out = to_out(e)
    try:
        gmail.set_ai_label(gmail_id, category)
    except Exception:  # the correction is saved even if Gmail is unreachable right now
        log.exception("Could not relabel %s", gmail_id)
    return out


def recent_corrections(db, n: int = 5) -> list[dict]:
    rows = (
        db.query(Email)
        .filter(Email.user_category.is_not(None), Email.user_category != Email.category)
        .order_by(Email.corrected_at.desc())
        .limit(n)
        .all()
    )
    return [
        {
            "sender": r.sender,
            "subject": r.subject,
            "ai_category": r.category,
            "user_category": r.user_category,
        }
        for r in rows
    ]


def status() -> dict:
    with SessionLocal() as db:
        total = db.query(func.count(Email.id)).scalar() or 0
        by_cat = dict(db.query(_effective, func.count(Email.id)).group_by(_effective).all())
    stats_raw = get_state("last_run_stats")
    return {
        "last_run_at_utc": get_state("last_run_at") or None,
        "last_run_stats": json.loads(stats_raw) if stats_raw else None,
        "last_error": get_state("last_error") or None,
        "emails_processed_total": total,
        "by_category": by_cat,
        "poll_interval_minutes": settings.poll_interval_minutes,
        "scheduler_enabled": settings.enable_scheduler,
        "model": settings.gemini_model,
    }
