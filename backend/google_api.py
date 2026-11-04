"""Real Google Workspace API calls for Gravity AI.

Every function here uses the signed-in user's OAuth access token. There are no
mock responses and no shared service credentials. Google returns errors
verbatim so the assistant can tell the user what actually failed.
"""

from __future__ import annotations

import base64
import re
from email.message import EmailMessage
from typing import Any, Optional
from urllib.parse import quote, urlencode

import httpx

from backend import oauth_google

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
DOCS = "https://docs.googleapis.com/v1/documents"
DRIVE = "https://www.googleapis.com/drive/v3/files"
CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


class GoogleAPIError(RuntimeError):
    """A Google API failure with the provider's message attached."""


def _headers(user_id: int, extra: Optional[dict] = None) -> dict:
    token = oauth_google.access_token(user_id, "workspace")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if extra:
        headers.update(extra)
    return headers


def _raise(response: httpx.Response, action: str) -> None:
    if response.status_code < 400:
        return
    detail = response.text[:400]
    try:
        payload = response.json()
        error = payload.get("error") or {}
        if isinstance(error, dict):
            detail = error.get("message") or detail
    except Exception:  # noqa: BLE001
        pass
    raise GoogleAPIError(f"{action} failed (HTTP {response.status_code}): {detail}")


