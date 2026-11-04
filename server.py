"""Gravity AI server.

Real accounts, real per-user data, real LLM tool calling, real macOS control,
real voice in/out. Run with:

    python3 server.py --port 8000
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

# The Finder-launched app inherits no shell environment, so load credentials
# from .env files before backend modules read any configuration. Process
# environment still wins; the app data directory wins over a checkout.
_ORIGINAL_ENV = set(os.environ)
from backend.env_file import load_env_files

if os.environ.get("GRAVITY_DISABLE_ENV_FILES", "").lower() not in {"1", "true", "yes"}:
    load_env_files([os.path.join(BASE_DIR, ".env")], protected=_ORIGINAL_ENV)
    _DATA_DIR_HINT = os.environ.get("GRAVITY_DATA_DIR", os.path.join(BASE_DIR, "data"))
    load_env_files(
        [os.path.join(BASE_DIR, ".env"), os.path.join(_DATA_DIR_HINT, ".env")],
        protected=_ORIGINAL_ENV,
    )

from backend import db, knowledge_store, llm, native_bridge, oauth_google, oauth_openai, voice
from backend.computer_control import controller
from backend.secrets_store import (SECRET_KEYS, all_secret_keys, delete_secret, get_key,
                                   get_secret, has_secret, set_secret)
from backend.tools import ToolContext, execute_tool
VERSION = "3.0.0"
_started_at = time.time()
_last_screenshot: Optional[str] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    print(f"[gravity] data directory: {db.DATA_DIR}")

    parent_pid = os.environ.get("GRAVITY_PARENT_PID", "")
    if parent_pid:
        def watch_parent() -> None:
            original = os.getppid()
            while True:
                time.sleep(2)
                if os.getppid() != original or os.getppid() == 1:
                    os._exit(0)
        threading.Thread(target=watch_parent, daemon=True).start()

    yield


app = FastAPI(title="Gravity AI", version=VERSION, docs_url=None, redoc_url=None, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8000", "http://127.0.0.1:8000"],
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self' ws: wss:; "
            "font-src 'self' data:; frame-ancestors 'self'"
        )
    response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
    return response


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class RegisterBody(BaseModel):
    email: str
    password: str
    name: str


class LoginBody(BaseModel):
    email: str
    password: str


class ProfileBody(BaseModel):
    name: Optional[str] = None
    password: Optional[str] = None
    current_password: Optional[str] = None
    onboarded: Optional[bool] = None


class AccountDeleteBody(BaseModel):
    password: str


class CommandBody(BaseModel):
    text: str
    history: List[Dict[str, str]] = []
    source: str = "voice"


class SettingsBody(BaseModel):
    values: Dict[str, str] = {}
    secrets: Dict[str, str] = {}


class ExpenseBody(BaseModel):
    title: str
    amount: float
    currency: str = "INR"
    category: str = "General"
    payment_method: str = "Card"
    notes: str = ""


class TaskBody(BaseModel):
    title: str
    due_at: Optional[str] = None
    priority: str = "medium"
    category: str = "General"
    notes: str = ""


class TicketBody(BaseModel):
    title: str
    description: str = ""
    department: str = "General Support"
    priority: str = "medium"


class TicketStatusBody(BaseModel):
    status: str


class EmailBody(BaseModel):
    to: str
    subject: str
    body: str
    send: bool = False


class NoteBody(BaseModel):
    title: str
    content: str
    tags: str = ""


class EventBody(BaseModel):
    title: str
    starts_at: str
    ends_at: Optional[str] = None
    location: str = ""
    notes: str = ""


class MouseBody(BaseModel):
    x: float
    y: float
    button: str = "left"
    clicks: int = 1


class DragBody(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float


class TypeBody(BaseModel):
    text: str


class KeyBody(BaseModel):
    key: str


class OpenAppBody(BaseModel):
    app_name: str


class OpenUrlBody(BaseModel):
    url: str


class ClipboardBody(BaseModel):
    action: str = "read"
    text: str = ""


class NotifyBody(BaseModel):
    title: str = "Gravity AI"
    message: str


class SpeakBody(BaseModel):
    text: str
    voice: str = ""
    rate: int = 180


class ScrollBody(BaseModel):
    amount: int


# ---------------------------------------------------------------------------
# Auth + rate limiting
# ---------------------------------------------------------------------------

_login_attempts: dict[str, deque] = defaultdict(deque)


def _client_key(request: Request, email: str = "") -> str:
    ip = request.client.host if request.client else "unknown"
    return f"{ip}:{email.lower()}"


def _check_rate(key: str, limit: int = 8, window: int = 600) -> None:
    now = time.time()
    bucket = _login_attempts[key]
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(status_code=429, detail="Too many attempts. Wait a few minutes and try again.")
    bucket.append(now)


def _bearer(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.query_params.get("token", "")


def current_user(request: Request) -> dict:
    token = _bearer(request)
    user = db.get_user_by_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required")
    return user


def _ctx(user: dict, source: str = "ui") -> ToolContext:
    settings = db.get_settings(user["id"])
    settings["_name"] = user.get("name", "")
    return ToolContext(user_id=user["id"], source=source, settings=settings)


def _run_tool(user: dict, name: str, args: dict, source: str = "ui") -> dict:
    result = execute_tool(name, args, _ctx(user, source))
    return result


# ---------------------------------------------------------------------------
# Health + auth
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return {
        "ok": True,
        "app": "Gravity AI",
        "version": VERSION,
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "uptime_seconds": int(time.time() - _started_at),
        "platform": "macos" if os.uname().sysname == "Darwin" else os.uname().sysname.lower(),
    }


@app.post("/api/auth/register")
def register(body: RegisterBody, request: Request):
    _check_rate(_client_key(request, body.email), limit=10, window=900)
    try:
        result = db.create_user(body.email, body.password, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result


@app.post("/api/auth/login")
def login(body: LoginBody, request: Request):
    _check_rate(_client_key(request, body.email))
    try:
        return db.authenticate(body.email, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc))


@app.get("/api/auth/me")
def me(user: dict = Depends(current_user)):
    return {"user": user, "provider": llm.provider_status(user["id"])}


@app.patch("/api/auth/profile")
def update_profile(body: ProfileBody, user: dict = Depends(current_user)):
    if body.password:
        if not body.current_password or not db.check_user_password(user["id"], body.current_password):
            raise HTTPException(status_code=400, detail="Current password is incorrect")
        if len(body.password) < 8:
            raise HTTPException(status_code=400, detail="New password must be at least 8 characters")
    try:
        updated = db.update_user(user["id"], name=body.name, onboarded=body.onboarded,
                                 password=body.password or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"user": updated}


@app.post("/api/auth/logout")
def logout(request: Request, user: dict = Depends(current_user)):
    db.revoke_session(_bearer(request))
    return {"ok": True}


@app.delete("/api/auth/account")
def delete_account(body: AccountDeleteBody, user: dict = Depends(current_user)):
    if not db.check_user_password(user["id"], body.password):
        raise HTTPException(status_code=400, detail="Password is incorrect")
    for key in all_secret_keys():
        delete_secret(user["id"], key)
    knowledge_store.purge_user(user["id"])
    db.delete_user(user["id"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Settings, providers, voice
# ---------------------------------------------------------------------------

VALUE_KEYS = set(db.DEFAULT_SETTINGS.keys())


def _connection_payload(user: dict) -> dict:
    settings = db.get_settings(user["id"])
    client = oauth_google.public_client_config(user["id"])
    client["sheet_id"] = settings.get("google_sheet_id", "")
    return {
        "google_client": client,
        "connections": {
            "google_workspace": oauth_google.status(user["id"], "workspace"),
            "google_cloud": oauth_google.status(user["id"], "cloud"),
            "chatgpt": oauth_openai.status(user["id"]),
        },
    }


def _redirect_base(request: Request) -> str:
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    return f"http://127.0.0.1:{port}"


def _redirect_uris(request: Request) -> dict:
    base = _redirect_base(request)
    return {
        "google_workspace": f"{base}/api/connections/callback/google_workspace",
        "google_cloud": f"{base}/api/connections/callback/google_cloud",
        "chatgpt": f"{base}/api/connections/callback/chatgpt",
    }


def _settings_payload(user: dict) -> dict:
    values = db.get_settings(user["id"])
    return {
        "values": values,
        "secrets": {key: has_secret(user["id"], key) for key in SECRET_KEYS},
        "provider": llm.provider_status(user["id"]),
        "effective_provider": llm.effective_provider(user["id"]),
        "data_dir": db.DATA_DIR,
        **_connection_payload(user),
    }


@app.get("/api/settings")
def get_settings(user: dict = Depends(current_user)):
    return _settings_payload(user)


@app.put("/api/settings")
def update_settings(body: SettingsBody, user: dict = Depends(current_user)):
    values = {}
    for key, value in body.values.items():
        if key not in VALUE_KEYS:
            continue
        values[key] = str(value).strip()
    if "voice_rate" in values:
        try:
            values["voice_rate"] = str(max(90, min(320, int(values["voice_rate"]))))
        except ValueError:
            values["voice_rate"] = "180"
    if "smtp_port" in values:
        try:
            values["smtp_port"] = str(max(1, min(65535, int(values["smtp_port"]))))
        except ValueError:
            values["smtp_port"] = "587"
    db.set_settings(user["id"], values)

    for key, value in body.secrets.items():
        if key not in SECRET_KEYS:
            continue
        if value == "__keep__":
            continue
        set_secret(user["id"], key, value)

    return _settings_payload(user)


@app.post("/api/settings/test/provider")
async def test_provider(user: dict = Depends(current_user)):
    return await llm.test_provider(user["id"])


@app.post("/api/settings/test/email")
def test_email(user: dict = Depends(current_user)):
    settings = db.get_settings(user["id"])
    workspace = oauth_google.status(user["id"], "workspace")
    to = (settings.get("email_from") or settings.get("smtp_user")
          or workspace.get("email") or "").strip()
    if not to:
        return {"ok": False, "message": "Connect Google or add a from address first."}
    via_gmail = bool(workspace.get("connected"))
    result = _run_tool(user, "send_email", {
        "to": to,
        "subject": "Gravity AI test email",
        "body": ("This is a real test message sent by Gravity AI through your connected "
                 "Gmail account." if via_gmail else
                 "This is a real test message sent by Gravity AI. If you can read it, your SMTP settings work."),
    })
    return result


@app.get("/api/settings/models")
async def models(user: dict = Depends(current_user)):
    return await llm.list_provider_models(user["id"])


# ---------------------------------------------------------------------------
# Direct account connections (OAuth)
# ---------------------------------------------------------------------------

import html as _html


def _callback_page(title: str, message: str, ok: bool = True) -> HTMLResponse:
    color = "#0f9d58" if ok else "#d93025"
    body = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_html.escape(title)}</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:#0d0f14; color:#eef1f7;
         display:grid; place-items:center; min-height:100vh; margin:0; }}
  .card {{ max-width:520px; padding:36px; border-radius:20px; background:#151923; border:1px solid #262c3a; }}
  h1 {{ font-size:20px; margin:0 0 10px; color:{color}; }}
  p {{ line-height:1.55; color:#b8c0d0; margin:0 0 18px; }}
  a {{ color:#8ab4ff; }}
  code {{ background:#0d1119; padding:2px 6px; border-radius:6px; }}
</style></head>
<body><div class="card">
  <h1>{_html.escape(title)}</h1>
  <p>{_html.escape(message)}</p>
  <p>You can close this tab and return to Gravity AI.</p>
  <p><a href="/">Open Gravity AI</a></p>
</div></body></html>"""
    return HTMLResponse(body, status_code=200 if ok else 400)


