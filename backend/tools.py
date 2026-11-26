"""The real action layer for Gravity AI.

Each function below performs a visible action (database write, email send, file
creation, native desktop control). The LLM only chooses tools and arguments;
these functions are the source of truth and audit everything they do.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional
from urllib.parse import quote_plus

import httpx

from backend import (bridge, browser_actions, calendar_check, db, google_api, guard, integrations, knowledge_store,
                     memory as memory_engine, oauth_google, oauth_openai, ocr, progress, screen_presence,
                     undo, updates, vision, workspace_browser)
from backend.computer_control import controller
from backend.secrets_store import get_key

CURRENCY_MAP = {"₹": "INR", "rs": "INR", "rupee": "INR", "rupees": "INR", "inr": "INR",
                "$": "USD", "dollar": "USD", "dollars": "USD", "usd": "USD",
                "€": "EUR", "euro": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP"}


@dataclass
class ToolContext:
    user_id: int
    transcript: str = ""
    source: str = "voice"
    model: str = ""
    settings: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.settings:
            self.settings = db.get_settings(self.user_id)


def _normalize_currency(value: str) -> str:
    return CURRENCY_MAP.get((value or "INR").strip().lower(), (value or "INR").upper()[:8])


def _parse_dt(value: str) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone()


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.replace(microsecond=0).isoformat() if dt else None


def _human(dt_value: Optional[str]) -> str:
    dt = _parse_dt(dt_value or "")
    if not dt:
        return "no due date"
    now = datetime.now().astimezone()
    days = (dt.date() - now.date()).days
    time_text = dt.strftime("%I:%M %p").lstrip("0")
    if days == 0:
        return f"today at {time_text}"
    if days == 1:
        return f"tomorrow at {time_text}"
    if 1 < days < 7:
        return f"{dt.strftime('%A')} at {time_text}"
    return dt.strftime("%b %d at %I:%M %p").replace(" 0", " ")


def _priority(value: str) -> str:
    value = (value or "medium").lower()
    return value if value in {"low", "medium", "high", "urgent"} else "medium"


def _email_ok(value: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value or ""))


def _audit(ctx: ToolContext, tool: str, args: dict, result: dict) -> None:
    status = "success" if result.get("ok") else result.get("status", "error")
    db.add_audit(
        ctx.user_id,
        transcript=ctx.transcript,
        intent=tool,
        tool=tool,
        tool_input=args,
        tool_result=result,
        status=status,
        source=ctx.source,
        model=ctx.model,
    )


# ---------------------------------------------------------------------------
# Tool schemas (OpenAI-compatible function format)
# ---------------------------------------------------------------------------

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "log_expense",
            "description": "Record a real expense in the user's ledger. Use for purchases, bills, fares, food, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short description, e.g. Lunch at cafeteria"},
                    "amount": {"type": "number"},
                    "currency": {"type": "string", "description": "INR, USD, EUR, GBP, or a symbol"},
                    "category": {"type": "string", "description": "Food, Travel, Education, Bills, Shopping, Health, Other"},
                    "payment_method": {"type": "string"},
                    "notes": {"type": "string"},
                    "spent_at": {"type": "string", "description": "ISO 8601 datetime; omit for now"}
                },
                "required": ["title", "amount"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_task",
            "description": "Create a real reminder/task with an optional due date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "due_at": {"type": "string", "description": "ISO 8601 local datetime, e.g. 2026-11-06T09:00:00+05:30"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                    "category": {"type": "string"},
                    "notes": {"type": "string"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "Open a real grievance/support ticket with triage priority and department.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "department": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "draft_email",
            "description": ("Save an email draft. Uses the connected Gmail account when available; "
                            "otherwise saves a local draft. Use when the user says draft/write but not send."),
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"}
                },
                "required": ["to", "subject", "body"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "send_email",
            "description": ("Send a real email. Uses connected Gmail when available, otherwise the user's "
                            "SMTP server, otherwise the signed-in Gmail session in their browser. A browser "
                            "send is only reported as sent when Gmail confirms it. Never claims success "
                            "if it cannot confirm."),
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"}
                },
                "required": ["to", "subject", "body"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": ("Save a durable fact or preference about the user so it is available in "
                            "future conversations. Use for 'remember that I ...' requests."),
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "The fact or preference to remember"},
                    "tags": {"type": "string"}
                },
                "required": ["content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "forget_memory",
            "description": "Delete a saved memory by id, or delete the closest match to a query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "memory_id": {"type": "integer"},
                    "query": {"type": "string"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_memories",
            "description": "List the durable facts and preferences Gravity remembers about the user.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_screen",
            "description": ("Capture the screen and read every visible line of text with OCR. Use for "
                            "'what does this say', 'read this page', or to inspect the result of an action."),
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "click_text",
            "description": ("Click visible text on the screen using OCR. Use when a web app has no "
                            "reliable keyboard shortcut, e.g. clicking a visible 'Send' button."),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Visible label to click, e.g. Send"},
                    "button": {"type": "string", "description": "left or right"}
                },
                "required": ["text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_reminders",
            "description": "Deliver any reminders that are due right now and report what fired.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": "Save a durable note to the user's Markdown knowledge store.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "tags": {"type": "string"}
                },
                "required": ["title", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_notes",
            "description": "Search the user's personal notes and knowledge base.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_calendar_event",
            "description": ("Create a real calendar event. Uses Google Calendar when connected, and always writes "
                            "a local .ics record."),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "starts_at": {"type": "string", "description": "ISO 8601 local datetime"},
                    "ends_at": {"type": "string", "description": "ISO 8601 local datetime"},
                    "location": {"type": "string"},
                    "notes": {"type": "string"}
                },
                "required": ["title", "starts_at"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_calendar_events",
            "description": "List upcoming calendar events from Google Calendar, or local events when Google is not connected.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer"}}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "export_expenses",
            "description": "Export the user's expense ledger to a real CSV file.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Open a native macOS application by name.",
            "parameters": {
                "type": "object",
                "properties": {"app_name": {"type": "string"}},
                "required": ["app_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Open an http(s) URL in the default browser.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "play_youtube",
            "description": ("Play a song, artist, album or video on YouTube. Resolves the best match and "
                            "opens the video with autoplay. Use this for any request like "
                            "'play <something> on YouTube' instead of only opening a search page."),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Song, artist, album or video to play."}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "control_mouse",
            "description": "Move or click the real macOS mouse pointer. Requires Accessibility permission.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["move", "click", "double_click", "right_click"]},
                    "x": {"type": "number"},
                    "y": {"type": "number"}
                },
                "required": ["action", "x", "y"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type real text into the currently focused macOS app.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "press_key",
            "description": "Press a real key or shortcut, e.g. enter, tab, escape, cmd+space, cmd+c, cmd+v, cmd+tab.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": "Capture the real desktop screen (requires Screen Recording permission).",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard",
            "description": "Read or write the macOS clipboard.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["read", "write"]},
                    "text": {"type": "string"}
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notify",
            "description": "Show a real macOS notification.",
            "parameters": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "message": {"type": "string"}},
                "required": ["title", "message"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_shortcut",
            "description": "Run a named Apple Shortcut installed on this Mac.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_status",
            "description": "Get live system status: time, active app, mouse position, permissions, and counts.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_data",
            "description": "Read the user's real records. Use before answering questions about their data.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["expenses", "tasks", "tickets", "notes", "emails"]},
                    "limit": {"type": "integer"}
                },
                "required": ["kind"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_task",
            "description": "Mark a task complete/incomplete by id.",
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "integer"}, "completed": {"type": "boolean"}},
                "required": ["task_id", "completed"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_ticket",
            "description": "Change a ticket status by id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "integer"},
                    "status": {"type": "string", "enum": ["open", "in_progress", "resolved"]}
                },
                "required": ["ticket_id", "status"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "append_to_sheet",
            "description": ("Append a row to Google Sheets when the user is connected; otherwise use the configured "
                            "Apps Script/Zapier webhook."),
            "parameters": {
                "type": "object",
                "properties": {
                    "values": {"type": "object", "description": "Column/value pairs to append"},
                    "spreadsheet_id": {"type": "string", "description": "Google Sheets ID; defaults to the saved sheet"},
                    "range": {"type": "string", "description": "A1 range or sheet name, e.g. Sheet1!A1"},
                    "sheet_title": {"type": "string", "description": "Sheet tab name for header alignment"}
                },
                "required": ["values"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_sheet",
            "description": ("Create a new Google Sheets spreadsheet in the connected Google account, or in "
                            "the user's signed-in browser when Google OAuth is not connected."),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "sheet_title": {"type": "string"},
                    "values": {"type": "array", "items": {"type": "array", "items": {}},
                               "description": "Optional rows to paste into the new sheet"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_sheet",
            "description": "Read values from a Google Sheets spreadsheet.",
            "parameters": {
                "type": "object",
                "properties": {
                    "spreadsheet_id": {"type": "string"},
                    "range": {"type": "string", "description": "A1 notation, e.g. Sheet1!A1:D20"}
                },
                "required": ["spreadsheet_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_gmail",
            "description": "Search the connected Gmail mailbox with a Gmail query (e.g. from:alice subject:invoice).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_gmail",
            "description": "Read a specific Gmail message by id.",
            "parameters": {
                "type": "object",
                "properties": {"message_id": {"type": "string"}},
                "required": ["message_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_doc",
            "description": "Create a new Google Doc with optional initial text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "text": {"type": "string"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "append_to_doc",
            "description": "Append text to the end of an existing Google Doc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {"type": "string"},
                    "text": {"type": "string"}
                },
                "required": ["document_id", "text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_doc",
            "description": "Read the text of a Google Doc by id.",
            "parameters": {
                "type": "object",
                "properties": {"document_id": {"type": "string"}},
                "required": ["document_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_drive",
            "description": "Search Google Drive for files and folders, using the signed-in browser when available.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_integration",
            "description": ("Call a real third-party integration the user has connected: Slack, Discord, Telegram, "
                            "Notion, GitHub, Jira, Linear, Spotify, Apple Music or WhatsApp. Returns needs_setup "
                            "with the exact missing keys when a service is not configured."),
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "enum": ["slack", "discord", "telegram", "notion", "github",
                                                           "jira", "linear", "spotify", "apple_music", "whatsapp"]},
                    "action": {"type": "string", "description": "For example post_message, create_issue, play, search"},
                    "payload": {"type": "object", "description": "Action-specific fields such as text, title, channel, query"}
                },
                "required": ["service", "action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "send_whatsapp",
            "description": "Send a WhatsApp Web message to a contact through the signed-in browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "Contact or group name exactly as it appears in WhatsApp"},
                    "message": {"type": "string"}
                },
                "required": ["to", "message"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_routine",
            "description": ("Create a saved multi-step automation. Each step is a real Gravity tool call. "
                            "A schedule can be natural language such as 'every weekday at 8:30am', "
                            "'every 2 hours' or an ISO datetime. Scheduled routines ask for approval first."),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "schedule": {"type": "string"},
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"tool": {"type": "string"}, "args": {"type": "object"}},
                            "required": ["tool"]
                        }
                    }
                },
                "required": ["name", "steps"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_routines",
            "description": "List saved routines, their next run, recent runs and anything waiting for approval.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_routine",
            "description": "Run a saved routine now by id or name. Runs that need approval return an approval to confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "routine_id": {"type": "integer"},
                    "name": {"type": "string"},
                    "approved": {"type": "boolean", "description": "Only true after the user explicitly approved this run"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_routine",
            "description": "Delete a saved routine by id or name.",
            "parameters": {
                "type": "object",
                "properties": {"routine_id": {"type": "integer"}, "name": {"type": "string"}}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "approve_action",
            "description": "Approve or reject the pending routine action. Only call after the user says yes or no.",
            "parameters": {
                "type": "object",
                "properties": {
                    "approval_id": {"type": "integer"},
                    "approve": {"type": "boolean"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "undo_last",
            "description": "Undo the most recent reversible action, such as a task, expense, note, memory, draft or local event.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "bridge_status",
            "description": "Check whether the Gravity browser extension is connected, and optionally rotate its token.",
            "parameters": {"type": "object", "properties": {"rotate": {"type": "boolean"}}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "mcp_status",
            "description": "Check the local MCP server, available tools, plugins and its access token.",
            "parameters": {"type": "object", "properties": {"rotate": {"type": "boolean"}}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "companion_pair",
            "description": "Generate a single-use code to pair a Telegram chat with Gravity for remote control.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notify_phone",
            "description": "Send a message to the user's linked Telegram companion chats.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_updates",
            "description": "Check the configured update feed for a newer Gravity build without installing it.",
            "parameters": {"type": "object", "properties": {"force": {"type": "boolean"}}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "describe_screen",
            "description": ("Understand the screen with the connected ChatGPT vision model. Use for questions about "
                            "layout, charts, images or what to do next, not just literal text."),
            "parameters": {
                "type": "object",
                "properties": {"prompt": {"type": "string", "description": "What to answer about the screen"}}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "invoice_total",
            "description": ("Read the total payable from an invoice or bill currently open on screen using OCR; "
                            "uses the connected model only when the amount is ambiguous."),
            "parameters": {"type": "object", "properties": {
                "hint": {"type": "string", "description": "Optional context such as 'invoice total'"}
            }}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "translate_screen",
            "description": ("Translate the text currently visible on screen into another language using the "
                            "connected model. Reports needs_setup when no model is connected."),
            "parameters": {
                "type": "object",
                "properties": {
                    "target_language": {"type": "string", "description": "e.g. Hindi, Spanish, hi, es"},
                    "text": {"type": "string", "description": "Optional text to translate instead of the screen"}
                },
                "required": ["target_language"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "screen_watch",
            "description": ("Start or stop live screen presence: translate new on-screen text, read it aloud, "
                            "report changes, or run screen-only live vision from a real screenshot. "
                            "Uses real OCR polling every few seconds."),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["start", "stop", "status"]},
                    "mode": {"type": "string", "enum": ["translate", "read", "changes", "vision"]},
                    "language": {"type": "string", "description": "Target language for translate mode"},
                    "interval": {"type": "number", "description": "Seconds between screen reads, minimum 1.5"},
                    "prompt": {"type": "string", "description": "Question for screen-only live vision mode"}
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "expense_from_screen",
            "description": "Log the total from a visible invoice as a real expense after reading it with OCR.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "note_from_screen",
            "description": "Save the text currently visible on screen as a real Gravity note.",
            "parameters": {"type": "object", "properties": {
                "title": {"type": "string"}
            }}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "what_changed_on_screen",
            "description": "Report what new text appeared on screen since Gravity last looked.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
]


TOOL_NAMES = {schema["function"]["name"] for schema in TOOL_SCHEMAS}


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def execute_tool(name: str, args: dict, ctx: ToolContext) -> dict:
    args = args or {}
    plan = progress.plan(ctx.user_id)
    total = len(plan.get("steps") or [])
    step = total and next((item.get("index", 0) for item in plan["steps"]
                           if item.get("tool") == name and item.get("status") != "done"), 0)

    # Check a real double-booking before asking for confirmation, so the person
    # is not asked twice ("confirm", then "book anyway") for the same event.
    if (name == "create_calendar_event" and not args.get("ignore_conflict")
            and ctx.source not in {"routine", "system", "background"}):
        clashes = calendar_check.conflicts(
            ctx.user_id,
            str(args.get("starts_at") or args.get("start") or ""),
            str(args.get("ends_at") or args.get("end") or ""),
        )
        if clashes:
            title = str(args.get("title") or "Untitled")
            db.set_pending_action(ctx.user_id, {
                "kind": "calendar_override", "args": dict(args), "created_at": time.time(),
            })
            blocked = {
                "ok": False, "status": "calendar_conflict", "conflicts": clashes,
                "message": calendar_check.message_for(clashes, title),
                "data": {"title": title, "starts_at": args.get("starts_at", ""),
                         "ends_at": args.get("ends_at", "")},
            }
            progress.publish(ctx.user_id, "tool", name, stage="confirm", tool=name,
                             status="waiting", step=step, total=total,
                             detail=blocked["message"], destructive=True)
            _audit(ctx, name, args, blocked)
            return blocked

    blocked = guard.evaluate(name, args, ctx)
    if blocked:
        progress.publish(ctx.user_id, "tool", name, stage="confirm", tool=name,
                         status="waiting", step=step, total=total,
                         detail=blocked.get("message", ""), destructive=True)
        _audit(ctx, name, args, blocked)
        return blocked
    progress.tool_started(ctx.user_id, name, args, step=step, total=total)
    try:
        fn = globals().get(f"_tool_{name}")
        if not fn:
            result = {"ok": False, "message": f"Unknown tool: {name}"}
        else:
            result = fn(args, ctx)
        if not isinstance(result, dict):
            result = {"ok": True, "result": result}
        result.setdefault("ok", False)
        if result.get("ok"):
            try:
                undo.record(ctx.user_id, name, args, result)
            except Exception:  # noqa: BLE001 - undo bookkeeping must not break the action
                pass
    except ValueError as exc:
        result = {"ok": False, "message": str(exc)}
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
    progress.tool_finished(ctx.user_id, name, result, step=step, total=total)
    if plan.get("steps"):
        for item in plan["steps"]:
            if item.get("tool") == name and item.get("status") == "pending":
                item["status"] = "done" if result.get("ok") else "error"
                break
        progress.publish_plan(ctx.user_id, plan["steps"], source=plan.get("source") or "agent")
    _audit(ctx, name, args, result)
    return result


def _tool_log_expense(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    amount = float(args.get("amount") or 0)
    row = db.add_expense(
        ctx.user_id,
        title=title,
        amount=amount,
        currency=_normalize_currency(str(args.get("currency") or "INR")),
        category=str(args.get("category") or "General").strip(),
        payment_method=str(args.get("payment_method") or "Card").strip(),
        notes=str(args.get("notes") or ""),
        spent_at=_iso(_parse_dt(str(args.get("spent_at") or ""))) or None,
    )
    return {"ok": True, "message": f"Logged {row['currency']} {row['amount']:g} for {row['title']} under {row['category']}.",
            "data": row}


def _tool_create_task(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Task title is required."}
    due = _parse_dt(str(args.get("due_at") or ""))
    row = db.add_task(
        ctx.user_id, title=title, due_at=_iso(due), priority=_priority(str(args.get("priority") or "medium")),
        category=str(args.get("category") or "General"), notes=str(args.get("notes") or ""),
    )
    return {"ok": True, "message": f"Reminder set for {row['title']} ({_human(row['due_at'])}).", "data": row}


def _tool_create_ticket(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Ticket title is required."}
    row = db.add_ticket(
        ctx.user_id, title=title, description=str(args.get("description") or ""),
        department=str(args.get("department") or "General Support"),
        priority=_priority(str(args.get("priority") or "medium")),
    )
    return {"ok": True, "message": f"Ticket {row['ticket_number']} opened for {row['department']} ({row['priority']} priority).",
            "data": row}


def _validate_email(args: dict) -> tuple[str, str, str] | dict:
    to = str(args.get("to") or "").strip()
    subject = str(args.get("subject") or "").strip()
    body = str(args.get("body") or "").strip()
    if not _email_ok(to):
        return {"ok": False, "message": f"'{to}' is not a valid email address."}
    if not subject:
        return {"ok": False, "message": "Email subject is required."}
    if not body:
        return {"ok": False, "message": "Email body is required."}
    return to, subject, body


def _google_workspace_ready(user_id: int) -> bool:
    return bool(oauth_google.access_token_silent(user_id, "workspace"))


def _tool_draft_email(args: dict, ctx: ToolContext) -> dict:
    parsed = _validate_email(args)
    if isinstance(parsed, dict):
        return parsed
    to, subject, body = parsed
    cc = str(args.get("cc") or "").strip()
    bcc = str(args.get("bcc") or "").strip()
    attachments = args.get("attachments") if isinstance(args.get("attachments"), list) else []

    # Preferred no-OAuth path: the installed extension drives the signed-in
    # Gmail tab directly. Only fall through when the bridge is unavailable.
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.gmail_draft(ctx.user_id, to, subject, body, cc, bcc, attachments)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            row = db.add_email(ctx.user_id, to, subject, body, status="draft", cc=cc, bcc=bcc,
                               attachments=json.dumps(attachments), provider="gmail_browser")
            if result.get("ok"):
                return {
                    "ok": True, "sent": False, "draft_open": True,
                    "message": result.get("message") or f"Gmail draft saved for {to}.",
                    "data": {**row, "bridge": result},
                    "preview_url": "https://mail.google.com/mail/u/0/#drafts",
                }
            return {"ok": False, "sent": False, "message": result.get("message") or "Gmail did not open the draft.",
                    "data": {**row, "bridge": result}}

    if _google_workspace_ready(ctx.user_id):
        try:
            result = google_api.gmail_draft(ctx.user_id, to, subject, body,
                                            str(ctx.settings.get("email_from") or ""))
            row = db.add_email(ctx.user_id, to, subject, body, status="draft")
            return {
                "ok": True,
                "message": f"Gmail draft saved for {to}.",
                "data": {**row, "gmail": result},
                "preview_url": "https://mail.google.com/mail/u/0/#drafts",
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Gmail rejected the draft: {exc}"}

    # No OAuth and no SMTP: open a real Gmail draft in the user's browser.
    browser = browser_actions.open_gmail_draft(to, subject, body)
    row = db.add_email(ctx.user_id, to, subject, body, status="draft")
    if browser.get("ok"):
        return {
            "ok": True,
            "sent": False,
            "draft_open": True,
            "message": f"Opened a Gmail draft to {to} in your browser. Review it and press Send.",
            "data": {**row, "browser": browser},
            "preview_url": browser.get("url", ""),
        }
    return {
        "ok": False,
        "sent": False,
        "needs_setup": "google_login" if browser.get("needs_login") else "browser",
        "message": (browser.get("message") or
                    "I saved the draft locally, but could not open Gmail in your browser."),
        "data": row,
    }


def _tool_send_email(args: dict, ctx: ToolContext) -> dict:
    parsed = _validate_email(args)
    if isinstance(parsed, dict):
        return parsed
    to, subject, body = parsed
    settings = ctx.settings
    cc = str(args.get("cc") or "").strip()
    bcc = str(args.get("bcc") or "").strip()
    attachments = args.get("attachments") if isinstance(args.get("attachments"), list) else []

    # Preferred no-OAuth path: drive the signed-in Gmail tab through the
    # extension. The extension only reports sent=true after Gmail confirms it.
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.gmail_send(ctx.user_id, to, subject, body, cc, bcc, attachments)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            if result.get("sent") and result.get("confirmed"):
                row = db.add_email(ctx.user_id, to, subject, body, status="sent", cc=cc, bcc=bcc,
                                   attachments=json.dumps(attachments), provider="gmail_browser")
                return {
                    "ok": True, "sent": True,
                    "message": result.get("message") or f"Email sent to {to}, and Gmail confirmed it.",
                    "data": {**row, "bridge": result},
                    "preview_url": "https://mail.google.com/mail/u/0/#sent",
                }
            row = db.add_email(ctx.user_id, to, subject, body, status="draft", cc=cc, bcc=bcc,
                               attachments=json.dumps(attachments), provider="gmail_browser")
            return {
                "ok": bool(result.get("ok")), "sent": False, "draft_open": bool(result.get("draft_open")),
                "status": result.get("status", "unconfirmed"),
                "message": result.get("message") or (
                    f"I filled in the Gmail message to {to} but Gmail did not confirm the send, "
                    "so I am not claiming it was sent."),
                "data": {**row, "bridge": result},
                "preview_url": "https://mail.google.com/mail/u/0/#drafts",
            }

    if _google_workspace_ready(ctx.user_id):
        try:
            result = google_api.gmail_send(ctx.user_id, to, subject, body,
                                           str(settings.get("email_from") or ""))
            row = db.add_email(ctx.user_id, to, subject, body, status="sent")
            return {
                "ok": True,
                "sent": True,
                "message": f"Email sent to {to} through Gmail.",
                "data": {**row, "gmail": result},
                "preview_url": "https://mail.google.com/mail/u/0/#sent",
            }
        except Exception as exc:  # noqa: BLE001
            row = db.add_email(ctx.user_id, to, subject, body, status="failed", error=str(exc)[:500])
            return {"ok": False, "sent": False, "message": f"Gmail rejected the send: {exc}", "data": row}

    host = settings.get("smtp_host", "").strip()
    user = settings.get("smtp_user", "").strip()
    password = get_key(ctx.user_id, "smtp_password")
    sender = settings.get("email_from", "").strip() or user

    if not (host and user and password and sender):
        # No OAuth and no SMTP. Use the browser session the user is already
        # signed into, and only claim success if Gmail confirms it.
        browser = browser_actions.send_gmail(to, subject, body)
        if browser.get("sent"):
            row = db.add_email(ctx.user_id, to, subject, body, status="sent")
            return {
                "ok": True,
                "sent": True,
                "message": f"Email sent to {to} from your Gmail account, and Gmail confirmed it.",
                "data": {**row, "browser": browser},
                "preview_url": "https://mail.google.com/mail/u/0/#sent",
            }
        row = db.add_email(ctx.user_id, to, subject, body, status="draft")
        if browser.get("ok"):
            return {
                "ok": True,
                "sent": False,
                "draft_open": True,
                "message": (browser.get("message") or
                            f"I opened Gmail with the message to {to}, but I could not confirm the send. "
                            "Review it and press Send."),
                "data": {**row, "browser": browser},
                "preview_url": browser.get("url", ""),
            }
        return {
            "ok": False,
            "sent": False,
            "status": browser.get("status", "error"),
            "needs_setup": "google_login" if browser.get("needs_login") else "browser",
            "message": browser.get("message") or "I could not send through the browser.",
            "data": row,
        }

    import smtplib
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    port = int(settings.get("smtp_port") or 587)
    security = (settings.get("smtp_security") or "starttls").lower()
    try:
        if security == "ssl" or port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=25)
        else:
            server = smtplib.SMTP(host, port, timeout=25)
            if security != "none":
                server.starttls()
        server.login(user, password)
        server.send_message(msg)
        server.quit()
        row = db.add_email(ctx.user_id, to, subject, body, status="sent")
        return {"ok": True, "sent": True, "message": f"Email sent to {to}.", "data": row}
    except Exception as exc:  # noqa: BLE001
        row = db.add_email(ctx.user_id, to, subject, body, status="failed", error=str(exc)[:500])
        return {"ok": False, "sent": False, "message": f"SMTP rejected the send: {exc}", "data": row}


def _tool_save_note(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "Note").strip()
    content = str(args.get("content") or "").strip()
    if not content:
        return {"ok": False, "message": "Note content is empty."}
    tags = str(args.get("tags") or "")
    path = knowledge_store.save_note(ctx.user_id, title, content, tags)
    row = db.add_note(ctx.user_id, title, content, tags, path)
    return {"ok": True, "message": f"Saved note '{title}' to your knowledge base.", "data": row}


def _tool_search_notes(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("query") or "").strip()
    rows = db.search_notes(ctx.user_id, query, limit=8)
    return {"ok": True, "count": len(rows),
            "message": f"Found {len(rows)} note(s) matching '{query}'.",
            "data": [{"id": r["id"], "title": r["title"], "content": r["content"][:800], "updated_at": r["updated_at"]}
                     for r in rows]}


def _tool_create_calendar_event(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    start = _parse_dt(str(args.get("starts_at") or ""))
    if not title or not start:
        return {"ok": False, "message": "Event title and a valid start time are required."}
    end = _parse_dt(str(args.get("ends_at") or "")) or (start + timedelta(hours=1))
    location = str(args.get("location") or "")
    notes = str(args.get("notes") or "")
    # execute_tool() checks for a real conflict before the confirmation gate.
    # This keeps direct handler calls from silently double-booking too.
    if not args.get("ignore_conflict"):
        clashes = calendar_check.conflicts(ctx.user_id, _iso(start), _iso(end))
        if clashes:
            return {
                "ok": False, "status": "calendar_conflict", "conflicts": clashes,
                "message": calendar_check.message_for(clashes, title),
                "data": {"title": title, "starts_at": _iso(start), "ends_at": _iso(end)},
            }
    path = knowledge_store.write_event_ics(
        ctx.user_id, title, _iso(start), _iso(end), location, notes,
    )
    row = db.add_event(ctx.user_id, title, _iso(start), _iso(end), location, notes, path)

    if workspace_browser.available(ctx.user_id):
        dates = f"{start.strftime('%Y%m%dT%H%M%S')}/{end.strftime('%Y%m%dT%H%M%S')}"
        bridged = workspace_browser.calendar_create(ctx.user_id, title, dates, notes, location)
        if bridged.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {
                "ok": bool(bridged.get("ok")),
                "created": bool(bridged.get("created")),
                "message": bridged.get("message") or f"Calendar {'confirmed' if bridged.get('created') else 'did not confirm'} '{title}'.",
                "data": {**row, "bridge": bridged},
                "file": path,
                "preview_url": bridged.get("url", ""),
                "via": "extension",
            }

    google_event = None
    if _google_workspace_ready(ctx.user_id):
        try:
            google_event = google_api.calendar_create(
                ctx.user_id, title, _iso(start), _iso(end), location, notes,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "message": f"Google Calendar rejected the event: {exc}",
                "data": {**row, "google_error": str(exc)},
                "file": path,
            }

    message = f"Calendar event '{title}' created for {_human(row['starts_at'])}"
    message += " in Google Calendar." if google_event else "."
    return {
        "ok": True,
        "message": message,
        "data": {**row, "google": google_event},
        "file": path,
        "preview_url": (google_event or {}).get("html_link") or "",
    }


def _tool_list_calendar_events(args: dict, ctx: ToolContext) -> dict:
    limit = max(1, min(int(args.get("limit") or 10), 50))
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.calendar_list(ctx.user_id, limit)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")),
                    "message": result.get("message") or f"Read {result.get('count', 0)} visible calendar event(s).",
                    "data": result.get("events") or [], "via": "extension"}
    if _google_workspace_ready(ctx.user_id):
        try:
            rows = google_api.calendar_list(ctx.user_id, limit=limit)
            return {"ok": True, "message": f"Read {len(rows)} Google Calendar event(s).", "data": rows}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Could not read Google Calendar: {exc}"}
    rows = db.list_events(ctx.user_id)[:limit]
    return {"ok": True, "message": f"Read {len(rows)} local event(s). Google Calendar is not connected.", "data": rows}


def _tool_export_expenses(args: dict, ctx: ToolContext) -> dict:
    rows = db.list_expenses(ctx.user_id)
    folder = knowledge_store.export_dir(ctx.user_id)
    path = os.path.join(folder, f"expenses-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(db.expenses_csv(ctx.user_id))
    return {"ok": True, "message": f"Exported {len(rows)} expense(s) to CSV.", "file": path, "count": len(rows)}


def _tool_open_app(args: dict, ctx: ToolContext) -> dict:
    result = controller.open_app(str(args.get("app_name") or ""))
    ok = result.get("status") == "success"
    return {"ok": ok, "message": f"Opened {result.get('app')}." if ok else result.get("message", "Could not open app."),
            "data": result}


def _tool_open_url(args: dict, ctx: ToolContext) -> dict:
    result = controller.open_url(str(args.get("url") or ""))
    ok = result.get("status") == "success"
    return {"ok": ok, "message": f"Opened {args.get('url')}." if ok else result.get("message", "Could not open URL."),
            "data": result}


YOUTUBE_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")


def _youtube_first_video(query: str) -> tuple[Optional[str], str]:
    """Resolve a search phrase to the top YouTube video id and title."""
    url = "https://www.youtube.com/results?search_query=" + quote_plus(query) + "&sp=EgIQAQ%253D%253D"
    headers = {
        "User-Agent": YOUTUBE_UA,
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "CONSENT=YES+cb.20220419-08-p0.en+FX+111",
    }
    try:
        response = httpx.get(url, headers=headers, timeout=12, follow_redirects=True)
    except Exception:  # noqa: BLE001
        return None, ""
    if response.status_code != 200:
        return None, ""
    text = response.text
    match = re.search(
        r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".{0,2000}?'
        r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"\}\]',
        text,
        re.S,
    )
    if match:
        title = ""
        try:
            title = json.loads(f'"{match.group(2)}"').strip()
        except Exception:  # noqa: BLE001
            title = match.group(2)
        return match.group(1), title
    ids = re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', text)
    if not ids:
        ids = re.findall(r"/vi/([A-Za-z0-9_-]{11})/", text)
    return (ids[0] if ids else None), ""


def _youtube_title(video_id: str) -> str:
    try:
        response = httpx.get(
            f"https://www.youtube.com/oembed?url=https%3A//www.youtube.com/watch%3Fv%3D{video_id}&format=json",
            headers={"User-Agent": YOUTUBE_UA},
            timeout=8,
        )
        if response.status_code == 200:
            return str(response.json().get("title") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _tool_play_youtube(args: dict, ctx: ToolContext) -> dict:
    query = re.sub(r"\s+", " ", str(args.get("query") or "")).strip(" .")
    query = re.sub(r"\b(?:on|via|from)\s+you\s?tube\b", "", query, flags=re.I).strip(" .")
    if not query:
        return {"ok": False, "message": "Tell me what to play and I will open it on YouTube."}

    video_id, scraped_title = _youtube_first_video(query)
    if not video_id:
        search_url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        result = controller.open_url(search_url)
        ok = result.get("status") == "success"
        return {
            "ok": ok,
            "message": (f'I could not pick a specific video, so I opened YouTube search for "{query}".'
                        if ok else result.get("message", "Could not open YouTube.")),
            "data": {"query": query, "search_url": search_url, "autoplay": False},
        }

    title = _youtube_title(video_id) or scraped_title
    watch_url = f"https://www.youtube.com/watch?v={video_id}&autoplay=1&mute=0"
    result = controller.open_url(watch_url)
    ok = result.get("status") == "success"
    label = f'"{title}"' if title else "the best match"
    return {
        "ok": ok,
        "message": (f"Playing {label} on YouTube." if ok
                    else result.get("message", "Could not open YouTube.")),
        "data": {"query": query, "video_id": video_id, "title": title,
                 "url": watch_url, "autoplay": True, "opened": ok},
    }


def _tool_control_mouse(args: dict, ctx: ToolContext) -> dict:
    action = str(args.get("action") or "move")
    x, y = float(args.get("x") or 0), float(args.get("y") or 0)
    if action == "click":
        result = controller.click(x, y)
    elif action == "double_click":
        result = controller.click(x, y, clicks=2)
    elif action == "right_click":
        result = controller.click(x, y, button="right")
    else:
        result = controller.move_mouse(x, y)
    ok = result.get("status") == "success"
    return {"ok": ok, "status": result.get("status", "error"),
            "message": f"{action.replace('_', ' ').title()} at ({x:g}, {y:g})." if ok else result.get("message", "Desktop control failed."),
            "data": result}


def _tool_type_text(args: dict, ctx: ToolContext) -> dict:
    text = str(args.get("text") or "")
    result = controller.type_text(text)
    ok = result.get("status") == "success"
    return {"ok": ok, "status": result.get("status", "error"),
            "message": f"Typed {len(text)} characters." if ok else result.get("message", "Typing failed."),
            "data": result}


def _tool_press_key(args: dict, ctx: ToolContext) -> dict:
    key = str(args.get("key") or "")
    result = controller.press_key(key)
    ok = result.get("status") == "success"
    return {"ok": ok, "status": result.get("status", "error"),
            "message": f"Pressed {key}." if ok else result.get("message", "Key press failed."), "data": result}


def _tool_take_screenshot(args: dict, ctx: ToolContext) -> dict:
    result = controller.screenshot()
    if result.get("status") == "success":
        return {"ok": True, "message": "Screenshot captured.", "data": result,
                "preview_url": "/api/computer/screenshot"}
    return {"ok": False, "status": result.get("status", "error"),
            "message": result.get("message", "Screenshot failed."), "data": result}


def _tool_clipboard(args: dict, ctx: ToolContext) -> dict:
    action = str(args.get("action") or "read")
    if action == "write":
        result = controller.clipboard_write(str(args.get("text") or ""))
        return {"ok": result.get("status") == "success",
                "message": "Copied to clipboard." if result.get("status") == "success" else result.get("message"),
                "data": result}
    result = controller.clipboard_read()
    return {"ok": result.get("status") == "success", "message": "Read the clipboard.",
            "data": result}


def _tool_notify(args: dict, ctx: ToolContext) -> dict:
    result = controller.notify(str(args.get("title") or "Gravity AI"), str(args.get("message") or ""))
    return {"ok": result.get("status") == "success", "message": "Notification sent.", "data": result}


def _tool_run_shortcut(args: dict, ctx: ToolContext) -> dict:
    result = controller.run_shortcut(str(args.get("name") or ""))
    ok = result.get("status") == "success"
    return {"ok": ok, "message": f"Ran shortcut '{args.get('name')}'." if ok else result.get("message", "Shortcut failed."),
            "data": result}


def _tool_remember(args: dict, ctx: ToolContext) -> dict:
    content = str(args.get("content") or "").strip()
    if not content:
        return {"ok": False, "message": "There was nothing to remember."}
    row = db.add_memory(ctx.user_id, content, str(args.get("tags") or ""))
    return {"ok": True, "message": f"I'll remember that: {content}", "data": row}


def _tool_forget_memory(args: dict, ctx: ToolContext) -> dict:
    memory_id = args.get("memory_id")
    if memory_id:
        row = db.delete_memory(ctx.user_id, int(memory_id))
        if not row:
            return {"ok": False, "message": "I could not find that memory."}
        return {"ok": True, "message": f"Forgotten: {row['content']}", "data": row}
    query = str(args.get("query") or "").strip()
    if not query:
        return {"ok": False, "message": "Tell me which memory to forget."}
    matches = db.search_memories(ctx.user_id, query, limit=1)
    if not matches:
        return {"ok": False, "message": f"I don't have a memory matching '{query}'."}
    row = db.delete_memory(ctx.user_id, int(matches[0]["id"]))
    return {"ok": bool(row), "message": f"Forgotten: {matches[0]['content']}" if row else "Could not forget that.",
            "data": row or {}}


def _tool_list_memories(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("query") or "").strip()
    rows = db.search_memories(ctx.user_id, query, int(args.get("limit") or 20))
    if not rows:
        return {"ok": True, "message": "I have not been asked to remember anything yet.", "data": []}
    summary = "; ".join(row["content"] for row in rows[:5])
    return {"ok": True, "message": f"I remember {len(rows)} thing(s): {summary}", "data": rows}


def _tool_read_screen(args: dict, ctx: ToolContext) -> dict:
    result = vision.read_all()
    if result.get("status") != "success":
        # A single-display fallback keeps behaviour working on older Macs.
        result = ocr.read_screen()
        if result.get("status") != "success":
            return {"ok": False, "status": result.get("status", "error"),
                    "message": result.get("message", "Could not read the screen."), "data": result}
    text = result.get("text", "")
    lines = result.get("lines") or []
    data = {
        "text": text[:12000],
        "lines": lines[:200],
        "line_count": len(lines),
        "screenshot": (result.get("screens") or [{}])[0].get("screenshot") if result.get("screens") else result.get("screenshot", ""),
        "displays": result.get("displays") or ([result.get("display")] if result.get("display") else []),
        "screen": result.get("screen", {}),
    }
    if not text.strip():
        return {"ok": True, "message": "The screen is visible, but I could not read any text on it.", "data": data,
                "preview_url": "/api/computer/screenshot"}
    preview = text.strip().splitlines()[0][:120]
    count = len(data["displays"]) or 1
    suffix = f" across {count} displays" if count > 1 else ""
    return {"ok": True, "message": f"I read the screen{suffix}. It starts with: {preview}", "data": data,
            "preview_url": "/api/computer/screenshot"}


def _tool_invoice_total(args: dict, ctx: ToolContext) -> dict:
    result = screen_presence.invoice_total(ctx.user_id, str(args.get("text") or ""))
    return {
        "ok": bool(result.get("ok")), "status": result.get("status", "error"),
        "message": result.get("message", ""), "data": result,
        "screenshot": result.get("screenshot", ""),
        "preview_url": "/api/computer/screenshot" if result.get("screenshot") else "",
    }


def _tool_translate_screen(args: dict, ctx: ToolContext) -> dict:
    result = screen_presence.translate_screen(
        ctx.user_id,
        str(args.get("target_language") or "hi"),
        str(args.get("text") or ""),
        str(args.get("source_language") or "auto"),
    )
    return {
        "ok": bool(result.get("ok")), "status": result.get("status", "error"),
        "message": result.get("message", ""), "data": result,
    }


def _tool_screen_watch(args: dict, ctx: ToolContext) -> dict:
    action = str(args.get("action") or "status").strip().lower()
    if action == "stop":
        return screen_presence.stop_watch(ctx.user_id)
    if action == "status":
        data = screen_presence.watch_status(ctx.user_id)
        running = data.get("running")
        return {"ok": True, "message": "Screen watch is running." if running else "No screen watch is running.",
                "data": data}
    result = screen_presence.start_watch(
        ctx.user_id, str(args.get("mode") or "translate"),
        str(args.get("language") or "hi"), float(args.get("interval") or 5),
        str(args.get("source_language") or "auto"), str(args.get("prompt") or ""),
    )
    return {**result, "data": result.get("session")}


def _tool_expense_from_screen(args: dict, ctx: ToolContext) -> dict:
    return screen_presence.expense_from_screen(ctx.user_id)


def _tool_note_from_screen(args: dict, ctx: ToolContext) -> dict:
    return screen_presence.note_from_screen(ctx.user_id, str(args.get("title") or ""))


def _tool_what_changed_on_screen(args: dict, ctx: ToolContext) -> dict:
    result = screen_presence.what_changed(ctx.user_id)
    if not result.get("ok"):
        return {"ok": False, "status": result.get("status", "error"), "message": result.get("message", "")}
    added = result.get("added_lines") or []
    message = ("New on screen: " + "; ".join(added[:5]) if added and result.get("changed")
               else "Nothing changed on screen since I last looked.")
    return {"ok": True, "message": message, "data": result,
            "preview_url": "/api/computer/screenshot"}


def _tool_click_text(args: dict, ctx: ToolContext) -> dict:
    needle = str(args.get("text") or "").strip()
    if not needle:
        return {"ok": False, "message": "Tell me what visible text to click."}
    result = vision.click_text(needle, str(args.get("button") or "left"))
    if result.get("status") == "not_found":
        fallback = ocr.click_text(needle, str(args.get("button") or "left"))
        if fallback.get("status") != "not_found":
            result = fallback
    if result.get("status") == "not_found":
        return {"ok": False, "message": result.get("message", f"I could not see '{needle}'."), "data": result}
    ok = result.get("status") == "success"
    return {"ok": ok, "status": result.get("status", "error"),
            "message": (f"Clicked '{result.get('matched', {}).get('text', needle)}' on screen." if ok
                        else result.get("message", "The click failed.")),
            "data": result}


def _tool_describe_screen(args: dict, ctx: ToolContext) -> dict:
    prompt = str(args.get("prompt") or args.get("question") or "").strip()
    result = vision.understand(ctx.user_id, prompt)
    return {
        "ok": bool(result.get("ok")),
        "status": result.get("status"),
        "message": result.get("message") or "I could not describe the screen.",
        "data": {key: value for key, value in result.items() if key != "message"},
        "preview_url": "/api/computer/screenshot",
    }


def _tool_check_reminders(args: dict, ctx: ToolContext) -> dict:
    from backend.reminders import scheduler
    fired = scheduler.run_once()
    if not fired:
        return {"ok": True, "message": "Nothing is due right now.", "data": []}
    names = ", ".join(item["title"] for item in fired[:4])
    return {"ok": True, "message": f"Delivered {len(fired)} reminder(s): {names}.", "data": fired}


def _tool_browser_status(args: dict, ctx: ToolContext) -> dict:
    data = browser_actions.browser_status()
    return {"ok": True, "message": f"Browser automation is ready in {data.get('browser')}.", "data": data}


def _tool_get_system_status(args: dict, ctx: ToolContext) -> dict:
    import shutil
    usage = shutil.disk_usage(os.path.expanduser("~"))
    data = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "permissions": controller.check_permissions(),
        "mouse": controller.mouse_position(),
        "active_window": controller.active_window(),
        "disk_free_gb": round(usage.free / (1024 ** 3), 1),
        "counts": db.dashboard(ctx.user_id),
        "provider": ctx.settings.get("provider", "local"),
    }
    return {"ok": True, "message": "System status collected.", "data": data}


def _tool_list_data(args: dict, ctx: ToolContext) -> dict:
    kind = str(args.get("kind") or "tasks")
    limit = max(1, min(int(args.get("limit") or 10), 50))
    getters = {
        "expenses": db.list_expenses,
        "tasks": db.list_tasks,
        "tickets": db.list_tickets,
        "notes": db.list_notes,
        "emails": db.list_emails,
    }
    if kind not in getters:
        return {"ok": False, "message": f"Unknown data kind: {kind}"}
    rows = getters[kind](ctx.user_id)[:limit]
    return {"ok": True, "message": f"Read {len(rows)} {kind} record(s).", "data": rows}


def _tool_update_task(args: dict, ctx: ToolContext) -> dict:
    task_id = int(args.get("task_id") or 0)
    completed = bool(args.get("completed"))
    try:
        current = [t for t in db.list_tasks(ctx.user_id) if t["id"] == task_id]
        if not current:
            return {"ok": False, "message": f"Task {task_id} was not found."}
        if bool(current[0]["status"] == "completed") != completed:
            row = db.toggle_task(ctx.user_id, task_id)
        else:
            row = current[0]
        return {"ok": True, "message": f"Task marked {'complete' if completed else 'pending'}.", "data": row}
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}


def _tool_update_ticket(args: dict, ctx: ToolContext) -> dict:
    ticket_id = int(args.get("ticket_id") or 0)
    status = str(args.get("status") or "open")
    try:
        row = db.set_ticket_status(ctx.user_id, ticket_id, status)
        return {"ok": True, "message": f"Ticket {row['ticket_number']} is now {status.replace('_', ' ')}.", "data": row}
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}


def _tool_append_to_sheet(args: dict, ctx: ToolContext) -> dict:
    values = args.get("values") or {}
    if not isinstance(values, (dict, list)):
        return {"ok": False, "message": "values must be an object of column/value pairs or a list of rows."}
    spreadsheet_id = str(args.get("spreadsheet_id") or ctx.settings.get("google_sheet_id") or "").strip()
    if _google_workspace_ready(ctx.user_id) and spreadsheet_id:
        try:
            result = google_api.sheets_append(
                ctx.user_id,
                spreadsheet_id,
                values,
                str(args.get("range") or "A1"),
                str(args.get("sheet_title") or ""),
            )
            return {
                "ok": True,
                "message": f"Appended {result.get('rows', 1)} row(s) to Google Sheets.",
                "data": result,
                "preview_url": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Google Sheets rejected the append: {exc}"}
    if _google_workspace_ready(ctx.user_id) and not spreadsheet_id:
        return {
            "ok": False,
            "needs_setup": "sheet",
            "message": "Google is connected. Add a spreadsheet ID in Settings → Data, or pass one to this tool.",
        }

    url = (ctx.settings.get("sheet_webhook") or "").strip()
    if not url.startswith("https://"):
        return {"ok": False, "needs_setup": "sheet",
                "message": "Connect Google Sheets in Settings, or add a Sheets Apps Script webhook first."}
    try:
        resp = httpx.post(url, json={"values": values, "source": "gravity-ai"}, timeout=20,
                          headers={"Content-Type": "application/json"})
        if resp.status_code >= 300:
            return {"ok": False, "message": f"Webhook returned HTTP {resp.status_code}: {resp.text[:200]}"}
        return {"ok": True, "message": "Row appended to your sheet.", "data": {"values": values,
                "response": resp.text[:300]}}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Sheet webhook failed: {exc}"}


def _require_google(ctx: ToolContext, feature: str) -> dict:
    if _google_workspace_ready(ctx.user_id):
        return {}
    return {
        "ok": False,
        "needs_setup": "browser_bridge",
        "message": (f"To use {feature}, connect the Gravity browser extension in Settings → Browser bridge "
                    "(it uses the Google account you are already signed into), or connect Google Workspace."),
    }


def _tool_search_gmail(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("query") or "").strip()
    limit = int(args.get("limit") or 5)
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.gmail_search(ctx.user_id, query, limit)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            rows = result.get("messages") or []
            return {"ok": bool(result.get("ok")), "count": len(rows),
                    "message": (f"Found {len(rows)} Gmail message(s) for '{query or 'inbox'}'."
                                if result.get("ok") else result.get("message") or "Gmail search failed."),
                    "data": rows, "via": "extension"}
    blocked = _require_google(ctx, "Gmail")
    if blocked:
        return blocked
    try:
        rows = google_api.gmail_search(ctx.user_id, query, limit)
        return {"ok": True, "message": f"Found {len(rows)} Gmail message(s) for '{query}'.", "data": rows}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Gmail search failed: {exc}"}


def _tool_read_gmail(args: dict, ctx: ToolContext) -> dict:
    message_id = str(args.get("message_id") or args.get("thread_id") or "").strip()
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.gmail_read(ctx.user_id, message_id, int(args.get("index") or 0))
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")), "data": result,
                    "message": (f"Read Gmail thread '{result.get('subject')}'." if result.get("ok")
                                else result.get("message") or "Could not read that thread."),
                    "via": "extension"}
    blocked = _require_google(ctx, "Gmail")
    if blocked:
        return blocked
    if not message_id:
        return {"ok": False, "message": "A Gmail message id is required."}
    try:
        row = google_api.gmail_read(ctx.user_id, message_id)
        return {"ok": True, "message": f"Read Gmail message '{row['subject']}'.", "data": row}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not read the message: {exc}"}


def _tool_create_sheet(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Spreadsheet title is required."}
    values = args.get("values")
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.sheets_create(ctx.user_id, title, values if isinstance(values, list) else None)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")), "created": bool(result.get("created")),
                    "message": result.get("message") or f"Created the Google Sheet '{title}'.",
                    "data": result, "preview_url": result.get("url", ""), "via": "extension"}
    if _google_workspace_ready(ctx.user_id):
        try:
            result = google_api.sheets_create(ctx.user_id, title, str(args.get("sheet_title") or "Sheet1"))
            return {"ok": True, "message": f"Created the Google Sheet '{result['title']}'.", "data": result,
                    "preview_url": result.get("url", "")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Could not create the sheet: {exc}"}

    # No Google OAuth: create the spreadsheet in the user's signed-in browser.
    browser = browser_actions.create_sheet(title, values if isinstance(values, list) else None)
    if browser.get("ok"):
        return {
            "ok": True,
            "created": True,
            "message": browser.get("message", f"Created the Google Sheet '{title}' in your browser."),
            "data": browser,
            "preview_url": browser.get("url", ""),
        }
    return {
        "ok": False,
        "needs_setup": "google_login" if browser.get("needs_login") else "browser",
        "message": browser.get("message") or "I could not create the spreadsheet in your browser.",
        "data": browser,
    }


def _tool_read_sheet(args: dict, ctx: ToolContext) -> dict:
    spreadsheet_id = str(args.get("spreadsheet_id") or ctx.settings.get("google_sheet_id") or "").strip()
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.sheets_read(ctx.user_id, spreadsheet_id)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")),
                    "message": result.get("message") or f"Read {result.get('cell_count', 0)} cell(s) from Google Sheets.",
                    "data": result, "via": "extension"}
    blocked = _require_google(ctx, "Google Sheets")
    if blocked:
        return blocked
    if not spreadsheet_id:
        return {"ok": False, "message": "A spreadsheet ID is required."}
    try:
        result = google_api.sheets_read(ctx.user_id, spreadsheet_id, str(args.get("range") or "A1:Z100"))
        return {"ok": True, "message": f"Read {len(result.get('values', []))} row(s) from Google Sheets.",
                "data": result}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not read the sheet: {exc}"}


def _tool_create_doc(args: dict, ctx: ToolContext) -> dict:
    title = str(args.get("title") or "").strip()
    if not title:
        return {"ok": False, "message": "Document title is required."}
    text = str(args.get("text") or "")
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.docs_create(ctx.user_id, title, text)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")), "created": bool(result.get("created")),
                    "message": result.get("message") or f"Created the Google Doc '{title}'.",
                    "data": result, "preview_url": result.get("url", ""), "via": "extension"}
    if _google_workspace_ready(ctx.user_id):
        try:
            result = google_api.docs_create(ctx.user_id, title, text)
            return {"ok": True, "message": f"Created the Google Doc '{result['title']}'.", "data": result,
                    "preview_url": result.get("url", "")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Could not create the document: {exc}"}

    # No Google OAuth: create the document in the user's signed-in browser.
    browser = browser_actions.create_doc(title, text)
    if browser.get("ok"):
        return {
            "ok": True,
            "created": True,
            "message": browser.get("message", f"Created the Google Doc '{title}' in your browser."),
            "data": browser,
            "preview_url": browser.get("url", ""),
        }
    return {
        "ok": False,
        "needs_setup": "google_login" if browser.get("needs_login") else "browser",
        "message": browser.get("message") or "I could not create the document in your browser.",
        "data": browser,
    }


def _tool_append_to_doc(args: dict, ctx: ToolContext) -> dict:
    document_id = str(args.get("document_id") or "").strip()
    text = str(args.get("text") or "").strip()
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.docs_append(ctx.user_id, text, document_id)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")), "message": result.get("message") or "Appended text to the Google Doc.",
                    "data": result, "via": "extension",
                    "preview_url": (f"https://docs.google.com/document/d/{document_id}/edit" if document_id else "")}
    blocked = _require_google(ctx, "Google Docs")
    if blocked:
        return blocked
    if not document_id or not text:
        return {"ok": False, "message": "A document id and text are required."}
    try:
        result = google_api.docs_append(ctx.user_id, document_id, text)
        return {"ok": True, "message": "Appended text to the Google Doc.", "data": result,
                "preview_url": f"https://docs.google.com/document/d/{document_id}/edit"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not append to the document: {exc}"}


def _tool_read_doc(args: dict, ctx: ToolContext) -> dict:
    document_id = str(args.get("document_id") or "").strip()
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.docs_read(ctx.user_id, document_id)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")), "message": result.get("message") or "Read the Google Doc.",
                    "data": result, "via": "extension"}
    blocked = _require_google(ctx, "Google Docs")
    if blocked:
        return blocked
    if not document_id:
        return {"ok": False, "message": "A document id is required."}
    try:
        result = google_api.docs_read(ctx.user_id, document_id)
        return {"ok": True, "message": f"Read the Google Doc '{result['title']}'.", "data": result}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Could not read the document: {exc}"}


def _tool_search_drive(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("query") or "").strip()
    limit = int(args.get("limit") or 10)
    if workspace_browser.available(ctx.user_id):
        result = workspace_browser.drive_search(ctx.user_id, query, limit)
        if result.get("status") not in {"bridge_unavailable", "bridge_disabled"}:
            return {"ok": bool(result.get("ok")),
                    "message": result.get("message") or f"Found {result.get('count', 0)} Drive file(s).",
                    "data": result.get("files") or [], "via": "extension"}
    blocked = _require_google(ctx, "Google Drive")
    if blocked:
        return blocked
    try:
        rows = google_api.drive_search(ctx.user_id, query, limit)
        return {"ok": True, "message": f"Found {len(rows)} Drive file(s).", "data": rows}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"Drive search failed: {exc}"}


# ---------------------------------------------------------------------------
# Expansion tools: integrations, routines, approvals, undo and remote control
# ---------------------------------------------------------------------------

def _integration_payload(args: dict) -> dict:
    payload = args.get("payload")
    if isinstance(payload, dict):
        return payload
    return {key: value for key, value in args.items()
            if key not in {"service", "action"} and value not in (None, "")}


def _tool_run_integration(args: dict, ctx: ToolContext) -> dict:
    service = str(args.get("service") or "").strip().lower()
    action = str(args.get("action") or "").strip().lower()
    if not service or not action:
        return {"ok": False, "message": "An integration service and action are required."}
    return integrations.run(ctx.user_id, service, action, _integration_payload(args))


def _tool_create_routine(args: dict, ctx: ToolContext) -> dict:
    from backend import routines

    name = str(args.get("name") or "").strip()
    steps = args.get("steps")
    if not isinstance(steps, list) or not steps:
        if args.get("tool"):
            steps = [{"tool": args.get("tool"), "args": args.get("args") or {}}]
        else:
            return {"ok": False, "message": "A routine needs at least one step."}
    schedule = str(args.get("schedule") or "").strip()
    try:
        routine = routines.create(ctx.user_id, name or "Untitled routine", steps, schedule)
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}
    return {
        "ok": True,
        "message": (f"Created '{routine['name']}' with {len(routine['steps'])} step(s)"
                    + (f", {routines.describe(schedule)}." if schedule else ", manual only.")),
        "data": routine,
        "next_run": routine.get("next_run"),
    }


def _tool_list_routines(args: dict, ctx: ToolContext) -> dict:
    from backend import routines

    data = routines.list_with_runs(ctx.user_id)
    pending = data["approvals"]
    return {
        "ok": True,
        "message": (f"{len(data['routines'])} routine(s), {len(pending)} pending approval(s), "
                    f"{len(data['runs'])} recent run(s)."),
        "data": data,
    }


def _tool_run_routine(args: dict, ctx: ToolContext) -> dict:
    from backend import routines

    routine_id = args.get("routine_id")
    if not routine_id:
        name = str(args.get("name") or "").strip().lower()
        matches = [item for item in db.list_routines(ctx.user_id) if item["name"].lower() == name]
        if not matches:
            return {"ok": False, "message": f"I could not find a routine named '{args.get('name')}'."}
        routine_id = matches[0]["id"]
    return routines.run_now(ctx.user_id, int(routine_id), approved=bool(args.get("approved")))


def _tool_delete_routine(args: dict, ctx: ToolContext) -> dict:
    routine_id = int(args.get("routine_id") or 0)
    if not routine_id:
        name = str(args.get("name") or "").strip().lower()
        matches = [item for item in db.list_routines(ctx.user_id) if item["name"].lower() == name]
        if matches:
            routine_id = matches[0]["id"]
    if not routine_id:
        return {"ok": False, "message": "Tell me which routine to delete."}
    ok = db.delete_routine(ctx.user_id, routine_id)
    return {"ok": ok, "message": "Deleted the routine." if ok else "I could not find that routine."}


def _tool_approve_action(args: dict, ctx: ToolContext) -> dict:
    from backend import routines

    approval_id = args.get("approval_id")
    if not approval_id:
        pending = db.list_approvals(ctx.user_id, "pending")
        if not pending:
            return {"ok": False, "message": "There is nothing waiting for approval."}
        approval_id = pending[0]["id"]
    approve = args.get("approve")
    approve = True if approve is None else bool(approve)
    return routines.approve(ctx.user_id, int(approval_id), approve=approve)


def _tool_undo_last(args: dict, ctx: ToolContext) -> dict:
    return undo.undo_last(ctx.user_id)


def _tool_bridge_status(args: dict, ctx: ToolContext) -> dict:
    if args.get("rotate"):
        bridge.rotate_token(ctx.user_id)
    data = bridge.status(ctx.user_id)
    bridge.ensure_token(ctx.user_id)
    data.update(bridge.status(ctx.user_id))
    return {
        "ok": True,
        "message": (f"The browser extension is connected. {len(data['capabilities'])} page actions available."
                    if data.get("connected") else
                    "The browser extension is not connected yet. Install it from the extension folder and paste "
                    "the bridge token from Settings → Browser bridge."),
        "data": data,
    }


def _tool_mcp_status(args: dict, ctx: ToolContext) -> dict:
    from backend import mcp

    if args.get("rotate"):
        mcp.rotate_token(ctx.user_id)
    else:
        mcp.ensure_token(ctx.user_id)
    data = mcp.status(ctx.user_id)
    return {
        "ok": True,
        "message": f"The local MCP server exposes {data['tools']} tool(s) at {data['url']}.",
        "data": data,
    }


def _tool_companion_pair(args: dict, ctx: ToolContext) -> dict:
    from backend import companion

    if not companion.configured(ctx.user_id):
        return {"ok": False, "status": "needs_setup",
                "message": "Add a Telegram bot token in Settings → Remote companion first."}
    code = companion.pair_code(ctx.user_id)
    return {"ok": True, "message": code["message"], "data": code}


def _tool_notify_phone(args: dict, ctx: ToolContext) -> dict:
    from backend import companion

    text = str(args.get("text") or args.get("message") or "").strip()
    if not text:
        return {"ok": False, "message": "There is no message to send to your phone."}
    return companion.notify(ctx.user_id, text)


def _tool_check_updates(args: dict, ctx: ToolContext) -> dict:
    data = updates.check(ctx.user_id, force=bool(args.get("force")))
    return {"ok": data.get("status") != "feed_error", "message": data.get("message", ""), "data": data}


def _tool_send_whatsapp(args: dict, ctx: ToolContext) -> dict:
    to = str(args.get("to") or args.get("contact") or "").strip()
    message = str(args.get("message") or "").strip()
    if not to or not message:
        return {"ok": False, "message": "A WhatsApp contact and message are required."}
    return integrations.run(ctx.user_id, "whatsapp", "send_message", {"to": to, "message": message})


def _tool_search_drive_extension(args: dict, ctx: ToolContext) -> dict:
    return _tool_search_drive(args, ctx)
