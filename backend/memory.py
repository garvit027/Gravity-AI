"""Durable, automatic memory extraction.

The ordinary ``remember`` tool stores a fact when the model asks. This module
adds a local, deterministic pass over each conversation so obvious personal
facts ("my timezone is ...", "I prefer ...", "remember that ...") survive even
when the local engine handled the turn. It writes through the encrypted memory
table and never sends text to a remote service.
"""

from __future__ import annotations

import re
from typing import Iterable

from backend import db

# Statements that are worth keeping. Deliberately conservative: a wrong memory
# is worse than a missing one.
_PATTERNS = [
    (re.compile(r"\bremember(?:\s+that)?\s+(.+?)[.!]?$", re.I), "general", "explicit"),
    (re.compile(r"\bmy\s+(name|timezone|time zone|email|phone|address|birthday|company|role|job|team|manager)\s+is\s+(.+?)[.!]?$", re.I), "profile", "profile"),
    (re.compile(r"\bi\s+(live|work)\s+in\s+(.+?)[.!]?$", re.I), "profile", "location"),
    (re.compile(r"\bi\s+(prefer|like|love|hate|dislike|always|never)\s+(.+?)[.!]?$", re.I), "preference", "preference"),
    (re.compile(r"\b(?:use|call me|address me as)\s+(.+?)\s+for\s+(?:my\s+)?(email|calendar|notes)[.!]?$", re.I), "preference", "workflow"),
]

_SECRET_HINTS = ("password", "passcode", "api key", "secret", "credit card", "cvv", "pin ")


def _clean(value: str) -> str:
    value = re.sub(r"\s+", " ", value or "").strip(" ,;:-")
    return value[:400]


def candidates(text: str) -> list[dict]:
    """Return facts worth remembering from one user message."""
    text = (text or "").strip()
    if len(text) < 6:
        return []
    lower = text.lower()
    if any(hint in lower for hint in _SECRET_HINTS):
        return []
    found: list[dict] = []
    for pattern, scope, kind in _PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        if kind == "explicit":
            content = _clean(match.group(1))
        elif kind == "profile":
            content = _clean(f"My {match.group(1).lower()} is {match.group(2)}")
        elif kind == "location":
            content = _clean(f"I {match.group(1).lower()} in {match.group(2)}")
        elif kind == "preference":
            content = _clean(f"I {match.group(1).lower()} {match.group(2)}")
        else:
            content = _clean(f"Use {match.group(1)} for {match.group(2)}")
        if len(content) < 5:
            continue
        if content.lower() not in {item["content"].lower() for item in found}:
            found.append({"content": content, "scope": scope, "source": "auto"})
    return found[:3]


def extract_and_store(user_id: int, text: str, source: str = "auto") -> list[dict]:
    saved = []
    for item in candidates(text):
        try:
            row = db.add_memory(
                user_id, item["content"], tags=item["scope"], scope=item["scope"],
                source=item.get("source", source),
            )
            saved.append(row)
        except ValueError:
            continue
    return saved


def relevant(user_id: int, query: str, limit: int = 8, scope: str = "") -> list[dict]:
    return db.search_memories(user_id, query, limit=limit, scope=scope)


def profile(user_id: int) -> dict:
    rows = db.search_memories(user_id, "", limit=200)
    info: dict[str, str] = {}
    for row in rows:
        if str(row.get("scope")) not in {"profile", "preference"}:
            continue
        content = str(row.get("content") or "")
        match = re.match(r"My\s+([a-z ]+)\s+is\s+(.+)", content, re.I)
        if match:
            info[match.group(1).strip().lower()] = match.group(2).strip()
    return info


def summarise(rows: Iterable[dict]) -> str:
    rows = list(rows)
    if not rows:
        return ""
    lines = [f"- {str(row.get('content') or '').strip()}" for row in rows[:20]]
    return "What I remember about you:\n" + "\n".join(lines)
