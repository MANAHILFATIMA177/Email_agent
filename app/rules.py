"""Owner-defined rules that run before/after the LLM.

Why: rules are free and predictable. They save LLM quota on noise you already know
about, and guarantee that people you care about are never buried.
"""

import fnmatch
import logging
from dataclasses import dataclass, field
from email.utils import parseaddr
from pathlib import Path

import yaml

from app.config import settings
from app.schemas import TriageResult

log = logging.getLogger(__name__)


@dataclass
class Rules:
    vip: list[str] = field(default_factory=list)  # never ignored, urgency >= 3
    ignore: list[str] = field(default_factory=list)  # skipped without calling the LLM
    skip_bulk: bool = False  # treat mail with a List-Unsubscribe header as "ignore"


def _patterns(values) -> list[str]:
    out = []
    for v in values or []:
        p = str(v).strip().lower()
        if not p:
            continue
        # "company.com" means anyone at that domain
        out.append(p if ("@" in p or "*" in p) else f"*@{p}")
    return out


def load_rules(path: str | None = None) -> Rules:
    file = Path(path or settings.rules_file)
    if not file.exists():
        return Rules()
    try:
        data = yaml.safe_load(file.read_text()) or {}
        return Rules(
            vip=_patterns(data.get("vip_senders")),
            ignore=_patterns(data.get("ignore_senders")),
            skip_bulk=bool(data.get("skip_bulk_mail", False)),
        )
    except Exception:
        log.exception("Could not read %s, continuing without rules", file)
        return Rules()


def _address(email: dict) -> str:
    return parseaddr(email.get("from", ""))[1].lower()


def _matches(address: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(address, p) for p in patterns)


def is_vip(email: dict, rules: Rules) -> bool:
    return _matches(_address(email), rules.vip)


def pre_classify(email: dict, rules: Rules) -> TriageResult | None:
    """A ready answer if a rule decides this email, so the LLM is not needed."""
    if is_vip(email, rules):
        return None
    address = _address(email)
    if _matches(address, rules.ignore):
        return TriageResult(
            category="ignore", urgency=1, summary=f"Skipped by your ignore rule ({address})."
        )
    if rules.skip_bulk and email.get("list_unsubscribe"):
        return TriageResult(
            category="ignore", urgency=1, summary="Skipped: bulk mail (has an unsubscribe header)."
        )
    return None


def hints(email: dict, rules: Rules) -> list[str]:
    """Facts passed to the LLM as context. Built from headers, not from the email's text."""
    out = []
    if is_vip(email, rules):
        out.append("The sender is on the owner's VIP list: treat as important.")
    if email.get("list_unsubscribe") or (email.get("precedence") or "").lower() in {"bulk", "list"}:
        out.append("Headers say this is a mailing list / bulk mail.")
    if email.get("auto_submitted") and email["auto_submitted"].lower() != "no":
        out.append("Headers say this is an automatic message, not written by a person.")
    if email.get("attachments"):
        out.append("Attachments: " + ", ".join(email["attachments"]))
    return out


def post_adjust(result: TriageResult, email: dict, rules: Rules) -> TriageResult:
    """VIP guarantee: never 'ignore', never below urgency 3."""
    if not is_vip(email, rules):
        return result
    category = "fyi" if result.category == "ignore" else result.category
    return result.model_copy(update={"category": category, "urgency": max(result.urgency, 3)})
