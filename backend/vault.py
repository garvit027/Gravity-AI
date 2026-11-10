"""Encryption at rest for sensitive Gravity fields.

SQLite is a plain file, so "encrypted database" has to mean something concrete:
every sensitive text field (mail bodies, notes, memories, transcripts, routine
steps) is sealed with AES-256-GCM before it is written and opened again when it
is read. The key lives outside the database in a 0600 file under the Gravity
data directory, or in ``GRAVITY_DB_KEY`` when an operator supplies one.

Values written by older builds are plain text. ``decrypt`` returns those
unchanged, so existing databases keep working and migrate lazily on the next
write. Nothing here claims to be SQLCipher: metadata such as row counts and
timestamps remains visible, while the content a person would care about does
not.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from typing import Iterable, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "enc:v1:"
AAD = b"gravity-ai-field"
KEY_FILE = "vault.key"

_key_dir: Optional[str] = None
_key_cache: Optional[bytes] = None


def configure(directory: str) -> None:
    """Point the vault at the active data directory (tests use a temp one)."""
    global _key_dir, _key_cache
    if directory != _key_dir:
        _key_dir = directory
        _key_cache = None


def _directory() -> str:
    global _key_dir
    if _key_dir:
        return _key_dir
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _key_dir = os.environ.get("GRAVITY_DATA_DIR", os.path.join(base, "data"))
    return _key_dir


def key_path() -> str:
    return os.path.join(_directory(), KEY_FILE)


def _env_key() -> Optional[bytes]:
    raw = os.environ.get("GRAVITY_DB_KEY", "").strip()
    if not raw:
        return None
    # Accept a passphrase or a hex/base64 key. Hashing gives a stable 32 bytes.
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _load_key() -> bytes:
    global _key_cache
    env = _env_key()
    if env:
        return env
    if _key_cache:
        return _key_cache
    directory = _directory()
    os.makedirs(directory, exist_ok=True)
    path = key_path()
    if os.path.exists(path):
        with open(path, "rb") as handle:
            raw = handle.read().strip()
        if raw:
            try:
                key = base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4))
            except Exception:
                key = hashlib.sha256(raw).digest()
            if len(key) == 32:
                _key_cache = key
                return key
    key = secrets.token_bytes(32)
    tmp = path + ".tmp"
    with open(tmp, "wb") as handle:
        handle.write(base64.urlsafe_b64encode(key))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    _key_cache = key
    return key


def is_encrypted(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(value):
    """Seal a string. Empty values and already-sealed values pass through."""
    if value is None or value == "":
        return value
    text = value if isinstance(value, str) else str(value)
    if text.startswith(PREFIX):
        return text
    nonce = os.urandom(12)
    sealed = AESGCM(_load_key()).encrypt(nonce, text.encode("utf-8"), AAD)
    return PREFIX + base64.urlsafe_b64encode(nonce + sealed).decode("ascii")


def decrypt(value):
    """Open a sealed value. Plain legacy values are returned unchanged."""
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    payload = value[len(PREFIX):].encode("ascii")
    try:
        raw = base64.urlsafe_b64decode(payload + b"=" * (-len(payload) % 4))
        nonce, sealed = raw[:12], raw[12:]
        return AESGCM(_load_key()).decrypt(nonce, sealed, AAD).decode("utf-8")
    except Exception:
        return ""


def seal_fields(row: dict, fields: Iterable[str]) -> dict:
    for field in fields:
        if field in row and row[field] not in (None, ""):
            row[field] = encrypt(row[field])
    return row


def open_fields(row: dict, fields: Iterable[str]) -> dict:
    for field in fields:
        if field in row:
            row[field] = decrypt(row[field])
    return row


def status() -> dict:
    path = key_path()
    return {
        "encrypted": True,
        "algorithm": "AES-256-GCM",
        "prefix": PREFIX,
        "key_file": path,
        "key_present": os.path.exists(path) or bool(_env_key()),
        "key_source": "environment" if _env_key() else "local key file",
        "key_permissions": oct(os.stat(path).st_mode & 0o777) if os.path.exists(path) else None,
    }
