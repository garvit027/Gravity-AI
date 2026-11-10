# Gravity AI — Next Features (v3.2 → v4.0)

Everything in v3.2.0 is implemented and live-verified except the items listed in
[Not verifiable on this machine](#not-verifiable-on-this-machine). This document is
the implementation-ready backlog: each item states the real dependency, the files it
touches, and how we prove it works without faking a result.

For what the current build actually does per command, see
[WHAT_HAPPENS_WHEN.md](WHAT_HAPPENS_WHEN.md). Keep the two in sync: that document is
the behavior contract, this one is the remaining work.

Design rules that every item below must obey:

1. **No pretended success.** A result is `ok: true` only when the real surface
   confirmed it (Gmail DOM, macOS API, remote API response).
2. **Honest fallbacks.** Missing permission, missing token or missing sign-in returns
   `needs_setup` / `needs_sign_in` / `permission_required` with the exact next step.
3. **Per-user isolation.** New state goes through `backend/db.py` keyed by `user_id`.
4. **Uncommitted by default.** Changes stay in the worktree until you ask to commit.

---

## Tier 1 — highest value, everything already installed (ship next)

### 1. Bridge health + self-heal panel
**Why:** the WebSocket transport is now the fastest path (1.2 s round-trip), so its
health deserves a first-class UI instead of a hidden status call.
**Ready:** `bridge.status()` already reports `connected`, `last_seen_seconds`,
`queued`, `capabilities`; the extension already records `stage`, `stageAt`,
`lastAction`, `lastResult` in `chrome.storage.local`.
**Build:** Extend `/api/bridge/status` with `stage`/`lastAction`/`lastResult` passthrough,
add a "Test action" button on the Browser bridge page that runs `bridge_status` then a
read-only `gmail.search` with `limit: 1`, and render a timeline of the last 5 actions.
**Verify:** kill the extension → status flips to `connected: false` within 75 s; click
Test → honest `bridge_unavailable`; reload the extension → Test succeeds.
**Files:** `backend/bridge.py`, `server.py`, `static/views-expansion.js`.

### 2. Voice confirmation for destructive actions ("read-back before send")
**Why:** `gmail.send` and `send_whatsapp` are irreversible; a spoken read-back is the
single biggest trust upgrade for a voice-first assistant.
**Ready:** `pending_actions` slot-filling already exists, and `routines` already models
`require_approval` with an approvals table.
**Build:** add `confirm: true` to the send tools; when set, store
`{tool, args, expires_at}` in `pending_actions`, speak "Send to X, subject Y. Say
confirm." and execute only on the next `confirm` utterance. Reuse the approvals UI.
**Verify:** live — send with `confirm` and no follow-up → nothing sent, pending visible;
say "confirm" → the real Gmail DOM confirms and the tool reports `ok: true` only then.
**Files:** `backend/tools.py`, `backend/db.py`, `backend/workspace_browser.py`,
`backend/llm.py` (system prompt rule), `static/views-expansion.js`.

### 3. Session recorder → routine
**Why:** people repeat the same 5 clicks daily; recording turns that into a one-line
routine without writing automations by hand.
**Ready:** `routines` (steps + schedule), `db.add_audit` already logs every tool call
with args and result.
**Build:** a "Record" toggle that snapshots `audit_log` entries for N minutes, then
offers "Save as routine" prefilled with the captured steps; strip read-only noise.
**Verify:** perform 3 actions, stop recording, save, run the routine once and compare
the executed step list with what was recorded.
**Files:** `backend/routines.py`, `backend/db.py`, `server.py`,
`static/views-expansion.js`.

### 4. Offline queue for bridge actions
**Why:** if Chrome is closed the action currently fails immediately; queueing it and
running it when Chrome returns is far more useful for "send this when I'm back".
**Ready:** `bridge.run` already returns `bridge_unavailable`; `_queues` is per user.
**Build:** optional `queue_if_offline` flag on the Workspace tools that stores the
command as a `pending_bridge` row; a background thread drains it once
`bridge.connected(user_id)` is true; notify on completion.
**Verify:** queue a Gmail search with Chrome quit, confirm `queued: true`, reopen
Chrome + extension, confirm the result notification and audit entry.
**Files:** `backend/bridge.py`, `backend/db.py`, `server.py`.

### 5. Per-action timeout + progress in the UI
**Why:** the transport now answers in ~1 s, so a long action should stream progress
instead of freezing the chat bubble.
**Ready:** the extension already writes `stage` on every step; the server can relay it.
**Build:** add `GET /api/bridge/progress` (returns the last stage for the user) and poll
it while a tool runs; show "opening Gmail → composing → confirming".
**Verify:** a slow cold navigation shows three distinct stages before the final result.
**Files:** `server.py`, `extension/background.js`, `static/actions.js`.

---

## Tier 2 — needs one external credential or a signed-in browser

### 6. Calendar write-back with conflict check
**Why:** `calendar.create` exists, but a real assistant must refuse to double-book.
**Dependency:** a Google-signed-in Chrome profile (browser path) — no OAuth needed.
**Build:** before creating, run `calendar.list` for the same day, compare start/end,
return `status: conflict` with the clashing event instead of creating.
**Verify:** create A 10:00–11:00, then attempt A' 10:30–11:30 → refused with the clash
named; approve → both exist.
**Files:** `extension/background.js` (content script), `backend/workspace_browser.py`.

### 7. Email triage digest
**Why:** the highest daily-value read-only action: "what needs me today?"
**Dependency:** signed-in Gmail in the bridge (no OAuth).
**Build:** `gmail.triage` content-script action that groups the inbox into
needs-reply / FYI / receipts, then a routine that runs at 08:30 and speaks a 3-line
summary. Read-only, so no approval gate.
**Verify:** on a signed-in profile, the digest count must equal the visible unread count.
**Files:** `extension/content/gravity.js`, `backend/workspace_browser.py`,
`backend/routines.py`.

### 8. Telegram companion two-way commands
**Why:** `companion.notify` is one-way today; two-way makes it a real remote control.
**Dependency:** a Telegram bot token from @BotFather in Settings.
**Build:** long-poll `getUpdates` in the companion thread, map text → `_run_tool` with
the paired user's id, and require the pairing code before the first command.
**Verify:** message "status" from the phone → real reply with uptime and bridge state.
**Files:** `backend/companion.py`, `server.py`.

### 9. Notion / Linear / GitHub integrations
**Why:** the integrations framework exists but only ships generic HTTP presets.
**Dependency:** one personal token per service (stored in the vault).
**Build:** first-class handlers with the same `needs_setup` contract as the rest;
read + create only, no destructive calls.
**Verify:** with a real token, create a test issue and read it back by id.
**Files:** `backend/integrations.py`, `static/views-expansion.js`.

---

## Tier 3 — differentiators, larger effort

### 10. On-device wake word (replace energy threshold)
**Why:** always-listening currently triggers on loudness; a real wake word stops
accidental activations.
**Build:** small CoreML/keyword-spotting model behind the existing mic pipeline; keep
the hotkey and push-to-talk as fallbacks. No cloud audio.
**Verify:** 20 utterances with "Gravity" → ≥18 triggers; 20 unrelated loud phrases →
0 triggers.
**Files:** `native/GravityAI.swift`, `native/build_app.sh`.

### 11. Multi-step planning with visible plan
**Why:** the agent executes tools one turn at a time; showing a plan first is a big
usability and safety win for 4+ step requests.
**Build:** a planner pass that emits an ordered plan, then executes it with per-step
approval for anything destructive; persist the plan so a crash can resume.
**Verify:** "clean up my week" produces a 4-step plan, pauses before the first write,
and resumes after approval.
**Files:** `backend/llm.py`, `backend/routines.py`, `static/actions.js`.

### 12. Screen-aware help ("what am I looking at?")
**Why:** OCR + vision already work; combining them into a single grounded answer is
the most demo-friendly feature.
**Build:** one tool that captures the frontmost window, OCRs it, and asks the connected
reasoning model to answer about *that* content, citing the recognized text.
**Verify:** open a real invoice PDF → ask "what's the total?" → answer matches the OCR
text, and the OCR text is shown for audit.
**Files:** `backend/vision.py`, `backend/macos_controller.py`, `backend/tools.py`.

### 13. Signed, notarized auto-update
**Why:** `updates.py` and the appcast exist but the feed is a placeholder.
**Dependency:** Apple Developer ID + notarytool credentials.
**Build:** fill the appcast, sign the DMG with a Developer ID, staple the ticket, and
point `updates.py` at the public feed with a SHA-256 check.
**Verify:** install v3.2.0, publish v3.2.1 to the feed, confirm the in-app update
prompts and the downloaded SHA-256 matches.
**Files:** `packaging/`, `backend/updates.py`.

---

## Shipped — phone app and lid-closed mode (v3.2.0)

The mobile client is a real, installable web app served by the Mac (`/m`), not a mock:

- **Pairing:** one-time 6-character code → per-device token, SHA-256 hashed, revocable
  from the Phone page. No account password is stored on the phone.
- **Control:** push-to-talk or typed commands run the same `llm.run_agent` path and the
  same real tools; the activity feed shows the true status of every action.
- **Approvals:** pending actions can be approved or denied from the phone.
- **Screen peek:** requests a real `screencapture`, or an honest
  `permission_required` when Screen Recording is not granted.
- **Lid closed:** bounded `pmset -a disablesleep 1` window behind one admin prompt,
  a detached helper that self-reverts on timeout or at 20% battery, plus `caffeinate`.
  Status reports armed only when `pmset` confirms `SleepDisabled 1`.
- **Security:** device tokens are per-phone and revocable; remote control can be
  paused globally from the Mac; LAN-only by default.

Remaining mobile work is packaging, not behaviour: an Android APK scaffold
(`build_apk.sh`) needs the Android SDK, which is not installed on this machine, and
full PWA installation needs HTTPS or localhost.

---

## Not verifiable on this machine

| Item | Blocker | What is verified instead |
| --- | --- | --- |
| Real Gmail send / Docs / Sheets write | throwaway Chrome profile is not signed into Google | the honest `not_signed_in` answer arrives in ~1.2 s over the live WebSocket |
| Multi-display OCR / click | only one display (1470×956) | single-display OCR + global-coordinate clicks |
| Lid-closed arming | needs the Mac admin password in a GUI prompt | honest `needs_admin` path; `pmset` state read and reported truthfully |
| Native Android APK | Android SDK not installed (JDK present) | installable web app at `/m`, runnable in Chrome today |
| Integrations / companion | no user tokens | `needs_setup` contract, unit-tested |
| Notarized update | no Apple Developer ID | local signed build, DMG + ZIP produced |

## Current readiness

- 53 tools registered; 13 Workspace/page actions over the bridge.
- 93 offline tests pass; `py_compile` and `node --check` clean.
- Bridge: WebSocket primary (`/api/bridge/ws`), HTTP long-poll fallback, at-least-once
  delivery with extension-side dedupe, 2 s nudge, 45 s honest timeout.
- Event-loop safety fixed: `/api/mcp` and `execute_tool` now run in worker threads, so
  long actions no longer freeze the UI or starve the socket (round-trip 45 s → 1.2 s).