@app.get("/api/connections")
def connections(request: Request, user: dict = Depends(current_user)):
    payload = _connection_payload(user)
    payload["redirect_uris"] = _redirect_uris(request)
    return payload


@app.post("/api/connections/{provider}/start")
def start_connection(provider: str, request: Request, user: dict = Depends(current_user)):
    redirect_uri = _redirect_uris(request).get(provider)
    if not redirect_uri:
        raise HTTPException(status_code=404, detail="Unknown connection")
    try:
        if provider == "google_workspace":
            result = oauth_google.start(user["id"], "workspace", redirect_uri)
        elif provider == "google_cloud":
            result = oauth_google.start(user["id"], "cloud", redirect_uri)
        elif provider == "chatgpt":
            result = oauth_openai.start(user["id"], redirect_uri)
        else:
            raise HTTPException(status_code=404, detail="Unknown connection")
    except oauth_google.OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except oauth_openai.OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.add_audit(user["id"], intent=f"connect_{provider}", tool="oauth_start",
                 tool_result={"ok": True, "redirect_uri": redirect_uri}, source="ui")
    return result


@app.get("/api/connections/callback/{provider}")
def connection_callback(provider: str, request: Request, code: str = "", state: str = "",
                        error: str = "", error_description: str = "", client_id: str = ""):
    try:
        if provider == "google_workspace":
            result = oauth_google.handle_callback(state, code, error or error_description)
        elif provider == "google_cloud":
            result = oauth_google.handle_callback(state, code, error or error_description)
        elif provider == "chatgpt":
            result = oauth_openai.handle_callback(state, code, error or error_description, client_id)
        else:
            raise HTTPException(status_code=404, detail="Unknown connection")
    except Exception as exc:  # noqa: BLE001
        return _callback_page("Sign-in did not finish", str(exc), ok=False)
    activated = _activate_connected_account(int(result.get("user_id") or 0), provider)
    label = result.get("label", provider)
    email = result.get("email") or ""
    suffix = f" as {email}" if email else ""
    reasoning = ""
    if activated:
        reasoning = f" Gravity will now use {llm.PROVIDER_LABELS.get(activated, activated)} for reasoning."
    return _callback_page(f"{label} connected",
                          f"Gravity AI is now connected{suffix}.{reasoning}")


