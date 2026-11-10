"""Undo for real actions.

Every mutating tool records a small inverse description. "Undo that" then
reverses the most recent reversible action in SQLite: it deletes the task, note,
memory or draft that was created, or restores the previous status where the
schema allows it. Actions that cannot be reversed locally (a sent email, a
browser send) are recorded as ``not_reversible`` and the assistant says so
instead of pretending.
"""

from __future__ import annotations

from typing import Optional

from backend import db

REVERSIBLE = {
    "create_task": "delete_task",
    "create_ticket": "delete_ticket",
    "log_expense": "delete_expense",
    "save_note": "delete_note",
    "remember": "delete_memory",
    "draft_email": "delete_email_record",
    "create_calendar_event": "delete_event",
    "create_sheet": "delete_note",
}

NOT_REVERSIBLE = {"send_email", "append_to_sheet", "append_to_doc", "create_doc", "play_youtube"}


def record(user_id: int, tool: str, args: dict, result: dict) -> Optional[dict]:
    """Store an inverse for a tool result when one exists."""
    if tool in NOT_REVERSIBLE:
        if tool == "send_email" and not (isinstance(result, dict) and result.get("sent")):
            return None
        return db.add_undo(user_id, tool, args, {"kind": "not_reversible",
                                                 "message": f"{tool} cannot be undone locally."})
    if tool not in REVERSIBLE:
        return None
    row_id = None
    data = result.get("data") if isinstance(result, dict) else None
    if isinstance(data, dict):
        row_id = data.get("id") or data.get("task_id") or data.get("expense_id")
    if row_id is None and isinstance(result, dict):
        row_id = result.get("id")
    if row_id is None:
        return None
    return db.add_undo(user_id, tool, args, {"kind": REVERSIBLE[tool], "id": int(row_id)})


def _apply(user_id: int, undo: dict) -> dict:
    kind = undo.get("kind")
    target = undo.get("id")
    if kind == "not_reversible":
        return {"ok": False, "message": undo.get("message") or "That action cannot be undone."}
    if kind == "delete_task":
        ok = db.delete_task(user_id, int(target))
    elif kind == "delete_ticket":
        ok = db.delete_ticket(user_id, int(target))
    elif kind == "delete_expense":
        ok = db.delete_expense(user_id, int(target))
    elif kind == "delete_note":
        ok = db.delete_note(user_id, int(target)) is not None
    elif kind == "delete_memory":
        ok = db.delete_memory(user_id, int(target)) is not None
    elif kind == "delete_email_record":
        ok = db.delete_email_record(user_id, int(target))
    elif kind == "delete_event":
        ok = db.delete_event(user_id, int(target))
    else:
        return {"ok": False, "message": "I do not know how to reverse that action."}
    if not ok:
        return {"ok": False, "message": "That record no longer exists, so there was nothing to undo."}
    return {"ok": True, "message": "Undone."}


def undo(user_id: int, undo_id: int) -> dict:
    entry = db.get_undo(user_id, undo_id)
    if not entry:
        return {"ok": False, "message": "That undo entry does not exist."}
    if entry.get("status") != "available":
        return {"ok": False, "message": "That action was already undone."}
    result = _apply(user_id, entry.get("undo") or {})
    if result["ok"]:
        db.mark_undone(user_id, undo_id)
        result["tool"] = entry.get("tool")
        result["message"] = f"Undid {entry.get('tool')}: {result['message']}"
    return result


def undo_last(user_id: int) -> dict:
    entry = db.last_undo(user_id)
    if not entry:
        return {"ok": False, "message": "There is nothing to undo yet."}
    return undo(user_id, entry["id"])


def history(user_id: int, limit: int = 20) -> list[dict]:
    return db.list_undo(user_id, limit)
