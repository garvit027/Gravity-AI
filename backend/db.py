"""
Gravity AI - SQLite persistence layer.

Everything is scoped to a real user account. There is no seeded demo data:
the database starts empty and only contains what the signed-in user creates.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from backend import vault

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("GRAVITY_DATA_DIR", os.path.join(BASE_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "gravity.db")
SESSION_DAYS = 30
vault.configure(DATA_DIR)


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def local_now() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def get_db() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'owner',
    onboarded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    amount REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    category TEXT NOT NULL DEFAULT 'General',
    payment_method TEXT NOT NULL DEFAULT 'Card',
    notes TEXT DEFAULT '',
    spent_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    notes TEXT DEFAULT '',
    due_at TEXT,
    priority TEXT NOT NULL DEFAULT 'medium',
    category TEXT NOT NULL DEFAULT 'General',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ticket_number TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    department TEXT NOT NULL DEFAULT 'General Support',
    priority TEXT NOT NULL DEFAULT 'medium',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    UNIQUE(user_id, ticket_number)
);

CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    error TEXT DEFAULT '',
    sent_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags TEXT DEFAULT '',
    file_path TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT,
    location TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    ics_path TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    tags TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_actions (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS confirmations (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source TEXT NOT NULL DEFAULT 'voice',
    transcript TEXT NOT NULL DEFAULT '',
    intent TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    tool_input TEXT NOT NULL DEFAULT '{}',
    tool_result TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'success',
    model TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    schedule TEXT NOT NULL DEFAULT '',
    steps TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    require_approval INTEGER NOT NULL DEFAULT 1,
    last_run TEXT,
    next_run TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routine_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    routine_id INTEGER,
    status TEXT NOT NULL DEFAULT 'success',
    mode TEXT NOT NULL DEFAULT 'run',
    output TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'routine',
    routine_id INTEGER,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS undo_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    undo TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'available',
    created_at TEXT NOT NULL,
    undone_at TEXT
);

CREATE TABLE IF NOT EXISTS companion_links (
    platform TEXT NOT NULL DEFAULT 'telegram',
    chat_id TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    last_seen TEXT,
    PRIMARY KEY (platform, chat_id)
);

CREATE TABLE IF NOT EXISTS companion_codes (
    code TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    platform TEXT NOT NULL DEFAULT 'telegram',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS integration_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    service TEXT NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'success',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS remote_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT 'Phone',
    token_hash TEXT NOT NULL UNIQUE,
    token_preview TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT 'android',
    created_at TEXT NOT NULL,
    last_seen TEXT,
    revoked INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_expenses_user ON expenses(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_user ON tasks(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_user ON tickets(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_emails_user ON emails(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_notes_user ON notes(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_routines_user ON routines(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_runs_user ON routine_runs(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_undo_user ON undo_log(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_usage_user ON integration_usage(user_id, id DESC);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, declaration: str) -> None:
    """Add a column to an existing table without touching existing data."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def init_db() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    vault.configure(DATA_DIR)
    vault.key_path()  # create the key before the first sealed write
    conn = get_db()
    conn.executescript(SCHEMA)
    # Reminder delivery is tracked per task/event so a due item fires exactly
    # once, even across server restarts.
    _ensure_column(conn, "tasks", "notified_at", "TEXT")
    _ensure_column(conn, "events", "notified_at", "TEXT")
    # Upgrades that shipped after the original schema.
    _ensure_column(conn, "tasks", "repeat_rule", "TEXT DEFAULT ''")
    _ensure_column(conn, "tasks", "snoozed_until", "TEXT")
    _ensure_column(conn, "tasks", "action_url", "TEXT DEFAULT ''")
    _ensure_column(conn, "events", "repeat_rule", "TEXT DEFAULT ''")
    _ensure_column(conn, "emails", "cc", "TEXT DEFAULT ''")
    _ensure_column(conn, "emails", "bcc", "TEXT DEFAULT ''")
    _ensure_column(conn, "emails", "attachments", "TEXT DEFAULT ''")
    _ensure_column(conn, "emails", "provider", "TEXT DEFAULT ''")
    _ensure_column(conn, "emails", "message_id", "TEXT DEFAULT ''")
    _ensure_column(conn, "memories", "scope", "TEXT DEFAULT 'general'")
    _ensure_column(conn, "memories", "source", "TEXT DEFAULT 'manual'")
    _ensure_column(conn, "memories", "weight", "REAL DEFAULT 1.0")
    _ensure_column(conn, "memories", "last_used_at", "TEXT")
    _ensure_column(conn, "memories", "embedding", "TEXT DEFAULT ''")
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + salt.hex() + "$" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, n, r, p, salt_hex, digest_hex = stored.split("$")
        if algorithm != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(bytes.fromhex(digest_hex)),
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _public_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "onboarded": bool(row["onboarded"]),
        "created_at": row["created_at"],
    }


