"""Offline tests for Sign in with ChatGPT. No network, no real accounts."""

import base64
import json
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from backend import oauth_openai

CLIENT_ID = "client-issued-by-chatgpt"
REDIRECT = "http://127.0.0.1:8899/api/connections/callback/chatgpt"


def _b64(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class ChatGPTAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = cls.key.public_key().public_numbers()
        cls.jwk = {
            "kty": "RSA", "kid": "test-key", "use": "sig", "alg": "RS256",
            "n": _b64(numbers.n), "e": _b64(numbers.e),
        }
        cls.private_pem = cls.key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )

    def setUp(self):
        oauth_openai._PENDING.clear()
        self.secrets = {}
        self.patches = [
            mock.patch.object(oauth_openai, "get_secret",
                              side_effect=lambda uid, key: self.secrets.get((uid, key))),
            mock.patch.object(oauth_openai, "set_secret",
                              side_effect=lambda uid, key, value: self.secrets.__setitem__((uid, key), value)),
            mock.patch.object(oauth_openai, "delete_secret",
                              side_effect=lambda uid, key: self.secrets.pop((uid, key), None)),
            mock.patch.object(oauth_openai, "_jwks", return_value={"test-key": self.jwk}),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def _id_token(self, **over):
        claims = {
            "iss": oauth_openai.ISSUER,
            "aud": CLIENT_ID,
            "sub": "user-123",
            "email": "person@example.com",
            "name": "Person",
            "exp": int(time.time()) + 3600,
            "iat": int(time.time()),
            "nonce": "nonce-value",
        }
        claims.update(over)
        return jwt.encode(claims, self.private_pem, algorithm="RS256", headers={"kid": "test-key"})

    def test_start_uses_dynamic_client_and_host_id(self):
        result = oauth_openai.start(1, REDIRECT)
        query = parse_qs(urlparse(result["auth_url"]).query)
        self.assertEqual(query["client_id"][0], "dynamic_agent_client")
        self.assertEqual(query["agent_name_hint"][0], "Gravity AI")
        self.assertTrue(query["ext_agent_host_id"][0].startswith("urn:uuid:"))
        self.assertEqual(query["resource"][0], "https://api.openai.com/v1")
        self.assertIn("chatgpt.tokens.use.direct", query["scope"][0])
        self.assertEqual(query["code_challenge_method"][0], "S256")
        self.assertEqual(query["redirect_uri"][0], REDIRECT)

    def test_start_reuses_issued_client_after_registration(self):
        self.secrets[(1, "chatgpt_oauth")] = json.dumps({
            "client_id": CLIENT_ID, "email": "person@example.com", "id_token": "old-id-token",
        })
        query = parse_qs(urlparse(oauth_openai.start(1, REDIRECT)["auth_url"]).query)
        self.assertEqual(query["client_id"][0], CLIENT_ID)
        self.assertEqual(query["login_hint"][0], "person@example.com")
        self.assertEqual(query["id_token_hint"][0], "old-id-token")
        self.assertNotIn("agent_name_hint", query)

    def test_validate_id_token_accepts_valid_token(self):
        claims = oauth_openai.validate_id_token(self._id_token(), CLIENT_ID, "nonce-value")
        self.assertEqual(claims["sub"], "user-123")

    def test_validate_id_token_rejects_wrong_audience(self):
        with self.assertRaises(oauth_openai.OAuthError):
            oauth_openai.validate_id_token(self._id_token(aud="someone-else"), CLIENT_ID, "nonce-value")

    def test_validate_id_token_rejects_wrong_issuer(self):
        with self.assertRaises(oauth_openai.OAuthError):
            oauth_openai.validate_id_token(self._id_token(iss="https://evil.example"), CLIENT_ID, "nonce-value")

    def test_validate_id_token_rejects_wrong_nonce(self):
        with self.assertRaises(oauth_openai.OAuthError):
            oauth_openai.validate_id_token(self._id_token(), CLIENT_ID, "different-nonce")

    def test_validate_id_token_rejects_unknown_key(self):
        token = jwt.encode(
            {"iss": oauth_openai.ISSUER, "aud": CLIENT_ID, "sub": "x", "exp": int(time.time()) + 60},
            self.private_pem, algorithm="RS256", headers={"kid": "unknown"},
        )
        with self.assertRaises(oauth_openai.OAuthError):
            oauth_openai.validate_id_token(token, CLIENT_ID, "")

    def test_callback_saves_record_with_plan_usage(self):
        start = oauth_openai.start(1, REDIRECT)
        state = parse_qs(urlparse(start["auth_url"]).query)["state"][0]
        id_token = self._id_token(nonce=oauth_openai._PENDING[state]["nonce"])
        response = httpx.Response(200, json={
            "access_token": "access", "refresh_token": "refresh", "id_token": id_token,
            "expires_in": 3600, "token_type": "Bearer",
            "scope": "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct",
        })
        with mock.patch.object(oauth_openai.httpx, "post", return_value=response) as post:
            result = oauth_openai.handle_callback(state, "code", issued_client_id=CLIENT_ID)
        self.assertTrue(result["plan_usage"])
        self.assertEqual(result["email"], "person@example.com")
        sent = post.call_args.kwargs["data"]
        self.assertEqual(sent["client_id"], CLIENT_ID)
        self.assertEqual(sent["resource"], oauth_openai.RESOURCE)
        record = json.loads(self.secrets[(1, "chatgpt_oauth")])
        self.assertEqual(record["client_id"], CLIENT_ID)
        self.assertEqual(record["refresh_token"], "refresh")
        self.assertTrue(oauth_openai.status(1)["plan_usage"])

    def test_callback_rejects_dynamic_client_id(self):
        start = oauth_openai.start(1, REDIRECT)
        state = parse_qs(urlparse(start["auth_url"]).query)["state"][0]
        with self.assertRaises(oauth_openai.OAuthError):
            oauth_openai.handle_callback(state, "code")

    def test_callback_cannot_be_reused(self):
        self.secrets[(1, "chatgpt_oauth")] = json.dumps({"client_id": CLIENT_ID})
        start = oauth_openai.start(1, REDIRECT)
        state = parse_qs(urlparse(start["auth_url"]).query)["state"][0]
        response = httpx.Response(200, json={
            "access_token": "a", "refresh_token": "r",
            "id_token": self._id_token(nonce=oauth_openai._PENDING[state]["nonce"]),
            "expires_in": 3600, "scope": "chatgpt.tokens.use.direct",
        })
        with mock.patch.object(oauth_openai.httpx, "post", return_value=response):
            oauth_openai.handle_callback(state, "code")
        with self.assertRaises(oauth_openai.OAuthError):
            oauth_openai.handle_callback(state, "code")

    def test_access_token_refreshes(self):
        self.secrets[(1, "chatgpt_oauth")] = json.dumps({
            "access_token": "old", "refresh_token": "refresh", "client_id": CLIENT_ID,
            "expires_at": time.time() - 5, "scopes": ["openid"],
        })
        response = httpx.Response(200, json={
            "access_token": "new", "expires_in": 3600, "refresh_token": "refresh-2",
            "scope": "openid chatgpt.tokens.use.direct",
        })
        with mock.patch.object(oauth_openai.httpx, "post", return_value=response) as post:
            token = oauth_openai.access_token(1)
        self.assertEqual(token, "new")
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")
        record = json.loads(self.secrets[(1, "chatgpt_oauth")])
        self.assertEqual(record["refresh_token"], "refresh-2")
        self.assertEqual(record["access_token"], "new")

    def test_disconnect_revokes_and_deletes(self):
        self.secrets[(1, "chatgpt_oauth")] = json.dumps({
            "access_token": "a", "refresh_token": "r", "client_id": CLIENT_ID,
            "expires_at": time.time() + 3600,
        })
        with mock.patch.object(oauth_openai.httpx, "post") as post:
            result = oauth_openai.disconnect(1)
        self.assertTrue(result["ok"])
        self.assertEqual(post.call_args.kwargs["data"]["token"], "r")
        self.assertNotIn((1, "chatgpt_oauth"), self.secrets)

    def test_list_models_filters_visibility(self):
        self.secrets[(1, "chatgpt_oauth")] = json.dumps({
            "access_token": "a", "expires_at": time.time() + 3600, "client_id": CLIENT_ID,
        })

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, headers=None):
                return httpx.Response(200, json={"models": [
                    {"slug": "gpt-5", "display_name": "GPT-5", "visibility": "list"},
                    {"slug": "hidden", "display_name": "Hidden", "visibility": "hidden"},
                ]})

        with mock.patch.object(oauth_openai.httpx, "AsyncClient", FakeClient):
            import asyncio
            result = asyncio.run(oauth_openai.list_models_async(1))
        self.assertEqual([row["id"] for row in result["models"]], ["gpt-5"])
        self.assertEqual(result["models"][0]["label"], "GPT-5")


if __name__ == "__main__":
    unittest.main()
