"""Screen reading through Apple's Vision framework.

`read_screen()` takes a real screenshot, recognises every line of text on it,
and converts Vision's normalised boxes into macOS screen points. That lets
Gravity both answer "what does this say?" and click a button it can literally
see, such as Gmail's Send button.
"""

from __future__ import annotations

import json
import os
import subprocess

from backend.computer_control import controller

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(BASE_DIR, "backend", "ocr_helper")
SRC = os.path.join(BASE_DIR, "backend", "ocr_helper.m")


def _ensure_binary() -> None:
    needs_build = not os.path.exists(BIN)
    if not needs_build and os.path.exists(SRC):
        needs_build = os.path.getmtime(SRC) > os.path.getmtime(BIN)
    if not needs_build or not os.path.exists(SRC):
        return
    try:
        subprocess.run(
            ["clang", "-O2", "-fobjc-arc", SRC,
             "-framework", "Foundation", "-framework", "AppKit", "-framework", "Vision",
             "-o", BIN],
            check=True, capture_output=True, timeout=90,
        )
        os.chmod(BIN, 0o755)
    except Exception as exc:  # noqa: BLE001
        print(f"[gravity] could not build the screen reader: {exc}")


def _run(path: str, language: str) -> dict:
    _ensure_binary()
    if not os.path.exists(BIN):
        return {"status": "error", "message": "The screen reader is unavailable on this machine."}
    try:
        proc = subprocess.run([BIN, path, language], capture_output=True, text=True, timeout=45)
        payload = (proc.stdout or "").strip().splitlines()
        data = json.loads(payload[-1]) if payload else {}
        if proc.returncode != 0 and data.get("status") != "error":
            data = {"status": "error", "message": (proc.stderr or "Vision failed").strip()}
        return data
    except subprocess.TimeoutExpired:
        return {"status": "error", "message": "Reading the screen timed out."}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "message": str(exc)}


def read_screen(language: str = "en-US") -> dict:
    shot = controller.screenshot(main=True)
    if shot.get("status") != "success":
        return {"status": shot.get("status", "error"),
                "message": shot.get("message", "Could not capture the screen.")}
    data = _run(str(shot["path"]), language)
    if data.get("status") != "success":
        return {"status": "error", "message": data.get("message", "Could not read the screen.")}

    screen = controller.screen_size()
    screen_w = float(screen.get("width") or 0)
    screen_h = float(screen.get("height") or 0)
    image_w = float(data.get("width") or 0)
    image_h = float(data.get("height") or 0)
    if not (screen_w and screen_h and image_w and image_h):
        return {"status": "error", "message": "Could not determine the screen geometry."}

    lines = []
    for item in data.get("lines") or []:
        try:
            nx, ny = float(item["x"]), float(item["y"])
            nw, nh = float(item["w"]), float(item["h"])
        except (KeyError, TypeError, ValueError):
            continue
        cx = (nx + nw / 2) * screen_w
        cy = (1.0 - (ny + nh / 2)) * screen_h
        lines.append({
            "text": str(item.get("text") or "").strip(),
            "confidence": round(float(item.get("confidence") or 0), 3),
            "x": round(cx, 1),
            "y": round(cy, 1),
            "width": round(nw * screen_w, 1),
            "height": round(nh * screen_h, 1),
        })
    lines = [line for line in lines if line["text"]]
    return {
        "status": "success",
        "screenshot": shot["path"],
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
        "screen": {"width": screen_w, "height": screen_h},
    }


def find_text(needle: str, screen: dict | None = None, limit: int = 5) -> list[dict]:
    """Return screen points for every line containing `needle` (case-insensitive)."""
    needle = (needle or "").strip().lower()
    if not needle:
        return []
    data = screen or read_screen()
    if data.get("status") != "success":
        return []
    matches = []
    for line in data.get("lines") or []:
        text = line["text"].lower()
        if needle not in text:
            continue
        # Prefer exact labels and short lines; a long paragraph that happens to
        # contain the word is a worse click target than a button label.
        score = 0 if text.strip() == needle else 1
        score += 0 if len(text) <= len(needle) + 12 else 1
        matches.append({**line, "score": score})
    matches.sort(key=lambda item: (item["score"], -item["confidence"]))
    return matches[:limit]


def click_text(needle: str, button: str = "left") -> dict:
    matches = find_text(needle)
    if not matches:
        return {"status": "not_found",
                "message": f"I could not see '{needle}' on the screen."}
    best = matches[0]
    result = controller.click(best["x"], best["y"], button=button)
    return {
        "status": result.get("status", "error"),
        "message": result.get("message", ""),
        "matched": best,
        "candidates": matches[1:4],
        "clicked": result.get("status") == "success",
    }
