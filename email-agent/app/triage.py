import logging
import time
from email.utils import parseaddr

from app import agent, gmail
from app.config import settings
from app.models import Email, SessionLocal, init_db

log = logging.getLogger(__name__)
MAX_CONSECUTIVE_ERRORS = 3  # lagatar itni ghaltiyan hon to run rok do

# In naamon wale senders automated hote hain, unhein reply draft karna bekaar hai
AUTOMATED_MARKERS = (
    "noreply", "no-reply", "donotreply", "do-not-reply",
    "notifications", "invitations", "newsletter", "mailer-daemon",
)


def _is_automated(sender: str) -> bool:
    address = parseaddr(sender or "")[1].lower()
    return any(marker in address for marker in AUTOMATED_MARKERS)


def run_triage(limit: int | None = None) -> dict:
    limit = limit or settings.max_emails_per_run
    init_db()
    stats = {"processed": 0, "drafts": 0, "errors": 0}
    consecutive_errors = 0

    with SessionLocal() as db:
        known = {row[0] for row in db.query(Email.gmail_id).all()}
        emails = gmail.fetch_new_emails(limit, known, settings.gmail_query)
        log.info("%d nayi emails mili", len(emails))

        for i, em in enumerate(emails):
            try:
                result = agent.analyze_email(em)

                draft_id = None
                if (
                    result.category in ("urgent", "needs_reply")
                    and result.draft_reply.strip()
                    and not _is_automated(em["from"])
                ):
                    draft_id = gmail.create_draft(em, result.draft_reply)
                    stats["drafts"] += 1

                db.add(
                    Email(
                        gmail_id=em["id"],
                        thread_id=em["thread_id"],
                        sender=em["from"],
                        subject=em["subject"],
                        category=result.category,
                        urgency=result.urgency,
                        summary=result.summary,
                        draft_id=draft_id,
                    )
                )
                db.commit()
                stats["processed"] += 1
                consecutive_errors = 0

                try:  # label fail ho to bhi kaam jaari rahe
                    gmail.apply_label(em["id"], f"AI/{result.category}")
                except Exception:
                    log.exception("Label nahi lag saka: %s", em["id"])
            except Exception:
                db.rollback()
                stats["errors"] += 1
                consecutive_errors += 1
                log.exception("Email fail hui: %s", em.get("subject"))
                if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    log.error(
                        "Lagatar %d ghaltiyan (shayad AI ki limit khatam). Run rok diya, "
                        "baqi emails agli baar process hongi.",
                        consecutive_errors,
                    )
                    break

            if i < len(emails) - 1:
                time.sleep(settings.request_delay_seconds)

    return stats


if __name__ == "__main__":
    from datetime import datetime, timezone

    logging.basicConfig(level=logging.WARNING)
    started = datetime.now(timezone.utc).replace(tzinfo=None)
    stats = run_triage()

    print(f"\nResult: {stats}\n")
    with SessionLocal() as db:
        rows = (
            db.query(Email)
            .filter(Email.processed_at >= started)
            .order_by(Email.urgency.desc())
            .all()
        )
        for r in rows:
            draft = "  [draft ready]" if r.draft_id else ""
            print(f"[{r.category.upper()} | {r.urgency}/5] {r.subject}{draft}")
            print(f"    {r.summary}\n")