def _activate_connected_account(user_id: int, connection: str) -> str:
    """Make a freshly connected account the reasoning provider when usable."""
    if not user_id:
        return ""
    settings = db.get_settings(user_id)
    if connection == "chatgpt":
        target = "chatgpt"
    elif connection == "google_cloud":
        # Google Cloud can back both Gemini and Claude. Keep Claude if the user
        # already picked it; otherwise activate Gemini through Google.
        target = "claude_vertex" if settings.get("provider") == "claude_vertex" else "gemini_oauth"
    else:
        return ""
    if llm.connected_account_provider(user_id, preferred=target) != target:
        return ""
    db.set_settings(user_id, {"provider": target})
    db.add_audit(user_id, intent=f"activate_{target}", tool="provider_select",
                 tool_result={"ok": True, "provider": target}, source="ui")
    return target


@app.post("/api/connections/{provider}/test")
async def test_connection(provider: str, user: dict = Depends(current_user)):
    try:
        if provider == "google_workspace":
            return oauth_google.test(user["id"], "workspace")
        if provider == "google_cloud":
            return oauth_google.test(user["id"], "cloud")
        if provider == "chatgpt":
            return await oauth_openai.test_async(user["id"])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": str(exc)}
    raise HTTPException(status_code=404, detail="Unknown connection")


