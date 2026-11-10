"""Tests for durable memory, conversational slot filling and reminders.

These run entirely offline against a throwaway SQLite database. The browser
and macOS layers are mocked where a test needs to observe an action.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

from backend import conversation, db, llm, remote
from backend.tools import ToolContext


class FeatureTestBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.patch = mock.patch.multiple(
            db, DATA_DIR=self.temp.name, DB_PATH=os.path.join(self.temp.name, "gravity.db")
        )
        self.patch.start()
        self.addCleanup(self.patch.stop)
        db.init_db()
        self.user = db.create_user("garvit@example.com", "correct horse battery", "Garvit")["user"]
        self.ctx = ToolContext(user_id=self.user["id"], transcript="", source="test", settings={})

    def tearDown(self):
        db.clear_memories(self.user["id"])
        db.clear_pending_action(self.user["id"])


class MemoryTests(FeatureTestBase):
    def test_memory_roundtrip_and_search(self):
        row = db.add_memory(self.user["id"], "I prefer meetings before noon", "work")
        self.assertEqual(row["content"], "I prefer meetings before noon")
        self.assertEqual(len(db.list_memories(self.user["id"])), 1)
        self.assertEqual(db.search_memories(self.user["id"], "noon")[0]["id"], row["id"])

    def test_duplicate_memory_is_not_stored_twice(self):
        db.add_memory(self.user["id"], "Call me Garvit")
        db.add_memory(self.user["id"], "call me garvit")
        self.assertEqual(len(db.list_memories(self.user["id"])), 1)

    def test_memories_are_scoped_per_user(self):
        other = db.create_user("other@example.com", "correct horse battery", "Other")["user"]
        db.add_memory(self.user["id"], "mine")
        self.assertEqual(db.list_memories(other["id"]), [])
        db.delete_user(other["id"])

    def test_delete_and_clear(self):
        first = db.add_memory(self.user["id"], "one")
        db.add_memory(self.user["id"], "two")
        self.assertTrue(db.delete_memory(self.user["id"], first["id"]))
        self.assertEqual(len(db.list_memories(self.user["id"])), 1)
        self.assertEqual(db.clear_memories(self.user["id"]), 1)


class PendingActionTests(FeatureTestBase):
    def _fake_tool(self, result):
        calls = []

        def fake(name, args, ctx):
            calls.append((name, args))
            return result

        return calls, fake

    def test_email_asks_for_recipient_then_content_then_sends(self):
        started = conversation.maybe_start(self.ctx, "send an email")
        self.assertIn("who", started["reply"].lower())
        self.assertEqual(db.get_pending_action(self.user["id"])["stage"], "recipient")

        asked = conversation.handle_pending(self.ctx, "alice@example.com")
        self.assertIn("say", asked["reply"].lower())
        self.assertEqual(db.get_pending_action(self.user["id"])["stage"], "content")

        ready = conversation.handle_pending(self.ctx, "the report is ready for review")
        self.assertEqual(db.get_pending_action(self.user["id"])["stage"], "confirm")
        self.assertIn("send it", ready["reply"].lower())

        calls, fake = self._fake_tool({"ok": True, "sent": True, "message": "Email sent to alice@example.com."})
        with mock.patch.object(conversation, "execute_tool", fake):
            done = conversation.handle_pending(self.ctx, "send it")
        self.assertEqual(calls[0][0], "send_email")
        self.assertEqual(calls[0][1]["to"], "alice@example.com")
        self.assertIn("sent", done["reply"].lower())
        self.assertIsNone(db.get_pending_action(self.user["id"]))

    def test_cancel_clears_pending_action(self):
        conversation.maybe_start(self.ctx, "send an email")
        reply = conversation.handle_pending(self.ctx, "never mind")
        self.assertIn("stopped", reply["reply"].lower())
        self.assertIsNone(db.get_pending_action(self.user["id"]))

    def test_recipient_and_message_in_one_phrase(self):
        started = conversation.maybe_start(
            self.ctx, "send an email to alice@example.com saying the demo is at 5pm"
        )
        pending = db.get_pending_action(self.user["id"])
        self.assertEqual(pending["stage"], "confirm")
        self.assertEqual(pending["to"], "alice@example.com")
        self.assertIn("demo is at 5pm", pending["body"])
        self.assertIn("send it", started["reply"].lower())

    def test_new_command_drops_stale_slot_filling(self):
        conversation.maybe_start(self.ctx, "send an email")
        self.assertIsNone(conversation.handle_pending(self.ctx, "what did I spend this month"))
        self.assertIsNone(db.get_pending_action(self.user["id"]))

    def test_document_without_title_asks_for_one(self):
        reply = conversation.maybe_start_doc(self.ctx, "create a doc")
        self.assertIn("called", reply["reply"].lower())
        pending = db.get_pending_action(self.user["id"])
        self.assertEqual(pending["kind"], "doc")
        self.assertEqual(pending["stage"], "title")

    def test_document_with_title_executes(self):
        calls, fake = self._fake_tool({"ok": True, "created": True, "message": "Created the Google Doc."})
        with mock.patch.object(conversation, "execute_tool", fake):
            reply = conversation.maybe_start_doc(self.ctx, "create a doc called hackathon notes")
        self.assertEqual(calls[0][0], "create_doc")
        self.assertEqual(calls[0][1]["title"], "hackathon notes")
        self.assertIn("Created", reply["reply"])


class ReminderTests(FeatureTestBase):
    def test_due_task_is_returned_and_marked_once(self):
        past = (datetime.now().astimezone() - timedelta(minutes=5)).isoformat(timespec="seconds")
        task = db.add_task(self.user["id"], "Submit form", due_at=past)
        due = db.due_reminders()
        self.assertEqual([item["id"] for item in due], [task["id"]])
        db.mark_reminder_notified("task", task["id"])
        self.assertEqual(db.due_reminders(), [])

    def test_future_task_is_not_due(self):
        future = (datetime.now().astimezone() + timedelta(hours=2)).isoformat(timespec="seconds")
        db.add_task(self.user["id"], "Later", due_at=future)
        self.assertEqual(db.due_reminders(), [])

    def test_scheduler_posts_notification_and_marks(self):
        from backend import reminders

        past = (datetime.now().astimezone() - timedelta(minutes=1)).isoformat(timespec="seconds")
        db.add_task(self.user["id"], "Submit form", due_at=past)
        scheduler = reminders.ReminderScheduler(interval=30)
        with mock.patch.object(reminders.controller, "notify",
                               return_value={"status": "success"}) as notify:
            fired = scheduler.run_once()
        self.assertEqual(len(fired), 1)
        self.assertTrue(fired[0]["notified"])
        notify.assert_called_once()
        self.assertEqual(scheduler.run_once(), [])


class BrowserTabFocusTests(unittest.TestCase):
    """Chrome can have many windows and tabs. The compose tab must win."""

    def _focus(self, tabs, needles, exclude=None):
        from backend import browser_actions

        focused = []

        def fake_focus(app, window, tab):
            focused.append((window, tab))
            match = next(item for item in tabs if item["window"] == window and item["tab"] == tab)
            return {"title": match["title"], "url": match["url"]}

        with mock.patch.object(browser_actions, "_list_tabs", return_value=tabs), \
                mock.patch.object(browser_actions, "_focus_tab_at", side_effect=fake_focus):
            result = browser_actions._focus_tab("Google Chrome", needles, exclude=exclude)
        return result, focused

    def test_compose_tab_beats_inbox_tab_that_happens_to_show_compose(self):
        inbox = {"window": 1, "tab": 30, "title": "Inbox",
                 "url": "https://mail.google.com/mail/u/0/#inbox/FMfcgz?compose=GTvVlcS"}
        compose = {"window": 1, "tab": 44, "title": "Compose Mail",
                   "url": "https://mail.google.com/mail/u/0/?fs=1&to=a@b.com&tf=cm"}
        result, focused = self._focus(
            [inbox, compose],
            ["tf=cm", "view=cm", "fs=1&to=", "/mail/u/", "mail.google.com"],
        )
        self.assertEqual(result["url"], compose["url"])
        self.assertEqual(focused, [(1, 44)])

    def test_new_tab_beats_an_older_matching_tab(self):
        old = {"window": 2, "tab": 3, "title": "Old doc",
               "url": "https://docs.google.com/document/d/old/edit"}
        new = {"window": 1, "tab": 9, "title": "New doc",
               "url": "https://docs.google.com/document/d/new/edit"}
        result, _ = self._focus(
            [old, new],
            ["docs.google.com/document/d/"],
            exclude={old["url"]},
        )
        self.assertEqual(result["url"], new["url"])

    def test_tab_in_a_background_window_is_selected(self):
        background = {"window": 2, "tab": 1, "title": "Inbox",
                      "url": "https://mail.google.com/mail/u/0/#inbox"}
        result, focused = self._focus([background], ["mail.google.com"])
        self.assertEqual(result["url"], background["url"])
        self.assertEqual(focused, [(2, 1)])

    def test_no_match_returns_empty(self):
        result, focused = self._focus(
            [{"window": 1, "tab": 1, "title": "Other", "url": "https://example.com"}],
            ["mail.google.com"],
        )
        self.assertEqual(result, {})
        self.assertEqual(focused, [])


class LocalEngineQueryTests(FeatureTestBase):
    def test_task_question_does_not_create_a_task(self):
        before = len(db.list_tasks(self.user["id"]))
        result = llm._local_agent(self.ctx, "how many tasks do I have")
        self.assertIn("pending task", result["reply"])
        self.assertEqual(len(db.list_tasks(self.user["id"])), before)


class RemotePairingTests(FeatureTestBase):
    def test_pairing_roundtrip_and_single_use(self):
        code = remote.create_code(self.user["id"])["code"]
        self.assertEqual(len(code), 6)
        result = remote.pair(code, "Pixel", "android")
        self.assertTrue(result["ok"])
        self.assertEqual(remote.user_for_token(result["token"]), self.user["id"])
        # A code may only be exchanged once.
        self.assertFalse(remote.pair(code, "Second", "android")["ok"])

    def test_expired_code_is_rejected(self):
        code = remote.create_code(self.user["id"])["code"]
        db.set_setting(self.user["id"], "mobile_pair_expires", "0")
        self.assertFalse(remote.pair(code)["ok"])

    def test_revoke_blocks_token(self):
        code = remote.create_code(self.user["id"])["code"]
        token = remote.pair(code)["token"]
        device = remote.list_devices(self.user["id"])[0]
        self.assertTrue(remote.revoke(self.user["id"], device["id"]))
        self.assertIsNone(remote.user_for_token(token))

    def test_token_is_not_stored_in_plaintext(self):
        code = remote.create_code(self.user["id"])["code"]
        token = remote.pair(code)["token"]
        conn = db.get_db()
        row = conn.execute("SELECT token_hash FROM remote_devices").fetchone()
        conn.close()
        self.assertNotEqual(row["token_hash"], token)
        self.assertEqual(len(row["token_hash"]), 64)

    def test_remote_control_can_be_paused(self):
        self.assertFalse(remote.paused(self.user["id"]))
        remote.set_paused(self.user["id"], True)
        self.assertTrue(remote.paused(self.user["id"]))
        remote.set_paused(self.user["id"], False)
        self.assertFalse(remote.paused(self.user["id"]))


if __name__ == "__main__":
    unittest.main()
