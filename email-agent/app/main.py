import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Query

from app.models import Email, SessionLocal, init_db
from app.schemas import EmailOut, TriageStats
from app.triage import run_triage

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Email Triage Agent", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/triage", response_model=TriageStats)
def triage(limit: int = Query(10, ge=1, le=30)):
    """Nayi emails fetch karo, classify karo, drafts banao."""
    return run_triage(limit)


@app.get("/emails", response_model=list[EmailOut])
def list_emails(
    category: str | None = None,
    min_urgency: int = Query(1, ge=1, le=5),
    limit: int = Query(50, ge=1, le=200),
):
    with SessionLocal() as db:
        q = db.query(Email).filter(Email.urgency >= min_urgency)
        if category:
            q = q.filter(Email.category == category)
        return q.order_by(Email.processed_at.desc()).limit(limit).all()


@app.get("/emails/{email_id}", response_model=EmailOut)
def get_email(email_id: int):
    with SessionLocal() as db:
        email = db.get(Email, email_id)
        if not email:
            raise HTTPException(404, "Email not found")
        return email


@app.get("/digest", response_model=list[EmailOut])
def digest(hours: int = Query(24, ge=1, le=168)):
    """Pichle N ghanton ki kaam ki emails, sab se zaroori pehle."""
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)
    with SessionLocal() as db:
        return (
            db.query(Email)
            .filter(Email.processed_at >= since, Email.category != "ignore")
            .order_by(Email.urgency.desc(), Email.processed_at.desc())
            .all()
        )
