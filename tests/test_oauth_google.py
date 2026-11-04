"""Offline tests for Google OAuth. No network, no Keychain, no real accounts."""

import json
import os
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

import base64
import hashlib
import httpx

from backend import oauth_google


def settings(**over):
    base = {"google_client_id": "client.apps.googleusercontent.com",
            "google_cloud_project": "gravity-test"}
    base.update(over)
    return base


class GoogleOAuthTests(unittest.TestCase):
    def setUp(self):
        oauth_google._PENDING.clear()
        self.secrets = {(1, "google_client_secret"): "client-secret"}
        self.settings = settings()
        self.patches = [
            mock.patch.dict(os.environ, {
                "GRAVITY_GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_ID": "",
                "GOOGLE_OAUTH_CLIENT_ID": "", "GRAVITY_GOOGLE_CLIENT_SECRET": "",
                "GOOGLE_CLIENT_SECRET": "", "GRAVITY_GOOGLE_CLOUD_PROJECT": "",
                "GOOGLE_CLOUD_PROJECT": "", "GCLOUD_PROJECT": "",
                "GRAVITY_GOOGLE_CREDENTIALS": "", "GRAVITY_GOOGLE_OAUTH_CLIENT": "",
                "GOOGLE_OAUTH_CLIENT_JSON": "",
            }, clear=False),
            mock.patch.object(oauth_google.db, "get_settings",
                              side_effect=lambda uid: dict(self.settings)),
            mock.patch.object(oauth_google, "get_secret",
                              side_effect=lambda uid, key: self.secrets.get((uid, key))),
            mock.patch.object(oauth_google, "set_secret",
                              side_effect=lambda uid, key, value: self.secrets.__setitem__((uid, key), value)),
            mock.patch.object(oauth_google, "delete_secret",
                              side_effect=lambda uid, key: self.secrets.pop((uid, key), None)),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def test_start_requires_client(self):
        self.settings = settings(google_client_id="")
        with self.assertRaises(oauth_google.OAuthError):
            oauth_google.start(1, "workspace", "http://127.0.0.1:8899/api/connections/callback/google_workspace")

    def test_start_builds_pkce_url(self):
        result = oauth_google.start(1, "workspace", "http://127.0.0.1:8899/api/connections/callback/google_workspace")
        query = parse_qs(urlparse(result["auth_url"]).query)
        self.assertEqual(query["client_id"][0], "client.apps.googleusercontent.com")
        self.assertEqual(query["response_type"][0], "code")
        self.assertEqual(query["code_challenge_method"][0], "S256")
        self.assertEqual(query["access_type"][0], "offline")
        self.assertIn("https://www.googleapis.com/auth/gmail.modify", query["scope"][0])
        self.assertEqual(len(query["state"][0]) > 20, True)
        self.assertTrue(result["auth_url"].startswith("https://accounts.google.com/o/oauth2/v2/auth?"))

    def test_callback_saves_tokens_and_is_single_use(self):
        start = oauth_google.start(1, "workspace", "http://127.0.0.1:8899/cb")
        query = parse_qs(urlparse(start["auth_url"]).query)
        state = query["state"][0]
        challenge = query["code_challenge"][0]
        token_response = httpx.Response(200, json={
            "access_token": "access-1", "refresh_token": "refresh-1",
            "expires_in": 3600, "scope": "openid email", "token_type": "Bearer",
        })
        profile = httpx.Response(200, json={"email": "person@example.com", "name": "Person", "sub": "42"})
        with mock.patch.object(oauth_google.httpx, "post", return_value=token_response) as post, \
                mock.patch.object(oauth_google.httpx, "get", return_value=profile):
            result = oauth_google.handle_callback(state, "auth-code")
        self.assertEqual(result["email"], "person@example.com")
        sent = post.call_args.kwargs["data"]
        digest = hashlib.sha256(sent["code_verifier"].encode("ascii")).digest()
        self.assertEqual(base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="), challenge)
        self.assertEqual(sent["grant_type"], "authorization_code")
        self.assertEqual(sent["client_secret"], "client-secret")

        stored = json.loads(self.secrets[(1, "google_workspace_token")])
        self.assertEqual(stored["refresh_token"], "refresh-1")
        self.assertEqual(oauth_google.status(1, "workspace")["connected"], True)
        self.assertEqual(oauth_google.access_token(1, "workspace"), "access-1")

        with self.assertRaises(oauth_google.OAuthError):
            oauth_google.handle_callback(state, "auth-code")

    def test_callback_rejects_expired_state(self):
        start = oauth_google.start(1, "workspace", "http://127.0.0.1:8899/cb")
        state = parse_qs(urlparse(start["auth_url"]).query)["state"][0]
        oauth_google._PENDING[state]["expires_at"] = time.time() - 1
        with self.assertRaises(oauth_google.OAuthError):
            oauth_google.handle_callback(state, "code")

    def test_access_token_refreshes_expired_record(self):
        self.secrets[(1, "google_workspace_token")] = json.dumps({
            "access_token": "old", "refresh_token": "refresh-1", "expires_at": time.time() - 10,
            "email": "person@example.com", "scope": "openid",
        })
        response = httpx.Response(200, json={"access_token": "new", "expires_in": 3600, "refresh_token": "refresh-2"})
        with mock.patch.object(oauth_google.httpx, "post", return_value=response) as post:
            token = oauth_google.access_token(1, "workspace")
        self.assertEqual(token, "new")
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")
        stored = json.loads(self.secrets[(1, "google_workspace_token")])
        self.assertEqual(stored["access_token"], "new")
        self.assertEqual(stored["refresh_token"], "refresh-2")

    def test_refresh_failure_is_reported(self):
        self.secrets[(1, "google_workspace_token")] = json.dumps({
            "access_token": "old", "refresh_token": "refresh-1", "expires_at": time.time() - 10,
        })
        with mock.patch.object(oauth_google.httpx, "post",
                               return_value=httpx.Response(400, text="invalid_grant")):
            with self.assertRaises(oauth_google.OAuthError) as ctx:
                oauth_google.access_token(1, "workspace")
        self.assertIn("Reconnect", str(ctx.exception))

    def test_disconnect_revokes_and_deletes(self):
        self.secrets[(1, "google_workspace_token")] = json.dumps({
            "access_token": "access", "refresh_token": "refresh", "expires_at": time.time() + 3600,
        })
        with mock.patch.object(oauth_google.httpx, "post") as post:
            result = oauth_google.disconnect(1, "workspace")
        self.assertTrue(result["ok"])
        self.assertEqual(post.call_args.kwargs["data"]["token"], "refresh")
        self.assertNotIn((1, "google_workspace_token"), self.secrets)

    def test_cloud_test_requires_project(self):
        self.settings = settings(google_cloud_project="")
        self.secrets[(1, "google_cloud_token")] = json.dumps({
            "access_token": "access", "expires_at": time.time() + 3600,
        })
        with mock.patch.object(oauth_google, "_userinfo", return_value={"email": "person@example.com"}):
            result = oauth_google.test(1, "cloud")
        self.assertFalse(result["ok"])
        self.assertIn("project", result["message"].lower())

    def test_environment_credentials_win_over_saved_settings(self):
        with mock.patch.dict(os.environ, {
            "GRAVITY_GOOGLE_CLIENT_ID": "env.apps.googleusercontent.com",
            "GRAVITY_GOOGLE_CLIENT_SECRET": "env-secret",
            "GRAVITY_GOOGLE_CLOUD_PROJECT": "env-project",
        }):
            config = oauth_google.client_config(1)
        self.assertEqual(config["client_id"], "env.apps.googleusercontent.com")
        self.assertEqual(config["client_secret"], "env-secret")
        self.assertEqual(config["project"], "env-project")
        self.assertTrue(config["managed"])
        self.assertEqual(config["source"], "environment")
        self.assertTrue(oauth_google.configured(1))
        public = oauth_google.public_client_config(1)
        self.assertNotIn("client_secret", public)
        self.assertNotIn("env-secret", json.dumps(public))

    def test_oauth_client_json_can_supply_credentials(self):
        payload = json.dumps({"web": {
            "client_id": "json.apps.googleusercontent.com",
            "client_secret": "json-secret",
            "project_id": "json-project",
        }})
        with mock.patch.dict(os.environ, {"GRAVITY_GOOGLE_CREDENTIALS": payload}):
            config = oauth_google.client_config(1)
        self.assertEqual(config["client_id"], "json.apps.googleusercontent.com")
        self.assertEqual(config["client_secret"], "json-secret")
        self.assertEqual(config["project"], "json-project")
        self.assertEqual(config["source"], "credentials_json")

    def test_missing_client_error_points_at_env_file(self):
        self.settings = settings(google_client_id="")
        self.secrets.pop((1, "google_client_secret"), None)
        with self.assertRaises(oauth_google.OAuthError) as ctx:
            oauth_google.start(1, "workspace", "http://127.0.0.1:8899/cb")
        message = str(ctx.exception)
        self.assertIn(".env", message)
        self.assertIn("GRAVITY_GOOGLE_CLIENT_ID", message)


if __name__ == "__main__":
    unittest.main()
