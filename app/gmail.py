"""Everything that touches Gmail. This code never sends email: it reads, labels and drafts."""

import base64
import logging
import re
import sys
import threading
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import parseaddr
from html.parser import HTMLParser
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import settings

log = logging.getLogger(__name__)

# modify = read, label, create drafts. Never "send".
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
MAX_BODY_CHARS = 4000
AI_LABELS = ("AI/urgent", "AI/needs_reply", "AI/fyi", "AI/ignore")


class AuthRequired(RuntimeError):
    """The saved Google login is missing or was revoked/expired. Re-run: python -m app.gmail auth"""


# RefreshError can also surface from inside an API call, so callers catch both.
AUTH_ERRORS = (AuthRequired, RefreshError)


# --- authentication -------------------------------------------------------

_creds_lock = threading.Lock()
_creds: Credentials | None = None
_local = threading.local()  # googleapiclient services are not thread-safe -> one per thread


def _save_token(creds: Credentials) -> None:
    Path(settings.token_file).write_text(creds.to_json())


def load_credentials(interactive: bool = False) -> Credentials:
    """Headless by default: a background service must never wait for a browser."""
    global _creds
    with _creds_lock:
        creds = _creds
        token_path = Path(settings.token_file)
        if creds is None and token_path.exists():
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

        if creds and creds.valid:
            _creds = creds
            return creds

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                _creds = None
                raise AuthRequired(f"Google refused the saved login ({exc}).") from exc
            _save_token(creds)
            _creds = creds
            return creds

        if not interactive:
            raise AuthRequired(
                f"No valid Google login found at {settings.token_file}. Run: python -m app.gmail auth"
            )

        flow = InstalledAppFlow.from_client_secrets_file(settings.credentials_file, SCOPES)
        creds = flow.run_local_server(port=0)
        _save_token(creds)
        _creds = creds
        return creds


def get_service():
    creds = load_credentials()
    service = getattr(_local, "service", None)
    if service is None or getattr(_local, "creds", None) is not creds:
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        _local.service, _local.creds = service, creds
    return service


# --- parsing helpers ------------------------------------------------------