@app.delete("/api/connections/{provider}")
def disconnect_connection(provider: str, user: dict = Depends(current_user)):
    try:
        if provider == "google_workspace":
            result = oauth_google.disconnect(user["id"], "workspace")
        elif provider == "google_cloud":
            result = oauth_google.disconnect(user["id"], "cloud")
        elif provider == "chatgpt":
            result = oauth_openai.disconnect(user["id"])
        else:
            raise HTTPException(status_code=404, detail="Unknown connection")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc))
    db.add_audit(user["id"], intent=f"disconnect_{provider}", tool="oauth_disconnect",
                 tool_result=result, source="ui")
    return result


@app.get("/api/connections/models")
async def connection_models(provider: str, user: dict = Depends(current_user)):
    if provider == "chatgpt":
        try:
            return await oauth_openai.list_models_async(user["id"])
        except Exception as exc:  # noqa: BLE001
            return {"models": [], "message": str(exc)}
    if provider == "claude_vertex":
        return await llm.list_provider_models(user["id"])
    raise HTTPException(status_code=404, detail="Unknown connection")


@app.get("/api/voice/voices")
def voices(user: dict = Depends(current_user)):
    return {"voices": voice.list_voices()}


@app.post("/api/voice/speak")
def speak(body: SpeakBody, user: dict = Depends(current_user)):
    settings = db.get_settings(user["id"])
    key = get_key(user["id"], "elevenlabs_api_key")
    try:
        result = voice.synthesize(body.text, body.voice or settings.get("voice", ""),
                                  body.rate or int(settings.get("voice_rate", "180")), key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc))
    return FileResponse(result["path"], media_type=result["mime"],
                        headers={"X-Voice-Engine": result["engine"], "Cache-Control": "no-store"})


