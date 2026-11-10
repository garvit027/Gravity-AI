"""A local MCP-compatible server and plugin loader.

Gravity already has a real tool layer. This exposes those same tools over the
Model Context Protocol so an MCP client (Claude Desktop, an editor, a script)
can call them, and it loads local Python plugins that add new tools to both the
assistant and MCP. Nothing is proxied to a remote service: the server is bound
to this Mac and every call is authenticated with a per-user token and executed
against that user's own data.
"""

from __future__ import annotations

import importlib.util
import os
import secrets
import traceback
from typing import Any, Optional

from backend import db
from backend.tools import TOOL_NAMES, TOOL_SCHEMAS, ToolContext, execute_tool

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_DIRS = [
    os.path.join(BASE_DIR, "plugins"),
    os.path.join(db.DATA_DIR, "plugins"),
]
SERVER_NAME = "gravity-ai"
SERVER_VERSION = "3.1.0"

_plugins: dict[str, dict] = {}
_plugin_errors: dict[str, str] = {}
_loaded = False


def ensure_token(user_id: int) -> str:
    settings = db.get_settings(user_id)
    token = str(settings.get("mcp_token") or "").strip()
    if token:
        return token
    token = secrets.token_urlsafe(28)
    db.set_setting(user_id, "mcp_token", token)
    return token


def rotate_token(user_id: int) -> str:
    token = secrets.token_urlsafe(28)
    db.set_setting(user_id, "mcp_token", token)
    return token


def user_for_token(token: str) -> Optional[int]:
    return db.user_for_setting("mcp_token", (token or "").strip())


def status(user_id: int) -> dict:
    settings = db.get_settings(user_id)
    token = str(settings.get("mcp_token") or "")
    load_plugins()
    return {
        "enabled": str(settings.get("mcp_enabled", "on")).lower() not in {"0", "off", "false"},
        "configured": bool(token),
        "token_preview": (token[:6] + "…" + token[-4:]) if len(token) > 12 else token,
        "server": {"name": SERVER_NAME, "version": SERVER_VERSION},
        "url": "http://127.0.0.1:8765/api/mcp",
        "tools": len(_tool_names()),
        "plugins": [{"name": name, "tools": sorted(meta["tools"])} for name, meta in _plugins.items()],
        "plugin_errors": dict(_plugin_errors),
        "plugin_dirs": [path for path in PLUGIN_DIRS if os.path.isdir(path)],
    }


# ---------------------------------------------------------------------------
# Plugin loading
# ---------------------------------------------------------------------------

def load_plugins(force: bool = False) -> dict[str, dict]:
    global _loaded
    if _loaded and not force:
        return _plugins
    _plugins.clear()
    _plugin_errors.clear()
    seen: set[str] = set()
    for directory in PLUGIN_DIRS:
        if not os.path.isdir(directory):
            continue
        for filename in sorted(os.listdir(directory)):
            if not filename.endswith(".py") or filename.startswith("_"):
                continue
            path = os.path.join(directory, filename)
            name = os.path.splitext(filename)[0]
            if name in seen:
                continue
            seen.add(name)
            try:
                spec = importlib.util.spec_from_file_location(f"gravity_plugin_{name}", path)
                if not spec or not spec.loader:
                    raise RuntimeError("could not create a module spec")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                tools = getattr(module, "TOOLS", []) or []
                handler = getattr(module, "run", None)
                if not callable(handler):
                    raise RuntimeError("the plugin must define run(name, args, user_id)")
                registry = {}
                for tool in tools:
                    tool_name = str((tool or {}).get("name") or "").strip()
                    if not tool_name:
                        continue
                    if tool_name in TOOL_NAMES:
                        raise RuntimeError(f"'{tool_name}' clashes with a built-in tool")
                    registry[tool_name] = tool
                _plugins[name] = {"module": module, "tools": registry, "handler": handler, "path": path}
            except Exception as exc:  # noqa: BLE001
                _plugin_errors[name] = f"{type(exc).__name__}: {exc}"
    _loaded = True
    return _plugins


