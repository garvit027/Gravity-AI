"""Remote companion: talk to Gravity from Telegram.

Gravity starts a long-polling Telegram bot only when the user has added a bot
token from @BotFather and paired their chat with a one-time code. Messages from
linked chats run through the exact same agent and tool layer as local voice, so
a reply on the phone performs the same real actions. Unlinked chats are refused;
the token never leaves the local encrypted store.
"""

from __future__ import annotations

import asyncio
import html
import os
import threading
import time
from typing import Optional

import httpx

from backend import db
from backend.secrets_store import get_key, has_secret

API = "https://api.telegram.org/bot{token}/{method}"
HELP = (
    "Gravity is connected. Talk to me like you do on the Mac: log an expense, "
    "set a reminder, draft an email, ask what is on your screen, or run a routine.\n\n"
    "Commands: /status, /unlink, /help"
)


def token_for(user_id: int) -> str:
    return get_key(user_id, "companion_telegram_token").strip()


def configured(user_id: int) -> bool:
    return bool(token_for(user_id))


def _call(token: str, method: str, payload: Optional[dict] = None, timeout: float = 35) -> dict:
    with httpx.Client(timeout=timeout) as client:
        response = client.post(API.format(token=token, method=method), json=payload or {})
    try:
        body = response.json()
    except ValueError:
        return {"ok": False, "description": response.text[:400]}
    return body if isinstance(body, dict) else {"ok": False, "description": "Unexpected Telegram response."}


def bot_info(user_id: int) -> dict:
    token = token_for(user_id)
    if not token:
        return {"ok": False, "status": "needs_setup",
                "message": "Add a Telegram bot token from @BotFather in Settings → Remote companion."}
    data = _call(token, "getMe", timeout=15)
    if not data.get("ok"):
        return {"ok": False, "status": "telegram_error",
                "message": data.get("description") or "Telegram rejected the bot token."}
    return {"ok": True, "bot": data.get("result") or {}}


def pair_code(user_id: int) -> dict:
    code = db.create_companion_code(user_id, "telegram", ttl_minutes=30)
    return {
        **code,
        "message": (f"Send /pair {code['code']} to your Gravity bot within 30 minutes. "
                    "The code is single-use."),
    }


def link(user_id: int, chat_id: str) -> dict:
    return db.link_companion(user_id, str(chat_id), "telegram")


def unlink(user_id: int) -> dict:
    count = db.unlink_companion(user_id, "telegram")
    return {"ok": True, "unlinked": count, "message": "This Telegram chat is no longer linked."}


def status(user_id: int) -> dict:
    links = db.list_companion_links(user_id)
    return {
        "configured": configured(user_id),
        "enabled": str(db.get_settings(user_id).get("companion_enabled", "on")).lower() not in {
            "0", "off", "false"},
        "running": scheduler.status()["running"],
        "links": links,
        "bot": bot_info(user_id).get("bot", {}) if configured(user_id) else {},
    }


def notify(user_id: int, text: str) -> dict:
    """Send a proactive message to every linked Telegram chat."""
    token = token_for(user_id)
    if not token:
        return {"ok": False, "status": "needs_setup", "message": "No companion bot token."}
    links = db.list_companion_links(user_id)
    if not links:
        return {"ok": False, "status": "not_linked", "message": "No Telegram chat is linked."}
    sent = []
    for link_row in links:
        data = _call(token, "sendMessage", {"chat_id": link_row["chat_id"], "text": text})
        sent.append({"chat_id": link_row["chat_id"], "ok": bool(data.get("ok"))})
    return {"ok": all(item["ok"] for item in sent), "sent": sent}


def _authorised(chat_id: str) -> Optional[int]:
    return db.user_for_chat("telegram", str(chat_id))


def _reply(token: str, chat_id: str, text: str) -> None:
    _call(token, "sendMessage", {
        "chat_id": chat_id,
        "text": text[:4000],
        "disable_web_page_preview": True,
    })


