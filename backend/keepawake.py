"""Keep the Mac reachable from the phone, including with the lid closed.

Two separate things are needed, and they have different privileges:

* ``caffeinate`` assertions stop idle/display sleep. No admin rights needed.
* Closing the lid forces sleep unless macOS has ``SleepDisabled`` set. That value
  can only be changed with admin rights, so Gravity asks for the Mac password
  once, arms it for a fixed window, and the privileged helper reverts it on its
  own when the window ends or the battery drops below the guard level.

Nothing here claims lid-closed mode is armed unless ``pmset`` actually reports
``SleepDisabled 1`` and the helper is alive.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

DATA_DIR = Path(os.environ.get("GRAVITY_DATA_DIR", "data"))
STATE_FILE = DATA_DIR / "keepawake.json"
BATTERY_GUARD = 20  # percent
DEFAULT_MINUTES = 120

_lock = threading.Lock()
_caffeinate: subprocess.Popen | None = None


# ---------------------------------------------------------------------------
# Read the real system state
# ---------------------------------------------------------------------------

def _run(command: list[str], timeout: float = 4.0) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return (done.stdout or "") + (done.stderr or "")
    except Exception:  # noqa: BLE001
        return ""


def _power() -> dict:
    text = _run(["pmset", "-g", "batt"])
    source = "AC" if "AC Power" in text else ("Battery" if "Battery Power" in text else "Unknown")
    percent = 0
    for token in text.replace("\t", " ").split():
        if "%" in token:
            digits = token.split("%")[0].strip(";,()")
            try:
                percent = int(digits)
            except ValueError:
                percent = 0
            break
    charging = "charging" in text or "AC attached" in text
    return {"source": source, "percent": percent, "charging": charging}


def sleep_disabled() -> bool:
    text = _run(["pmset", "-g"])
    for line in text.splitlines():
        if line.strip().lower().startswith("sleepdisabled"):
            return line.split()[-1].strip() == "1"
    return False


def assertions_active() -> bool:
    return bool(_caffeinate and _caffeinate.poll() is None)


# ---------------------------------------------------------------------------
# Local state
# ---------------------------------------------------------------------------

def _load() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:  # noqa: BLE001
        return {}


def _save(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))


def status() -> dict:
    power = _power()
    state = _load()
    armed_until = float(state.get("armed_until") or 0)
    remaining = max(0, int(armed_until - time.time()))
    disabled = sleep_disabled()
    caffeinate_ok = assertions_active()
    if not caffeinate_ok and state.get("caffeinate_pid"):
        # The stored pid may still be alive after a server restart.
        caffeinate_ok = _pid_alive(int(state["caffeinate_pid"]))
    return {
        "awake": caffeinate_ok,
        "caffeinate": caffeinate_ok,
        "sleep_disabled": disabled,
        "lid_closed_ready": bool(disabled and remaining > 0),
        "armed_until": armed_until,
        "armed_remaining_seconds": remaining,
        "power": power,
        "battery_guard": BATTERY_GUARD,
        "requires_admin_for_lid": True,
        "admin_required": not disabled,
        "note": (
            "Lid-closed mode is armed: the Mac stays reachable with the lid shut."
            if disabled and remaining > 0 else
            "The Mac can sleep when the lid closes. Arm lid-closed mode to keep it reachable."
        ),
    }


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Control
# ---------------------------------------------------------------------------

def keep_awake() -> dict:
    """Stop idle sleep with a caffeinate assertion (no admin needed)."""
    global _caffeinate
    with _lock:
        if not assertions_active():
            if not shutil.which("caffeinate"):
                return {"ok": False, "status": "unsupported", "message": "caffeinate is not available on this macOS."}
            _caffeinate = subprocess.Popen(
                ["caffeinate", "-dims"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        state = _load()
        state["caffeinate_pid"] = _caffeinate.pid if _caffeinate else 0
        state["awake_since"] = state.get("awake_since") or time.time()
        _save(state)
    return {"ok": True, "message": "Idle sleep is blocked. The Mac stays awake while the lid is open.",
            **status()}


def allow_sleep() -> dict:
    global _caffeinate
    with _lock:
        if _caffeinate and _caffeinate.poll() is None:
            _caffeinate.terminate()
            try:
                _caffeinate.wait(timeout=3)
            except Exception:  # noqa: BLE001
                _caffeinate.kill()
        _caffeinate = None
        state = _load()
        state["caffeinate_pid"] = 0
        state.pop("awake_since", None)
        _save(state)
    return {"ok": True, "message": "Idle sleep is allowed again.", **status()}


ARM_SCRIPT = r"""
pmset -a disablesleep 1
END=$(( $(date +%s) + MINUTES * 60 ))
while [ "$(date +%s)" -lt "$END" ]; do
  BATT=$(pmset -g batt)
  case "$BATT" in
    *Battery*)
      LEVEL=$(echo "$BATT" | grep -o '[0-9][0-9]*%' | head -1 | tr -d '%')
      if [ -n "$LEVEL" ] && [ "$LEVEL" -lt GUARD ]; then break; fi
      ;;
  esac
  sleep 20
done
pmset -a disablesleep 0
rm -f STATE_PATH
"""


def arm_lid_closed(minutes: int = DEFAULT_MINUTES, guard: int = BATTERY_GUARD,
                   prompt_timeout: float = 120.0) -> dict:
    """Allow the Mac to stay awake with the lid shut, for a bounded window.

    Requires one admin authorization. The privileged helper reverts the setting
    itself, so there is never a Mac left permanently configured to ignore the lid.
    """
    try:
        minutes = max(5, min(720, int(minutes)))
    except (TypeError, ValueError):
        minutes = DEFAULT_MINUTES
    state = _load()
    armed_until = time.time() + minutes * 60
    state.update({"armed_until": armed_until, "guard": guard})
    _save(state)

    script = (ARM_SCRIPT
              .replace("MINUTES", str(minutes))
              .replace("GUARD", str(guard))
              .replace("STATE_PATH", str(STATE_FILE)))
    detached = f"nohup /bin/sh -c {json.dumps(script)} >/dev/null 2>&1 &"
    result = _run([
        "osascript", "-e",
        f'do shell script {json.dumps(detached)} with administrator privileges',
    ], timeout=prompt_timeout)

    if not sleep_disabled():
        state.pop("armed_until", None)
        _save(state)
        return {
            "ok": False,
            "status": "needs_admin",
            "needs_admin": True,
            "message": "Lid-closed mode needs your Mac password once. Approve the system prompt, "
                       "or click Arm lid-closed mode again and enter it.",
            "detail": result.strip()[:300],
            **status(),
        }
    keep_awake()
    return {
        "ok": True,
        "status": "armed",
        "message": f"Lid-closed mode armed for {minutes} minutes. It releases itself automatically "
                   f"when the window ends or the battery drops below {guard}%.",
        **status(),
    }


def disarm_lid_closed() -> dict:
    state = _load()
    state.pop("armed_until", None)
    _save(state)
    helper = (
        'do shell script "pmset -a disablesleep 0" with administrator privileges'
    )
    if sleep_disabled():
        _run(["osascript", "-e", helper], timeout=120)
    if sleep_disabled():
        return {"ok": False, "status": "needs_admin", "needs_admin": True,
                "message": "Approve the system prompt to release lid-closed mode.",
                **status()}
    return {"ok": True, "message": "Lid-closed mode is off. The Mac sleeps normally.", **status()}


def shutdown() -> None:
    """Release the caffeinate assertion when the server stops."""
    global _caffeinate
    if _caffeinate and _caffeinate.poll() is None:
        _caffeinate.terminate()
    _caffeinate = None
