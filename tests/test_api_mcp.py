import asyncio
import json

import httplib2
import pytest
from fastapi.testclient import TestClient
from googleapiclient.errors import HttpError

from app import gmail, queries
from app.config import settings
from app.mcp_server import build_server
from app.models import Email, SessionLocal


# --- Gmail history sync (fake Google client) ------------------------------


class _Call:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error

    def execute(self):
        if self.error:
            raise self.error
        return self.result


class FakeService:
    def __init__(self, history=None, history_error=None, listing=None):
        self._history, self._history_error, self._listing = history, history_error, listing or []

    def users(self):
        return self

    def history(self):
        return types_ns(list=lambda **kw: _Call(self._history, self._history_error))

    def messages(self):
        return types_ns(list=lambda **kw: _Call({"messages": [{"id": i} for i in self._listing]}))

    def getProfile(self, userId):
        return _Call({"historyId": "777"})


def types_ns(**kw):
    class NS:
        pass

    ns = NS()
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


def test_history_sync_collects_only_new_inbox_mail(monkeypatch):
    history = {
        "historyId": "900",
        "history": [
            {"messagesAdded": [{"message": {"id": "a", "labelIds": ["INBOX", "UNREAD"]}}]},
            {"messagesAdded": [{"message": {"id": "sent", "labelIds": ["SENT"]}}]},
            {"messagesAdded": [{"message": {"id": "draft", "labelIds": ["DRAFT"]}}]},
            {"messagesAdded": [{"message": {"id": "b", "labelIds": ["INBOX"]}}]},
            {"messagesAdded": [{"message": {"id": "a", "labelIds": ["INBOX"]}}]},  # duplicate
        ],
    }
    monkeypatch.setattr(gmail, "get_service", lambda: FakeService(history=history))
    d = gmail.discover("800", 2)
    assert d.mode == "history" and d.history_id == "900"
    assert d.ids == ["b", "a"]  # newest first, no duplicates, no sent/draft


def test_expired_history_falls_back_to_query(monkeypatch):
    err = HttpError(httplib2.Response({"status": 404}), b"historyId too old")
    monkeypatch.setattr(gmail, "get_service", lambda: FakeService(history_error=err, listing=["x", "y"]))
    d = gmail.discover("1", 2)
    assert d.mode == "query" and d.ids == ["x", "y"] and d.history_id == "777"


def test_other_gmail_errors_are_not_swallowed(monkeypatch):
    err = HttpError(httplib2.Response({"status": 500}), b"boom")
    monkeypatch.setattr(gmail, "get_service", lambda: FakeService(history_error=err))
    with pytest.raises(HttpError):
        gmail.discover("1", 2)


# --- REST API -------------------------------------------------------------


def seed():
    with SessionLocal() as db:
        db.add_all([
            Email(gmail_id="g1", sender="a@x.com", subject="Invoice overdue", category="urgent", urgency=5, summary="Pay now"),
            Email(gmail_id="g2", sender="b@x.com", subject="Promo", category="ignore", urgency=1, summary="Sale"),
            Email(gmail_id="g3", sender="c@x.com", subject="Lunch?", category="needs_reply", urgency=3, summary="Asks about lunch", draft_id="d3"),
        ])
        db.commit()


def test_api_open_when_no_token_and_digest_hides_ignored():
    seed()
    with TestClient(__import__("app.main", fromlist=["create_app"]).create_app()) as c:
        assert c.get("/health").json() == {"status": "ok"}
        rows = c.get("/digest").json()
        assert [r["subject"] for r in rows] == ["Invoice overdue", "Lunch?"]  # urgency order, no ignore
        assert c.get("/emails", params={"category": "ignore"}).json()[0]["subject"] == "Promo"
        assert c.get("/status").json()["emails_processed_total"] == 3


def test_api_requires_token_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "api_token", "s3cret")
    from app.main import create_app

    with TestClient(create_app()) as c:
        assert c.get("/health").status_code == 200  # health stays open for uptime checks
        assert c.get("/emails").status_code == 401
        assert c.get("/emails", headers={"Authorization": "Bearer nope"}).status_code == 401
        assert c.get("/emails", headers={"Authorization": "Bearer s3cret"}).status_code == 200
        assert c.post("/mcp", json={}).status_code == 401  # MCP endpoint is protected too


def test_correction_flow(monkeypatch):
    seed()
    relabeled = []
    monkeypatch.setattr(gmail, "set_ai_label", lambda i, c: relabeled.append((i, c)))
    from app.main import create_app

    with TestClient(create_app()) as c:
        r = c.patch("/emails/2/category", json={"category": "urgent"})
        assert r.status_code == 200
        body = r.json()
        assert body["category"] == "urgent" and body["ai_category"] == "ignore" and body["corrected"]
        assert c.patch("/emails/99/category", json={"category": "fyi"}).status_code == 404
        assert c.patch("/emails/2/category", json={"category": "bogus"}).status_code == 422
    assert relabeled == [("g2", "urgent")]
    # and the correction becomes a learning example
    with SessionLocal() as db:
        ex = queries.recent_corrections(db)
    assert ex[0]["user_category"] == "urgent" and ex[0]["ai_category"] == "ignore"
    # corrected mail now shows in the digest even though the AI said ignore
    assert "Promo" in [e.subject for e in queries.digest(24)]


# --- MCP server -----------------------------------------------------------


def call(server, name, args=None):
    """Call a tool and return its JSON payload (MCP delivers it as text content)."""
    result = asyncio.run(server.call_tool(name, args or {}))
    return json.loads(result.content[0].text)


def test_mcp_exposes_expected_tools_and_no_send_tool():
    names = {t.name for t in asyncio.run(build_server().list_tools())}
    assert {"get_digest", "list_emails", "search_emails", "triage_now", "correct_category",
            "get_email_details", "read_email_body", "agent_status"} <= names
    assert not any("send" in n for n in names)  # drafts only, by design


def test_mcp_tools_return_data_with_untrusted_notice():
    seed()
    server = build_server()
    data = call(server, "get_digest", {"hours": 24})
    assert data["count"] == 2
    assert "third parties" in data["notice"]  # every result warns the client the text is untrusted
    assert data["emails"][0]["subject"] == "Invoice overdue"

    data = call(server, "search_emails", {"query": "lunch"})
    assert data["count"] == 1 and data["emails"][0]["gmail_id"] == "g3"

    assert call(server, "agent_status")["emails_processed_total"] == 3


def test_mcp_correct_category_tool(monkeypatch):
    seed()
    monkeypatch.setattr(gmail, "set_ai_label", lambda i, c: None)
    out = call(build_server(), "correct_category", {"email_id": 2, "category": "fyi"})
    assert out["category"] == "fyi" and out["ai_category"] == "ignore" and out["corrected"] is True
    assert "error" in call(build_server(), "correct_category", {"email_id": 999, "category": "fyi"})


def test_mcp_validates_arguments():
    server = build_server()
    with pytest.raises(Exception):
        call(server, "correct_category", {"email_id": 1, "category": "not-a-category"})
