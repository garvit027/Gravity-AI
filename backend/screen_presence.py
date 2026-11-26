"""Screen-presence intelligence: read, understand and translate what is on screen.

This is deliberately honest about what "live" means: Gravity polls the real
screen with Apple Vision OCR every few seconds, detects genuinely changed text,
and sends only that text to the connected model when translation or reasoning
is requested. It is not a magic always-on camera and it never invents text that
OCR did not see.

Features here:
* ``snapshot`` / ``what_changed`` — real OCR across every display.
* ``invoice_total`` — extract the final payable amount; ask the model only when
  OCR leaves more than one plausible total.
* ``translate_screen`` — translate visible text into a target language.
* ``answer_about_screen`` — vision model answer grounded in the screenshot.
* ``expense_from_screen`` / ``note_from_screen`` — turn visible text into real
  ledger/note rows via the normal tool layer.
* ``start_watch`` / ``stop_watch`` — live translation, read-aloud, change
  detection or screen-only live vision emitted as progress events and macOS
  notifications.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import threading
import time
from typing import Optional

import httpx

from backend import db, oauth_google, oauth_openai, ocr, progress, vision

_LAST: dict[int, dict] = {}
_WATCHES: dict[int, dict] = {}
_LOCK = threading.Lock()
_NUMBER_RE = re.compile(
    r"(?:(?P<symbol>[₹$€£])\s*(?P<symnum>\d[\d,]*(?:\.\d{1,2})?))|"
    r"(?P<word>(?:rs\.?|inr|usd|eur|gbp)\s*\d[\d,]*(?:\.\d{1,2})?)|"
    r"(?P<plain>\b\d[\d,]*\.\d{2}\b)", re.I,
)
_TOTAL_HINT = re.compile(r"\b(grand\s+total|total(?:\s+amount)?|amount\s+due|balance\s+due|"
                         r"net\s+payable|payable|to\s+pay|final\s+amount|bill\s+amount)\b", re.I)

LANGUAGE_NAMES = {
    "en": "English", "hi": "Hindi", "es": "Spanish", "fr": "French", "de": "German",
    "it": "Italian", "pt": "Portuguese", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
    "ar": "Arabic", "ru": "Russian", "bn": "Bengali", "ta": "Tamil", "telugu": "Telugu",
    "mr": "Marathi", "ur": "Urdu",
}


def _language(value: str) -> str:
    key = (value or "en").strip().lower().split("-")[0].split("_")[0]
    return LANGUAGE_NAMES.get(key, value or "English")


def _chatgpt_model(user_id: int) -> str:
    """Use the model the person selected, not just the account default."""
    try:
        settings = db.get_settings(int(user_id)) or {}
    except Exception:  # noqa: BLE001 - fall back to the account catalogue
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


def snapshot(user_id: int, language: str = "en-US", display: Optional[int] = None) -> dict:
    """Capture and OCR the real screen across all displays."""
    data = vision.read_all(language)
    if data.get("status") != "success":
        fallback = ocr.read_screen(language)
        if fallback.get("status") != "success":
            return {"ok": False, "status": fallback.get("status", "screen_error"),
                    "message": fallback.get("message", "I could not read the screen."), "data": fallback}
        data = fallback
    text = str(data.get("text") or "")
    lines = [str(line.get("text") or "").strip() for line in data.get("lines") or []]
    screenshot = ""
    screens = data.get("screens") or []
    if screens:
        screenshot = str(screens[0].get("screenshot") or "")
    screenshot = screenshot or str(data.get("screenshot") or vision.screenshot_path(display))
    digest = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16]
    result = {
        "ok": True,
        "text": text[:20000],
        "lines": [line for line in lines if line][:400],
        "line_count": len(lines),
        "screenshot": screenshot,
        "displays": data.get("displays") or [],
        "hash": digest,
    }
    with _LOCK:
        _LAST[int(user_id)] = result
    return result


def what_changed(user_id: int, language: str = "en-US") -> dict:
    current = snapshot(user_id, language)
    if not current.get("ok"):
        return current
    with _LOCK:
        previous = _LAST.get(int(user_id))
    old = set(previous.get("lines") or []) if previous and previous.get("hash") != current["hash"] else set()
    added = [line for line in current["lines"] if line not in old]
    return {**current, "changed": bool(previous and previous.get("hash") != current["hash"]),
            "added_lines": added, "previous_hash": (previous or {}).get("hash", "")}


def _number(value: str) -> float:
    return float(value.replace(",", "").replace("₹", "").replace("$", "")
                 .replace("€", "").replace("£", "").strip())


def _currency(text: str) -> str:
    table = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}
    for symbol, name in table.items():
        if symbol in text:
            return name
    if re.search(r"\brs\.?\b|\brupees\b", text, re.I):
        return "INR"
    if re.search(r"\busd\b", text, re.I):
        return "USD"
    return ""


def invoice_candidates(text: str) -> list[dict]:
    """Find plausible totals without pretending an ambiguous bill is certain."""
    found = []
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    for index, line in enumerate(lines):
        for match in _NUMBER_RE.finditer(line):
            raw = match.group(0)
            value_match = match.group("symnum") or match.group("word") or match.group("plain")
            try:
                value = _number(value_match)
            except (TypeError, ValueError):
                continue
            hinted = bool(_TOTAL_HINT.search(line))
            context = " | ".join(lines[max(0, index - 1):index + 2])[:300]
            found.append({
                "value": value,
                "currency": _currency(line) or _currency(context),
                "line": line[:160],
                "hinted": hinted,
                "score": (10 if hinted else 0) + (3 if _currency(line) else 0)
                         + (2 if index >= len(lines) - 3 else 0) + (1 if value >= 1 else 0),
            })
    found.sort(key=lambda item: (-item["score"], -item["value"]))
    # De-duplicate the same number appearing in sub-total + total rows.
    unique = []
    for item in found:
        if any(other["value"] == item["value"] and other["currency"] == item["currency"] for other in unique):
            continue
        unique.append(item)
    return unique[:6]


def _ask_model(user_id: int, prompt: str, system: str = "") -> dict:
    """Use the user's connected model for text-only reasoning. Never fake it."""
    instructions = system or "Answer accurately and briefly. If the answer is not visible, say so."
    try:
        token = oauth_openai.access_token(user_id)
    except Exception:  # noqa: BLE001
        token = ""
    if token:
        try:
            from backend import vision as _vision
            model = _chatgpt_model(user_id)
            body = {
                "model": model, "store": False, "stream": True,
                "instructions": instructions,
                "input": [{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
            }
            text, error = _vision._responses_stream(token, model, body)
            if error and _model_gone(error):
                # A saved model can go stale. Retry once against the live
                # catalogue instead of leaving translation broken.
                fallback = oauth_openai.default_model(user_id, refresh=True)
                if fallback and fallback != model:
                    body["model"] = fallback
                    text, error = _vision._responses_stream(token, fallback, body)
            if error:
                return {"ok": False, "status": "model_error", "message": error}
            if text:
                return {"ok": True, "answer": text, "provider": "chatgpt", "model": body["model"]}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "model_error", "message": f"{type(exc).__name__}: {exc}"}
    try:
        token = oauth_google.access_token_silent(user_id, "cloud")
    except Exception:  # noqa: BLE001
        token = ""
    if token:
        try:
            response = httpx.post(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
                headers={"Authorization": f"Bearer {token}"},
                json={"systemInstruction": {"parts": [{"text": instructions}]},
                      "contents": [{"role": "user", "parts": [{"text": prompt}]}]},
                timeout=60,
            )
            if response.status_code == 200:
                parts = ((response.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
                answer = " ".join(part.get("text", "") for part in parts).strip()
                if answer:
                    return {"ok": True, "answer": answer, "provider": "gemini"}
            else:
                return {"ok": False, "status": "model_error", "message": f"HTTP {response.status_code}"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "model_error", "message": f"{type(exc).__name__}: {exc}"}
    return {"ok": False, "status": "needs_setup",
            "message": "Connect ChatGPT or Gemini in Settings → Connections to use screen reasoning."}


def invoice_total(user_id: int, text: str = "", image_path: str = "") -> dict:
    capture = {"ok": True, "text": text} if text else snapshot(user_id)
    if not capture.get("ok"):
        return capture
    ocr_text = capture.get("text", "")
    candidates = invoice_candidates(ocr_text)
    if not candidates:
        return {"ok": False, "status": "no_total_found", "message": "I could not see a total on the screen.",
                "ocr_text": ocr_text, "screenshot": capture.get("screenshot", "")}
    best = candidates[0]
    confident = best["hinted"] and (len(candidates) == 1 or best["score"] - candidates[1]["score"] >= 5)
    if not confident:
        asked = _ask_model(
            user_id,
            "This is OCR text from an invoice or bill visible on screen. Which number is the FINAL amount payable? "
            "Reply with only that number and its currency, or UNCERTAIN. Do not add or infer numbers.\n\n" + ocr_text[:8000],
            "You extract exact values from OCR text. Never guess.",
        )
        if asked.get("ok"):
            answer = asked["answer"]
            return {"ok": True, "status": "model_extracted", "total": answer,
                    "message": f"The final amount on screen is {answer}.", "candidates": candidates,
                    "ocr_text": ocr_text, "screenshot": capture.get("screenshot", ""),
                    "provider": asked.get("provider")}
        return {"ok": False, "status": "needs_review", "message": "I see several amounts and cannot tell which is final.",
                "candidates": candidates, "ocr_text": ocr_text, "screenshot": capture.get("screenshot", ""),
                "reason": asked.get("message", "")}
    amount = f"{best['currency'] + ' ' if best['currency'] else ''}{best['value']:,.2f}"
    return {"ok": True, "status": "ocr_extracted", "total": amount, "amount": best["value"],
            "currency": best["currency"], "message": f"The total on screen is {amount}.",
            "candidates": candidates, "ocr_text": ocr_text, "screenshot": capture.get("screenshot", "")}


def translate_screen(user_id: int, target_language: str = "hi", text: str = "",
                     source_language: str = "auto") -> dict:
    capture = {"ok": True, "text": text} if text else snapshot(user_id)
    if not capture.get("ok"):
        return capture
    original = capture.get("text", "")
    if not original.strip():
        return {"ok": False, "status": "no_text", "message": "I could not read any text on the screen."}
    target = _language(target_language)
    source = str(source_language or "auto").strip() or "auto"
    source_note = "Detect the source language yourself." if source == "auto" else f"The source language is {source}."
    asked = _ask_model(
        user_id,
        f"Translate the following on-screen text into {target}. {source_note} "
        "Keep line breaks and formatting. Return only the translation, with no commentary.\n\n" + original[:9000],
        "You are a careful live translator. Preserve meaning and do not invent text.",
    )
    if not asked.get("ok"):
        return {**asked, "original": original[:12000], "screenshot": capture.get("screenshot", ""),
                "target_language": target, "source_language": source}
    return {"ok": True, "status": "success", "translation": asked["answer"],
            "original": original[:12000], "target_language": target, "source_language": source,
            "message": f"Translated the screen into {target}: {asked['answer'][:400]}",
            "screenshot": capture.get("screenshot", ""), "provider": asked.get("provider"),
            "model": asked.get("model", "")}


def answer_about_screen(user_id: int, question: str, image_path: str = "") -> dict:
    """Ask the connected vision model about the real screen (never a camera)."""
    capture = {"ok": True, "screenshot": image_path, "text": ""} if image_path else snapshot(user_id)
    if not capture.get("ok"):
        return capture
    result = vision.understand(user_id, question, image_path or capture.get("screenshot", ""),
                               ocr_text=capture.get("text", ""))
    return {"ok": bool(result.get("ok")), "status": result.get("status", "error"),
            "message": result.get("message", ""), "answer": result.get("answer", ""),
            "ocr_text": result.get("ocr_text", "") or capture.get("text", ""),
            "screenshot": result.get("screenshot", "") or capture.get("screenshot", ""),
            "model": result.get("model", "")}


def expense_from_screen(user_id: int) -> dict:
    from backend.tools import ToolContext, execute_tool

    total = invoice_total(user_id)
    if not total.get("ok"):
        return total
    amount = total.get("amount")
    if not isinstance(amount, (int, float)):
        parsed = re.search(r"[\d,]+(?:\.\d{2})?", str(total.get("total") or ""))
        amount = float(parsed.group(0).replace(",", "")) if parsed else 0
    if not amount:
        return {"ok": False, "status": "needs_review", "message": "I could not read a numeric total to log.",
                "data": total}
    context = str(total.get("candidates") or [{}])[0]
    title_match = re.search(r"'line': '([^']{1,80})'", context)
    title = title_match.group(1) if title_match else "Invoice on screen"
    ctx = ToolContext(user_id=user_id, transcript="Log the invoice visible on screen", source="screen")
    result = execute_tool("log_expense", {
        "title": title[:80], "amount": amount,
        "currency": total.get("currency") or "INR", "category": "Bills",
        "notes": "Extracted from on-screen text by Gravity OCR",
    }, ctx)
    return {**result, "screen": total}


def note_from_screen(user_id: int, title: str = "") -> dict:
    from backend.tools import ToolContext, execute_tool

    capture = snapshot(user_id)
    if not capture.get("ok"):
        return capture
    name = (title or "Screen capture " + time.strftime("%b %d %H:%M")).strip()
    result = execute_tool("save_note", {"title": name, "content": capture["text"][:12000]},
                          ToolContext(user_id=user_id, transcript="Save what is on screen", source="screen"))
    return {**result, "screenshot": capture.get("screenshot", "")}


# ---------------------------------------------------------------------------
# Live screen watch: translation, read-aloud, changes and screen-only vision
# ---------------------------------------------------------------------------

DEFAULT_VISION_PROMPT = (
    "What am I looking at right now? Describe the current screen in two short sentences "
    "and call out anything that changed. Use only what is visible."
)


def _say(text: str) -> bool:
    try:
        subprocess.run(["say", text[:600]], capture_output=True, timeout=25)
        return True
    except Exception:  # noqa: BLE001
        return False


def _vision_answer(user_id: int, capture: dict, prompt: str = "") -> dict:
    """Run one real screenshot + OCR + connected vision model step."""
    question = (prompt or DEFAULT_VISION_PROMPT).strip()
    result = vision.understand(user_id, question, capture.get("screenshot", ""),
                               ocr_text=capture.get("text", ""))
    answer = result.get("answer") or result.get("message") or ""
    spoken = ""
    speech_status = "not_spoken"
    if result.get("ok") and answer:
        said = _say(answer)
        spoken = answer if said else ""
        speech_status = "spoken" if said else "speech_failed"
    return {
        "ok": bool(result.get("ok")), "status": result.get("status", "error"),
        "answer": answer, "spoken": spoken, "speech_status": speech_status,
        "message": result.get("message", ""), "ocr_text": result.get("ocr_text", ""),
        "screenshot": result.get("screenshot", ""), "model": result.get("model", ""),
    }


def _publish_vision_step(user_id: int, session: dict, capture: dict) -> dict:
    result = _vision_answer(user_id, capture, session.get("prompt") or DEFAULT_VISION_PROMPT)
    spoken = result.get("answer") or result.get("message") or ""
    session["last_vision_at"] = time.time()
    session["changes"] = int(session.get("changes") or 0) + 1
    session["status"] = "success" if result.get("ok") else result.get("status", "error")
    session["history"] = (session.get("history") or []) + [{
        "ts": time.strftime("%H:%M:%S"), "text": (capture.get("text") or "screen image")[:4000],
        "spoken": spoken, "status": session["status"], "speech": result.get("speech_status", ""),
    }]
    session["history"][:] = session["history"][-30:]
    progress.publish(user_id, "screen", "Screen live vision", status=session["status"],
                     detail=spoken[:500])
    return result


def _watch_loop(user_id: int, session: dict) -> None:
    mode = session.get("mode") or "translate"
    baseline = snapshot(user_id)
    session["last_text"] = baseline.get("text", "") if baseline.get("ok") else ""
    session["last_hash"] = baseline.get("hash", "") if baseline.get("ok") else ""
    if not baseline.get("ok"):
        session["status"] = baseline.get("status", "screen_error")
        progress.publish(user_id, "screen", "Screen watch", status="error",
                         detail=baseline.get("message", "Screen capture failed"))
    elif mode == "vision":
        _publish_vision_step(user_id, session, baseline)
    interval = float(session.get("interval") or 5)
    while session.get("active"):
        time.sleep(max(1.5, interval))
        if not session.get("active"):
            break
        try:
            current = snapshot(user_id)
            if not current.get("ok"):
                session["status"] = current.get("status", "screen_error")
                progress.publish(user_id, "screen", "Screen watch", status="error",
                                 detail=current.get("message", "Screen capture failed"))
                continue
            unchanged = current["hash"] == session.get("last_hash")
            if mode == "vision":
                # A screen that looks the same still gets a periodic vision
                # check, but not on every OCR poll. This keeps the model calls
                # bounded while behaving like a live "what am I seeing?" feed.
                refresh_after = max(10.0, interval * 4)
                if unchanged and time.time() - float(session.get("last_vision_at") or 0) < refresh_after:
                    continue
            elif unchanged:
                continue
            old = set((session.get("last_text") or "").splitlines())
            new_lines = [line for line in current["lines"] if line not in old][:40]
            session["last_text"], session["last_hash"] = current["text"], current["hash"]
            if mode == "vision":
                _publish_vision_step(user_id, session, current)
                continue
            if not new_lines:
                continue
            session["changes"] = int(session.get("changes") or 0) + 1
            chunk = "\n".join(new_lines)[:4000]
            if mode == "translate":
                result = translate_screen(user_id, session.get("language") or "hi", text=chunk,
                                          source_language=session.get("source_language") or "auto")
                spoken = result.get("translation") or result.get("message") or ""
                session["status"] = "success" if result.get("ok") else result.get("status", "error")
            elif mode == "read":
                spoken = chunk
                session["status"] = "success" if _say(chunk) else "speech_failed"
            else:
                spoken = chunk
                session["status"] = "success"
                from backend.computer_control import controller
                controller.notify("Gravity screen watch", chunk[:180])
            session["history"] = (session.get("history") or []) + [{
                "ts": time.strftime("%H:%M:%S"), "text": chunk, "spoken": spoken,
                "status": session["status"],
            }]
            session["history"][:] = session["history"][-30:]
            progress.publish(user_id, "screen", f"Screen {mode}", status=session["status"],
                             detail=spoken[:500])
        except Exception as exc:  # noqa: BLE001 - a watcher must never kill the server
            session["status"] = "error"
            progress.publish(user_id, "screen", "Screen watch", status="error", detail=str(exc)[:300])


def start_watch(user_id: int, mode: str = "translate", language: str = "hi",
                interval: float = 5, source_language: str = "auto", prompt: str = "") -> dict:
    mode = mode if mode in {"translate", "read", "changes", "vision"} else "translate"
    prompt = (prompt or DEFAULT_VISION_PROMPT).strip()
    with _LOCK:
        existing = _WATCHES.get(int(user_id))
        if existing and existing.get("active"):
            same = (existing.get("mode") == mode and existing.get("language") == language
                    and (mode != "vision" or existing.get("prompt") == prompt))
            if same:
                return {"ok": True, "status": "already_running", "session": _public(existing),
                        "message": f"Screen {mode} is already running."}
            existing["active"] = False
        session = {
            "active": True, "mode": mode, "language": language,
            "source_language": source_language, "prompt": prompt,
            "interval": max(1.5, float(interval or 5)),
            "started_at": time.strftime("%H:%M:%S"), "changes": 0, "history": [],
            "status": "starting", "last_hash": "", "last_text": "", "last_vision_at": 0.0,
        }
        _WATCHES[int(user_id)] = session
        thread = threading.Thread(target=_watch_loop, args=(int(user_id), session),
                                  name=f"gravity-screen-{user_id}", daemon=True)
        session["thread"] = thread
        thread.start()
    return {"ok": True, "status": "started", "session": _public(session),
            "message": (f"Watching the screen for changes and translating new text into {_language(language)}. "
                        if mode == "translate" else
                        "Watching the screen and reading new text aloud." if mode == "read" else
                        "Live vision is watching this Mac's screen, not a camera, and will describe what it sees."
                        if mode == "vision" else
                        "Watching the screen for changes.")}


def stop_watch(user_id: int) -> dict:
    with _LOCK:
        session = _WATCHES.pop(int(user_id), None)
    if not session:
        return {"ok": False, "message": "No screen watch is running."}
    session["active"] = False
    progress.publish(user_id, "screen", "Screen watch stopped", status="done")
    return {"ok": True, "message": "Stopped watching the screen.", "session": _public(session)}


def watch_status(user_id: int) -> dict:
    with _LOCK:
        session = _WATCHES.get(int(user_id))
    return {"running": bool(session and session.get("active")),
            "session": _public(session) if session else None}


def _public(session: dict) -> dict:
    return {key: value for key, value in session.items() if key not in {"thread", "last_text", "active"}}
