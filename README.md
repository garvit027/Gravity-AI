# Gravity AI

**Voice in → real understanding → real action → voice out.** A native macOS assistant and web app built for the Voice AI Hackathon. Inspired by the interaction model of [Sentient OS](https://github.com/Sentient-OS-Labs/sentient-os), rebuilt end to end with real accounts, real LLM tool calling, real macOS automation, and real voice.

There are no demo records, fabricated screenshots, or fake “sent” emails in this project. Every record you see was created by you, every action is logged, and every blocked action reports the exact macOS permission it needs.

For the exact code-level behavior behind every command — the pipeline, all 59 tools, phone pairing, lid-closed mode, status vocabulary and failure lookup — see **[docs/WHAT_HAPPENS_WHEN.md](docs/WHAT_HAPPENS_WHEN.md)**.

---

## What actually works

| Capability | Status | How it works |
|---|---|---|
| Voice in | ✅ Real | Native macOS Speech.framework bridge in the `.app`; Web Speech API in Safari/Chrome on the web. MediaRecorder + Whisper/Gemini fallback. |
| Voice out | ✅ Real | Native `NSSpeechSynthesizer` in the app, browser speech synthesis on the web, or server-side macOS `say` / ElevenLabs. |
| Accounts | ✅ Real | Email + password signup/signin. scrypt hashes. Hashed bearer sessions with expiry. Every row is scoped to `user_id`. |
| LLM reasoning | ✅ Real | Direct account connections for ChatGPT, Gemini via Google, and Claude via Vertex AI, plus local Ollama, with native tool-calling loops. Legacy API-key providers are not selectable; a stored key is never used for reasoning. |
| No-key mode | ✅ Honest | A clearly labelled **local rules engine** executes known commands but is not an LLM. The UI says so. |
| Expenses | ✅ Real | Log, categorise, total, export CSV. Voice or form. |
| Tasks & reminders | ✅ Real | Due dates, priorities, completion, calendar events. |
| Grievances | ✅ Real | Numbered tickets with department, priority and status. |
| Mail | ✅ Real | Sends and drafts through your connected Gmail account, through SMTP, or through the Gmail session already signed in to your browser (no OAuth needed). A browser send is only reported as sent when Gmail confirms it. |
| Google Workspace | ✅ Real | Gmail send/draft/search/read, Sheets create/append/read, Docs create/append/read, Drive search, Calendar list/create — all through your own OAuth client. |
| Browser Gmail / Docs / Sheets | ✅ Real | With no Google OAuth, Gravity opens the real web app in your signed-in browser, fills it with macOS Accessibility, and uses on-screen OCR to click Send and verify the result. |
| Conversational slot filling | ✅ Real | “Send an email” asks *who to?*, then *what should it say?*, then confirms before acting. Pending state is stored per user in SQLite, so it survives reloads and works with any provider. |
| Hands-free voice | ✅ Real | Continuous listening with an optional “Hey Gravity” wake word, automatic re-listening after each reply, and barge-in that stops Gravity mid-sentence when you speak. |
| Background reminders | ✅ Real | A daemon thread checks due tasks and calendar events every 20 seconds, posts real macOS notifications, and marks each item delivered exactly once — even with no browser tab open. |
| Persistent memory | ✅ Real | Durable facts and preferences in their own table, injected into every conversation. Say “remember that…” or manage them in the Memory page. Delete individual facts or clear all. |
| Screen OCR | ✅ Real | Apple Vision reads every visible line of text and returns screen coordinates, so Gravity can answer “what does this say?” or click a visible button by label. |
| Knowledge | ✅ Real | Markdown files per user, indexed and searchable, full JSON export. |
| Mouse / clicks / drag / scroll | ✅ Real | Compiled CoreGraphics helper, accessibility-gated. |
| Keyboard typing / shortcuts | ✅ Real | Unicode-aware text entry and key chords via macOS `CGEvent`. |
| Screenshots | ✅ Real | `/usr/sbin/screencapture`, screen-recording-gated. |
| Apps / URLs / clipboard / notifications | ✅ Real | AppleScript, `open`, `pbcopy`/`pbpaste`, Notification Center. |
| YouTube playback | ✅ Real | Resolves the best match and opens it with autoplay — say “play Arijit Singh songs on YouTube”. |
| Permission status | ✅ Live | The signed app pushes real TCC state to the UI; toggles update without a manual refresh. |
| Native app | ✅ Built | Swift/AppKit + WKWebView shell, bundled Python server, `.app`, `.dmg` and `.zip`. |
| Routines | ✅ Real | Saved multi-step automations with natural-language schedules. Scheduled routines wait for your approval unless you turn approval off; each step is a real Gravity tool and runs through the same path as a manual command. |
| Browser bridge | ✅ Real | A local Chrome extension drives Gmail, Docs, Sheets, Calendar, Drive and WhatsApp inside the profile you are already signed into — no Google OAuth. Attachments come from the local server as base64. |
| Integrations | ✅ Real | Slack, Discord, Telegram, Notion, GitHub, Jira, Linear, Spotify and Apple Music call their public APIs with your tokens. A missing token reports `needs_setup` with the exact keys to add; results are never faked. |
| Remote companion | ✅ Real | Pair a Telegram chat with a single-use code. Messages from linked chats run the same real tools as the Mac; every other chat is refused. Proactive messages can be pushed to your phone. |
| Phone app | ✅ Real | A phone pairs with a one-time code and gets its own revocable token — never the account password. Push-to-talk commands, live activity, approvals, screen peek and lid-closed controls run against the same Mac engine. |
| Lid-closed mode | ✅ Honest | `caffeinate` blocks idle sleep; a bounded `pmset -a disablesleep 1` window (one admin prompt) keeps the Mac reachable with the lid shut and reverts itself on timeout or below 20% battery. Gravity reports armed only when `pmset` confirms it. |
| Local MCP server | ✅ Real | The same tool set is exposed over a token-authenticated JSON-RPC endpoint (`/api/mcp`) for MCP clients, plus a local plugin directory. Bound to this Mac only. |
| Undo | ✅ Real | Reversible actions (tasks, expenses, notes, memories, drafts, local events) can be undone from the Automations page or by voice. Sent emails cannot be undone; Gravity says so instead of pretending. |
| Vault | ✅ Real | API keys and tokens are sealed at rest with AES-256-GCM via a local key file or `GRAVITY_DB_KEY`; legacy plaintext values still decrypt. |
| Screen OCR | ✅ Real | Apple Vision reads every visible line of text on every active display, with real global coordinates, so a click on a second monitor lands at real screen points. |
| Vision | 🔒 Needs account | With a connected ChatGPT account, “describe this screen” sends a screenshot to the vision model for layout, charts and images. Without an account it reports `needs_setup`; plain OCR still works. |
| Spoken confirmation | ✅ Real | Sending mail/messages, creating events, writing to Sheets/Docs, running routines and write-style integrations stop first and say exactly what will happen. “Confirm” executes once; “cancel” does nothing. Slot-filling flows that already asked still do not ask twice. |
| Natural-language routines | ✅ Real | “Every 6pm send good morning to mamma” becomes a reviewable routine with a real schedule and real steps. Nothing is saved until you say “create it”; recurring schedules are required so a plain “remind me on Friday” stays a one-off task. |
| Live progress + visible plan | ✅ Real | The Command page shows tool, bridge and screen-watch steps as they happen via SSE (`/api/progress/stream`), plus the multi-step plan for compound requests. Events are diagnostic only; the audit log stays the source of truth. |
| Calendar conflict check | ✅ Real | Before an event is created, Gravity checks precise start/end times from Google Calendar or the local event store and refuses a real overlap. “Book anyway” is a separate, explicit override. The browser extension's label-only calendar list is never guessed at. |
| Screen presence | ✅ Real | “What's the total of this invoice?” reads the actual screen with OCR and extracts the final amount; “translate this book into Hindi” and “translate as I read” use your connected model on newly visible text and report `needs_setup` when none is connected. Live watching also reads new text aloud or notifies on changes. |
| Screen-only live vision | 🔒 Needs ChatGPT | Like a live viewfinder, but it watches your **screen**, not a camera. It sends a real screenshot plus the OCR text it actually read to your connected ChatGPT account, speaks the answer, and publishes it to live progress. No connection means `needs_setup`, never a made-up description. |
| Background operation | ✅ Real | The native app launches as an `LSUIElement` agent with no Dock icon or visible window, keeps running after the window closes, and exposes a menu-bar item and global hotkey to come back. The hotkey must include a modifier (`cmd+shift+space` by default), so ordinary Space presses in other apps never start the microphone. Optional start-at-login uses `SMAppService` and tells you when macOS approval is needed. |
| On-device wake word | ✅ Real | Native `SFSpeechRecognizer` uses on-device recognition when macOS supports it and gates hands-free speech on “Hey/OK Gravity” before anything is sent. Without hands-free enabled, the mic is not held open. |
| Updates | ✅ Honest | Checks a feed you control and links to a download. Gravity never installs silently or claims it can; the build is signed locally and not notarized. |

### What needs your setup

- **An LLM account connection** (ChatGPT, or Gemini/Claude via a Google Cloud project) for open-ended reasoning. Ollama also works locally. Without one of these, Gravity falls back to the labelled local rules engine and tells you.
- **Optional: a Google OAuth client** (client ID + secret, not an API key) only if you want native Gmail/Drive/Calendar APIs, Gemini via Google, or Claude via Vertex AI. Gmail, Docs and Sheets work through the browser you are already signed into, with no Google OAuth setup.
- **A ChatGPT Plus or Pro account** for ChatGPT account sign-in. The plan-use scope must be granted on the consent screen.
- **SMTP credentials** if you want email without connecting Gmail. Without Gmail or SMTP, mail is sent through the Gmail tab already signed in to your browser; if that is unavailable, it stays a draft and says why.
- **macOS permissions** for desktop control. Nothing is silently granted.
- **A ChatGPT sign-in** for press-to-talk transcription. The Mac app records locally and uses your connected account; no API key and no Siri setup are needed. Apple Dictation remains an optional fallback.
- **ElevenLabs key** only for premium server speech. Optional.

---

## Quick start — native macOS app

The built app is already in:

```
build/Gravity AI.app
build/GravityAI.dmg
build/GravityAI.zip
static/GravityAI.dmg   ← served by /api/download/dmg
static/GravityAI.zip   ← served by /api/download/zip
```

Open the DMG, drag **Gravity AI** into Applications, and launch it. The app:

1. Starts its own bundled Python server on a free local port.
2. Opens a native window with the Gravity UI.
3. Requests microphone and speech-recognition access on first launch.
4. Uses macOS Speech.framework for voice input and `NSSpeechSynthesizer` for voice output.
5. Stores data in `~/Library/Application Support/Gravity AI/` and keeps `server.log` there.

The app is signed with a local self-signed identity (not notarized), which is what keeps macOS permission grants stable across rebuilds. If macOS quarantines a downloaded copy:

```bash
xattr -dr com.apple.quarantine "/Applications/Gravity AI.app"
open "/Applications/Gravity AI.app"
```

### Rebuild the app

```bash
./native/build_app.sh
```

It compiles the Swift shell and the C controller, generates the icon, creates a bundled virtualenv, signs the app with the stable local identity, and produces a DMG + ZIP in `build/` and `static/`. Set `PYTHON_BIN=/path/to/python3` if the default framework Python is not available. The signing identity is created once in `~/Library/Application Support/Gravity AI Signing/` and reused, so rebuilding no longer invalidates macOS permissions.

---

## macOS permissions

Open **Computer use** in Gravity, or **Gravity AI → Grant macOS Permissions…** in the app menu.

Every prompt is raised by the signed **Gravity AI.app** bundle itself (not by the Python server), which is why System Settings lists the switch as **Gravity AI** rather than `python3` or `Terminal`. The app measures TCC state directly and pushes it to the page every 1.5 seconds, so a switch you flip in System Settings appears in Gravity as soon as you come back.

The build uses a stable local signing identity (`Gravity AI Local Signing`) stored in `~/Library/Application Support/Gravity AI Signing/`. macOS ties each grant to that identity, not to the build's changing hash, so **permissions you grant stay granted across rebuilds**. If you previously granted an older ad-hoc build, that grant cannot carry over: grant once more after installing this build (remove any duplicate “GravityAI” rows from System Settings first), and it will stick from then on.

| Permission | Why Gravity needs it | Where to grant |
|---|---|---|
| Microphone | Hear voice commands | System Settings → Privacy & Security → Microphone |
| Speech Recognition | Turn voice into text (native app) | Privacy & Security → Speech Recognition |
| Accessibility | Move pointer, click, type in other apps | Privacy & Security → Accessibility |
| Screen Recording | Capture screenshots on request | Privacy & Security → Screen Recording |
| Full Disk Access | Read files you explicitly point it at | Privacy & Security → Full Disk Access |
| Automation | Ask System Events about the frontmost app | Privacy & Security → Automation |
| Notifications | Post real macOS notifications | Notifications → Gravity AI |

Notes that matter during a demo:

- **Accessibility** updates live; no restart needed.
- **Screen Recording** may show “Granted” only after macOS asks you to quit and reopen Gravity. That is macOS behaviour, not a Gravity bug.
- **Full Disk Access** has no prompt API. Click **Show in Finder**, then drag **Gravity AI.app** into the Full Disk Access list.
- **Microphone** and **Speech Recognition** are requested together the first time you tap the orb, or from the Grant button.
- The web version inherits the permissions of the process that started `server.py` (often Terminal), and the UI says so explicitly. For the clean “Gravity AI” entry and live status, use the native app.

---

## Connect an LLM

**Settings → Reasoning provider.** Gravity uses direct account connections. OAuth tokens go to the macOS Keychain, never to SQLite, and the UI no longer accepts an LLM API key.

| Provider | Default model | Credential |
|---|---|---|
| ChatGPT account | account-selected | ChatGPT Plus/Pro sign-in (no API key) |
| Gemini via Google account | `gemini-2.5-flash` | Google OAuth + Cloud project (no API key) |
| Claude via Google Cloud | `claude-sonnet-4-6` | Google OAuth + Cloud project (Vertex AI) |
| Ollama | `llama3.2` | none — runs at `127.0.0.1:11434` |
| Local rules engine | `local-rules` | none — deterministic, clearly not an LLM |

When an account connection is usable, Gravity selects it automatically and uses it instead of any provider saved earlier. A stored legacy API key (OpenAI, Anthropic, Gemini AI Studio, Groq, OpenRouter, OpenAI-compatible) is never used for reasoning: Gravity uses a connected account when one is available, otherwise it falls back to the labelled local engine. The old key is left in the Keychain rather than deleted silently, so voice transcription can still use it.

Gravity defines real tools for every action. The model decides which to call; the server executes them and feeds the actual result back. If a provider errors, Gravity falls back to the local engine and displays the error — it never pretends the LLM answered.

Test with **Test connection**. The chip in the header always shows whether you are on a real account, Ollama, or the local engine.

---

## Connect accounts directly (no API keys)

**Settings → Accounts & connections.** Gravity supports three real account connections:

| Connection | What it powers | Credential |
|---|---|---|
| Google Workspace | Gmail send/draft/search/read, Sheets, Docs, Drive search, Calendar | Your own Google OAuth client (Web application) |
| Google Cloud | Gemini via the Generative Language API, Claude via Vertex AI | The same Google OAuth client, plus a project ID |
| ChatGPT | ChatGPT Plus/Pro plan usage through the Responses API | Official “Sign in with ChatGPT” OAuth for local apps |

OAuth access and refresh tokens are written to the macOS Keychain (or the encrypted fallback) and are never returned to the browser or stored in SQLite. Pending sign-ins are held in memory, expire after 10 minutes and can only be used once. In the native app, the sign-in page opens in your system browser; Google and OpenAI both reject embedded webviews for this flow.

The Google OAuth **client ID and secret are configured on the installation, not typed into the page**. The native app creates this file on first launch:

```
~/Library/Application Support/Gravity AI/.env
```

Open it from the app menu (**Open OAuth Credentials (.env)…**) and fill in:

```dotenv
GRAVITY_GOOGLE_CLIENT_ID=…apps.googleusercontent.com
GRAVITY_GOOGLE_CLIENT_SECRET=…
GRAVITY_GOOGLE_CLOUD_PROJECT=your-project-id
```

Then quit and reopen Gravity AI. The Settings page shows whether the credentials are configured and only exposes the **Connect Google** button; it never displays the secret. Real process environment variables always win, and `GRAVITY_GOOGLE_CREDENTIALS` can point at a downloaded OAuth client JSON instead.

### Google Workspace + Gemini + Claude on Vertex

1. Open **Google Cloud Console** and create or select a project.
2. Enable the APIs you intend to use: **Gmail API**, **Google Sheets API**, **Google Docs API**, **Google Drive API**, **Google Calendar API**, **Generative Language API** and **Vertex AI API**. Attach billing for Vertex AI.
3. Configure the **OAuth consent screen**. For a personal client, add your Google account as a test user. Google will show an “unverified app” warning until the app is published; that is expected and honest.
4. Go to **APIs & Services → Credentials → Create credentials → OAuth client ID** and choose **Web application**.
5. Open **Settings → Accounts & connections** and copy the redirect URIs shown there. They look like:

   ```
   http://127.0.0.1:<port>/api/connections/callback/google_workspace
   http://127.0.0.1:<port>/api/connections/callback/google_cloud
   ```

   Add both to **Authorized redirect URIs** in Google Cloud Console. The native app picks a free port in `8765…8795`; if the port changes later, add the new URI.
6. Put the client ID, secret and project ID in the credentials file shown above, then quit and reopen Gravity AI.
7. Click **Connect Google** next to **Google Workspace** and finish the consent screen in your browser. When it returns, the row shows the connected Gmail address and a **Send test email** button. Connecting **Google Cloud (Gemini + Vertex)** is a separate one-click sign-in for reasoning models.
8. Choose a provider:
   - **Gemini via Google account** — uses Google Cloud OAuth, project ID and `x-goog-user-project`.
   - **Claude via Google Cloud** — calls Vertex AI `rawPredict`. Set the region (`global` by default) and use a current Claude model ID such as `claude-sonnet-4-6`.

A successful Google Cloud sign-in switches reasoning to **Gemini via Google account** automatically. Pick **Claude via Google Cloud** instead if you want Claude on Vertex. Gravity does not ask for a Google API key in this flow.

### ChatGPT account

1. Click **Connect** next to ChatGPT. You do not need to pick the provider first: a successful sign-in switches reasoning to your ChatGPT account automatically.
2. The first sign-in registers this Mac with OpenAI’s `dynamic_agent_client` flow and returns an issued client ID; later sign-ins reuse it and the same host ID.
3. The consent screen must grant `chatgpt.tokens.use.direct`. If it does not, Gravity reports that plan usage was not granted instead of pretending the connection works.
4. Inference uses the official Responses API with `store: false` and `stream: true`. Tool calls are sent as function tools on an `additional_tools` input item. The default model is read from the account’s live model list, because ChatGPT plan accounts expose a different catalogue from the public API. A stale saved model is re-resolved once automatically instead of falling back to the local engine.

### Anthropic limitation

Anthropic does not permit third-party apps to use a Claude.ai subscription through OAuth. Gravity therefore does **not** offer a Claude account sign-in button. Use **Claude via Google Cloud** (Vertex AI, billed by Google). This limitation is shown in the UI as well, and Gravity no longer accepts an Anthropic API key for reasoning.

### What the connected tools can do

The LLM receives real tool definitions for Gmail, Sheets, Docs, Drive and Calendar. Local rules also cover common commands such as “search my email for invoices”, “what’s on my calendar”, “search Drive for the deck”, “create a Google sheet called Q4 budget” and “create a Google doc called launch notes”. If a connection is missing, the tool returns a setup message; it never reports a fake success.

---

## Voice

- **Native app:** macOS Speech.framework with partial transcripts. Speak, pause, and the final transcript is sent automatically.
- **Web (Safari/Chrome):** Web Speech API, live interim transcript.
- **Fallback:** MediaRecorder uploads to `/api/voice/transcribe`, which uses your connected ChatGPT account (or Gemini where configured). Older stored API keys remain a silent fallback for existing installs.
- **Voice out:** set **Settings → Voice out** to *Browser / Mac system voice* or *Server voice*. Native uses `NSSpeechSynthesizer`; server uses `say` or ElevenLabs.
- **Hands-free:** toggle it on the Command center. Gravity keeps listening, restarts the mic after every reply, and can require the wake phrase “Hey Gravity”. Speaking while Gravity is talking stops the reply immediately (barge-in).
- `⌥ Space` starts listening anywhere. `⌘K` focuses the command box. `Esc` stops listening.

---

## Real actions beyond the browser

### Routines (Automations page)

A routine is a name plus an ordered list of steps. Each step names a real Gravity tool (`send_email`, `create_doc`, `log_expense`, `check_reminders`, …). You build one in **Automations** or describe it by voice (“every weekday at 8:30am, read my tasks and draft an email”).

- Schedules understand natural language: `every weekday at 8:30am`, `every 2 hours`, `every day`, or an ISO datetime.
- **Approval-first:** by default a scheduled routine creates a pending approval instead of firing unattended. Approve or reject in Automations or by voice.
- `dry_run` validates every step before anything executes; `run_now` executes manually.
- Every run is recorded with its real result, and reversible steps can be undone.

### Browser bridge (Browser bridge page)

When Google OAuth is not installed, Gmail, Docs, Sheets, Calendar, Drive and WhatsApp still work. Gravity installs a small Chrome extension (MV3) that keeps a WebSocket to the local server (`/api/bridge/ws`, with HTTP long-poll as fallback) and performs DOM actions inside your signed-in Chrome profile:

- Gmail: search, inbox, read, draft, send (confirmed), reply, CC/BCC, attachments.
- Docs / Sheets: create, append, read.
- Calendar: list, create.
- Drive: search.
- WhatsApp Web: send with DOM confirmation.

Commands are delivered at least once and executed at most once: the server re-sends an unacknowledged command every few seconds and the extension dedupes by id, so a suspended service worker can never cause a double send. A whole round-trip is about one second when the page is warm.

The extension only reports `sent=true` after Gmail confirms the send. When the extension is not connected, every action returns `bridge_unavailable` and Gravity explains how to install it — it never pretends. If Chrome is signed out of Google, it returns `needs_sign_in` instead of touching the page.

### Integrations (Integrations page)

Tokens live in the same encrypted vault as everything else and are never returned to the browser:

- Slack: post via webhook or bot token, list channels.
- Discord / Telegram: post via webhook or bot.
- Notion: create a page, search.
- GitHub: create/list issues, comment.
- Jira: create/search issues (basic auth with API token).
- Linear: create/list issues via GraphQL.
- Spotify: search, play/pause/next, currently playing (refreshes its own access token).
- Apple Music: play/pause/next/previous/now playing via AppleScript (macOS only, no token).
- WhatsApp: send through the signed-in browser bridge.

A service without the required keys returns `needs_setup` listing exactly what to add in Settings.

### Remote companion (Remote companion page)

Create a bot with Telegram’s @BotFather, paste the token into Settings, and generate a single-use pairing code. Send `/pair CODE` to your bot from any chat. Only that linked chat controls Gravity; all other chats are refused. You can then log expenses, set reminders, draft mail, ask about the screen, run routines, and receive proactive notifications on your phone.

### Phone app + lid-closed mode (Phone page)

Gravity is also a real mobile web app served by your Mac, so the phone talks to the same engine instead of a copy:

1. Start the server so your phone can reach it: `python3 server.py --host 0.0.0.0 --port 8765`.
2. Open **Phone** in Gravity, press **Show pairing code**, and open the shown address (`http://<your-lan-ip>:8765/m`) on Android.
3. Type the 6-character code once. The phone receives its own device token — never your account password.

The phone can push-to-talk commands, read the live activity feed (including honest failures), approve or deny pending actions, peek at the screen, and control lid-closed mode. From the Mac you can revoke any phone instantly or pause every phone at once; tokens are stored SHA-256 hashed, so a database copy cannot be replayed.

**Lid closed (“flap down”):** `caffeinate` alone still lets macOS sleep when the lid shuts. **Arm lid-closed** therefore runs a bounded `pmset -a disablesleep 1` window behind one macOS administrator prompt. A detached helper reverts it when the timer ends or the battery drops below 20%, so the Mac is never left permanently configured to ignore the lid. Gravity reports `lid_closed_ready` only when `pmset` actually says `SleepDisabled 1` and the window is still live.

**Honest limits:** Chrome only offers full home-screen installation over HTTPS (or localhost). On plain LAN HTTP the app still runs in a browser tab. Native APK packaging needs the Android SDK (`build_apk.sh` is the scaffold); outside your LAN, put both devices on a private mesh VPN such as Tailscale rather than exposing the port to the internet.

### Local MCP server

`/api/mcp` exposes every Gravity tool (plus local plugins dropped into the plugins folder) as a token-authenticated MCP JSON-RPC server bound to `127.0.0.1`. An MCP client on this Mac can call tools and read the recent activity resource. The per-user token lives in Settings → Browser bridge → Local MCP server.

### Encryption at rest (vault)

API keys, SMTP passwords, OAuth refresh tokens and memory content are sealed with AES-256-GCM using a local `vault.key` (mode 0600) or `GRAVITY_DB_KEY`. Legacy plaintext values still decrypt unchanged, so nothing is lost on upgrade.

---

## The benchmark command

> “Spent 250 rupees on lunch and remind me to submit the form on Friday.”

Gravity runs two real tools in one turn:

1. `log_expense` → **INR 250 · Lunch · Food**
2. `create_task` → **Submit the form · Friday 9:00 AM**

Expected spoken reply:

> Done. Logged INR 250 for Lunch under Food. Reminder set for Submit the form (Friday at 9:00 AM).

You can verify both records in **Expenses** and **Tasks**, and both tool calls in **Activity**.

---

## Architecture

```
server.py                 FastAPI app: auth, settings, records, voice, computer use
backend/
  db.py                   SQLite schema + every query scoped to user_id
  secrets_store.py        macOS Keychain storage with encrypted local fallback
  llm.py                  Provider resolution, connected-account precedence, tool loops + local engine
  tools.py                Real action implementations and tool schemas
  google_api.py           Gmail, Sheets, Docs, Drive and Calendar REST calls
  oauth_google.py         Google Workspace + Google Cloud OAuth
  oauth_openai.py         Sign in with ChatGPT OAuth + ID-token validation
  voice.py                macOS say, ElevenLabs, Whisper/Gemini transcription
  computer_control.py     Permission-aware wrapper around the native helper
  macos_controller.c      CoreGraphics pointer/keyboard/screenshot helper
  knowledge_store.py      Per-user Markdown notes, .ics calendar, exports
static/
  index.html              App shell and auth screen
  style.css               Gravity visual system
  views.js                Shared renderers, command center, computer use
  views-data.js           Expenses, tasks, grievances, mail, knowledge, activity
  views-settings.js       Settings + onboarding
  app.js                  Auth, routing, voice, session, boot
  actions.js              UI actions, forms, settings, onboarding flow
native/
  GravityAI.swift         AppKit + WKWebView shell, speech bridge, server supervisor
  Info.plist              Usage descriptions and bundle metadata
  build_app.sh            Reproducible .app / .dmg / .zip build
  make_icon.py            Icon generator
```

### Data model

`users`, `sessions`, `settings`, `expenses`, `tasks`, `tickets`, `emails`, `notes`, `events`, `audit_logs`. Each record table has a `user_id` foreign key and every read/write includes it. Notes also write Markdown files under the user's data directory; events write `.ics` files.

### Security notes

- Passwords: `hashlib.scrypt` with per-user salt.
- Sessions: random bearer tokens, stored as SHA-256 hashes with expiry; logout revokes.
- Login rate limiting per IP + email.
- API keys and SMTP passwords: macOS Keychain (`security`), encrypted local fallback.
- Keychain accounts are namespaced per installation (`install:<install_id>:user:<id>:<key>`), where the install ID comes from `.install_id` in the active data directory. The web build and the native app therefore cannot read each other's secrets even when both run on the same Mac. Old `user:<id>:<key>` entries migrate once and are claimed by the first installation that reads them.
- OAuth access/refresh tokens: same Keychain storage, never sent to the browser or written to SQLite. Pending OAuth states are in-memory, single-use and expire after 10 minutes.
- OAuth uses PKCE and a loopback callback on `127.0.0.1`; the native app opens the system browser instead of an embedded webview.
- Strict CSP, `nosniff`, `SAMEORIGIN`, no-referrer, microphone-only permissions policy.
- Serve only on `127.0.0.1` unless you deliberately pass `--host 0.0.0.0`.
- Audit log of every tool call, transcript, source and result.

---

## Verify it yourself

Two test suites run without touching your real account, your real data, or the network.

```bash
# Offline unit tests: OAuth flows, ID-token validation, Google API wrappers,
# provider selection (connected accounts beat legacy keys), transcription
# credentials, secret-store isolation and concurrency. No Keychain writes, no network.
python3 -m unittest discover -s tests

# End-to-end HTTP smoke test: starts a real server with a throwaway data
# directory and throwaway Keychain service, registers real accounts, runs the
# benchmark command through the local engine, checks per-user isolation, provider
# selection (legacy keys never become active), OAuth start/callback handling, and
# honest setup failures. No LLM network calls.
python3 tests/smoke_server.py
```

The smoke test prints one `PASS`/`FAIL` line per check and exits non-zero on failure. It removes its temporary data and namespaced Keychain entries when it finishes.

What these tests deliberately do **not** claim: they cannot complete a real Google or ChatGPT consent screen, and they do not call a paid LLM. Those require your own OAuth client or account and are exercised only when you connect them in the app. When a connection is missing, the tests assert that Gravity returns an honest setup error instead of a fake success.

---

## Three-minute demo script

1. **Sign up** with a fresh email. Point out the empty workspace: zero records, no seed data.
2. **Onboarding:** choose the local engine, Ollama, or an account provider. Account sign-in happens under **Settings → Accounts & connections** after setup; there is no API-key field.
3. **Say the benchmark:** “Spent 250 rupees on lunch and remind me to submit the form on Friday.” Show the two action cards, hear the spoken reply, open **Expenses** and **Tasks**.
4. **Show media control:** “Play Arijit Singh songs on YouTube.” Gravity resolves the top match, opens the watch page with autoplay, and says what it is playing.
5. **Show real desktop control:** “Open Notes and type: Gravity was here.”, ask Gravity to capture a screenshot or click a visible label, or use **Computer use** to copy to clipboard and send a notification.
6. **Show real mail honesty:** say “send an email.” Answer “who to?” with an address, then give the message, then say “send it.” Gravity opens the real Gmail tab already signed in to Chrome, sends it, and only says it was sent after Gmail confirms. Then ask “open it” instead and it leaves the draft for you to press Send.
7. **Show Docs and Sheets:** say “create a Google doc called demo notes” and “create a Google sheet called demo budget.” Both open the real web app in your signed-in browser and paste the content.
8. **Show desktop agency:** “what’s on my screen?” returns real OCR text; “click Send” clicks the visible label. Then “remember that I prefer morning meetings,” reload the page, and ask “what do you remember?” to prove durable memory.
9. **Show hands-free:** turn on Hands-free and the wake word, ask a question, and interrupt Gravity mid-answer by speaking. It stops instantly, listens, and answers the new request.
10. **Show reminders:** create a reminder due in one minute, close the browser tab, and wait — a real macOS notification fires from the background daemon.
11. **Show direct account connections:** point at the Google Workspace, Google Cloud and ChatGPT rows, then use a Gmail search or “what’s on my calendar” to show the connected account doing real work with no API key. A successful account sign-in switches reasoning automatically and the header chip updates.
12. **Show permissions:** open **Computer use**, point at the “macOS lists this app as **Gravity AI**” banner, click Grant on a missing permission, flip it in System Settings, and watch the status update live when you return.
13. **Open Activity:** every tool, transcript, source and result is there.
14. **Open the native app** from the DMG, repeat one voice command, and show the menu option that deep-links to macOS permission panes.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| “Permissions 0/4” | Open Computer use → Grant permission. Accessibility updates live; Screen Recording may need a relaunch. |
| Permission panel shows “your terminal” | You are running the web build. Install **Gravity AI.app** to get a **Gravity AI** entry in System Settings. |
| System Settings shows a switch on, Gravity shows off | The toggle is bound to an earlier signature (macOS logs `Failed to match existing code requirement`). Turn the switch off and on again, then relaunch. Or use **Fix stale grants** in the permission panel. Screen Recording always needs a relaunch after granting. |
| Full Disk Access never turns green | Click **Show in Finder** and drag Gravity AI.app into the Full Disk Access list, then relaunch. |
| YouTube opens but stays paused | Click the player once; some browsers block sound autoplay until you interact with the page. |
| Pointer does not move | Accessibility is not granted to Gravity AI (or Terminal for web). |
| Screenshot fails | Screen Recording is not granted, or the screen is locked. |
| Pressing Space in another app starts listening | Quit Gravity and reopen the rebuilt **Gravity AI.app**. Builds before Nov 26 registered Space without modifiers; current builds refuse modifier-less global hotkeys and use `cmd+shift+space`. |
| “Speech recognition unavailable” / “Siri is not available right now” | In the Mac app, click **Settings → macOS permissions → Enable voice input** (or **Gravity AI menu → Enable Voice Input…**). That one click turns on Siri & Dictation and asks for Microphone + Speech Recognition; no admin password or account is needed. Gravity retries once with network speech when local assets fail, and says so. |
| Siri stays unavailable, or you do not want to enable it | Open **Settings → Voice in** and choose **My connected account**, then sign in with ChatGPT in the same card. Tap the mic or press your shortcut; Gravity records locally and transcribes through your account. No API key and no Siri. |
| Want a different listening shortcut | **Settings → Voice in → Record shortcut**, press your keys, and Gravity saves it automatically (recording stops after 3 seconds). A modifier is mandatory so plain Space is never hijacked. |
| Voice input unavailable on web | Use Safari/Chrome, or sign in with ChatGPT under Settings → Connections. Older stored keys are still accepted silently. |
| Provider test fails | Sign in under Settings → Accounts & connections, check the Google Cloud project ID and model, or make sure Ollama is running locally. |
| Old API key provider still saved | Expected. Gravity ignores legacy keys for reasoning: connect an account, pick Ollama, or stay on the labelled local engine. |
| No Google rows in Accounts & connections | Expected when no Google OAuth client is installed. Gmail, Docs and Sheets use the browser you are already signed into; nothing needs configuring. |
| Google says `redirect_uri_mismatch` | Copy the exact redirect URI shown in Gravity for the current port into the OAuth client's Authorized redirect URIs. |
| Google says “unverified app” | Expected for a personal OAuth client. Click Advanced → continue, or publish the consent screen. |
| ChatGPT connection says plan use was not granted | Sign in again and allow ChatGPT plan usage on the consent screen. A chat-only grant cannot call the Responses API. |
| Claude account sign-in is missing | Intentional: Anthropic does not allow third-party Claude.ai subscription OAuth. Use Claude via Google Cloud (Vertex AI). |
| Gemini OAuth returns 403 | Set the Google Cloud project ID, enable the Generative Language API, and attach billing where required. |
| Mail says draft | Gmail is not connected and SMTP is missing or rejected the message. Read the error on the message. |
| Native app cannot find Python | Rebuild with `PYTHON_BIN=/path/to/python3 ./native/build_app.sh`. |
| Port already in use | The native app picks a free port automatically. For the web, pass `--port 8001`. |

---

## Hackathon brief mapping

- **Voice is mandatory** → native speech in, spoken replies out, live transcript and replay.
- **Real AI understanding** → genuine tool-calling LLM loops, not regex dressed up as AI; explicit local fallback.
- **Real action** → expenses, reminders, tickets, email, notes, calendar, pointer, keyboard, screenshots, apps.
- **Real data** → SQLite with per-user isolation, Keychain secrets, audit logs, exports.
- **Computer use** → CoreGraphics helper with permission checks and honest failures.
- **Deliverable** → web app + signed `.app` + `.dmg` + `.zip`, downloadable from the running web app.

## Project guides

- [Next feature roadmap](docs/ROADMAP_NEXT.md)
- [Complete project guide](output/pdf/Gravity_AI_Complete_Project_Guide.pdf)
- [Contribution report](output/pdf/Gravity_AI_Project_Contribution_Report.pdf)
- [macOS app, DMG distribution, signing and notarization guide](output/pdf/Gravity_AI_macOS_App_Complete_Guide_and_DMG_Distribution.pdf)

Built for the Voice AI Hackathon. Speak. Understand. Act.
