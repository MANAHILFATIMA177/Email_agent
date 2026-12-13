from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["urgent", "needs_reply", "fyi", "ignore"]


class TriageResult(BaseModel):
    """The LLM's answer must have exactly this shape, otherwise Pydantic raises."""

    category: Category
    urgency: int = Field(ge=1, le=5)
    summary: str
    draft_reply: str = ""


class EmailOut(BaseModel):
    id: int
    gmail_id: str
    sender: str | None
    subject: str | None
    category: str  # effective category (your correction if you made one)
    ai_category: str
    corrected: bool
    urgency: int
    summary: str
    draft_id: str | None
    processed_at: datetime


class TriageStats(BaseModel):
    processed: int = 0
    drafts: int = 0
    errors: int = 0
    discovered: int = 0
    skipped_by_rules: int = 0
    already_running: bool = False


class CategoryFix(BaseModel):
    category: Category
