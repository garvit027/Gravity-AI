"""Real macOS desktop control used by Gravity AI tools.

This wraps a small CoreGraphics helper for input injection plus AppleScript and
standard macOS command-line tools for the rest. It does not fake anything: if
Accessibility or Screen Recording is missing, the call returns a clear error and
the UI links straight to the relevant System Settings pane.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Optional

from backend import native_bridge

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(BASE_DIR, "backend", "macos_controller")
SRC = os.path.join(BASE_DIR, "backend", "macos_controller.c")
DATA_DIR = os.environ.get("GRAVITY_DATA_DIR", os.path.join(BASE_DIR, "data"))
SHOT_DIR = os.path.join(DATA_DIR, "screenshots")


class ComputerController:
    def __init__(self) -> None:
        self._ensure_binary()

    def _ensure_binary(self) -> None:
        needs_build = not os.path.exists(BIN)
        if not needs_build and os.path.exists(SRC):
            needs_build = os.path.getmtime(SRC) > os.path.getmtime(BIN)
        if not needs_build:
            return
        if not os.path.exists(SRC):
            return
        try:
            subprocess.run(
                ["clang", "-O2", SRC, "-framework", "ApplicationServices",
                 "-framework", "CoreGraphics", "-framework", "CoreFoundation", "-o", BIN],
                check=True, capture_output=True, timeout=60,
            )
            os.chmod(BIN, 0o755)
        except Exception as exc:  # noqa: BLE001
            print(f"[gravity] could not build native controller: {exc}")

    def _run(self, *args: str, timeout: float = 5) -> dict:
        self._ensure_binary()
        if not os.path.exists(BIN):
            return {"status": "error", "message": "Native controller is unavailable on this machine."}
        try:
            proc = subprocess.run([BIN, *args], capture_output=True, text=True, timeout=timeout)
            text = (proc.stdout or "").strip().splitlines()
            payload = text[-1] if text else ""
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                data = {"status": "error", "message": (proc.stderr or payload or "No response").strip()}
            if proc.returncode != 0 and "error" not in data:
                data["status"] = "error"
            return data
        except subprocess.TimeoutExpired:
            return {"status": "error", "message": "The action timed out."}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    # -- Permissions ------------------------------------------------------
    def check_permissions(self) -> dict:
        """Return TCC state for the process macOS will actually prompt about.

        In the native app the Swift shell is the signed process that owns the
        grants, so its live snapshot wins. When Gravity is started from a
        terminal, macOS attributes the grants to that terminal instead, and we
        say so honestly instead of showing a misleading "Gravity AI" label.
        """
        result = self._run("check_permissions", timeout=4)
        result.setdefault("accessibility", False)
        result.setdefault("screen_recording", False)
        result.setdefault("full_disk_access", False)
        result["automation"] = self._automation_allowed()
        result["microphone"] = None  # resolved in the browser / native app
        result["platform"] = "macos" if os.uname().sysname == "Darwin" else os.uname().sysname.lower()

        native = native_bridge.snapshot()
        if native:
            for key in ("accessibility", "screen_recording", "full_disk_access",
                        "automation", "microphone", "speech_recognition", "notifications"):
                if key in native:
                    result[key] = bool(native[key])
            result["native_app"] = True
            result["app_name"] = str(native.get("app_name") or "Gravity AI")
            result["app_path"] = str(native.get("app_path") or "")
            result["bundle_id"] = str(native.get("bundle_id") or "")
            result["native_checked_at"] = time.time()
        else:
            result["native_app"] = False
            result["app_name"] = self._host_app_name()
            result["app_path"] = ""
            result["bundle_id"] = os.environ.get("__CFBundleIdentifier", "")
            if os.environ.get("GRAVITY_PARENT_PID"):
                # The native shell is still booting; its first snapshot will
                # replace this within a second or two.
                result["app_name"] = "Gravity AI"
                result["native_app_starting"] = True
        return result

    @staticmethod
    def _host_app_name() -> str:
        """Name of the process macOS will show in System Settings in web mode."""
        program = os.environ.get("TERM_PROGRAM", "").strip()
        known = {
            "apple_terminal": "Terminal",
            "iterm.app": "iTerm",
            "vscode": "Visual Studio Code",
            "warpterminal": "Warp",
            "hyper": "Hyper",
            "wezterm": "WezTerm",
            "ghostty": "Ghostty",
        }
        if program.lower() in known:
            return known[program.lower()]
        bundle = os.environ.get("__CFBundleIdentifier", "")
        bundles = {
            "com.apple.Terminal": "Terminal",
            "com.googlecode.iterm2": "iTerm",
            "com.microsoft.VSCode": "Visual Studio Code",
            "dev.warp.Warp-Stable": "Warp",
            "com.github.wez.wezterm": "WezTerm",
        }
        if bundle in bundles:
            return bundles[bundle]
        return program or "the terminal that launched Gravity"

    def request_permissions(self) -> dict:
        return self._run("request_permissions", timeout=8)

    def open_permission_pane(self, pane: str) -> dict:
        return self._run("open_pane", pane, timeout=5)

    def _automation_allowed(self) -> bool:
        script = 'tell application "System Events" to get name of first application process whose frontmost is true'
        try:
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3)
            return proc.returncode == 0
        except Exception:  # noqa: BLE001
            return False

    # -- Mouse / keyboard -------------------------------------------------
    def mouse_position(self) -> dict:
        return self._run("get_mouse", timeout=3)

    def screen_size(self) -> dict:
        return self._run("screen_size", timeout=3)

    def displays(self) -> list[dict]:
        result = self._run("displays", timeout=3)
        return result.get("displays") or []

    def move_mouse(self, x: float, y: float) -> dict:
        if not self.check_permissions().get("accessibility"):
            return self._need_accessibility()
        return self._run("move_mouse", str(float(x)), str(float(y)))

    def click(self, x: float, y: float, button: str = "left", clicks: int = 1) -> dict:
        if not self.check_permissions().get("accessibility"):
            return self._need_accessibility()
        if button == "right":
            return self._run("right_click", str(float(x)), str(float(y)))
        if clicks >= 2:
            return self._run("double_click", str(float(x)), str(float(y)))
        return self._run("click", str(float(x)), str(float(y)))

    def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict:
        if not self.check_permissions().get("accessibility"):
            return self._need_accessibility()
        return self._run("drag", str(float(x1)), str(float(y1)), str(float(x2)), str(float(y2)), timeout=8)

    def scroll(self, amount: int) -> dict:
        if not self.check_permissions().get("accessibility"):
            return self._need_accessibility()
        return self._run("scroll", str(int(amount)))

    def type_text(self, text: str) -> dict:
        if not text:
            return {"status": "error", "message": "No text to type."}
        if not self.check_permissions().get("accessibility"):
            return self._need_accessibility()
        return self._run("type", text, timeout=30)

    def press_key(self, key: str) -> dict:
        if not self.check_permissions().get("accessibility"):
            return self._need_accessibility()
        return self._run("press_key", key, timeout=5)

    # -- Screen -----------------------------------------------------------
    def screenshot(self, main: bool = False, display: Optional[int] = None) -> dict:
        if not self.check_permissions().get("screen_recording"):
            return {
                "status": "permission_required",
                "permission": "screen_recording",
                "message": "Grant Screen Recording to Gravity AI, then take the screenshot again.",
            }
        os.makedirs(SHOT_DIR, exist_ok=True)
        suffix = f"-d{display}" if display else ""
        path = os.path.join(SHOT_DIR, f"screen-{int(time.time() * 1000)}{suffix}.png")
        try:
            args = ["/usr/sbin/screencapture", "-x", "-t", "png"]
            if display is not None:
                # screencapture numbers displays from 1 and follows the same
                # active-display list the native helper reports.
                args.extend(["-D", str(int(display))])
            elif main:
                args.append("-m")
            args.append(path)
            proc = subprocess.run(args, capture_output=True, text=True, timeout=15)
            if proc.returncode != 0 or not os.path.exists(path) or os.path.getsize(path) == 0:
                return {"status": "error", "message": (proc.stderr or "Screen capture failed").strip()}
            return {"status": "success", "path": path, "size": os.path.getsize(path)}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    # -- Apps, clipboard, notifications ----------------------------------
    def open_app(self, name: str) -> dict:
        name = (name or "").strip()
        if not name:
            return {"status": "error", "message": "No app name provided."}
        try:
            proc = subprocess.run(["open", "-a", name], capture_output=True, text=True, timeout=10)
            if proc.returncode != 0:
                return {"status": "error", "message": (proc.stderr or f"{name} was not found").strip()}
            return {"status": "success", "app": name}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    def open_url(self, url: str) -> dict:
        if not (url.startswith("http://") or url.startswith("https://")):
            return {"status": "error", "message": "Only http(s) URLs can be opened."}
        try:
            proc = subprocess.run(["open", url], capture_output=True, text=True, timeout=10)
            if proc.returncode != 0:
                return {"status": "error", "message": (proc.stderr or "Could not open URL").strip()}
            return {"status": "success", "url": url}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    def active_window(self) -> dict:
        script = """
        tell application "System Events"
            set frontApp to name of first application process whose frontmost is true
            set windowTitle to ""
            try
                tell process frontApp to set windowTitle to name of front window
            end try
            return frontApp & ":::" & windowTitle
        end tell
        """
        try:
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=4)
            if proc.returncode == 0:
                parts = proc.stdout.strip().split(":::", 1)
                return {"app_name": parts[0], "window_title": parts[1] if len(parts) > 1 else ""}
        except Exception:  # noqa: BLE001
            pass
        return {"app_name": "Unknown", "window_title": ""}

    def clipboard_read(self) -> dict:
        try:
            proc = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3)
            return {"status": "success", "text": proc.stdout[:20000]}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    def clipboard_write(self, text: str) -> dict:
        try:
            subprocess.run(["pbcopy"], input=text, text=True, timeout=3, check=True)
            return {"status": "success", "length": len(text)}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    def notify(self, title: str, message: str) -> dict:
        safe_title = (title or "Gravity AI").replace('"', '\\"')
        safe_message = (message or "").replace('"', '\\"')
        script = f'display notification "{safe_message}" with title "{safe_title}" sound name "Glass"'
        try:
            subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5)
            return {"status": "success", "title": title, "message": message}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    def run_shortcut(self, name: str) -> dict:
        try:
            proc = subprocess.run(["shortcuts", "run", name], capture_output=True, text=True, timeout=60)
            if proc.returncode != 0:
                return {"status": "error", "message": (proc.stderr or "Shortcut failed").strip()}
            return {"status": "success", "shortcut": name, "output": proc.stdout.strip()[:2000]}
        except FileNotFoundError:
            return {"status": "error", "message": "The Shortcuts command line tool is unavailable."}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    def open_file(self, path: str) -> dict:
        if not path or not os.path.exists(path):
            return {"status": "error", "message": "File not found."}
        try:
            subprocess.run(["open", path], capture_output=True, text=True, timeout=10)
            return {"status": "success", "path": path}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    @staticmethod
    def _need_accessibility() -> dict:
        return {
            "status": "permission_required",
            "permission": "accessibility",
            "message": "Grant Accessibility to Gravity AI to control the mouse and keyboard.",
        }


controller = ComputerController()