def _mcp_schema(tool: dict) -> dict:
    return {
        "name": tool.get("name"),
        "description": tool.get("description", ""),
        "inputSchema": tool.get("parameters") or {"type": "object", "properties": {}},
    }


def _tool_names() -> list[str]:
    names = list(TOOL_NAMES)
    for meta in _plugins.values():
        names.extend(meta["tools"].keys())
    return sorted(set(names))


def list_tools() -> list[dict]:
    load_plugins()
    tools = [_mcp_schema(schema["function"]) for schema in TOOL_SCHEMAS]
    for meta in _plugins.values():
        tools.extend(_mcp_schema(tool) for tool in meta["tools"].values())
    return tools


def call_tool(user_id: int, name: str, args: dict | None = None) -> dict:
    load_plugins()
    ctx = ToolContext(user_id=user_id, transcript=f"MCP {name}", source="mcp", settings=db.get_settings(user_id))
    if name in TOOL_NAMES:
        return execute_tool(name, args or {}, ctx)
    for plugin_name, meta in _plugins.items():
        if name not in meta["tools"]:
            continue
        try:
            result = meta["handler"](name, args or {}, user_id)
            if not isinstance(result, dict):
                result = {"ok": True, "result": result}
            result.setdefault("ok", False)
            db.add_audit(user_id, transcript=f"MCP plugin {plugin_name}/{name}", tool=name,
                         tool_input=args, tool_result=result, source="mcp")
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Plugin {plugin_name} failed: {type(exc).__name__}: {exc}"}
    return {"ok": False, "message": f"Unknown MCP tool: {name}"}


# ---------------------------------------------------------------------------
# JSON-RPC / MCP
# ---------------------------------------------------------------------------

def handle(request: dict, user_id: int) -> dict:
    """Handle one MCP JSON-RPC request. Returns a JSON-RPC response object."""
    request = request or {}
    request_id = request.get("id")
    method = str(request.get("method") or "")
    params = request.get("params") or {}

    def ok(result: Any) -> dict:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def fail(code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok({
            "protocolVersion": params.get("protocolVersion") or "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method in {"notifications/initialized", "ping"}:
        return ok({}) if request_id is not None else {}
    if method == "tools/list":
        return ok({"tools": list_tools()})
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        result = call_tool(user_id, name, args)
        text = result.get("message") or ""
        return ok({
            "content": [{"type": "text", "text": text or "Done."}],
            "isError": not bool(result.get("ok")),
            "structuredContent": result,
        })
    if method == "resources/list":
        return ok({"resources": [{
            "uri": "gravity://activity",
            "name": "Recent Gravity activity",
            "description": "The signed-in user's recent audited actions.",
            "mimeType": "application/json",
        }]})
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if uri == "gravity://activity":
            rows = db.list_audit(user_id, 30)
            return ok({"contents": [{
                "uri": uri, "mimeType": "application/json",
                "text": _json(rows),
            }]})
        return fail(-32602, f"Unknown resource: {uri}")
    if method == "prompts/list":
        return ok({"prompts": []})
    return fail(-32601, f"Method not found: {method}")


def _json(value: Any) -> str:
    import json

    try:
        return json.dumps(value, default=str, indent=2)[:120000]
    except Exception:  # noqa: BLE001
        return "[]"


def plugin_template() -> str:
    return '''"""Example Gravity plugin.

Drop a .py file like this into <Gravity data>/plugins/ and reload the app.
The plugin adds tools to both the assistant and the local MCP server.
"""

TOOLS = [{
    "name": "weather_now",
    "description": "Return a short weather note for a city.",
    "parameters": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    },
}]


def run(name, args, user_id):
    if name == "weather_now":
        city = (args or {}).get("city", "here")
        # Replace this with a real API call. Never return a fake success.
        return {"ok": False, "message": f"No weather provider is configured for {city}."}
    return {"ok": False, "message": f"Unknown plugin tool: {name}"}
'''


def safe_report(exc: BaseException) -> str:
    return "".join(traceback.format_exception_only(type(exc), exc)).strip()
