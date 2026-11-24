"""Deterministic visible plans for compound voice requests.

The LLM decides its own steps, but users should still see what Gravity is about
to do. For compound phrases ("email X and then add a calendar event") we build
the plan locally before any tool runs. Destructive steps are marked so the
confirmation gate can pause on them. This is a plan *display*, not a fake
success: each step is executed by the real tool layer and reports its own
status.
"""

from __future__ import annotations

import re
from typing import Optional

DESTRUCTIVE_TOOLS = {"send_email", "send_whatsapp", "create_calendar_event", "run_integration"}

RULES = [
    (re.compile(r"\b(email|send (?:an? )?(?:mail|email|message)|mail)\b", re.I), "send_email", "Send email"),
    (re.compile(r"\b(whatsapp|text (?:him|her|them)|\bdm\b)\b", re.I), "run_integration", "Send WhatsApp message"),
    (re.compile(r"\b(calendar|event|meeting|schedule)\b", re.I), "create_calendar_event", "Create calendar event"),
    (re.compile(r"\b(remind|reminder|task|to-do|todo)\b", re.I), "create_task", "Create task"),
    (re.compile(r"\b(note|jot down)\b", re.I), "save_note", "Save note"),
    (re.compile(r"\b(spent|expense|paid|purchase)\b", re.I), "log_expense", "Log expense"),
    (re.compile(r"\b(screenshot|screen ?shot|capture the screen)\b", re.I), "take_screenshot", "Take screenshot"),
    (re.compile(r"\b(search gmail|find (?:an? )?email|read email)\b", re.I), "search_gmail", "Search Gmail"),
    (re.compile(r"\b(open|launch|play)\b", re.I), "open_url", "Open app or link"),
]


def _clauses(text: str) -> list[str]:
    parts = re.split(r"(?:\s+and\s+(?:then\s+)?|\s+then\s+|\s+after\s+that[, ]*|\s*;\s*)", text.strip(), flags=re.I)
    return [part.strip(" .") for part in parts if part.strip(" .")]


def plan_for(text: str) -> list[dict]:
    """Return a plan only for genuinely compound requests."""
    clauses = _clauses(text or "")
    if len(clauses) < 2:
        return []
    steps = []
    for clause in clauses:
        found: Optional[tuple[str, str]] = None
        for pattern, tool, label in RULES:
            if pattern.search(clause):
                found = (tool, label)
                break
        if not found:
            continue
        tool, label = found
        steps.append({"tool": tool, "label": f"{label}: {clause[:70]}",
                      "destructive": tool in DESTRUCTIVE_TOOLS})
    return steps if len(steps) > 1 else []
