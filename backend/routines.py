"""Routines: scheduled, multi-step automations that run real tools.

A routine is a name plus an ordered list of steps. Each step is a real Gravity
tool call (``send_email``, ``log_expense``, ``create_doc`` ...). By default a
scheduled routine produces a pending approval instead of firing unattended; the
user approves it in the Automations view or by voice. ``dry_run`` validates the
whole chain and never executes anything.

The background thread reuses the same code path as the HTTP endpoints, so a
routine behaves identically whether it was triggered by the clock or by hand.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from backend import db
from backend.tools import TOOL_NAMES, ToolContext, execute_tool

WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4,
            "saturday": 5, "sunday": 6,
            "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3,
            "fri": 4, "sat": 5, "sun": 6}

_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.I)
_INTERVAL_RE = re.compile(r"\bevery\s+(\d{1,3})\s*(minute|minutes|min|hour|hours|hr|hrs|day|days)\b", re.I)


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat()


def _parse_time(text: str) -> Optional[tuple[int, int]]:
    match = _TIME_RE.search(text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    meridiem = (match.group(3) or "").lower()
    if meridiem == "pm" and hour < 12:
        hour += 12
    if meridiem == "am" and hour == 12:
        hour = 0
    if 0 <= hour < 24 and 0 <= minute < 60:
        return hour, minute
    return None


def describe(schedule: str) -> str:
    schedule = (schedule or "").strip()
    if not schedule:
        return "Manual only"
    lower = schedule.lower()
    interval = _INTERVAL_RE.search(lower)
    if interval:
        value, unit = interval.group(1), interval.group(2).lower()
        unit = "minutes" if unit.startswith("min") else ("hours" if unit.startswith("h") else "days")
        return f"Every {value} {unit}"
    if lower in {"hourly", "every hour"}:
        return "Every hour"
    if "weekday" in lower:
        parsed = _parse_time(lower)
        return f"Weekdays at {_clock(parsed)}" if parsed else "Every weekday"
    for name, index in WEEKDAYS.items():
        if re.search(rf"\b{name}s?\b", lower):
            parsed = _parse_time(lower)
            label = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][index % 7]
            return f"Every {label} at {_clock(parsed)}" if parsed else f"Every {label}"
    if "daily" in lower or "every day" in lower or "each day" in lower:
        parsed = _parse_time(lower)
        return f"Every day at {_clock(parsed)}" if parsed else "Every day"
    try:
        return f"Once at {_iso(datetime.fromisoformat(schedule))}"
    except ValueError:
        return schedule


def parse_request(text: str) -> Optional[dict]:
    """Turn a spoken routine request into a real, reviewable routine draft.

    Examples that parse: "every 6pm send good morning to mamma",
    "set a routine that every weekday at 9am emails the report to boss@x.com",
    "remind me every 30 minutes to drink water". Nothing is created here — the
    caller shows the plan and calls :func:`create` only after approval.
    """
    raw = (text or "").strip()
    lower = raw.lower()
    if not lower:
        return None
    # A plain "remind me on Friday" is a one-off task, not a routine. Only
    # recurring language (or an explicit "routine") may be drafted here.
    recurring = bool(re.search(
        r"\b(every|each|daily|everyday|every day|weekly|monthly|hourly|weekdays?|workdays?)\b", lower
    )) or "routine" in lower
    if not recurring:
        return None

    schedule = ""
    interval = _INTERVAL_RE.search(lower)
    if interval:
        schedule = f"every {interval.group(1)} {interval.group(2).lower()}"
    elif lower in {"hourly", "every hour"}:
        schedule = "every hour"
    elif "weekday" in lower or "workday" in lower:
        parsed = _parse_time(lower)
        schedule = f"weekdays at {_clock(parsed)}" if parsed else "weekdays at 9:00 AM"
    else:
        day = next((name for name in WEEKDAYS
                    if re.search(rf"\b{name}s?\b", lower)), "")
        if day:
            parsed = _parse_time(lower)
            schedule = f"{day}s at {_clock(parsed)}" if parsed else f"{day}s at 9:00 AM"
        elif any(word in lower for word in ("daily", "every day", "each day", "every morning",
                                            "every evening", "every night")) or re.search(
                r"\bevery\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", lower):
            parsed = _parse_time(lower)
            schedule = f"daily at {_clock(parsed)}" if parsed else "daily at 9:00 AM"
        elif "tomorrow" in lower:
            parsed = _parse_time(lower) or (9, 0)
            tomorrow = _now() + timedelta(days=1)
            schedule = _iso(tomorrow.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0))
    if not schedule or not next_occurrence(schedule):
        return None

    action_text = re.sub(r"^(?:please\s+)?(?:set up|set|create|make|start|add)\s+(?:a\s+|an\s+|my\s+)?"
                         r"(?:new\s+)?routine\s*(?:that|to|which|where)?\s*", "", raw, flags=re.I)
    action_text = re.sub(r"^remind me\s+", "", action_text, flags=re.I)
    action_text = re.sub(r"^(?:every|each)\s+\S+\s+(?:at\s+)?\S+(?:\s+am|\s+pm)?\s*", "", action_text,
                         flags=re.I)
    action_text = re.sub(r"^(?:at|on)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*", "", action_text, flags=re.I)
    action_text = re.sub(r"\s+", " ", action_text).strip(" ,.")

    email_match = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", action_text)
    to = email_match.group(0) if email_match else ""
    wants_message = any(word in lower for word in ("send", "message", "text", "whatsapp", "email", "mail", "tell"))
    wants_task = any(word in lower for word in ("remind me to", "reminder to", "task to"))

    content = action_text
    if email_match:
        content = (action_text[:email_match.start()] + " " + action_text[email_match.end():]).strip()
    recipient = ""
    to_match = re.search(r"\b(?:to|for)\s+([A-Za-z][\w'’.-]*(?:\s+[A-Za-z][\w'’.-]*){0,3})", content, re.I)
    if to_match:
        recipient = to_match.group(1).strip(" ,.")
        content = (content[:to_match.start()] + " " + content[to_match.end():]).strip()

    content = re.sub(r"^(?:please\s+)?(?:send|email|mail|text|whatsapp|message|tell|remind me to|reminder to|task to)\s+",
                     "", content, flags=re.I)
    content = re.sub(r"^(?:a\s+|an\s+|the\s+)?(?:message|email|mail|note|reminder)\s+", "", content, flags=re.I)
    content = re.sub(r"\b(?:saying|that says|with the message|telling them|to tell them)\b", "", content, flags=re.I)
    content = re.sub(r"\s+", " ", content).strip(" ,.")
    message = content or "Good morning"
    subject = _title_case(message)[:80]

    if to or "email" in lower or "mail" in lower:
        if email_match and to:
            to = email_match.group(0)
        if not to:
            return None  # never invent an address
        step = {"tool": "send_email", "args": {"to": to, "subject": subject, "body": message}}
        kind = "email"
    elif recipient and (wants_message or "whatsapp" in lower or "text" in lower):
        step = {"tool": "run_integration", "args": {
            "service": "whatsapp", "action": "send_message",
            "to": recipient, "message": message,
        }}
        kind = "whatsapp"
    elif wants_task:
        step = {"tool": "create_task", "args": {"title": message, "due_at": next_occurrence(schedule)}}
        kind = "task"
    else:
        step = {"tool": "notify", "args": {"title": subject, "message": message}}
        kind = "notification"

    name = _title_case(message)[:52] or "Gravity routine"
    return {
        "name": name,
        "schedule": schedule,
        "steps": [step],
        "kind": kind,
        "recipient": to or recipient,
        "message": message,
        "summary": f"{describe(schedule)}: {_summary_action(step)}",
        "next_run": next_occurrence(schedule),
    }


def _title_case(value: str) -> str:
    text = re.sub(r"\s+", " ", (value or "").strip())
    if not text:
        return ""
    return text[0].upper() + text[1:]


def _summary_action(step: dict) -> str:
    tool = step.get("tool")
    args = step.get("args") or {}
    if tool == "send_email":
        return f"email {args.get('to')} — {args.get('subject')}"
    if tool == "run_integration":
        return f"WhatsApp {args.get('to')} — {args.get('message')}"
    if tool == "create_task":
        return f"task: {args.get('title')}"
    return f"notify: {args.get('message')}"


def _clock(parsed: Optional[tuple[int, int]]) -> str:
    if not parsed:
        return ""
    hour, minute = parsed
    suffix = "AM" if hour < 12 else "PM"
    display = hour % 12 or 12
    return f"{display}:{minute:02d} {suffix}"


def next_occurrence(schedule: str, after: Optional[datetime] = None) -> Optional[str]:
    """Return the next ISO time this natural-language schedule should run."""
    schedule = (schedule or "").strip()
    if not schedule:
        return None
    now = after or _now()
    lower = schedule.lower()

    interval = _INTERVAL_RE.search(lower)
    if interval:
        value = int(interval.group(1))
        unit = interval.group(2).lower()
        if unit.startswith("min"):
            delta = timedelta(minutes=value)
        elif unit.startswith("h"):
            delta = timedelta(hours=value)
        else:
            delta = timedelta(days=value)
        return _iso(now + delta)
    if lower in {"hourly", "every hour"}:
        return _iso(now + timedelta(hours=1))

    if "weekday" in lower:
        parsed = _parse_time(lower) or (9, 0)
        candidate = now.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0)
        while candidate <= now or candidate.weekday() >= 5:
            candidate += timedelta(days=1)
        return _iso(candidate)

    for name, index in WEEKDAYS.items():
        if re.search(rf"\b{name}s?\b", lower):
            parsed = _parse_time(lower) or (9, 0)
            candidate = now.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0)
            days = (index % 7 - candidate.weekday()) % 7
            candidate += timedelta(days=days)
            if candidate <= now:
                candidate += timedelta(days=7)
            return _iso(candidate)

    if "daily" in lower or "every day" in lower or "each day" in lower:
        parsed = _parse_time(lower) or (9, 0)
        candidate = now.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        return _iso(candidate)

    try:
        parsed_dt = datetime.fromisoformat(schedule)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.astimezone()
        return _iso(parsed_dt) if parsed_dt > now else None
    except ValueError:
        return None


def create(user_id: int, name: str, steps: list[dict], schedule: str = "",
           require_approval: Optional[bool] = None) -> dict:
    if not steps:
        raise ValueError("A routine needs at least one step.")
    cleaned = []
    for step in steps:
        tool = str((step or {}).get("tool") or "").strip()
        if not tool:
            raise ValueError("Each routine step needs a tool name.")
        if tool not in TOOL_NAMES:
            raise ValueError(f"'{tool}' is not one of Gravity's real tools.")
        cleaned.append({"tool": tool, "args": (step or {}).get("args") or {}})
    if require_approval is None:
        require_approval = str(db.get_settings(user_id).get("routine_approval", "on")).lower() not in {
            "0", "off", "false"}
    next_run = next_occurrence(schedule) if schedule else None
    return db.add_routine(user_id, name, cleaned, schedule=schedule, enabled=True,
                          require_approval=bool(require_approval), next_run=next_run)


def update(user_id: int, routine_id: int, **changes) -> Optional[dict]:
    if "schedule" in changes:
        changes["next_run"] = next_occurrence(str(changes.get("schedule") or ""))
    if "steps" in changes and changes["steps"]:
        for step in changes["steps"]:
            tool = str((step or {}).get("tool") or "")
            if tool not in TOOL_NAMES:
                raise ValueError(f"'{tool}' is not one of Gravity's real tools.")
    return db.update_routine(user_id, routine_id, **changes)


def plan(user_id: int, routine: dict) -> list[dict]:
    steps = routine.get("steps") or []
    return [{
        "index": index + 1,
        "tool": step.get("tool"),
        "args": step.get("args") or {},
        "known_tool": step.get("tool") in TOOL_NAMES,
    } for index, step in enumerate(steps)]


def dry_run(user_id: int, routine: dict) -> dict:
    steps = plan(user_id, routine)
    unknown = [step["tool"] for step in steps if not step["known_tool"]]
    return {
        "ok": not unknown,
        "routine": routine.get("name"),
        "schedule": describe(str(routine.get("schedule") or "")),
        "next_run": routine.get("next_run"),
        "steps": steps,
        "message": (f"{len(steps)} step(s) are valid and will run in order." if not unknown
                    else f"Unknown tools: {', '.join(unknown)}"),
    }


def _execute_steps(user_id: int, routine: dict) -> dict:
    ctx = ToolContext(
        user_id=user_id,
        transcript=f"Routine: {routine.get('name') or 'Untitled'}",
        source="routine",
        settings=db.get_settings(user_id),
    )
    output, failed = [], False
    for step in routine.get("steps") or []:
        tool = str(step.get("tool") or "")
        args = step.get("args") or {}
        if tool not in TOOL_NAMES:
            output.append({"tool": tool, "ok": False, "message": "Unknown tool"})
            failed = True
            continue
        result = execute_tool(tool, args, ctx)
        output.append({"tool": tool, "ok": bool(result.get("ok")), "message": result.get("message", "")})
        if not result.get("ok"):
            failed = True
            break
    return {"ok": not failed, "output": output}


def run_now(user_id: int, routine_id: int, approved: bool = False) -> dict:
    routine = db.get_routine(user_id, routine_id)
    if not routine:
        return {"ok": False, "message": "That routine does not exist."}
    if routine.get("require_approval") and not approved:
        approval = db.add_approval(user_id, "routine", {
            "routine_id": routine_id,
            "name": routine.get("name"),
            "steps": routine.get("steps"),
        }, routine_id=routine_id)
        return {
            "ok": True,
            "status": "awaiting_approval",
            "approval": approval,
            "message": f"'{routine.get('name')}' is ready. Approve it to run {len(routine.get('steps') or [])} step(s).",
        }
    result = _execute_steps(user_id, routine)
    db.update_routine(user_id, routine_id, last_run=db.utcnow())
    next_run = next_occurrence(str(routine.get("schedule") or "")) if routine.get("schedule") else None
    if next_run:
        db.update_routine(user_id, routine_id, next_run=next_run)
    db.add_routine_run(user_id, routine_id, "success" if result["ok"] else "failed", "manual", result["output"])
    return {**result, "message": f"Ran '{routine.get('name')}'." if result["ok"]
            else f"'{routine.get('name')}' stopped at a failed step."}


def approve(user_id: int, approval_id: int, approve: bool = True) -> dict:
    approval = db.get_approval(user_id, approval_id)
    if not approval:
        return {"ok": False, "message": "That approval does not exist."}
    if approval.get("status") != "pending":
        return {"ok": False, "message": "That approval was already decided."}
    if not approve:
        db.decide_approval(user_id, approval_id, "rejected")
        return {"ok": True, "status": "rejected", "message": "Rejected."}
    payload = approval.get("payload") or {}
    routine_id = payload.get("routine_id") or approval.get("routine_id")
    routine = db.get_routine(user_id, routine_id) if routine_id else None
    if not routine:
        db.decide_approval(user_id, approval_id, "rejected")
        return {"ok": False, "message": "The routine behind this approval no longer exists."}
    result = _execute_steps(user_id, routine)
    db.decide_approval(user_id, approval_id, "approved" if result["ok"] else "failed")
    db.update_routine(user_id, routine_id, last_run=db.utcnow())
    next_run = next_occurrence(str(routine.get("schedule") or "")) if routine.get("schedule") else None
    if next_run:
        db.update_routine(user_id, routine_id, next_run=next_run)
    db.add_routine_run(user_id, routine_id, "success" if result["ok"] else "failed", "approved", result["output"])
    return {**result, "status": "approved" if result["ok"] else "failed"}


def list_with_runs(user_id: int) -> dict:
    return {"routines": db.list_routines(user_id), "runs": db.list_routine_runs(user_id, 25),
            "approvals": db.list_approvals(user_id, "pending")}


def seed_next_runs() -> None:
    for routine in db.unscheduled_routines():
        next_run = next_occurrence(str(routine.get("schedule") or ""))
        if next_run:
            db.update_routine(routine["user_id"], routine["id"], next_run=next_run)


class RoutineScheduler:
    """Background thread that turns due routines into approvals or runs."""

    def __init__(self, interval: float = 30.0) -> None:
        self.interval = max(10.0, float(interval))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_run: Optional[str] = None
        self.fired_total = 0

    def start(self) -> None:
        import os

        if os.environ.get("GRAVITY_DISABLE_ROUTINES", "").lower() in {"1", "true", "yes"}:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="gravity-routines", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        seed_next_runs()
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:  # noqa: BLE001
                print(f"[gravity] routine scheduler error: {exc}")
            self._stop.wait(self.interval)

    def run_once(self) -> list[dict]:
        fired = []
        now = _iso(_now())
        for routine in db.due_routines(now):
            user_id = routine["user_id"]
            try:
                if routine.get("require_approval"):
                    approval = db.add_approval(user_id, "routine", {
                        "routine_id": routine["id"],
                        "name": routine.get("name"),
                        "steps": routine.get("steps"),
                    }, routine_id=routine["id"])
                    fired.append({"routine": routine.get("name"), "status": "awaiting_approval",
                                  "approval_id": approval["id"]})
                else:
                    result = _execute_steps(user_id, routine)
                    db.add_routine_run(user_id, routine["id"], "success" if result["ok"] else "failed",
                                       "schedule", result["output"])
                    fired.append({"routine": routine.get("name"),
                                  "status": "success" if result["ok"] else "failed"})
            except Exception as exc:  # noqa: BLE001
                fired.append({"routine": routine.get("name"), "status": "error", "message": str(exc)})
            next_run = next_occurrence(str(routine.get("schedule") or ""))
            db.update_routine(user_id, routine["id"], last_run=now, next_run=next_run)
        if fired:
            self.fired_total += len(fired)
            self.last_run = now
        return fired

    def status(self) -> dict:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_seconds": self.interval,
            "last_run": self.last_run,
            "fired_total": self.fired_total,
        }


scheduler = RoutineScheduler()
