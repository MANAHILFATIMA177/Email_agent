import json
import logging

from google.auth.exceptions import RefreshError

from app import agent, gmail, notify, queries
from app import rules as rules_mod
from app.config import settings
from app.models import (
    Email,
    Failure,
    SessionLocal,
    acquire_lock,
    get_state,
    init_db,
    release_lock,
    set_state,
    utcnow,
)

log = logging.getLogger(__name__)
LOCK_NAME = "triage"


def run_triage(limit: int | None = None) -> dict:
    """One pass: find new mail, classify, draft, label, notify. Safe to call from anywhere.

    Raises gmail.AuthRequired if the Google login must be redone.
    """
    limit = limit or settings.max_emails_per_run
    init_db()
    stats = {
        "processed": 0,
        "drafts": 0,
        "errors": 0,
        "discovered": 0,
        "skipped_by_rules": 0,
        "already_running": False,
    }
    if not acquire_lock(LOCK_NAME, settings.triage_lock_ttl_seconds):
        stats["already_running"] = True
        return stats

    try:
        _run(limit, stats)
        set_state("last_error", "")
    except gmail.AUTH_ERRORS as exc:
        set_state("last_error", f"Google login needs renewing: {exc}")
        raise gmail.AuthRequired(str(exc)) from exc
    except Exception as exc:
        set_state("last_error", f"{type(exc).__name__}: {exc}")
        raise
    finally:
        set_state("last_run_at", utcnow().isoformat(timespec="seconds"))
        set_state("last_run_stats", json.dumps(stats))
        release_lock(LOCK_NAME)
    return stats


def _run(limit: int, stats: dict) -> None:
    rules = rules_mod.load_rules()
    with SessionLocal() as db:
        known = {row[0] for row in db.query(Email.gmail_id).all()}
        dead = {
            row[0]
            for row in db.query(Failure.gmail_id)
            .filter(Failure.count >= settings.max_attempts_per_email)
            .all()
        }
        corrections = queries.recent_corrections(db)

        found = gmail.discover(get_state("history_id") or None, settings.bootstrap_days)
        stats["discovered"] = len(found.ids)
        todo = [i for i in found.ids if i not in known and i not in dead]
        batch = todo[:limit]
        log.info("%d new email(s) (%s sync), processing %d", len(todo), found.mode, len(batch))

        unresolved = len(todo) - len(batch)  # backlog that did not fit in this run
        for msg_id in batch:
            outcome = _process_one(db, msg_id, rules, corrections, stats)
            if outcome == "retry":
                unresolved += 1

        # Only move the Gmail bookmark forward when nothing is left behind,
        # otherwise the leftovers would never be seen again.
        if unresolved == 0 and found.history_id:
            set_state("history_id", found.history_id)


def _process_one(db, msg_id: str, rules, corrections: list[dict], stats: dict) -> str:
    """Returns "done", "gone" (deleted in Gmail) or "retry" (failed, will try again later)."""
    try:
        em = gmail.fetch_email(msg_id)
        if em is None:
            return "gone"

        result = rules_mod.pre_classify(em, rules)
        if result is not None:
            stats["skipped_by_rules"] += 1
        else:
            context = ""
            if em["is_reply"] and em["thread_id"]:
                try:
                    context = gmail.fetch_thread_context(em["thread_id"], em["id"])
                except Exception:  # context is a bonus, never a reason to fail
                    log.warning("Could not load thread context for %s", msg_id)
            result = agent.analyze_email(
                em,
                hints=rules_mod.hints(em, rules),
                thread_context=context,
                corrections=corrections,
            )
            result = rules_mod.post_adjust(result, em, rules)

        draft_id = None
        if result.category in ("urgent", "needs_reply") and result.draft_reply.strip():
            draft_id = gmail.create_draft(em, result.draft_reply)
            stats["drafts"] += 1

        row = Email(
            gmail_id=em["id"],
            thread_id=em["thread_id"],
            sender=em["from"],
            subject=em["subject"],
            category=result.category,
            urgency=result.urgency,
            summary=result.summary,
            draft_id=draft_id,
        )
        db.add(row)
        db.commit()
        stats["processed"] += 1
    except gmail.AUTH_ERRORS:
        db.rollback()
        raise  # no point continuing: every next call would fail too
    except Exception as exc:
        db.rollback()
        stats["errors"] += 1
        _record_failure(db, msg_id, exc)
        log.exception("Email failed: %s", msg_id)
        return "retry"

    # Everything below is best-effort: the email is already safely stored.
    try:
        gmail.set_ai_label(em["id"], result.category)
    except gmail.AUTH_ERRORS:
        raise
    except Exception:
        log.exception("Could not label %s", msg_id)

    if notify.enabled() and notify.should_notify(result.category, result.urgency):
        if notify.send(
            notify.format_email(em["from"], em["subject"], result.category, result.urgency, result.summary)
        ):
            row.notified = True
            db.commit()
    return "done"


def _record_failure(db, msg_id: str, exc: Exception) -> None:
    f = db.get(Failure, msg_id)
    if f is None:
        f = Failure(gmail_id=msg_id, count=0)
        db.add(f)
    f.count += 1
    f.last_error = f"{type(exc).__name__}: {exc}"[:500]
    f.updated_at = utcnow()
    db.commit()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(run_triage())
