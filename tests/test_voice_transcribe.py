"""Voice transcription credential handling. No network calls."""

import asyncio
import unittest
from unittest import mock

import httpx

from backend import voice


class _FakeClient:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, params=None, headers=None, json=None, data=None, files=None):
        type(self).calls.append({
            "url": url, "params": params or {}, "headers": headers or {},
            "json": json or {}, "data": data or {}, "files": files,
        })
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "hello"}]}}],
        })


class VoiceTranscriptionTests(unittest.TestCase):
    def setUp(self):
        _FakeClient.calls = []
        self.patch = mock.patch.object(voice.httpx, "AsyncClient", _FakeClient)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_gemini_oauth_uses_bearer_and_project_header(self):
        result = asyncio.run(voice.transcribe(
            b"audio", "clip.m4a", "audio/mp4", "gemini_oauth",
            "google-token", project="gravity-test",
        ))
        self.assertEqual(result["text"], "hello")
        call = _FakeClient.calls[0]
        self.assertEqual(call["headers"]["Authorization"], "Bearer google-token")
        self.assertEqual(call["headers"]["x-goog-user-project"], "gravity-test")
        self.assertNotIn("key", call["params"])

    def test_gemini_api_key_uses_query_parameter(self):
        asyncio.run(voice.transcribe(
            b"audio", "clip.m4a", "audio/mp4", "gemini", "api-key",
        ))
        call = _FakeClient.calls[0]
        self.assertEqual(call["params"]["key"], "api-key")
        self.assertNotIn("Authorization", call["headers"])

    def test_openai_transcription_uses_bearer(self):
        asyncio.run(voice.transcribe(
            b"audio", "clip.m4a", "audio/mp4", "openai", "sk-test",
        ))
        call = _FakeClient.calls[0]
        self.assertTrue(call["url"].endswith("/audio/transcriptions"))
        self.assertEqual(call["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(call["data"]["model"], "whisper-1")


if __name__ == "__main__":
    unittest.main()
