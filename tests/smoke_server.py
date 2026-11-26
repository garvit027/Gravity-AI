#!/usr/bin/env python3
"""End-to-end HTTP smoke test against a real Gravity server.

Runs a throwaway data directory and a throwaway Keychain service, registers
real accounts, sends the benchmark command through the local rules engine, and
checks that records are real and isolated per user. No network LLM calls.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
SERVICE = f"ai.gravity.smoke.{os.getpid()}"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(base: str, proc: subprocess.Popen) -> None:
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"server exited early (code {proc.returncode})")
        try:
            if httpx.get(f"{base}/api/health", timeout=1).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise SystemExit("server did not become healthy in 30s")


class Client:
    def __init__(self, base: str):
        self.http = httpx.Client(base_url=base, timeout=30)
        self.token = ""

    def call(self, method: str, path: str, body=None):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        response = self.http.request(method, path, json=body, headers=headers)
        data = response.json() if "application/json" in response.headers.get("content-type", "") else response.text
        return response.status_code, data

    def register(self, name: str, email: str) -> dict:
        status, data = self.call("POST", "/api/auth/register",
                                 {"name": name, "email": email, "password": "correct horse battery"})
        assert status == 200, (status, data)
        self.token = data["token"]
        return data["user"]


def keychain_cleanup(data_dir: Path) -> None:
    install_path = data_dir / ".install_id"
    if not install_path.exists():
        return
    install_id = install_path.read_text().strip()
    keys = [
        "openai_api_key", "anthropic_api_key", "gemini_api_key", "openrouter_api_key",
        "elevenlabs_api_key", "smtp_password", "google_client_secret",
        "google_workspace_token", "google_cloud_token", "chatgpt_oauth", "chatgpt_host_id",
    ]
    for user_id in range(0, 4):
        for key in keys:
            account = f"install:{install_id}:user:{user_id}:{key}"
            subprocess.run(
                ["/usr/bin/security", "delete-generic-password", "-a", account, "-s", SERVICE],
                capture_output=True,
            )


def main() -> int:
    temp = tempfile.TemporaryDirectory(prefix="gravity-smoke-")
    data_dir = Path(temp.name)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "GRAVITY_DATA_DIR": str(data_dir),
        "GRAVITY_KEYCHAIN_SERVICE": SERVICE,
        "GRAVITY_DISABLE_ENV_FILES": "1",
    }
    env.pop("GEMINI_API_KEY", None)
    for name in (
        "GRAVITY_GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_ID",
        "GRAVITY_GOOGLE_CLIENT_SECRET", "GOOGLE_CLIENT_SECRET",
        "GRAVITY_GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT", "GCLOUD_PROJECT",
        "GRAVITY_GOOGLE_CREDENTIALS", "GRAVITY_GOOGLE_OAUTH_CLIENT", "GOOGLE_OAUTH_CLIENT_JSON",
    ):
        env.pop(name, None)
    log = open(data_dir / "server.log", "wb")
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        wait_for(base, proc)
        checks = []

        def check(name, condition, detail=""):
            checks.append((name, bool(condition), detail))
            print(f"{'PASS' if condition else 'FAIL'}  {name}{('  — ' + str(detail)) if detail and not condition else ''}")

        health = httpx.get(f"{base}/api/health").json()
        check("health", health.get("ok") is True and health.get("app") == "Gravity AI")

        alice = Client(base)
        user_a = alice.register("Alice", f"alice-{os.getpid()}@example.com")
        check("register returns a real user", user_a["id"] > 0 and user_a["email"].startswith("alice-"))

        status, result = alice.call("POST", "/api/command", {
            "text": "Spent 250 rupees on lunch and remind me to submit the form on Friday.",
            "source": "text",
        })
        tools = [action.get("tool") for action in result.get("actions", [])]
        check("benchmark command succeeded", status == 200 and result.get("ok") is not False, status)
        check("benchmark runs log_expense", "log_expense" in tools, tools)
        check("benchmark runs create_task", "create_task" in tools, tools)
        check("benchmark reply is not empty", bool((result.get("reply") or "").strip()), result.get("reply"))

        _, expenses = alice.call("GET", "/api/expenses")
        rows = expenses.get("items", [])
        check("expense row is real", len(rows) == 1 and float(rows[0]["amount"]) == 250.0
              and "lunch" in rows[0]["title"].lower(), rows)
        _, tasks = alice.call("GET", "/api/tasks")
        task_rows = tasks.get("items", [])
        check("task row is real", len(task_rows) == 1 and "submit the form" in task_rows[0]["title"].lower(),
              task_rows)

        bob = Client(base)
        bob.register("Bob", f"bob-{os.getpid()}@example.com")
        _, bob_expenses = bob.call("GET", "/api/expenses")
        bob_rows = bob_expenses.get("items", [])
        check("second user cannot see first user's records", len(bob_rows) == 0, bob_rows)

        status, live = alice.call("GET", "/api/progress")
        check("live progress endpoint", status == 200 and isinstance(live.get("events"), list)
              and "confirmation" in live and "plan" in live, live)

        status, pending = alice.call("GET", "/api/confirmation")
        check("confirmation status is honest", status == 200 and pending.get("pending") is False, pending)

        status, watch = alice.call("GET", "/api/screen/watch")
        check("screen watch status is honest", status == 200 and watch.get("running") is False, watch)

        status, screen_vision = alice.call("POST", "/api/screen/vision", {"prompt": "What is on screen?"})
        check("screen vision reports an honest setup/capture state",
              status == 200 and screen_vision.get("ok") is False
              and screen_vision.get("status") in {
                  "needs_setup", "permission_required", "screen_error", "screenshot_failed"
              }, screen_vision)

        status, settings = alice.call("GET", "/api/settings")
        check("settings payload", status == 200 and settings["values"]["provider"] == "local")
        check("effective provider is reported", settings.get("effective_provider") == "local", settings.get("effective_provider"))
        check("connections payload lists three accounts",
              set(settings["connections"]) == {"google_workspace", "google_cloud", "chatgpt"},
              list(settings.get("connections", {})))

        status, legacy = alice.call("PUT", "/api/settings", {"values": {
            "provider": "openai", "model": "gpt-4o-mini",
        }})
        legacy_status = legacy.get("provider", {})
        check("legacy API-key provider is not selected",
              status == 200 and legacy_status.get("provider") == "local"
              and legacy_status.get("auto_switched") is True
              and legacy.get("effective_provider") == "local", legacy_status)
        status, models = alice.call("GET", "/api/settings/models")
        check("legacy key is ignored for model listing",
              status == 200 and models.get("models") == [], models)
        alice.call("PUT", "/api/settings", {"values": {"provider": "local", "model": ""}})

        status, conns = alice.call("GET", "/api/connections")
        uris = conns.get("redirect_uris", {})
        check("redirect URIs use the running port",
              all(uri.startswith(f"http://127.0.0.1:{port}/api/connections/callback/") for uri in uris.values())
              and len(uris) == 3, uris)

        status, denied = alice.call("POST", "/api/connections/google_workspace/start", {})
        check("google connect honestly needs a client", status == 400 and "OAuth client" in str(denied), (status, denied))

        status, saved = alice.call("PUT", "/api/settings", {"values": {
            "google_client_id": "smoke.apps.googleusercontent.com",
            "google_cloud_project": "gravity-smoke",
        }, "secrets": {"google_client_secret": "smoke-secret"}})
        check("google client saves without leaking the secret",
              status == 200 and saved["google_client"]["configured"] is True
              and "smoke-secret" not in json.dumps(saved)
              and "client_id" not in saved["google_client"], status)

        status, started = alice.call("POST", "/api/connections/google_workspace/start", {})
        check("google authorization URL is real",
              status == 200 and started["auth_url"].startswith("https://accounts.google.com/")
              and "code_challenge=" in started["auth_url"], status)

        status, callback = alice.call("GET", "/api/connections/callback/google_workspace?state=bogus&code=x")
        check("invalid OAuth state is rejected", status == 400 and "invalid or has already been used" in str(callback),
              status)

        status, chatgpt = alice.call("POST", "/api/connections/chatgpt/start", {})
        check("chatgpt sign-in uses the documented OSS flow",
              status == 200 and "client_id=dynamic_agent_client" in chatgpt["auth_url"]
              and "ext_agent_host_id=" in chatgpt["auth_url"]
              and "chatgpt.tokens.use.direct" in chatgpt["auth_url"], status)

        status, chatgpt_status = alice.call("GET", "/api/connections")
        check("chatgpt starts disconnected", chatgpt_status["connections"]["chatgpt"]["connected"] is False)

        status, gmail = alice.call("POST", "/api/command", {
            "text": "search my email for invoices", "source": "text",
        })
        gmail_actions = gmail.get("actions", [])
        check("gmail search does not fake success",
              status == 200 and gmail_actions and gmail_actions[0]["ok"] is False
              and gmail_actions[0].get("needs_setup") == "browser_bridge"
              and "browser extension" in str(gmail_actions[0].get("message", "")),
              gmail_actions)

        status, permissions = alice.call("GET", "/api/permissions")
        check("permissions payload is honest in web mode",
              status == 200 and permissions.get("native_app") is False, permissions)

        status, models = alice.call("GET", "/api/settings/models")
        check("model listing responds", status == 200 and "models" in models, status)

        status, _ = alice.call("DELETE", "/api/auth/account", {"password": "correct horse battery"})
        check("account deletion works", status == 200, status)
        status, _ = bob.call("DELETE", "/api/auth/account", {"password": "correct horse battery"})
        check("second account deletion works", status == 200, status)

        failures = [name for name, ok, _ in checks if not ok]
        print(f"\n{len(checks) - len(failures)}/{len(checks)} checks passed")
        return 1 if failures else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        keychain_cleanup(data_dir)
        temp.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
