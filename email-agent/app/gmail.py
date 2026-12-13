import base64
import logging
from email.message import EmailMessage
from email.utils import parseaddr
from functools import lru_cache
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

log = logging.getLogger(__name__)

# modify = parhna, label lagana, draft banana. Code kabhi email send nahi karta.
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
CREDS_FILE = Path("credentials.json")
TOKEN_FILE = Path("token.json")
MAX_BODY_CHARS = 4000


@lru_cache
def get_service():
    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_FILE), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN_FILE.write_text(creds.to_json())

    return build("gmail", "v1", credentials=creds)


def _decode(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def _extract_body(payload: dict) -> str:
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return _decode(payload["body"]["data"])
    for part in payload.get("parts") or []:
        text = _extract_body(part)
        if text:
            return text
    return ""


def fetch_new_emails(
    limit: int, known_ids: set[str], query: str = "in:inbox newer_than:7d"
) -> list[dict]:
    """Gmail query se match karti wo emails jo abhi tak process nahi hui.

    Gmail ek baar mein limited emails deta hai, is liye 'pages' mein aage barhte hain
    jab tak limit pori na ho jaye ya emails khatam na ho jayen.
    """
    service = get_service()
    emails: list[dict] = []
    page_token = None

    while len(emails) < limit:
        resp = (
            service.users()
            .messages()
            .list(userId="me", q=query, maxResults=100, pageToken=page_token)
            .execute()
        )
        for item in resp.get("messages", []):
            if item["id"] in known_ids:
                continue
            msg = (
                service.users()
                .messages()
                .get(userId="me", id=item["id"], format="full")
                .execute()
            )
            headers = {h["name"].lower(): h["value"] for h in msg["payload"]["headers"]}
            body = _extract_body(msg["payload"]) or msg.get("snippet", "")
            emails.append(
                {
                    "id": item["id"],
                    "thread_id": msg.get("threadId"),
                    "from": headers.get("from", ""),
                    "reply_to": headers.get("reply-to"),
                    "subject": headers.get("subject", "(no subject)"),
                    "message_id": headers.get("message-id"),
                    "body": body[:MAX_BODY_CHARS],
                }
            )
            if len(emails) >= limit:
                break

        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return emails


def _label_id(name: str) -> str:
    service = get_service()
    labels = service.users().labels().list(userId="me").execute().get("labels", [])
    for lb in labels:
        if lb["name"] == name:
            return lb["id"]
    created = (
        service.users().labels().create(userId="me", body={"name": name}).execute()
    )
    return created["id"]


def apply_label(gmail_id: str, label_name: str) -> None:
    service = get_service()
    service.users().messages().modify(
        userId="me", id=gmail_id, body={"addLabelIds": [_label_id(label_name)]}
    ).execute()


def create_draft(email: dict, reply_text: str) -> str:
    """Reply ko Gmail DRAFT ke taur par save karta hai. Send aap khud karein ge."""
    service = get_service()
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
        service.users()
        .drafts()
        .create(
            userId="me",
            body={"message": {"raw": raw, "threadId": email["thread_id"]}},
        )
        .execute()
    )
    return draft["id"]


if __name__ == "__main__":
    for e in fetch_new_emails(10, set()):
        print(f"{e['from']}  |  {e['subject']}")