def _request(method: str, url: str, user_id: int, *, params: Optional[dict] = None,
             json: Optional[dict] = None, action: str) -> dict:
    try:
        response = httpx.request(
            method,
            url,
            headers=_headers(user_id, {"Content-Type": "application/json"} if json is not None else None),
            params=params,
            json=json,
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        raise GoogleAPIError(f"Could not reach Google: {exc}") from exc
    _raise(response, action)
    if not response.content:
        return {}
    try:
        return response.json()
    except Exception:  # noqa: BLE001
        return {"raw": response.text[:2000]}


# ---------------------------------------------------------------------------
# Gmail
# ---------------------------------------------------------------------------

def _gmail_raw(to: str, subject: str, body: str, sender: str = "") -> str:
    message = EmailMessage()
    if sender:
        message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


def gmail_send(user_id: int, to: str, subject: str, body: str, sender: str = "") -> dict:
    payload = _request(
        "POST",
        f"{GMAIL}/messages/send",
        user_id,
        json={"raw": _gmail_raw(to, subject, body, sender)},
        action="Gmail send",
    )
    return {"id": payload.get("id", ""), "thread_id": payload.get("threadId", "")}


def gmail_draft(user_id: int, to: str, subject: str, body: str, sender: str = "") -> dict:
    payload = _request(
        "POST",
        f"{GMAIL}/drafts",
        user_id,
        json={"message": {"raw": _gmail_raw(to, subject, body, sender)}},
        action="Gmail draft",
    )
    message = payload.get("message") or {}
    return {"draft_id": payload.get("id", ""), "message_id": message.get("id", "")}


def _gmail_headers(message: dict) -> dict:
    headers = {}
    for item in ((message.get("payload") or {}).get("headers") or []):
        headers[str(item.get("name", "")).lower()] = item.get("value", "")
    return headers


def gmail_search(user_id: int, query: str, limit: int = 5) -> list[dict]:
    limit = max(1, min(int(limit or 5), 20))
    listing = _request(
        "GET",
        f"{GMAIL}/messages",
        user_id,
        params={"q": query, "maxResults": limit},
        action="Gmail search",
    )
    rows = []
    for item in listing.get("messages", [])[:limit]:
        message = _request(
            "GET",
            f"{GMAIL}/messages/{item['id']}",
            user_id,
            params=[
                ("format", "metadata"),
                ("metadataHeaders", "Subject"),
                ("metadataHeaders", "From"),
                ("metadataHeaders", "Date"),
            ],
            action="Gmail message read",
        )
        headers = _gmail_headers(message)
        rows.append({
            "id": item.get("id", ""),
            "thread_id": item.get("threadId", ""),
            "subject": headers.get("subject", "(no subject)"),
            "from": headers.get("from", ""),
            "date": headers.get("date", ""),
            "snippet": message.get("snippet", ""),
        })
    return rows


def _walk_parts(part: dict) -> str:
    mime = part.get("mimeType") or ""
    body = part.get("body") or {}
    if mime == "text/plain" and body.get("data"):
        try:
            return base64.urlsafe_b64decode(body["data"] + "===").decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""
    chunks = []
    for child in part.get("parts") or []:
        chunks.append(_walk_parts(child))
    return "\n".join(chunk for chunk in chunks if chunk)


def gmail_read(user_id: int, message_id: str) -> dict:
    message = _request(
        "GET",
        f"{GMAIL}/messages/{message_id}",
        user_id,
        params={"format": "full"},
        action="Gmail read",
    )
    headers = _gmail_headers(message)
    text = _walk_parts(message.get("payload") or {})
    if not text:
        text = message.get("snippet", "")
    return {
        "id": message.get("id", message_id),
        "subject": headers.get("subject", "(no subject)"),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "date": headers.get("date", ""),
        "body": text[:20000],
    }


# ---------------------------------------------------------------------------
# Google Sheets
# ---------------------------------------------------------------------------

def _values_matrix(values: Any) -> tuple[list[str], list[list[Any]]]:
    """Return (headers, rows) for a dict, list of dicts, or list of lists."""
    if isinstance(values, dict):
        headers = [str(key) for key in values.keys()]
        return headers, [[values[key] for key in values.keys()]]
    if isinstance(values, list):
        if values and all(isinstance(item, dict) for item in values):
            headers: list[str] = []
            for item in values:
                for key in item.keys():
                    if str(key) not in headers:
                        headers.append(str(key))
            rows = [[item.get(key, "") for key in headers] for item in values]
            return headers, rows
        rows = [row if isinstance(row, list) else [row] for row in values]
        return [], rows
    return [], [[values]]


def sheets_create(user_id: int, title: str, sheet_title: str = "Sheet1") -> dict:
    payload = _request(
        "POST",
        SHEETS,
        user_id,
        json={
            "properties": {"title": title},
            "sheets": [{"properties": {"title": sheet_title or "Sheet1"}}],
        },
        action="Sheets create",
    )
    return {
        "spreadsheet_id": payload.get("spreadsheetId", ""),
        "title": (payload.get("properties") or {}).get("title", title),
        "url": payload.get("spreadsheetUrl", ""),
    }


def sheets_append(user_id: int, spreadsheet_id: str, values: Any,
                  range_: str = "A1", sheet_title: str = "") -> dict:
    headers, rows = _values_matrix(values)
    target = range_ or "A1"
    if sheet_title and "!" not in target:
        target = f"{sheet_title}!{target}"
    if headers:
        existing = sheets_read(user_id, spreadsheet_id, f"{sheet_title}!A1:1" if sheet_title else "A1:1")
        if not existing.get("values"):
            _request(
                "PUT",
                f"{SHEETS}/{spreadsheet_id}/values/{quote(target, safe='')}",
                user_id,
                params={"valueInputOption": "RAW"},
                json={"values": [headers]},
                action="Sheets header write",
            )
        order = existing.get("values", [[]])[0] if existing.get("values") else []
        if order:
            rows = [[row[headers.index(name)] if name in headers else "" for name in order] for row in rows]
    payload = _request(
        "POST",
        f"{SHEETS}/{spreadsheet_id}/values/{quote(target, safe='')}:append",
        user_id,
        params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
        json={"values": rows},
        action="Sheets append",
    )
    updates = payload.get("updates") or {}
    return {
        "spreadsheet_id": spreadsheet_id,
        "updated_range": updates.get("updatedRange", ""),
        "updated_rows": updates.get("updatedRows", 0),
        "rows": len(rows),
    }


def sheets_read(user_id: int, spreadsheet_id: str, range_: str = "A1:Z100") -> dict:
    payload = _request(
        "GET",
        f"{SHEETS}/{spreadsheet_id}/values/{quote(range_ or 'A1:Z100', safe='')}",
        user_id,
        params={"majorDimension": "ROWS"},
        action="Sheets read",
    )
    return {
        "spreadsheet_id": spreadsheet_id,
        "range": payload.get("range", range_),
        "values": payload.get("values", []),
    }


# ---------------------------------------------------------------------------
# Google Docs
# ---------------------------------------------------------------------------

def _doc_text(document: dict) -> str:
    chunks = []
    for block in (document.get("body") or {}).get("content") or []:
        paragraph = block.get("paragraph")
        if not paragraph:
            continue
        for element in paragraph.get("elements") or []:
            text = (element.get("textRun") or {}).get("content")
            if text:
                chunks.append(text)
    return "".join(chunks)


def _doc_end_index(document: dict) -> int:
    content = (document.get("body") or {}).get("content") or []
    if not content:
        return 1
    return max(1, int(content[-1].get("endIndex") or 1) - 1)


def docs_create(user_id: int, title: str, text: str = "") -> dict:
    payload = _request("POST", DOCS, user_id, json={"title": title}, action="Docs create")
    document_id = payload.get("documentId", "")
    if text and document_id:
        docs_append(user_id, document_id, text)
    return {
        "document_id": document_id,
        "title": (payload.get("title") or title),
        "url": f"https://docs.google.com/document/d/{document_id}/edit" if document_id else "",
    }


def docs_append(user_id: int, document_id: str, text: str) -> dict:
    document = _request("GET", f"{DOCS}/{document_id}", user_id, action="Docs read")
    index = _doc_end_index(document)
    body_text = text if str(text).endswith("\n") else f"{text}\n"
    _request(
        "POST",
        f"{DOCS}/{document_id}:batchUpdate",
        user_id,
        json={"requests": [{"insertText": {"location": {"index": index}, "text": body_text}}]},
        action="Docs append",
    )
    return {"document_id": document_id, "inserted_characters": len(body_text)}


def docs_read(user_id: int, document_id: str) -> dict:
    payload = _request("GET", f"{DOCS}/{document_id}", user_id, action="Docs read")
    return {
        "document_id": document_id,
        "title": payload.get("title", ""),
        "text": _doc_text(payload)[:20000],
        "url": f"https://docs.google.com/document/d/{document_id}/edit",
    }


# ---------------------------------------------------------------------------
# Google Drive
# ---------------------------------------------------------------------------

def drive_search(user_id: int, query: str = "", limit: int = 10) -> list[dict]:
    limit = max(1, min(int(limit or 10), 50))
    escaped = str(query or "").replace("\\", "\\\\").replace("'", "\\'")
    q = "(name contains '{}' or fullText contains '{}') and trashed = false".format(escaped, escaped) \
        if escaped else "trashed = false"
    payload = _request(
        "GET",
        DRIVE,
        user_id,
        params={
            "q": q,
            "pageSize": limit,
            "orderBy": "modifiedTime desc",
            "fields": "files(id,name,mimeType,webViewLink,modifiedTime,owners(displayName,emailAddress))",
        },
        action="Drive search",
    )
    return payload.get("files", [])


# ---------------------------------------------------------------------------
# Google Calendar
# ---------------------------------------------------------------------------

def calendar_list(user_id: int, time_min: str = "", limit: int = 10) -> list[dict]:
    params = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": max(1, min(int(limit or 10), 50)),
    }
    if time_min:
        params["timeMin"] = time_min
    payload = _request("GET", CALENDAR, user_id, params=params, action="Calendar list")
    rows = []
    for item in payload.get("items", []):
        rows.append({
            "id": item.get("id", ""),
            "title": item.get("summary", "(no title)"),
            "start": (item.get("start") or {}).get("dateTime") or (item.get("start") or {}).get("date", ""),
            "end": (item.get("end") or {}).get("dateTime") or (item.get("end") or {}).get("date", ""),
            "location": item.get("location", ""),
            "html_link": item.get("htmlLink", ""),
        })
    return rows


def calendar_create(user_id: int, title: str, starts_at: str, ends_at: str,
                    location: str = "", notes: str = "") -> dict:
    payload = _request(
        "POST",
        CALENDAR,
        user_id,
        json={
            "summary": title,
            "location": location,
            "description": notes,
            "start": {"dateTime": starts_at},
            "end": {"dateTime": ends_at},
        },
        action="Calendar create",
    )
    return {
        "id": payload.get("id", ""),
        "title": payload.get("summary", title),
        "html_link": payload.get("htmlLink", ""),
        "start": (payload.get("start") or {}).get("dateTime", starts_at),
        "end": (payload.get("end") or {}).get("dateTime", ends_at),
    }
