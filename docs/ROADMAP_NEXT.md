# Gravity AI — Next Features (v3.2 → v4.0)

Everything in v3.2.0 is implemented and verified offline except the items listed in
[Not verifiable on this machine](#not-verifiable-on-this-machine). This pass added the
features below; the remaining backlog follows. For the exact current behavior of every
command, see [WHAT_HAPPENS_WHEN.md](WHAT_HAPPENS_WHEN.md). Keep the two in sync: that
document is the behavior contract, this one is the remaining work.

Design rules that every item must obey:

1. **No pretended success.** A result is `ok: true` only when the real surface
   confirmed it (Gmail DOM, macOS API, remote API response).
2. **Honest fallbacks.** Missing permission, token or sign-in returns
   `needs_setup` / `needs_sign_in` / `permission_required` with the exact next step.
3. **Per-user isolation.** New state goes through `backend/db.py` keyed by `user_id`.
4. **Commit only when asked.** Work stays in the tree until you ask to commit, and is
   never pushed unless you ask.

---

## Shipped in this pass

| Requested feature | What exists now | Proof |
|---|---|---|
| Spoken confirmation | `backend/guard.py` gates send/create/write tools with a five-minute, one-shot SQLite confirmation. "Confirm" runs it once; "cancel" does nothing. Calendar conflicts are checked first so the user is not asked twice. | `tests/test_new_features.py` covers block, confirm, cancel, routine bypass and `execute_tool()` wiring; 116 offline tests pass. |
| Natural-language routines | "Every 6pm send good morning to mamma" becomes a reviewable `run_integration → whatsapp/send_message` step scheduled for `daily at 6:00 PM`. Nothing is saved until "create it". | Draft, non-recurring rejection and approval/save flow are unit-tested. |
| Live progress + visible plan | `backend/progress.py` publishes per-user tool, plan, bridge and screen events to `/api/progress` and `/api/progress/stream` (SSE). Compound requests show numbered steps; the Command page renders both. | Smoke test checks `/api/progress` and honest confirmation/screen status; progress isolation and planner tests pass. |
| Calendar conflict check | `backend/calendar_check.py` compares precise start/end times from Google Calendar or the local event store before anything is written. A clash returns `calendar_conflict`; "book anyway" is an explicit override. | Real overlap, non-overlap and tool wiring are unit-tested. |
| First-class integrations | Notion `create_task` / `append_page` / `get_page`, GitHub `create_pull` / `list_pulls` / `assign_issue`, and Linear `list_teams` / `update_issue` / `add_comment` use the same honest `needs_setup` contract. | Registered in `TOOL_SCHEMAS` and compile-clean; live API verification still needs real user tokens. |
| True background operation | The native shell is an `LSUIElement` agent: no Dock icon, hidden window at launch, always-present status item, global hotkey, no terminate-on-window-close, and optional `SMAppService` login item. Carbon masks are used for the hotkey and modifier-less specs are refused, so plain Space never starts the mic. | Full Swift compile is clean; macOS login approval still needs a person. |
| On-device wake word | Native `SFSpeechRecognizer` prefers on-device recognition when macOS supports it, and hands-free speech is gated on "Hey Gravity" / "OK Gravity" before anything is sent. No audio is sent just to detect the wake phrase. | Swift compile and web/native settings polling are clean; a tiny Core ML keyword model is still a separate backlog item. |
| Screen presence | Real tools for invoice total, translation, OCR change detection, expense/note creation and live watching. Translation uses the selected connected model and retries stale models; `needs_setup` is honest. | Model selection, stale-model retry and watcher paths are unit-tested; Screen AI page shows exact tool output. |
| Screen-only live vision | Live watch mode `vision` and `POST /api/screen/vision` send the real screenshot plus OCR text to ChatGPT, speak the answer, and report `needs_setup` without a connection. No camera is used. | Screenshot/OCR reuse, spoken answer, bounded watch refresh and UI controls are covered by source and unit tests; live API call still needs a connected ChatGPT account. |
| Telegram companion two-way | Linked chats route text through the same agent path, with pairing codes and per-user isolation. | Routes and scheduler are compile-clean; live bot verification needs a user token. |
| Bridge stage passthrough | The extension POSTs real stages to `/api/bridge/progress`; `bridge.set_stage()` mirrors them into `/api/bridge/status` and live progress. | Server boundary is wired and compile-clean; full timeline needs a signed-in Chrome profile to verify live. |

---

## Remaining backlog

### 1. Bridge self-heal panel and test action

**Why:** stage passthrough is shipped, but the Browser bridge page still does not offer a
one-click "Test action" or a timeline of the last five real bridge actions.
**Build:** add a "Test action" button that runs `bridge_status` then a read-only
`gmail.search` with `limit: 1`; render `stage`, `lastAction` and `lastResult` from
`/api/bridge/status` as a short timeline.
**Verify:** kill the extension → honest `bridge_unavailable`; reload it → a real search
result appears with three distinct stages.
**Files:** `static/views-expansion.js`, `backend/bridge.py`, `server.py`.

### 2. Session recorder → routine

**Why:** people repeat the same small set of clicks; recording turns that into a
one-line routine without writing tool steps by hand.
**Ready:** natural-language routine drafts and `db.add_audit()` already exist.
**Build:** a "Record" toggle captures audit entries for N minutes, strips read-only
noise, then offers "Save as routine" prefilled with the captured steps.
**Verify:** perform three actions, stop, save, run once and compare the executed steps
with the recorded list.
**Files:** `backend/routines.py`, `backend/db.py`, `server.py`, `static/views-expansion.js`.

### 3. Offline queue for bridge actions

**Why:** if Chrome is closed the action currently fails immediately; queuing it for
"send this when I'm back" is more useful.
**Ready:** `bridge.run` returns `bridge_unavailable`; `_queues` is per user.
**Build:** an optional `queue_if_offline` flag writes a `pending_bridge` row; a worker
drains it when `bridge.connected(user_id)` becomes true and notifies on completion.
**Verify:** queue a Gmail search with Chrome quit, reopen Chrome + extension, confirm
the result and audit entry.
**Files:** `backend/bridge.py`, `backend/db.py`, `server.py`.

### 4. Email triage digest

**Why:** "what needs me today?" is the highest daily-value read-only Gmail action.
**Dependency:** a signed-in Gmail profile in the bridge (no OAuth).
**Build:** a `gmail.triage` content-script action grouping unread mail into
needs-reply / FYI / receipts, plus an 08:30 routine that speaks a three-line summary.
**Verify:** the digest count equals the visible unread count in that profile.
**Files:** `extension/content/gravity.js`, `backend/workspace_browser.py`, `backend/routines.py`.

### 5. Durable, resumable plans

**Why:** visible plans currently live in the in-process progress bus, so a server
restart clears them.
**Ready:** `backend/planner.py` and `progress.publish_plan()` already model ordered
steps with statuses.
**Build:** persist plans and step statuses in SQLite keyed by `user_id`, resume a
paused plan after approval, and mark abandoned plans honestly.
**Verify:** start a compound request, kill the server midway, restart, confirm the
plan and completed steps are still reported correctly.
**Files:** `backend/progress.py`, `backend/db.py`, `backend/tools.py`, `server.py`.

### 6. Tiny on-device keyword model

**Why:** native phrase gating is shipped, but a dedicated Core ML keyword spotter
would remove the need to hold on-device speech recognition open while hands-free is on.
**Build:** bundle a small "hey gravity" classifier behind the existing mic pipeline;
keep the hotkey and push-to-talk fallbacks; no cloud audio.
**Verify:** 20 "Gravity" utterances trigger ≥18 times and 20 unrelated loud phrases
trigger zero times.
**Files:** `native/GravityAI.swift`, `native/build_app.sh`.

### 7. Signed, notarized auto-update

**Why:** `updates.py` and the appcast exist but the feed is a placeholder.
**Dependency:** Apple Developer ID + notarytool credentials.
**Build:** publish the appcast, sign the DMG with a Developer ID, staple the ticket,
and point `updates.py` at the public feed with a SHA-256 check.
**Verify:** install v3.2.0, publish v3.2.1, confirm the in-app prompt and matching hash.
**Files:** `packaging/`, `backend/updates.py`.

---

## Not verifiable on this machine

| Item | Blocker | What is verified instead |
|---|---|---|
| Real Gmail send / Docs / Sheets write | test Chrome profile is not signed into Google | the honest `not_signed_in` answer over the live WebSocket |
| Live third-party integration writes | no user tokens for Notion/GitHub/Linear | `needs_setup` contract, registered schemas and compile checks |
| Multi-display OCR / click | only one display (1470×956) | single-display OCR + global-coordinate clicks |
| Lid-closed arming | needs the Mac admin password in a GUI prompt | honest `needs_admin` path; `pmset` state read truthfully |
| Start-at-login | macOS approval is required in Login Items & Extensions | `SMAppService` registration and honest settings state |
| Native Android APK | Android SDK not installed (JDK present) | installable web app at `/m` |
| Notarized update | no Apple Developer ID | locally signed build, DMG + ZIP produced |
| Full bridge stage timeline | needs a signed-in Chrome profile | `/api/bridge/progress` server boundary and progress event tests |
| Tiny Core ML wake word | no bundled keyword model | on-device `SFSpeechRecognizer` plus native "Hey Gravity" gate |

---

## Current readiness

- **59 tools** registered; 13 Workspace/page actions over the bridge.
- **144 application routes** plus `/openapi.json` and `/static`.
- **116 offline tests** pass; `python3 tests/smoke_server.py` passes 30/30 HTTP checks.
- `python3 -m py_compile backend/*.py server.py` and `node --check static/*.js extension/*.js` are clean.
- Confirmation, routine draft, calendar conflict, progress, selected-model translation, screen-only vision and hotkey source guards are covered by `tests/test_new_features.py`.
- Bridge uses WebSocket primary (`/api/bridge/ws`) with HTTP long-poll fallback, at-least-once delivery, extension-side dedupe, a 3 s redelivery nudge and a 45 s honest timeout.
