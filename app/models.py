from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    String,
    Text,
    create_engine,
    event,
    inspect,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.config import settings


def utcnow() -> datetime:
    """Naive UTC (SQLite has no timezone support)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


_is_sqlite = settings.database_url.startswith("sqlite")
engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    # WAL lets the API, the scheduler and an MCP process read/write at the same time.
    if _is_sqlite:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Email(Base):
    __tablename__ = "emails"

    id: Mapped[int] = mapped_column(primary_key=True)
    gmail_id: Mapped[str] = mapped_column(String, unique=True, index=True)
    thread_id: Mapped[str | None] = mapped_column(String)
    sender: Mapped[str | None] = mapped_column(String)
    subject: Mapped[str | None] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)  # what the AI decided
    urgency: Mapped[int] = mapped_column(Integer)
    summary: Mapped[str] = mapped_column(Text)
    draft_id: Mapped[str | None] = mapped_column(String)
    processed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # Feedback loop: the owner's correction wins over the AI and is fed back as examples.
    user_category: Mapped[str | None] = mapped_column(String)
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime)
    notified: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def effective_category(self) -> str:
        return self.user_category or self.category


class SyncState(Base):
    """Small key/value store: Gmail history id, last run info, alert throttling."""

    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Failure(Base):
    """Emails that failed processing. Stops one bad email from burning quota forever."""

    __tablename__ = "failures"

    gmail_id: Mapped[str] = mapped_column(String, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Lock(Base):
    """Cross-process lock, so the scheduler and an MCP/CLI call never triage at once."""

    __tablename__ = "locks"

    name: Mapped[str] = mapped_column(String, primary_key=True)
    locked_until: Mapped[datetime] = mapped_column(DateTime)


# Columns added after the first version; added in place so an old DB keeps working.
_NEW_COLUMNS = {
    "emails": {
        "user_category": "VARCHAR",
        "corrected_at": "DATETIME",
        "notified": "BOOLEAN DEFAULT 0",
    }
}


def init_db() -> None:
    Base.metadata.create_all(engine)
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in _NEW_COLUMNS.items():
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


# --- sync state helpers ---------------------------------------------------


def get_state(key: str, default: str = "") -> str:
    with SessionLocal() as db:
        row = db.get(SyncState, key)
        return row.value if row else default


def set_state(key: str, value: str) -> None:
    with SessionLocal() as db:
        row = db.get(SyncState, key)
        if row is None:
            db.add(SyncState(key=key, value=value, updated_at=utcnow()))
        else:
            row.value = value
            row.updated_at = utcnow()
        db.commit()


# --- lock helpers ---------------------------------------------------------


def acquire_lock(name: str, ttl_seconds: int) -> bool:
    """Atomic: succeeds only if nobody holds an unexpired lock."""
    now = utcnow()
    until = now + timedelta(seconds=ttl_seconds)
    with SessionLocal() as db:
        if db.get(Lock, name) is None:
            try:
                db.add(Lock(name=name, locked_until=until))
                db.commit()
                return True
            except IntegrityError:
                db.rollback()
                return False
        res = db.execute(
            update(Lock)
            .where(Lock.name == name, Lock.locked_until < now)
            .values(locked_until=until)
        )
        db.commit()
        return res.rowcount == 1


def release_lock(name: str) -> None:
    with SessionLocal() as db:
        db.execute(
            update(Lock).where(Lock.name == name).values(locked_until=datetime(1970, 1, 1))
        )
        db.commit()