def _handle_message(user_id: int, token: str, message: dict) -> None:
    chat = message.get("chat") or {}
    chat_id = str(chat.get("id") or "")
    if not chat_id:
        return
    text = str(message.get("text") or "").strip()
    if not text:
        _reply(token, chat_id, "I can only read text messages right now.")
        return
    lower = text.lower()

    if lower.startswith("/pair") or lower.startswith("/start"):
        parts = text.split()
        code = parts[1] if len(parts) > 1 else ""
        if not code:
            _reply(token, chat_id, "Send /pair followed by the 6-digit code from Gravity → Remote companion.")
            return
        owner = db.consume_companion_code(code, "telegram")
        if not owner:
            _reply(token, chat_id, "That pairing code is invalid or expired. Generate a new one in Gravity.")
            return
        db.link_companion(owner, chat_id, "telegram")
        _reply(token, chat_id, HELP)
        return

    linked_user = _authorised(chat_id)
    if not linked_user:
        _reply(token, chat_id, "This chat is not linked. Generate a pairing code in Gravity → Remote companion, "
                               "then send /pair CODE.")
        return

    if lower in {"/status", "status"}:
        user = db.get_user_by_id(linked_user) or {}
        _reply(token, chat_id, f"Connected as {user.get('name') or user.get('email') or 'your account'}. "
                               f"Routines: {len(db.list_routines(linked_user))}, "
                               f"pending approvals: {len(db.list_approvals(linked_user, 'pending'))}.")
        return
    if lower in {"/unlink", "unlink"}:
        db.unlink_companion(linked_user, "telegram")
        _reply(token, chat_id, "Unlinked. This chat will no longer control Gravity.")
        return
    if lower in {"/help", "help"}:
        _reply(token, chat_id, HELP)
        return

    from backend import llm

    user = db.get_user_by_id(linked_user) or {}
    try:
        result = asyncio.run(llm.run_agent(linked_user, text, [], "companion", user.get("name", "")))
        answer = str(result.get("reply") or result.get("message") or "").strip()
        actions = result.get("actions") or []
    except Exception as exc:  # noqa: BLE001
        answer = f"I hit an error: {type(exc).__name__}: {exc}"
        actions = []
    if not answer:
        answer = "Done."
    if actions:
        lines = [answer, ""]
        for action in actions[:6]:
            tool = action.get("tool") or action.get("name") or "action"
            ok = action.get("ok")
            lines.append(f"{'✓' if ok else '✗'} {tool}")
        answer = "\n".join(lines)
    _reply(token, chat_id, answer)


class CompanionBot:
    def __init__(self, interval: float = 2.0) -> None:
        self.interval = max(1.0, float(interval))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._offsets: dict[int, int] = {}
        self.last_error = ""
        self.last_message_at: Optional[str] = None

    def start(self) -> None:
        if os.environ.get("GRAVITY_DISABLE_COMPANION", "").lower() in {"1", "true", "yes"}:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="gravity-companion", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
            self._stop.wait(self.interval)

    def poll_once(self) -> int:
        handled = 0
        for user_id in db.all_user_ids():
            if str(db.get_settings(user_id).get("companion_enabled", "on")).lower() in {"0", "off", "false"}:
                continue
            token = token_for(user_id)
            if not token:
                continue
            offset = self._offsets.get(user_id, 0)
            data = _call(token, "getUpdates", {
                "offset": offset + 1 if offset else 0,
                "timeout": 0,
                "allowed_updates": ["message"],
            }, timeout=20)
            if not data.get("ok"):
                self.last_error = data.get("description") or "Telegram poll failed."
                continue
            for update in data.get("result") or []:
                update_id = int(update.get("update_id") or 0)
                self._offsets[user_id] = max(self._offsets.get(user_id, 0), update_id)
                message = update.get("message") or {}
                if message.get("text"):
                    _handle_message(user_id, token, message)
                    handled += 1
                    self.last_message_at = db.utcnow()
        return handled

    def status(self) -> dict:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "last_error": self.last_error,
            "last_message_at": self.last_message_at,
            "users_polling": len(self._offsets),
        }


scheduler = CompanionBot()