@app.post("/api/voice/transcribe")
async def transcribe(file: UploadFile = File(...), user: dict = Depends(current_user)):
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio file is too large (25 MB max)")
    config = llm.provider_config(user["id"])
    provider, key, project, model = "", "", "", ""
    openai_key = get_key(user["id"], "openai_api_key")
    gemini_key = get_key(user["id"], "gemini_api_key")
    if openai_key:
        provider, key, model = "openai", openai_key, "whisper-1"
    elif gemini_key:
        provider, key, model = "gemini", gemini_key, "gemini-2.0-flash"
    elif config["provider"] == "gemini_oauth" and config.get("api_key"):
        provider, key = "gemini_oauth", config["api_key"]
        project, model = config.get("project", ""), "gemini-2.0-flash"
    try:
        result = await voice.transcribe(data, file.filename or "speech.m4a",
                                        file.content_type or "audio/mp4",
                                        provider, key, "", model, project)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc))
    if not result.get("text"):
        raise HTTPException(status_code=422, detail="No speech was detected in that clip.")
    return result


# ---------------------------------------------------------------------------
# Reasoning / command endpoint
# ---------------------------------------------------------------------------

@app.post("/api/command")
async def command(body: CommandBody, user: dict = Depends(current_user)):
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Say or type a command first")
    if len(text) > 4000:
        raise HTTPException(status_code=413, detail="Command is too long")
    result = await llm.run_agent(user["id"], text, body.history, body.source, user.get("name", ""))
    result["user"] = {"name": user["name"], "email": user["email"]}
    result["at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return result


# ---------------------------------------------------------------------------
# Dashboard + records
# ---------------------------------------------------------------------------

@app.get("/api/dashboard")
def dashboard(user: dict = Depends(current_user)):
    return {
        "counts": db.dashboard(user["id"]),
        "recent": db.list_audit(user["id"], 6),
        "provider": llm.provider_status(user["id"]),
        "permissions": controller.check_permissions(),
    }


@app.get("/api/expenses")
def expenses(user: dict = Depends(current_user)):
    rows = db.list_expenses(user["id"])
    breakdown: dict[str, float] = {}
    for row in rows:
        breakdown[row["category"]] = round(breakdown.get(row["category"], 0) + row["amount"], 2)
    return {"items": rows, "total": round(sum(r["amount"] for r in rows), 2), "breakdown": breakdown}


@app.post("/api/expenses")
def create_expense(body: ExpenseBody, user: dict = Depends(current_user)):
    result = _run_tool(user, "log_expense", body.model_dump())
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "Could not log expense"))
    return result


