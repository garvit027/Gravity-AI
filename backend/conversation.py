"""Multi-turn slot filling for real actions.

A voice request like "send an email" is incomplete. Instead of failing or
inventing a recipient, Gravity stores the pending action, asks one short
question at a time ("Who should I send it to?"), and only acts when every slot
is filled. State is per user in SQLite, so it survives page reloads and works
the same with the local engine or any connected LLM.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Optional

from backend import db, guard, progress
from backend.tools import ToolContext, execute_tool

PENDING_TTL = 20 * 60  # seconds
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

AFFIRMATIVE = {"yes", "yeah", "yep", "sure", "ok", "okay", "send", "send it", "send it now",
               "go ahead", "do it", "confirm", "confirmed", "fire away", "open it", "open"}
NEGATIVE = {"no", "nope", "cancel", "stop", "don't", "dont", "do not", "never mind", "nevermind",
            "abort", "forget it"}

NEW_COMMAND_WORDS = ("what", "how", "when", "where", "who is", "show", "list", "play", "remind",
                     "log ", "spent ", "raise ", "file ", "open ", "search ", "find ", "export ",
                     "take a screenshot", "read the screen", "what's on", "what is on")


def _action(name: str, args: dict, result: dict) -> dict:
    return {
        "tool": name, "args": args, "ok": bool(result.get("ok")),
        "status": result.get("status", "success" if result.get("ok") else "error"),
        "message": result.get("message", ""), "data": result.get("data"),
        "file": result.get("file"), "preview_url": result.get("preview_url"),
        "needs_setup": result.get("needs_setup"), "confirmation": result.get("confirmation"),
        "conflicts": result.get("conflicts"),
    }


def _reply(text: str, actions: Optional[list] = None) -> dict:
    return {"handled": True, "reply": text, "actions": actions or []}


def _clear(user_id: int) -> None:
    db.clear_pending_action(user_id)


def _fresh(pending: dict) -> bool:
    try:
        return (time.time() - float(pending.get("created_at") or 0)) < PENDING_TTL
    except (TypeError, ValueError):
        return False


def _looks_like_new_command(text: str) -> bool:
    lower = text.strip().lower()
    if len(lower.split()) < 2:
        return False
    if EMAIL_RE.search(lower):
        return False
    return any(lower.startswith(word) for word in NEW_COMMAND_WORDS)


def _sentence(text: str) -> str:
    text = text.strip(" .")
    return text[0].upper() + text[1:] if text else text


def _subject_from(body: str) -> str:
    words = re.sub(r"\s+", " ", body).strip().split()
    if not words:
        return "Message from Gravity AI"
    subject = " ".join(words[:8]).strip(" ,.;:")
    return _sentence(subject)[:80]


def _body_from(text: str, about: str) -> str:
    if about:
        return f"Hi,\n\n{_sentence(about)}.\n\nSent with Gravity AI."
    return f"Hi,\n\n{_sentence(text) if text else 'Just wanted to reach out.'}\n\nSent with Gravity AI."


def _extract_details(text: str) -> dict:
    body_match = re.search(r"\b(?:saying|that says|with the message|message:?|telling (?:them|him|her)|"
                           r"to tell (?:them|him|her))\s+(.+)$", text, re.I)
    about_match = re.search(r"\b(?:about|regarding|re:)\s+(.+)$", text, re.I)
    body = ""
    about = ""
    if body_match:
        body = body_match.group(1).strip(" .")
    if about_match:
        about = about_match.group(1).strip(" .")
    return {"body": body, "about": about}


def maybe_start(ctx: ToolContext, text: str) -> Optional[dict]:
    """Detect an incomplete email/doc/sheet request and start slot filling."""
    lower = text.lower().strip()

    email_intent = any(phrase in lower for phrase in [
        "send an email", "send a email", "send email", "send a mail", "send mail", "shoot an email",
        "email someone", "send a message", "draft an email", "draft a email", "draft a mail",
        "compose an email", "compose a mail", "write an email", "write a mail", "compose a message",
        "email to", "mail to",
    ])
    if not email_intent:
        return None

    recipient_match = EMAIL_RE.search(text)
    details = _extract_details(text)
    wants_send = any(word in lower for word in ["send", "shoot", "fire off", "deliver"])
    wants_draft = any(word in lower for word in ["draft", "compose", "write"]) and not wants_send

    pending = {
        "kind": "email",
        "stage": "recipient",
        "to": recipient_match.group(1) if recipient_match else "",
        "subject": "",
        "body": details["body"] or (_body_from(text, details["about"]) if details["about"] else ""),
        "mode": "send" if wants_send else "draft",
        "created_at": time.time(),
    }

    if not pending["to"]:
        db.set_pending_action(ctx.user_id, pending)
        return _reply("Sure — who should I send it to? Say the email address.")

    # Recipient is known. If there is no content yet, ask for it.
    if not details["body"] and not details["about"]:
        pending["stage"] = "content"
        db.set_pending_action(ctx.user_id, pending)
        return _reply(f"What should the email to {pending['to']} say?")

    if not pending["subject"]:
        pending["subject"] = _subject_from(pending["body"])
    pending["stage"] = "confirm"
    db.set_pending_action(ctx.user_id, pending)
    verb = "send" if pending["mode"] == "send" else "open"
    return _reply(
        f"I have it ready for {pending['to']} — subject \"{pending['subject']}\". "
        f"Say \"{verb} it\" to go ahead, or tell me what to change."
    )


def maybe_start_routine(ctx: ToolContext, text: str) -> Optional[dict]:
    """Draft a scheduled routine from plain speech, then ask before saving."""
    from backend import routines

    draft = routines.parse_request(text)
    if not draft:
        return None
    db.set_pending_action(ctx.user_id, {"kind": "routine", "stage": "confirm", "draft": draft,
                                        "created_at": time.time()})
    progress.publish_plan(ctx.user_id, [{
        "tool": draft["steps"][0]["tool"],
        "label": draft["summary"],
        "destructive": draft["steps"][0]["tool"] in {"send_email", "run_integration"},
    }], source="routine")
    return _reply(
        f"Plan: {draft['summary']}. It will first ask for your approval at run time. "
        "Say \"create it\" to save the routine, or \"cancel\" to drop it."
    )


def maybe_start_doc(ctx: ToolContext, text: str) -> Optional[dict]:
    lower = text.lower().strip()
    doc_match = re.match(r"^(?:please\s+)?(?:create|make|start|new)\s+(?:a\s+|an\s+)?(?:new\s+)?"
                         r"(?:google\s+)?(?:doc|document)(?:\s+(?:called|named|titled|for|about))?\s*(.*)$",
                         text, re.I)
    sheet_match = re.match(r"^(?:please\s+)?(?:create|make|start|new)\s+(?:a\s+|an\s+)?(?:new\s+)?"
                           r"(?:google\s+)?(?:spread)?sheet(?:\s+(?:called|named|titled|for|about))?\s*(.*)$",
                           text, re.I)
    if not doc_match and not sheet_match:
        return None

    is_sheet = bool(sheet_match)
    title = (sheet_match or doc_match).group(1).strip(" .")
    kind = "sheet" if is_sheet else "doc"
    if not title:
        db.set_pending_action(ctx.user_id, {"kind": kind, "stage": "title", "created_at": time.time()})
        noun = "spreadsheet" if is_sheet else "document"
        return _reply(f"What should the {noun} be called?")

    pending = {"kind": kind, "stage": "ready", "title": title, "created_at": time.time()}
    db.set_pending_action(ctx.user_id, pending)
    return execute_pending(ctx, pending)


def _finish_email(ctx: ToolContext, pending: dict, send: bool) -> dict:
    to = pending.get("to", "")
    subject = pending.get("subject") or _subject_from(pending.get("body", ""))
    body = pending.get("body") or _body_from("", "")
    tool = "send_email" if send else "draft_email"
    args = {"to": to, "subject": subject, "body": body}
    # The slot-filling flow already asked "say send it to confirm". Do not ask
    # the same question twice; the generic guard covers model-initiated sends.
    if send:
        args["confirmed"] = True
    result = execute_tool(tool, args, ctx)
    _clear(ctx.user_id)

    action = _action(tool, {"to": to, "subject": subject, "body": body}, result)
    if result.get("ok") and result.get("sent"):
        return _reply(result.get("message") or f"Email sent to {to}.", [action])
    if result.get("ok") and not send and result.get("draft_open"):
        return _reply(f"Opened the Gmail draft for {to}. Press Send when you are ready.", [action])
    if result.get("ok") and not send:
        return _reply(result.get("message") or f"Draft ready for {to}.", [action])
    return _reply(result.get("message") or "I couldn't send that email.", [action])


def execute_pending(ctx: ToolContext, pending: dict) -> dict:
    kind = pending.get("kind")
    if kind == "doc":
        result = execute_tool("create_doc", {"title": pending.get("title", ""),
                                             "text": pending.get("text", "")}, ctx)
        _clear(ctx.user_id)
        action = _action("create_doc", {"title": pending.get("title", "")}, result)
        return _reply(result.get("message") or "Created the document.", [action])
    if kind == "sheet":
        result = execute_tool("create_sheet", {"title": pending.get("title", "")}, ctx)
        _clear(ctx.user_id)
        action = _action("create_sheet", {"title": pending.get("title", "")}, result)
        return _reply(result.get("message") or "Created the spreadsheet.", [action])
    if kind == "email":
        return _finish_email(ctx, pending, send=pending.get("mode") == "send")
    if kind == "routine":
        draft = pending.get("draft") or {}
        result = execute_tool("create_routine", {
            "name": draft.get("name", "Gravity routine"),
            "schedule": draft.get("schedule", ""),
            "steps": draft.get("steps") or [],
        }, ctx)
        _clear(ctx.user_id)
        action = _action("create_routine", draft, result)
        return _reply(result.get("message") or "Routine saved.", [action])
    _clear(ctx.user_id)
    return _reply("I dropped that pending action.")


def _handle_confirmation(ctx: ToolContext, text: str) -> Optional[dict]:
    """A model/tool proposed an outward action; wait for a spoken yes or no."""
    proposed = guard.pending(ctx.user_id)
    if not proposed:
        return None
    verdict = guard.verdict(text)
    if verdict == "cancel":
        guard.cancel(ctx.user_id)
        return _reply("Cancelled. Nothing was sent, posted or created.")
    if verdict == "confirm":
        payload = guard.consume(ctx.user_id)
        if not payload:
            return None
        args = dict(payload.get("args") or {})
        args["confirmed"] = True
        result = execute_tool(str(payload.get("tool") or ""), args, ctx)
        action = _action(str(payload.get("tool") or ""), args, result)
        return _reply(result.get("message") or "Done.", [action])
    if _looks_like_new_command(text):
        guard.cancel(ctx.user_id)
        return None
    return _reply(f"Say \"confirm\" to {proposed.get('summary', 'go ahead')}, or \"cancel\" to stop. Nothing has happened yet.")


def handle_pending(ctx: ToolContext, text: str) -> Optional[dict]:
    """Consume a reply to Gravity's previous slot-filling question."""
    confirmation = _handle_confirmation(ctx, text)
    if confirmation:
        return confirmation
    pending = db.get_pending_action(ctx.user_id)
    if not pending:
        return None
    if not _fresh(pending):
        _clear(ctx.user_id)
        return None

    lower = text.lower().strip()
    stage = pending.get("stage")

    if lower in NEGATIVE or re.fullmatch(r"(?:no|nope|cancel|stop|never ?mind)[.!]?", lower):
        _clear(ctx.user_id)
        return _reply("Okay, I stopped that. Nothing was sent.")

    kind = pending.get("kind")

    if kind == "calendar_override":
        override = lower in AFFIRMATIVE or lower.startswith(("book", "create", "save", "yes"))
        if override:
            args = dict(pending.get("args") or {})
            args["ignore_conflict"] = True
            args["confirmed"] = True
            result = execute_tool("create_calendar_event", args, ctx)
            _clear(ctx.user_id)
            action = _action("create_calendar_event", args, result)
            return _reply(result.get("message") or "Done.", [action])
        if lower in NEGATIVE or _looks_like_new_command(text):
            _clear(ctx.user_id)
            return _reply("Okay, I left the calendar alone.") if lower in NEGATIVE else None
        return _reply("Say \"book anyway\" to create it despite the conflict, or \"cancel\" to stop.")

    if kind == "routine" and stage == "confirm":
        saving = (lower in AFFIRMATIVE or lower.startswith(("create", "save", "make it", "set it"))
                  or lower.startswith("yes"))
        if saving:
            return execute_pending(ctx, pending)
        if lower in NEGATIVE or _looks_like_new_command(text):
            _clear(ctx.user_id)
            return _reply("Okay, I did not save that routine.") if lower in NEGATIVE else None
        return _reply("Say \"create it\" to save the routine, or \"cancel\" to drop it.")

    if kind == "email":
        if stage == "recipient":
            match = EMAIL_RE.search(text)
            if not match:
                if lower in {"me", "myself", "my email"}:
                    address = db.get_user_email(ctx.user_id)
                    if address:
                        pending["to"] = address
                    else:
                        return _reply("I could not find your own email address.")
                elif _looks_like_new_command(text):
                    _clear(ctx.user_id)
                    return None
                else:
                    return _reply("I need an email address, like name@example.com. Who should it go to?")
            else:
                pending["to"] = match.group(1)
            # Anything after the address can be the message.
            rest = EMAIL_RE.sub("", text).strip(" ,.-")
            rest = re.sub(r"^(?:and\s+)?(?:say|saying|tell (?:them|him|her)|about|that)\s+", "", rest, flags=re.I)
            if rest:
                pending["body"] = _body_from(rest, rest)
                pending["subject"] = _subject_from(rest)
                pending["stage"] = "confirm"
                db.set_pending_action(ctx.user_id, pending)
                return _reply(
                    f"Ready to send to {pending['to']} with subject \"{pending['subject']}\". "
                    "Say \"send it\" to confirm."
                )
            pending["stage"] = "content"
            db.set_pending_action(ctx.user_id, pending)
            return _reply(f"What should the email to {pending['to']} say?")

        if stage == "content":
            if _looks_like_new_command(text):
                _clear(ctx.user_id)
                return None
            pending["body"] = _body_from(text, "")
            pending["subject"] = _subject_from(text)
            pending["stage"] = "confirm"
            db.set_pending_action(ctx.user_id, pending)
            if pending.get("mode") == "send":
                ask = "Say \"send it\" to confirm, or \"open it\" to review in Gmail first."
            else:
                ask = "Say \"open it\" to open the Gmail draft, or \"send it\" to send now."
            return _reply(
                f"I have it ready for {pending['to']} with subject \"{pending['subject']}\". {ask}"
            )

        if stage == "confirm":
            if lower in AFFIRMATIVE or lower.startswith("send") or lower.startswith("go ahead"):
                pending["mode"] = "send" if not lower.startswith("open") else "draft"
                db.set_pending_action(ctx.user_id, pending)
                return execute_pending(ctx, pending)
            if _looks_like_new_command(text):
                _clear(ctx.user_id)
                return None
            # Treat non-command text as a requested change to the body.
            pending["body"] = _body_from(text, "")
            pending["subject"] = _subject_from(text)
            db.set_pending_action(ctx.user_id, pending)
            return _reply(
                f"Updated. Ready to send to {pending['to']} with subject \"{pending['subject']}\". "
                "Say \"send it\" to confirm."
            )

    if kind in {"doc", "sheet"} and stage == "title":
        if _looks_like_new_command(text):
            _clear(ctx.user_id)
            return None
        pending["title"] = text.strip(" .")
        pending["stage"] = "ready"
        db.set_pending_action(ctx.user_id, pending)
        return execute_pending(ctx, pending)

    _clear(ctx.user_id)
    return None
