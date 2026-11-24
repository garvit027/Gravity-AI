"""Gravity AI reasoning layer.

Two real modes:

* A connected account (ChatGPT, Gemini via Google, or Claude via Google Cloud)
  runs a genuine tool-calling loop. The model plans, Gravity executes, and the
  tool result is fed back to the model before it speaks.
* `local` is a deterministic on-device intent engine. It is clearly labelled in
  the UI. It performs the same real actions without pretending to be an LLM.

Legacy API-key providers are no longer selectable. If one is still saved,
Gravity uses a connected account when available and otherwise falls back to
the labelled local engine; the old key is never used for reasoning.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta
from typing import Any, Optional

import httpx

from backend import conversation, db, memory as memory_engine, oauth_google, oauth_openai, planner, progress
from backend.secrets_store import get_key
from backend.tools import TOOL_SCHEMAS, ToolContext, execute_tool

MAX_STEPS = 6

# Direct account connections. These are the only LLM providers the UI offers.
ACCOUNT_PROVIDERS = {"chatgpt", "gemini_oauth", "claude_vertex"}
# Legacy providers that used to store an API key. They are no longer selected:
# a connected account wins, otherwise Gravity uses the labelled local engine.
KEY_PROVIDERS = {"openai", "anthropic", "gemini", "groq", "openrouter", "openai_compatible"}
LOCAL_PROVIDERS = {"local", "ollama"}

PROVIDER_DEFAULTS = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "openai_api_key"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini", "openrouter_api_key"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "openai_api_key"),
    "ollama": ("http://127.0.0.1:11434/v1", "llama3.2", ""),
    "anthropic": ("https://api.anthropic.com/v1", "claude-3-5-sonnet-latest", "anthropic_api_key"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-2.0-flash", "gemini_api_key"),
    "gemini_oauth": ("https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-flash", ""),
    "chatgpt": ("https://api.openai.com/v1", "gpt-5.1", ""),
    "claude_vertex": ("https://aiplatform.googleapis.com", "claude-sonnet-4-6", ""),
}

PROVIDER_LABELS = {
    "local": "Local rules engine",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
    "groq": "Groq",
    "ollama": "Ollama (local)",
    "anthropic": "Anthropic",
    "gemini": "Google Gemini",
    "gemini_oauth": "Gemini via Google account",
    "chatgpt": "ChatGPT account",
    "claude_vertex": "Claude via Google Cloud",
    "openai_compatible": "OpenAI-compatible",
}


def _vertex_base(region: str) -> str:
    region = (region or "global").strip()
    if region == "global":
        return "https://aiplatform.googleapis.com"
    return f"https://{region}-aiplatform.googleapis.com"


def _account_ready(user_id: int, provider: str) -> bool:
    """True when a connected account can actually be used for reasoning."""
    if provider == "chatgpt":
        try:
            connection = oauth_openai.status(user_id)
        except Exception:  # noqa: BLE001
            return False
        return bool(connection.get("connected")) and bool(connection.get("plan_usage"))
    if provider in {"gemini_oauth", "claude_vertex"}:
        try:
            connection = oauth_google.status(user_id, "cloud")
        except Exception:  # noqa: BLE001
            return False
        settings = db.get_settings(user_id)
        project = connection.get("project") or settings.get("google_cloud_project", "")
        return bool(connection.get("connected")) and bool(str(project).strip())
    return False


def connected_account_provider(user_id: int, preferred: str = "") -> str:
    """Return the usable connected account provider, or an empty string.

    A connected account always beats a stored legacy API key. When several
    accounts are linked, the one the user picked wins; otherwise ChatGPT,
    Gemini, then Claude is a stable, predictable order.
    """
    if preferred in ACCOUNT_PROVIDERS and _account_ready(user_id, preferred):
        return preferred
    for provider in ("chatgpt", "gemini_oauth", "claude_vertex"):
        if _account_ready(user_id, provider):
            return provider
    return ""


def effective_provider(user_id: int) -> str:
    """Resolve the provider Gravity should actually use.

    Only direct account connections, `local`, and `ollama` can be active.
    A saved legacy key provider (openai/anthropic/gemini/groq/openrouter/
    openai_compatible) is replaced by a connected account when one is usable,
    and by the labelled local engine otherwise. API keys are never used for
    LLM reasoning any more.
    """
    settings = db.get_settings(user_id)
    saved = (settings.get("provider") or "local").strip() or "local"
    if saved in ACCOUNT_PROVIDERS:
        return connected_account_provider(user_id, preferred=saved) or "local"
    if saved in KEY_PROVIDERS:
        return connected_account_provider(user_id) or "local"
    if saved in LOCAL_PROVIDERS:
        return saved
    return "local"


def provider_status(user_id: int) -> dict:
    settings = db.get_settings(user_id)
    saved = settings.get("provider", "local")
    provider = effective_provider(user_id)
    switched = provider != saved
    base, default_model, secret_key = PROVIDER_DEFAULTS.get(provider, ("", "", ""))
    if provider == "openai_compatible":
        base, default_model, secret_key = settings.get("base_url", ""), "gpt-4o-mini", "openai_api_key"
    if provider == "ollama":
        secret_key = ""

    connection = None
    oauth_error = ""
    if provider == "chatgpt":
        connection = oauth_openai.status(user_id)
        has_key = bool(connection.get("connected"))
        ready = has_key and bool(connection.get("plan_usage"))
    elif provider in {"gemini_oauth", "claude_vertex"}:
        connection = oauth_google.status(user_id, "cloud")
        project = connection.get("project") or settings.get("google_cloud_project", "")
        has_key = bool(connection.get("connected"))
        ready = has_key and bool(str(project).strip())
    else:
        has_key = bool(get_key(user_id, secret_key)) if secret_key else True
        ready = provider == "local" or (provider == "ollama" and bool(base)) or (bool(base) and has_key)

    # Never carry a model from a legacy key provider over to an account.
    if provider == "local":
        model = "local-rules"
    elif provider == "chatgpt":
        model = "" if switched else (settings.get("model") or "")
        model = model or oauth_openai.default_model(user_id)
    else:
        model = default_model if switched else (settings.get("model") or default_model)
    return {
        "provider": provider,
        "saved_provider": saved,
        "auto_switched": switched,
        "label": PROVIDER_LABELS.get(provider, provider),
        "model": model,
        "base_url": base,
        "has_key": has_key,
        "ready": ready,
        "mode": "local" if provider == "local" else "llm",
        "oauth": provider in {"chatgpt", "gemini_oauth", "claude_vertex"},
        "connection": connection,
        "oauth_error": oauth_error,
    }


def provider_config(user_id: int) -> dict:
    settings = db.get_settings(user_id)
    saved = settings.get("provider", "local")
    provider = effective_provider(user_id)
    switched = provider != saved
    base, default_model, secret_key = PROVIDER_DEFAULTS.get(provider, ("", "", ""))
    if provider == "openai_compatible":
        base, default_model, secret_key = settings.get("base_url", "").strip(), "gpt-4o-mini", "openai_api_key"
    model = (default_model if switched else (settings.get("model") or default_model)).strip()
    if provider == "chatgpt":
        model = ("" if switched else settings.get("model") or "").strip() or oauth_openai.default_model(user_id)
    config = {
        "provider": provider,
        "base_url": (base or "").rstrip("/"),
        "model": model,
        "api_key": "",
        "project": "",
        "region": "",
        "oauth_error": "",
        "label": PROVIDER_LABELS.get(provider, provider),
    }

    if provider == "chatgpt":
        try:
            config["api_key"] = oauth_openai.access_token(user_id)
        except Exception as exc:  # noqa: BLE001
            config["oauth_error"] = str(exc)
        return config

    if provider in {"gemini_oauth", "claude_vertex"}:
        try:
            config["api_key"] = oauth_google.access_token(user_id, "cloud")
        except Exception as exc:  # noqa: BLE001
            config["oauth_error"] = str(exc)
        config["project"] = (settings.get("google_cloud_project") or "").strip()
        config["region"] = (settings.get("vertex_region") or "global").strip()
        if provider == "claude_vertex":
            config["base_url"] = _vertex_base(config["region"])
        return config

    config["api_key"] = get_key(user_id, secret_key) if secret_key else ""
    return config


def _system_prompt(ctx: ToolContext, config: dict) -> str:
    now = datetime.now().astimezone()
    try:
        memories = db.search_memories(ctx.user_id, "", 20)
    except Exception:  # noqa: BLE001 - a missing table must not break reasoning
        memories = []
    memory_text = "\n".join(f"- {item['content']}" for item in memories) or "(nothing saved yet)"
    try:
        pending = db.get_pending_action(ctx.user_id)
    except Exception:  # noqa: BLE001
        pending = None
    pending_text = ""
    if pending:
        pending_text = (f"\nA pending {pending.get('kind')} action is waiting at stage "
                        f"'{pending.get('stage')}'. Complete it when the user replies with the missing "
                        f"detail, or drop it if they change topic.\n")
    return f"""You are Gravity AI, a voice-first assistant running on the user's own Mac.

