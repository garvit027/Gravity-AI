"""Workspace operations through the signed-in browser bridge.

This is the no-OAuth Gmail/Docs/Sheets/Calendar/Drive/WhatsApp path. It asks the
Gravity Chrome extension to perform a DOM-level action inside the profile the
user is already signed into. When the extension is not connected every function
returns ``ok: False`` with ``status: bridge_unavailable`` so callers can fall
back to the slower Accessibility path instead of pretending it worked.
"""

from __future__ import annotations

from typing import Optional

from backend import bridge

# Actions the extension understands, grouped for the UI and status reporting.
GMAIL_ACTIONS = {"gmail.search", "gmail.read", "gmail.inbox", "gmail.send", "gmail.draft", "gmail.reply"}
DOCS_ACTIONS = {"docs.create", "docs.append", "docs.read"}
SHEETS_ACTIONS = {"sheets.create", "sheets.append", "sheets.read"}
CALENDAR_ACTIONS = {"calendar.list", "calendar.create"}
DRIVE_ACTIONS = {"drive.search"}
WHATSAPP_ACTIONS = {"whatsapp.send"}
ALL_ACTIONS = GMAIL_ACTIONS | DOCS_ACTIONS | SHEETS_ACTIONS | CALENDAR_ACTIONS | DRIVE_ACTIONS | WHATSAPP_ACTIONS


def available(user_id: int) -> bool:
    return bridge.connected(user_id)


def status(user_id: int) -> dict:
    info = bridge.status(user_id)
    info["actions"] = sorted(ALL_ACTIONS)
    return info


def run(user_id: int, action: str, payload: Optional[dict] = None, timeout: Optional[float] = None) -> dict:
    if action not in ALL_ACTIONS:
        return {"ok": False, "status": "unsupported", "message": f"Unknown workspace action: {action}"}
    result = bridge.run(user_id, action, payload or {}, timeout=timeout or bridge.DEFAULT_TIMEOUT)
    result.setdefault("via", "extension")
    return result


def gmail_search(user_id: int, query: str, limit: int = 5) -> dict:
    return run(user_id, "gmail.search", {"query": query, "limit": limit})


def gmail_inbox(user_id: int, limit: int = 10) -> dict:
    return run(user_id, "gmail.inbox", {"limit": limit})


def gmail_read(user_id: int, thread_id: str = "", index: int = 0) -> dict:
    return run(user_id, "gmail.read", {"thread_id": thread_id, "index": index})


def gmail_draft(user_id: int, to: str, subject: str, body: str, cc: str = "", bcc: str = "",
                attachments: Optional[list] = None) -> dict:
    return run(user_id, "gmail.draft", {
        "to": to, "subject": subject, "body": body, "cc": cc, "bcc": bcc,
        "attachments": attachments or [], "send": False,
    })


def gmail_send(user_id: int, to: str, subject: str, body: str, cc: str = "", bcc: str = "",
               attachments: Optional[list] = None) -> dict:
    return run(user_id, "gmail.send", {
        "to": to, "subject": subject, "body": body, "cc": cc, "bcc": bcc,
        "attachments": attachments or [], "send": True,
    })


def gmail_reply(user_id: int, thread_id: str, body: str, send: bool = False) -> dict:
    return run(user_id, "gmail.reply", {"thread_id": thread_id, "body": body, "send": send})


def docs_create(user_id: int, title: str, text: str = "") -> dict:
    return run(user_id, "docs.create", {"title": title, "text": text})


def docs_append(user_id: int, text: str, document_id: str = "") -> dict:
    return run(user_id, "docs.append", {"text": text, "document_id": document_id})


def docs_read(user_id: int, document_id: str = "") -> dict:
    return run(user_id, "docs.read", {"document_id": document_id})


def sheets_create(user_id: int, title: str, values: Optional[list] = None) -> dict:
    from backend.browser_actions import _rows_to_tsv  # local import avoids a circular import

    tsv = _rows_to_tsv(values or [])
    return run(user_id, "sheets.create", {"title": title, "tsv": tsv})


def sheets_append(user_id: int, values: Optional[list], spreadsheet_id: str = "") -> dict:
    from backend.browser_actions import _rows_to_tsv

    return run(user_id, "sheets.append", {"tsv": _rows_to_tsv(values or []), "spreadsheet_id": spreadsheet_id})


def sheets_read(user_id: int, spreadsheet_id: str = "") -> dict:
    return run(user_id, "sheets.read", {"spreadsheet_id": spreadsheet_id})


def calendar_list(user_id: int, limit: int = 25) -> dict:
    return run(user_id, "calendar.list", {"limit": limit})


def calendar_create(user_id: int, title: str, dates: str, details: str = "", location: str = "") -> dict:
    return run(user_id, "calendar.create", {
        "title": title, "dates": dates, "details": details, "location": location,
    })


def drive_search(user_id: int, query: str, limit: int = 15) -> dict:
    return run(user_id, "drive.search", {"query": query, "limit": limit})


def whatsapp_send(user_id: int, to: str, message: str) -> dict:
    return run(user_id, "whatsapp.send", {"to": to, "message": message}, timeout=45)
