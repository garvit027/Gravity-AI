# What happens when you…

**Gravity AI 3.2.0 — a behavior reference grounded in the code.**

This document answers one question for every user action: *what actually runs, what changes on the Mac, and what Gravity says when it cannot do the thing?* It is generated from the real code paths in `server.py`, `backend/`, and `static/`, not from a product description. When the code is imperfect, this document says so in [Known limits](#known-limits-and-rough-edges).

Quick map:

- [The request pipeline](#the-request-pipeline)
- [Who answers: local rules vs a connected model](#who-answers-local-rules-vs-a-connected-model)
- [Confirmations, plans and live progress](#confirmations-plans-and-live-progress)
- [Status vocabulary](#status-vocabulary)
- [Every tool, one by one](#every-tool-one-by-one)
- [Screen presence](#screen-presence)
- [The phone app](#the-phone-app)
- [The desktop app](#the-desktop-app)
- [Background work](#background-work)
- [The browser bridge](#the-browser-bridge)
- [If something does not work](#if-something-does-not-work)
- [Known limits and rough edges](#known-limits-and-rough-edges)
- [Complete route map](#complete-route-map)
- [Verify it yourself](#verify-it-yourself)

---

## The request pipeline

Every typed or spoken command — desktop chat, phone, MCP client, routine, or Telegram companion — converges on the same function: `llm.run_agent()`.

```
voice or text
   │
   ├─ desktop: POST /api/command          (session token)
   ├─ phone:   POST /api/mobile/command   (device token, request_id dedupe)
   ├─ MCP:     JSON-RPC tools/call        (MCP token)
   ├─ routine: routines._execute_steps()  (scheduler or approval)
   └─ Telegram: companion._handle_message() (bot token → user)
        │
        ▼
   run_agent(user_id, text, history, source)
        │
        1. build ToolContext (user_id, transcript, source, settings)
        2. memory.extract_and_store(text)          ← durable facts, best effort
        3. conversation.handle_pending(text)       ← confirmation, calendar override, routine draft, slot filling
        4. conversation.maybe_start / maybe_start_doc
        5. planner.plan_for() → progress.publish_plan()   ← visible plan for compound requests
        6. choose provider (connected account or local)
        7. run a tool loop (max 6 steps) or the deterministic local engine
        8. execute_tool() → conflict check → guard → real side effect → undo.record() → audit → progress
        9. reply text + spoken_response + actions[] + plan + status notice
```

| Step | What it means in practice |
|---|---|
| 1. Context | `ToolContext` carries the user id, the original transcript, the source (`ui`, `voice`, `mobile`, `routine`, `mcp`, `telegram`, `background`) and that user's settings. Every database call is scoped by `user_id`. |
| 2. Memory | `memory.extract_and_store()` scans the sentence for durable facts and preferences. A failure here is swallowed; it never blocks the action. |
| 3. Pending action | One record per user handles "send it to X", "book anyway" after a real calendar conflict, "create it" after a natural-language routine draft, and "confirm" for an outward-facing tool. Records expire and are consumed once. |
| 4. Slot filling | An incomplete email/doc/sheet request is turned into a short question instead of a guessed action. An email flow that already asked "say send it to confirm" is marked `confirmed: true`, so the confirmation gate does not ask twice. |
| 5. Plan | A compound request can publish an ordered plan to `backend/progress.py` before execution. The UI renders it as numbered steps; it is diagnostic, not a promise that every step will succeed. |
| 6. Provider | See [Who answers](#who-answers-local-rules-vs-a-connected-model). |
| 7. Loop | A connected model can call up to `MAX_STEPS = 6` tools in one turn. The local engine runs deterministic rules instead. |
| 8. Side effect | `execute_tool()` checks for a real calendar overlap, runs `guard.evaluate()`, looks up `_tool_<name>`, records an inverse when reversible, writes an audit row, and emits progress events. Exceptions become `{"ok": false}` — they do not crash the server. |
| 9. Reply | The response object always includes `reply`, `spoken_response`, `actions`, `provider`, `provider_label`, `model`, `mode`, and an optional `plan` and `notice`. |

### What the reply object contains

| Field | Meaning |
|---|---|
| `reply` | Text shown in the chat or phone bubble. |
| `spoken_response` | Same text, intended for text-to-speech. |
| `actions[]` | One entry per tool call: `{name, args, result}`, including `result.ok` and `result.status`. |
| `plan` | Present when a visible multi-step plan was published for this turn. Each step has `index`, `label`, `tool`, `destructive` and `status`. |
| `provider`, `provider_label` | Which brain answered. Local is clearly labelled. |
| `model` | Model id, or `local-rules` for the deterministic engine. |
| `mode` | `llm` or `local`. |
| `notice` | Set when Gravity fell back due to a missing or failing provider. |

### Authentication and boundaries

| Credential | Used by | Created | Stored | Scope / revoke |
|---|---|---|---|---|
| Account session `gai_…` | Desktop web app | `POST /api/auth/login` | SHA-256 hash in `sessions`, 30-day expiry | One account. `POST /api/auth/logout` revokes that token. |
| Phone device token | `/m` phone app | `POST /api/mobile/pair` | SHA-256 hash in `remote_devices` | One account, one device. Revocable from the Mac Phone page or `DELETE /api/mobile/devices/{id}`. |
| Pairing code | Phone pairing | Mac Phone page / `POST /api/mobile/pair-code` | Plain setting, 5-minute TTL, single use | 6 characters, unique across users, no `0/O/1/I`. |
| Bridge token | Chrome extension | Automatically on first bridge status | Plain in user settings (the extension must read it) | One account. Rotating invalidates the extension until the new token is pasted. |
| MCP token | Local MCP clients | Automatically on first MCP status | Plain in user settings | One account. Rotating invalidates existing clients. |

The Mac UI uses a bearer session. The phone never receives the account password; it only stores its own device token. A paused phone is refused with HTTP 403; a revoked or unknown token gets HTTP 401. Pairing is rate-limited to 12 attempts per 15 minutes per client IP.

Passwords use scrypt. Audit transcripts, tool arguments and tool results are encrypted with the local vault key; API keys and OAuth tokens live in the encrypted secrets store. `GET /api/vault/status` reports whether the vault is configured.

---

## Who answers: local rules vs a connected model

`llm.provider_config()` resolves in this order:

1. A **connected account** the user actually signed into: ChatGPT, Gemini via Google OAuth, or Claude on Vertex.
2. The **labelled local engine** (`local`) when no account is connected, when the connection is missing credentials, or when the connected provider fails.

A fallback is never silent. The reply carries a `notice` such as:

> ChatGPT failed (TimeoutError: …). Used the local intent engine instead.

Legacy API-key providers remain in the code for compatibility, but the UI selects account connections first. Ollama is still addressable for local OpenAI-compatible use.

### The local engine is deterministic

`_local_agent()` does not guess. It matches concrete patterns and calls real tools. Supported families:

| You say something like | What runs |
|---|---|
| "how much did I spend", "my expenses" | Reads the ledger and totals it; no write. |
| "what are my tasks", "what's due" | Lists pending tasks. |
| "system status", "battery", "what time is it" | `get_system_status`. |
| "what's on my screen", "read this page" | `read_screen` (multi-display OCR, single-display fallback). |
| "what do you remember", "list memories" | `list_memories`. |
| "forget that …" | `forget_memory` by closest match. |
| "check reminders" | `check_reminders` and delivers due macOS notifications. |
| "what do you know about …", "search my notes" | `search_notes`. |
| "what's on my calendar", "next event" | `list_calendar_events`. |
| "search my drive for …" | `search_drive`. |
| "search my email for …", "check my mail" | `search_gmail`; a bare inbox request becomes `newer_than:7d`. |
| "create a sheet called …" | `create_sheet`. |
| "create a doc called …" | `create_doc`. |
| "gmail", "docs", "sheets", "calendar", "youtube" (bare or with "open") | `open_url` to that web app. |
| "play <song> on YouTube" | `play_youtube`. |
| "send an email to … about …" | `draft_email` or `send_email`. |
| "remind me to …", "todo …" | `create_task` with a parsed due time. |
| "schedule …", "meeting …" | `create_calendar_event`. |
| "raise a ticket for …", "broken …" | `create_ticket` with triage. |
| "remember that …", "note that …" | `remember` for facts; `save_note` for notes. |
| "spent 250 on lunch" | `log_expense` with inferred category. |
| "screenshot" | `take_screenshot`. |
| "move the mouse to x y", "click x y" | `control_mouse`. |
| "type …" | `type_text`. |
| "press cmd+space" | `press_key`. |
| "open <app>" | `open_url` for known web apps, otherwise `open_app`. |
| "export expenses" | `export_expenses`. |
| "clipboard …" | `clipboard` read/write. |
| "notify me …" | `notify`. |

The local engine also splits compound commands ("spent 250 on lunch **and** remind me to submit the form on Friday") and runs each segment. If no rule matches it replies honestly:

> I can act on that, but the local engine only understands concrete commands. Try: … or connect an AI provider in Settings for free-form requests.

That unhandled turn is audited with status `unhandled`.

### The model path

A connected provider receives the system prompt, the tool schemas, and the conversation history. It can chain up to six tool calls. Each call goes through the same `execute_tool()` as the local engine, so a model cannot bypass validation, audit, or undo bookkeeping. If the model never calls a tool, the reply is just text.

---

## Confirmations, plans and live progress

### Spoken confirmation

A first call to a destructive tool does **not** perform the action. `backend/guard.py` stores one pending confirmation per user in SQLite (`confirmations` table), valid for five minutes, and returns `status: needs_confirmation` with a plain-English summary. The UI shows the same record with **Confirm** / **Cancel** buttons; both speech and buttons go through `conversation.handle_pending()`.

| Tool family | Example | Gate |
|---|---|---|
| Mail and messages | `send_email`, `send_whatsapp` | Always asks unless a slot-filling reply already set `confirmed: true`. |
| Shared state | `create_calendar_event`, `append_to_sheet`, `append_to_doc`, `delete_routine`, `run_routine` | Asks before the real write. |
| Integrations | `run_integration` with `send_message`, `create_task`, `create_pull`, `update_issue`, `play`, … | Asks for write actions; read-only actions run normally. |

`confirm` consumes the token once and reruns the exact saved tool call with `confirmed: true`. `cancel` clears it without calling the tool. A new command also drops the stale confirmation. Sources `routine`, `system` and `background` bypass the spoken gate only after the routine or approval flow has already been approved; `destructive_confirmation=off` in Settings also disables it, at the user's explicit choice.

A calendar conflict is checked **before** the confirmation gate, so the person is not asked twice for the same event. A real overlap returns `status: calendar_conflict`, names the clashing event, and creates a separate `calendar_override` pending record. "Book anyway" sets `ignore_conflict` and `confirmed` before the tool runs; "cancel" leaves the calendar alone.

Natural-language routines follow the same draft-then-commit pattern. "Every 6pm send good morning to mamma" becomes `{"schedule": "daily at 6:00 PM", "steps": [run_integration → whatsapp/send_message to mamma]}` and is stored as a `routine` pending record. Nothing is saved until "create it" (or the UI's confirm button). A plain "remind me on Friday" is not a routine; it stays a one-off task.

### Live progress and visible plans

`backend/progress.py` is a small in-process, per-user bus. Tools, the planner, the browser bridge and the screen watcher publish short events; the Command page reads them from `GET /api/progress` or subscribes to `GET /api/progress/stream` (SSE). `?token=` is accepted on the stream because `EventSource` cannot set headers. Events include `kind` (`tool`, `plan`, `bridge`, `screen`), `stage`, `label`, `status`, a truncated `detail`, and optional `step`/`total`.

A compound request can publish an ordered plan with `planner.plan_for()` before the first tool runs. Plan steps are shown as numbered cards and updated by `execute_tool()`. None of this changes the result: a failed tool is still `ok: false`, and the audit log remains the single source of truth for what actually happened.

The native app is authoritative for background preferences. It polls `GET /api/native/config` with its per-launch bridge token and reads `menu_bar_mode`, `start_at_login`, `wake_word_enabled`, `always_listening`, `global_hotkey` and `destructive_confirmation` from the same SQLite settings the web UI edits. The Swift hotkey parser uses Carbon modifier masks (`cmdKey`, `shiftKey`, `optionKey`, `controlKey`) and refuses a spec with no modifier, so the default `cmd+shift+space` cannot degrade into a bare Space press that fires while you type in another app.

---

## Status vocabulary

Gravity uses tool statuses, not vibes. The important distinction is `ok: false` plus a specific `status`, never a fake success.

| Status | Where it appears | What it means |
|---|---|---|
| `success` / `ok` | Most tools, bridge results | The real action completed. |
| `error` | Any tool | An exception or OS failure. The message is included. |
| `unhandled` | Local engine audit | No deterministic rule matched. Nothing ran. |
| `needs_confirmation` | Guard on destructive tools | The exact action was stored, but nothing was sent, posted or created. Wait for "confirm" or "cancel". |
| `calendar_conflict` | `create_calendar_event` | A real overlap was found in Google Calendar or the local event store. No event was created; "book anyway" is a separate override. |
| `needs_setup` | Integrations, WhatsApp, vision, sheets, screen translation | A connection or configuration is missing. The message names what; no OCR text is invented and no translation is fabricated. |
| `no_total_found` / `needs_review` | `invoice_total`, `expense_from_screen` | No plausible total, or several amounts with no labelled final total. The OCR text is returned for review. |
| `ocr_extracted` / `model_extracted` | `invoice_total` | The amount came from labelled OCR text, or from the connected model when OCR was ambiguous. The source is stated. |
| `needs_login` | Browser Gmail/Docs/Sheets | The signed-in browser profile is not signed into Google. |
| `needs_config` | Slack/Discord/Telegram/Notion/… | A required non-secret configuration value is empty. |
| `needs_admin` | Lid-closed mode | `pmset -a disablesleep 1` needs the Mac admin password once. |
| `needs_extension` | Bridge results | The Chrome extension is not polling; no page action was attempted. |
| `bridge_unavailable` | Workspace tools | The extension is offline, so the caller may fall back to OAuth, SMTP or a local record. |
| `bridge_disabled` | Workspace tools | The user turned the bridge off in Settings. |
| `bridge_timeout` | Bridge | The extension accepted the command but did not answer within 45 seconds. Nothing is claimed as done. |
| `unsupported` | Integrations, MCP, keep-awake | The requested service/action or OS feature does not exist. |
| `not_found` | OCR clicks, bridge files, memory | The target does not exist. |
| `permission_required` | Screenshot, Accessibility actions | macOS TCC has not granted the permission. |
| `screenshot_failed` | Vision | The screenshot could not be captured before asking the model. |
| `model_error` | Vision | The connected model returned an error. OCR text is still returned when available. |
| `empty` | Vision | The model returned no text. |
| `not_configured` | Updates | No update feed URL is set. |
| `feed_error` | Updates | The feed could not be read or returned non-200. |
| `network_error` | Integrations | An HTTP request to a third-party service failed. |
| `invalid_code` / `code_expired` | Phone pairing | The code was wrong or older than 5 minutes. |
| `awaiting_approval` | Routines | The routine was prepared but not run; an approval row exists. |
| `approved` / `rejected` / `failed` | Approvals | The decision and the execution outcome. |
| `armed` | Lid-closed mode | `pmset` confirms `SleepDisabled 1` and the helper window is active. |
| `not_linked` | Companion notify | No Telegram chat is linked to this account. |
| `too_large` | Bridge file fetch | The file exceeds the 12 MB bridge limit. |
| `telegram_error`, `slack_error`, `spotify_error`, `linear_error` | Integrations | The provider rejected the request; its message is shown. GitHub/Jira/Notion failures return `error` with the API message. |
| `paused` (HTTP 403) | Phone endpoints | Remote control was paused on the Mac. |

### HTTP failures in the API

| Code | Typical cause |
|---|---|
| 400 | Empty command, invalid email/event/routine, bad pairing, incorrect password. |
| 401 | Missing/expired session, unknown/revoked device token, invalid bridge token. |
| 403 | Phone remote control paused. |
| 404 | Record not found, DMG/ZIP not built. |
| 413 | Command over 4,000 characters or audio over 25 MB. |
| 422 | No speech detected in an uploaded clip. |
| 429 | Login or pairing rate limit. |

---

## Every tool, one by one

The registry is `TOOL_SCHEMAS` in `backend/tools.py` — 59 tools. Every execution writes an audit row with the transcript, tool name, arguments, result and status. Reversible actions also write an inverse.

### Records and knowledge

| Tool | What actually happens | Honest failure |
|---|---|---|
| `log_expense` | Inserts an expense row (title, amount, currency, category, payment method, notes, spent-at). Currency symbols are normalized. Undo deletes it. | Missing amounts still follow the database rules; a validation error returns `ok: false`. |
| `create_task` | Inserts a pending task with parsed due time, priority and category. Undo deletes it. | Empty title → "Task title is required." |
| `update_task` | Finds the task by id and toggles it only if the requested state differs. | Unknown id → "Task N was not found." |
| `create_ticket` | Inserts a ticket with a generated ticket number, department and triage priority. Undo deletes it. | Empty title → "Ticket title is required." |
| `update_ticket` | Sets a ticket status by id. | Unknown id or invalid status → message, `ok: false`. |
| `save_note` | Writes a Markdown file into the user's knowledge folder **and** a note row. Undo removes the row; the Markdown file is removed when you delete the note from the Notes page. | Empty content → "Note content is empty." |
| `search_notes` | SQLite search across the user's notes, returns up to 8 with content previews. | Never invents a note; zero results is `ok: true` with an empty list. |
| `remember` | Inserts a durable memory row. Undo deletes it. | Empty content → "There was nothing to remember." |
| `forget_memory` | Deletes by id, or deletes the single closest match to a query. | No match → "I don't have a memory matching '…'." |
| `list_memories` | Lists up to 20 memories, optionally filtered. | Zero memories is an honest empty answer. |
| `list_data` | Reads expenses, tasks, tickets, notes or emails, up to 50. | Unknown kind → `ok: false`. |
| `export_expenses` | Writes a real CSV under the user's export folder and returns its path. | Filesystem failure becomes an error message. |

### Email

| Tool | What actually happens | Honest failure |
|---|---|---|
| `draft_email` | Validates the address, subject and body. Prefers the extension driving the signed-in Gmail tab; then Gmail OAuth; then a real Gmail compose window in the browser. A local draft row is always saved. Undo deletes the draft row. | No Google login → `needs_setup: google_login`; no browser → `needs_setup: browser`. It says the draft is local rather than claiming it was sent. |
| `send_email` | Tries the same paths in order: extension → Gmail OAuth → SMTP → signed-in browser. Success is claimed **only** when Gmail's own UI or the Gmail API confirms it. A confirmed send is recorded as `not_reversible`. | Extension returns `needs_sign_in` → it keeps a draft and reports `sent: false`; it does **not** fall through to OAuth/SMTP. SMTP or API rejection → a `failed` email row with the error. |

### Calendar

| Tool | What actually happens | Honest failure |
|---|---|---|
| `create_calendar_event` | First checks real start/end overlaps in Google Calendar (when silently available) or the local event store. On a clash it returns `calendar_conflict` and writes nothing until "book anyway". Otherwise it writes a local `.ics` file and database row, then tries the extension and Google Calendar. Undo removes the local row; the `.ics` file stays on disk. | A real overlap names the clashing event and creates a `calendar_override` pending record; bridge failure includes the saved local file; Google rejection returns `ok: false` with the local event preserved. |
| `list_calendar_events` | Extension → Google → local rows. The local path explicitly says Google is not connected. | Provider errors are reported, not replaced with fake events. |

### Google Workspace and browser-session tools

| Tool | What actually happens | Honest failure |
|---|---|---|
| `search_gmail` | Extension DOM search over the signed-in Gmail; otherwise Gmail OAuth. | No extension and no OAuth → `needs_setup: browser_bridge`. |
| `read_gmail` | Reads a thread by id/index through the extension, or a message via the Gmail API. | Missing id → `ok: false`; provider error is shown. |
| `create_sheet` | Extension → Google Sheets API → a real new spreadsheet in the signed-in browser. There is no usable local undo for a Google file. | No login → `needs_setup: google_login`; no bridge → setup guidance. |
| `read_sheet` | Extension → Sheets API with the configured spreadsheet id. | Missing id → `ok: false`; no connection → `needs_setup: browser_bridge`. |
| `append_to_sheet` | Google Sheets API when OAuth and a spreadsheet id exist, otherwise an HTTPS Apps Script/Zapier webhook. **No extension path.** | OAuth without an id → `needs_setup: sheet`. No webhook → `needs_setup: sheet`. Webhook non-2xx → HTTP code and body. |
| `create_doc` | Extension → Docs API → a real new document in the signed-in browser. | No login → `needs_setup: google_login`. |
| `append_to_doc` | Extension appends text; otherwise Docs API. | No document id or text → `ok: false`; no connection → setup guidance. |
| `read_doc` | Extension reads the document; otherwise Docs API. | Missing id or provider error is reported. |
| `search_drive` | Extension searches the signed-in Drive; otherwise the Drive API. | No connection → `needs_setup: browser_bridge`. |
| `send_whatsapp` | Calls the WhatsApp Web integration in the signed-in browser. | No bridge/login → honest setup or login status. |

### Desktop and macOS

These tools call the native helper (`backend/macos_controller`) through `computer_control.controller`. macOS TCC, not Gravity, is the real gate. There is **no server-side second confirmation** in the tool path; `confirm_computer_use` exists in settings but is not currently consulted.

| Tool | What actually happens | Honest failure |
|---|---|---|
| `open_app` | Runs `open -a <name>`. | Unknown app → the `open` error text. |
| `open_url` | Runs `open <url>`; only `http(s)` is accepted. | Non-http input → "Only http(s) URLs can be opened." |
| `play_youtube` | Scrapes YouTube search HTML for the top video id, resolves its title, then opens `watch?v=…&autoplay=1`. | No video id → opens the YouTube search page and says it could not pick a specific video. Network failure → honest message. |
| `control_mouse` | Moves or clicks the real pointer at screen coordinates. | Accessibility denial → `permission_required` or the OS error. |
| `type_text` | Types into the focused app. | Accessibility denial → failure message. |
| `press_key` | Sends a key or shortcut (`enter`, `cmd+space`, …). | Unknown key or permission failure is reported. |
| `take_screenshot` | Runs a real `screencapture`; returns a path and the `/api/computer/screenshot` preview. | Screen Recording missing → `permission_required`. |
| `read_screen` | Captures all displays and OCRs them; falls back to the single-display OCR path. Returns text, lines, display metadata and a screenshot. | Permission failure is surfaced; visible but empty text is reported honestly. |
| `click_text` | OCRs the screen, finds the matching text and clicks it; falls back to the single-display OCR clicker. | `not_found` → "I could not see '…'." |
| `describe_screen` | Sends a screenshot plus OCR text to the connected ChatGPT vision model. | Not connected → `needs_setup`; model error → `model_error` with OCR text preserved. |
| `clipboard` | Reads or writes the real macOS clipboard. | OS failure is reported. |
| `notify` | Posts a real macOS notification. | Failure is reported. |
| `run_shortcut` | Runs a named Apple Shortcut via the native helper. | Missing shortcut or permission error is reported. |
| `get_system_status` | Reads time, permissions, mouse position, active window, free disk and record counts. | Always returns a snapshot; individual fields may be empty when a permission is missing. |

### Screen presence

These tools capture the real screen with Apple Vision OCR (all displays when available), then use the connected model only where reasoning or translation is required. The OCR text and screenshot are returned for audit.

| Tool | What actually happens | Honest failure |
|---|---|---|
| `invoice_total` | Finds number candidates and prefers a line labelled total/amount due/balance due. If OCR is ambiguous, it asks the connected model to pick the final payable amount; it never sums numbers itself. | `no_total_found`, `needs_review`, or `model_error`; `needs_setup` when a model is required but none is connected. |
| `translate_screen` | OCRs the screen and sends only that text to the connected ChatGPT/Gemini account for translation into the requested language. ChatGPT translation uses the model selected in Settings and retries once against the live catalogue if a saved model is stale. | `no_text` if OCR is empty; `needs_setup` without a connected model; the original text is still returned. |
| `screen_watch` | Starts a daemon thread that re-OCRs every 1.5–N seconds. Modes: `translate` and `read` act on genuinely new text, `changes` sends a macOS notification, and `vision` uses the real screenshot plus OCR for screen-only live vision. One watch per user. | `already_running` if the same mode/language/prompt is active; capture failures are published as errors, never as new text. |
| `what_changed_on_screen` | Compares the current OCR hash with the last snapshot and returns only added lines. | Zero changes is an honest empty result. |
| `expense_from_screen` | Runs `invoice_total`, then calls the normal `log_expense` tool with the extracted amount, currency and a note saying where it came from. | If the amount is not numeric or the total is ambiguous → `needs_review`; no expense row is invented. |
| `note_from_screen` | Saves the exact OCR text into a real Markdown note through `save_note`. | Capture or note failure is reported; the screenshot is returned when available. |

`describe_screen` and `POST /api/screen/vision` send the real screenshot plus the exact OCR text to the connected ChatGPT vision model; there is no camera path. Live vision speaks each answer with macOS `say` and publishes it to progress, and reports `needs_setup` when ChatGPT is not connected. These screen tools are deterministic about OCR and explicit about which provider, if any, supplied a translation or extracted value.

### Automations, approvals and undo

| Tool | What actually happens | Honest failure |
|---|---|---|
| `create_routine` | Validates every step against the 59-tool registry, computes the next occurrence from a natural-language schedule, and stores the routine. Approval defaults to the `routine_approval` setting (on). | Empty steps, unknown tool, or invalid schedule → `ok: false` with the reason. |
| `list_routines` | Returns routines, up to 25 recent runs, and pending approvals. | Empty lists are honest. |
| `run_routine` | Runs now; if approval is required it creates an approval and returns `awaiting_approval`. Steps run sequentially and stop at the first failure. | Missing routine → `ok: false`; failed step → run recorded as `failed`. |
| `delete_routine` | Deletes by id or exact name. | Not found → "I could not find that routine." |
| `approve_action` | Approves or rejects the named/latest pending approval. Approval actually executes the routine. | Nothing pending → `ok: false`; already decided → `ok: false`. |
| `undo_last` | Reverses the most recent reversible action (task, ticket, expense, note, memory, draft, local event). | Irreversible actions return `not_reversible`; nothing to undo → honest message. |
| `check_reminders` | Runs the reminder sweep immediately and posts macOS notifications for due items. | Nothing due → "Nothing is due right now." |

### Integrations and remote control

| Tool | What actually happens | Honest failure |
|---|---|---|
| `run_integration` | Calls the real Slack, Discord, Telegram, Notion, GitHub, Jira, Linear or Spotify API with the stored token. First-class actions include Notion `create_task` / `append_page` / `get_page`, GitHub `create_pull` / `list_pulls` / `assign_issue`, and Linear `list_teams` / `update_issue` / `add_comment`. Usage is logged. | `needs_setup` / `needs_config` when keys or config are missing; `network_error` on transport failure; provider-specific error otherwise. |
| `bridge_status` | Returns bridge connectivity, queued count, token preview and the 16 page capabilities. Can rotate the token. | Never claims connected just because a token exists. |
| `mcp_status` | Reports the local MCP server URL, tool count, plugins, and can rotate its token. | Honest status object. |
| `companion_pair` | Creates a single-use Telegram pairing code valid for 30 minutes. | No bot token → `needs_setup`. |
| `notify_phone` | Sends a Telegram message to every linked chat. | No linked chat → `not_linked`. |
| `check_updates` | Reads the configured feed and compares versions. It never self-installs. | No URL → `not_configured`; unreadable feed → `feed_error`. |

---

## The phone app

The phone app is served by the Mac at `/m`. It is not a mock and it is not a cloud relay: every request goes to the Mac's LAN address.

### Pairing, step by step

1. On the Mac, open **Phone**. Press **Generate pairing code**.
2. The server creates a 6-character code from `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`, verifies it is unique across users, stores it with a 5-minute expiry, and shows the URL (`http://<LAN-IP>:8765/m`).
3. On the phone, open that URL, enter the full server address, the code, and a device name. Press **Pair this phone**.
4. `POST /api/mobile/pair` is rate-limited (12 per 15 minutes per IP), validates the code and expiry, creates a random 32-byte device token, stores only its SHA-256 hash and a 6-character preview, and clears the code so it cannot be reused.
5. The phone stores the token in `localStorage` and uses it as `X-Gravity-Device` on every request. No password is stored.

### What each screen does

| Screen | Behavior |
|---|---|
| **Pair** | Server address, code, device name. Validates the address starts with `http(s)://`. Errors are shown inline. |
| **Talk** | Push-to-talk using the browser Web Speech API, or the native recognizer exposed by the Android WebView shell (`AndroidMic`). Typed commands use the same endpoint. Replies are spoken with `speechSynthesis` unless the toggle is off. |
| **Activity** | Shows the Mac's last 8 audit entries with their true status, plus the pending approvals list with Approve / Deny. |
| **Mac** | Live bridge state, battery/power source, whether sleep is disabled, the remaining armed window, lid controls, and a screenshot preview. |
| **Settings** | Server URL, device name, voice toggle, unpair. Polls status every 15 seconds. |

### A phone command, in order

1. The phone generates a `request_id` (UUID).
2. `POST /api/mobile/command` authenticates the device token, rejects paused remote control with 403, and checks the request cache.
3. If that `request_id` ran in the last 15 minutes, the original result is returned without running anything again. The cache holds 200 entries.
4. Otherwise the command enters `run_agent()` exactly like a desktop command, with source `mobile`.
5. The response is cached by `request_id`, rendered as a bubble, and the action tags show each tool's real status.
6. The phone asks `/api/mobile/status` again to refresh bridge state and the activity feed.

Phone commands do **not** send conversation history (the body defaults to an empty list), so a connected model sees only the current turn. Pending email/doc/sheet slot filling still works because it is stored server-side.

### Outbox semantics

- A command is queued only when the request never got an answer (network failure, Mac asleep/off-LAN). It is **not** queued for a 401/403/400.
- The outbox keeps the last 25 commands in `localStorage`.
- When a status refresh succeeds, `flushOutbox()` resends each queued command **with its original `request_id`**, so the Mac deduplicates a command whose reply was lost.
- If the phone cannot reach the Mac, the bubble says the command is queued, not that it ran.

### Approvals

Scheduled routines default to requiring approval. The phone reads `GET /api/mobile/approvals` and posts `{approve: true|false}` to `POST /api/mobile/approvals/{id}`. Approval executes the routine's real steps and records a run; denial marks the approval `rejected`. The same rows are visible on the Mac Automations page.

### Screenshot

`GET /api/mobile/screenshot` runs the real `take_screenshot` tool and returns a `FileResponse` image. It is not a cached demo image. If Screen Recording is not granted, the tool returns `permission_required`; see [known limits](#known-limits-and-rough-edges) for the phone's handling of that JSON error.

### Lid-closed controls

| Button | What it calls | What actually happens |
|---|---|---|
| **Arm lid-closed** | `POST /api/mobile/keepawake` | Calls `keepawake.arm_lid_closed(minutes=120, prompt_timeout=45)`. The Mac shows one admin prompt; a detached privileged helper runs `pmset -a disablesleep 1`, holds it for the window, reverts at the end or below 20% battery, and removes its state file. Success is reported as `armed` only when `pmset -g` confirms `SleepDisabled 1`. |
| **Allow sleep** | `DELETE /api/mobile/keepawake` | Stops `caffeinate` and asks for admin again if `disablesleep` is still 1. |
| (Mac page) **Keep awake** | `POST /api/mobile/keepawake/awake` | Starts `caffeinate -dims`; no admin needed. This keeps the Mac awake with the lid **open**. |

The phone request does not wait two minutes for a prompt nobody is standing near; it uses a 45-second prompt timeout. If no one approves it, the response is `needs_admin` and the phone shows that message. Lid-closed mode is a bounded window, never a permanent setting.

### Mobile endpoints

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/mobile/pair` | Exchange a one-time code for a device token. |
| GET | `/api/mobile/session` | Validate the token and return the user. |
| GET | `/api/mobile/status` | Version, user, bridge state, keep-awake state, pending approval count, 8 recent audit rows. |
| POST | `/api/mobile/command` | Run a command with `request_id` dedupe. |
| GET | `/api/mobile/approvals` | Pending approvals. |
| POST | `/api/mobile/approvals/{id}` | Approve or deny. |
| GET | `/api/mobile/keepawake` | Real power/keep-awake status. |
| POST | `/api/mobile/keepawake` | Arm lid-closed mode. |
| POST | `/api/mobile/keepawake/awake` | Start `caffeinate`. |
| DELETE | `/api/mobile/keepawake` | Release keep-awake and lid mode. |
| GET | `/api/mobile/screenshot` | Real screenshot image. |
| POST | `/api/mobile/pair-code` | Mac-side code creation. |
| GET / POST | `/api/mobile/pause` | Read/set the global remote-control pause. |
| GET | `/api/mobile/devices` | Paired devices plus the LAN URL and keep-awake state. |
| DELETE | `/api/mobile/devices/{id}` | Revoke one phone. |

---

## The desktop app

The Mac UI is a single-page app served at `/`. Every tab reads and writes the same per-user records.

| Page | What the controls do |
|---|---|
| **Command center** | Text/voice commands, provider chip, connection chip, permission chip, hands-free toggle, wake-word toggle, retry, clear chat, speak/stop. The "What Gravity is doing" panel streams real tool/bridge/screen events via SSE and renders the visible plan plus Confirm/Cancel for outward actions. Sends `POST /api/command` with history. |
| **Computer** | Permission status plus real app launch, URL, clipboard read/write and notification controls. Screenshot and pointer/keyboard controls are not shown here; those actions remain available through commands and their `/api/computer/*` routes. Permission buttons open the correct macOS pane or ask macOS directly. |
| **Expenses** | List, add, delete, export CSV. |
| **Tasks** | List, add, toggle complete, delete. Due tasks notify via the scheduler even with the UI closed. |
| **Tickets** | List, open, change status, delete. |
| **Mail** | Draft/send, resend a saved email, delete a record. Sending goes through the same `send_email` tool and honest statuses. |
| **Notes** | Save a Markdown note, search, delete (removes the file too). |
| **Memory** | List, delete one, clear all, with confirmation. |
| **Automations** | Create a routine from tool steps and a natural-language schedule, run now, dry-run (plan only), delete, approve/reject, view run history. |
| **Integrations** | Per-service status (`configured`, missing secrets, actions) and a runner for real API actions. Secrets never come back to the browser; the UI shows masked state. |
| **Browser bridge** | Connectivity, token preview, copyable setup snippet, rotate token, capability list. |
| **Remote companion** | Telegram bot status, pairing code, unlink, send a test message. |
| **Phone** | Generate a pairing code, show the LAN URL, list/revoke devices, pause/resume remote control, arm lid-closed mode or keep awake. |
| **MCP** | Server status, token reveal/rotate, tool/plugin listing, plugin template. |
| **Screen AI** | Invoice total, "describe this screen", "what changed?", save OCR to a note, log an invoice expense, translate visible text, and start/stop live translate/read/changes/vision watching. Vision is screen-only, never camera. Every result shows the exact tool message and returned OCR text. |
| **Settings** | Provider and model, account connections, voice in/out, background & wake word (launch style, start at login, hands-free, hotkey, outward-action confirmation), email/SMTP, sheet webhook, Google project, update feed, vault status, permissions, profile/password, delete account. |
| **Activity log** | The last 100 audit rows with source, tool, model and true status. |

UI confirmations (`window.confirm`) still exist for destructive **local** actions (delete expense/task/note/memory, disconnect account, rotate tokens, delete account). Outward-facing tool calls now have a real backend gate: see [Confirmations, plans and live progress](#confirmations-plans-and-live-progress). Scheduled routines bypass the spoken gate because the routine/approval flow already asked; every individual step still writes an audit row.

---

## Background work

These run inside the server process, so they do not depend on a browser tab being open.

| Worker | Interval | What it does |
|---|---|---|
| Reminder scheduler | 20 s | Finds due tasks/events that have not fired, posts a real macOS notification (`Gravity AI · Reminder` / `· Event`), and marks them delivered even if notifications are blocked so it does not spam. |
| Routine scheduler | 30 s | Finds due routines. If approval is required (default), creates a pending approval; otherwise executes the steps and records success/failure. It then computes the next occurrence. |
| Companion scheduler | 2 s | Long-polls Telegram `getUpdates` for users with a linked bot token, applies only enabled accounts, and routes message text through the same action path. |
| Lid-closed helper | detached | Holds `pmset -a disablesleep 1` for the bounded window, checks battery every 20 s, reverts below the 20% guard, and deletes its state file when done. |
| Mobile status polling | 15 s (phone) | Refreshes bridge/power/lid state, the activity feed and approvals, and flushes the outbox. |
| Screen watch thread | 1.5–N s (per user) | Re-OCRs the real screen and compares hashes. Translate/read/changes publish only genuinely new text; vision sends a real screenshot plus OCR to ChatGPT on changes and on a bounded periodic refresh. One active watch per user; stop clears it. |
| Progress bus | event-driven | `backend/progress.py` keeps the last 40 events and current plan per user, pushes to SSE subscribers, and sends 15 s keep-alives. It never changes a tool result. |
| Native settings sync | 30 s | The Swift shell polls `/api/native/config` with its per-launch token so web Settings changes to launch style, hotkey, wake word and hands-free take effect without rebuilding. |

The native app launches as an `LSUIElement` agent: no Dock icon, no window at launch, a status item that is always available, and no termination when the window closes. It watches its parent process (`GRAVITY_PARENT_PID`) and exits when the shell disappears, so a closed app does not leave an orphan server. Start-at-login uses `SMAppService` and reports honestly when macOS still needs approval in System Settings → General → Login Items &amp; Extensions.

---

## The browser bridge

The bridge is how Gravity uses the browser profile you are already signed into, without Google OAuth.

### Delivery

1. The extension opens `GET /api/bridge/ws?token=…` (preferred) or long-polls `GET /api/bridge/poll`.
2. The server marks the user seen and considers the extension connected for 75 seconds (`CONNECTED_WINDOW`).
3. A workspace tool calls `bridge.run(user_id, action, payload)`.
4. If the bridge is disabled → `bridge_disabled`. If it is not connected → `bridge_unavailable` with `needs_extension: true`.
5. Otherwise a command id is queued and the caller waits up to 45 seconds (`GRAVITY_BRIDGE_TIMEOUT`, default 45).
6. The extension performs a DOM-level action in the right tab and posts `{type: "result", id, result}` or `POST /api/bridge/result`.
7. The server wakes the waiting caller and returns the extension's own result, including `confirmed` for Gmail sends.

At-least-once delivery: the last delivered command stays in flight and is redelivered every 3 seconds (`REDELIVER_AFTER`) until the extension acknowledges it. The extension dedupes by command id. In-flight entries expire after 60 seconds (`INFLIGHT_TTL`). If nothing answers, the caller gets `bridge_timeout` — never a pretend success.

### Real stage passthrough

The extension posts `{stage, command_id, action, result, error}` to `POST /api/bridge/progress` at each real step. `bridge.set_stage()` records it, adds it to `/api/bridge/status` as `stage`, and publishes a `kind: "bridge"` event to the live progress stream. The Command page can therefore show "opening Gmail → composing → confirming" from the extension's own state. No stage is generated by the server, and a stage is not a success: only the final result from step 7 can set `ok: true`.

### Capabilities

`gmail.search`, `gmail.inbox`, `gmail.read`, `gmail.send`, `gmail.reply`, `gmail.draft`, `docs.create`, `docs.append`, `docs.read`, `sheets.create`, `sheets.append`, `sheets.read`, `calendar.list`, `calendar.create`, `drive.search`, `whatsapp.send`.

Attachments are fetched through `GET /api/bridge/file`, which returns base64 for local files up to 12 MB and refuses missing (`not_found`) or oversized (`too_large`) files.

---

## If something does not work

| What you see | What it means | What to do |
|---|---|---|
| "The local engine only understands concrete commands" | No connected model and no matching rule. | Connect an account in Settings, or use a concrete command. |
| "… is not connected, so I used the built-in local intent engine" | The chosen provider was missing credentials or OAuth failed. | Reconnect the account; the notice names the failure. |
| "… failed (…). Used the local intent engine instead." | The provider errored mid-request. | Retry, check the key/connection, or read the notice. |
| `needs_confirmation` | An outward-facing tool is waiting. The summary names the exact action; nothing has happened. | Say "confirm" or press **Confirm** to execute once, or "cancel" to drop it. |
| `calendar_conflict` | A real event overlaps the requested time. Nothing was created. | Say "book anyway" to override explicitly, or pick another time. |
| `needs_setup` on Screen AI | Translation or visual reasoning needs a connected model. OCR still works. | Connect ChatGPT or Gemini in Settings → Accounts & connections. |
| `no_total_found` / `needs_review` | OCR saw amounts but no reliable final total. | Check the OCR text shown with the result, or connect a model for disambiguation. |
| `needs_setup: browser_bridge` | A Google tool needs either the extension or OAuth. | Install/connect the extension, or connect Google Workspace. |
| `needs_setup: google_login` | The browser is open but not signed into Google. | Sign into the Google account in that Chrome profile. |
| `needs_setup: browser` | No automatable browser was found. | Open Chrome, or grant Automation permission. |
| `bridge_unavailable` | The extension is not polling. | Open Chrome, confirm the extension and token. |
| `bridge_timeout` | The extension took longer than 45 seconds. | The action was **not** confirmed; check the tab. |
| `permission_required` | macOS TCC denied Screen Recording / Accessibility / Automation. | Grant it in System Settings → Privacy & Security, then refresh. |
| `needs_admin` | Lid-closed mode needs the Mac password. | Approve the prompt on the Mac, or press Arm again. |
| Start-at-login shows as off | `SMAppService` registered the helper, but macOS has not approved it. | Approve Gravity AI in System Settings → General → Login Items & Extensions. The app does not claim it is enabled until macOS confirms. |
| `needs_config` | An integration token exists but a required channel/repo/project is empty. | Fill the non-secret config on the Integrations page. |
| `network_error` | A third-party API was unreachable. | Retry; check connectivity. |
| `not_configured` | No update feed URL. | Set one, or ignore updates. |
| Phone says "queued" | The Mac was unreachable; the command is in the local outbox. | Bring the Mac online; it flushes on the next successful status refresh. |
| Phone gets 403 | Remote control is paused on the Mac. | Resume from the Phone page. |
| Phone gets 401 | The device token was revoked or is invalid. | Generate a new code and pair again. |

---

## Known limits and rough edges

These are real behaviors, not roadmap promises.

1. **`confirm_computer_use` is not enforced.** The setting exists in `DEFAULT_SETTINGS`, but no backend tool path reads it. Desktop actions rely on macOS TCC and the user's own request.
2. **`send_email` does not fall through when the extension says `needs_sign_in`.** It keeps a draft and reports `sent: false`. It does not then try OAuth or SMTP in the same turn.
3. **`create_calendar_event` writes the local `.ics` before any remote attempt, but only after the conflict check.** If the bridge or Google fails, the local event remains by design; an overlap is caught before any file is written.
4. **`append_to_sheet` has no browser-extension path.** It requires Google OAuth plus a spreadsheet id, or an HTTPS webhook.
5. **`create_sheet` undo mapping is nominal.** The spreadsheet lives in Google; the local undo entry cannot delete it.
6. **Phone screenshot errors are JSON with HTTP 200.** The phone checks `response.ok` and treats the body as an image, so a `permission_required` failure can render as a broken image instead of the message. The status body still contains the truth.
7. **Lid-closed arming requires a person at the Mac.** The phone cannot type the admin password. The 45-second prompt timeout usually returns `needs_admin` if no one approves it.
8. **The Android APK is scaffolded, not built.** The native WebView shell exists, but `adb`, `gradle`, `sdkmanager` and an Android SDK are not present on this machine. The served `/m` web app is the working client.
9. **Multi-display OCR/click is unverified here.** The code supports multiple displays with a single-display fallback, but this Mac has one 1470×956 display.
10. **Notarization is not done.** There is no Apple Developer ID in this environment; the update feed checkpoint is a placeholder.
11. **The phone has no conversation history.** Pending slot filling works server-side, but a connected model only sees the current phone turn.
12. **The phone is LAN-only by default.** There is no cloud relay; remote use needs a tunnel or VPN that you configure. Tailscale/cloudflared are not installed here.
13. **YouTube playback is best-effort scraping.** YouTube can change its HTML; when no video id is found Gravity opens a search page and says so.
14. **The local engine is intentionally narrow.** Free-form reasoning requires a connected model. This is a design choice, not a hidden fallback.
15. **Bridge tokens and MCP tokens are stored in plain settings.** The extension and MCP client must present them, so they cannot be hashed like account sessions. Rotate them if exposed.
16. **Routine steps stop at the first failure.** Later steps in that run are skipped and the run is recorded as `failed`.
17. **True always-on keyword spotting is not bundled.** The native shell uses on-device `SFSpeechRecognizer` when macOS supports it and gates hands-free speech on "Hey/OK Gravity" before sending anything. A tiny Core ML keyword model would still be needed for sub-watt VAD/keyword spotting; no such model is shipped, and the app does not claim otherwise.
18. **Start-at-login needs macOS approval.** `SMAppService` can register the helper, but macOS requires a person to approve it in Login Items & Extensions. The settings page reports the real state instead of assuming success.
19. **Screen presence is polling, not a passive camera.** Live watch re-OCRs the screen on a timer. Translation and read-aloud act on changed text; screen-only live vision sends an actual screenshot plus that OCR text to ChatGPT and speaks the answer. Translation or visual reasoning requires a connected model; without one the tools return `needs_setup` with the OCR text intact.
20. **Bridge stage passthrough is wired but not live-verified here.** `POST /api/bridge/progress` and the extension's stage posts are implemented and unit-tested at the server boundary; a signed-in Chrome profile was not used to prove the full timeline in this environment.
21. **Progress events are in-process.** The bus keeps the last events and current plan in memory, so a server restart clears them. The audit log is the durable record.

---

## Complete route map

142 application routes (plus FastAPI's `/openapi.json` and the `/static` mount), grouped as the server registers them.

### Auth (6)

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/auth/register` | Create an account (rate-limited). |
| POST | `/api/auth/login` | Verify password, issue a session token. |
| GET | `/api/auth/me` | Current user + provider status. |
| PATCH | `/api/auth/profile` | Name, onboarding, password change. |
| POST | `/api/auth/logout` | Revoke the current session. |
| DELETE | `/api/auth/account` | Password-confirmed account purge. |

### Settings, connections, voice (14)

| Method | Route | Purpose |
|---|---|---|
| GET / PUT | `/api/settings` | Read/save non-secret settings and secret fields. |
| POST | `/api/settings/test/provider` | Tiny real provider call. |
| POST | `/api/settings/test/email` | Real SMTP/Google test message. |
| GET | `/api/settings/models` | Model catalog for the configured provider. |
| GET | `/api/connections` | Connected-account status. |
| POST | `/api/connections/{provider}/start` | Begin OAuth/device flow. |
| GET | `/api/connections/callback/{provider}` | OAuth callback. |
| POST | `/api/connections/{provider}/test` | Verify a connection. |
| DELETE | `/api/connections/{provider}` | Delete stored OAuth tokens. |
| GET | `/api/connections/models` | Models available to the connection. |
| GET | `/api/voice/voices` | Available system/ElevenLabs voices. |
| POST | `/api/voice/speak` | Synthesize audio (`say` or ElevenLabs). |
| POST | `/api/voice/transcribe` | Whisper/Gemini transcription of an upload. |

### Live progress, confirmation and screen presence (11)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/progress` | Recent per-user events, current plan, pending confirmation, screen-watch status. |
| GET | `/api/progress/stream` | SSE stream of the same events; accepts `?token=` for `EventSource`. |
| GET | `/api/confirmation` | Whether a destructive action is waiting. |
| POST | `/api/confirmation` | Approve or cancel it through the normal agent path. |
| GET | `/api/screen/watch` | Screen-watch status and public session summary. |
| POST | `/api/screen/watch` | Start, stop or query a translate/read/changes/vision watcher. |
| POST | `/api/screen/invoice` | OCR the real screen and extract the final payable amount. |
| POST | `/api/screen/vision` | Screen-only live vision: real screenshot + OCR + connected ChatGPT answer. |
| POST | `/api/screen/translate` | OCR + connected-model translation into a target language. |
| POST | `/api/screen/changes` | Compare with the last OCR snapshot and return newly added text. |
| POST | `/api/screen/note` | Save the exact OCR text as a real Markdown note. |

### Desktop and permissions (18)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/permissions` | TCC snapshot for the signed process. |
| POST | `/api/native/permissions` | Native shell publishes its live grants. |
| GET | `/api/native/config` | Native shell reads launch/wake/hotkey settings with its per-launch token. |
| POST | `/api/permissions/request` | Trigger a permission request. |
| POST | `/api/permissions/open/{pane}` | Open the relevant System Settings pane. |
| GET | `/api/computer/status` | Active window, mouse, permission summary. |
| POST | `/api/computer/mouse` | Move/click the real pointer. |
| POST | `/api/computer/drag` | Drag between coordinates. |
| POST | `/api/computer/scroll` | Scroll the focused app. |
| POST | `/api/computer/type` | Type real text. |
| POST | `/api/computer/key` | Press a key/shortcut. |
| POST | `/api/computer/open` | Open an app. |
| POST | `/api/computer/url` | Open an http(s) URL. |
| POST | `/api/computer/clipboard` | Read/write the clipboard. |
| POST | `/api/computer/notify` | Post a notification. |
| POST | `/api/computer/screenshot` | Capture and return a screenshot. |
| GET | `/api/computer/screenshot` | Latest screenshot image. |
| POST | `/api/computer/shortcut` | Run an Apple Shortcut. |

### Phone (16)

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/mobile/pair` | Exchange pairing code for a device token. |
| GET | `/api/mobile/session` | Validate the device token. |
| GET | `/api/mobile/status` | Live status feed. |
| POST | `/api/mobile/command` | Run a command with dedupe. |
| GET | `/api/mobile/approvals` | Pending approvals. |
| POST | `/api/mobile/approvals/{approval_id}` | Approve/deny. |
| GET / POST | `/api/mobile/keepawake` | Read/arm lid-closed mode. |
| POST | `/api/mobile/keepawake/awake` | `caffeinate` only. |
| DELETE | `/api/mobile/keepawake` | Release keep-awake/lid mode. |
| GET | `/api/mobile/screenshot` | Real screenshot image. |
| POST | `/api/mobile/pair-code` | Create a code from the Mac. |
| GET / POST | `/api/mobile/pause` | Pause/resume all remote control. |
| GET | `/api/mobile/devices` | Device list + LAN URL + keep-awake. |
| DELETE | `/api/mobile/devices/{device_id}` | Revoke a device. |

### Bridge (8)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/bridge/hello` | Capability handshake. |
| GET | `/api/bridge/poll` | Long-poll fallback. |
| POST | `/api/bridge/result` | Extension posts a result. |
| POST | `/api/bridge/progress` | Extension posts its real stage; mirrored into live progress. |
| GET | `/api/bridge/file` | Base64 local file for attachments. |
| GET | `/api/bridge/status` | Connectivity, token preview, setup snippet. |
| POST | `/api/bridge/token/rotate` | Rotate the bridge token. |
| WS | `/api/bridge/ws` | Persistent command channel. |

### Automations (11)

| Method | Route | Purpose |
|---|---|---|
| GET / POST | `/api/routines` | List / create routines. |
| PATCH / DELETE | `/api/routines/{routine_id}` | Update / delete. |
| POST | `/api/routines/{routine_id}/run` | Run now (may return an approval). |
| GET | `/api/routines/{routine_id}/dry-run` | Plan the steps without running them. |
| GET | `/api/approvals` | Pending approval list. |
| POST | `/api/approvals/{approval_id}/decide` | Approve/reject. |
| GET | `/api/undo` | Recent reversible/irreversible actions. |
| POST | `/api/undo/{undo_id}` | Undo a specific action. |
| POST | `/api/undo/last` | Undo the most recent one. |

### Extensions: integrations, companion, MCP (12)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/integrations` | Service catalog + configured state. |
| POST | `/api/integrations/{service}/{action}` | Run a real integration action. |
| GET | `/api/companion` | Telegram bot/link/scheduler status. |
| POST | `/api/companion/pair` | Create a 30-minute pairing code. |
| POST | `/api/companion/notify` | Send a Telegram message to linked chats. |
| DELETE | `/api/companion/link` | Unlink Telegram chats. |
| GET | `/api/mcp/status` | MCP server status. |
| GET | `/api/mcp/token` | Reveal the MCP token. |
| POST | `/api/mcp/token/rotate` | Rotate it. |
| GET | `/api/mcp/tools` | Tool and plugin listing. |
| GET | `/api/mcp/plugin-template` | Generated plugin scaffold. |
| POST | `/api/mcp` | JSON-RPC endpoint. |

### Records and system (45)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/health` | Version, uptime, platform. |
| POST | `/api/command` | Main reasoning/action endpoint. |
| POST | `/api/reminders/run` | Trigger the reminder sweep now. |
| GET | `/api/reminders/status` | Scheduler state and due items. |
| GET | `/api/system/browser` | Browser automation status. |
| GET | `/api/system/readiness` | Provider, Google, SMTP, browser, permissions. |
| GET | `/api/dashboard` | Counts and recent records. |
| GET / POST | `/api/expenses` | List / add. |
| DELETE | `/api/expenses/{expense_id}` | Delete. |
| GET / POST | `/api/tasks` | List / add. |
| PATCH / DELETE | `/api/tasks/{task_id}` | Toggle / delete. |
| GET / POST | `/api/tickets` | List / open. |
| PATCH / DELETE | `/api/tickets/{ticket_id}` | Status / delete. |
| GET / POST | `/api/emails` | List / draft-or-send. |
| POST | `/api/emails/{email_id}/send` | Resend a saved email through `send_email`. |
| DELETE | `/api/emails/{email_id}` | Delete the record. |
| GET / POST | `/api/notes` | List / save Markdown. |
| DELETE | `/api/notes/{note_id}` | Delete row and file. |
| GET / POST | `/api/memories` | List / add. |
| DELETE | `/api/memories/{memory_id}` | Delete one. |
| DELETE | `/api/memories` | Clear all. |
| GET / POST | `/api/events` | List / create (writes `.ics`). |
| POST | `/api/events/{event_id}/open` | Open the `.ics` in the default app. |
| GET | `/api/activity` | Last 100 audit rows. |
| GET | `/api/export/expenses.csv` | CSV export. |
| GET | `/api/export/all.json` | Full JSON export + file. |
| GET / POST | `/api/keepawake` | Read/arm lid-closed mode from the Mac. |
| POST | `/api/keepawake/awake` | `caffeinate`. |
| DELETE | `/api/keepawake` | Release. |
| GET | `/api/updates/check` | Compare against the feed. |
| GET | `/api/updates/manifest` | Build manifest. |
| GET | `/api/vault/status` | Encryption-at-rest status. |
| POST | `/api/vision/describe` | Screenshot → connected vision model. |
| GET | `/api/download/dmg` | Built DMG or 404. |
| GET | `/api/download/zip` | Built ZIP or 404. |

### App (2)

| Method | Route | Purpose |
|---|---|---|
| GET | `/` | Desktop single-page app. |
| GET | `/m` | Phone app. |

---

## Verify it yourself

```bash
# Unit tests (no network required): OAuth, provider choice, local intents, tools,
# keep-awake, routines, undo, remote pairing, confirmations, calendar conflicts,
# progress isolation, natural-language routine drafts and screen OCR helpers.
python3 -m pytest -q

# HTTP smoke test against a throwaway server and database (29 checks)
python3 tests/smoke_server.py

# Syntax checks
python3 -m py_compile server.py backend/*.py
for f in static/*.js extension/*.js; do node --check "$f"; done

# Live health and phone page
curl -s http://127.0.0.1:8765/api/health
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/m
```

To watch real behavior rather than read about it, open **Activity log** on the desktop or the phone's **Activity** tab. Every tool call appears there with the status this document describes — including the failures.
