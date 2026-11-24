"""Real third-party integrations.

Every service here talks to its public API with a token the user supplies in
Settings, or performs a genuine local action (Apple Music via AppleScript,
WhatsApp via the signed-in browser bridge). When a token is missing the call
returns ``needs_setup`` with the exact keys required; it never fabricates a
result.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Optional

import httpx

from backend import workspace_browser
from backend.secrets_store import get_key, has_secret

TIMEOUT = 22.0

SERVICES = {
    "slack": {
        "label": "Slack",
        "secrets": ["slack_webhook_url", "slack_bot_token"],
        "actions": ["post_message", "list_channels"],
        "config": ["slack_default_channel"],
    },
    "discord": {
        "label": "Discord",
        "secrets": ["discord_webhook_url"],
        "actions": ["post_message"],
        "config": [],
    },
    "telegram": {
        "label": "Telegram",
        "secrets": ["telegram_bot_token"],
        "actions": ["send_message"],
        "config": ["telegram_default_chat"],
    },
    "notion": {
        "label": "Notion",
        "secrets": ["notion_token"],
        "actions": ["create_page", "search", "create_task", "append_page", "get_page"],
        "config": ["notion_parent_page"],
    },
    "github": {
        "label": "GitHub",
        "secrets": ["github_token"],
        "actions": ["create_issue", "list_issues", "comment_issue", "create_pull", "list_pulls",
                    "assign_issue"],
        "config": ["github_repo"],
    },
    "jira": {
        "label": "Jira",
        "secrets": ["jira_token"],
        "actions": ["create_issue", "search"],
        "config": ["jira_base_url", "jira_email", "jira_project"],
    },
    "linear": {
        "label": "Linear",
        "secrets": ["linear_token"],
        "actions": ["create_issue", "list_issues", "list_teams", "update_issue", "add_comment"],
        "config": ["linear_team"],
    },
    "spotify": {
        "label": "Spotify",
        "secrets": ["spotify_client_id", "spotify_client_secret", "spotify_refresh_token",
                    "spotify_access_token"],
        "actions": ["search", "play", "pause", "next", "currently_playing"],
        "config": ["spotify_market"],
    },
    "apple_music": {
        "label": "Apple Music",
        "secrets": [],
        "actions": ["play", "pause", "next", "previous", "now_playing"],
        "config": [],
        "local": True,
    },
    "whatsapp": {
        "label": "WhatsApp Web",
        "secrets": [],
        "actions": ["send_message"],
        "config": [],
        "bridge": True,
    },
}

# Which alternative secret satisfies a service (Slack accepts a webhook or a bot
# token; Spotify accepts either a refresh token or a short-lived access token).
_ALTERNATIVES = {
    "slack": [("slack_webhook_url",), ("slack_bot_token",)],
    "spotify": [("spotify_refresh_token", "spotify_client_id", "spotify_client_secret"),
                ("spotify_access_token",)],
}


def configured(user_id: int, service: str) -> bool:
    meta = SERVICES.get(service)
    if not meta:
        return False
    if meta.get("local"):
        return True
    if meta.get("bridge"):
        return workspace_browser.available(user_id)
    alternatives = _ALTERNATIVES.get(service)
    if alternatives:
        return any(all(has_secret(user_id, key) for key in group) for group in alternatives)
    return all(has_secret(user_id, key) for key in meta["secrets"])


def status(user_id: int) -> list[dict]:
    from backend import db

    settings = db.get_settings(user_id)
    rows = []
    for name, meta in SERVICES.items():
        rows.append({
            "service": name,
            "label": meta["label"],
            "configured": configured(user_id, name),
            "actions": meta["actions"],
            "secrets": meta["secrets"],
            "config": {key: settings.get(key, "") for key in meta["config"]},
            "local": bool(meta.get("local")),
            "bridge": bool(meta.get("bridge")),
        })
    return rows


def _need(user_id: int, service: str, keys: list[str]) -> dict:
    missing = [key for key in keys if not has_secret(user_id, key)]
    return {
        "ok": False,
        "status": "needs_setup",
        "service": service,
        "missing": missing,
        "message": f"Add {', '.join(missing)} in Settings → Integrations to use {SERVICES[service]['label']}.",
    }


def _post(url: str, payload: dict, headers: Optional[dict] = None) -> dict:
    with httpx.Client(timeout=TIMEOUT) as client:
        response = client.post(url, json=payload, headers=headers or {})
    return _response(response)


def _get(url: str, headers: Optional[dict] = None, params: Optional[dict] = None) -> dict:
    with httpx.Client(timeout=TIMEOUT) as client:
        response = client.get(url, headers=headers or {}, params=params or {})
    return _response(response)


def _patch(url: str, payload: dict, headers: Optional[dict] = None) -> dict:
    with httpx.Client(timeout=TIMEOUT) as client:
        response = client.patch(url, json=payload, headers=headers or {})
    return _response(response)


def _response(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        body = response.text[:800]
    if response.status_code >= 400:
        return {"ok": False, "status": f"http_{response.status_code}", "message": str(body)[:600]}
    return {"ok": True, "data": body}


def _token(user_id: int, key: str) -> str:
    return get_key(user_id, key).strip()


# ---------------------------------------------------------------------------
# Slack / Discord / Telegram
# ---------------------------------------------------------------------------

def _slack(user_id: int, action: str, payload: dict) -> dict:
    from backend import db

    settings = db.get_settings(user_id)
    if action == "list_channels":
        if not has_secret(user_id, "slack_bot_token"):
            return _need(user_id, "slack", ["slack_bot_token"])
        headers = {"Authorization": f"Bearer {_token(user_id, 'slack_bot_token')}"}
        result = _get("https://slack.com/api/conversations.list",
                      headers=headers, params={"limit": 200, "exclude_archived": "true"})
        if result["ok"]:
            channels = result["data"].get("channels") or []
            return {"ok": True, "channels": [
                {"id": channel.get("id"), "name": channel.get("name"), "private": channel.get("is_private")}
                for channel in channels
            ]}
        return result
    text = str(payload.get("text") or "").strip()
    if not text:
        return {"ok": False, "message": "Slack message text is empty."}
    channel = str(payload.get("channel") or settings.get("slack_default_channel") or "").strip()
    if has_secret(user_id, "slack_webhook_url"):
        result = _post(_token(user_id, "slack_webhook_url"), {"text": text})
        if result["ok"]:
            return {"ok": True, "message": "Slack accepted the message.", "via": "webhook"}
        return result
    if not has_secret(user_id, "slack_bot_token"):
        return _need(user_id, "slack", ["slack_webhook_url or slack_bot_token"])
    if not channel:
        return {"ok": False, "status": "needs_config",
                "message": "Set slack_default_channel or include a channel id."}
    headers = {"Authorization": f"Bearer {_token(user_id, 'slack_bot_token')}"}
    result = _post("https://slack.com/api/chat.postMessage",
                   {"channel": channel, "text": text}, headers=headers)
    if result["ok"] and not result["data"].get("ok", True):
        return {"ok": False, "status": "slack_error", "message": result["data"].get("error", "Slack rejected it.")}
    if result["ok"]:
        return {"ok": True, "message": f"Slack accepted the message to {channel}.", "data": result["data"]}
    return result


def _discord(user_id: int, action: str, payload: dict) -> dict:
    if not has_secret(user_id, "discord_webhook_url"):
        return _need(user_id, "discord", ["discord_webhook_url"])
    text = str(payload.get("text") or payload.get("content") or "").strip()
    if not text:
        return {"ok": False, "message": "Discord message text is empty."}
    result = _post(_token(user_id, "discord_webhook_url"), {"content": text})
    if result["ok"]:
        return {"ok": True, "message": "Discord accepted the message.", "via": "webhook"}
    return result


def _telegram(user_id: int, action: str, payload: dict) -> dict:
    from backend import db

    if not has_secret(user_id, "telegram_bot_token"):
        return _need(user_id, "telegram", ["telegram_bot_token"])
    settings = db.get_settings(user_id)
    chat = str(payload.get("chat_id") or payload.get("chat") or settings.get("telegram_default_chat") or "").strip()
    text = str(payload.get("text") or "").strip()
    if not chat or not text:
        return {"ok": False, "status": "needs_config",
                "message": "Telegram needs a chat id and message text."}
    token = _token(user_id, "telegram_bot_token")
    result = _post(f"https://api.telegram.org/bot{token}/sendMessage", {"chat_id": chat, "text": text})
    if result["ok"] and not result["data"].get("ok", True):
        return {"ok": False, "status": "telegram_error", "message": result["data"].get("description", "Telegram rejected it.")}
    if result["ok"]:
        return {"ok": True, "message": f"Telegram delivered the message to {chat}.", "data": result["data"]}
    return result


# ---------------------------------------------------------------------------
# Notion / GitHub / Jira / Linear
# ---------------------------------------------------------------------------

def _notion(user_id: int, action: str, payload: dict) -> dict:
    from backend import db

    if not has_secret(user_id, "notion_token"):
        return _need(user_id, "notion", ["notion_token"])
    headers = {
        "Authorization": f"Bearer {_token(user_id, 'notion_token')}",
        "Notion-Version": "2022-06-28",
    }
    if action == "search":
        result = _post("https://api.notion.com/v1/search", {"query": str(payload.get("query") or "")}, headers=headers)
        if not result["ok"]:
            return result
        pages = result["data"].get("results") or []
        return {"ok": True, "results": [
            {"id": page.get("id"), "url": page.get("url"),
             "title": _notion_title(page)}
            for page in pages[:20]
        ]}
    if action == "get_page":
        page_id = str(payload.get("page_id") or payload.get("id") or "").strip()
        if not page_id:
            return {"ok": False, "status": "needs_config", "message": "Give me a Notion page id to read."}
        blocks = _get(f"https://api.notion.com/v1/blocks/{page_id}/children", headers=headers,
                      params={"page_size": 100})
        if not blocks["ok"]:
            return blocks
        lines = [_notion_plain(block) for block in blocks["data"].get("results") or []]
        return {"ok": True, "page_id": page_id, "text": "\n".join(line for line in lines if line),
                "message": f"Read {len(lines)} Notion block(s)."}
    if action == "append_page":
        page_id = str(payload.get("page_id") or payload.get("id") or "").strip()
        content = str(payload.get("content") or payload.get("text") or "").strip()
        if not page_id or not content:
            return {"ok": False, "status": "needs_config", "message": "append_page needs page_id and content."}
        children = [{
            "object": "block", "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": chunk[:1900]}}]},
        } for chunk in content.split("\n\n") if chunk.strip()][:40]
        result = _patch(f"https://api.notion.com/v1/blocks/{page_id}/children",
                        {"children": children}, headers=headers)
        if result["ok"]:
            return {"ok": True, "message": f"Appended {len(children)} block(s) to the Notion page."}
        return result
    settings = db.get_settings(user_id)
    parent = str(payload.get("parent_page") or settings.get("notion_parent_page") or "").strip()
    if not parent:
        return {"ok": False, "status": "needs_config",
                "message": "Set notion_parent_page in Settings → Integrations first."}
    title = str(payload.get("title") or "Gravity note").strip()
    content = str(payload.get("content") or payload.get("text") or "").strip()
    if action == "create_task":
        body = {
            "parent": {"page_id": parent},
            "properties": {"title": {"title": [{"type": "text", "text": {"content": title}}]}},
            "children": [{
                "object": "block", "type": "to_do",
                "to_do": {"checked": False, "rich_text": [{
                    "type": "text", "text": {"content": content[:1900] or title},
                }]},
            }],
        }
        result = _post("https://api.notion.com/v1/pages", body, headers=headers)
        if result["ok"]:
            page = result["data"]
            return {"ok": True, "message": f"Created Notion task '{title}'.",
                    "url": page.get("url"), "data": page}
        return result
    body = {
        "parent": {"page_id": parent},
        "properties": {"title": {"title": [{"type": "text", "text": {"content": title}}]}},
        "children": [],
    }
    for paragraph in [chunk for chunk in content.split("\n\n") if chunk.strip()][:40]:
        body["children"].append({
            "object": "block", "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": paragraph[:1900]}}]},
        })
    result = _post("https://api.notion.com/v1/pages", body, headers=headers)
    if result["ok"]:
        page = result["data"]
        return {"ok": True, "message": f"Created the Notion page '{title}'.", "url": page.get("url"), "data": page}
    return result


def _notion_title(page: dict) -> str:
    properties = page.get("properties") or {}
    for value in properties.values():
        if value.get("type") == "title":
            return "".join(part.get("plain_text", "") for part in value.get("title") or [])
    title = page.get("title") or []
    if isinstance(title, list):
        return "".join(part.get("plain_text", "") for part in title)
    return ""


def _notion_plain(block: dict) -> str:
    for value in (block.get("type") and [block.get(block["type"])]) or []:
        rich = (value or {}).get("rich_text") or (value or {}).get("title") or []
        return "".join(part.get("plain_text") or part.get("text", {}).get("content", "") for part in rich)
    return ""


def _github(user_id: int, action: str, payload: dict) -> dict:
    from backend import db

    if not has_secret(user_id, "github_token"):
        return _need(user_id, "github", ["github_token"])
    settings = db.get_settings(user_id)
    repo = str(payload.get("repo") or settings.get("github_repo") or "").strip()
    if not repo:
        return {"ok": False, "status": "needs_config", "message": "Set github_repo (owner/name) in Settings."}
    headers = {
        "Authorization": f"Bearer {_token(user_id, 'github_token')}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if action == "create_issue":
        title = str(payload.get("title") or "").strip()
        if not title:
            return {"ok": False, "message": "Issue title is required."}
        result = _post(f"https://api.github.com/repos/{repo}/issues", {
            "title": title,
            "body": str(payload.get("body") or ""),
            "labels": payload.get("labels") or [],
        }, headers=headers)
        if result["ok"]:
            issue = result["data"]
            return {"ok": True, "message": f"Opened GitHub issue #{issue.get('number')}.",
                    "url": issue.get("html_url"), "data": issue}
        return result
    if action == "list_issues":
        result = _get(f"https://api.github.com/repos/{repo}/issues", headers=headers,
                      params={"state": str(payload.get("state") or "open"), "per_page": int(payload.get("limit") or 20)})
        if not result["ok"]:
            return result
        return {"ok": True, "issues": [
            {"number": item.get("number"), "title": item.get("title"), "url": item.get("html_url"),
             "state": item.get("state")}
            for item in result["data"] if "pull_request" not in item
        ]}
    if action == "comment_issue":
        number = payload.get("number")
        body = str(payload.get("body") or "").strip()
        if not number or not body:
            return {"ok": False, "message": "Issue number and comment body are required."}
        result = _post(f"https://api.github.com/repos/{repo}/issues/{number}/comments",
                       {"body": body}, headers=headers)
        if result["ok"]:
            return {"ok": True, "message": f"Commented on issue #{number}.", "data": result["data"]}
        return result
    if action == "create_pull":
        title = str(payload.get("title") or "").strip()
        head = str(payload.get("head") or "").strip()
        base = str(payload.get("base") or "main").strip()
        if not title or not head:
            return {"ok": False, "status": "needs_config",
                    "message": "create_pull needs a title and a head branch."}
        result = _post(f"https://api.github.com/repos/{repo}/pulls", {
            "title": title, "head": head, "base": base, "body": str(payload.get("body") or ""),
        }, headers=headers)
        if result["ok"]:
            pull = result["data"]
            return {"ok": True, "message": f"Opened PR #{pull.get('number')} into {base}.",
                    "url": pull.get("html_url"), "data": pull}
        return result
    if action == "list_pulls":
        result = _get(f"https://api.github.com/repos/{repo}/pulls", headers=headers,
                      params={"state": str(payload.get("state") or "open"),
                              "per_page": int(payload.get("limit") or 20)})
        if not result["ok"]:
            return result
        return {"ok": True, "pulls": [
            {"number": item.get("number"), "title": item.get("title"), "url": item.get("html_url"),
             "state": item.get("state")} for item in result["data"]
        ]}
    if action == "assign_issue":
        number = payload.get("number")
        assignees = payload.get("assignees") or ([payload["assignee"]] if payload.get("assignee") else [])
        if not number or not assignees:
            return {"ok": False, "status": "needs_config", "message": "assign_issue needs a number and assignees."}
        result = _post(f"https://api.github.com/repos/{repo}/issues/{number}/assignees",
                       {"assignees": assignees}, headers=headers)
        if result["ok"]:
            return {"ok": True, "message": f"Assigned issue #{number}.",
                    "data": {"assignees": [a.get("login") for a in result["data"].get("assignees") or []]
                             if isinstance(result["data"], dict) else assignees}}
        return result
    return {"ok": False, "status": "unsupported", "message": f"Unknown GitHub action: {action}"}


def _jira(user_id: int, action: str, payload: dict) -> dict:
    from backend import db

    if not has_secret(user_id, "jira_token"):
        return _need(user_id, "jira", ["jira_token"])
    settings = db.get_settings(user_id)
    base = str(payload.get("base_url") or settings.get("jira_base_url") or "").rstrip("/")
    email = str(payload.get("email") or settings.get("jira_email") or "").strip()
    project = str(payload.get("project") or settings.get("jira_project") or "").strip()
    token = _token(user_id, "jira_token")
    if not base or not email:
        return {"ok": False, "status": "needs_config",
                "message": "Set jira_base_url and jira_email in Settings → Integrations."}
    auth = (email, token)
    if action == "search":
        jql = str(payload.get("jql") or f"project = {project} ORDER BY created DESC").strip()
        with httpx.Client(timeout=TIMEOUT, auth=auth) as client:
            response = client.get(f"{base}/rest/api/3/search", params={"jql": jql, "maxResults": 20})
        result = _response(response)
        if not result["ok"]:
            return result
        return {"ok": True, "issues": [
            {"key": item.get("key"), "summary": (item.get("fields") or {}).get("summary"),
             "status": ((item.get("fields") or {}).get("status") or {}).get("name")}
            for item in result["data"].get("issues") or []
        ]}
    if not project:
        return {"ok": False, "status": "needs_config", "message": "Set jira_project in Settings."}
    summary = str(payload.get("summary") or payload.get("title") or "").strip()
    if not summary:
        return {"ok": False, "message": "Jira issue summary is required."}
    body = {
        "fields": {
            "project": {"key": project},
            "summary": summary,
            "issuetype": {"name": str(payload.get("issue_type") or "Task")},
            "description": {
                "type": "doc", "version": 1, "content": [{
                    "type": "paragraph", "content": [{
                        "type": "text", "text": str(payload.get("description") or ""),
                    }],
                }],
            },
        }
    }
    with httpx.Client(timeout=TIMEOUT, auth=auth) as client:
        response = client.post(f"{base}/rest/api/3/issue", json=body)
    result = _response(response)
    if result["ok"]:
        issue = result["data"]
        return {"ok": True, "message": f"Created Jira issue {issue.get('key')}.",
                "url": f"{base}/browse/{issue.get('key')}", "data": issue}
    return result


def _linear(user_id: int, action: str, payload: dict) -> dict:
    from backend import db

    if not has_secret(user_id, "linear_token"):
        return _need(user_id, "linear", ["linear_token"])
    settings = db.get_settings(user_id)
    team = str(payload.get("team") or settings.get("linear_team") or "").strip()
    headers = {"Authorization": _token(user_id, "linear_token"), "Content-Type": "application/json"}
    if action == "create_issue":
        title = str(payload.get("title") or "").strip()
        if not title:
            return {"ok": False, "message": "Issue title is required."}
        query = """
        mutation CreateIssue($title: String!, $description: String, $teamId: String!) {
          issueCreate(input: {title: $title, description: $description, teamId: $teamId}) {
            success issue { id identifier title url }
          }
        }"""
        result = _post("https://api.linear.app/graphql",
                       {"query": query, "variables": {
                           "title": title, "description": str(payload.get("description") or ""),
                           "teamId": str(payload.get("team_id") or team),
                       }}, headers=headers)
        if not result["ok"]:
            return result
        data = result["data"].get("data", {}).get("issueCreate", {})
        if not data.get("success"):
            return {"ok": False, "status": "linear_error",
                    "message": json.dumps(result["data"].get("errors") or "Linear rejected the issue.")[:500]}
        issue = data.get("issue") or {}
        return {"ok": True, "message": f"Created Linear issue {issue.get('identifier')}.",
                "url": issue.get("url"), "data": issue}
    if action == "list_teams":
        query = "{ teams(first: 50) { nodes { id name key } } }"
        result = _post("https://api.linear.app/graphql", {"query": query}, headers=headers)
        if not result["ok"]:
            return result
        return {"ok": True, "teams": ((result["data"].get("data") or {}).get("teams") or {}).get("nodes") or []}
    if action == "update_issue":
        issue_id = str(payload.get("issue_id") or payload.get("id") or "").strip()
        if not issue_id:
            return {"ok": False, "status": "needs_config", "message": "update_issue needs an issue_id."}
        changes = {}
        for key in ("title", "description", "stateId"):
            if payload.get(key):
                changes[key] = payload[key]
        if not changes:
            return {"ok": False, "message": "Give me a title, description or stateId to change."}
        query = """
        mutation Update($id: String!, $input: IssueUpdateInput!) {
          issueUpdate(id: $id, input: $input) { success issue { id identifier title url } }
        }"""
        result = _post("https://api.linear.app/graphql",
                       {"query": query, "variables": {"id": issue_id, "input": changes}}, headers=headers)
        if not result["ok"]:
            return result
        data = (result["data"].get("data") or {}).get("issueUpdate") or {}
        if not data.get("success"):
            return {"ok": False, "status": "linear_error",
                    "message": json.dumps(result["data"].get("errors") or "Linear rejected the update.")[:500]}
        return {"ok": True, "message": "Updated the Linear issue.", "data": data.get("issue")}
    if action == "add_comment":
        issue_id = str(payload.get("issue_id") or payload.get("id") or "").strip()
        body = str(payload.get("body") or payload.get("text") or "").strip()
        if not issue_id or not body:
            return {"ok": False, "status": "needs_config", "message": "add_comment needs issue_id and body."}
        query = """
        mutation Comment($input: CommentCreateInput!) {
          commentCreate(input: $input) { success comment { id body } }
        }"""
        result = _post("https://api.linear.app/graphql",
                       {"query": query, "variables": {"input": {"issueId": issue_id, "body": body}}},
                       headers=headers)
        if not result["ok"]:
            return result
        data = (result["data"].get("data") or {}).get("commentCreate") or {}
        if not data.get("success"):
            return {"ok": False, "status": "linear_error",
                    "message": json.dumps(result["data"].get("errors") or "Linear rejected the comment.")[:500]}
        return {"ok": True, "message": "Commented on the Linear issue.", "data": data.get("comment")}
    query = """
    query Issues($teamId: String) {
      issues(first: 25, filter: {team: {id: {eq: $teamId}}}) {
        nodes { id identifier title url state { name } }
      }
    }"""
    result = _post("https://api.linear.app/graphql", {"query": query, "variables": {"teamId": team or None}},
                   headers=headers)
    if not result["ok"]:
        return result
    nodes = result["data"].get("data", {}).get("issues", {}).get("nodes") or []
    return {"ok": True, "issues": nodes}


# ---------------------------------------------------------------------------
# Spotify / Apple Music / WhatsApp
# ---------------------------------------------------------------------------

def _spotify_access_token(user_id: int) -> tuple[str, dict | None]:
    direct = _token(user_id, "spotify_access_token")
    if direct:
        return direct, None
    client_id = _token(user_id, "spotify_client_id")
    client_secret = _token(user_id, "spotify_client_secret")
    refresh = _token(user_id, "spotify_refresh_token")
    if not (client_id and client_secret and refresh):
        return "", _need(user_id, "spotify",
                         ["spotify_refresh_token", "spotify_client_id", "spotify_client_secret"])
    with httpx.Client(timeout=TIMEOUT) as client:
        response = client.post("https://accounts.spotify.com/api/token", data={
            "grant_type": "refresh_token", "refresh_token": refresh,
            "client_id": client_id, "client_secret": client_secret,
        })
    result = _response(response)
    if not result["ok"]:
        return "", result
    token = (result["data"] or {}).get("access_token", "")
    if not token:
        return "", {"ok": False, "status": "spotify_error", "message": "Spotify returned no access token."}
    return token, None


def _spotify(user_id: int, action: str, payload: dict) -> dict:
    from backend import db

    token, error = _spotify_access_token(user_id)
    if error:
        return error
    headers = {"Authorization": f"Bearer {token}"}
    settings = db.get_settings(user_id)
    if action == "search":
        query = str(payload.get("query") or "").strip()
        kind = str(payload.get("type") or "track")
        result = _get("https://api.spotify.com/v1/search", headers=headers,
                      params={"q": query, "type": kind, "limit": int(payload.get("limit") or 5),
                              "market": settings.get("spotify_market") or "US"})
        if not result["ok"]:
            return result
        items = (result["data"].get(f"{kind}s") or {}).get("items") or []
        return {"ok": True, "results": [
            {
                "name": item.get("name"),
                "artist": ", ".join(a.get("name", "") for a in item.get("artists") or []),
                "uri": item.get("uri"),
                "url": (item.get("external_urls") or {}).get("spotify"),
            } for item in items
        ]}
    if action == "currently_playing":
        result = _get("https://api.spotify.com/v1/me/player/currently-playing", headers=headers)
        if not result["ok"]:
            return result
        data = result["data"] or {}
        item = data.get("item") or {}
        return {"ok": True, "playing": bool(data.get("is_playing")),
                "track": item.get("name"), "artist": ", ".join(a.get("name", "") for a in item.get("artists") or []),
                "progress_ms": data.get("progress_ms")}
    if action == "play":
        body = {}
        uri = payload.get("uri")
        if uri:
            body = {"uris": [uri]} if str(uri).startswith("spotify:track") else {"context_uri": uri}
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.put("https://api.spotify.com/v1/me/player/play", headers=headers, json=body)
        if response.status_code in (200, 204):
            return {"ok": True, "message": "Spotify is playing."}
        return _response(response)
    if action in {"pause", "next"}:
        endpoint = "pause" if action == "pause" else "next"
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.post(f"https://api.spotify.com/v1/me/player/{endpoint}", headers=headers)
        if response.status_code in (200, 204):
            return {"ok": True, "message": f"Spotify {endpoint}."}
        return _response(response)
    return {"ok": False, "status": "unsupported", "message": f"Unknown Spotify action: {action}"}


def _apple_music(user_id: int, action: str, payload: dict) -> dict:
    if os.uname().sysname != "Darwin":
        return {"ok": False, "status": "unsupported", "message": "Apple Music control requires macOS."}
    commands = {
        "play": 'tell application "Music" to play',
        "pause": 'tell application "Music" to pause',
        "next": 'tell application "Music" to next track',
        "previous": 'tell application "Music" to previous track',
    }
    if action == "now_playing":
        script = ('tell application "Music"\n'
                  'if player state is playing then\n'
                  'return (name of current track) & " — " & (artist of current track)\n'
                  'else\nreturn "paused"\nend if\nend tell')
        try:
            track = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8).stdout.strip()
            return {"ok": True, "playing": track != "paused", "track": track}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Apple Music control failed: {exc}"}
    script = commands.get(action)
    if not script:
        return {"ok": False, "status": "unsupported", "message": f"Unknown Apple Music action: {action}"}
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8, check=True)
        return {"ok": True, "message": f"Apple Music: {action}."}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Apple Music did not respond: {exc}"}


def _whatsapp(user_id: int, action: str, payload: dict) -> dict:
    if not workspace_browser.available(user_id):
        return {
            "ok": False, "status": "bridge_unavailable", "needs_extension": True,
            "message": "WhatsApp Web needs the Gravity browser extension to be connected.",
        }
    return workspace_browser.whatsapp_send(
        user_id, str(payload.get("to") or payload.get("contact") or ""), str(payload.get("message") or ""),
    )


_HANDLERS = {
    "slack": _slack,
    "discord": _discord,
    "telegram": _telegram,
    "notion": _notion,
    "github": _github,
    "jira": _jira,
    "linear": _linear,
    "spotify": _spotify,
    "apple_music": _apple_music,
    "whatsapp": _whatsapp,
}


def run(user_id: int, service: str, action: str, payload: Optional[dict] = None) -> dict:
    service = (service or "").strip().lower()
    handler = _HANDLERS.get(service)
    if not handler:
        return {"ok": False, "status": "unsupported",
                "message": f"Unknown integration '{service}'. Available: {', '.join(sorted(_HANDLERS))}."}
    meta = SERVICES[service]
    if action not in meta["actions"]:
        return {"ok": False, "status": "unsupported",
                "message": f"{meta['label']} does not support '{action}'. Try: {', '.join(meta['actions'])}."}
    try:
        result = handler(user_id, action, payload or {})
    except httpx.HTTPError as exc:
        result = {"ok": False, "status": "network_error", "message": f"{meta['label']} request failed: {exc}"}
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "status": "error", "message": f"{type(exc).__name__}: {exc}"}
    result.setdefault("ok", False)
    result["service"] = service
    result["action"] = action
    from backend import db

    db.add_integration_usage(user_id, service, action, "success" if result.get("ok") else result.get("status", "error"))
    return result
