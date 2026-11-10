"""Secret storage for Gravity AI.

On macOS API keys and SMTP passwords are stored in the user's login Keychain,
never in SQLite. A local encrypted fallback keeps the web-only build working on
other platforms (or when Keychain is unavailable).
"""

from __future__ import annotations

import json
import os
import secrets as pysecrets
import subprocess
import sys
import threading

from backend.db import DATA_DIR

SERVICE = os.environ.get("GRAVITY_KEYCHAIN_SERVICE", "ai.gravity.os")
FALLBACK_PATH = os.path.join(DATA_DIR, "secrets.enc")
KEY_PATH = os.path.join(DATA_DIR, ".secret.key")
INSTALL_ID_PATH = os.path.join(DATA_DIR, ".install_id")
_INSTALL_ID = ""
_KEY_LOCK = threading.Lock()
_FALLBACK_LOCK = threading.RLock()


def _install_id() -> str:
    """A stable random ID for this data directory.

    The web build and the native app use different data directories. Keying
    Keychain entries by user id alone would let two installations on the same
    Mac read each other's keys, so every account name includes this ID.
    """
    global _INSTALL_ID
    if _INSTALL_ID:
        return _INSTALL_ID
    try:
        with open(INSTALL_ID_PATH, "r", encoding="utf-8") as fh:
            value = fh.read().strip()
        if value:
            _INSTALL_ID = value
            return value
    except OSError:
        pass
    os.makedirs(DATA_DIR, exist_ok=True)
    value = pysecrets.token_hex(8)
    tmp = f"{INSTALL_ID_PATH}.{os.getpid()}.{pysecrets.token_hex(4)}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(value)
    os.chmod(tmp, 0o600)
    try:
        os.link(tmp, INSTALL_ID_PATH)  # atomic create; no partial reads
    except FileExistsError:
        pass
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    try:
        with open(INSTALL_ID_PATH, "r", encoding="utf-8") as fh:
            final = fh.read().strip()
        if final:
            value = final
    except OSError:
        pass
    _INSTALL_ID = value
    return value


def _account(user_id: int, key: str) -> str:
    return f"install:{_install_id()}:user:{user_id}:{key}"


def _legacy_account(user_id: int, key: str) -> str:
    """Account name used before secrets were namespaced per installation."""
    return f"user:{user_id}:{key}"


def _keychain_available() -> bool:
    return sys.platform == "darwin" and os.path.exists("/usr/bin/security")


def _keychain_set_account(account: str, value: str) -> bool:
    try:
        proc = subprocess.run(
            ["/usr/bin/security", "add-generic-password", "-U", "-a", account,
             "-s", SERVICE, "-w", value],
            capture_output=True, text=True, timeout=10,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _keychain_get_account(account: str) -> str | None:
    try:
        proc = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-w", "-a", account,
             "-s", SERVICE],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return None


def _keychain_delete_account(account: str) -> None:
    try:
        subprocess.run(
            ["/usr/bin/security", "delete-generic-password", "-a", account, "-s", SERVICE],
            capture_output=True, text=True, timeout=10,
        )
    except Exception:
        pass


def _keychain_set(user_id: int, key: str, value: str) -> bool:
    return _keychain_set_account(_account(user_id, key), value)


def _keychain_get(user_id: int, key: str) -> str | None:
    return _keychain_get_account(_account(user_id, key))


def _keychain_delete(user_id: int, key: str) -> None:
    _keychain_delete_account(_account(user_id, key))


# ---------------------------------------------------------------------------
# Encrypted local fallback
# ---------------------------------------------------------------------------

def _valid_key_bytes() -> bytes:
    try:
        with open(KEY_PATH, "rb") as fh:
            key = fh.read()
        if len(key) == 32:
            return key
    except OSError:
        pass
    return b""


def _key_bytes() -> bytes:
    """Return this installation's 32-byte encryption key.

    The file is created with an atomic hard link so concurrent first requests
    can never read a half-written key. A pre-existing truncated file is
    repaired with an atomic replace.
    """
    key = _valid_key_bytes()
    if key:
        return key
    os.makedirs(DATA_DIR, exist_ok=True)
    with _KEY_LOCK:
        key = _valid_key_bytes()
        if key:
            return key
        for _ in range(2):
            tmp = f"{KEY_PATH}.{os.getpid()}.{pysecrets.token_hex(4)}.tmp"
            with open(tmp, "wb") as fh:
                fh.write(pysecrets.token_bytes(32))
            os.chmod(tmp, 0o600)
            try:
                os.link(tmp, KEY_PATH)  # first writer wins; never partial
            except FileExistsError:
                pass
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            key = _valid_key_bytes()
            if key:
                return key
            # A corrupt key file existed. Replace it atomically.
            tmp = f"{KEY_PATH}.{os.getpid()}.{pysecrets.token_hex(4)}.tmp"
            with open(tmp, "wb") as fh:
                fh.write(pysecrets.token_bytes(32))
            os.chmod(tmp, 0o600)
            os.replace(tmp, KEY_PATH)
            key = _valid_key_bytes()
            if key:
                return key
    raise RuntimeError("Could not create the local encryption key")


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    import base64
    return Fernet(base64.urlsafe_b64encode(_key_bytes()))


