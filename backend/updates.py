"""Update checks for a locally-built macOS app.

The app is signed locally, so it cannot verify a vendor signature or install an
update silently. What it can do honestly is compare its own version against a
feed you control and show a download link. No auto-install claim is made when
Apple Developer credentials are not configured.

The feed is a small JSON document::

    {"version": "3.2.0", "url": "https://.../GravityAI.dmg",
     "notes": "What changed", "published": "2026-11-09"}
"""

from __future__ import annotations

import json
import os
import time
from typing import Optional

import httpx

from backend import db

VERSION = "3.2.0"
DEFAULT_FEED = os.environ.get("GRAVITY_UPDATE_FEED", "")
CHECK_TTL = 6 * 3600
_CACHE: dict[str, dict] = {}


def parse_version(value: str) -> tuple[int, ...]:
    parts = []
    for chunk in str(value or "0").strip().lstrip("v").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts) or (0,)


def is_newer(candidate: str, current: str = VERSION) -> bool:
    return parse_version(candidate) > parse_version(current)


def _feed_url(user_id: int) -> str:
    settings = db.get_settings(user_id)
    return str(settings.get("update_feed_url") or DEFAULT_FEED or "").strip()


def check(user_id: int, force: bool = False) -> dict:
    url = _feed_url(user_id)
    base = {
        "current": VERSION,
        "feed": url,
        "auto_install": False,
        "note": ("This build is signed locally. Updates are downloaded and installed by you; "
                 "Gravity never replaces its own bundle."),
    }
    if not url:
        return {**base, "status": "not_configured", "update_available": False,
                "message": "Set an update feed URL to check for new builds."}
    cached = _CACHE.get(url)
    if cached and not force and time.time() - cached["at"] < CHECK_TTL:
        return cached["data"]
    try:
        with httpx.Client(timeout=15, follow_redirects=True) as client:
            response = client.get(url)
        if response.status_code != 200:
            data = {**base, "status": "feed_error",
                    "message": f"The update feed returned HTTP {response.status_code}."}
            return data
        payload = response.json()
    except Exception as exc:  # noqa: BLE001
        return {**base, "status": "feed_error", "message": f"Could not read the update feed: {exc}"}
    latest = str(payload.get("version") or "")
    available = bool(latest) and is_newer(latest)
    data = {
        **base,
        "status": "ok",
        "latest": latest,
        "update_available": available,
        "download_url": payload.get("url") or "",
        "notes": payload.get("notes") or "",
        "published": payload.get("published") or "",
        "message": (f"Version {latest} is available." if available
                    else f"You are on the newest build ({VERSION})."),
    }
    _CACHE[url] = {"at": time.time(), "data": data}
    return data


def manifest() -> dict:
    return {
        "name": "Gravity AI",
        "bundle_id": "ai.gravity.desktop",
        "version": VERSION,
        "signing": "local",
        "notarized": False,
        "platform": "macOS",
        "capabilities": [
            "voice", "tools", "browser-bridge", "routines", "memory",
            "multi-display-ocr", "mcp", "companion", "integrations",
        ],
        "limitations": [
            "Not notarized: Apple Developer credentials are not configured.",
            "No silent auto-update: the user downloads and installs each build.",
        ],
    }


def appcast_xml(download_url: str = "", notes: str = "") -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <title>Gravity AI</title>
    <item>
      <title>Gravity AI {VERSION}</title>
      <sparkle:version>{VERSION}</sparkle:version>
      <sparkle:shortVersionString>{VERSION}</sparkle:shortVersionString>
      <description><![CDATA[{notes or "Local build."}]]></description>
      <enclosure url="{download_url}" type="application/octet-stream"/>
    </item>
  </channel>
</rss>
"""
