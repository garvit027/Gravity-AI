"""Drive Gmail, Google Docs and Google Sheets in the user's own browser.

This is the no-OAuth path: Gravity opens the normal web app, uses the browser
session the user is already signed into, and controls it with macOS
Accessibility. Nothing here pretends a message was sent. A send is reported as
confirmed only after Gravity sees Gmail's own confirmation (the compose window
closing or a "Message sent" banner read from the screen).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Optional
from urllib.parse import urlencode

from backend import ocr
from backend.computer_control import controller

BROWSERS = ["Google Chrome", "Safari", "Brave Browser", "Microsoft Edge", "Arc", "Dia", "Firefox"]
CHROME_LIKE = {"Google Chrome", "Brave Browser", "Microsoft Edge", "Arc", "Dia", "Chromium"}

# Loading Gmail/Docs can take a few seconds on a cold profile. These are
# overridable so tests never wait.
LOAD_TIMEOUT = float(os.environ.get("GRAVITY_BROWSER_LOAD_TIMEOUT", "25"))
SEND_TIMEOUT = float(os.environ.get("GRAVITY_BROWSER_SEND_TIMEOUT", "14"))
STEP_PAUSE = float(os.environ.get("GRAVITY_BROWSER_STEP_PAUSE", "1.6"))


def _script(source: str, timeout: float = 8) -> str:
    try:
        proc = subprocess.run(["osascript", "-e", source], capture_output=True, text=True, timeout=timeout)
        return (proc.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _frontmost_app() -> str:
    return _script('tell application "System Events" to get name of first application process '
                   'whose frontmost is true', timeout=4)


def _activate(app: str) -> None:
    if app:
        _script(f'tell application "{app}" to activate', timeout=4)


def _browser_window_count(app: str) -> int:
    raw = _script(f'tell application "{app}" to get count of windows', timeout=4)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _esc(value: str) -> str:
    return str(value or "").replace("\\", "\\\\").replace('"', '\\"')


def _list_tabs(app: str) -> list[dict]:
    """Return every open tab across every window, in window/tab order."""
    if app in CHROME_LIKE:
        source = f'''
tell application "{app}"
    set out to ""
    repeat with wi from 1 to count of windows
        set w to window wi
        repeat with ti from 1 to count of tabs of w
            set t to tab ti of w
            set out to out & wi & (ASCII character 31) & ti & (ASCII character 31) & (title of t) & (ASCII character 31) & (URL of t) & linefeed
        end repeat
    end repeat
    return out
end tell'''
    elif app == "Safari":
        source = '''
tell application "Safari"
    set out to ""
    repeat with wi from 1 to count of windows
        set w to window wi
        repeat with ti from 1 to count of tabs of w
            set t to tab ti of w
            set out to out & wi & (ASCII character 31) & ti & (ASCII character 31) & (name of t) & (ASCII character 31) & (URL of t) & linefeed
        end repeat
    end repeat
    return out
end tell'''
    else:
        return []
    raw = _script(source, timeout=8)
    tabs = []
    for line in raw.splitlines():
        parts = line.split("\x1f")
        if len(parts) < 4:
            continue
        try:
            tabs.append({"window": int(parts[0]), "tab": int(parts[1]),
                         "title": parts[2], "url": parts[3]})
        except ValueError:
            continue
    return tabs


def _active_tab(app: str) -> dict:
    if app in CHROME_LIKE:
        raw = _script(f'tell application "{app}" to get {{title, URL}} of active tab of front window', timeout=5)
    elif app == "Safari":
        raw = _script('tell application "Safari" to get {name, URL} of current tab of front window', timeout=5)
    else:
        return {"title": "", "url": ""}
    if not raw:
        return {"title": "", "url": ""}
    parts = raw.split(", ", 1)
    if len(parts) == 1:
        return {"title": "", "url": parts[0]}
    return {"title": parts[0], "url": parts[1]}


def _focus_tab_at(app: str, window: int, tab: int) -> dict:
    if app in CHROME_LIKE:
        source = f'''tell application "{app}"
    set w to window {window}
    set active tab index of w to {tab}
    set index of w to 1
    return {{title of active tab of w, URL of active tab of w}}
end tell'''
    elif app == "Safari":
        source = f'''tell application "Safari"
    set w to window {window}
    set current tab of w to tab {tab} of w
    set index of w to 1
    return {{name of current tab of w, URL of current tab of w}}
end tell'''
    else:
        return {}
    raw = _script(source, timeout=6)
    if not raw:
        return {}
    parts = raw.split(", ", 1)
    if len(parts) == 1:
        return {"title": "", "url": parts[0]}
    return {"title": parts[0], "url": parts[1]}


def _focus_tab(app: str, needles: list[str], exclude: Optional[set] = None) -> dict:
    """Focus the best matching tab in *any* window.

    Chrome often has several windows and many tabs, so the front window is not
    a safe assumption. ``needles`` are ordered by preference: an exact compose
    URL (``tf=cm``) must beat a Gmail inbox tab that merely happens to show a
    compose pane. ``exclude`` holds tab URLs that already existed before we
    opened a page, so a freshly created Docs/Sheets tab wins over an old one.
    """
    needles = [needle for needle in needles if needle]
    if not needles:
        return {}
    exclude = set(exclude or ())
    best: Optional[dict] = None
    best_key = None
    for tab in _list_tabs(app):
        url = tab.get("url") or ""
        rank = next((index for index, needle in enumerate(needles) if needle in url), None)
        if rank is None:
            continue
        fresh = 0 if url not in exclude else 1
        key = (fresh, rank, tab["window"], tab["tab"])
        if best_key is None or key < best_key:
            best_key, best = key, tab
    if not best:
        return {}
    focused = _focus_tab_at(app, best["window"], best["tab"])
    return focused or best


def _wait_for(predicate, timeout: float, interval: float = 0.8):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def _browser_app(preferred: str = "") -> str:
    if preferred:
        return preferred
    running = _script('tell application "System Events" to get name of every process whose background only is false',
                      timeout=4)
    names = [name.strip() for name in running.split(",") if name.strip()]
    for name in names:
        if name in BROWSERS:
            return name
    return "Google Chrome"


def _open(url: str, app: str = "") -> dict:
    # Open in the browser we are going to inspect. Using the system default
    # could hand the page to a different browser than the one holding the
    # user's Google session.
    if app in CHROME_LIKE or app == "Safari":
        _script(f'tell application "{app}" to open location "{_esc(url)}"', timeout=10)
        if _browser_window_count(app) > 0:
            return {"ok": True}
    result = controller.open_url(url)
    if result.get("status") != "success":
        return {"ok": False, "message": result.get("message", "Could not open the browser.")}
    return {"ok": True}


def _goto(url: str, match: str, app: str = "", prefer: Optional[list] = None) -> dict:
    # Resolve the browser before opening so we can remember which tabs already
    # existed. Anything new afterwards is the page we just requested.
    if not app:
        app = _browser_app()
    before = {tab.get("url") for tab in _list_tabs(app)}
    opened = _open(url, app)
    if not opened.get("ok"):
        return opened

    _activate(app)
    needles = list(prefer or []) + [match, "accounts.google.com", "ServiceLogin"]

    def seen():
        # Search every window, not just the front one. Prefer the tab we just
        # created, then our specific URL patterns, then any Gmail/Docs tab.
        current = _focus_tab(app, needles, exclude=before)
        if not current:
            return None
        tab_url = current.get("url") or ""
        if "accounts.google.com" in tab_url or "ServiceLogin" in tab_url:
            return {"login": True, **current}
        if match in tab_url:
            return {"login": False, **current}
        return None

    state = _wait_for(seen, LOAD_TIMEOUT)
    if not state:
        current = _active_tab(app)
        tab_url = current.get("url") or ""
        if "accounts.google.com" in tab_url or "ServiceLogin" in tab_url:
            return {"ok": False, "needs_login": True, "url": tab_url, "app": app,
                    "message": "Your browser is not signed in to Google. Sign in once, then ask me again."}
        return {"ok": False, "url": tab_url, "app": app,
                "message": "The page did not finish loading, so I did not claim anything happened."}
    if state.get("login"):
        return {"ok": False, "needs_login": True, "url": state.get("url", ""), "app": app,
                "message": "Your browser is not signed in to Google. Sign in once, then ask me again."}
    _activate(app)
    return {"ok": True, "url": state.get("url", ""), "title": state.get("title", ""), "app": app}


def _compose_url(to: str, subject: str, body: str) -> str:
    return "https://mail.google.com/mail/?" + urlencode({
        "view": "cm", "fs": 1, "to": to, "su": subject, "body": body,
    })


def _screen_text() -> str:
    shot = ocr.read_screen()
    return (shot.get("text") or "") if shot.get("status") == "success" else ""


def _click_send_button() -> dict:
    """Click the visible Send button by reading the screen."""
    matches = ocr.find_text("Send")
    # Gmail's Send button is a short label. Prefer exact-ish matches near the
    # bottom of the compose window (largest y).
    candidates = [m for m in matches if m["text"].strip().lower() in {"send", "send ‪(⌘enter)‬"}]
    if not candidates:
        candidates = matches
    if not candidates:
        return {"status": "not_found", "message": "I could not see a Send button."}
    target = sorted(candidates, key=lambda item: item["y"], reverse=True)[0]
    result = controller.click(target["x"], target["y"])
    return {"status": result.get("status", "error"), "target": target,
            "message": result.get("message", "")}


def _confirmed_by_screen() -> bool:
    text = re.sub(r"\s+", " ", _screen_text().lower())
    return "message sent" in text or "your message has been sent" in text


def send_gmail(to: str, subject: str, body: str, app: str = "", allow_send: bool = True) -> dict:
    """Open a prefilled Gmail compose and (optionally) really send it.

    Returns `sent: True` only when Gmail's own UI confirmed the send,
    `sent: False` when the window is still open, and `sent: None` when the
    action could not be attempted (for example the user is signed out).
    """
    app = _browser_app(app) if app else ""
    url = _compose_url(to, subject, body)
    page = _goto(url, "mail.google.com", app,
                 prefer=["tf=cm", "view=cm", "fs=1&to=", "/mail/u/"])
    if not page.get("ok"):
        return {"ok": False, "sent": None, "needs_login": page.get("needs_login", False),
                "url": page.get("url", ""), "message": page.get("message", "Could not open Gmail.")}

    app = page.get("app") or _browser_app()

    time.sleep(STEP_PAUSE)
    _activate(app)
    time.sleep(0.4)

    if not allow_send:
        return {"ok": True, "sent": False, "draft_open": True, "url": page["url"],
                "message": f"Opened a Gmail draft to {to}. Review it and press Send when you are ready."}

    # Confirm the recipient/subject actually made it into the compose window.
    visible = _screen_text()
    visible_lower = visible.lower()
    looks_ready = (to.lower() in visible_lower or subject[:24].lower() in visible_lower
                   or "new message" in visible_lower or "compose" in visible_lower)
    if not looks_ready and not visible:
        return {"ok": True, "sent": False, "draft_open": True, "url": page["url"],
                "message": (f"I opened Gmail with the message to {to}, but I could not read the compose "
                            "window to confirm it. Review it and press Send.")}

    before_windows = _browser_window_count(app)

    # Gmail's documented shortcut sends from inside the compose window. The
    # prefilled compose URL puts focus there, so this is the fast path.
    controller.press_key("cmd+enter")

    def sent_signal():
        if _browser_window_count(app) < before_windows:
            return "window_closed"
        if _confirmed_by_screen():
            return "banner"
        return None

    signal = _wait_for(sent_signal, min(6.0, SEND_TIMEOUT))
    if not signal:
        # Focus or the shortcut may not have landed. Click the visible button.
        clicked = _click_send_button()
        if clicked.get("status") == "success":
            signal = _wait_for(sent_signal, SEND_TIMEOUT)

    if signal:
        return {"ok": True, "sent": True, "confirmed": True, "signal": signal, "url": page["url"],
                "message": f"Email sent to {to}, and Gmail confirmed it."}

    return {"ok": True, "sent": False, "confirmed": False, "url": page["url"], "draft_open": True,
            "message": (f"I opened Gmail and prepared the message to {to}, but I could not confirm it was "
                        "sent, so I am not going to claim it was. Review the window and press Send.")}


def open_gmail_draft(to: str, subject: str, body: str, app: str = "") -> dict:
    return send_gmail(to, subject, body, app=app, allow_send=False)


def _doc_id_from_url(url: str) -> str:
    match = re.search(r"/document/d/([A-Za-z0-9_-]+)", url or "")
    return match.group(1) if match else ""


def _sheet_id_from_url(url: str) -> str:
    match = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", url or "")
    return match.group(1) if match else ""


def _set_title_from_screen(default_title: str, title: str) -> dict:
    """Rename an Untitled Docs/Sheets file by clicking its visible title field."""
    result = {"renamed": False}
    matches = [m for m in ocr.find_text(default_title, limit=8)
               if m["text"].strip().lower() == default_title.lower()]
    if not matches:
        return result
    target = matches[0]
    controller.click(target["x"], target["y"])
    time.sleep(0.4)
    controller.press_key("cmd+a")
    time.sleep(0.15)
    typed = controller.type_text(title)
    time.sleep(0.2)
    controller.press_key("enter")
    result.update({"renamed": typed.get("status") == "success", "target": target})
    return result


def create_doc(title: str, text: str = "", app: str = "") -> dict:
    page = _goto("https://docs.new", "docs.google.com/document/d/", app)
    if not page.get("ok"):
        return {"ok": False, "needs_login": page.get("needs_login", False), "message": page.get("message", "")}
    app = page.get("app") or _browser_app()

    doc_id = _doc_id_from_url(page.get("url", ""))
    time.sleep(STEP_PAUSE + 1.2)
    _activate(app)
    time.sleep(0.4)

    rename = {"renamed": False}
    pasted = False
    if text:
        controller.clipboard_write(text)
        time.sleep(0.2)
        controller.press_key("cmd+v")
        time.sleep(0.6)
        pasted = True
    if title:
        rename = _set_title_from_screen("Untitled document", title)

    url = page.get("url", "")
    return {
        "ok": bool(doc_id),
        "created": bool(doc_id),
        "document_id": doc_id,
        "title": title,
        "title_set": bool(rename.get("renamed")),
        "text_pasted": bool(text and pasted),
        "url": url,
        "message": (f"Created a Google Doc in your browser{' and pasted the text' if text else ''}."
                    if doc_id else "The document did not finish loading, so I did not claim it was created."),
    }


def _rows_to_tsv(values: list) -> str:
    if not values:
        return ""
    lines = []
    for row in values:
        if isinstance(row, (list, tuple)):
            lines.append("\t".join("" if cell is None else str(cell) for cell in row))
        else:
            lines.append(str(row))
    return "\n".join(lines)


def create_sheet(title: str, values: Optional[list] = None, app: str = "") -> dict:
    page = _goto("https://sheets.new", "sheets.google.com/spreadsheets/d/", app)
    if not page.get("ok"):
        return {"ok": False, "needs_login": page.get("needs_login", False), "message": page.get("message", "")}
    app = page.get("app") or _browser_app()

    sheet_id = _sheet_id_from_url(page.get("url", ""))
    time.sleep(STEP_PAUSE + 1.2)
    _activate(app)
    time.sleep(0.4)

    tsv = _rows_to_tsv(values or [])
    pasted = False
    if tsv:
        controller.clipboard_write(tsv)
        time.sleep(0.2)
        controller.press_key("cmd+v")
        time.sleep(0.6)
        pasted = True
    rename = {"renamed": False}
    if title:
        rename = _set_title_from_screen("Untitled spreadsheet", title)

    url = page.get("url", "")
    return {
        "ok": bool(sheet_id),
        "created": bool(sheet_id),
        "spreadsheet_id": sheet_id,
        "title": title,
        "title_set": bool(rename.get("renamed")),
        "values_pasted": pasted,
        "rows": len(values or []),
        "url": url,
        "message": (f"Created a Google Sheet in your browser"
                    f"{f' and pasted {len(values or [])} row(s)' if pasted else ''}."
                    if sheet_id else "The spreadsheet did not finish loading, so I did not claim it was created."),
    }


def browser_status() -> dict:
    app = _browser_app()
    return {"browser": app, "tab": _active_tab(app),
            "screen_reader": os.path.exists(ocr.BIN)}