def _read_fallback() -> dict:
    f = _fernet()
    if not f or not os.path.exists(FALLBACK_PATH):
        return {}
    try:
        with open(FALLBACK_PATH, "rb") as fh:
            raw = fh.read()
        return json.loads(f.decrypt(raw).decode("utf-8"))
    except Exception:
        return {}


def _write_fallback(data: dict) -> bool:
    f = _fernet()
    if not f:
        return False
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = f"{FALLBACK_PATH}.{os.getpid()}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(f.encrypt(json.dumps(data).encode("utf-8")))
    os.chmod(tmp, 0o600)
    os.replace(tmp, FALLBACK_PATH)
    return True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def set_secret(user_id: int, key: str, value: str) -> bool:
    value = (value or "").strip()
    if not value:
        delete_secret(user_id, key)
        return True
    if _keychain_available() and _keychain_set(user_id, key, value):
        return True
    with _FALLBACK_LOCK:
        data = _read_fallback()
        data[_account(user_id, key)] = value
        return _write_fallback(data)


def get_secret(user_id: int, key: str) -> str:
    account = _account(user_id, key)
    if _keychain_available():
        value = _keychain_get_account(account)
        if value:
            return value
        # One-time migration from the old globally shared account name. The
        # first installation to read it claims it, then the shared copy is
        # removed so another data directory cannot inherit the same secret.
        legacy = _keychain_get_account(_legacy_account(user_id, key))
        if legacy:
            if _keychain_set_account(account, legacy):
                _keychain_delete_account(_legacy_account(user_id, key))
            return legacy
    with _FALLBACK_LOCK:
        data = _read_fallback()
        if account in data:
            return data[account]
        legacy_value = data.get(_legacy_account(user_id, key), "")
        if legacy_value:
            data[account] = legacy_value
            data.pop(_legacy_account(user_id, key), None)
            _write_fallback(data)
        return legacy_value


def delete_secret(user_id: int, key: str) -> None:
    if _keychain_available():
        _keychain_delete(user_id, key)
        _keychain_delete_account(_legacy_account(user_id, key))
    with _FALLBACK_LOCK:
        data = _read_fallback()
        changed = False
        for name in (_account(user_id, key), _legacy_account(user_id, key)):
            if name in data:
                data.pop(name)
                changed = True
        if changed:
            _write_fallback(data)


ENV_NAMES = {
    "openai_api_key": "OPENAI_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "openrouter_api_key": "OPENROUTER_API_KEY",
    "elevenlabs_api_key": "ELEVENLABS_API_KEY",
    "smtp_password": "SMTP_PASSWORD",
    "google_client_secret": "GOOGLE_CLIENT_SECRET",
    "slack_bot_token": "SLACK_BOT_TOKEN",
    "slack_webhook_url": "SLACK_WEBHOOK_URL",
    "discord_webhook_url": "DISCORD_WEBHOOK_URL",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
    "notion_token": "NOTION_TOKEN",
    "github_token": "GITHUB_TOKEN",
    "jira_token": "JIRA_TOKEN",
    "linear_token": "LINEAR_TOKEN",
    "spotify_client_id": "SPOTIFY_CLIENT_ID",
    "spotify_client_secret": "SPOTIFY_CLIENT_SECRET",
    "spotify_refresh_token": "SPOTIFY_REFRESH_TOKEN",
    "spotify_access_token": "SPOTIFY_ACCESS_TOKEN",
    "companion_telegram_token": "GRAVITY_COMPANION_TELEGRAM_TOKEN",
}


def has_secret(user_id: int, key: str) -> bool:
    env_name = ENV_NAMES.get(key)
    if env_name and os.environ.get(env_name):
        return True
    return bool(get_secret(user_id, key))


def get_key(user_id: int, key: str) -> str:
    env_name = ENV_NAMES.get(key)
    if env_name and os.environ.get(env_name):
        return os.environ[env_name]
    return get_secret(user_id, key)


# Secrets the user can type in Settings. OAuth tokens are written by Gravity
# itself and deliberately excluded from the settings payload.
SECRET_KEYS = (
    "openai_api_key",
    "anthropic_api_key",
    "gemini_api_key",
    "openrouter_api_key",
    "elevenlabs_api_key",
    "smtp_password",
    "google_client_secret",
    # Third-party integrations. Stored in the same encrypted store and never
    # returned to the browser.
    "slack_bot_token",
    "slack_webhook_url",
    "discord_webhook_url",
    "telegram_bot_token",
    "notion_token",
    "github_token",
    "jira_token",
    "linear_token",
    "spotify_client_id",
    "spotify_client_secret",
    "spotify_refresh_token",
    "spotify_access_token",
    "companion_telegram_token",
)

# Encrypted OAuth credentials. Never returned to the browser.
OAUTH_SECRET_KEYS = (
    "google_workspace_token",
    "google_cloud_token",
    "chatgpt_oauth",
    "chatgpt_host_id",
)


def all_secret_keys() -> tuple[str, ...]:
    return SECRET_KEYS + OAUTH_SECRET_KEYS


def masked(has: bool) -> str:
    return "••••••••••••" if has else ""
