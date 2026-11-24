"""A local bridge to the Gravity Chrome extension.

The extension keeps using the Chrome profile the person is already signed into,
so Gmail, Docs, Sheets, Calendar, Drive and WhatsApp need no Google OAuth. The
server queues a DOM-level command, the extension long-polls for it and posts the
result back. If the extension is not installed or no tab can serve the request,
every caller receives an explicit ``bridge_unavailable`` result instead of a
pretend success.
"""

from __future__ import annotations

import base64
import mimetypes
import os
import queue
import secrets
import threading
import time
import uuid
from typing import Optional

from backend import db, progress

_seen: dict[int, float] = {}
_stage: dict[int, dict] = {}
_queues: dict[int, "queue.Queue[dict]"] = {}
_inflight: dict[int, dict] = {}
_waiting: dict[str, dict] = {}
_lock = threading.Lock()

CONNECTED_WINDOW = 75  # seconds since the extension last polled
# A cold navigation to a Google app can take 25-35s before the content script
# gets to answer, so the server must out-wait the extension's own navigation
# timeout. Otherwise a perfectly good result arrives after we stopped waiting.
DEFAULT_TIMEOUT = float(os.environ.get("GRAVITY_BRIDGE_TIMEOUT", "45"))
INFLIGHT_TTL = 60  # seconds a delivered command may be re-delivered
REDELIVER_AFTER = 3  # nudge a frozen MV3 worker until it answers


def ensure_token(user_id: int) -> str:
    settings = db.get_settings(user_id)
    token = str(settings.get("bridge_token") or "").strip()
    if token:
        return token
    token = secrets.token_urlsafe(28)
    db.set_setting(user_id, "bridge_token", token)
    return token


def rotate_token(user_id: int) -> str:
    token = secrets.token_urlsafe(28)
    db.set_setting(user_id, "bridge_token", token)
    return token


def user_for_token(token: str) -> Optional[int]:
    return db.user_for_setting("bridge_token", (token or "").strip())


def _queue(user_id: int) -> "queue.Queue[dict]":
    with _lock:
        if user_id not in _queues:
            _queues[user_id] = queue.Queue()
        return _queues[user_id]


def touch(user_id: int) -> None:
    _seen[user_id] = time.time()
    db.set_setting(user_id, "bridge_last_seen", str(int(time.time())))


def connected(user_id: int) -> bool:
    return (time.time() - _seen.get(user_id, 0)) < CONNECTED_WINDOW


def set_stage(user_id: int, payload: dict) -> dict:
    """Record the extension's real action stage and surface it in live progress."""
    stage = {
        "stage": str(payload.get("stage") or ""),
        "command_id": str(payload.get("command_id") or ""),
        "action": str(payload.get("action") or ""),
        "result": str(payload.get("result") or "")[:600],
        "error": str(payload.get("error") or "")[:600],
        "at": time.strftime("%H:%M:%S"),
    }
    with _lock:
        _stage[int(user_id)] = stage
    progress.publish(int(user_id), "bridge", stage["stage"] or "Bridge", status="running",
                     stage=stage["stage"], detail=stage["action"] or stage["result"] or stage["error"],
                     tool=stage["action"])
    return stage


def stage(user_id: int) -> dict:
    with _lock:
        return dict(_stage.get(int(user_id)) or {})


def status(user_id: int) -> dict:
    settings = db.get_settings(user_id)
    token = str(settings.get("bridge_token") or "")
    last = _seen.get(user_id, 0)
    return {
        "enabled": str(settings.get("bridge_enabled", "on")).lower() not in {"0", "off", "false"},
        "configured": bool(token),
        "connected": connected(user_id),
        "last_seen_seconds": round(time.time() - last, 1) if last else None,
        "token_preview": (token[:6] + "…" + token[-4:]) if len(token) > 12 else token,
        "queued": _queue(user_id).qsize(),
        "stage": stage(user_id),
        "capabilities": [
            "gmail.search", "gmail.inbox", "gmail.read", "gmail.send", "gmail.reply", "gmail.draft",
            "docs.create", "docs.append", "docs.read",
            "sheets.create", "sheets.append", "sheets.read",
            "calendar.list", "calendar.create", "drive.search", "whatsapp.send",
        ],
    }


