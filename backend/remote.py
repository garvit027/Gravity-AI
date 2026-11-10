"""Phone pairing for the Gravity mobile app.

A phone never gets the account password. Instead the Mac shows a short one-time
code, the phone exchanges it for its own device token, and that token can be
revoked from either side. Tokens are stored hashed, so a database copy cannot be
replayed against the server.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from typing import Optional

from backend import db

PAIR_TTL = 300  # seconds a pairing code stays valid
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I confusion


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> str:
    return db.utcnow()


# ---------------------------------------------------------------------------
# Pairing codes
# ---------------------------------------------------------------------------

def create_code(user_id: int) -> dict:
    # Keep codes unique across users: a shared value would let one user's phone
    # resolve to another account.
    code = ""
    for _ in range(20):
        candidate = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if db.user_for_setting("mobile_pair_code", candidate) is None:
            code = candidate
            break
    code = code or "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    db.set_setting(user_id, "mobile_pair_code", code)
    db.set_setting(user_id, "mobile_pair_expires", str(int(time.time()) + PAIR_TTL))
    return {"code": code, "expires_in": PAIR_TTL}


def _peek_code(user_id: int) -> tuple[str, int]:
    settings = db.get_settings(user_id)
    return (str(settings.get("mobile_pair_code") or ""),
            int(float(settings.get("mobile_pair_expires") or 0)))


def _clear_code(user_id: int) -> None:
    db.set_setting(user_id, "mobile_pair_code", "")
    db.set_setting(user_id, "mobile_pair_expires", "0")


def pair(code: str, device_name: str = "Phone", platform: str = "android") -> dict:
    """Exchange a one-time code for a device token."""
    code = (code or "").strip().upper().replace(" ", "")
    if not code:
        return {"ok": False, "status": "invalid_code", "message": "Enter the pairing code shown on your Mac."}
    row = db.user_for_setting("mobile_pair_code", code)
    if not row:
        return {"ok": False, "status": "invalid_code",
                "message": "That pairing code does not match. Generate a fresh code on your Mac."}
    user_id = int(row)
    _, expires = _peek_code(user_id)
    if not expires or time.time() > expires:
        _clear_code(user_id)
        return {"ok": False, "status": "code_expired",
                "message": "That code expired. Generate a new one on your Mac."}
    token = secrets.token_urlsafe(32)
    conn = db.get_db()
    conn.execute(
        """INSERT INTO remote_devices (user_id, name, token_hash, token_preview, platform, created_at, last_seen)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user_id, (device_name or "Phone")[:60], _hash(token), token[:6] + "\u2026", platform, _now(), _now()),
    )
    conn.commit()
    conn.close()
    db.add_audit(user_id, transcript="paired a phone", intent="pair_device", tool="mobile_pair",
                 tool_result={"ok": True, "device": device_name}, source="mobile")
    # A code is single-use.
    _clear_code(user_id)
    user = db.get_user_by_id(user_id) or {}
    return {"ok": True, "token": token, "user": {"name": user.get("name", ""), "email": user.get("email", "")},
            "message": "Paired. This phone now has its own revocable access token."}


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

def user_for_token(token: str) -> Optional[int]:
    token = (token or "").strip()
    if not token:
        return None
    conn = db.get_db()
    row = conn.execute(
        "SELECT id, user_id FROM remote_devices WHERE token_hash = ? AND revoked = 0",
        (_hash(token),),
    ).fetchone()
    if not row:
        conn.close()
        return None
    conn.execute("UPDATE remote_devices SET last_seen = ? WHERE id = ?", (_now(), row["id"]))
    conn.commit()
    conn.close()
    return int(row["user_id"])


def list_devices(user_id: int) -> list[dict]:
    conn = db.get_db()
    rows = conn.execute(
        """SELECT id, name, token_preview, platform, created_at, last_seen, revoked
           FROM remote_devices WHERE user_id = ? ORDER BY id DESC""",
        (user_id,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def revoke(user_id: int, device_id: int) -> bool:
    conn = db.get_db()
    cur = conn.execute(
        "UPDATE remote_devices SET revoked = 1 WHERE id = ? AND user_id = ?",
        (device_id, user_id),
    )
    conn.commit()
    changed = cur.rowcount > 0
    conn.close()
    if changed:
        db.add_audit(user_id, transcript="revoked a paired phone", intent="revoke_device",
                     tool="mobile_revoke", tool_result={"ok": True, "device_id": device_id}, source="mobile")
    return changed


def status(user_id: int) -> dict:
    devices = list_devices(user_id)
    code, expires = _peek_code(user_id)
    remaining = max(0, int(expires - time.time())) if code else 0
    return {
        "devices": devices,
        "active": sum(1 for d in devices if not d.get("revoked")),
        "pair_code": code if remaining else "",
        "pair_expires_in": remaining,
        "paused": paused(user_id),
    }


def paused(user_id: int) -> bool:
    value = str(db.get_settings(user_id).get("mobile_paused") or "off").lower()
    return value in {"on", "1", "true", "yes"}


def set_paused(user_id: int, is_paused: bool) -> dict:
    db.set_setting(user_id, "mobile_paused", "on" if is_paused else "off")
    db.add_audit(user_id, transcript="paused remote control" if is_paused else "resumed remote control",
                 intent="pause_mobile", tool="mobile_pause",
                 tool_result={"ok": True, "paused": is_paused}, source="ui")
    return {"ok": True, "paused": is_paused,
            "message": ("Remote control is paused. Every paired phone is refused until you resume."
                        if is_paused else "Remote control is live again.")}