def create_user(email: str, password: str, name: str) -> dict:
    email = email.strip().lower()
    name = name.strip()
    if not email or "@" not in email or "." not in email.split("@")[-1]:
        raise ValueError("Enter a valid email address")
    if not name:
        raise ValueError("Enter your name")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")

    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO users (email, name, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (email, name, hash_password(password), utcnow()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        user = _public_user(row)
        token = _create_session(conn, user["id"])
        return {"user": user, "token": token}
    except sqlite3.IntegrityError:
        raise ValueError("An account with this email already exists")
    finally:
        conn.close()


def authenticate(email: str, password: str) -> dict:
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            raise ValueError("Invalid email or password")
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utcnow(), row["id"]))
        conn.commit()
        token = _create_session(conn, row["id"])
        return {"user": _public_user(row), "token": token}
    finally:
        conn.close()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = "gai_" + secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, created_at, last_seen, expires_at) VALUES (?, ?, ?, ?, ?)",
        (
            _token_hash(token),
            user_id,
            now.replace(microsecond=0).isoformat(),
            now.replace(microsecond=0).isoformat(),
            (now + timedelta(days=SESSION_DAYS)).replace(microsecond=0).isoformat(),
        ),
    )
    conn.commit()
    return token


def get_user_by_token(token: str) -> Optional[dict]:
    if not token:
        return None
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT u.*, s.last_seen FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ? AND s.expires_at > ?""",
            (_token_hash(token), utcnow()),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (utcnow(), _token_hash(token))
        )
        conn.commit()
        return _public_user(row)
    finally:
        conn.close()


def revoke_session(token: str) -> None:
    conn = get_db()
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
    conn.commit()
    conn.close()


def update_user(user_id: int, name: Optional[str] = None, onboarded: Optional[bool] = None,
                password: Optional[str] = None) -> dict:
    conn = get_db()
    try:
        if name is not None and name.strip():
            conn.execute("UPDATE users SET name = ? WHERE id = ?", (name.strip(), user_id))
        if onboarded is not None:
            conn.execute("UPDATE users SET onboarded = ? WHERE id = ?", (1 if onboarded else 0, user_id))
        if password is not None:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _public_user(row)
    finally:
        conn.close()


def primary_user_id() -> Optional[int]:
    """Best-effort local user for native-shell settings (most recent session)."""
    conn = get_db()
    try:
        row = conn.execute("SELECT user_id FROM sessions ORDER BY last_seen DESC LIMIT 1").fetchone()
        if row:
            return int(row["user_id"])
        row = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        return int(row["id"]) if row else None
    finally:
        conn.close()


def check_user_password(user_id: int, password: str) -> bool:
    conn = get_db()
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        return bool(row and verify_password(password, row["password_hash"]))
    finally:
        conn.close()


def get_user_email(user_id: int) -> str:
    conn = get_db()
    row = conn.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    return str(row["email"]) if row else ""


def delete_user(user_id: int) -> None:
    conn = get_db()
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Settings (non-secret). Secrets live in the macOS Keychain.
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS = {
    "provider": "local",
    "model": "",
    "base_url": "",
    "voice": "",
    "voice_engine": "browser",
    "voice_rate": "180",
    "voice_out": "on",
    # Voice in: apple = Siri/Dictation, account = record locally and use the
    # user's connected ChatGPT/Gemini account through the local engine.
    "voice_input_mode": "account",
    "transcription_provider": "auto",
    "transcription_model": "",
    "email_from": "",
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_security": "starttls",
    "sheet_webhook": "",
    "confirm_computer_use": "on",
    "destructive_confirmation": "on",
    "google_client_id": "",
    "google_cloud_project": "",
    "google_sheet_id": "",
    "vertex_region": "global",
    # Local bridge / browser extension
    "bridge_enabled": "on",
    "bridge_token": "",
    "bridge_last_seen": "",
    # Native shell
    "global_hotkey": "cmd+shift+space",
    "menu_bar_mode": "off",
    "start_at_login": "off",
    "wake_word_enabled": "on",
    "always_listening": "off",
    # Companion
    # (the Telegram bot token is a secret and lives in the encrypted store)
    "companion_enabled": "on",
    # Integrations (non-secret configuration)
    "slack_default_channel": "",
    "discord_webhook": "",
    "telegram_default_chat": "",
    "notion_parent_page": "",
    "github_repo": "",
    "jira_base_url": "",
    "jira_email": "",
    "jira_project": "",
    "linear_team": "",
    "spotify_market": "US",
    # Routines
    "routine_approval": "on",
    "routine_timezone": "",
    # Local MCP server
    "mcp_enabled": "on",
    "mcp_token": "",
    # Updates
    "update_feed_url": "",
    "update_channel": "stable",
}


def get_settings(user_id: int) -> dict:
    conn = get_db()
    try:
        rows = conn.execute("SELECT key, value FROM settings WHERE user_id = ?", (user_id,)).fetchall()
        result = dict(DEFAULT_SETTINGS)
        result.update({r["key"]: r["value"] for r in rows})
        return result
    finally:
        conn.close()


def set_setting(user_id: int, key: str, value: str) -> None:
    conn = get_db()
    conn.execute(
        """INSERT INTO settings (user_id, key, value, updated_at) VALUES (?, ?, ?, ?)
           ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
        (user_id, key, str(value), utcnow()),
    )
    conn.commit()
    conn.close()


