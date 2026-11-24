"""Real double-booking check before a calendar event is created.

Google Calendar and the local event store both expose start/end times; the
Chrome extension's calendar list currently exposes labels only, so an extension
conflict cannot be proven and is reported as unknown rather than guessed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from backend import db, google_api, oauth_google


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def _parse(value: str) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.astimezone()


def _bounds(row: dict) -> tuple[Optional[datetime], Optional[datetime]]:
    start = _parse(row.get("start") or row.get("starts_at") or row.get("start_time") or "")
    end = _parse(row.get("end") or row.get("ends_at") or row.get("end_time") or "")
    if start and not end:
        end = start + timedelta(hours=1)
    return start, end


def conflicts(user_id: int, starts_at: str, ends_at: str) -> list[dict]:
    """Return events that actually overlap the proposed half-open interval."""
    start, end = _parse(starts_at), _parse(ends_at)
    if start and not end:
        end = start + timedelta(hours=1)
    if not start or not end or end <= start:
        return []
    rows: list[dict] = []
    source = "local"
    try:
        if oauth_google.access_token_silent(user_id, "workspace"):
            rows = google_api.calendar_list(user_id, time_min=_iso(start - timedelta(days=1)), limit=50)
            source = "google"
    except Exception:  # noqa: BLE001 - an unavailable API must not invent a conflict
        rows = []
    if not rows:
        rows = db.list_events(user_id)

    found = []
    for row in rows:
        row_start, row_end = _bounds(row)
        if not row_start or not row_end:
            continue
        if row_start < end and start < row_end:
            found.append({
                "id": row.get("id", ""),
                "title": row.get("title") or row.get("summary") or "(untitled event)",
                "start": row.get("start") or row.get("starts_at", ""),
                "end": row.get("end") or row.get("ends_at", ""),
                "source": source,
            })
    return found[:10]


def message_for(conflicts_found: list[dict], title: str) -> str:
    if not conflicts_found:
        return ""
    first = conflicts_found[0]
    more = f" and {len(conflicts_found) - 1} more" if len(conflicts_found) > 1 else ""
    when = str(first.get("start") or "that time").replace("T", " ")[:25]
    return (f"You already have \"{first.get('title')}\" at {when}{more}. "
            f"I did not create \"{title}\". Say \"book anyway\" to override.")