@app.delete("/api/expenses/{expense_id}")
def delete_expense(expense_id: int, user: dict = Depends(current_user)):
    if not db.delete_expense(user["id"], expense_id):
        raise HTTPException(status_code=404, detail="Expense not found")
    db.add_audit(user["id"], intent="delete_expense", tool="delete_expense",
                 tool_input={"id": expense_id}, tool_result={"ok": True}, source="ui")
    return {"ok": True}


@app.get("/api/tasks")
def tasks(user: dict = Depends(current_user)):
    return {"items": db.list_tasks(user["id"])}


@app.post("/api/tasks")
def create_task(body: TaskBody, user: dict = Depends(current_user)):
    result = _run_tool(user, "create_task", body.model_dump())
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "Could not create task"))
    return result


@app.patch("/api/tasks/{task_id}")
def toggle_task(task_id: int, user: dict = Depends(current_user)):
    try:
        row = db.toggle_task(user["id"], task_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    db.add_audit(user["id"], intent="toggle_task", tool="update_task",
                 tool_input={"id": task_id, "status": row["status"]},
                 tool_result={"ok": True, "data": row}, source="ui")
    return {"ok": True, "item": row}


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int, user: dict = Depends(current_user)):
    if not db.delete_task(user["id"], task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    db.add_audit(user["id"], intent="delete_task", tool="delete_task",
                 tool_input={"id": task_id}, tool_result={"ok": True}, source="ui")
    return {"ok": True}


@app.get("/api/tickets")
def tickets(user: dict = Depends(current_user)):
    return {"items": db.list_tickets(user["id"])}


@app.post("/api/tickets")
def create_ticket(body: TicketBody, user: dict = Depends(current_user)):
    result = _run_tool(user, "create_ticket", body.model_dump())
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "Could not create ticket"))
    return result


@app.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: int, body: TicketStatusBody, user: dict = Depends(current_user)):
    if body.status not in {"open", "in_progress", "resolved"}:
        raise HTTPException(status_code=400, detail="Invalid status")
    try:
        row = db.set_ticket_status(user["id"], ticket_id, body.status)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    db.add_audit(user["id"], intent="update_ticket", tool="update_ticket",
                 tool_input={"id": ticket_id, "status": body.status}, tool_result={"ok": True, "data": row}, source="ui")
    return {"ok": True, "item": row}


@app.delete("/api/tickets/{ticket_id}")
def delete_ticket(ticket_id: int, user: dict = Depends(current_user)):
    if not db.delete_ticket(user["id"], ticket_id):
        raise HTTPException(status_code=404, detail="Ticket not found")
    db.add_audit(user["id"], intent="delete_ticket", tool="delete_ticket",
                 tool_input={"id": ticket_id}, tool_result={"ok": True}, source="ui")
    return {"ok": True}


@app.get("/api/emails")
def emails(user: dict = Depends(current_user)):
    return {"items": db.list_emails(user["id"])}


@app.post("/api/emails")
def create_email(body: EmailBody, user: dict = Depends(current_user)):
    tool = "send_email" if body.send else "draft_email"
    result = _run_tool(user, tool, {"to": body.to, "subject": body.subject, "body": body.body})
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "Could not save email"))
    return result


@app.post("/api/emails/{email_id}/send")
def resend_email(email_id: int, user: dict = Depends(current_user)):
    rows = db.list_emails(user["id"])
    row = next((r for r in rows if r["id"] == email_id), None)
    if not row:
        raise HTTPException(status_code=404, detail="Email not found")
    result = _run_tool(user, "send_email", {"to": row["to_addr"], "subject": row["subject"], "body": row["body"]})
    return result


@app.delete("/api/emails/{email_id}")
def delete_email(email_id: int, user: dict = Depends(current_user)):
    rows = db.list_emails(user["id"])
    if not any(r["id"] == email_id for r in rows):
        raise HTTPException(status_code=404, detail="Email not found")
    conn = db.get_db()
    conn.execute("DELETE FROM emails WHERE id = ? AND user_id = ?", (email_id, user["id"]))
    conn.commit()
    conn.close()
    return {"ok": True}