def set_settings(user_id: int, values: dict) -> None:
    conn = get_db()
    now = utcnow()
    for key, value in values.items():
        conn.execute(
            """INSERT INTO settings (user_id, key, value, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (user_id, key, str(value), now),
        )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Expenses
# ---------------------------------------------------------------------------

def list_expenses(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM expenses WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_expense(user_id: int, title: str, amount: float, currency: str = "INR",
                category: str = "General", payment_method: str = "Card",
                notes: str = "", spent_at: Optional[str] = None) -> dict:
    if amount <= 0:
        raise ValueError("Amount must be greater than zero")
    conn = get_db()
    now = utcnow()
    cur = conn.execute(
        """INSERT INTO expenses (user_id, title, amount, currency, category, payment_method, notes, spent_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, title.strip(), round(float(amount), 2), currency, category, payment_method, notes,
         spent_at or local_now(), now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM expenses WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return dict(row)


def delete_expense(user_id: int, expense_id: int) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM expenses WHERE id = ? AND user_id = ?", (expense_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


def expenses_csv(user_id: int) -> str:
    rows = list_expenses(user_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Date", "Title", "Amount", "Currency", "Category", "Payment method", "Notes"])
    for r in rows:
        writer.writerow([r["spent_at"], r["title"], r["amount"], r["currency"], r["category"],
                         r["payment_method"], r["notes"]])
    return out.getvalue()


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

def list_tasks(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE user_id = ? ORDER BY (status = 'completed'), COALESCE(due_at, '9999'), id DESC",
        (user_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_task(user_id: int, title: str, due_at: Optional[str] = None, priority: str = "medium",
             category: str = "General", notes: str = "") -> dict:
    conn = get_db()
    cur = conn.execute(
        """INSERT INTO tasks (user_id, title, notes, due_at, priority, category, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user_id, title.strip(), notes, due_at, priority, category, utcnow()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return dict(row)


def toggle_task(user_id: int, task_id: int) -> dict:
    conn = get_db()
    row = conn.execute("SELECT * FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id)).fetchone()
    if not row:
        conn.close()
        raise ValueError("Task not found")
    new_status = "completed" if row["status"] == "pending" else "pending"
    conn.execute(
        "UPDATE tasks SET status = ?, completed_at = ? WHERE id = ? AND user_id = ?",
        (new_status, utcnow() if new_status == "completed" else None, task_id, user_id),
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    return dict(updated)


def delete_task(user_id: int, task_id: int) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------

def list_tickets(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM tickets WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_ticket(user_id: int, title: str, description: str = "", department: str = "General Support",
               priority: str = "medium") -> dict:
    conn = get_db()
    number = "GRV-" + datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(2).upper()
    cur = conn.execute(
        """INSERT INTO tickets (user_id, ticket_number, title, description, department, priority, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user_id, number, title.strip(), description, department, priority, utcnow()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM tickets WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return dict(row)


def set_ticket_status(user_id: int, ticket_id: int, status: str) -> dict:
    conn = get_db()
    cur = conn.execute(
        "UPDATE tickets SET status = ?, resolved_at = ? WHERE id = ? AND user_id = ?",
        (status, utcnow() if status == "resolved" else None, ticket_id, user_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM tickets WHERE id = ? AND user_id = ?", (ticket_id, user_id)).fetchone()
    conn.close()
    if not cur.rowcount or not row:
        raise ValueError("Ticket not found")
    return dict(row)


def delete_ticket(user_id: int, ticket_id: int) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM tickets WHERE id = ? AND user_id = ?", (ticket_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Email records
# ---------------------------------------------------------------------------

def list_emails(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM emails WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()
    conn.close()
    return [vault.open_fields(dict(r), ("subject", "body", "attachments")) for r in rows]


def add_email(user_id: int, to_addr: str, subject: str, body: str, status: str = "draft",
              error: str = "", cc: str = "", bcc: str = "", attachments: str = "",
              provider: str = "", message_id: str = "") -> dict:
    conn = get_db()
    now = utcnow()
    cur = conn.execute(
        """INSERT INTO emails (user_id, to_addr, subject, body, status, error, sent_at, created_at,
                               cc, bcc, attachments, provider, message_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, to_addr.strip(), vault.encrypt(subject.strip()), vault.encrypt(body), status, error,
         now if status == "sent" else None, now, cc, bcc, vault.encrypt(attachments), provider, message_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM emails WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return vault.open_fields(dict(row), ("subject", "body", "attachments"))


def set_email_status(user_id: int, email_id: int, status: str, error: str = "") -> dict:
    conn = get_db()
    conn.execute(
        "UPDATE emails SET status = ?, error = ?, sent_at = ? WHERE id = ? AND user_id = ?",
        (status, error, utcnow() if status == "sent" else None, email_id, user_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM emails WHERE id = ? AND user_id = ?", (email_id, user_id)).fetchone()
    conn.close()
    if not row:
        raise ValueError("Email not found")
    return vault.open_fields(dict(row), ("subject", "body", "attachments"))


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------

def list_notes(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM notes WHERE user_id = ? ORDER BY updated_at DESC", (user_id,)).fetchall()
    conn.close()
    return [vault.open_fields(dict(r), ("title", "content")) for r in rows]


def add_note(user_id: int, title: str, content: str, tags: str = "", file_path: str = "") -> dict:
    conn = get_db()
    now = utcnow()
    cur = conn.execute(
        """INSERT INTO notes (user_id, title, content, tags, file_path, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user_id, vault.encrypt(title.strip()), vault.encrypt(content), tags, file_path, now, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return vault.open_fields(dict(row), ("title", "content"))


def delete_note(user_id: int, note_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)).fetchone()
    if row:
        conn.execute("DELETE FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id))
        conn.commit()
    conn.close()
    return vault.open_fields(dict(row), ("title", "content")) if row else None


def search_notes(user_id: int, query: str, limit: int = 5) -> list[dict]:
    # Content is sealed at rest, so search happens after decryption.
    needle = (query or "").strip().lower()
    rows = list_notes(user_id)
    if not needle:
        return rows[:limit]
    matches = [
        row for row in rows
        if needle in str(row.get("title") or "").lower()
        or needle in str(row.get("content") or "").lower()
        or needle in str(row.get("tags") or "").lower()
    ]
    return matches[:limit]


# ---------------------------------------------------------------------------
# Long-term memory
# ---------------------------------------------------------------------------

def list_memories(user_id: int, limit: int = 50) -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM memories WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
        (user_id, max(1, int(limit))),
    ).fetchall()
    conn.close()
    return [vault.open_fields(dict(r), ("content",)) for r in rows]


def add_memory(user_id: int, content: str, tags: str = "", scope: str = "general",
               source: str = "manual", embedding: str = "") -> dict:
    content = (content or "").strip()
    if not content:
        raise ValueError("Memory content is empty")
    scope = (scope or "general").strip().lower()[:24] or "general"
    conn = get_db()
    now = utcnow()
    # Avoid storing the same fact twice. Comparison is done after decryption.
    existing = None
    for row in conn.execute("SELECT * FROM memories WHERE user_id = ?", (user_id,)).fetchall():
        if str(vault.decrypt(row["content"])).strip().lower() == content.lower():
            existing = row
            break
    if existing:
        conn.execute(
            "UPDATE memories SET updated_at = ?, scope = ?, tags = ? WHERE id = ?",
            (now, scope, tags or existing["tags"], existing["id"]),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (existing["id"],)).fetchone()
        conn.close()
        return vault.open_fields(dict(row), ("content",))
    cur = conn.execute(
        """INSERT INTO memories (user_id, content, tags, scope, source, weight, embedding, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 1.0, ?, ?, ?)""",
        (user_id, vault.encrypt(content), tags, scope, source, embedding, now, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return vault.open_fields(dict(row), ("content",))


def search_memories(user_id: int, query: str = "", limit: int = 20, scope: str = "") -> list[dict]:
    """Rank memories with a local lexical score plus optional embeddings.

    Content is encrypted at rest, so this reads and decrypts the user's own
    rows, then ranks them. It never sends a memory to a remote service.
    """
    query = (query or "").strip()
    rows = [vault.open_fields(dict(r), ("content",)) for r in _raw_memories(user_id)]
    if scope:
        rows = [row for row in rows if str(row.get("scope") or "general") == scope]
    if not query:
        return sorted(rows, key=lambda r: str(r.get("updated_at") or ""), reverse=True)[:limit]
    terms = [term for term in re.split(r"[^a-z0-9]+", query.lower()) if len(term) > 1]
    q_emb = _embedding_vector(query)
    ranked = []
    for row in rows:
        text = str(row.get("content") or "").lower()
        score = 0.0
        for term in terms:
            if term in text:
                score += 2.0 + min(1.0, text.count(term) * 0.25)
        if query.lower() in text:
            score += 3.0
        if str(row.get("tags") or "").lower() and any(t in str(row.get("tags")).lower() for t in terms):
            score += 1.0
        if q_emb and row.get("embedding"):
            score += 4.0 * _cosine(q_emb, _parse_embedding(row.get("embedding")))
        score *= float(row.get("weight") or 1.0)
        if score > 0:
            ranked.append((score, row))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked:
        return []
    conn = get_db()
    for score, row in ranked[:limit]:
        conn.execute("UPDATE memories SET last_used_at = ? WHERE id = ? AND user_id = ?",
                     (utcnow(), row["id"], user_id))
    conn.commit()
    conn.close()
    return [row for _score, row in ranked[:limit]]


def _raw_memories(user_id: int, limit: int = 500) -> list:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM memories WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
        (user_id, max(1, int(limit))),
    ).fetchall()
    conn.close()
    return rows


def update_memory(user_id: int, memory_id: int, content: Optional[str] = None,
                  tags: Optional[str] = None, scope: Optional[str] = None,
                  weight: Optional[float] = None) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM memories WHERE id = ? AND user_id = ?", (memory_id, user_id)).fetchone()
    if not row:
        conn.close()
        return None
    fields, values = [], []
    if content is not None and content.strip():
        fields.append("content = ?")
        values.append(vault.encrypt(content.strip()))
        fields.append("embedding = ''")
    if tags is not None:
        fields.append("tags = ?")
        values.append(tags)
    if scope is not None:
        fields.append("scope = ?")
        values.append((scope or "general").strip().lower()[:24])
    if weight is not None:
        fields.append("weight = ?")
        values.append(max(0.1, min(5.0, float(weight))))
    if not fields:
        conn.close()
        return vault.open_fields(dict(row), ("content",))
    fields.append("updated_at = ?")
    values.append(utcnow())
    values.extend([memory_id, user_id])
    conn.execute(f"UPDATE memories SET {', '.join(fields)} WHERE id = ? AND user_id = ?", values)
    conn.commit()
    updated = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
    conn.close()
    return vault.open_fields(dict(updated), ("content",))


def merge_memories(user_id: int, memory_ids: list[int], content: str = "") -> Optional[dict]:
    rows = []
    conn = get_db()
    for memory_id in memory_ids:
        row = conn.execute("SELECT * FROM memories WHERE id = ? AND user_id = ?", (memory_id, user_id)).fetchone()
        if row:
            rows.append(row)
    if not rows:
        conn.close()
        return None
    merged = content.strip() or " ".join(
        str(vault.decrypt(row["content"])).strip().rstrip(".") + "." for row in rows
    )
    tags = ",".join(sorted({tag.strip() for row in rows for tag in str(row["tags"] or "").split(",") if tag.strip()}))
    scope = str(rows[0]["scope"] or "general")
    now = utcnow()
    conn.execute("DELETE FROM memories WHERE user_id = ? AND id IN (%s)" % ",".join("?" * len(rows)),
                 [user_id, *[row["id"] for row in rows]])
    cur = conn.execute(
        """INSERT INTO memories (user_id, content, tags, scope, source, weight, embedding, created_at, updated_at)
           VALUES (?, ?, ?, ?, 'merged', 1.0, '', ?, ?)""",
        (user_id, vault.encrypt(merged), tags, scope, now, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return vault.open_fields(dict(row), ("content",))


def set_memory_embedding(memory_id: int, embedding: str) -> None:
    conn = get_db()
    conn.execute("UPDATE memories SET embedding = ? WHERE id = ?", (embedding, memory_id))
    conn.commit()
    conn.close()


def memory_scopes(user_id: int) -> list[dict]:
    counts: dict[str, int] = {}
    for row in _raw_memories(user_id, 1000):
        scope = str(row["scope"] or "general")
        counts[scope] = counts.get(scope, 0) + 1
    return [{"scope": scope, "count": count} for scope, count in sorted(counts.items())]


def delete_memory(user_id: int, memory_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM memories WHERE id = ? AND user_id = ?", (memory_id, user_id)).fetchone()
    if row:
        conn.execute("DELETE FROM memories WHERE id = ? AND user_id = ?", (memory_id, user_id))
        conn.commit()
    conn.close()
    return vault.open_fields(dict(row), ("content",)) if row else None


def clear_memories(user_id: int) -> int:
    conn = get_db()
    cur = conn.execute("DELETE FROM memories WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()
    return cur.rowcount


def _parse_embedding(value: str) -> list[float]:
    try:
        data = json.loads(value or "[]")
        return [float(x) for x in data] if isinstance(data, list) else []
    except (json.JSONDecodeError, TypeError, ValueError):
        return []


def _embedding_vector(text: str) -> list[float]:
    """Cheap deterministic character-trigram vector used when no model runs."""
    vector = [0.0] * 96
    for term in re.split(r"[^a-z0-9]+", (text or "").lower()):
        if not term:
            continue
        padded = f"  {term} "
        for i in range(len(padded) - 2):
            gram = padded[i:i + 3]
            index = sum(ord(ch) * (j + 1) for j, ch in enumerate(gram)) % len(vector)
            vector[index] += 1.0
    norm = sum(v * v for v in vector) ** 0.5
    return [v / norm for v in vector] if norm else vector


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


# ---------------------------------------------------------------------------
# Pending conversational slots ("send an email" -> who? -> what?)
# ---------------------------------------------------------------------------

def get_pending_action(user_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM pending_actions WHERE user_id = ?", (user_id,)).fetchone()
    conn.close()
    if not row:
        return None
    try:
        payload = json.loads(row["payload"])
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(payload, dict):
        payload["_updated_at"] = row["updated_at"]
        return payload
    return None


def set_pending_action(user_id: int, payload: dict) -> None:
    conn = get_db()
    conn.execute(
        """INSERT INTO pending_actions (user_id, payload, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at""",
        (user_id, json.dumps(payload), utcnow()),
    )
    conn.commit()
    conn.close()


def clear_pending_action(user_id: int) -> None:
    conn = get_db()
    conn.execute("DELETE FROM pending_actions WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Spoken confirmation gate ("say confirm before I send")
# ---------------------------------------------------------------------------

def get_confirmation(user_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM confirmations WHERE user_id = ?", (user_id,)).fetchone()
    conn.close()
    if not row:
        return None
    try:
        payload = json.loads(row["payload"])
    except (json.JSONDecodeError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def set_confirmation(user_id: int, payload: dict) -> None:
    conn = get_db()
    conn.execute(
        """INSERT INTO confirmations (user_id, payload, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at""",
        (user_id, json.dumps(payload), utcnow()),
    )
    conn.commit()
    conn.close()


def clear_confirmation(user_id: int) -> None:
    conn = get_db()
    conn.execute("DELETE FROM confirmations WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Reminder delivery
# ---------------------------------------------------------------------------

def due_reminders(now_iso: Optional[str] = None) -> list[dict]:
    """Pending tasks and events whose time has arrived and that have not fired."""
    now = _parse_iso(now_iso) if now_iso else datetime.now().astimezone()
    conn = get_db()
    tasks = conn.execute(
        """SELECT id, user_id, title, due_at, priority, 'task' AS kind
           FROM tasks WHERE status = 'pending' AND due_at IS NOT NULL AND notified_at IS NULL"""
    ).fetchall()
    events = conn.execute(
        """SELECT id, user_id, title, starts_at AS due_at, '' AS priority, 'event' AS kind
           FROM events WHERE starts_at IS NOT NULL AND notified_at IS NULL"""
    ).fetchall()
    conn.close()
    due = []
    for row in tasks + events:
        when = _parse_iso(row["due_at"])
        if when and when <= now:
            due.append(dict(row))
    return due


def mark_reminder_notified(kind: str, item_id: int) -> None:
    table = "events" if kind == "event" else "tasks"
    conn = get_db()
    conn.execute(f"UPDATE {table} SET notified_at = ? WHERE id = ?", (utcnow(), item_id))
    conn.commit()
    conn.close()


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone()


# ---------------------------------------------------------------------------
# Calendar events
# ---------------------------------------------------------------------------

def list_events(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM events WHERE user_id = ? ORDER BY starts_at", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_event(user_id: int, title: str, starts_at: str, ends_at: Optional[str] = None,
              location: str = "", notes: str = "", ics_path: str = "") -> dict:
    conn = get_db()
    cur = conn.execute(
        """INSERT INTO events (user_id, title, starts_at, ends_at, location, notes, ics_path, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, title.strip(), starts_at, ends_at, location, notes, ics_path, utcnow()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM events WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return dict(row)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

def add_audit(user_id: int, transcript: str = "", intent: str = "", tool: str = "",
              tool_input: Any = None, tool_result: Any = None, status: str = "success",
              source: str = "voice", model: str = "") -> int:
    conn = get_db()
    cur = conn.execute(
        """INSERT INTO audit_logs (user_id, source, transcript, intent, tool, tool_input, tool_result, status, model, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            user_id, source, vault.encrypt(transcript), intent, tool,
            vault.encrypt(json.dumps(tool_input or {}, default=str)),
            vault.encrypt(json.dumps(tool_result or {}, default=str)),
            status, model, utcnow(),
        ),
    )
    conn.commit()
    conn.close()
    return cur.lastrowid


def list_audit(user_id: int, limit: int = 50) -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM audit_logs WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
    ).fetchall()
    conn.close()
    result = []
    for row in rows:
        item = dict(row)
        item["transcript"] = vault.decrypt(item.get("transcript"))
        for key in ("tool_input", "tool_result"):
            item[key] = vault.decrypt(item.get(key))
            try:
                item[key] = json.loads(item[key] or "{}")
            except json.JSONDecodeError:
                pass
        result.append(item)
    return result


def dashboard(user_id: int) -> dict:
    conn = get_db()
    expenses_total = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS count FROM expenses WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    tasks_pending = conn.execute(
        "SELECT COUNT(*) AS count FROM tasks WHERE user_id = ? AND status = 'pending'", (user_id,)
    ).fetchone()["count"]
    tickets_open = conn.execute(
        "SELECT COUNT(*) AS count FROM tickets WHERE user_id = ? AND status != 'resolved'", (user_id,)
    ).fetchone()["count"]
    emails_sent = conn.execute(
        "SELECT COUNT(*) AS count FROM emails WHERE user_id = ? AND status = 'sent'", (user_id,)
    ).fetchone()["count"]
    notes_count = conn.execute(
        "SELECT COUNT(*) AS count FROM notes WHERE user_id = ?", (user_id,)
    ).fetchone()["count"]
    memories_count = conn.execute(
        "SELECT COUNT(*) AS count FROM memories WHERE user_id = ?", (user_id,)
    ).fetchone()["count"]
    conn.close()
    return {
        "expenses_total": round(expenses_total["total"], 2),
        "expenses_count": expenses_total["count"],
        "tasks_pending": tasks_pending,
        "tickets_open": tickets_open,
        "emails_sent": emails_sent,
        "notes_count": notes_count,
        "memories_count": memories_count,
    }


# ---------------------------------------------------------------------------
# Routines, approvals and undo
# ---------------------------------------------------------------------------

def list_routines(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM routines WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()
    conn.close()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["steps"] = json.loads(vault.decrypt(item.get("steps")) or "[]")
        except (json.JSONDecodeError, TypeError):
            item["steps"] = []
        item["enabled"] = bool(item.get("enabled"))
        item["require_approval"] = bool(item.get("require_approval"))
        result.append(item)
    return result


def get_routine(user_id: int, routine_id: int) -> Optional[dict]:
    return next((item for item in list_routines(user_id) if item["id"] == routine_id), None)


def add_routine(user_id: int, name: str, steps: list, schedule: str = "",
                enabled: bool = True, require_approval: bool = True,
                next_run: Optional[str] = None) -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("Routine needs a name")
    if not steps:
        raise ValueError("Routine needs at least one step")
    conn = get_db()
    now = utcnow()
    cur = conn.execute(
        """INSERT INTO routines (user_id, name, schedule, steps, enabled, require_approval,
                                 next_run, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, name, schedule or "", vault.encrypt(json.dumps(steps, default=str)),
         int(bool(enabled)), int(bool(require_approval)), next_run, now, now),
    )
    conn.commit()
    conn.close()
    return get_routine(user_id, cur.lastrowid)


def update_routine(user_id: int, routine_id: int, **changes) -> Optional[dict]:
    allowed = {"name", "schedule", "steps", "enabled", "require_approval", "next_run", "last_run"}
    fields, values = [], []
    for key, value in changes.items():
        if key not in allowed or value is None:
            continue
        if key == "steps":
            value = vault.encrypt(json.dumps(value, default=str))
        if key in {"enabled", "require_approval"}:
            value = int(bool(value))
        fields.append(f"{key} = ?")
        values.append(value)
    if not fields:
        return get_routine(user_id, routine_id)
    fields.append("updated_at = ?")
    values.append(utcnow())
    values.extend([routine_id, user_id])
    conn = get_db()
    conn.execute(f"UPDATE routines SET {', '.join(fields)} WHERE id = ? AND user_id = ?", values)
    conn.commit()
    conn.close()
    return get_routine(user_id, routine_id)


def delete_routine(user_id: int, routine_id: int) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM routines WHERE id = ? AND user_id = ?", (routine_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


def add_routine_run(user_id: int, routine_id: Optional[int], status: str, mode: str,
                    output: list) -> dict:
    conn = get_db()
    cur = conn.execute(
        """INSERT INTO routine_runs (user_id, routine_id, status, mode, output, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (user_id, routine_id, status, mode, vault.encrypt(json.dumps(output, default=str)), utcnow()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM routine_runs WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    item = dict(row)
    item["output"] = json.loads(vault.decrypt(item.get("output")) or "[]")
    return item


def list_routine_runs(user_id: int, limit: int = 20) -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM routine_runs WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
    ).fetchall()
    conn.close()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["output"] = json.loads(vault.decrypt(item.get("output")) or "[]")
        except (json.JSONDecodeError, TypeError):
            item["output"] = []
        result.append(item)
    return result


def add_approval(user_id: int, kind: str, payload: dict, routine_id: Optional[int] = None) -> dict:
    conn = get_db()
    cur = conn.execute(
        """INSERT INTO approvals (user_id, kind, routine_id, payload, status, created_at)
           VALUES (?, ?, ?, ?, 'pending', ?)""",
        (user_id, kind, routine_id, vault.encrypt(json.dumps(payload, default=str)), utcnow()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return _approval_row(row)


def _approval_row(row) -> dict:
    item = dict(row)
    try:
        item["payload"] = json.loads(vault.decrypt(item.get("payload")) or "{}")
    except (json.JSONDecodeError, TypeError):
        item["payload"] = {}
    return item


def list_approvals(user_id: int, status: str = "pending") -> list[dict]:
    conn = get_db()
    if status:
        rows = conn.execute(
            "SELECT * FROM approvals WHERE user_id = ? AND status = ? ORDER BY id DESC",
            (user_id, status),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM approvals WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()
    conn.close()
    return [_approval_row(row) for row in rows]


def get_approval(user_id: int, approval_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM approvals WHERE id = ? AND user_id = ?", (approval_id, user_id)).fetchone()
    conn.close()
    return _approval_row(row) if row else None


def decide_approval(user_id: int, approval_id: int, status: str) -> Optional[dict]:
    conn = get_db()
    conn.execute(
        "UPDATE approvals SET status = ?, decided_at = ? WHERE id = ? AND user_id = ?",
        (status, utcnow(), approval_id, user_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM approvals WHERE id = ? AND user_id = ?", (approval_id, user_id)).fetchone()
    conn.close()
    return _approval_row(row) if row else None


def add_undo(user_id: int, tool: str, args: dict, undo: dict) -> dict:
    conn = get_db()
    cur = conn.execute(
        """INSERT INTO undo_log (user_id, tool, args, undo, status, created_at)
           VALUES (?, ?, ?, ?, 'available', ?)""",
        (user_id, tool, vault.encrypt(json.dumps(args or {}, default=str)),
         vault.encrypt(json.dumps(undo or {}, default=str)), utcnow()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM undo_log WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return _undo_row(row)


def _undo_row(row) -> dict:
    item = dict(row)
    for key in ("args", "undo"):
        try:
            item[key] = json.loads(vault.decrypt(item.get(key)) or "{}")
        except (json.JSONDecodeError, TypeError):
            item[key] = {}
    return item


def last_undo(user_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM undo_log WHERE user_id = ? AND status = 'available' ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    conn.close()
    return _undo_row(row) if row else None


def get_undo(user_id: int, undo_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM undo_log WHERE id = ? AND user_id = ?", (undo_id, user_id)).fetchone()
    conn.close()
    return _undo_row(row) if row else None


def list_undo(user_id: int, limit: int = 20) -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM undo_log WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
    ).fetchall()
    conn.close()
    return [_undo_row(row) for row in rows]


def mark_undone(user_id: int, undo_id: int) -> None:
    conn = get_db()
    conn.execute(
        "UPDATE undo_log SET status = 'undone', undone_at = ? WHERE id = ? AND user_id = ?",
        (utcnow(), undo_id, user_id),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Companion pairing + integration usage
# ---------------------------------------------------------------------------

def create_companion_code(user_id: int, platform: str = "telegram", ttl_minutes: int = 30) -> dict:
    code = f"{secrets.randbelow(900000) + 100000}"
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(minutes=ttl_minutes)).isoformat(timespec="seconds")
    conn = get_db()
    conn.execute("DELETE FROM companion_codes WHERE user_id = ? AND platform = ?", (user_id, platform))
    conn.execute(
        "INSERT INTO companion_codes (code, user_id, platform, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (code, user_id, platform, now.isoformat(timespec="seconds"), expires),
    )
    conn.commit()
    conn.close()
    return {"code": code, "expires_at": expires, "platform": platform}


def consume_companion_code(code: str, platform: str = "telegram") -> Optional[int]:
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM companion_codes WHERE code = ? AND platform = ?", (code.strip(), platform)
    ).fetchone()
    if not row:
        conn.close()
        return None
    try:
        expires = datetime.fromisoformat(row["expires_at"])
    except ValueError:
        expires = None
    if expires and expires < datetime.now(timezone.utc):
        conn.execute("DELETE FROM companion_codes WHERE code = ?", (code.strip(),))
        conn.commit()
        conn.close()
        return None
    conn.execute("DELETE FROM companion_codes WHERE code = ?", (code.strip(),))
    conn.commit()
    conn.close()
    return int(row["user_id"])


def link_companion(user_id: int, chat_id: str, platform: str = "telegram") -> dict:
    conn = get_db()
    now = utcnow()
    conn.execute(
        """INSERT INTO companion_links (platform, chat_id, user_id, created_at, last_seen)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(platform, chat_id) DO UPDATE SET user_id = excluded.user_id, last_seen = excluded.last_seen""",
        (platform, str(chat_id), user_id, now, now),
    )
    conn.commit()
    conn.close()
    return {"platform": platform, "chat_id": str(chat_id), "user_id": user_id}


def unlink_companion(user_id: int, platform: str = "telegram") -> int:
    conn = get_db()
    cur = conn.execute("DELETE FROM companion_links WHERE user_id = ? AND platform = ?", (user_id, platform))
    conn.commit()
    conn.close()
    return cur.rowcount


def list_companion_links(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM companion_links WHERE user_id = ?", (user_id,)).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def user_for_chat(platform: str, chat_id: str) -> Optional[int]:
    conn = get_db()
    row = conn.execute(
        "SELECT user_id FROM companion_links WHERE platform = ? AND chat_id = ?", (platform, str(chat_id))
    ).fetchone()
    if row:
        conn.execute(
            "UPDATE companion_links SET last_seen = ? WHERE platform = ? AND chat_id = ?",
            (utcnow(), platform, str(chat_id)),
        )
        conn.commit()
    conn.close()
    return int(row["user_id"]) if row else None


def get_user_by_id(user_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    return _public_user(row) if row else None


def add_integration_usage(user_id: int, service: str, action: str, status: str = "success") -> None:
    conn = get_db()
    conn.execute(
        "INSERT INTO integration_usage (user_id, service, action, status, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, service, action, status, utcnow()),
    )
    conn.commit()
    conn.close()


def list_integration_usage(user_id: int, limit: int = 50) -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM integration_usage WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Reminder upgrades
# ---------------------------------------------------------------------------

def snooze_task(user_id: int, task_id: int, until: str) -> dict:
    conn = get_db()
    conn.execute(
        """UPDATE tasks SET due_at = ?, snoozed_until = ?, notified_at = NULL, status = 'pending'
           WHERE id = ? AND user_id = ?""",
        (until, until, task_id, user_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id)).fetchone()
    conn.close()
    if not row:
        raise ValueError("Task not found")
    return dict(row)


def set_task_repeat(user_id: int, task_id: int, repeat_rule: str) -> dict:
    conn = get_db()
    conn.execute(
        "UPDATE tasks SET repeat_rule = ? WHERE id = ? AND user_id = ?",
        (repeat_rule or "", task_id, user_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id)).fetchone()
    conn.close()
    if not row:
        raise ValueError("Task not found")
    return dict(row)


def complete_task(user_id: int, task_id: int) -> dict:
    conn = get_db()
    conn.execute(
        "UPDATE tasks SET status = 'completed', completed_at = ? WHERE id = ? AND user_id = ?",
        (utcnow(), task_id, user_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id)).fetchone()
    conn.close()
    if not row:
        raise ValueError("Task not found")
    return dict(row)


def delete_email_record(user_id: int, email_id: int) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM emails WHERE id = ? AND user_id = ?", (email_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


def delete_memory_record(user_id: int, memory_id: int) -> bool:
    return db_delete_memory(user_id, memory_id)


def db_delete_memory(user_id: int, memory_id: int) -> bool:
    return bool(delete_memory(user_id, memory_id))


def user_for_setting(key: str, value: str) -> Optional[int]:
    """Resolve a user from a non-secret setting value (bridge token, etc.)."""
    if not value:
        return None
    conn = get_db()
    row = conn.execute(
        "SELECT user_id FROM settings WHERE key = ? AND value = ? LIMIT 1", (key, value)
    ).fetchone()
    conn.close()
    return int(row["user_id"]) if row else None


def delete_event(user_id: int, event_id: int) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM events WHERE id = ? AND user_id = ?", (event_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Routine scheduling helpers (used by the background routine thread)
# ---------------------------------------------------------------------------

def _routine_row(row) -> dict:
    item = dict(row)
    try:
        item["steps"] = json.loads(vault.decrypt(item.get("steps")) or "[]")
    except (json.JSONDecodeError, TypeError):
        item["steps"] = []
    item["enabled"] = bool(item.get("enabled"))
    item["require_approval"] = bool(item.get("require_approval"))
    return item


def due_routines(now_iso: str) -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM routines WHERE enabled = 1 AND next_run IS NOT NULL AND next_run <= ? ORDER BY next_run",
        (now_iso,),
    ).fetchall()
    conn.close()
    return [_routine_row(row) for row in rows]


def unscheduled_routines() -> list[dict]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM routines WHERE enabled = 1 AND schedule != '' AND (next_run IS NULL OR next_run = '')"
    ).fetchall()
    conn.close()
    return [_routine_row(row) for row in rows]


def all_routines() -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM routines ORDER BY id").fetchall()
    conn.close()
    return [_routine_row(row) for row in rows]


def all_user_ids() -> list[int]:
    conn = get_db()
    rows = conn.execute("SELECT id FROM users ORDER BY id").fetchall()
    conn.close()
    return [int(row["id"]) for row in rows]
