"""Live progress and visible multi-step plans.

The chat UI used to freeze on a single spinner while Gravity worked. This
module is a tiny per-user event bus: tools, the bridge and the planner publish
short events, the UI reads them from ``/api/progress`` or subscribes to
``/api/progress/stream`` (server-sent events).

Everything here is in-process and per-user. Events are diagnostic only: they
never turn a failed action into a successful one, and the audit log remains the
source of truth.
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
from typing import Optional

MAX_RETAINED = 120
MAX_QUEUE = 64

_COUNTER = itertools.count(1)
_LOCK = threading.Lock()
_RECENT: dict[int, list[dict]] = {}
_SUBSCRIBERS: dict[int, set[queue.Queue]] = {}
_PLANS: dict[int, dict] = {}


def _stamp() -> str:
    return time.strftime("%H:%M:%S")


def publish(user_id: int, kind: str, label: str, *, status: str = "running",
            stage: str = "", detail: str = "", tool: str = "", step: int = 0,
            total: int = 0, destructive: bool = False) -> dict:
    """Publish one progress event and return the stored copy."""
    event = {
        "id": next(_COUNTER),
        "ts": _stamp(),
        "kind": kind,
        "label": label,
        "status": status,
        "stage": stage,
        "detail": str(detail)[:600],
        "tool": tool,
        "step": step,
        "total": total,
        "destructive": bool(destructive),
    }
    with _LOCK:
        bucket = _RECENT.setdefault(int(user_id), [])
        bucket.append(event)
        del bucket[:-MAX_RETAINED]
        for subscriber in list(_SUBSCRIBERS.get(int(user_id), ())):
            try:
                subscriber.put_nowait(event)
            except queue.Full:
                pass
    return event


def publish_plan(user_id: int, steps: list[dict], source: str = "agent") -> dict:
    """Store and publish the current visible plan."""
    plan = {
        "source": source,
        "steps": [{
            "index": index + 1,
            "label": str(step.get("label") or step.get("tool") or "Step"),
            "tool": step.get("tool", ""),
            "destructive": bool(step.get("destructive")),
            "status": step.get("status", "pending"),
        } for index, step in enumerate(steps)],
        "updated_at": _stamp(),
    }
    with _LOCK:
        _PLANS[int(user_id)] = plan
    publish(int(user_id), "plan", f"Plan: {len(plan['steps'])} step(s)",
            detail="; ".join(step["label"] for step in plan["steps"]), status="running")
    return plan


def plan(user_id: int) -> dict:
    with _LOCK:
        return dict(_PLANS.get(int(user_id)) or {"source": "", "steps": [], "updated_at": ""})


def clear(user_id: int) -> None:
    with _LOCK:
        _PLANS.pop(int(user_id), None)


def recent(user_id: int, limit: int = 40) -> list[dict]:
    with _LOCK:
        return list(_RECENT.get(int(user_id), []))[-max(1, min(int(limit), MAX_RETAINED)):]


def subscribe(user_id: int) -> queue.Queue:
    subscriber: queue.Queue = queue.Queue(maxsize=MAX_QUEUE)
    with _LOCK:
        _SUBSCRIBERS.setdefault(int(user_id), set()).add(subscriber)
    return subscriber


def unsubscribe(user_id: int, subscriber: queue.Queue) -> None:
    with _LOCK:
        subscribers = _SUBSCRIBERS.get(int(user_id))
        if subscribers:
            subscribers.discard(subscriber)
            if not subscribers:
                _SUBSCRIBERS.pop(int(user_id), None)


def tool_started(user_id: int, name: str, args: dict, step: int = 0, total: int = 0) -> dict:
    return publish(user_id, "tool", name, stage="start", tool=name, step=step, total=total,
                   detail=_short_args(args), status="running")


def tool_finished(user_id: int, name: str, result: dict, step: int = 0, total: int = 0) -> dict:
    ok = bool(result.get("ok"))
    status = "done" if ok else ("waiting" if result.get("status") == "needs_confirmation" else "error")
    return publish(user_id, "tool", name, stage="finish", tool=name, step=step, total=total,
                   status=status, detail=str(result.get("message") or result.get("status") or "")[:400])


def _short_args(args: dict) -> str:
    if not isinstance(args, dict):
        return ""
    preferred = ("to", "title", "query", "text", "url", "app_name", "service", "action", "prompt")
    parts = []
    for key in preferred:
        value = args.get(key)
        if value not in (None, ""):
            parts.append(f"{key}={str(value)[:80]}")
    return ", ".join(parts[:3])