@app.get("/api/notes")
def notes(user: dict = Depends(current_user)):
    return {"items": db.list_notes(user["id"])}


@app.post("/api/notes")
def create_note(body: NoteBody, user: dict = Depends(current_user)):
    result = _run_tool(user, "save_note", body.model_dump())
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "Could not save note"))
    return result


@app.delete("/api/notes/{note_id}")
def delete_note(note_id: int, user: dict = Depends(current_user)):
    row = db.delete_note(user["id"], note_id)
    if not row:
        raise HTTPException(status_code=404, detail="Note not found")
    knowledge_store.delete_note_file(row.get("file_path", ""))
    return {"ok": True}


@app.get("/api/events")
def events(user: dict = Depends(current_user)):
    return {"items": db.list_events(user["id"])}


@app.post("/api/events")
def create_event(body: EventBody, user: dict = Depends(current_user)):
    result = _run_tool(user, "create_calendar_event", body.model_dump())
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "Could not create event"))
    return result


@app.post("/api/events/{event_id}/open")
def open_event(event_id: int, user: dict = Depends(current_user)):
    row = next((r for r in db.list_events(user["id"]) if r["id"] == event_id), None)
    if not row:
        raise HTTPException(status_code=404, detail="Event not found")
    result = controller.open_file(row.get("ics_path", ""))
    return result


@app.get("/api/activity")
def activity(user: dict = Depends(current_user)):
    return {"items": db.list_audit(user["id"], 100)}