def poll(user_id: int, timeout: float = 25.0) -> Optional[dict]:
    """Return the next command for this user.

    MV3 service workers get frozen between events, and a frozen worker can hold
    the first push until something wakes it again. The last delivered command is
    kept as ``inflight`` and handed out again on every poll; the extension
    dedupes by id, so an action is never executed twice while a short retry gap
    keeps a frozen worker from stalling the whole action.
    """
    touch(user_id)
    with _lock:
        entry = _inflight.get(user_id)
    if entry:
        age = time.time() - entry["delivered_at"]
        if age >= REDELIVER_AFTER:
            if age < INFLIGHT_TTL:
                entry["delivered_at"] = time.time()
                print(f"[bridge] re-deliver {entry['command'].get('action')} id={entry['command'].get('id')} age={age:.1f}s",
                      flush=True)
                return entry["command"]
            with _lock:
                _inflight.pop(user_id, None)
    try:
        command = _queue(user_id).get(timeout=max(0.2, min(30.0, timeout)))
    except queue.Empty:
        return None
    touch(user_id)
    with _lock:
        _inflight[user_id] = {"command": command, "delivered_at": time.time()}
    print(f"[bridge] deliver {command.get('action')} id={command.get('id')}", flush=True)
    return command


def submit(user_id: int, command_id: str, result: dict) -> bool:
    touch(user_id)
    with _lock:
        entry = _inflight.get(user_id)
        if entry and entry["command"].get("id") == command_id:
            _inflight.pop(user_id, None)
        waiting = _waiting.get(command_id)
    if not waiting or waiting["user_id"] != user_id:
        print(f"[bridge] result for {command_id} but nobody waiting (ok={bool((result or {}).get('ok'))})", flush=True)
        return False
    print(f"[bridge] result {command_id} ok={(result or {}).get('ok')} status={(result or {}).get('status')}", flush=True)
    waiting["result"] = result or {}
    waiting["event"].set()
    return True


def run(user_id: int, action: str, payload: Optional[dict] = None,
        timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Queue an action and wait for the extension to finish it."""
    settings = db.get_settings(user_id)
    if str(settings.get("bridge_enabled", "on")).lower() in {"0", "off", "false"}:
        return {"ok": False, "status": "bridge_disabled",
                "message": "The Gravity browser extension bridge is turned off in Settings."}
    if not connected(user_id):
        return {
            "ok": False,
            "status": "bridge_unavailable",
            "needs_extension": True,
            "message": ("The Gravity browser extension is not connected, so I cannot control the page "
                        "directly. Open Chrome with the extension installed, or use the slower "
                        "accessibility path."),
        }
    command_id = uuid.uuid4().hex
    entry = {"user_id": user_id, "event": threading.Event(), "result": None}
    with _lock:
        _waiting[command_id] = entry
    _queue(user_id).put({
        "id": command_id,
        "action": action,
        "payload": payload or {},
        "created_at": time.time(),
    })
    print(f"[bridge] queued {action} id={command_id}", flush=True)
    got = entry["event"].wait(timeout)
    with _lock:
        _waiting.pop(command_id, None)
    if not got:
        return {"ok": False, "status": "bridge_timeout", "needs_extension": not connected(user_id),
                "message": (f"The browser extension did not finish {action} within {int(timeout)} seconds, "
                            "so I did not claim it worked.")}
    result = entry["result"] or {}
    result.setdefault("ok", False)
    result.setdefault("status", "success" if result["ok"] else "error")
    return result


def read_file(path: str, max_bytes: int = 12 * 1024 * 1024) -> dict:
    """Return a local file as base64 for a content-script attachment picker."""
    path = os.path.expanduser((path or "").strip())
    if not path or not os.path.isfile(path):
        return {"ok": False, "status": "not_found", "message": f"File not found: {path}"}
    size = os.path.getsize(path)
    if size > max_bytes:
        return {"ok": False, "status": "too_large",
                "message": f"{os.path.basename(path)} is larger than {max_bytes // (1024 * 1024)} MB."}
    with open(path, "rb") as handle:
        data = handle.read()
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return {
        "ok": True,
        "name": os.path.basename(path),
        "mime": mime,
        "size": size,
        "data": base64.b64encode(data).decode("ascii"),
    }


def setup_snippet(token: str, base_url: str = "http://127.0.0.1:8765") -> dict:
    return {
        "base_url": base_url,
        "token": token,
        "header": "X-Gravity-Bridge",
        "steps": [
            "Open chrome://extensions and turn on Developer mode.",
            "Choose Load unpacked and select the extension/ folder in the Gravity project.",
            "Open the Gravity Bridge extension options and paste the server URL and token below.",
            "Keep Chrome running while you use Gmail, Calendar or Drive commands.",
        ],
    }
