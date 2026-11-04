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
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("GRAVITY_DATA_DIR", os.path.join(BASE_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "gravity.db")
SESSION_DAYS = 30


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

CREATE INDEX IF NOT EXISTS idx_expenses_user ON expenses(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_user ON tasks(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_user ON tickets(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_emails_user ON emails(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_notes_user ON notes(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(user_id, id DESC);
"""


def init_db() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = get_db()
    conn.executescript(SCHEMA)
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


def check_user_password(user_id: int, password: str) -> bool:
    conn = get_db()
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        return bool(row and verify_password(password, row["password_hash"]))
    finally:
        conn.close()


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
    "email_from": "",
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_security": "starttls",
    "sheet_webhook": "",
    "confirm_computer_use": "on",
    "google_client_id": "",
    "google_cloud_project": "",
    "google_sheet_id": "",
    "vertex_region": "global",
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
    return [dict(r) for r in rows]


def add_email(user_id: int, to_addr: str, subject: str, body: str, status: str = "draft",
              error: str = "") -> dict:
    conn = get_db()
    now = utcnow()
    cur = conn.execute(
        """INSERT INTO emails (user_id, to_addr, subject, body, status, error, sent_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, to_addr.strip(), subject.strip(), body, status, error,
         now if status == "sent" else None, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM emails WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return dict(row)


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
    return dict(row)


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------

def list_notes(user_id: int) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM notes WHERE user_id = ? ORDER BY updated_at DESC", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_note(user_id: int, title: str, content: str, tags: str = "", file_path: str = "") -> dict:
    conn = get_db()
    now = utcnow()
    cur = conn.execute(
        """INSERT INTO notes (user_id, title, content, tags, file_path, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user_id, title.strip(), content, tags, file_path, now, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return dict(row)


def delete_note(user_id: int, note_id: int) -> Optional[dict]:
    conn = get_db()
    row = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)).fetchone()
    if row:
        conn.execute("DELETE FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id))
        conn.commit()
    conn.close()
    return dict(row) if row else None


def search_notes(user_id: int, query: str, limit: int = 5) -> list[dict]:
    conn = get_db()
    like = f"%{query.strip()}%"
    rows = conn.execute(
        """SELECT * FROM notes WHERE user_id = ? AND (title LIKE ? OR content LIKE ? OR tags LIKE ?)
           ORDER BY updated_at DESC LIMIT ?""",
        (user_id, like, like, like, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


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
            user_id, source, transcript, intent, tool,
            json.dumps(tool_input or {}, default=str),
            json.dumps(tool_result or {}, default=str),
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
        for key in ("tool_input", "tool_result"):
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
    conn.close()
    return {
        "expenses_total": round(expenses_total["total"], 2),
        "expenses_count": expenses_total["count"],
        "tasks_pending": tasks_pending,
        "tickets_open": tickets_open,
        "emails_sent": emails_sent,
        "notes_count": notes_count,
    }
