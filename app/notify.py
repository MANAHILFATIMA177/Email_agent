"""Optional phone alerts through a Telegram bot. Off unless both settings are filled in.

Messages are sent as plain text (no formatting mode), so characters inside an email's
subject can never be interpreted as markup.
"""

import logging

import httpx

from app.config import settings

log = logging.getLogger(__name__)


def enabled() -> bool:
    return bool(settings.telegram_bot_token and settings.telegram_chat_id)


def send(text: str) -> bool:
    """Never raises: a failed notification must not break email processing."""
    if not enabled():
        return False
    try:
        resp = httpx.post(
            f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
            json={
                "chat_id": settings.telegram_chat_id,
                "text": text[:4000],
                "disable_web_page_preview": True,
            },
            timeout=10,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:
        # Log the type only: the exception text can contain the bot token in the URL.
        log.warning("Telegram send failed (%s)", type(exc).__name__)
        return False


def should_notify(category: str, urgency: int) -> bool:
    return category == "urgent" or urgency >= settings.notify_min_urgency


def format_email(sender: str | None, subject: str | None, category: str, urgency: int, summary: str) -> str:
    return (
        f"[{category.upper()} {urgency}/5] {subject or '(no subject)'}\n"
        f"From: {sender or '?'}\n\n{summary}"
    )


def format_digest(rows: list[dict]) -> str:
    if not rows:
        return "Daily digest: nothing important in the last 24 hours."
    lines = [f"Daily digest: {len(rows)} email(s) worth a look\n"]
    for r in rows[:15]:
        lines.append(f"- [{r['category']} {r['urgency']}/5] {r['subject']} ({r['sender']})\n  {r['summary']}")
    if len(rows) > 15:
        lines.append(f"... and {len(rows) - 15} more")
    return "\n".join(lines)
