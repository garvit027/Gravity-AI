"""Background reminder delivery.

Tasks and calendar events store a real due time. A daemon thread wakes up on a
short interval, finds anything that has come due and has not fired yet, posts a
real macOS notification, and marks it delivered. The same code path is used by
the HTTP endpoint and by tests, so nothing depends on the UI being open.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Optional

from backend import db
from backend.computer_control import controller


class ReminderScheduler:
    def __init__(self, interval: float = 20.0) -> None:
        self.interval = max(5.0, float(interval))
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.last_run: Optional[str] = None
        self.fired_total = 0

    def start(self) -> None:
        if os.environ.get("GRAVITY_DISABLE_REMINDERS", "").lower() in {"1", "true", "yes"}:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="gravity-reminders", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:  # noqa: BLE001
                print(f"[gravity] reminder sweep failed: {exc}")
            self._stop.wait(self.interval)

    def run_once(self, now_iso: Optional[str] = None) -> list[dict]:
        """Deliver every due reminder once and return what fired."""
        with self._lock:
            due = db.due_reminders(now_iso)
            fired: list[dict] = []
            for item in due:
                title = str(item.get("title") or "Reminder").strip()
                kind = "Event" if item.get("kind") == "event" else "Reminder"
                message = f"{title} is due now." if kind == "Reminder" else f"{title} starts now."
                result = controller.notify(f"Gravity AI · {kind}", message)
                # Mark it even if the notification is blocked so we do not spam
                # the same reminder every interval.
                db.mark_reminder_notified(str(item.get("kind") or "task"), int(item["id"]))
                fired.append({**item, "notified": result.get("status") == "success",
                              "message": message})
                self.fired_total += 1
            self.last_run = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            return fired


scheduler = ReminderScheduler()