@app.get("/api/export/expenses.csv")
def export_expenses(user: dict = Depends(current_user)):
    folder = knowledge_store.export_dir(user["id"])
    path = os.path.join(folder, f"expenses-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(db.expenses_csv(user["id"]))
    return FileResponse(path, media_type="text/csv", filename="gravity-expenses.csv")


@app.get("/api/export/all.json")
def export_all(user: dict = Depends(current_user)):
    payload = {
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "user": user,
        "expenses": db.list_expenses(user["id"]),
        "tasks": db.list_tasks(user["id"]),
        "tickets": db.list_tickets(user["id"]),
        "emails": db.list_emails(user["id"]),
        "notes": db.list_notes(user["id"]),
        "events": db.list_events(user["id"]),
    }
    folder = knowledge_store.export_dir(user["id"])
    path = os.path.join(folder, f"gravity-export-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str)
    return FileResponse(path, media_type="application/json", filename="gravity-export.json")


# ---------------------------------------------------------------------------
# macOS permissions + computer use
# ---------------------------------------------------------------------------

@app.get("/api/permissions")
def permissions(user: dict = Depends(current_user)):
    return controller.check_permissions()


@app.post("/api/native/permissions")
async def native_permissions(request: Request):
    """Live TCC snapshot pushed by the signed macOS app, not by the browser."""
    token = request.headers.get("x-gravity-bridge", "")
    if not native_bridge.allowed(token):
        raise HTTPException(status_code=401, detail="Invalid native bridge token")
    try:
        payload = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid snapshot JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid snapshot")
    native_bridge.update(payload)
    return {"ok": True}


@app.post("/api/permissions/request")
def request_permissions(user: dict = Depends(current_user)):
    result = controller.request_permissions()
    db.add_audit(user["id"], intent="request_permissions", tool="permissions",
                 tool_result=result, source="ui")
    return result


@app.post("/api/permissions/open/{pane}")
def open_permission(pane: str, user: dict = Depends(current_user)):
    if pane not in {"accessibility", "screen", "microphone", "speech_recognition",
                    "full_disk", "automation", "notifications"}:
        raise HTTPException(status_code=400, detail="Unknown permission pane")
    return controller.open_permission_pane(pane)


@app.get("/api/computer/status")
def computer_status(user: dict = Depends(current_user)):
    return {
        "permissions": controller.check_permissions(),
        "mouse": controller.mouse_position(),
        "screen": controller.screen_size(),
        "active_window": controller.active_window(),
    }


@app.post("/api/computer/mouse")
def computer_mouse(body: MouseBody, user: dict = Depends(current_user)):
    args = {"action": "move", "x": body.x, "y": body.y}
    if body.clicks >= 2:
        args["action"] = "double_click"
    elif body.button == "right":
        args["action"] = "right_click"
    elif body.clicks == 1 and body.button == "left" and body.x is not None:
        args["action"] = "click"
    return _run_tool(user, "control_mouse", args)


@app.post("/api/computer/drag")
def computer_drag(body: DragBody, user: dict = Depends(current_user)):
    result = controller.drag(body.x1, body.y1, body.x2, body.y2)
    db.add_audit(user["id"], intent="drag", tool="control_mouse", tool_input=body.model_dump(),
                 tool_result=result, source="ui")
    return result


@app.post("/api/computer/scroll")
def computer_scroll(body: ScrollBody, user: dict = Depends(current_user)):
    result = controller.scroll(body.amount)
    db.add_audit(user["id"], intent="scroll", tool="scroll", tool_input=body.model_dump(),
                 tool_result=result, source="ui")
    return result


@app.post("/api/computer/type")
def computer_type(body: TypeBody, user: dict = Depends(current_user)):
    return _run_tool(user, "type_text", body.model_dump())


@app.post("/api/computer/key")
def computer_key(body: KeyBody, user: dict = Depends(current_user)):
    return _run_tool(user, "press_key", body.model_dump())


@app.post("/api/computer/open")
def computer_open(body: OpenAppBody, user: dict = Depends(current_user)):
    return _run_tool(user, "open_app", body.model_dump())


@app.post("/api/computer/url")
def computer_url(body: OpenUrlBody, user: dict = Depends(current_user)):
    return _run_tool(user, "open_url", body.model_dump())


@app.post("/api/computer/clipboard")
def computer_clipboard(body: ClipboardBody, user: dict = Depends(current_user)):
    return _run_tool(user, "clipboard", body.model_dump())


@app.post("/api/computer/notify")
def computer_notify(body: NotifyBody, user: dict = Depends(current_user)):
    return _run_tool(user, "notify", body.model_dump())


@app.post("/api/computer/screenshot")
def computer_screenshot(user: dict = Depends(current_user)):
    global _last_screenshot
    result = _run_tool(user, "take_screenshot", {})
    if result.get("ok") and result.get("data", {}).get("path"):
        _last_screenshot = result["data"]["path"]
    return result


@app.get("/api/computer/screenshot")
def latest_screenshot(user: dict = Depends(current_user)):
    if not _last_screenshot or not os.path.exists(_last_screenshot):
        raise HTTPException(status_code=404, detail="No screenshot yet")
    return FileResponse(_last_screenshot, media_type="image/png",
                        headers={"Cache-Control": "no-store"})


@app.post("/api/computer/shortcut")
def computer_shortcut(body: OpenAppBody, user: dict = Depends(current_user)):
    return _run_tool(user, "run_shortcut", {"name": body.app_name})


# ---------------------------------------------------------------------------
# Downloads + frontend
# ---------------------------------------------------------------------------

@app.get("/api/download/dmg")
def download_dmg():
    path = os.path.join(STATIC_DIR, "GravityAI.dmg")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="DMG has not been built yet. Run native/build_app.sh")
    return FileResponse(path, filename="GravityAI.dmg", media_type="application/x-apple-diskimage")


@app.get("/api/download/zip")
def download_zip():
    path = os.path.join(STATIC_DIR, "GravityAI.zip")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="App archive has not been built yet. Run native/build_app.sh")
    return FileResponse(path, filename="GravityAI.zip", media_type="application/zip")


@app.get("/", response_class=HTMLResponse)
def index():
    path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(path):
        return FileResponse(path)
    return HTMLResponse("<h1>Gravity AI</h1><p>Frontend is missing.</p>", status_code=500)


if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = parser.parse_args()
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
