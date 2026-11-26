"""Multi-display screen reading, clicking and vision-model understanding.

``ocr.read_screen`` intentionally captures only the main display so its points
line up with the click coordinate space. This module goes further: it enumerates
every active display, captures each one, runs Apple Vision on it and offsets the
recognised boxes by that display's global origin. A click on a second monitor is
then a real CGEvent at real global coordinates.

When a ChatGPT account is connected, ``understand`` can also send the screenshot
to the vision model for a plain-language answer about what is on screen. Without
a connected account it returns ``needs_setup`` and the OCR text is still
available.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Optional

import httpx

from backend import db, oauth_openai, ocr
from backend.computer_control import controller


def displays() -> list[dict]:
    found = controller.displays()
    if found:
        return found
    size = controller.screen_size()
    return [{
        "index": 1, "id": 0, "x": 0, "y": 0,
        "width": float(size.get("width") or 0), "height": float(size.get("height") or 0),
        "main": True,
    }]


def read_display(display: dict, language: str = "en-US") -> dict:
    shot = controller.screenshot(display=int(display.get("index") or 1))
    if shot.get("status") != "success":
        return {"status": shot.get("status", "error"),
                "message": shot.get("message", "Could not capture the display."),
                "display": display}
    data = ocr._run(str(shot["path"]), language)
    if data.get("status") != "success":
        return {"status": "error", "message": data.get("message", "Could not read the display."),
                "display": display}
    image_w = float(data.get("width") or 0)
    image_h = float(data.get("height") or 0)
    width = float(display.get("width") or image_w)
    height = float(display.get("height") or image_h)
    origin_x = float(display.get("x") or 0)
    origin_y = float(display.get("y") or 0)
    if not (width and height and image_w and image_h):
        return {"status": "error", "message": "Could not determine the display geometry."}
    lines = []
    for item in data.get("lines") or []:
        try:
            nx, ny = float(item["x"]), float(item["y"])
            nw, nh = float(item["w"]), float(item["h"])
        except (KeyError, TypeError, ValueError):
            continue
        cx = origin_x + (nx + nw / 2) * width
        cy = origin_y + (1.0 - (ny + nh / 2)) * height
        lines.append({
            "text": str(item.get("text") or "").strip(),
            "confidence": round(float(item.get("confidence") or 0), 3),
            "x": round(cx, 1), "y": round(cy, 1),
            "width": round(nw * width, 1), "height": round(nh * height, 1),
            "display": display.get("index"),
        })
    lines = [line for line in lines if line["text"]]
    return {
        "status": "success",
        "screenshot": shot["path"],
        "display": display,
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
    }


def read_all(language: str = "en-US") -> dict:
    found = displays()
    screens = [read_display(display, language) for display in found]
    ok = [screen for screen in screens if screen.get("status") == "success"]
    if not ok:
        return {"status": "error", "message": "No display could be read.", "screens": screens}
    lines = [line for screen in ok for line in screen.get("lines") or []]
    return {
        "status": "success",
        "screens": screens,
        "displays": found,
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
    }


def find_text(needle: str, screens: Optional[dict] = None, limit: int = 5) -> list[dict]:
    needle = (needle or "").strip().lower()
    if not needle:
        return []
    data = screens or read_all()
    if data.get("status") != "success":
        return []
    matches = []
    for line in data.get("lines") or []:
        text = str(line.get("text") or "").lower()
        if needle not in text:
            continue
        score = 0 if text.strip() == needle else 1
        score += 0 if len(text) <= len(needle) + 12 else 1
        matches.append({**line, "score": score})
    matches.sort(key=lambda item: (item["score"], -float(item.get("confidence") or 0)))
    return matches[:limit]


def click_text(needle: str, button: str = "left") -> dict:
    matches = find_text(needle)
    if not matches:
        return {"status": "not_found", "message": f"I could not see '{needle}' on any display."}
    best = matches[0]
    result = controller.click(best["x"], best["y"], button=button)
    return {
        "status": result.get("status", "error"),
        "message": result.get("message", ""),
        "matched": best,
        "candidates": matches[1:4],
        "clicked": result.get("status") == "success",
    }


def screenshot_path(display: Optional[int] = None) -> str:
    shot = controller.screenshot(display=display) if display else controller.screenshot(main=True)
    return str(shot.get("path") or "") if shot.get("status") == "success" else ""


def _model_for(user_id: int) -> str:
    """Prefer the model selected in Settings over the account catalogue default."""
    try:
        settings = db.get_settings(int(user_id)) or {}
    except Exception:  # noqa: BLE001
        settings = {}
    if str(settings.get("provider") or "").strip() == "chatgpt":
        saved = str(settings.get("model") or "").strip()
        if saved:
            return saved
    return oauth_openai.default_model(int(user_id))


def _model_gone(error: str) -> bool:
    text = str(error or "").lower()
    return "model" in text and any(
        phrase in text for phrase in ("not found", "does not exist", "unknown", "unsupported", "not supported")
    )


def _model_prompt(prompt: str, ocr_text: str) -> str:
    prompt = (prompt or "Describe what is on screen and what I should click next.").strip()
    if not ocr_text:
        return prompt
    return (f"{prompt}\n\nThe on-device screen reader already found this text, in reading order:\n"
            f"{ocr_text[:6000]}\n\nUse the screenshot for layout and the text list for exact labels. "
            "Be concrete and do not invent UI that is not visible.")


def _responses_stream(token: str, model: str, body: dict) -> tuple[str, str]:
    """POST to the Responses API and collect output text from the SSE stream."""
    text_parts: list[str] = []
    error = ""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    with httpx.Client(timeout=90) as client:
        with client.stream("POST", "https://api.openai.com/v1/responses", headers=headers, json=body) as response:
            if response.status_code != 200:
                return "", f"HTTP {response.status_code}: {response.read().decode('utf-8', 'ignore')[:400]}"
            for line in response.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    text_parts.append(event.get("delta") or "")
                elif kind == "response.completed":
                    output = (event.get("response") or {}).get("output") or []
                    text_parts.extend(_output_text(output))
                elif kind == "response.failed":
                    error = str(((event.get("response") or {}).get("error") or {}).get("message") or "The model failed.")
    return "".join(text_parts).strip(), error


def _output_text(output: list) -> list[str]:
    parts = []
    for item in output or []:
        for content in item.get("content") or []:
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(str(content["text"]))
    return parts


def understand(user_id: int, prompt: str = "", image_path: str = "", ocr_text: str = "") -> dict:
    """Ask the connected ChatGPT vision model about a real screenshot.

    ``ocr_text`` is optional because callers that already captured the screen
    can pass the exact text they read, avoiding a second screen grab.
    """
    token = ""
    try:
        token = oauth_openai.access_token(user_id)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "needs_setup",
                "message": f"Connect ChatGPT to use vision understanding ({exc})."}
    if not token:
        return {"ok": False, "status": "needs_setup",
                "message": "Connect ChatGPT in Settings to use vision understanding."}
    path = image_path or screenshot_path()
    if not path or not os.path.exists(path):
        return {"ok": False, "status": "screenshot_failed", "message": "I could not capture the screen."}
    if not ocr_text:
        screens = read_all()
        ocr_text = screens.get("text", "") if screens.get("status") == "success" else ""
    with open(path, "rb") as handle:
        encoded = base64.b64encode(handle.read()).decode("ascii")
    try:
        model = _model_for(user_id)
    except Exception:  # noqa: BLE001
        model = oauth_openai.FALLBACK_MODEL
    body = {
        "model": model,
        "store": False,
        "stream": True,
        "input": [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": _model_prompt(prompt, ocr_text)},
                {"type": "input_image", "image_url": f"data:image/png;base64,{encoded}"},
            ],
        }],
    }
    text, error = _responses_stream(token, model, body)
    if error and _model_gone(error):
        fallback = oauth_openai.default_model(user_id, refresh=True)
        if fallback and fallback != model:
            body["model"] = fallback
            text, error = _responses_stream(token, fallback, body)
    if error:
        return {"ok": False, "status": "model_error", "message": error,
                "ocr_text": ocr_text, "screenshot": path}
    return {"ok": bool(text), "status": "success" if text else "empty",
            "message": text or "The vision model returned no text.",
            "answer": text, "ocr_text": ocr_text, "screenshot": path, "model": body["model"]}


def describe(user_id: int) -> dict:
    return understand(user_id, "Describe this screen and the most important thing on it in two sentences.")
