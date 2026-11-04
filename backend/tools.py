"""The real action layer for Gravity AI.

Each function below performs a visible action (database write, email send, file
creation, native desktop control). The LLM only chooses tools and arguments;
these functions are the source of truth and audit everything they do.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional
from urllib.parse import quote_plus

import httpx

from backend import db, google_api, knowledge_store, oauth_google, oauth_openai
from backend.computer_control import controller
from backend.secrets_store import get_key

CURRENCY_MAP = {"₹": "INR", "rs": "INR", "rupee": "INR", "rupees": "INR", "inr": "INR",
                "$": "USD", "dollar": "USD", "dollars": "USD", "usd": "USD",
                "€": "EUR", "euro": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP"}


@dataclass
class ToolContext:
    user_id: int
    transcript: str = ""
    source: str = "voice"
    model: str = ""
    settings: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.settings:
            self.settings = db.get_settings(self.user_id)


def _normalize_currency(value: str) -> str:
    return CURRENCY_MAP.get((value or "INR").strip().lower(), (value or "INR").upper()[:8])


def _parse_dt(value: str) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone()


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.replace(microsecond=0).isoformat() if dt else None


def _human(dt_value: Optional[str]) -> str:
    dt = _parse_dt(dt_value or "")
    if not dt:
        return "no due date"
    now = datetime.now().astimezone()
    days = (dt.date() - now.date()).days
    time_text = dt.strftime("%I:%M %p").lstrip("0")
    if days == 0:
        return f"today at {time_text}"
    if days == 1:
        return f"tomorrow at {time_text}"
    if 1 < days < 7:
        return f"{dt.strftime('%A')} at {time_text}"
    return dt.strftime("%b %d at %I:%M %p").replace(" 0", " ")


def _priority(value: str) -> str:
    value = (value or "medium").lower()
    return value if value in {"low", "medium", "high", "urgent"} else "medium"


def _email_ok(value: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value or ""))


def _audit(ctx: ToolContext, tool: str, args: dict, result: dict) -> None:
    status = "success" if result.get("ok") else result.get("status", "error")
    db.add_audit(
        ctx.user_id,
        transcript=ctx.transcript,
        intent=tool,
        tool=tool,
        tool_input=args,
        tool_result=result,
        status=status,
        source=ctx.source,
        model=ctx.model,
    )


# ---------------------------------------------------------------------------
# Tool schemas (OpenAI-compatible function format)
# ---------------------------------------------------------------------------

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "log_expense",
            "description": "Record a real expense in the user's ledger. Use for purchases, bills, fares, food, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short description, e.g. Lunch at cafeteria"},
                    "amount": {"type": "number"},
                    "currency": {"type": "string", "description": "INR, USD, EUR, GBP, or a symbol"},
                    "category": {"type": "string", "description": "Food, Travel, Education, Bills, Shopping, Health, Other"},
                    "payment_method": {"type": "string"},
                    "notes": {"type": "string"},
                    "spent_at": {"type": "string", "description": "ISO 8601 datetime; omit for now"}
                },
                "required": ["title", "amount"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_task",
            "description": "Create a real reminder/task with an optional due date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "due_at": {"type": "string", "description": "ISO 8601 local datetime, e.g. 2026-11-06T09:00:00+05:30"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                    "category": {"type": "string"},
                    "notes": {"type": "string"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "Open a real grievance/support ticket with triage priority and department.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "department": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "draft_email",
            "description": ("Save an email draft. Uses the connected Gmail account when available; "
                            "otherwise saves a local draft. Use when the user says draft/write but not send."),
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"}
                },
                "required": ["to", "subject", "body"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "send_email",
            "description": ("Send a real email. Uses the connected Gmail account when available, "
                            "otherwise the user's SMTP server. If neither is configured it saves a draft."),
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"}
                },
                "required": ["to", "subject", "body"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": "Save a durable note to the user's Markdown knowledge store.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "tags": {"type": "string"}
                },
                "required": ["title", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_notes",
            "description": "Search the user's personal notes and knowledge base.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_calendar_event",
            "description": ("Create a real calendar event. Uses Google Calendar when connected, and always writes "
                            "a local .ics record."),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "starts_at": {"type": "string", "description": "ISO 8601 local datetime"},
                    "ends_at": {"type": "string", "description": "ISO 8601 local datetime"},
                    "location": {"type": "string"},
                    "notes": {"type": "string"}
                },
                "required": ["title", "starts_at"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_calendar_events",
            "description": "List upcoming calendar events from Google Calendar, or local events when Google is not connected.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer"}}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "export_expenses",
            "description": "Export the user's expense ledger to a real CSV file.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Open a native macOS application by name.",
            "parameters": {
                "type": "object",
                "properties": {"app_name": {"type": "string"}},
                "required": ["app_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Open an http(s) URL in the default browser.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "play_youtube",
            "description": ("Play a song, artist, album or video on YouTube. Resolves the best match and "
                            "opens the video with autoplay. Use this for any request like "
                            "'play <something> on YouTube' instead of only opening a search page."),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Song, artist, album or video to play."}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "control_mouse",
            "description": "Move or click the real macOS mouse pointer. Requires Accessibility permission.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["move", "click", "double_click", "right_click"]},
                    "x": {"type": "number"},
                    "y": {"type": "number"}
                },
                "required": ["action", "x", "y"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type real text into the currently focused macOS app.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "press_key",
            "description": "Press a real key or shortcut, e.g. enter, tab, escape, cmd+space, cmd+c, cmd+v, cmd+tab.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": "Capture the real desktop screen (requires Screen Recording permission).",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard",
            "description": "Read or write the macOS clipboard.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["read", "write"]},
                    "text": {"type": "string"}
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notify",
            "description": "Show a real macOS notification.",
            "parameters": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "message": {"type": "string"}},
                "required": ["title", "message"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_shortcut",
            "description": "Run a named Apple Shortcut installed on this Mac.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_status",
            "description": "Get live system status: time, active app, mouse position, permissions, and counts.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_data",
            "description": "Read the user's real records. Use before answering questions about their data.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["expenses", "tasks", "tickets", "notes", "emails"]},
                    "limit": {"type": "integer"}
                },
                "required": ["kind"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_task",
            "description": "Mark a task complete/incomplete by id.",
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "integer"}, "completed": {"type": "boolean"}},
                "required": ["task_id", "completed"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_ticket",
            "description": "Change a ticket status by id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "integer"},
                    "status": {"type": "string", "enum": ["open", "in_progress", "resolved"]}
                },
                "required": ["ticket_id", "status"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "append_to_sheet",
            "description": ("Append a row to Google Sheets when the user is connected; otherwise use the configured "
                            "Apps Script/Zapier webhook."),
            "parameters": {
                "type": "object",
                "properties": {
                    "values": {"type": "object", "description": "Column/value pairs to append"},
                    "spreadsheet_id": {"type": "string", "description": "Google Sheets ID; defaults to the saved sheet"},
                    "range": {"type": "string", "description": "A1 range or sheet name, e.g. Sheet1!A1"},
                    "sheet_title": {"type": "string", "description": "Sheet tab name for header alignment"}
                },
                "required": ["values"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_sheet",
            "description": "Create a new Google Sheets spreadsheet in the connected Google account.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "sheet_title": {"type": "string"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_sheet",
            "description": "Read values from a Google Sheets spreadsheet.",
            "parameters": {
                "type": "object",
                "properties": {
                    "spreadsheet_id": {"type": "string"},
                    "range": {"type": "string", "description": "A1 notation, e.g. Sheet1!A1:D20"}
                },
                "required": ["spreadsheet_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_gmail",
            "description": "Search the connected Gmail mailbox with a Gmail query (e.g. from:alice subject:invoice).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_gmail",
            "description": "Read a specific Gmail message by id.",
            "parameters": {
                "type": "object",
                "properties": {"message_id": {"type": "string"}},
                "required": ["message_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_doc",
            "description": "Create a new Google Doc with optional initial text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "text": {"type": "string"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "append_to_doc",
            "description": "Append text to the end of an existing Google Doc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {"type": "string"},
                    "text": {"type": "string"}
                },
                "required": ["document_id", "text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_doc",
            "description": "Read the text of a Google Doc by id.",
            "parameters": {
                "type": "object",
                "properties": {"document_id": {"type": "string"}},
                "required": ["document_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_drive",
            "description": "Search the connected Google Drive for files and folders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"}
                },
                "required": ["query"]
            }
        }
    },
]


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def execute_tool(name: str, args: dict, ctx: ToolContext) -> dict:
    args = args or {}
    try:
        fn = globals().get(f"_tool_{name}")
        if not fn:
            result = {"ok": False, "message": f"Unknown tool: {name}"}
        else:
            result = fn(args, ctx)
        if not isinstance(result, dict):
            result = {"ok": True, "result": result}
        result.setdefault("ok", False)
    except ValueError as exc:
        result = {"ok": False, "message": str(exc)}
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
    _audit(ctx, name, args, result)
    return result


def _tool_log_expense(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    amount = float(args.get("amount") or 0)
    row = db.add_expense(
        ctx.user_id,
        title=title,
        amount=amount,
        currency=_normalize_currency(str(args.get("currency") or "INR")),
        category=str(args.get("category") or "General").strip(),
        payment_method=str(args.get("payment_method") or "Card").strip(),
        notes=str(args.get("notes") or ""),
        spent_at=_iso(_parse_dt(str(args.get("spent_at") or ""))) or None,
    )
    return {"ok": True, "message": f"Logged {row['currency']} {row['amount']:g} for {row['title']} under {row['category']}.",
            "data": row}


def _tool_create_task(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Task title is required."}
    due = _parse_dt(str(args.get("due_at") or ""))
    row = db.add_task(
        ctx.user_id, title=title, due_at=_iso(due), priority=_priority(str(args.get("priority") or "medium")),
        category=str(args.get("category") or "General"), notes=str(args.get("notes") or ""),
    )
    return {"ok": True, "message": f"Reminder set for {row['title']} ({_human(row['due_at'])}).", "data": row}


def _tool_create_ticket(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Ticket title is required."}
    row = db.add_ticket(
        ctx.user_id, title=title, description=str(args.get("description") or ""),
        department=str(args.get("department") or "General Support"),
        priority=_priority(str(args.get("priority") or "medium")),
    )
    return {"ok": True, "message": f"Ticket {row['ticket_number']} opened for {row['department']} ({row['priority']} priority).",
            "data": row}


def _validate_email(args: dict) -> tuple[str, str, str] | dict:
    to = str(args.get("to") or "").strip()
    subject = str(args.get("subject") or "").strip()
    body = str(args.get("body") or "").strip()
    if not _email_ok(to):
        return {"ok": False, "message": f"'{to}' is not a valid email address."}
    if not subject:
        return {"ok": False, "message": "Email subject is required."}
    if not body:
        return {"ok": False, "message": "Email body is required."}
    return to, subject, body


def _google_workspace_ready(user_id: int) -> bool:
    return bool(oauth_google.access_token_silent(user_id, "workspace"))


def _tool_draft_email(args: dict, ctx: ToolContext) -> dict:
    parsed = _validate_email(args)
    if isinstance(parsed, dict):
        return parsed
    to, subject, body = parsed
    if _google_workspace_ready(ctx.user_id):
        try:
            result = google_api.gmail_draft(ctx.user_id, to, subject, body,
                                            str(ctx.settings.get("email_from") or ""))
            row = db.add_email(ctx.user_id, to, subject, body, status="draft")
            return {
                "ok": True,
                "message": f"Gmail draft saved for {to}.",
                "data": {**row, "gmail": result},
                "preview_url": "https://mail.google.com/mail/u/0/#drafts",
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Gmail rejected the draft: {exc}"}
    row = db.add_email(ctx.user_id, to, subject, body, status="draft")
    return {"ok": True, "message": f"Draft saved for {to}.", "data": row}


def _tool_send_email(args: dict, ctx: ToolContext) -> dict:
    parsed = _validate_email(args)
    if isinstance(parsed, dict):
        return parsed
    to, subject, body = parsed
    settings = ctx.settings

    if _google_workspace_ready(ctx.user_id):
        try:
            result = google_api.gmail_send(ctx.user_id, to, subject, body,
                                           str(settings.get("email_from") or ""))
            row = db.add_email(ctx.user_id, to, subject, body, status="sent")
            return {
                "ok": True,
                "sent": True,
                "message": f"Email sent to {to} through Gmail.",
                "data": {**row, "gmail": result},
                "preview_url": "https://mail.google.com/mail/u/0/#sent",
            }
        except Exception as exc:  # noqa: BLE001
            row = db.add_email(ctx.user_id, to, subject, body, status="failed", error=str(exc)[:500])
            return {"ok": False, "sent": False, "message": f"Gmail rejected the send: {exc}", "data": row}

    host = settings.get("smtp_host", "").strip()
    user = settings.get("smtp_user", "").strip()
    password = get_key(ctx.user_id, "smtp_password")
    sender = settings.get("email_from", "").strip() or user

    if not (host and user and password and sender):
        # Neither Gmail API nor SMTP is configured.
        # Open a Gmail compose URL pre-filled — no credential setup needed.
        from urllib.parse import quote as _q
        compose_url = (
            "https://mail.google.com/mail/?view=cm"
            f"&to={_q(to)}"
            f"&su={_q(subject)}"
            f"&body={_q(body)}"
        )
        result = controller.open_url(compose_url)
        row = db.add_email(ctx.user_id, to, subject, body, status="draft")
        return {
            "ok": True,
            "sent": False,
            "opened_compose": True,
            "message": (
                f"Opened Gmail compose window for {to}. "
                "Review the message in your browser and hit Send."
            ),
            "data": row,
            "preview_url": compose_url,
        }

    import smtplib
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    port = int(settings.get("smtp_port") or 587)
    security = (settings.get("smtp_security") or "starttls").lower()
    try:
        if security == "ssl" or port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=25)
        else:
            server = smtplib.SMTP(host, port, timeout=25)
            if security != "none":
                server.starttls()
        server.login(user, password)
        server.send_message(msg)
        server.quit()
        row = db.add_email(ctx.user_id, to, subject, body, status="sent")
        return {"ok": True, "sent": True, "message": f"Email sent to {to}.", "data": row}
    except Exception as exc:  # noqa: BLE001
        row = db.add_email(ctx.user_id, to, subject, body, status="failed", error=str(exc)[:500])
        return {"ok": False, "sent": False, "message": f"SMTP rejected the send: {exc}", "data": row}


def _tool_save_note(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "Note").strip()
    content = str(args.get("content") or "").strip()
    if not content:
        return {"ok": False, "message": "Note content is empty."}
    tags = str(args.get("tags") or "")
    path = knowledge_store.save_note(ctx.user_id, title, content, tags)
    row = db.add_note(ctx.user_id, title, content, tags, path)
    return {"ok": True, "message": f"Saved note '{title}' to your knowledge base.", "data": row}


def _tool_search_notes(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("query") or "").strip()
    rows = db.search_notes(ctx.user_id, query, limit=8)
    return {"ok": True, "count": len(rows),
            "message": f"Found {len(rows)} note(s) matching '{query}'.",
            "data": [{"id": r["id"], "title": r["title"], "content": r["content"][:800], "updated_at": r["updated_at"]}
                     for r in rows]}


def _tool_create_calendar_event(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    start = _parse_dt(str(args.get("starts_at") or ""))
    if not title or not start:
        return {"ok": False, "message": "Event title and a valid start time are required."}
    end = _parse_dt(str(args.get("ends_at") or "")) or (start + timedelta(hours=1))
    location = str(args.get("location") or "")
    notes = str(args.get("notes") or "")
    path = knowledge_store.write_event_ics(
        ctx.user_id, title, _iso(start), _iso(end), location, notes,
    )
    row = db.add_event(ctx.user_id, title, _iso(start), _iso(end), location, notes, path)

    google_event = None
    if _google_workspace_ready(ctx.user_id):
        try:
            google_event = google_api.calendar_create(
                ctx.user_id, title, _iso(start), _iso(end), location, notes,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "message": f"Google Calendar rejected the event: {exc}",
                "data": {**row, "google_error": str(exc)},
                "file": path,
            }

    message = f"Calendar event '{title}' created for {_human(row['starts_at'])}"
    message += " in Google Calendar." if google_event else "."
    return {
        "ok": True,
        "message": message,
        "data": {**row, "google": google_event},
        "file": path,
        "preview_url": (google_event or {}).get("html_link") or "",
    }


def _tool_list_calendar_events(args: dict, ctx: ToolContext) -> dict:
    limit = max(1, min(int(args.get("limit") or 10), 50))
    if _google_workspace_ready(ctx.user_id):
        try:
            rows = google_api.calendar_list(ctx.user_id, limit=limit)
            return {"ok": True, "message": f"Read {len(rows)} Google Calendar event(s).", "data": rows}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Could not read Google Calendar: {exc}"}
    rows = db.list_events(ctx.user_id)[:limit]
    return {"ok": True, "message": f"Read {len(rows)} local event(s). Google Calendar is not connected.", "data": rows}


def _tool_export_expenses(args: dict, ctx: ToolContext) -> dict:
    rows = db.list_expenses(ctx.user_id)
    folder = knowledge_store.export_dir(ctx.user_id)
    path = os.path.join(folder, f"expenses-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(db.expenses_csv(ctx.user_id))
    return {"ok": True, "message": f"Exported {len(rows)} expense(s) to CSV.", "file": path, "count": len(rows)}


def _tool_open_app(args: dict, ctx: ToolContext) -> dict:
    result = controller.open_app(str(args.get("app_name") or ""))
    ok = result.get("status") == "success"
    return {"ok": ok, "message": f"Opened {result.get('app')}." if ok else result.get("message", "Could not open app."),
            "data": result}


def _tool_open_url(args: dict, ctx: ToolContext) -> dict:
    result = controller.open_url(str(args.get("url") or ""))
    ok = result.get("status") == "success"
    return {"ok": ok, "message": f"Opened {args.get('url')}." if ok else result.get("message", "Could not open URL."),
            "data": result}


YOUTUBE_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")


def _youtube_first_video(query: str) -> tuple[Optional[str], str]:
    """Resolve a search phrase to the top YouTube video id and title."""
    url = "https://www.youtube.com/results?search_query=" + quote_plus(query) + "&sp=EgIQAQ%253D%253D"
    headers = {
        "User-Agent": YOUTUBE_UA,
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "CONSENT=YES+cb.20220419-08-p0.en+FX+111",
    }
    try:
        response = httpx.get(url, headers=headers, timeout=12, follow_redirects=True)
    except Exception:  # noqa: BLE001
        return None, ""
    if response.status_code != 200:
        return None, ""
    text = response.text
    match = re.search(
        r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".{0,2000}?'
        r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"\}\]',
        text,
        re.S,
    )
    if match:
        title = ""
        try:
            title = json.loads(f'"{match.group(2)}"').strip()
        except Exception:  # noqa: BLE001
            title = match.group(2)
        return match.group(1), title
    ids = re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', text)
    if not ids:
        ids = re.findall(r"/vi/([A-Za-z0-9_-]{11})/", text)
    return (ids[0] if ids else None), ""


def _youtube_title(video_id: str) -> str:
    try:
        response = httpx.get(
            f"https://www.youtube.com/oembed?url=https%3A//www.youtube.com/watch%3Fv%3D{video_id}&format=json",
            headers={"User-Agent": YOUTUBE_UA},
            timeout=8,
        )
        if response.status_code == 200:
            return str(response.json().get("title") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _tool_play_youtube(args: dict, ctx: ToolContext) -> dict:
    query = re.sub(r"\s+", " ", str(args.get("query") or "")).strip(" .")
    query = re.sub(r"\b(?:on|via|from)\s+you\s?tube\b", "", query, flags=re.I).strip(" .")
    if not query:
        return {"ok": False, "message": "Tell me what to play and I will open it on YouTube."}

    video_id, scraped_title = _youtube_first_video(query)
    if not video_id:
        search_url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        result = controller.open_url(search_url)
        ok = result.get("status") == "success"
        return {
            "ok": ok,
            "message": (f'I could not pick a specific video, so I opened YouTube search for "{query}".'
                        if ok else result.get("message", "Could not open YouTube.")),
            "data": {"query": query, "search_url": search_url, "autoplay": False},
        }

    title = _youtube_title(video_id) or scraped_title
    watch_url = f"https://www.youtube.com/watch?v={video_id}&autoplay=1&mute=0"
    result = controller.open_url(watch_url)
    ok = result.get("status") == "success"
    label = f'"{title}"' if title else "the best match"
    return {
        "ok": ok,
        "message": (f"Playing {label} on YouTube." if ok
                    else result.get("message", "Could not open YouTube.")),
        "data": {"query": query, "video_id": video_id, "title": title,
                 "url": watch_url, "autoplay": True, "opened": ok},
    }


def _tool_control_mouse(args: dict, ctx: ToolContext) -> dict:
    action = str(args.get("action") or "move")
    x, y = float(args.get("x") or 0), float(args.get("y") or 0)
    if action == "click":
        result = controller.click(x, y)
    elif action == "double_click":
        result = controller.click(x, y, clicks=2)
    elif action == "right_click":
        result = controller.click(x, y, button="right")
    else:
        result = controller.move_mouse(x, y)
    ok = result.get("status") == "success"
    return {"ok": ok, "status": result.get("status", "error"),
            "message": f"{action.replace('_', ' ').title()} at ({x:g}, {y:g})." if ok else result.get("message", "Desktop control failed."),
            "data": result}


def _tool_type_text(args: dict, ctx: ToolContext) -> dict:
    text = str(args.get("text") or "")
    result = controller.type_text(text)
    ok = result.get("status") == "success"
    return {"ok": ok, "status": result.get("status", "error"),
            "message": f"Typed {len(text)} characters." if ok else result.get("message", "Typing failed."),
            "data": result}


def _tool_press_key(args: dict, ctx: ToolContext) -> dict:
    key = str(args.get("key") or "")
    result = controller.press_key(key)
    ok = result.get("status") == "success"
    return {"ok": ok, "status": result.get("status", "error"),
            "message": f"Pressed {key}." if ok else result.get("message", "Key press failed."), "data": result}


def _tool_take_screenshot(args: dict, ctx: ToolContext) -> dict:
    result = controller.screenshot()
    if result.get("status") == "success":
        return {"ok": True, "message": "Screenshot captured.", "data": result,
                "preview_url": "/api/computer/screenshot"}
    return {"ok": False, "status": result.get("status", "error"),
            "message": result.get("message", "Screenshot failed."), "data": result}


def _tool_clipboard(args: dict, ctx: ToolContext) -> dict:
    action = str(args.get("action") or "read")
    if action == "write":
        result = controller.clipboard_write(str(args.get("text") or ""))
        return {"ok": result.get("status") == "success",
                "message": "Copied to clipboard." if result.get("status") == "success" else result.get("message"),
                "data": result}
    result = controller.clipboard_read()
    return {"ok": result.get("status") == "success", "message": "Read the clipboard.",
            "data": result}


def _tool_notify(args: dict, ctx: ToolContext) -> dict:
    result = controller.notify(str(args.get("title") or "Gravity AI"), str(args.get("message") or ""))
    return {"ok": result.get("status") == "success", "message": "Notification sent.", "data": result}


def _tool_run_shortcut(args: dict, ctx: ToolContext) -> dict:
    result = controller.run_shortcut(str(args.get("name") or ""))
    ok = result.get("status") == "success"
    return {"ok": ok, "message": f"Ran shortcut '{args.get('name')}'." if ok else result.get("message", "Shortcut failed."),
            "data": result}


def _tool_get_system_status(args: dict, ctx: ToolContext) -> dict:
    import shutil
    usage = shutil.disk_usage(os.path.expanduser("~"))
    data = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "permissions": controller.check_permissions(),
        "mouse": controller.mouse_position(),
        "active_window": controller.active_window(),
        "disk_free_gb": round(usage.free / (1024 ** 3), 1),
        "counts": db.dashboard(ctx.user_id),
        "provider": ctx.settings.get("provider", "local"),
    }
    return {"ok": True, "message": "System status collected.", "data": data}


def _tool_list_data(args: dict, ctx: ToolContext) -> dict:
    kind = str(args.get("kind") or "tasks")
    limit = max(1, min(int(args.get("limit") or 10), 50))
    getters = {
        "expenses": db.list_expenses,
        "tasks": db.list_tasks,
        "tickets": db.list_tickets,
        "notes": db.list_notes,
        "emails": db.list_emails,
    }
    if kind not in getters:
        return {"ok": False, "message": f"Unknown data kind: {kind}"}
    rows = getters[kind](ctx.user_id)[:limit]
    return {"ok": True, "message": f"Read {len(rows)} {kind} record(s).", "data": rows}


def _tool_update_task(args: dict, ctx: ToolContext) -> dict:
    task_id = int(args.get("task_id") or 0)
    completed = bool(args.get("completed"))
    try:
        current = [t for t in db.list_tasks(ctx.user_id) if t["id"] == task_id]
        if not current:
            return {"ok": False, "message": f"Task {task_id} was not found."}
        if bool(current[0]["status"] == "completed") != completed:
            row = db.toggle_task(ctx.user_id, task_id)
        else:
            row = current[0]
        return {"ok": True, "message": f"Task marked {'complete' if completed else 'pending'}.", "data": row}
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}


def _tool_update_ticket(args: dict, ctx: ToolContext) -> dict:
    ticket_id = int(args.get("ticket_id") or 0)
    status = str(args.get("status") or "open")
    try:
        row = db.set_ticket_status(ctx.user_id, ticket_id, status)
        return {"ok": True, "message": f"Ticket {row['ticket_number']} is now {status.replace('_', ' ')}.", "data": row}
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}


def _tool_append_to_sheet(args: dict, ctx: ToolContext) -> dict:
    values = args.get("values") or {}
    if not isinstance(values, (dict, list)):
        return {"ok": False, "message": "values must be an object of column/value pairs or a list of rows."}
    spreadsheet_id = str(args.get("spreadsheet_id") or ctx.settings.get("google_sheet_id") or "").strip()
    if _google_workspace_ready(ctx.user_id) and spreadsheet_id:
        try:
            result = google_api.sheets_append(
                ctx.user_id,
                spreadsheet_id,
                values,
                str(args.get("range") or "A1"),
                str(args.get("sheet_title") or ""),
            )
            return {
                "ok": True,
                "message": f"Appended {result.get('rows', 1)} row(s) to Google Sheets.",
                "data": result,
                "preview_url": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Google Sheets rejected the append: {exc}"}
    if _google_workspace_ready(ctx.user_id) and not spreadsheet_id:
        return {
            "ok": False,
            "needs_setup": "sheet",
            "message": "Google is connected. Add a spreadsheet ID in Settings → Data, or pass one to this tool.",
        }

    url = (ctx.settings.get("sheet_webhook") or "").strip()
    if not url.startswith("https://"):
        return {"ok": False, "needs_setup": "sheet",
                "message": "Connect Google Sheets in Settings, or add a Sheets Apps Script webhook first."}
    try:
        resp = httpx.post(url, json={"values": values, "source": "gravity-ai"}, timeout=20,
                          headers={"Content-Type": "application/json"})
        if resp.status_code >= 300:
            return {"ok": False, "message": f"Webhook returned HTTP {resp.status_code}: {resp.text[:200]}"}
        return {"ok": True, "message": "Row appended to your sheet.", "data": {"values": values,
                "response": resp.text[:300]}}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Sheet webhook failed: {exc}"}


def _require_google(ctx: ToolContext, feature: str) -> dict:
    if _google_workspace_ready(ctx.user_id):
        return {}
    return {
        "ok": False,
        "needs_setup": "google",
        "message": f"Connect Google Workspace in Settings → Connections to use {feature}.",
    }


def _tool_create_sheet(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Google Sheets")
    if blocked:
        return blocked
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Spreadsheet title is required."}
    try:
        result = google_api.sheets_create(ctx.user_id, title, str(args.get("sheet_title") or "Sheet1"))
        return {"ok": True, "message": f"Created the Google Sheet '{result['title']}'.", "data": result,
                "preview_url": result.get("url", "")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not create the sheet: {exc}"}


def _tool_read_sheet(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Google Sheets")
    if blocked:
        return blocked
    spreadsheet_id = str(args.get("spreadsheet_id") or ctx.settings.get("google_sheet_id") or "").strip()
    if not spreadsheet_id:
        return {"ok": False, "message": "A spreadsheet ID is required."}
    try:
        result = google_api.sheets_read(ctx.user_id, spreadsheet_id, str(args.get("range") or "A1:Z100"))
        return {"ok": True, "message": f"Read {len(result.get('values', []))} row(s) from Google Sheets.",
                "data": result}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not read the sheet: {exc}"}


def _tool_search_gmail(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Gmail")
    if blocked:
        return blocked
    query = str(args.get("query") or "").strip()
    try:
        rows = google_api.gmail_search(ctx.user_id, query, int(args.get("limit") or 5))
        return {"ok": True, "message": f"Found {len(rows)} Gmail message(s) for '{query}'.", "data": rows}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Gmail search failed: {exc}"}


def _tool_read_gmail(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Gmail")
    if blocked:
        return blocked
    message_id = str(args.get("message_id") or "").strip()
    if not message_id:
        return {"ok": False, "message": "A Gmail message id is required."}
    try:
        row = google_api.gmail_read(ctx.user_id, message_id)
        return {"ok": True, "message": f"Read Gmail message '{row['subject']}'.", "data": row}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not read the message: {exc}"}


def _tool_create_doc(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Google Docs")
    if blocked:
        return blocked
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Document title is required."}
    try:
        result = google_api.docs_create(ctx.user_id, title, str(args.get("text") or ""))
        return {"ok": True, "message": f"Created the Google Doc '{result['title']}'.", "data": result,
                "preview_url": result.get("url", "")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not create the document: {exc}"}


def _tool_append_to_doc(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Google Docs")
    if blocked:
        return blocked
    document_id = str(args.get("document_id") or "").strip()
    text = str(args.get("text") or "").strip()
    if not document_id or not text:
        return {"ok": False, "message": "A document id and text are required."}
    try:
        result = google_api.docs_append(ctx.user_id, document_id, text)
        return {"ok": True, "message": "Appended text to the Google Doc.", "data": result,
                "preview_url": f"https://docs.google.com/document/d/{document_id}/edit"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not append to the document: {exc}"}


def _tool_read_doc(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Google Docs")
    if blocked:
        return blocked
    document_id = str(args.get("document_id") or "").strip()
    if not document_id:
        return {"ok": False, "message": "A document id is required."}
    try:
        result = google_api.docs_read(ctx.user_id, document_id)
        return {"ok": True, "message": f"Read the Google Doc '{result['title']}'.", "data": result}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not read the document: {exc}"}


def _tool_search_drive(args: dict, ctx: ToolContext) -> dict:
    blocked = _require_google(ctx, "Google Drive")
    if blocked:
        return blocked
    query = str(args.get("query") or "").strip()
    try:
        rows = google_api.drive_search(ctx.user_id, query, int(args.get("limit") or 10))
        return {"ok": True, "message": f"Found {len(rows)} Drive file(s).", "data": rows}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Drive search failed: {exc}"}
