"""Regression tests for the ChatGPT streaming call and compound utterance parsing.

No network, no Keychain, no real accounts.
"""

import json
import unittest
from unittest import mock

from backend import llm


class _FakeResponse:
    def __init__(self, lines, status_code=200, body=b""):
        self.status_code = status_code
        self._lines = lines
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeClient:
    def __init__(self, lines, status_code=200, body=b""):
        self.lines = lines
        self.status_code = status_code
        self.body = body
        self.calls = []

    def stream(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return _FakeResponse(self.lines, self.status_code, self.body)


def _completed(output):
    return "data: " + json.dumps({"type": "response.completed", "response": {"output": output}})


class ChatGPTStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_chatgpt_turn_uses_post_with_url_as_argument(self):
        expected = [{"type": "message", "role": "assistant",
                     "content": [{"type": "output_text", "text": "Hello"}]}]
        client = _FakeClient([_completed(expected)])

        output = await llm._chatgpt_turn(
            client,
            {"Authorization": "Bearer token"},
            "gpt-5.1",
            "instructions",
            [{"role": "user", "content": "hi"}],
        )

        self.assertEqual(output, expected)
        self.assertEqual(len(client.calls), 1)
        args, kwargs = client.calls[0]
        # The HTTP method must be positional so httpx does not mistake the URL
        # for the method (AsyncClient.stream() missing 'url').
        self.assertEqual(args, ("POST", llm.API_BASE_RESPONSES))
        self.assertEqual(kwargs["json"]["model"], "gpt-5.1")
        self.assertFalse(kwargs["json"]["store"])
        self.assertTrue(kwargs["json"]["stream"])

    async def test_chatgpt_turn_keeps_output_item_done_when_completed_output_empty(self):
        message = {"type": "message", "role": "assistant",
                   "content": [{"type": "output_text", "text": "Hello"}]}
        client = _FakeClient([
            "data: " + json.dumps({"type": "response.output_item.done", "output_index": 0, "item": message}),
            _completed([]),
        ])

        output = await llm._chatgpt_turn(client, {}, "gpt-6-luna", "", [])

        self.assertEqual(output, [message])

    async def test_chatgpt_turn_keeps_function_calls_from_output_item_done(self):
        call = {"type": "function_call", "call_id": "call_1", "name": "play_youtube",
                "arguments": '{"query": "Karan Aujla"}'}
        client = _FakeClient([
            "data: " + json.dumps({"type": "response.output_item.done", "output_index": 0, "item": call}),
            _completed([]),
        ])

        output = await llm._chatgpt_turn(client, {}, "gpt-6-luna", "", [])

        self.assertEqual(output, [call])

    async def test_chatgpt_turn_raises_on_http_error(self):
        client = _FakeClient([], status_code=401, body=b'{"error":"bad token"}')

        with self.assertRaises(RuntimeError) as ctx:
            await llm._chatgpt_turn(client, {}, "gpt-5.1", "", [])

        self.assertIn("401", str(ctx.exception))

    async def test_chatgpt_turn_raises_when_stream_never_completes(self):
        client = _FakeClient(['data: {"type": "response.output_text.delta"}'])

        with self.assertRaises(RuntimeError) as ctx:
            await llm._chatgpt_turn(client, {}, "gpt-5.1", "", [])

        self.assertIn("without response.completed", str(ctx.exception))


class ChatGPTModelRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_model_is_resolved_and_retried_once(self):
        ctx = llm.ToolContext(user_id=1, settings={"_name": "Tester"})
        message = [{"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": "Online"}]}]
        config = {"provider": "chatgpt", "label": "ChatGPT account", "model": "gpt-5.1",
                  "base_url": "", "api_key": "token"}
        turn = mock.AsyncMock(side_effect=[
            RuntimeError("HTTP 400: The 'gpt-5.1' model is not supported when using Codex"),
            message,
        ])
        with mock.patch.object(llm, "_chatgpt_turn", turn), \
                mock.patch.object(llm.oauth_openai, "default_model", return_value="gpt-6-luna") as pick, \
                mock.patch.object(llm.db, "set_setting") as save:
            result = await llm._run_chatgpt(ctx, "hello", [], config)

        self.assertEqual(result["reply"], "Online")
        self.assertEqual(result["model"], "gpt-6-luna")
        self.assertEqual(config["model"], "gpt-6-luna")
        self.assertEqual(turn.await_count, 2)
        pick.assert_called_once_with(1, refresh=True)
        save.assert_called_once_with(1, "model", "gpt-6-luna")


class CompoundSplitTests(unittest.TestCase):
    def test_open_youtube_and_play_is_split(self):
        parts = llm._split_compound("Open YouTube and play Karan Aujla songs")
        self.assertEqual(parts, ["Open YouTube", "play Karan Aujla songs"])

    def test_local_engine_opens_youtube_then_plays_query(self):
        ctx = llm.ToolContext(user_id=1, settings={"_name": "Tester"})
        calls = []

        def fake_tool(name, args, context):
            calls.append((name, args))
            return {"ok": True, "message": f"{name} done"}

        with mock.patch.object(llm, "execute_tool", side_effect=fake_tool):
            result = llm._local_agent(ctx, "Open YouTube and play Karan Aujla songs")

        self.assertEqual(calls[0], ("open_url", {"url": "https://www.youtube.com"}))
        self.assertEqual(calls[1], ("play_youtube", {"query": "Karan Aujla songs"}))
        self.assertEqual(result["mode"], "local")

    def test_single_command_is_unchanged(self):
        self.assertEqual(llm._split_compound("Open YouTube"), ["Open YouTube"])

    def test_existing_and_action_still_splits(self):
        parts = llm._split_compound("Remind me to call mom and log 200 for lunch")
        self.assertEqual(parts, ["Remind me to call mom", "log 200 for lunch"])


if __name__ == "__main__":
    unittest.main()
