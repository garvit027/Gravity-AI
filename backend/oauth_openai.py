"""Sign in with ChatGPT for open-source / local apps.

Implements OpenAI's documented OSS flow:

* dynamic client registration through ``dynamic_agent_client``;
* PKCE + nonce, loopback callback, no client secret;
* ID-token validation against OpenAI's JWKS;
* ChatGPT plan usage through the Responses API with ``store=false`` and
  ``stream=true``.

Anthropic does not offer an equivalent subscription sign-in for third-party
apps, so Claude is connected through Google Cloud / Vertex AI instead (see
``oauth_google.py``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets as pysecrets
import threading
import time
import uuid
from typing import Optional
from urllib.parse import urlencode

import httpx

from backend.secrets_store import delete_secret, get_secret, set_secret

AUTHORIZE_URL = "https://auth.openai.com/api/accounts/authorize"
TOKEN_URL = "https://auth.openai.com/api/accounts/oauth/token"
REVOKE_URL = "https://auth.openai.com/api/accounts/oauth/revoke"
JWKS_URL = "https://auth.openai.com/.well-known/jwks.json"
ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
API_BASE = "https://api.openai.com/v1"
AGENT_NAME = "Gravity AI"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"

RECORD_KEY = "chatgpt_oauth"
HOST_KEY = "chatgpt_host_id"

# Used only when the live model list cannot be fetched. The live list is the
# source of truth because ChatGPT plan accounts expose a different catalogue
# from the public API (for example gpt-5.1 is rejected for Codex accounts).
FALLBACK_MODEL = "gpt-5.6-terra"
_MODEL_CACHE: dict[int, tuple[float, str]] = {}
_MODEL_CACHE_TTL = 300
_MODEL_LOCK = threading.Lock()

_PENDING: dict[str, dict] = {}
_PENDING_LOCK = threading.Lock()
PENDING_TTL = 600
_JWKS: dict = {"fetched_at": 0.0, "keys": {}}
_JWKS_LOCK = threading.Lock()


class OAuthError(RuntimeError):
    """A user-readable OAuth failure."""


def _pkce() -> tuple[str, str]:
    verifier = pysecrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _host_id() -> str:
    raw = get_secret(0, HOST_KEY)
    if not raw:
        raw = f"urn:uuid:{uuid.uuid4()}"
        set_secret(0, HOST_KEY, raw)
    return raw


def _load_record(user_id: int) -> dict:
    raw = get_secret(user_id, RECORD_KEY)
    if not raw:
        return {}
    try:
        record = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return record if isinstance(record, dict) else {}


def _save_record(user_id: int, record: dict) -> None:
    set_secret(user_id, RECORD_KEY, json.dumps(record, separators=(",", ":")))


def _prune_pending() -> None:
    now = time.time()
    for state in [key for key, value in _PENDING.items() if value["expires_at"] < now]:
        _PENDING.pop(state, None)


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------

def start(user_id: int, redirect_uri: str) -> dict:
    record = _load_record(user_id)
    verifier, challenge = _pkce()
    state = pysecrets.token_urlsafe(32)
    nonce = pysecrets.token_urlsafe(16)
    with _PENDING_LOCK:
        _prune_pending()
        _PENDING[state] = {
            "user_id": user_id,
            "redirect_uri": redirect_uri,
            "verifier": verifier,
            "nonce": nonce,
            "expires_at": time.time() + PENDING_TTL,
            "client_id": record.get("client_id", ""),
        }

    client_id = record.get("client_id") or "dynamic_agent_client"
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "ext_agent_host_id": _host_id(),
    }
    if record.get("client_id"):
        if record.get("email"):
            params["login_hint"] = record["email"]
        if record.get("id_token"):
            params["id_token_hint"] = record["id_token"]
    else:
        params["agent_name_hint"] = AGENT_NAME

    return {
        "auth_url": f"{AUTHORIZE_URL}?{urlencode(params)}",
        "redirect_uri": redirect_uri,
        "service": "chatgpt",
        "label": "ChatGPT",
    }


def handle_callback(state: str, code: str, error: str = "", issued_client_id: str = "") -> dict:
    with _PENDING_LOCK:
        pending = _PENDING.pop(state or "", None)
    if not pending:
        raise OAuthError("This ChatGPT sign-in link is invalid or has already been used. Start again.")
    if time.time() > pending["expires_at"]:
        raise OAuthError("This ChatGPT sign-in link expired. Start again.")
    if error:
        raise OAuthError(f"ChatGPT returned: {error}")
    if not code:
        raise OAuthError("ChatGPT did not return an authorization code.")

    user_id = int(pending.get("user_id") or 0)
    saved = _load_record(user_id)
    client_id = issued_client_id or pending.get("client_id") or saved.get("client_id") or ""
    if pending.get("client_id") and issued_client_id and issued_client_id != pending["client_id"]:
        raise OAuthError("ChatGPT returned a different client ID than the one already registered on this Mac.")
    if not client_id or client_id == "dynamic_agent_client":
        raise OAuthError("ChatGPT did not issue a client ID for this Mac. Registration is incomplete.")

    try:
        response = httpx.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "code_verifier": pending["verifier"],
                "redirect_uri": pending["redirect_uri"],
                "resource": RESOURCE,
            },
            headers={"Accept": "application/json"},
            timeout=25,
        )
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(f"Could not reach ChatGPT: {exc}") from exc
    if response.status_code != 200:
        raise OAuthError(f"ChatGPT rejected the sign-in (HTTP {response.status_code}): {response.text[:240]}")
    payload = response.json()
    access_token = payload.get("access_token") or ""
    id_token = payload.get("id_token") or ""
    if not access_token or not id_token:
        raise OAuthError("ChatGPT did not return the expected tokens.")

    claims = validate_id_token(id_token, client_id, pending["nonce"])
    now = time.time()
    record = {
        "email": claims.get("email", ""),
        "name": claims.get("name", ""),
        "issuer": ISSUER,
        "subject": claims.get("sub", ""),
        "client_id": client_id,
        "ext_agent_host_id": _host_id(),
        "id_token": id_token,
        "access_token": access_token,
        "refresh_token": payload.get("refresh_token") or "",
        "token_type": payload.get("token_type") or "Bearer",
        "expires_at": now + int(payload.get("expires_in") or 3600) - 60,
        "scopes": (payload.get("scope") or "").split(),
        "connected_at": now,
    }
    _save_record(user_id, record)
    return {
        "service": "chatgpt",
        "label": "ChatGPT",
        "email": record["email"],
        "name": record["name"],
        "plan_usage": "chatgpt.tokens.use.direct" in record["scopes"],
        "user_id": user_id,
    }


# ---------------------------------------------------------------------------
# ID token validation
# ---------------------------------------------------------------------------

def _jwks() -> dict:
    with _JWKS_LOCK:
        if _JWKS["keys"] and time.time() - _JWKS["fetched_at"] < 3600:
            return _JWKS["keys"]
        try:
            response = httpx.get(JWKS_URL, timeout=15)
            if response.status_code == 200:
                keys = {key.get("kid"): key for key in response.json().get("keys", []) if key.get("kid")}
                _JWKS.update({"fetched_at": time.time(), "keys": keys})
        except Exception as exc:  # noqa: BLE001
            raise OAuthError(f"Could not fetch OpenAI signing keys: {exc}") from exc
        return _JWKS["keys"]


def validate_id_token(id_token: str, client_id: str, nonce: str) -> dict:
    try:
        import jwt
        from jwt.algorithms import RSAAlgorithm
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise OAuthError("PyJWT is required to validate ChatGPT sign-in.") from exc

    try:
        header = jwt.get_unverified_header(id_token)
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(f"ChatGPT returned a malformed ID token: {exc}") from exc
    kid = header.get("kid", "")
    jwk = _jwks().get(kid)
    if not jwk:
        raise OAuthError("ChatGPT's ID token was signed by an unknown key.")
    key = RSAAlgorithm.from_jwk(json.dumps(jwk))
    try:
        claims = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=ISSUER,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(f"ChatGPT ID token validation failed: {exc}") from exc
    if nonce and claims.get("nonce") and claims.get("nonce") != nonce:
        raise OAuthError("ChatGPT ID token nonce did not match this sign-in attempt.")
    return claims


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

def access_token(user_id: int) -> str:
    record = _load_record(user_id)
    if not record.get("access_token"):
        raise OAuthError("ChatGPT is not connected. Open Settings → Connections and sign in.")
    if float(record.get("expires_at") or 0) - 30 > time.time():
        return record["access_token"]
    refresh_token = record.get("refresh_token") or ""
    if not refresh_token:
        raise OAuthError("ChatGPT access expired and no refresh token is stored. Sign in again.")
    try:
        response = httpx.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": record["client_id"],
                "refresh_token": refresh_token,
                "resource": RESOURCE,
            },
            headers={"Accept": "application/json"},
            timeout=25,
        )
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(f"Could not refresh ChatGPT access: {exc}") from exc
    if response.status_code != 200:
        raise OAuthError(f"ChatGPT refresh failed (HTTP {response.status_code}). Sign in again.")
    payload = response.json()
    record["access_token"] = payload.get("access_token") or record["access_token"]
    if payload.get("refresh_token"):
        record["refresh_token"] = payload["refresh_token"]
    if payload.get("id_token"):
        record["id_token"] = payload["id_token"]
    if payload.get("scope"):
        record["scopes"] = payload["scope"].split()
    record["expires_at"] = time.time() + int(payload.get("expires_in") or 3600) - 60
    _save_record(user_id, record)
    return record["access_token"]


def status(user_id: int) -> dict:
    record = _load_record(user_id)
    connected = bool(record.get("access_token"))
    scopes = record.get("scopes") or []
    return {
        "service": "chatgpt",
        "label": "ChatGPT",
        "connected": connected,
        "configured": True,
        "email": record.get("email", ""),
        "name": record.get("name", ""),
        "plan_usage": "chatgpt.tokens.use.direct" in scopes,
        "scope": " ".join(scopes),
        "expires_at": record.get("expires_at", 0),
        "has_refresh_token": bool(record.get("refresh_token")),
        "client_id": record.get("client_id", ""),
        "host_id": _host_id(),
    }


def disconnect(user_id: int) -> dict:
    record = _load_record(user_id)
    token = record.get("refresh_token") or record.get("access_token") or ""
    if token:
        try:
            httpx.post(
                REVOKE_URL,
                data={
                    "token": token,
                    "token_type_hint": "refresh_token",
                    "client_id": record.get("client_id", ""),
                },
                timeout=10,
            )
        except Exception:  # noqa: BLE001
            pass
    delete_secret(user_id, RECORD_KEY)
    with _MODEL_LOCK:
        _MODEL_CACHE.pop(user_id, None)
    return {"ok": True, "message": "ChatGPT disconnected."}


async def list_models_async(user_id: int) -> dict:
    token = access_token(user_id)
    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.get(f"{API_BASE}/models", headers={"Authorization": f"Bearer {token}"})
    if response.status_code != 200:
        return {"models": [], "message": f"HTTP {response.status_code}: {response.text[:240]}"}
    payload = response.json()
    rows = payload.get("models") or payload.get("data") or []
    models = []
    for row in rows:
        if row.get("visibility") not in (None, "list"):
            continue
        name = row.get("slug") or row.get("id") or ""
        if name:
            models.append({"id": name, "label": row.get("display_name") or name})
    return {"models": models[:100], "message": ""}


def _fetch_models_sync(user_id: int) -> list[str]:
    token = access_token(user_id)
    response = httpx.get(
        f"{API_BASE}/models",
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )
    if response.status_code != 200:
        raise OAuthError(f"ChatGPT model list failed (HTTP {response.status_code}).")
    payload = response.json()
    rows = payload.get("models") or payload.get("data") or []
    names = []
    for row in rows:
        if row.get("visibility") not in (None, "list"):
            continue
        name = row.get("slug") or row.get("id") or ""
        if name:
            names.append(name)
    return names


def default_model(user_id: int, refresh: bool = False) -> str:
    """Return a model the connected ChatGPT plan actually accepts.

    ChatGPT plan accounts expose their own catalogue, so the public API default
    (gpt-5.1) is not valid. Prefer the live list and cache it briefly; the
    fallback only covers a transient model-list failure.
    """
    now = time.time()
    with _MODEL_LOCK:
        cached = _MODEL_CACHE.get(user_id)
        if cached and not refresh and now - cached[0] < _MODEL_CACHE_TTL:
            return cached[1]
    try:
        names = _fetch_models_sync(user_id)
    except Exception:  # noqa: BLE001
        names = []
    if names:
        model = names[0]
        with _MODEL_LOCK:
            _MODEL_CACHE[user_id] = (now, model)
        return model
    return FALLBACK_MODEL


async def test_async(user_id: int) -> dict:
    status_info = status(user_id)
    if not status_info["plan_usage"]:
        return {
            "ok": False,
            "message": "ChatGPT identity is connected, but plan usage was not granted. Sign in again and allow ChatGPT plan use.",
        }
    try:
        token = access_token(user_id)
    except OAuthError as exc:
        return {"ok": False, "message": str(exc)}
    model = default_model(user_id)
    payload = {
        "model": model,
        "instructions": "Reply with exactly: OK",
        "input": [{"role": "user", "content": "Reply with exactly: OK"}],
        "store": False,
        "stream": True,
    }
    completed = False
    failure = ""
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            async with client.stream(
                "POST",
                f"{API_BASE}/responses",
                headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
                json=payload,
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")
                    return {"ok": False, "message": f"OpenAI returned HTTP {response.status_code}: {body[:240]}"}
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if event.get("type") == "response.completed":
                        completed = True
                    elif event.get("type") == "response.failed":
                        error = (event.get("response") or {}).get("error") or {}
                        failure = str(error.get("message") or error.get("code") or "unknown error")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not reach OpenAI: {exc}"}
    if failure:
        return {"ok": False, "message": f"ChatGPT rejected the request: {failure[:240]}"}
    if not completed:
        return {"ok": False, "message": "ChatGPT stream ended without completing. Try again."}
    return {
        "ok": True,
        "message": f"ChatGPT is connected as {status_info.get('email') or 'your account'} (model {model}).",
    }
