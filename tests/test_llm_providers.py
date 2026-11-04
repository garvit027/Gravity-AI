"""Provider selection: connected accounts win, legacy API keys never reason.

No network, no Keychain, no real accounts.
"""

import unittest
from unittest import mock

from backend import llm


def settings(**over):
    base = {
        "provider": "local",
        "model": "",
        "base_url": "",
        "google_cloud_project": "gravity-test",
        "vertex_region": "global",
    }
    base.update(over)
    return base


class ProviderSelectionTests(unittest.TestCase):
    def setUp(self):
        self.settings = settings()
        self.chatgpt = {"connected": False, "plan_usage": False, "email": ""}
        self.google = {"connected": False, "project": "gravity-test", "email": ""}
        self.patches = [
            mock.patch.object(llm.db, "get_settings", side_effect=lambda uid: dict(self.settings)),
            mock.patch.object(llm.oauth_openai, "status", side_effect=lambda uid: dict(self.chatgpt)),
            mock.patch.object(llm.oauth_openai, "access_token", return_value="chatgpt-access"),
            mock.patch.object(llm.oauth_openai, "default_model", return_value="gpt-6-luna"),
            mock.patch.object(llm.oauth_google, "status", side_effect=lambda uid, service: dict(self.google)),
            mock.patch.object(llm.oauth_google, "access_token", return_value="google-access"),
            mock.patch.object(llm, "get_key", return_value="old-api-key"),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def connect_chatgpt(self, plan_usage=True):
        self.chatgpt = {"connected": True, "plan_usage": plan_usage, "email": "person@example.com"}

    def connect_google(self, project="gravity-test"):
        self.google = {"connected": True, "project": project, "email": "person@example.com"}

    def test_legacy_key_provider_falls_back_to_local(self):
        self.settings = settings(provider="gemini", model="gemini-2.0-flash")
        self.assertEqual(llm.effective_provider(1), "local")
        status = llm.provider_status(1)
        self.assertEqual(status["provider"], "local")
        self.assertTrue(status["auto_switched"])
        self.assertEqual(status["saved_provider"], "gemini")
        self.assertEqual(status["model"], "local-rules")
        config = llm.provider_config(1)
        self.assertEqual(config["provider"], "local")
        self.assertEqual(config["api_key"], "")
        llm.get_key.assert_not_called()

    def test_connected_chatgpt_beats_legacy_key(self):
        self.settings = settings(provider="gemini", model="gemini-2.0-flash")
        self.connect_chatgpt()
        self.assertEqual(llm.effective_provider(1), "chatgpt")
        status = llm.provider_status(1)
        self.assertEqual(status["provider"], "chatgpt")
        self.assertEqual(status["model"], "gpt-6-luna")
        config = llm.provider_config(1)
        self.assertEqual(config["provider"], "chatgpt")
        self.assertEqual(config["api_key"], "chatgpt-access")
        self.assertEqual(config["model"], "gpt-6-luna")
        llm.get_key.assert_not_called()

    def test_connected_google_cloud_activates_gemini(self):
        self.settings = settings(provider="openai", model="gpt-4o-mini")
        self.connect_google()
        self.assertEqual(llm.effective_provider(1), "gemini_oauth")
        status = llm.provider_status(1)
        self.assertEqual(status["provider"], "gemini_oauth")
        self.assertEqual(status["model"], "gemini-2.5-flash")
        config = llm.provider_config(1)
        self.assertEqual(config["provider"], "gemini_oauth")
        self.assertEqual(config["api_key"], "google-access")
        self.assertEqual(config["project"], "gravity-test")
        llm.get_key.assert_not_called()

    def test_chatgpt_without_plan_usage_is_not_usable(self):
        self.settings = settings(provider="chatgpt")
        self.connect_chatgpt(plan_usage=False)
        self.assertEqual(llm.effective_provider(1), "local")
        self.assertEqual(llm.provider_status(1)["provider"], "local")

    def test_google_cloud_without_project_is_not_usable(self):
        self.settings = settings(provider="gemini_oauth", google_cloud_project="")
        self.connect_google(project="")
        self.assertEqual(llm.effective_provider(1), "local")

    def test_saved_claude_vertex_wins_when_google_is_connected(self):
        self.settings = settings(provider="claude_vertex", model="claude-sonnet-4-6")
        self.connect_google()
        self.assertEqual(llm.effective_provider(1), "claude_vertex")
        config = llm.provider_config(1)
        self.assertEqual(config["provider"], "claude_vertex")
        self.assertEqual(config["base_url"], "https://aiplatform.googleapis.com")

    def test_preferred_connected_account_wins_over_other_accounts(self):
        self.settings = settings(provider="claude_vertex")
        self.connect_chatgpt()
        self.connect_google()
        self.assertEqual(llm.connected_account_provider(1, preferred="claude_vertex"), "claude_vertex")
        self.assertEqual(llm.connected_account_provider(1, preferred="chatgpt"), "chatgpt")
        self.assertEqual(llm.effective_provider(1), "claude_vertex")

    def test_ollama_stays_ollama_even_with_connected_account(self):
        self.settings = settings(provider="ollama", model="llama3.2")
        self.connect_chatgpt()
        self.assertEqual(llm.effective_provider(1), "ollama")
        self.assertEqual(llm.provider_status(1)["provider"], "ollama")

    def test_explicit_local_stays_local_with_connected_account(self):
        self.settings = settings(provider="local")
        self.connect_chatgpt()
        self.assertEqual(llm.effective_provider(1), "local")

    def test_unknown_saved_provider_falls_back_to_local(self):
        self.settings = settings(provider="something-removed")
        self.assertEqual(llm.effective_provider(1), "local")


if __name__ == "__main__":
    unittest.main()
