"""Live permission state reported by the native Gravity AI app.

macOS attributes Accessibility, Screen Recording, Microphone and Automation
grants to the signed application bundle, not to the Python process the app
launches. That means the Python side can never inspect TCC state reliably on its
own. The Swift shell is the trusted process, so it pushes a snapshot here over a
localhost-only endpoint protected by a per-launch token. Everything the UI shows
is merged from that snapshot when it is fresh.
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from typing import Any, Optional

# The native app generates a random token at launch and passes it to the server.
TOKEN = os.environ.get("GRAVITY_BRIDGE_TOKEN", "")

# A snapshot older than this is ignored. The app pushes every 1.5 seconds while
# it is running, so a stale snapshot means the app has quit.
STALE_AFTER = 20.0

_lock = threading.Lock()
_snapshot: dict[str, Any] = {}
_updated_at = 0.0


def allowed(token: Optional[str]) -> bool:
    """Only the native app that launched this server may write a snapshot."""
    if not TOKEN or not token:
        return False
    return hmac.compare_digest(str(token), TOKEN)


def update(payload: dict) -> None:
    global _snapshot, _updated_at
    if not isinstance(payload, dict):
        return
    clean: dict[str, Any] = {"active": True}
    for key in (
        "app_name",
        "app_path",
        "bundle_id",
        "accessibility",
        "screen_recording",
        "full_disk_access",
        "automation",
        "microphone",
        "speech_recognition",
        "dictation_enabled",
        "notifications",
    ):
        if key in payload:
            clean[key] = payload[key]
    for key in ("accessibility", "screen_recording", "full_disk_access", "automation",
                "microphone", "speech_recognition", "dictation_enabled", "notifications"):
        if key in clean:
            clean[key] = bool(clean[key])
    with _lock:
        _snapshot = clean
        _updated_at = time.time()


def snapshot() -> Optional[dict[str, Any]]:
    """Return the current native snapshot, or None when the app is not running."""
    with _lock:
        if not _snapshot or not _snapshot.get("active"):
            return None
        if time.time() - _updated_at > STALE_AFTER:
            return None
        return dict(_snapshot)


def is_native() -> bool:
    return snapshot() is not None