def _decode(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


class _TextExtractor(HTMLParser):
    _BLOCK = {"p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"}
    _SKIP = {"script", "style", "head", "title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _walk(payload: dict, plain: list[str], html: list[str], attachments: list[str]) -> None:
    mime = payload.get("mimeType", "")
    data = payload.get("body", {}).get("data")
    filename = payload.get("filename")
    if filename:
        attachments.append(filename)
    elif data and mime == "text/plain":
        plain.append(_decode(data))
    elif data and mime == "text/html":
        html.append(_decode(data))
    for part in payload.get("parts") or []:
        _walk(part, plain, html, attachments)


def parse_payload(payload: dict) -> tuple[str, list[str]]:
    """Return (readable body text, attachment filenames). Falls back to HTML-only mail."""
    plain: list[str] = []
    html: list[str] = []
    attachments: list[str] = []
    _walk(payload, plain, html, attachments)
    body = "\n".join(plain).strip() or html_to_text("\n".join(html))
    return body, attachments


def _headers(msg: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}


def _strip_quoted(text: str) -> str:
    """Drop '> quoted' lines and everything after 'On ... wrote:' (older mail in the chain)."""
    kept = []
    for line in text.splitlines():
        if re.match(r"^\s*On .{5,200} wrote:\s*$", line):
            break
        if not line.lstrip().startswith(">"):
            kept.append(line)
    return "\n".join(kept).strip()


# --- discovering new mail -------------------------------------------------


@dataclass
class Discovery:
    ids: list[str]  # newest first
    history_id: str | None  # store it once every id has been handled
    mode: str  # "history" or "query"


def discover(start_history_id: str | None, bootstrap_days: int) -> Discovery:
    """Find new inbox messages cheaply using Gmail's history API.

    Falls back to a date query on the first run or when Gmail has dropped old history.
    """
    service = get_service()
    if start_history_id:
        try:
            return _discover_history(service, start_history_id)
        except HttpError as exc:
            if getattr(exc.resp, "status", None) != 404:
                raise
            log.warning("Gmail history %s expired, falling back to a query", start_history_id)
    return _discover_query(service, bootstrap_days)


def _discover_query(service, days: int) -> Discovery:
    # Read the history id BEFORE listing so nothing arriving in between is missed.
    history_id = str(service.users().getProfile(userId="me").execute()["historyId"])
    ids: list[str] = []
    token = None
    while True:
        resp = (
            service.users()
            .messages()
            .list(userId="me", q=f"in:inbox newer_than:{days}d", maxResults=100, pageToken=token)
            .execute()
        )
        ids += [m["id"] for m in resp.get("messages", [])]
        token = resp.get("nextPageToken")
        if not token or len(ids) >= 300:
            break
    return Discovery(ids, history_id, "query")


def _discover_history(service, start: str) -> Discovery:
    ids: list[str] = []
    seen: set[str] = set()
    latest = start
    token = None
    while True:
        resp = (
            service.users()
            .history()
            .list(
                userId="me",
                startHistoryId=start,
                historyTypes=["messageAdded"],
                labelId="INBOX",
                maxResults=500,
                pageToken=token,
            )
            .execute()
        )
        latest = str(resp.get("historyId", latest))
        for record in resp.get("history", []):
            for added in record.get("messagesAdded", []):
                msg = added["message"]
                labels = set(msg.get("labelIds", []))
                if "INBOX" not in labels or labels & {"SENT", "DRAFT"}:
                    continue
                if msg["id"] not in seen:
                    seen.add(msg["id"])
                    ids.append(msg["id"])
        token = resp.get("nextPageToken")
        if not token:
            break
    return Discovery(list(reversed(ids)), latest, "history")


# --- reading messages -----------------------------------------------------


def fetch_email(msg_id: str) -> dict | None:
    """Full message as a plain dict. None if it was deleted in the meantime."""
    service = get_service()
    try:
        msg = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
    except HttpError as exc:
        if getattr(exc.resp, "status", None) == 404:
            return None
        raise
    headers = _headers(msg)
    body, attachments = parse_payload(msg["payload"])
    return {
        "id": msg_id,
        "thread_id": msg.get("threadId"),
        "from": headers.get("from", ""),
        "reply_to": headers.get("reply-to"),
        "subject": headers.get("subject", "(no subject)"),
        "message_id": headers.get("message-id"),
        "is_reply": bool(headers.get("in-reply-to")),
        "list_unsubscribe": headers.get("list-unsubscribe"),
        "precedence": headers.get("precedence"),
        "auto_submitted": headers.get("auto-submitted"),
        "attachments": attachments[:10],
        "body": (body or msg.get("snippet", ""))[:MAX_BODY_CHARS],
    }


def fetch_thread_context(
    thread_id: str, exclude_id: str, max_messages: int = 2, max_chars: int = 1200
) -> str:
    """The last few earlier messages of a conversation, so replies fit the discussion."""
    service = get_service()
    thread = service.users().threads().get(userId="me", id=thread_id, format="full").execute()
    earlier = [m for m in thread.get("messages", []) if m["id"] != exclude_id]
    chunks = []
    for m in earlier[-max_messages:]:
        body, _ = parse_payload(m["payload"])
        body = _strip_quoted(body or m.get("snippet", ""))[:max_chars]
        chunks.append(f"From: {_headers(m).get('from', '')}\n{body}")
    return "\n---\n".join(chunks)


def get_message_body(msg_id: str) -> str | None:
    em = fetch_email(msg_id)
    return em["body"] if em else None


# --- labels and drafts ----------------------------------------------------

_label_cache: dict[str, str] = {}
_label_lock = threading.Lock()


def _label_id(name: str) -> str:
    with _label_lock:
        if name in _label_cache:
            return _label_cache[name]
        service = get_service()
        labels = service.users().labels().list(userId="me").execute().get("labels", [])
        for lb in labels:
            _label_cache[lb["name"]] = lb["id"]
        if name not in _label_cache:
            created = service.users().labels().create(userId="me", body={"name": name}).execute()
            _label_cache[name] = created["id"]
        return _label_cache[name]


def set_ai_label(gmail_id: str, category: str) -> None:
    """Put exactly one AI/<category> label on the message (removes the other AI/ labels)."""
    wanted = f"AI/{category}"
    remove = [_label_id(n) for n in AI_LABELS if n != wanted]
    get_service().users().messages().modify(
        userId="me",
        id=gmail_id,
        body={"addLabelIds": [_label_id(wanted)], "removeLabelIds": remove},
    ).execute()


def create_draft(email: dict, reply_text: str) -> str:
    """Save the reply as a Gmail DRAFT. You review and send it yourself."""
    msg = EmailMessage()
    msg["To"] = parseaddr(email.get("reply_to") or email["from"])[1]
    subject = email["subject"]
    msg["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    if email.get("message_id"):
        msg["In-Reply-To"] = email["message_id"]
        msg["References"] = email["message_id"]
    msg.set_content(reply_text)

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    draft = (
        get_service()
        .users()
        .drafts()
        .create(userId="me", body={"message": {"raw": raw, "threadId": email["thread_id"]}})
        .execute()
    )
    return draft["id"]


def get_draft_text(draft_id: str) -> str | None:
    try:
        draft = get_service().users().drafts().get(userId="me", id=draft_id, format="full").execute()
    except HttpError as exc:
        if getattr(exc.resp, "status", None) == 404:
            return None  # you already sent or deleted it
        raise
    body, _ = parse_payload(draft["message"]["payload"])
    return body


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) > 1 and sys.argv[1] == "auth":
        load_credentials(interactive=True)
        print(f"Logged in. Token saved to {settings.token_file}")
    else:
        d = discover(None, 1)
        for mid in d.ids[:10]:
            e = fetch_email(mid)
            if e:
                print(f"{e['from']}  |  {e['subject']}")
