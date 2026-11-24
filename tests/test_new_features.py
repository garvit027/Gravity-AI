"""Tests for confirmations, natural-language routines, visible progress and screen AI.

Everything here runs offline against a throwaway SQLite database. macOS screen
capture and third-party APIs are never called.
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from unittest import mock

from backend import (calendar_check, conversation, db, guard, integrations, planner,
                     progress, routines, screen_presence, tools)
from backend.tools import ToolContext


class NewFeatureBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.patch = mock.patch.multiple(
            db, DATA_DIR=self.temp.name, DB_PATH=os.path.join(self.temp.name, "gravity.db")
        )
        self.patch.start()
        self.addCleanup(self.patch.stop)
        db.init_db()
        self.user = db.create_user("features@example.com", "correct horse battery", "Features")["user"]
        self.uid = self.user["id"]
        self.ctx = ToolContext(user_id=self.uid, transcript="", source="ui", settings={})

    def tearDown(self):
        db.clear_confirmation(self.uid)
        db.clear_pending_action(self.uid)
        progress.clear(self.uid)


class ConfirmationTests(NewFeatureBase):
    def test_destructive_tool_waits_then_runs_once(self):
        blocked = guard.evaluate("send_email", {"to": "mom@example.com", "subject": "Hi"}, self.ctx)
        self.assertEqual(blocked["status"], "needs_confirmation")
        self.assertFalse(blocked["ok"])
        self.assertIn("Nothing has been sent", blocked["message"])
        self.assertTrue(guard.pending(self.uid))

        calls = []

        def fake(name, args, ctx):
            calls.append((name, args))
            return {"ok": True, "message": "Email sent."}

        with mock.patch.object(conversation, "execute_tool", fake):
            done = conversation.handle_pending(self.ctx, "Confirm")
        self.assertTrue(done["handled"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][1]["confirmed"])
        self.assertIsNone(guard.pending(self.uid))

    def test_cancel_sends_nothing(self):
        guard.evaluate("send_email", {"to": "mom@example.com"}, self.ctx)
        with mock.patch.object(conversation, "execute_tool", side_effect=AssertionError("sent")):
            reply = conversation.handle_pending(self.ctx, "cancel")
        self.assertIn("Nothing was sent", reply["reply"])
        self.assertIsNone(guard.pending(self.uid))

    def test_routine_sources_skip_spoken_gate(self):
        ctx = ToolContext(user_id=self.uid, transcript="", source="routine", settings={})
        self.assertIsNone(guard.evaluate("send_email", {"to": "mom@example.com"}, ctx))

    def test_confirmation_flag_skips_gate(self):
        self.assertIsNone(guard.evaluate("send_email", {"to": "a@b.com", "confirmed": True}, self.ctx))

    def test_execute_tool_wiring_blocks_before_any_send(self):
        with mock.patch("backend.tools._tool_send_email", side_effect=AssertionError("sent")):
            result = tools.execute_tool("send_email", {"to": "mom@example.com"}, self.ctx)
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertTrue(any(event.get("stage") == "confirm" for event in progress.recent(self.uid)))


class RoutineDraftTests(NewFeatureBase):
    def test_spoken_routine_becomes_a_real_step(self):
        draft = routines.parse_request("every 6pm send good morning to mamma")
        self.assertIsNotNone(draft)
        self.assertIn("6:00 PM", draft["schedule"])
        self.assertEqual(draft["steps"][0]["tool"], "run_integration")
        self.assertEqual(draft["steps"][0]["args"]["to"], "mamma")
        self.assertEqual(draft["steps"][0]["args"]["message"], "good morning")
        self.assertTrue(draft["next_run"])

    def test_email_routine_never_invents_address(self):
        self.assertIsNone(routines.parse_request("every morning email mamma"))
        draft = routines.parse_request("every morning email mamma@example.com about the report")
        self.assertEqual(draft["steps"][0]["tool"], "send_email")
        self.assertEqual(draft["steps"][0]["args"]["to"], "mamma@example.com")

    def test_draft_is_saved_only_after_approval(self):
        started = conversation.maybe_start_routine(
            self.ctx, "every 6pm send good morning to mamma"
        )
        self.assertIn("create it", started["reply"].lower())
        before = db.list_routines(self.uid)
        saved = conversation.handle_pending(self.ctx, "create it")
        self.assertIn("created", saved["reply"].lower())
        after = db.list_routines(self.uid)
        self.assertEqual(len(after), len(before) + 1)


class ProgressTests(NewFeatureBase):
    def test_events_are_per_user_and_plans_track_steps(self):
        other = db.create_user("other@example.com", "correct horse battery", "Other")["user"]
        baseline = len(progress.recent(self.uid))
        progress.publish_plan(self.uid, [
            {"tool": "send_email", "label": "Send email", "destructive": True},
            {"tool": "create_task", "label": "Create task"},
        ], source="voice")
        progress.publish(self.uid, "tool", "send_email", status="done")
        self.assertEqual(len(progress.recent(self.uid)), baseline + 2)
        self.assertEqual(progress.recent(other["id"]), [])
        plan = progress.plan(self.uid)
        self.assertEqual(len(plan["steps"]), 2)
        self.assertTrue(plan["steps"][0]["destructive"])

    def test_planner_only_returns_plans_for_compound_requests(self):
        self.assertEqual(planner.plan_for("spent 250 on lunch"), [])
        steps = planner.plan_for("email the report to boss and then create a calendar event at 5pm")
        self.assertEqual(len(steps), 2)
        self.assertTrue(steps[0]["destructive"])


class CalendarConflictTests(NewFeatureBase):
    def test_real_overlap_blocks_and_override_retries(self):
        db.add_event(self.uid, "Dentist", "2026-11-25T10:00:00", "2026-11-25T11:00:00")
        with mock.patch("backend.oauth_google.access_token_silent", return_value=""):
            clashes = calendar_check.conflicts(self.uid, "2026-11-25T10:30:00", "2026-11-25T11:30:00")
        self.assertEqual(len(clashes), 1)
        self.assertEqual(clashes[0]["title"], "Dentist")
        self.assertEqual(calendar_check.conflicts(self.uid, "2026-11-25T12:00:00", "2026-11-25T13:00:00"), [])
        self.assertIn("book anyway", calendar_check.message_for(clashes, "Standup"))

    def test_create_event_wiring_blocks_on_conflict(self):
        clash = [{"title": "Dentist", "start": "2026-11-25T10:00:00", "source": "local"}]
        with mock.patch.object(calendar_check, "conflicts", return_value=clash), \
                mock.patch("backend.tools._tool_create_calendar_event", side_effect=AssertionError("created")):
            result = tools.execute_tool("create_calendar_event", {
                "title": "Standup", "starts_at": "2026-11-25T10:30:00",
            }, self.ctx)
        self.assertEqual(result["status"], "calendar_conflict")
        self.assertTrue(guard.pending(self.uid) is None or db.get_pending_action(self.uid)["kind"] == "calendar_override")

    def test_book_anyway_override_creates_once_with_flags(self):
        db.set_pending_action(self.uid, {"kind": "calendar_override", "args": {
            "title": "Standup", "starts_at": "2026-11-25T10:30:00",
        }, "created_at": time.time()})
        with mock.patch("backend.conversation.execute_tool", wraps=tools.execute_tool) as run_tool, \
                mock.patch("backend.tools.knowledge_store.write_event_ics", return_value="/tmp/standup.ics"), \
                mock.patch("backend.tools.db.add_event", return_value={
                    "id": 1, "title": "Standup", "starts_at": "2026-11-25T10:30:00",
                    "ends_at": "2026-11-25T11:30:00",
                }), \
                mock.patch("backend.tools.workspace_browser.available", return_value=False), \
                mock.patch("backend.tools._google_workspace_ready", return_value=False):
            reply = conversation.handle_pending(self.ctx, "book anyway")
        self.assertTrue(reply["actions"][0]["ok"])
        sent_args = run_tool.call_args.args[1]
        self.assertTrue(sent_args["ignore_conflict"])
        self.assertTrue(sent_args["confirmed"])
        self.assertIsNone(db.get_pending_action(self.uid))


class IntegrationActionTests(NewFeatureBase):
    def test_new_actions_exist_and_report_missing_tokens(self):
        for service, action in (("notion", "create_task"), ("github", "create_pull"),
                                ("linear", "list_teams")):
            self.assertIn(action, {
                "notion": integrations.SERVICES["notion"]["actions"],
                "github": integrations.SERVICES["github"]["actions"],
                "linear": integrations.SERVICES["linear"]["actions"],
            }[service])
            with mock.patch("backend.integrations.has_secret", return_value=False):
                result = integrations.run(self.uid, service, action, {})
            self.assertFalse(result["ok"])
            self.assertEqual(result["status"], "needs_setup")


class ScreenPresenceTests(NewFeatureBase):
    def test_invoice_candidates_prefer_labelled_total(self):
        text = "Subtotal 1,000.00\nTax 90.00\nGrand total ₹1,090.00"
        candidates = screen_presence.invoice_candidates(text)
        self.assertTrue(candidates)
        self.assertIn("total", candidates[0]["line"].lower())
        self.assertEqual(candidates[0]["currency"], "INR")

    def test_translation_without_model_reports_needs_setup(self):
        with mock.patch("backend.screen_presence.snapshot", return_value={
            "ok": True, "text": "Hello world", "lines": ["Hello world"], "screenshot": "",
        }), mock.patch("backend.oauth_openai.access_token", return_value=""), \
                mock.patch("backend.oauth_google.access_token_silent", return_value=""):
            result = screen_presence.translate_screen(self.uid, "hi")
        self.assertEqual(result["status"], "needs_setup")
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