Current date and time: {now.strftime('%A, %B %d, %Y at %I:%M %p %Z')} (ISO: {now.isoformat(timespec='seconds')}).
User: {ctx.settings.get('_name', 'the signed-in user')}.

Durable memories about this user:
{memory_text}
{pending_text}
You can take real actions through tools. Those actions change real data and can control the real desktop.
Rules:
1. Call tools whenever an action is requested. Never claim something happened unless the tool result says it did.
2. Compound requests need multiple tool calls in the same turn (e.g. log an expense AND create a reminder).
3. Use ISO 8601 datetimes with the local timezone offset for due dates and events.
4. Only use send_email when the user explicitly asks to send. Otherwise use draft_email.
5. Use list_data or search_notes to answer questions about the user's own records. Never invent records.
6. If a required value is missing (for example an email address or screen coordinates), ask a short clarifying question instead of guessing.
7. Desktop tools can return status=permission_required. In that case tell the user exactly which permission to grant.
8. Keep the final answer short and speakable: one to three natural sentences. Summarize what actually happened, including the total or due date when relevant.
9. If a tool fails, say what failed and what the user can do next. Do not hide errors.
10. Never mention internal tool names or JSON in the final answer.
11. When the user asks to play a song, artist, playlist or video on YouTube, call play_youtube with a clean search query. Do not just open a search page and do not claim it is playing unless the tool says it opened the video.
12. When the user says "remember that ...", call remember with the fact. Use list_memories when they ask what you know about them, and forget_memory when they ask you to forget something. Do not save these as notes.
13. Gmail, Google Docs and Google Sheets work through the user's signed-in browser when OAuth is not connected. A send_email result with sent=true was confirmed by Gmail. If sent=false, say the draft is open and ask the user to press Send. Never upgrade an unconfirmed browser send to "sent".
14. Use read_screen when the user asks what is on screen or when you need to verify a visual result. Use click_text to click a visible label such as Send.
15. Background reminders fire automatically. If the user asks about due reminders, call check_reminders.
16. Slack, Discord, Telegram, Notion, GitHub, Jira, Linear, Spotify, Apple Music and WhatsApp are real integrations. Call run_integration with the service and action. A needs_setup result lists the exact Settings keys still missing; tell the user those keys instead of pretending the action worked.
17. Routines are saved multi-step automations. Use create_routine when the user describes a repeating workflow, list_routines to inspect them, run_routine to start one, and approve_action only after the user explicitly approves a pending run.
18. undo_last reverses the most recent reversible local action (task, expense, note, memory, draft or local event). A sent email cannot be undone; say so plainly.
19. Gmail, Docs, Sheets, Calendar and Drive use the signed-in browser through the Gravity extension when it is connected. If a bridge result says bridge_unavailable, explain that the extension is not connected and point to Settings → Browser bridge.
20. describe_screen uses the connected ChatGPT vision model for questions about layout, charts or images. Without a connected account it returns needs_setup; use read_screen for plain text instead.
21. Memory is automatic: durable facts the user states are saved locally. Never invent a memory and never store passwords, tokens or card numbers.
"""


def _history_messages(history: Optional[list[dict]]) -> list[dict]:
    clean = []
    for item in (history or [])[-12:]:
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            clean.append({"role": role, "content": content[:4000]})
    return clean


def _final_result(text: str, actions: list[dict], config: dict, ctx: ToolContext,
                  notice: str = "") -> dict:
    plan = progress.plan(ctx.user_id)
    return {
        "reply": text.strip() or "I finished the action.",
        "spoken_response": text.strip() or "Done.",
        "actions": actions,
        "plan": plan if plan.get("steps") else None,
        "provider": config["provider"],
        "provider_label": config["label"],
        "model": config["model"] if config["provider"] != "local" else "local-rules",
        "mode": "local" if config["provider"] == "local" else "llm",
        "notice": notice,
    }


async def run_agent(user_id: int, text: str, history: Optional[list[dict]] = None,
                    source: str = "voice", user_name: str = "") -> dict:
    text = (text or "").strip()
    settings = db.get_settings(user_id)
    if user_name:
        settings["_name"] = user_name
    ctx = ToolContext(user_id=user_id, transcript=text, source=source, settings=settings)
    progress.clear(user_id)
    compound_plan = planner.plan_for(text)
    if compound_plan:
        progress.publish_plan(user_id, compound_plan, source="voice")

    # Durable facts stated in this turn survive even if the model never asks to
    # remember them. The store deduplicates, so an explicit remember tool call
    # afterwards cannot create a second row.
    try:
        memory_engine.extract_and_store(user_id, text)
    except Exception:  # noqa: BLE001 - memory must never break a reply
        pass

    config = provider_config(user_id)

    # Slot filling runs before any model so a short answer like
    # "alice@example.com" or "send it" always completes the pending action.
    pending = conversation.handle_pending(ctx, text)
    if pending:
        return _final_result(pending["reply"], pending["actions"], config, ctx)
    started = (conversation.maybe_start(ctx, text) or conversation.maybe_start_doc(ctx, text)
               or conversation.maybe_start_routine(ctx, text))
    if started:
        return _final_result(started["reply"], started["actions"], config, ctx)

    if config["provider"] == "local":
        return await asyncio.to_thread(_local_agent, ctx, text, history)

    if config.get("oauth_error"):
        result = await asyncio.to_thread(_local_agent, ctx, text, history)
        result["notice"] = f"{config['label']} is not connected, so I used the built-in local intent engine. {config['oauth_error']}"
        return result

    if not config["base_url"] or (config["provider"] != "ollama" and not config["api_key"]):
        result = await asyncio.to_thread(_local_agent, ctx, text, history)
        result["notice"] = f"{config['label']} is not configured, so I used the built-in local intent engine."
        return result

    try:
        if config["provider"] == "anthropic":
            return await _run_anthropic(ctx, text, history, config)
        if config["provider"] == "claude_vertex":
            return await _run_claude_vertex(ctx, text, history, config)
        if config["provider"] == "gemini":
            return await _run_gemini(ctx, text, history, config)
        if config["provider"] == "gemini_oauth":
            return await _run_gemini(ctx, text, history, config, oauth=True)
        if config["provider"] == "chatgpt":
            return await _run_chatgpt(ctx, text, history, config)
        return await _run_openai(ctx, text, history, config)
    except Exception as exc:  # noqa: BLE001
        fallback = await asyncio.to_thread(_local_agent, ctx, text, history)
        fallback["notice"] = f"{config['label']} failed ({type(exc).__name__}: {str(exc)[:160]}). Used the local intent engine instead."
        return fallback


# ---------------------------------------------------------------------------
# OpenAI-compatible tool loop
# ---------------------------------------------------------------------------

async def _run_openai(ctx: ToolContext, text: str, history: Optional[list[dict]], config: dict) -> dict:
    messages: list[dict] = [{"role": "system", "content": _system_prompt(ctx, config)}]
    messages.extend(_history_messages(history))
    messages.append({"role": "user", "content": text})
    actions: list[dict] = []
    base = config["base_url"]
    headers = {"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"}
    if config["provider"] == "openrouter":
        headers["HTTP-Referer"] = "http://localhost"
        headers["X-Title"] = "Gravity AI"

    async with httpx.AsyncClient(timeout=90) as client:
        for _ in range(MAX_STEPS):
            resp = await client.post(
                f"{base}/chat/completions",
                headers=headers,
                json={
                    "model": config["model"],
                    "messages": messages,
                    "tools": TOOL_SCHEMAS,
                    "tool_choice": "auto",
                    "temperature": 0.2,
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            choice = resp.json()["choices"][0]["message"]
            tool_calls = choice.get("tool_calls") or []
            if tool_calls:
                messages.append({
                    "role": "assistant",
                    "content": choice.get("content") or "",
                    "tool_calls": tool_calls,
                })
                for call in tool_calls:
                    fn = call.get("function", {})
                    name = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = await asyncio.to_thread(execute_tool, name, args, ctx)
                    actions.append(_action(name, args, result))
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.get("id", name),
                        "content": json.dumps(result, default=str)[:12000],
                    })
                continue
            return _final_result(choice.get("content") or "", actions, config, ctx)

    return _final_result("I stopped after several steps before reaching a final answer.", actions, config, ctx)


# ---------------------------------------------------------------------------
# Anthropic tool loop
# ---------------------------------------------------------------------------

def _anthropic_tools() -> list[dict]:
    return [{
        "name": t["function"]["name"],
        "description": t["function"]["description"],
        "input_schema": t["function"]["parameters"],
    } for t in TOOL_SCHEMAS]


async def _run_anthropic(ctx: ToolContext, text: str, history: Optional[list[dict]], config: dict) -> dict:
    messages = _history_messages(history)
    messages.append({"role": "user", "content": text})
    actions: list[dict] = []
    headers = {
        "x-api-key": config["api_key"],
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    async with httpx.AsyncClient(timeout=90) as client:
        for _ in range(MAX_STEPS):
            resp = await client.post(
                f"{config['base_url']}/messages",
                headers=headers,
                json={
                    "model": config["model"],
                    "max_tokens": 1024,
                    "system": _system_prompt(ctx, config),
                    "messages": messages,
                    "tools": _anthropic_tools(),
                    "temperature": 0.2,
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            blocks = data.get("content") or []
            messages.append({"role": "assistant", "content": blocks})
            tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
            if tool_uses:
                results = []
                for block in tool_uses:
                    name = block.get("name", "")
                    args = block.get("input") or {}
                    result = await asyncio.to_thread(execute_tool, name, args, ctx)
                    actions.append(_action(name, args, result))
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block.get("id"),
                        "content": json.dumps(result, default=str)[:12000],
                        "is_error": not result.get("ok"),
                    })
                messages.append({"role": "user", "content": results})
                continue
            text_out = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
            return _final_result(text_out, actions, config, ctx)

    return _final_result("I stopped after several steps before reaching a final answer.", actions, config, ctx)


# ---------------------------------------------------------------------------
# Claude on Vertex AI (Google Cloud OAuth)
# ---------------------------------------------------------------------------

async def _run_claude_vertex(ctx: ToolContext, text: str, history: Optional[list[dict]],
                             config: dict) -> dict:
    if not config.get("project"):
        raise RuntimeError("Set your Google Cloud project ID in Settings → Connections to use Claude on Vertex AI.")
    messages = _history_messages(history)
    messages.append({"role": "user", "content": text})
    actions: list[dict] = []
    region = config.get("region") or "global"
    url = (
        f"{config['base_url']}/v1/projects/{config['project']}/locations/{region}"
        f"/publishers/anthropic/models/{config['model']}:rawPredict"
    )
    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "content-type": "application/json",
    }
    async with httpx.AsyncClient(timeout=120) as client:
        for _ in range(MAX_STEPS):
            resp = await client.post(
                url,
                headers=headers,
                json={
                    "anthropic_version": "vertex-2023-10-16",
                    "max_tokens": 1200,
                    "system": _system_prompt(ctx, config),
                    "messages": messages,
                    "tools": _anthropic_tools(),
                    "temperature": 0.2,
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:400]}")
            data = resp.json()
            blocks = data.get("content") or []
            messages.append({"role": "assistant", "content": blocks})
            tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
            if tool_uses:
                results = []
                for block in tool_uses:
                    name = block.get("name", "")
                    args = block.get("input") or {}
                    result = await asyncio.to_thread(execute_tool, name, args, ctx)
                    actions.append(_action(name, args, result))
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block.get("id"),
                        "content": json.dumps(result, default=str)[:12000],
                        "is_error": not result.get("ok"),
                    })
                messages.append({"role": "user", "content": results})
                continue
            text_out = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
            return _final_result(text_out, actions, config, ctx)

    return _final_result("I stopped after several steps before reaching a final answer.", actions, config, ctx)


# ---------------------------------------------------------------------------
# Sign in with ChatGPT — Responses API streaming tool loop
# ---------------------------------------------------------------------------

def _responses_tools() -> list[dict]:
    return [{
        "type": "function",
        "name": tool["function"]["name"],
        "description": tool["function"]["description"],
        "parameters": tool["function"]["parameters"],
    } for tool in TOOL_SCHEMAS]


def _responses_text(output: list[dict]) -> str:
    chunks = []
    for item in output:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") in {"output_text", "text"} and part.get("text"):
                chunks.append(part["text"])
    return " ".join(chunks).strip()


async def _chatgpt_turn(client: httpx.AsyncClient, headers: dict, model: str,
                        instructions: str, input_items: list[dict]) -> list[dict]:
    payload = {
        "model": model,
        "instructions": instructions,
        "input": input_items,
        "store": False,
        "stream": True,
    }
    completed = False
    output: list[dict] = []
    streamed_items: dict[int, dict] = {}
    output_text: list[str] = []
    async with client.stream("POST", API_BASE_RESPONSES, headers=headers, json=payload) as response:
        if response.status_code != 200:
            body = (await response.aread()).decode("utf-8", "replace")
            raise RuntimeError(f"HTTP {response.status_code}: {body[:400]}")
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                event = json.loads(data)
            except json.JSONDecodeError:
                continue
            etype = event.get("type") or ""
            if etype == "response.output_item.done":
                item = event.get("item") or {}
                if item:
                    index = event.get("output_index")
                    streamed_items[int(index) if index is not None else len(streamed_items)] = item
            elif etype == "response.output_text.delta":
                delta = event.get("delta")
                if delta:
                    output_text.append(delta)
            elif etype == "response.completed":
                output = (event.get("response") or {}).get("output") or []
                completed = True
            elif etype == "response.failed":
                error = (event.get("response") or {}).get("error") or {}
                code = error.get("code") or error.get("message") or "unknown_error"
                raise RuntimeError(f"ChatGPT response failed: {code}")
            elif etype == "response.incomplete":
                reason = ((event.get("response") or {}).get("incomplete_details") or {}).get("reason")
                raise RuntimeError(f"ChatGPT response was incomplete: {reason or 'unknown reason'}")
    if not completed:
        raise RuntimeError("ChatGPT stream ended without response.completed.")
    # Some ChatGPT plan responses send items through response.output_item.done
    # but leave response.completed's output array empty. Keep both.
    if not output and streamed_items:
        output = [streamed_items[index] for index in sorted(streamed_items)]
    if not output and "".join(output_text).strip():
        output = [{
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "".join(output_text)}],
        }]
    return output


API_BASE_RESPONSES = "https://api.openai.com/v1/responses"


def _is_model_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return "model" in text and any(part in text for part in
                                   ("not supported", "not found", "does not exist", "unknown model"))


async def _run_chatgpt(ctx: ToolContext, text: str, history: Optional[list[dict]], config: dict) -> dict:
    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    input_items: list[dict] = [{
        "type": "additional_tools",
        "role": "developer",
        "tools": _responses_tools(),
    }]
    input_items.extend(_history_messages(history))
    input_items.append({"role": "user", "content": text})
    actions: list[dict] = []
    retried_model = False

    async with httpx.AsyncClient(timeout=120) as client:
        for _ in range(MAX_STEPS):
            try:
                output = await _chatgpt_turn(client, headers, config["model"], _system_prompt(ctx, config),
                                             input_items)
            except RuntimeError as exc:
                # A saved model can go stale when the account's catalogue
                # changes. Re-resolve once from the live list instead of
                # falling back to the local engine.
                if retried_model or not _is_model_error(exc):
                    raise
                retried_model = True
                config["model"] = oauth_openai.default_model(ctx.user_id, refresh=True)
                db.set_setting(ctx.user_id, "model", config["model"])
                output = await _chatgpt_turn(client, headers, config["model"], _system_prompt(ctx, config),
                                             input_items)
            calls = [item for item in output if item.get("type") == "function_call"]
            if calls:
                # Responses API input accepts the exact output items back,
                # including reasoning items and function-call ids.
                input_items.extend(output)
                for call in calls:
                    name = call.get("name", "")
                    try:
                        args = json.loads(call.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = await asyncio.to_thread(execute_tool, name, args, ctx)
                    actions.append(_action(name, args, result))
                    input_items.append({
                        "type": "function_call_output",
                        "call_id": call.get("call_id", ""),
                        "output": json.dumps(result, default=str)[:12000],
                    })
                continue
            return _final_result(_responses_text(output), actions, config, ctx)

    return _final_result("I stopped after several steps before reaching a final answer.", actions, config, ctx)


# ---------------------------------------------------------------------------
# Gemini tool loop
# ---------------------------------------------------------------------------

def _gemini_tools() -> list[dict]:
    return [{
        "functionDeclarations": [{
            "name": t["function"]["name"],
            "description": t["function"]["description"],
            "parameters": t["function"]["parameters"],
        } for t in TOOL_SCHEMAS]
    }]


async def _run_gemini(ctx: ToolContext, text: str, history: Optional[list[dict]], config: dict,
                      oauth: bool = False) -> dict:
    contents = [{"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]}
                for m in _history_messages(history)]
    contents.append({"role": "user", "parts": [{"text": text}]})
    actions: list[dict] = []
    url = f"{config['base_url']}/models/{config['model']}:generateContent"
    headers = {"Content-Type": "application/json"}
    params = {}
    if oauth:
        headers["Authorization"] = f"Bearer {config['api_key']}"
        if config.get("project"):
            headers["x-goog-user-project"] = config["project"]
    else:
        params["key"] = config["api_key"]
    async with httpx.AsyncClient(timeout=90) as client:
        for _ in range(MAX_STEPS):
            resp = await client.post(
                url,
                headers=headers,
                params=params,
                json={
                    "systemInstruction": {"parts": [{"text": _system_prompt(ctx, config)}]},
                    "contents": contents,
                    "tools": _gemini_tools(),
                    "generationConfig": {"temperature": 0.2},
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            candidate = (resp.json().get("candidates") or [{}])[0]
            parts = candidate.get("content", {}).get("parts", [])
            calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if calls:
                contents.append({"role": "model", "parts": parts})
                response_parts = []
                for call in calls:
                    name = call.get("name", "")
                    args = call.get("args") or {}
                    result = await asyncio.to_thread(execute_tool, name, args, ctx)
                    actions.append(_action(name, args, result))
                    response_parts.append({
                        "functionResponse": {
                            "name": name,
                            "response": {"result": json.loads(json.dumps(result, default=str))},
                        }
                    })
                contents.append({"role": "user", "parts": response_parts})
                continue
            text_out = " ".join(p.get("text", "") for p in parts).strip()
            return _final_result(text_out, actions, config, ctx)

    return _final_result("I stopped after several steps before reaching a final answer.", actions, config, ctx)


def _action(name: str, args: dict, result: dict) -> dict:
    return {
        "tool": name,
        "args": args,
        "ok": bool(result.get("ok")),
        "status": result.get("status", "success" if result.get("ok") else "error"),
        "message": result.get("message", ""),
        "data": result.get("data"),
        "file": result.get("file"),
        "preview_url": result.get("preview_url"),
        "needs_setup": result.get("needs_setup"),
    }


# ---------------------------------------------------------------------------
# Local deterministic intent engine (real actions, no LLM)
# ---------------------------------------------------------------------------

WEEKDAYS = {name.lower(): idx for idx, name in enumerate(
    ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])}


def parse_when(text: str, default_hour: int = 9) -> Optional[datetime]:
    lower = text.lower()
    now = datetime.now().astimezone()
    target = None

    explicit = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", lower)
    if explicit:
        try:
            target = now.replace(year=int(explicit.group(1)), month=int(explicit.group(2)),
                                 day=int(explicit.group(3)), hour=default_hour, minute=0, second=0, microsecond=0)
        except ValueError:
            target = None

    if target is None:
        in_match = re.search(r"\bin\s+(\d+)\s+(minute|minutes|hour|hours|day|days|week|weeks)\b", lower)
        if in_match:
            amount = int(in_match.group(1))
            unit = in_match.group(2)
            delta = timedelta(minutes=amount) if "minute" in unit else \
                timedelta(hours=amount) if "hour" in unit else \
                timedelta(days=amount) if "day" in unit else timedelta(weeks=amount)
            target = now + delta

    if target is None:
        if "tonight" in lower:
            target = now.replace(hour=20, minute=0, second=0, microsecond=0)
        elif "tomorrow" in lower:
            target = (now + timedelta(days=1)).replace(hour=default_hour, minute=0, second=0, microsecond=0)
        elif "today" in lower:
            target = now.replace(hour=default_hour, minute=0, second=0, microsecond=0)
        elif "next week" in lower:
            target = (now + timedelta(days=7)).replace(hour=default_hour, minute=0, second=0, microsecond=0)
        else:
            for name, idx in WEEKDAYS.items():
                if re.search(rf"\b{name}\b", lower):
                    days = (idx - now.weekday() + 7) % 7
                    if days == 0:
                        days = 7
                    target = (now + timedelta(days=days)).replace(hour=default_hour, minute=0, second=0, microsecond=0)
                    break

    # Time of day overrides
    time_match = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", lower)
    if not time_match:
        time_match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", lower)
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0)
        meridian = time_match.group(3)
        if meridian == "pm" and hour < 12:
            hour += 12
        if meridian == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            if target is None:
                target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if target < now:
                    target += timedelta(days=1)
            else:
                target = target.replace(hour=hour, minute=minute)

    return target


def _split_compound(text: str) -> list[str]:
    parts = re.split(
        r"\s+(?:and then|and also|and|then)\s+(?=(?:please\s+)?(?:remind|create|raise|send|email|mail|log|note|"
        r"add|set|schedule|file|open|move|click|type|press|export|take|put|play|start|launch|watch|search|find|"
        r"check|list|show|remember|also)\b)",
        text, flags=re.IGNORECASE,
    )
    parts = [p.strip(" ,.") for p in parts if p.strip(" ,.")]
    return parts or [text]


def _infer_category(text: str) -> str:
    t = text.lower()
    if any(w in t for w in ["lunch", "dinner", "breakfast", "coffee", "tea", "snack", "pizza", "burger",
                            "restaurant", "cafeteria", "food", "meal"]):
        return "Food"
    if any(w in t for w in ["cab", "uber", "ola", "metro", "bus", "train", "flight", "fuel", "petrol", "taxi", "travel"]):
        return "Travel"
    if any(w in t for w in ["book", "course", "exam", "fee", "stationery", "print", "tuition", "college"]):
        return "Education"
    if any(w in t for w in ["electricity", "wifi", "internet", "phone", "recharge", "rent", "subscription", "bill"]):
        return "Bills"
    if any(w in t for w in ["shirt", "shoes", "clothes", "amazon", "order", "shopping"]):
        return "Shopping"
    if any(w in t for w in ["medicine", "doctor", "pharmacy", "hospital", "health"]):
        return "Health"
    return "General"


def _local_agent(ctx: ToolContext, text: str, history: Optional[list[dict]] = None) -> dict:
    actions: list[dict] = []
    spoken: list[str] = []
    config = {"provider": "local", "label": PROVIDER_LABELS["local"], "model": "local-rules", "base_url": "", "api_key": ""}

    def run(name: str, args: dict) -> dict:
        result = execute_tool(name, args, ctx)
        actions.append(_action(name, args, result))
        if result.get("message"):
            spoken.append(result["message"])
        return result

    if not text:
        return _final_result("I did not catch that. Try telling me what to do.", [], config, ctx)

    lower = text.lower()

    # Questions about existing data / live system come first.
    if any(phrase in lower for phrase in ["how much did i spend", "my expenses", "total expense", "spending"]):
        rows = db.list_expenses(ctx.user_id)
        total = sum(r["amount"] for r in rows)
        currency = rows[0]["currency"] if rows else "INR"
        reply = f"You have logged {len(rows)} expense(s) totalling {currency} {total:,.2f}."
        if rows:
            reply += f" The latest was {rows[0]['title']} for {rows[0]['currency']} {rows[0]['amount']:g}."
        return _final_result(reply, actions, config, ctx)

    if any(phrase in lower for phrase in ["what are my tasks", "my reminders", "pending tasks", "what's due",
                                          "what is due", "how many tasks", "what tasks", "list my tasks",
                                          "show my tasks", "my tasks", "task list", "tasks do i have"]):
        tasks = [t for t in db.list_tasks(ctx.user_id) if t["status"] == "pending"]
        if not tasks:
            reply = "You have no pending tasks."
        else:
            items = ", ".join(f"{t['title']} ({_short_when(t['due_at'])})" for t in tasks[:4])
            reply = f"You have {len(tasks)} pending task(s): {items}."
        return _final_result(reply, actions, config, ctx)

    if any(phrase in lower for phrase in ["system status", "battery", "permissions", "what time is it", "active app"]):
        run("get_system_status", {})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["invoice total", "total of the invoice", "total on the invoice",
                                           "what's the total", "what is the total", "total on screen",
                                           "how much is the bill", "amount due on screen"]):
        run("invoice_total", {})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["log this invoice", "expense from screen", "log the bill on screen",
                                           "save this invoice as an expense"]):
        run("expense_from_screen", {})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["save the screen to a note", "save what's on screen",
                                           "note down the screen", "save this page as a note"]):
        title_match = re.search(r"\b(?:called|named|titled)\s+(.+)$", text, re.I)
        run("note_from_screen", {"title": title_match.group(1).strip(" .") if title_match else ""})
        return _final_result(" ".join(spoken), actions, config, ctx)

    translate_match = re.match(
        r"^(?:please\s+)?(?:translate|live translate|start translating)\s+(?:the\s+)?(?:screen|page|book|text)?"
        r"\s*(?:into|to|in)\s+([A-Za-z ]{2,24})$", text, re.I)
    if translate_match:
        run("translate_screen", {"target_language": translate_match.group(1).strip()})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["start live translation", "translate as i read",
                                           "translate the book as i read", "live translate the screen"]):
        language_match = re.search(r"\b(?:into|to|in)\s+([A-Za-z ]{2,24})$", text, re.I)
        run("screen_watch", {"action": "start", "mode": "translate",
                             "language": language_match.group(1).strip() if language_match else "hi"})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["read the new text aloud", "read my screen aloud",
                                           "start screen reader", "read as i scroll"]):
        run("screen_watch", {"action": "start", "mode": "read"})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["stop screen watch", "stop live translation", "stop translating",
                                           "stop reading my screen"]):
        run("screen_watch", {"action": "stop"})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["what changed on screen", "what's new on screen",
                                           "what is new on screen", "screen changes"]):
        run("what_changed_on_screen", {})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["what's on my screen", "what is on my screen", "read the screen",
                                          "read my screen", "what does this say", "read this page",
                                          "what's this page", "summarize this page", "summarise this page",
                                          "look at my screen"]):
        run("read_screen", {})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["what do you remember", "list memories", "my memories",
                                          "what do you know about me", "remembered facts"]):
        run("list_memories", {"query": ""})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if re.match(r"^(?:please\s+)?forget\s+(?:that\s+|about\s+|the\s+memory\s+)?", lower):
        query = re.sub(r"^(?:please\s+)?forget\s+(?:that\s+|about\s+|the\s+memory\s+)?", "", text, flags=re.I).strip(" .")
        run("forget_memory", {"query": query})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["check reminders", "any reminders due", "reminders due",
                                          "deliver reminders", "fire reminders"]):
        run("check_reminders", {})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["what do you know about", "search my notes", "find my note"]):
        query = re.sub(r"^(what do you know about|search my notes for|search my notes|find my note about|find my note)\s*", "", text, flags=re.I)
        result = run("search_notes", {"query": query.strip() or text})
        if result.get("ok") and not (result.get("data") or []):
            spoken.append("I did not find a matching note.")
        return _final_result(" ".join(spoken), actions, config, ctx)

    # Connected-account commands that work without an LLM.
    if any(phrase in lower for phrase in ["what's on my calendar", "what is on my calendar", "my calendar",
                                          "upcoming events", "next event", "calendar events"]):
        run("list_calendar_events", {"limit": 10})
        return _final_result(" ".join(spoken), actions, config, ctx)

    drive_match = re.match(r"^(?:please\s+)?(?:search|find|look in)\s+(?:my\s+)?(?:google\s+)?drive\s+(?:for\s+)?(.+)$",
                           text, re.I)
    if drive_match:
        run("search_drive", {"query": drive_match.group(1).strip(" ."), "limit": 8})
        return _final_result(" ".join(spoken), actions, config, ctx)

    if any(phrase in lower for phrase in ["search my email", "search my gmail", "search my mail",
                                          "find my email", "find email", "find an email", "find mail",
                                          "check my email", "check my mail", "any new email"]):
        query = re.sub(r"^(?:please\s+)?(?:search|find|check)\s+(?:my\s+)?(?:email|gmail|mail)(?:\s+(?:for|about))?\s*",
                       "", text, flags=re.I).strip(" .")
        if not query or re.search(r"\b(?:new|recent|latest|inbox)\b", text, re.I):
            query = "newer_than:7d"
        run("search_gmail", {"query": query, "limit": 5})
        return _final_result(" ".join(spoken), actions, config, ctx)

    sheet_match = re.match(r"^(?:please\s+)?create\s+(?:a\s+|an\s+)?(?:new\s+)?(?:google\s+)?(?:spread)?sheet"
                           r"(?:\s+(?:called|named|for|about))?\s+(.+)$", text, re.I)
    if sheet_match:
        run("create_sheet", {"title": sheet_match.group(1).strip(" .")})
        return _final_result(" ".join(spoken), actions, config, ctx)

    doc_match = re.match(r"^(?:please\s+)?create\s+(?:a\s+|an\s+)?(?:new\s+)?(?:google\s+)?doc(?:ument)?"
                         r"(?:\s+(?:called|named|for|about))?\s+(.+)$", text, re.I)
    if doc_match:
        run("create_doc", {"title": doc_match.group(1).strip(" .")})
        return _final_result(" ".join(spoken), actions, config, ctx)

    # Quick-open web services — single-word or "open X" at the top level before the
    # compound loop so they always fire even if the text is just "gmail" or "docs".
    _QUICK_OPEN_URLS = {
        "gmail": "https://mail.google.com",
        "google mail": "https://mail.google.com",
        "docs": "https://docs.google.com",
        "google docs": "https://docs.google.com",
        "sheets": "https://sheets.google.com",
        "google sheets": "https://sheets.google.com",
        "excel": "https://sheets.google.com",
        "drive": "https://drive.google.com",
        "google drive": "https://drive.google.com",
        "calendar": "https://calendar.google.com",
        "google calendar": "https://calendar.google.com",
        "slides": "https://slides.google.com",
        "google slides": "https://slides.google.com",
        "meet": "https://meet.google.com",
        "google meet": "https://meet.google.com",
        "youtube": "https://www.youtube.com",
        "youtube music": "https://music.youtube.com",
        "maps": "https://maps.google.com",
        "google maps": "https://maps.google.com",
        "photos": "https://photos.google.com",
        "google photos": "https://photos.google.com",
        "keep": "https://keep.google.com",
        "google keep": "https://keep.google.com",
    }
    _open_match = re.match(
        r"^(?:please\s+)?(?:open|launch|start|go to|navigate to|show me)\s+(.+)$", text, re.I
    )
    if _open_match:
        _target = _open_match.group(1).strip(" .")
        _target_key = re.sub(r"\s+", " ", _target.lower()).strip()
        if _target_key in _QUICK_OPEN_URLS:
            run("open_url", {"url": _QUICK_OPEN_URLS[_target_key]})
            return _final_result(" ".join(spoken), actions, config, ctx)
    # Also match plain "gmail", "docs", "sheets" etc. with no verb
    _bare_key = re.sub(r"\s+", " ", lower.strip().rstrip(" .!?"))
    if _bare_key in _QUICK_OPEN_URLS:
        run("open_url", {"url": _QUICK_OPEN_URLS[_bare_key]})
        return _final_result(" ".join(spoken), actions, config, ctx)

    # Top-level email compose intent with no recipient — ask before entering the loop
    _EMAIL_TRIGGER_WORDS = [
        "draft a message", "draft an email", "draft a mail",
        "compose a message", "compose an email", "compose a mail",
        "write a message", "write an email", "write a mail",
        "send a message", "send an email", "send a mail",
    ]
    if any(phrase in lower for phrase in _EMAIL_TRIGGER_WORDS):
        email_match_tl = re.search(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b", text)
        if not email_match_tl:
            # Check history for a recipient the user may have given
            _hist_recip = None
            for _hm in reversed((history or [])[-6:]):
                if _hm.get("role") == "user":
                    _hr = re.search(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b",
                                    _hm.get("content", ""))
                    if _hr:
                        _hist_recip = _hr.group(1)
                        break
            if not _hist_recip:
                return _final_result(
                    "Sure! Who should I send it to? Just say the email address and I'll compose it right away.",
                    actions, config, ctx,
                )

    # Compound command handling.
    handled = False
    for segment in _split_compound(text):
        seg = segment.strip()
        seg_l = seg.lower()
        if not seg:
            continue

        # YouTube playback ("play X on YouTube", "put on some music").
        play_match = re.match(r"^(?:please\s+)?(?:play|put\s+on|start\s+playing)\s+(.+)$", seg, re.I)
        if play_match:
            target = play_match.group(1)
            target = re.sub(r"\s+(?:on|via|from)\s+(?:you\s?tube|yt)\b.*$", "", target, flags=re.I)
            target = re.sub(r"\b(?:you\s?tube|yt)\b", "", target, flags=re.I).strip(" .")
            target = re.sub(r"^(?:some|the)\s+", "", target, flags=re.I).strip(" .")
            if re.fullmatch(r"(?:songs?|music|tunes|videos?|something)", target, re.I):
                target = "trending music"
            if target:
                run("play_youtube", {"query": target})
                handled = True
                continue


        # Email — detect compose intent with or without a recipient
        _EMAIL_WORDS = ["email", "mail", "message", "compose", "write to", "send a mail",
                        "send mail", "draft a mail", "draft a message", "draft an email",
                        "compose an email", "compose a message", "write an email"]
        _is_email_intent = any(w in seg_l for w in _EMAIL_WORDS)
        email_match = re.search(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b", seg)

        # Also try to find recipient from conversation history (previous AI question)
        _history_recipient = None
        if not email_match and history:
            for _msg in reversed(history[-4:]):
                if _msg.get("role") == "user":
                    _hist_match = re.search(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b",
                                            _msg.get("content", ""))
                    if _hist_match:
                        _history_recipient = _hist_match.group(1)
                        break

        if _is_email_intent:
            recipient = (email_match.group(1) if email_match else _history_recipient)

            # No recipient found anywhere — ask for it
            if not recipient:
                # Check if the user is replying to a "who to send it to?" question
                _prev_ai = ""
                if history:
                    for _msg in reversed(history[-4:]):
                        if _msg.get("role") == "assistant":
                            _prev_ai = _msg.get("content", "").lower()
                            break
                if "who" in _prev_ai and ("send" in _prev_ai or "email" in _prev_ai or "address" in _prev_ai):
                    # Previous turn asked for recipient but current text still has none
                    return _final_result(
                        "I still need an email address to send to. Please say something like "
                        "'send it to alice@example.com'.",
                        actions, config, ctx,
                    )
                # First time asking — prompt the user
                return _final_result(
                    "Sure! Who should I send it to? Just say the email address and I'll draft it right away.",
                    actions, config, ctx,
                )

            # Extract subject / body
            about = re.sub(r".*?\babout\b", "", seg, flags=re.I).strip(" .")
            if not about:
                about = re.sub(
                    r"(?:please\s+)?(?:send|draft|compose|write|email|mail)\s+(?:an?\s+)?(?:email|message|mail)?\s*"
                    r"(?:to\s+[^\s]+@[^\s]+)?\s*(?:saying|that says|with the message|message)?",
                    "", seg, flags=re.I,
                ).strip(" .")
            if not about:
                about = re.sub(r".*?\b(?:email|mail|message)\b", "", seg, flags=re.I).strip(" .")

            subject = (about[:80].capitalize() if about else "Message from Gravity AI")
            body = (
                f"Hi,\n\n{about.capitalize() if about else 'Just wanted to reach out.'}\n\n"
                f"Sent with Gravity AI."
            )

            _want_send = any(w in seg_l for w in ["send", "shoot", "fire off"])

            if _want_send:
                # The tool uses Gmail OAuth, SMTP, or the signed-in browser,
                # in that order, and reports honestly what actually happened.
                run("send_email", {"to": recipient, "subject": subject, "body": body})
            else:
                run("draft_email", {"to": recipient, "subject": subject, "body": body})
            handled = True
            continue

        # Task / reminder
        if any(w in seg_l for w in ["remind", "reminder", "todo", "to-do", "task", "deadline", "don't forget", "dont forget"]):
            when = parse_when(seg, default_hour=9)
            title = re.sub(r"^(please\s+)?(remind me to|remind me|reminder to|set a reminder to|set a reminder|"
                           r"create a task to|create a task|add a task to|add a task|task to|todo:?|to-do:?)\s*",
                           "", seg, flags=re.I).strip()
            title = re.sub(r"\s+(?:on|by|at|for)\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                           r"tomorrow|today|tonight|next week).*$", "", title, flags=re.I).strip(" .")
            title = re.sub(r"\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?$", "", title, flags=re.I).strip(" .")
            if title:
                run("create_task", {
                    "title": title[0].upper() + title[1:],
                    "due_at": when.isoformat(timespec="seconds") if when else None,
                    "priority": "high" if any(w in seg_l for w in ["urgent", "important", "submit"]) else "medium",
                    "category": "Academic" if any(w in seg_l for w in ["form", "submit", "exam", "assignment"])
                    else "Work" if any(w in seg_l for w in ["meeting", "client", "report"]) else "General",
                })
                handled = True
                continue

        # Calendar event
        if any(w in seg_l for w in ["calendar", "schedule", "meeting", "appointment", "event"]):
            when = parse_when(seg, default_hour=10)
            title = re.sub(r"^(please\s+)?(schedule|add to calendar|put on my calendar|create an event for|create an event|"
                           r"calendar)\s*", "", seg, flags=re.I).strip()
            title = re.sub(r"\s+(?:on|at|for)\s+.*$", "", title, flags=re.I).strip(" .")
            if when and title:
                run("create_calendar_event", {
                    "title": title.capitalize(),
                    "starts_at": when.isoformat(timespec="seconds"),
                    "ends_at": (when + timedelta(hours=1)).isoformat(timespec="seconds"),
                })
                handled = True
                continue

        # Ticket
        if any(w in seg_l for w in ["ticket", "grievance", "complaint", "not working", "broken", "leaking",
                                    "flickering", "outage", "damaged"]):
            priority = "high" if any(w in seg_l for w in ["urgent", "emergency", "critical", "not working", "leaking",
                                                          "flickering", "broken"]) else "medium"
            dept = "IT Support" if any(w in seg_l for w in ["wifi", "internet", "network", "projector", "laptop",
                                                            "computer", "software", "login", "portal", "lab"]) \
                else "Facilities" if any(w in seg_l for w in ["ac", "water", "leak", "light", "clean", "door", "room",
                                                              "chair", "desk"]) \
                else "Academic Office" if any(w in seg_l for w in ["exam", "grade", "fee", "course", "professor"]) \
                else "General Support"
            title = re.sub(r"^(please\s+)?(raise a ticket for|raise a ticket|create a ticket for|create a ticket|"
                           r"file a complaint about|file a complaint|open a ticket for|open a ticket|"
                           r"raise a grievance about|raise a grievance)\s*", "", seg, flags=re.I).strip(" .")
            if title:
                run("create_ticket", {"title": title[0].upper() + title[1:], "description": seg,
                                      "department": dept, "priority": priority})
                handled = True
                continue

        # Note / durable memory
        if any(w in seg_l for w in ["remember that", "keep in mind", "don't forget that", "dont forget that",
                                    "note that", "take a note", "note down", "save a note",
                                    "write down"]):
            content = re.sub(r"^(please\s+)?(remember that|note that|take a note that|take a note|note down that|"
                             r"note down|save a note that|save a note|write down that|write down|keep in mind that|"
                             r"keep in mind|don't forget that|dont forget that)\s*", "", seg, flags=re.I).strip(" .")
            if content:
                is_memory = any(w in seg_l for w in ["remember that", "keep in mind", "don't forget that",
                                                      "dont forget that"])
                if is_memory:
                    run("remember", {"content": content, "tags": "voice"})
                else:
                    title = " ".join(content.split()[:6]).capitalize()
                    run("save_note", {"title": title, "content": content, "tags": "voice"})
                handled = True
                continue

        # Expense
        amount_match = re.search(r"(?:₹|rs\.?|inr|usd|\$|€|£)?\s*(\d+(?:[.,]\d{1,2})?)", seg_l)
        if amount_match and any(w in seg_l for w in ["spent", "spend", "paid", "bought", "cost", "expense", "bill",
                                                      "fare", "recharge", "lunch", "dinner", "coffee", "taxi", "uber"]):
            amount = float(amount_match.group(1).replace(",", "."))
            currency = "INR"
            if "$" in seg or "usd" in seg or "dollar" in seg_l:
                currency = "USD"
            elif "€" in seg or "eur" in seg_l or "euro" in seg_l:
                currency = "EUR"
            elif "£" in seg or "gbp" in seg_l or "pound" in seg_l:
                currency = "GBP"
            title = re.sub(r"^(i\s+)?(just\s+)?(spent|spend|paid|bought)\s*", "", seg, flags=re.I)
            title = re.sub(r"^(₹|rs\.?|inr|usd|\$|€|£)?\s*\d+(?:[.,]\d{1,2})?\s*"
                           r"(?:rupees?|dollars?|euros?|pounds?|inr|usd|eur|gbp)?\s*(?:on|for|at)?\s*",
                           "", title, flags=re.I).strip(" .")
            if not title:
                title = _infer_category(seg)
            run("log_expense", {
                "title": title[0].upper() + title[1:],
                "amount": amount,
                "currency": currency,
                "category": _infer_category(seg),
                "payment_method": "Voice",
                "notes": seg,
            })
            handled = True
            continue

        # Desktop actions
        if "screenshot" in seg_l or "screen capture" in seg_l:
            run("take_screenshot", {})
            handled = True
            continue

        move_match = re.search(r"(?:move|take|put)\s+(?:the\s+)?(?:mouse|cursor|pointer)\s+(?:to\s+)?"
                               r"(\d{1,5})\s*(?:,|\s)\s*(\d{1,5})", seg_l)
        if move_match:
            run("control_mouse", {"action": "move", "x": float(move_match.group(1)), "y": float(move_match.group(2))})
            handled = True
            continue

        click_match = re.search(r"(?:click|tap)\s+(?:at\s+)?(?:on\s+)?(\d{1,5})\s*(?:,|\s)\s*(\d{1,5})", seg_l)
        if click_match:
            action = "double_click" if "double" in seg_l else "right_click" if "right" in seg_l else "click"
            run("control_mouse", {"action": action, "x": float(click_match.group(1)),
                                  "y": float(click_match.group(2))})
            handled = True
            continue

        if re.match(r"^(please\s+)?type\s+", seg_l):
            content = re.sub(r"^(please\s+)?type\s+", "", seg, flags=re.I).strip().strip('"\'')
            run("type_text", {"text": content})
            handled = True
            continue

        key_match = re.search(r"(?:press|hit)\s+(?:the\s+)?(cmd\+|command\+|ctrl\+|shift\+|option\+)?"
                              r"(enter|return|tab|space|escape|esc|delete|backspace|up|down|left|right|[a-z0-9])",
                              seg_l)
        if key_match:
            key = f"{key_match.group(1) or ''}{key_match.group(2)}"
            run("press_key", {"key": key})
            handled = True
            continue

        if re.match(r"^(please\s+)?(open|launch|start|go to|navigate to)\s+", seg_l):
            app = re.sub(r"^(please\s+)?(open|launch|start|go to|navigate to)\s+", "", seg, flags=re.I).strip(" .")
            app = re.sub(r"^(the\s+)?(app\s+)?", "", app, flags=re.I)
            app_key = app.lower().replace(" ", "")
            # Web services that should open in the browser
            _WEB_URLS = {
                "youtube": "https://www.youtube.com",
                "youtubemusic": "https://music.youtube.com",
                "gmail": "https://mail.google.com",
                "googlemail": "https://mail.google.com",
                "googledocs": "https://docs.google.com",
                "docs": "https://docs.google.com",
                "googledoc": "https://docs.google.com",
                "googlesheets": "https://sheets.google.com",
                "sheets": "https://sheets.google.com",
                "googlesheet": "https://sheets.google.com",
                "excel": "https://sheets.google.com",
                "googledrive": "https://drive.google.com",
                "drive": "https://drive.google.com",
                "googlecalendar": "https://calendar.google.com",
                "calendar": "https://calendar.google.com",
                "googleslides": "https://slides.google.com",
                "slides": "https://slides.google.com",
                "googleforms": "https://forms.google.com",
                "forms": "https://forms.google.com",
                "googlemeet": "https://meet.google.com",
                "meet": "https://meet.google.com",
                "googlemaps": "https://maps.google.com",
                "maps": "https://maps.google.com",
                "googlephotos": "https://photos.google.com",
                "photos": "https://photos.google.com",
                "googlekeep": "https://keep.google.com",
                "keep": "https://keep.google.com",
                "googletranslate": "https://translate.google.com",
                "translate": "https://translate.google.com",
            }
            url_match = re.search(r"https?://\S+", seg)
            if url_match:
                run("open_url", {"url": url_match.group(0)})
            elif app_key in _WEB_URLS:
                run("open_url", {"url": _WEB_URLS[app_key]})
            elif app:
                run("open_app", {"app_name": app})
            handled = True
            continue

        if "export" in seg_l and "expense" in seg_l:
            run("export_expenses", {})
            handled = True
            continue

        if "clipboard" in seg_l:
            if "copy" in seg_l or "write" in seg_l:
                payload = re.sub(r".*clipboard\s*", "", seg, flags=re.I).strip(" :")
                run("clipboard", {"action": "write", "text": payload})
            else:
                run("clipboard", {"action": "read"})
            handled = True
            continue

        if "notify" in seg_l or "notification" in seg_l:
            message = re.sub(r".*?(?:notify me|notification|notify)\s*", "", seg, flags=re.I).strip(" :")
            run("notify", {"title": "Gravity AI", "message": message or "Reminder"})
            handled = True
            continue

    if not handled:
        reply = (
            "I can act on that, but the local engine only understands concrete commands. "
            "Try: 'Spent 250 rupees on lunch and remind me to submit the form on Friday', "
            "'raise a ticket for the lab projector', or connect an AI provider in Settings for free-form requests."
        )
        db.add_audit(ctx.user_id, transcript=text, intent="unhandled", status="unhandled", source=ctx.source,
                     model="local-rules")
        return _final_result(reply, actions, config, ctx)

    if actions:
        successes = [a for a in actions if a["ok"]]
        failures = [a for a in actions if not a["ok"]]
        prefix = "Done. " if successes and not failures else ""
        response = prefix + " ".join(spoken)
        if failures and not successes:
            response = "I couldn't complete that. " + " ".join(spoken)
        return _final_result(response, actions, config, ctx)

    return _final_result("I couldn't find an action in that request.", actions, config, ctx)


def _short_when(value: Optional[str]) -> str:
    if not value:
        return "no due date"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return str(value)
    now = datetime.now().astimezone()
    days = (dt.date() - now.date()).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if 0 < days < 7:
        return dt.strftime("%A")
    return dt.strftime("%b %d")


async def test_provider(user_id: int) -> dict:
    """Make a tiny real API call to verify the configured provider."""
    config = provider_config(user_id)
    if config["provider"] == "local":
        return {"ok": True, "message": "Local intent engine is always ready.", "mode": "local"}
    if config.get("oauth_error"):
        return {"ok": False, "message": config["oauth_error"]}
    if config["provider"] == "chatgpt":
        return await oauth_openai.test_async(user_id)
    if config["provider"] in {"gemini_oauth", "claude_vertex"}:
        if not config.get("api_key"):
            return {"ok": False, "message": "Connect Google Cloud in Settings → Connections first."}
        if not config.get("project"):
            return {"ok": False, "message": "Set your Google Cloud project ID first."}
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                if config["provider"] == "gemini_oauth":
                    response = await client.get(
                        f"{config['base_url']}/models",
                        headers={
                            "Authorization": f"Bearer {config['api_key']}",
                            "x-goog-user-project": config["project"],
                        },
                    )
                else:
                    region = config.get("region") or "global"
                    response = await client.post(
                        f"{config['base_url']}/v1/projects/{config['project']}/locations/{region}"
                        f"/publishers/anthropic/models/{config['model']}:rawPredict",
                        headers={"Authorization": f"Bearer {config['api_key']}",
                                 "Content-Type": "application/json"},
                        json={
                            "anthropic_version": "vertex-2023-10-16",
                            "max_tokens": 8,
                            "messages": [{"role": "user", "content": "Reply with OK."}],
                        },
                    )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Connection failed: {exc}"}
        if response.status_code == 200:
            return {"ok": True, "message": f"{config['label']} responded. You're connected."}
        return {"ok": False, "message": f"{config['label']} returned HTTP {response.status_code}: {response.text[:240]}"}
    if config["provider"] == "ollama":
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{config['base_url']}/models")
            return {"ok": resp.status_code == 200,
                    "message": "Ollama is reachable." if resp.status_code == 200 else f"Ollama returned HTTP {resp.status_code}.",
                    "models": [m.get("id") for m in resp.json().get("data", [])][:20] if resp.status_code == 200 else []}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Could not reach Ollama: {exc}"}
    if not config["api_key"]:
        return {"ok": False, "message": "Add an API key first."}
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            if config["provider"] == "anthropic":
                resp = await client.post(
                    f"{config['base_url']}/messages",
                    headers={"x-api-key": config["api_key"], "anthropic-version": "2023-06-01"},
                    json={"model": config["model"], "max_tokens": 8,
                          "messages": [{"role": "user", "content": "Reply with OK."}]},
                )
            elif config["provider"] == "gemini":
                resp = await client.post(
                    f"{config['base_url']}/models/{config['model']}:generateContent",
                    params={"key": config["api_key"]},
                    json={"contents": [{"role": "user", "parts": [{"text": "Reply with OK."}]}]},
                )
            else:
                resp = await client.post(
                    f"{config['base_url']}/chat/completions",
                    headers={"Authorization": f"Bearer {config['api_key']}"},
                    json={"model": config["model"], "max_tokens": 8,
                          "messages": [{"role": "user", "content": "Reply with OK."}]},
                )
        if resp.status_code == 200:
            return {"ok": True, "message": f"{config['label']} responded. You're connected."}
        return {"ok": False, "message": f"{config['label']} returned HTTP {resp.status_code}: {resp.text[:240]}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Connection failed: {exc}"}


async def list_provider_models(user_id: int) -> dict:
    config = provider_config(user_id)
    if config["provider"] == "local":
        return {"models": [], "message": "Local mode uses the built-in rules engine."}
    if config["provider"] == "chatgpt":
        try:
            return await oauth_openai.list_models_async(user_id)
        except Exception as exc:  # noqa: BLE001
            return {"models": [], "message": str(exc)}
    if config["provider"] == "claude_vertex":
        return {
            "models": [
                {"id": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6"},
                {"id": "claude-opus-4-6", "label": "Claude Opus 4.6"},
                {"id": "claude-opus-4-5", "label": "Claude Opus 4.5"},
                {"id": "claude-sonnet-4-5", "label": "Claude Sonnet 4.5"},
            ],
            "message": "Claude on Vertex does not expose a public model-list endpoint, so these are the current IDs.",
        }
    if config.get("oauth_error"):
        return {"models": [], "message": config["oauth_error"]}
    if not config["api_key"] and config["provider"] != "ollama":
        return {"models": [], "message": "Add a key first."}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            if config["provider"] == "gemini":
                resp = await client.get(f"{config['base_url']}/models", params={"key": config["api_key"]})
                names = [m.get("name", "").split("/")[-1] for m in resp.json().get("models", [])]
            elif config["provider"] == "gemini_oauth":
                headers = {"Authorization": f"Bearer {config['api_key']}"}
                if config.get("project"):
                    headers["x-goog-user-project"] = config["project"]
                resp = await client.get(f"{config['base_url']}/models", headers=headers)
                names = [m.get("name", "").split("/")[-1] for m in resp.json().get("models", [])]
            elif config["provider"] == "anthropic":
                resp = await client.get(
                    f"{config['base_url']}/models",
                    headers={"x-api-key": config["api_key"], "anthropic-version": "2023-06-01"},
                )
                names = [m.get("id") for m in resp.json().get("data", [])]
            else:
                headers = {"Authorization": f"Bearer {config['api_key']}"} if config["api_key"] else {}
                resp = await client.get(f"{config['base_url']}/models", headers=headers)
                names = [m.get("id") for m in resp.json().get("data", [])]
        if resp.status_code != 200:
            return {"models": [], "message": f"HTTP {resp.status_code}: {resp.text[:200]}"}
        return {"models": [n for n in names if n][:100]}
    except Exception as exc:  # noqa: BLE001
        return {"models": [], "message": str(exc)}
