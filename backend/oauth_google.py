"""Google OAuth 2.0 for Gravity AI.

One OAuth client powers two independent connections:

* ``workspace`` — Gmail, Sheets, Docs, Drive and Calendar scopes.
* ``cloud``     — Google Cloud scopes used to call Gemini and Claude on Vertex AI.

Tokens are stored in the macOS Keychain (or the encrypted local fallback).
Refresh tokens never reach the browser. Pending authorization attempts live in
memory with a short TTL and are single-use.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets as pysecrets
import threading
import time
from typing import Optional
from urllib.parse import urlencode

import httpx

from backend import db
from backend.secrets_store import delete_secret, get_secret, set_secret

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

SCOPES = {
    "workspace": [
        "openid",
        "email",
        "profile",
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/documents",
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/calendar",
    ],
    "cloud": [
        "openid",
        "email",
        "profile",
        "https://www.googleapis.com/auth/cloud-platform",
        "https://www.googleapis.com/auth/generative-language.retriever",
    ],
}

TOKEN_KEYS = {
    "workspace": "google_workspace_token",
    "cloud": "google_cloud_token",
}

LABELS = {
    "workspace": "Google Workspace",
    "cloud": "Google Cloud",
}

_PENDING: dict[str, dict] = {}
_PENDING_LOCK = threading.Lock()
PENDING_TTL = 600


class OAuthError(RuntimeError):
    """A user-readable OAuth failure."""


# ---------------------------------------------------------------------------
# Client configuration
# ---------------------------------------------------------------------------

CLIENT_ID_ENV = (
    "GRAVITY_GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_OAUTH_CLIENT_ID",
)
CLIENT_SECRET_ENV = (
    "GRAVITY_GOOGLE_CLIENT_SECRET",
    "GOOGLE_CLIENT_SECRET",
)
PROJECT_ENV = (
    "GRAVITY_GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_PROJECT",
    "GCLOUD_PROJECT",
)
CREDENTIALS_ENV = (
    "GRAVITY_GOOGLE_CREDENTIALS",
    "GRAVITY_GOOGLE_OAUTH_CLIENT",
    "GOOGLE_OAUTH_CLIENT_JSON",
)


def _env_value(names: tuple[str, ...]) -> str:
    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def _credentials_json() -> dict:
    """Read an installed/web OAuth client JSON from env (inline or a path)."""
    raw = _env_value(CREDENTIALS_ENV)
    if not raw:
        return {}
    text = raw
    if not raw.lstrip().startswith("{"):
        try:
            with open(os.path.expanduser(raw), "r", encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            return {}
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    section = data.get("installed") or data.get("web") or data
    return section if isinstance(section, dict) else {}


def env_file_path() -> str:
    """The canonical credentials file for the running installation."""
    return os.path.join(db.DATA_DIR, ".env")


def _stored_settings(user_id: int) -> dict:
    try:
        return db.get_settings(user_id)
    except Exception:  # noqa: BLE001 - configuration must stay readable
        return {}


def client_config(user_id: int) -> dict:
    """Resolve the OAuth client from env first, then saved settings/Keychain.

    The native app reads ``~/Library/Application Support/Gravity AI/.env`` so
    users never paste a client secret into the web page. Older installations
    that saved credentials in Settings keep working.
    """
    settings = _stored_settings(user_id)
    credentials = _credentials_json()

    env_id = _env_value(CLIENT_ID_ENV)
    env_secret = _env_value(CLIENT_SECRET_ENV)
    env_project = _env_value(PROJECT_ENV)
    json_id = str(credentials.get("client_id") or "").strip()
    json_secret = str(credentials.get("client_secret") or "").strip()
    json_project = str(credentials.get("project_id") or "").strip()
    stored_id = str(settings.get("google_client_id") or "").strip()
    stored_secret = get_secret(user_id, "google_client_secret") or ""
    stored_project = str(settings.get("google_cloud_project") or "").strip()

    client_id = env_id or json_id or stored_id
    client_secret = env_secret or json_secret or stored_secret
    project = env_project or json_project or stored_project

    if env_id or env_secret:
        source = "environment"
    elif json_id or json_secret:
        source = "credentials_json"
    elif stored_id or stored_secret:
        source = "settings"
    else:
        source = ""

    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "project": project,
        "source": source,
        "project_source": (
            "environment" if env_project else
            "credentials_json" if json_project else
            "settings" if stored_project else ""
        ),
        "managed": bool((env_id or json_id) and (env_secret or json_secret)),
        "env_file": env_file_path(),
    }


def public_client_config(user_id: int) -> dict:
    """Safe subset for the browser: never includes the client secret."""
    config = client_config(user_id)
    return {
        "configured": bool(config["client_id"] and config["client_secret"]),
        "managed": config["managed"],
        "source": config["source"],
        "project": config["project"],
        "project_source": config["project_source"],
        "env_file": config["env_file"],
    }


def configured(user_id: int) -> bool:
    config = client_config(user_id)
    return bool(config["client_id"] and config["client_secret"])


def _require_client(user_id: int) -> dict:
    config = client_config(user_id)
    if not config["client_id"] or not config["client_secret"]:
        raise OAuthError(
            "The Google OAuth client is not configured on this installation. Add "
            "GRAVITY_GOOGLE_CLIENT_ID and GRAVITY_GOOGLE_CLIENT_SECRET to "
            f"{env_file_path()} and reopen Gravity AI."
        )
    return config


def _pkce() -> tuple[str, str]:
    verifier = pysecrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------

def start(user_id: int, service: str, redirect_uri: str) -> dict:
    if service not in SCOPES:
        raise OAuthError(f"Unknown Google service: {service}")
    config = _require_client(user_id)
    verifier, challenge = _pkce()
    state = pysecrets.token_urlsafe(32)
    nonce = pysecrets.token_urlsafe(16)
    expires_at = time.time() + PENDING_TTL
    with _PENDING_LOCK:
        _prune_pending()
        _PENDING[state] = {
            "user_id": user_id,
            "service": service,
            "redirect_uri": redirect_uri,
            "verifier": verifier,
            "nonce": nonce,
            "expires_at": expires_at,
        }
    params = {
        "client_id": config["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES[service]),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return {
        "auth_url": f"{AUTH_URL}?{urlencode(params)}",
        "redirect_uri": redirect_uri,
        "service": service,
        "label": LABELS[service],
    }


def _prune_pending() -> None:
    now = time.time()
    for state in [key for key, value in _PENDING.items() if value["expires_at"] < now]:
        _PENDING.pop(state, None)


def handle_callback(state: str, code: str, error: str = "") -> dict:
    with _PENDING_LOCK:
        pending = _PENDING.pop(state or "", None)
    if not pending:
        raise OAuthError("This sign-in link is invalid or has already been used. Start again from Settings.")
    if time.time() > pending["expires_at"]:
        raise OAuthError("This sign-in link expired. Start again from Settings.")
    if error:
        raise OAuthError(f"Google returned: {error}")
    if not code:
        raise OAuthError("Google did not return an authorization code.")
    user_id = int(pending["user_id"])
    service = pending["service"]
    config = _require_client(user_id)

    try:
        response = httpx.post(
            TOKEN_URL,
            data={
                "client_id": config["client_id"],
                "client_secret": config["client_secret"],
                "code": code,
                "code_verifier": pending["verifier"],
                "grant_type": "authorization_code",
                "redirect_uri": pending["redirect_uri"],
            },
            headers={"Accept": "application/json"},
            timeout=25,
        )
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(f"Could not reach Google: {exc}") from exc

    if response.status_code != 200:
        raise OAuthError(f"Google rejected the sign-in (HTTP {response.status_code}): {response.text[:240]}")
    payload = response.json()
    access_token = payload.get("access_token") or ""
    if not access_token:
        raise OAuthError("Google did not return an access token.")

    profile = _userinfo(access_token)
    record = {
        "access_token": access_token,
        "refresh_token": payload.get("refresh_token") or "",
        "id_token": payload.get("id_token") or "",
        "token_type": payload.get("token_type") or "Bearer",
        "scope": payload.get("scope") or " ".join(SCOPES[service]),
        "expires_at": time.time() + int(payload.get("expires_in") or 3600) - 60,
        "email": profile.get("email", ""),
        "name": profile.get("name", ""),
        "sub": profile.get("sub", ""),
        "connected_at": time.time(),
        "service": service,
    }
    _save(user_id, service, record)
    return {
        "service": service,
        "label": LABELS[service],
        "email": record["email"],
        "name": record["name"],
        "user_id": user_id,
    }


def _userinfo(access_token: str) -> dict:
    try:
        response = httpx.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15,
        )
        if response.status_code == 200:
            return response.json()
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save(user_id: int, service: str, record: dict) -> None:
    set_secret(user_id, TOKEN_KEYS[service], json.dumps(record, separators=(",", ":")))


def _load(user_id: int, service: str) -> dict:
    raw = get_secret(user_id, TOKEN_KEYS[service])
    if not raw:
        return {}
    try:
        record = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return record if isinstance(record, dict) else {}


# ---------------------------------------------------------------------------
# Token access
# ---------------------------------------------------------------------------

def access_token(user_id: int, service: str) -> str:
    if service not in TOKEN_KEYS:
        raise OAuthError(f"Unknown Google service: {service}")
    record = _load(user_id, service)
    if not record.get("access_token"):
        raise OAuthError(
            f"{LABELS.get(service, service)} is not connected. Open Settings → Connections and link it."
        )
    if float(record.get("expires_at") or 0) - 30 > time.time():
        return record["access_token"]

    refresh_token = record.get("refresh_token") or ""
    if not refresh_token:
        raise OAuthError(
            f"{LABELS.get(service, service)} needs to be reconnected. Its access token expired and no refresh token was stored."
        )
    config = _require_client(user_id)
    try:
        response = httpx.post(
            TOKEN_URL,
            data={
                "client_id": config["client_id"],
                "client_secret": config["client_secret"],
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            headers={"Accept": "application/json"},
            timeout=25,
        )
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(f"Could not refresh {LABELS[service]} access: {exc}") from exc
    if response.status_code != 200:
        raise OAuthError(
            f"{LABELS[service]} refresh failed (HTTP {response.status_code}). Reconnect it in Settings."
        )
    payload = response.json()
    record["access_token"] = payload.get("access_token") or record["access_token"]
    if payload.get("refresh_token"):
        record["refresh_token"] = payload["refresh_token"]
    if payload.get("scope"):
        record["scope"] = payload["scope"]
    record["expires_at"] = time.time() + int(payload.get("expires_in") or 3600) - 60
    _save(user_id, service, record)
    return record["access_token"]


def status(user_id: int, service: str) -> dict:
    config = client_config(user_id)
    record = _load(user_id, service)
    connected = bool(record.get("access_token"))
    return {
        "service": service,
        "label": LABELS.get(service, service),
        "connected": connected,
        "configured": bool(config["client_id"] and config["client_secret"]),
        "managed": config["managed"],
        "client_source": config["source"],
        "email": record.get("email", ""),
        "name": record.get("name", ""),
        "scope": record.get("scope", ""),
        "expires_at": record.get("expires_at", 0),
        "has_refresh_token": bool(record.get("refresh_token")),
        "project": config["project"],
    }


def disconnect(user_id: int, service: str) -> dict:
    record = _load(user_id, service)
    token = record.get("refresh_token") or record.get("access_token") or ""
    if token:
        try:
            httpx.post(REVOKE_URL, data={"token": token}, timeout=10)
        except Exception:  # noqa: BLE001
            pass
    delete_secret(user_id, TOKEN_KEYS[service])
    return {"ok": True, "message": f"{LABELS.get(service, service)} disconnected."}


def test(user_id: int, service: str) -> dict:
    try:
        token = access_token(user_id, service)
    except OAuthError as exc:
        return {"ok": False, "message": str(exc)}
    profile = _userinfo(token)
    if not profile.get("email"):
        return {"ok": False, "message": f"{LABELS[service]} token did not return an account profile."}
    if service == "cloud":
        project = client_config(user_id)["project"]
        if not project:
            return {
                "ok": False,
                "message": f"Signed in as {profile['email']}, but no Google Cloud project ID is set. Gemini and Vertex need one.",
            }
    return {
        "ok": True,
        "message": f"{LABELS[service]} is connected as {profile.get('email', '')}.",
        "email": profile.get("email", ""),
        "project": client_config(user_id)["project"],
    }


def access_token_silent(user_id: int, service: str) -> str:
    """Return a token without raising; used by status/model listings."""
    try:
        return access_token(user_id, service)
    except OAuthError:
        return ""
