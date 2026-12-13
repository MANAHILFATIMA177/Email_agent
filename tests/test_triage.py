import pytest

from app import agent, gmail, notify, triage
from app.models import Email, Failure, SessionLocal, acquire_lock, get_state, release_lock, set_state
from app.schemas import TriageResult


class FakeGmail:
    """Stands in for Gmail so the pipeline can be tested without credentials."""

    def __init__(self, emails: dict[str, dict], history_id="500"):
        self.emails = emails
        self.history_id = history_id
        self.drafts: list[str] = []
        self.labels: dict[str, str] = {}
        self.discover_calls: list[str | None] = []

    def install(self, monkeypatch):
        def discover(start, days):
            self.discover_calls.append(start)
            return gmail.Discovery(list(self.emails), self.history_id, "history" if start else "query")

        monkeypatch.setattr(gmail, "discover", discover)
        monkeypatch.setattr(gmail, "fetch_email", lambda i: self.emails.get(i))
        monkeypatch.setattr(gmail, "fetch_thread_context", lambda t, e: "earlier message")
        monkeypatch.setattr(gmail, "create_draft", lambda em, text: self.drafts.append(em["id"]) or f"draft-{em['id']}")
        monkeypatch.setattr(gmail, "set_ai_label", lambda i, c: self.labels.__setitem__(i, c))


def mail(i, sender="someone@x.com", subject="Hello", **kw):
    base = {
        "id": i, "thread_id": f"t{i}", "from": sender, "reply_to": None, "subject": subject,
        "message_id": f"<{i}@x>", "is_reply": False, "list_unsubscribe": None, "precedence": None,
        "auto_submitted": None, "attachments": [], "body": "body text",
    }
    base.update(kw)
    return base


@pytest.fixture
def llm(monkeypatch):
    calls = []

    def fake(em, **kw):
        calls.append(em["id"])
        if "URGENT" in em["subject"]:
            return TriageResult(category="urgent", urgency=5, summary="Server down", draft_reply="On it.")
        return TriageResult(category="fyi", urgency=2, summary="Just info")

    monkeypatch.setattr(agent, "analyze_email", fake)
    return calls


def test_full_run(monkeypatch, llm, rules_file):
    open(rules_file, "w").write("ignore_senders: [noise.com]\n")
    fg = FakeGmail({
        "1": mail("1", subject="URGENT: prod is down"),
        "2": mail("2", sender="ads@noise.com"),
        "3": mail("3", subject="Newsletter"),
    })
    fg.install(monkeypatch)

    stats = triage.run_triage()

    assert stats["processed"] == 3 and stats["errors"] == 0
    assert stats["skipped_by_rules"] == 1
    assert stats["drafts"] == 1 and fg.drafts == ["1"]
    assert sorted(llm) == ["1", "3"]  # the ignore-rule email never reached the LLM
    assert fg.labels == {"1": "urgent", "2": "ignore", "3": "fyi"}
    assert get_state("history_id") == "500"
    assert get_state("last_error") == ""

    # Second run: everything already known -> no new work, no LLM calls
    llm.clear()
    stats = triage.run_triage()
    assert stats["processed"] == 0 and llm == []
    assert fg.discover_calls == [None, "500"]  # 2nd run used the stored history id


def test_poison_email_is_retried_then_abandoned(monkeypatch):
    fg = FakeGmail({"bad": mail("bad")})
    fg.install(monkeypatch)
    attempts = []

    def boom(em, **kw):
        attempts.append(1)
        raise RuntimeError("LLM exploded")

    monkeypatch.setattr(agent, "analyze_email", boom)

    for _ in range(3):
        stats = triage.run_triage()
        assert stats["errors"] == 1
        assert get_state("history_id") == ""  # bookmark must NOT move past a pending retry

    with SessionLocal() as db:
        assert db.get(Failure, "bad").count == 3

    stats = triage.run_triage()  # now it is given up on
    assert stats["errors"] == 0 and len(attempts) == 3
    assert get_state("history_id") == "500"  # bookmark moves on


def test_backlog_over_limit_keeps_bookmark(monkeypatch, llm):
    fg = FakeGmail({str(i): mail(str(i)) for i in range(5)})
    fg.install(monkeypatch)

    triage.run_triage(limit=2)
    assert get_state("history_id") == ""  # 3 emails still waiting

    triage.run_triage(limit=2)
    triage.run_triage(limit=2)
    with SessionLocal() as db:
        assert db.query(Email).count() == 5
    assert get_state("history_id") == "500"


def test_deleted_message_does_not_block_progress(monkeypatch, llm):
    fg = FakeGmail({"1": mail("1")})
    fg.install(monkeypatch)
    fg.history_id = "9"
    monkeypatch.setattr(gmail, "discover", lambda s, d: gmail.Discovery(["1", "ghost"], "9", "history"))
    stats = triage.run_triage()
    assert stats["processed"] == 1 and stats["errors"] == 0
    assert get_state("history_id") == "9"


def test_overlapping_runs_are_blocked(monkeypatch, llm):
    FakeGmail({"1": mail("1")}).install(monkeypatch)
    assert acquire_lock("triage", 60)
    try:
        stats = triage.run_triage()
        assert stats["already_running"] and stats["processed"] == 0
    finally:
        release_lock("triage")
    assert triage.run_triage()["processed"] == 1  # lock released -> works again


def test_lock_expires():
    assert acquire_lock("x", 60)
    assert not acquire_lock("x", 60)
    release_lock("x")
    assert acquire_lock("x", 60)


def test_auth_failure_surfaces_and_releases_lock(monkeypatch):
    def deny(*a, **k):
        raise gmail.AuthRequired("revoked")

    monkeypatch.setattr(gmail, "discover", deny)
    with pytest.raises(gmail.AuthRequired):
        triage.run_triage()
    assert "login" in get_state("last_error")
    assert acquire_lock("triage", 60)  # lock was released


def test_vip_is_protected_and_urgent_mail_notifies(monkeypatch, llm, rules_file):
    open(rules_file, "w").write("vip_senders: [boss@co.com]\n")
    sent = []
    monkeypatch.setattr(notify, "enabled", lambda: True)
    monkeypatch.setattr(notify, "send", lambda text: sent.append(text) or True)
    FakeGmail({
        "1": mail("1", sender="boss@co.com", subject="newsletter-ish"),  # LLM says fyi/2
        "2": mail("2", subject="URGENT thing"),
    }).install(monkeypatch)

    triage.run_triage()

    with SessionLocal() as db:
        boss = db.query(Email).filter_by(gmail_id="1").one()
        assert boss.urgency == 3  # VIP floor
        assert db.query(Email).filter_by(gmail_id="2").one().notified is True
    assert len(sent) == 1 and "URGENT thing" in sent[0]


def test_state_survives_between_calls():
    set_state("k", "v1")
    set_state("k", "v2")
    assert get_state("k") == "v2" and get_state("missing", "d") == "d"
