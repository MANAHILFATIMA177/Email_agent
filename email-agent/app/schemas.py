from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TriageResult(BaseModel):
    """LLM ka jawab is shakal mein hona chahiye, warna Pydantic error dega."""

    category: Literal["urgent", "needs_reply", "fyi", "ignore"]
    urgency: int = Field(ge=1, le=5)
    summary: str
    draft_reply: str = ""


class EmailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    gmail_id: str
    sender: str | None
    subject: str | None
    category: str
    urgency: int
    summary: str
    draft_id: str | None
    processed_at: datetime


class TriageStats(BaseModel):
    processed: int
    drafts: int
    errors: int
