"""Per-user Markdown knowledge store and calendar (.ics) writer."""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone

from backend.db import DATA_DIR

KNOWLEDGE_ROOT = os.path.join(DATA_DIR, "knowledge")
CALENDAR_ROOT = os.path.join(DATA_DIR, "calendar")
EXPORT_ROOT = os.path.join(DATA_DIR, "exports")


def _safe_name(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9 _-]", "", value).strip().lower()
    return re.sub(r"[\s_]+", "-", value)[:60] or "note"


def _user_dir(root: str, user_id: int) -> str:
    path = os.path.join(root, str(user_id))
    os.makedirs(path, exist_ok=True)
    return path


def save_note(user_id: int, title: str, content: str, tags: str = "") -> str:
    folder = _user_dir(KNOWLEDGE_ROOT, user_id)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"{stamp}-{_safe_name(title)}.md"
    path = os.path.join(folder, filename)
    tag_line = f"\n\nTags: {tags}" if tags else ""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"# {title}\n\n{content}{tag_line}\n\n"
                 f"*Saved by Gravity AI on {datetime.now().strftime('%Y-%m-%d %H:%M')}*\n")
    return path


def delete_note_file(path: str) -> None:
    try:
        if path and os.path.exists(path) and os.path.abspath(path).startswith(os.path.abspath(KNOWLEDGE_ROOT)):
            os.remove(path)
    except OSError:
        pass


def _ics_escape(value: str) -> str:
    return (value or "").replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def _parse_dt(value: str) -> datetime:
    cleaned = value.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc)


def write_event_ics(user_id: int, title: str, starts_at: str, ends_at: str | None,
                    location: str = "", notes: str = "") -> str:
    folder = _user_dir(CALENDAR_ROOT, user_id)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(folder, f"{stamp}-{_safe_name(title)}.ics")
    start = _parse_dt(starts_at)
    end = _parse_dt(ends_at) if ends_at else start.replace(hour=(start.hour + 1) % 24)
    uid = f"gravity-{user_id}-{stamp}@gravity.ai"
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    body = "\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Gravity AI//Voice Actions//EN",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{now}",
        f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{_ics_escape(title)}",
        f"LOCATION:{_ics_escape(location)}",
        f"DESCRIPTION:{_ics_escape(notes)}",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ])
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    return path


def export_dir(user_id: int) -> str:
    return _user_dir(EXPORT_ROOT, user_id)


def purge_user(user_id: int) -> None:
    """Remove every file Gravity wrote for a deleted account."""
    import shutil

    for root in (KNOWLEDGE_ROOT, CALENDAR_ROOT, EXPORT_ROOT):
        folder = os.path.join(root, str(user_id))
        shutil.rmtree(folder, ignore_errors=True)

