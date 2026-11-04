# Gravity AI

**Voice in → real understanding → real action → voice out.** A native macOS assistant and web app built for the Voice AI Hackathon. Inspired by the interaction model of [Sentient OS](https://github.com/Sentient-OS-Labs/sentient-os), rebuilt end to end with real accounts, real LLM tool calling, real macOS automation, and real voice.

There are no demo records, fabricated screenshots, or fake “sent” emails in this project. Every record you see was created by you, every action is logged, and every blocked action reports the exact macOS permission it needs.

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
| Mail | ✅ Real | Sends and drafts through your connected Gmail account, or through SMTP if you have not connected Google. If neither works it stays a draft and says why. |
| Google Workspace | ✅ Real | Gmail send/draft/search/read, Sheets create/append/read, Docs create/append/read, Drive search, Calendar list/create — all through your own OAuth client. |
| Knowledge | ✅ Real | Markdown files per user, indexed and searchable, full JSON export. |
| Mouse / clicks / drag / scroll | ✅ Real | Compiled CoreGraphics helper, accessibility-gated. |
| Keyboard typing / shortcuts | ✅ Real | Unicode-aware text entry and key chords via macOS `CGEvent`. |
| Screenshots | ✅ Real | `/usr/sbin/screencapture`, screen-recording-gated. |
| Apps / URLs / clipboard / notifications | ✅ Real | AppleScript, `open`, `pbcopy`/`pbpaste`, Notification Center. |
| YouTube playback | ✅ Real | Resolves the best match and opens it with autoplay — say “play Arijit Singh songs on YouTube”. |
| Permission status | ✅ Live | The signed app pushes real TCC state to the UI; toggles update without a manual refresh. |
| Native app | ✅ Built | Swift/AppKit + WKWebView shell, bundled Python server, `.app`, `.dmg` and `.zip`. |

### What needs your setup

- **An LLM account connection** (ChatGPT, Gemini via Google, or Claude via Vertex AI) for open-ended reasoning. Ollama also works locally. Without one of these, Gravity falls back to the labelled local rules engine and tells you.
- **A Google OAuth client** (client ID + secret, not an API key) for Gmail, Sheets, Docs, Drive, Calendar, Gemini via Google and Claude via Vertex AI. Create it in your own Google Cloud project and put it in `~/Library/Application Support/Gravity AI/.env`.
- **A ChatGPT Plus or Pro account** for ChatGPT account sign-in. The plan-use scope must be granted on the consent screen.
- **SMTP credentials** if you want email without connecting Gmail. Without Gmail or SMTP, mail is honestly saved as a draft.
- **macOS permissions** for desktop control. Nothing is silently granted.
- **A speech provider credential** — a Gemini via Google account connection, or an existing OpenAI/Gemini key — only if you use the web version in a browser without Web Speech support. The native app uses on-device macOS speech.
- **ElevenLabs key** only for premium server speech. Optional.

---

## Quick start — web

```bash
cd vocal-labs-hacathon
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 server.py --port 8000
```

Open <http://127.0.0.1:8000>. Create an account, complete the three-step onboarding, then tap the orb or press `⌥ Space`.

Data lives in `./data/gravity.db` by default (plus `data/notes/` and `data/tts/`). Override with:

```bash
GRAVITY_DATA_DIR="$HOME/Library/Application Support/Gravity AI" python3 server.py
```

Or use:

```bash
./start.sh
```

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
- **Fallback:** MediaRecorder uploads to `/api/voice/transcribe`, which uses a Gemini account connection, or an existing OpenAI/Whisper or Gemini key.
- **Voice out:** set **Settings → Voice out** to *Browser / Mac system voice* or *Server voice*. Native uses `NSSpeechSynthesizer`; server uses `say` or ElevenLabs.
- `⌥ Space` starts listening anywhere. `⌘K` focuses the command box. `Esc` stops listening.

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
5. **Show real desktop control:** “Open Notes and type: Gravity was here.” or use **Computer use** to move the pointer, capture a screenshot, copy to clipboard, send a notification.
6. **Show real mail honesty:** connect Gmail in **Settings → Accounts & connections** and send a real email, or draft one without SMTP/Gmail — it stays a draft and says why.
7. **Show direct account connections:** point at the Google Workspace, Google Cloud and ChatGPT rows, then use a Gmail search or “what’s on my calendar” to show the connected account doing real work with no API key. A successful account sign-in switches reasoning automatically and the header chip updates.
8. **Show permissions:** open **Computer use**, point at the “macOS lists this app as **Gravity AI**” banner, click Grant on a missing permission, flip it in System Settings, and watch the status update live when you return.
9. **Open Activity:** every tool, transcript, source and result is there.
10. **Open the native app** from the DMG, repeat one voice command, and show the menu option that deep-links to macOS permission panes.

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
| “Speech recognition unavailable” | Grant Speech Recognition + Microphone; check Siri & Dictation is enabled. |
| Voice input unavailable on web | Use Safari/Chrome, or connect Google for Gemini transcription. An existing OpenAI/Gemini key also works. |
| Provider test fails | Sign in under Settings → Accounts & connections, check the Google Cloud project ID and model, or make sure Ollama is running locally. |
| Old API key provider still saved | Expected. Gravity ignores legacy keys for reasoning: connect an account, pick Ollama, or stay on the labelled local engine. |
| “Google client needed” | Add `GRAVITY_GOOGLE_CLIENT_ID` and `GRAVITY_GOOGLE_CLIENT_SECRET` to `~/Library/Application Support/Gravity AI/.env`, then reopen Gravity AI. Use **Open OAuth Credentials (.env)…** in the app menu. |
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

- [Complete project guide](output/pdf/Gravity_AI_Complete_Project_Guide.pdf)
- [Contribution report](output/pdf/Gravity_AI_Project_Contribution_Report.pdf)
- [macOS app, DMG distribution, signing and notarization guide](output/pdf/Gravity_AI_macOS_App_Complete_Guide_and_DMG_Distribution.pdf)

Built for the Voice AI Hackathon. Speak. Understand. Act.
