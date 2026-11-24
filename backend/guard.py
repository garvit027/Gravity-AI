"""Spoken confirmation gate for outward-facing actions.

A destructive action (sending mail, posting a message, creating a calendar
event) never happens on the first tool call. Gravity stops, says exactly what
it is about to do, and waits for "confirm" / "cancel". Confirmation is stored
per user in SQLite, expires after five minutes, and is consumed once.

The gate is intentionally not a silent autopilot: a result with
``status: needs_confirmation`` means nothing was sent, created or changed.
"""

from __future__ import annotations

import re
import secrets
import time
from typing import TYPE_CHECKING, Optional

from backend import db

if TYPE_CHECKING:  # avoid a circular import; tools.py imports this module
    from backend.tools import ToolContext

TTL = 5 * 60

# Tools that leave the Mac or change shared state in a way the user would not
# want to happen from a misheard command.
DESTRUCTIVE = {
    "send_email", "send_whatsapp", "create_calendar_event",
    "append_to_sheet", "append_to_doc", "delete_routine",
    "run_routine", "run_integration",
}
INTEGRATION_WRITE_ACTIONS = {
    "post_message", "send_message", "create_page", "create_issue",
    "create_issue_comment", "comment_issue", "create_pull", "add_comment",
    "update_issue", "play", "next", "pause", "append_page", "create_task",
    "create_project", "assign_issue",
}
AFFIRMATIVE = {"yes", "yeah", "yep", "sure", "ok", "okay", "confirm", "confirmed",
               "go ahead", "do it", "send", "send it", "approve"}
NEGATIVE = {"no", "nope", "cancel", "stop", "don't", "dont", "do not", "never mind",
            "nevermind", "abort", "forget it"}


def _off(ctx: "ToolContext") -> bool:
    settings = ctx.settings or db.get_settings(ctx.user_id)
    return str(settings.get("destructive_confirmation", "on")).lower() in {"0", "off", "false", "no"}


def _summary(name: str, args: dict) -> str:
    if name == "send_email":
        return f"send an email to {args.get('to') or 'the recipient'} with subject \"{args.get('subject') or '(no subject)'}\""
    if name == "send_whatsapp":
        return f"send a WhatsApp message to {args.get('to') or args.get('contact') or 'that contact'}"
    if name == "create_calendar_event":
        return f"create the calendar event \"{args.get('title') or 'Untitled'}\""
    if name == "append_to_sheet":
        return f"add a row to \"{args.get('title') or 'that spreadsheet'}\""
    if name == "append_to_doc":
        return f"append text to \"{args.get('title') or 'that document'}\""
    if name == "delete_routine":
        return f"delete the routine \"{args.get('name') or args.get('routine_id') or ''}\""
    if name == "run_routine":
        return f"run the routine \"{args.get('name') or args.get('routine_id') or ''}\""
    if name == "run_integration":
        return f"run {args.get('service') or 'the integration'} {args.get('action') or ''}".strip()
    return f"run {name}"


def evaluate(name: str, args: dict, ctx: "ToolContext") -> Optional[dict]:
    """Return a blocking confirmation result, or ``None`` to execute normally."""
    args = args or {}
    if args.get("confirmed") is True or args.get("confirm") is True:
        return None
    if ctx.source in {"routine", "system", "background"}:
        return None
    if _off(ctx) or name not in DESTRUCTIVE:
        return None
    if name == "run_integration":
        action = str(args.get("action") or "").strip().lower()
        if action not in INTEGRATION_WRITE_ACTIONS:
            return None
    summary = _summary(name, args)
    token = secrets.token_urlsafe(8)
    payload = {
        "id": token,
        "tool": name,
        "args": dict(args),
        "summary": summary,
        "created_at": time.time(),
        "expires_at": time.time() + TTL,
    }
    db.set_confirmation(ctx.user_id, payload)
    message = f"Ready to {summary}. Say \"confirm\" to go ahead, or \"cancel\" to stop. Nothing has been sent."
    return {
        "ok": False,
        "status": "needs_confirmation",
        "message": message,
        "confirmation": {
            "id": token,
            "summary": summary,
            "tool": name,
            "args": dict(args),
            "expires_in": TTL,
        },
        "spoken_response": message,
    }


def pending(user_id: int) -> Optional[dict]:
    payload = db.get_confirmation(user_id)
    if not payload:
        return None
    try:
        if float(payload.get("expires_at") or 0) <= time.time():
            db.clear_confirmation(user_id)
            return None
    except (TypeError, ValueError):
        db.clear_confirmation(user_id)
        return None
    return payload


def cancel(user_id: int) -> bool:
    payload = pending(user_id)
    db.clear_confirmation(user_id)
    return bool(payload)


def verdict(text: str) -> str:
    value = re.sub(r"[.!]+$", "", (text or "").strip().lower()).strip(" ,")
    affirm_prefixes = ("yes", "yeah", "yep", "sure", "okay", "ok ", "confirm", "go ahead",
                       "send it", "do it", "approve")
    cancel_prefixes = ("no", "nope", "cancel", "stop", "don't", "dont", "never mind", "abort")
    if value in AFFIRMATIVE or value.startswith(affirm_prefixes):
        return "confirm"
    if value in NEGATIVE or value.startswith(cancel_prefixes):
        return "cancel"
    return ""


def consume(user_id: int) -> Optional[dict]:
    payload = pending(user_id)
    if payload:
        db.clear_confirmation(user_id)
    return payload
