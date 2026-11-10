# Gravity AI

**Speak. Understand. Act.**

Gravity AI is a voice-first assistant for macOS and the web. It turns spoken requests into real actions such as recording an expense, setting a reminder, opening a support ticket, saving a note, or controlling the desktop, then reports the result aloud.

> **Image slot — hero / app overview**  
> Add a screenshot of the main Gravity AI screen here.

## Hackathon fit

The project fits the **Voice to action** track, with a voice expense and task tracker as its clearest demo scenario. The implementation covers the brief's central loop:

| Brief requirement | Project evidence |
|---|---|
| Voice input is required | The web UI uses browser speech recognition where available and has an audio-upload transcription fallback. The native macOS app uses Speech.framework. |
| AI understands the request | Connected ChatGPT, Gemini, and Claude-on-Vertex accounts use tool-calling flows. Ollama is supported. Without an LLM connection, the app clearly labels its deterministic local rules engine. |
| The app performs a real action | The benchmark request writes an expense record and creates a task. Other actions include tickets, emails/drafts, notes, calendar events, and macOS controls. |
| Voice output is encouraged | Replies can use browser speech synthesis, native macOS speech, or server-side macOS `say` / optional ElevenLabs. |
| Demo is honest | Missing integrations and permissions return setup messages; the app does not present a blocked email or unavailable account action as successful. |
| Short live demo | The README includes a three-minute demo flow. |

> **Image slot — voice interaction**  
> Add a screenshot showing the command, transcript, or action result.

## Benchmark example

Say:

> “Spent 250 rupees on lunch and remind me to submit the form on Friday.”

Gravity AI handles the request by recording an INR 250 lunch expense and creating a “Submit the form” task due Friday. The resulting records can be reviewed in **Expenses**, **Tasks**, and **Activity**. The activity view records the tool calls and their results.

> **Image slot — benchmark results**  
> Add screenshots of the expense, reminder, and activity entry. Use records created during your own demo.

## What the project includes

- A responsive web interface and a native macOS shell built with Swift/AppKit and WKWebView.
- Speech input and spoken replies through browser and macOS speech capabilities, with configured provider fallbacks.
- Account-based storage for expenses, tasks, tickets, email drafts, notes, events, settings, and activity.
- Real tool execution for local records and supported connected services, including Google Workspace.
- Browser-driven Gmail, Google Docs and Google Sheets: with no Google OAuth, Gravity uses the Chrome session you are already signed into, fills the real web app with Accessibility, and verifies sends with on-screen OCR.
- Conversational slot filling for incomplete requests: it asks who the email is for, what it should say, and confirms before sending. Pending state is stored per user in SQLite.
- Hands-free voice with an optional “Hey Gravity” wake word, automatic re-listening, and barge-in that stops spoken replies when you start talking.
- A background reminder daemon that posts real macOS notifications for due tasks and events, even when no browser tab is open.
- Durable per-user memory (`Memory` page and voice commands) injected into every conversation, plus screen OCR that can read the page and click visible labels.
- macOS computer-use features such as pointer/keyboard control, screenshots, app and URL opening, clipboard, and notifications, gated by the relevant macOS permissions.
- A packaged macOS app, DMG, and ZIP are present in the project build output.

### Expansion roadmap (all 13 items implemented)

- **Routines:** saved multi-step automations with natural-language schedules, approval-first scheduling, dry-run, run history and undo.
- **Browser bridge:** a Chrome MV3 extension drives Gmail, Docs, Sheets, Calendar, Drive and WhatsApp inside your signed-in profile — no Google OAuth.
- **Integrations:** Slack, Discord, Telegram, Notion, GitHub, Jira, Linear, Spotify and Apple Music call real APIs with tokens stored in the encrypted vault; missing keys report `needs_setup`.
- **Remote companion:** pair a Telegram chat with a single-use code; only linked chats control Gravity, and proactive messages reach your phone.
- **Local MCP server:** token-authenticated JSON-RPC tool access on `127.0.0.1` plus a local plugin directory.
- **Vault:** AES-256-GCM encryption at rest for keys, tokens and memory.
- **Multi-display OCR:** Apple Vision on every active display with real global click coordinates.
- **Vision:** connected ChatGPT accounts can describe screen layout, charts and images.
- **Updates:** honest feed-based update checks with download links; no silent install.
- **Undo:** reversible actions can be undone; sent emails are honestly not reversible.

> **Image slot — desktop action**  
> Add a screenshot of a real desktop action or the computer-use permission panel.

## Architecture at a glance

- **Frontend:** HTML, CSS, and JavaScript in `static/` handle sign-in, voice controls, navigation, and results.
- **Application server:** `server.py` exposes the local FastAPI API for authentication, voice, settings, records, and computer-use operations.
- **Reasoning and actions:** `backend/llm.py` resolves the reasoning provider and manages tool calls; `backend/tools.py` performs the actions and records their outcomes. `backend/conversation.py` handles multi-turn slot filling; `backend/reminders.py` runs the background reminder daemon; `backend/ocr.py` and `backend/browser_actions.py` read the screen and drive the signed-in browser.
- **Expansion:** `backend/routines.py` (schedules + approvals), `backend/integrations.py` (Slack, Discord, Telegram, Notion, GitHub, Jira, Linear, Spotify, Apple Music, WhatsApp), `backend/workspace_browser.py` (extension-backed Gmail/Docs/Sheets/Calendar/Drive), `backend/vision.py` (multi-display OCR + ChatGPT vision), `backend/mcp.py` (local MCP server), `backend/companion.py` (Telegram companion), `backend/updates.py`, `backend/vault.py` (AES-256-GCM at rest), `backend/undo.py` and `backend/memory.py` (auto extraction).
- **Storage:** `backend/db.py` stores user-scoped data in SQLite. `backend/secrets_store.py` stores credentials in macOS Keychain, with an encrypted local fallback.
- **Extension:** `extension/` is a Chrome MV3 extension whose background worker long-polls the local Gravity server and performs DOM actions in the signed-in Chrome profile.
- **Native app:** `native/GravityAI.swift` hosts the web UI and provides the macOS speech and permission bridge, menu-bar mode, global hotkey and wake-word support. `backend/macos_controller.c` provides native desktop control.

## Running the project

### Web version

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 server.py --port 8000
```

Open `http://127.0.0.1:8000`, create an account, and use the voice command control. A connected LLM account is needed for open-ended reasoning; the local rules engine is available as a clearly identified fallback.

### Native macOS version

Open `build/GravityAI.dmg`, install **Gravity AI**, and launch it. macOS may ask for microphone, speech recognition, accessibility, or screen-recording access depending on the features used. Gmail, Google Docs and Google Sheets work through the browser you are already signed into, with no Google OAuth client. A Google OAuth client is optional and only needed for native Google API access or Gemini/Claude via Google Cloud. These integrations are optional for demonstrating the local benchmark flow.

> **Image slot — setup / onboarding**  
> Add an image of the installed app or onboarding screen.

## Suggested three-minute presentation

1. Introduce Gravity AI as a voice-to-action assistant and identify the voice expense/task tracker track.
2. Speak the benchmark example once.
3. Show the expense and reminder created from that single request.
4. Show the spoken response and the corresponding activity entries.
5. Say “send an email” and answer the follow-up questions to show slot filling, then let Gravity send it through the signed-in Gmail tab.
6. Show durable memory: “remember that I prefer morning meetings,” reload, then “what do you remember?”
7. Turn on hands-free, ask a question, and interrupt the reply to show barge-in.
8. Show one optional capability such as screen OCR, a Gmail draft, a Google Doc, or desktop control.

Use a fresh demo account so the audience can see the records being created. If you use a connected provider or macOS-controlled feature, configure its account and permissions before the presentation.

## Scope and limitations to disclose

- LLM reasoning needs a connected supported account or a local Ollama instance. The local rules engine is deterministic command handling, not an LLM.
- Google services require the installer's OAuth configuration and user consent for API-backed search/read. Email can send through Gmail OAuth, SMTP, or the Gmail tab already signed in to the browser. A browser send is only reported as sent when Gmail confirms it; multi-monitor OCR coordinates are only correct on the main display.
- Background reminders use real macOS notifications and require Notification permission.
- Hands-free wake-word recognition depends on the browser's or macOS speech service's accuracy; the native app uses on-device Speech.framework.
- macOS computer control requires user-granted permissions. Web mode runs under the permissions of the process that launched the server.
- The packaged app is locally signed and is not notarized, so macOS may show an installation warning on another machine.
- A source review can confirm that voice and action paths are implemented, but the live microphone, spoken playback, external account connections, and permissions should be exercised on the demo Mac before presenting.

## Submission readiness

**Implementation coverage: meets the stated technical requirements.** The source includes voice input, AI/tool understanding, real actions, and voice output paths. The benchmark scenario is implemented, and a demo script is already present in the README.

**Live-demo checks still needed:** test the microphone and audible reply on the presentation device; confirm at least one complete command creates the expected records; grant any permissions needed for optional desktop actions; and confirm external accounts in advance if you plan to show them. The source cannot establish whether the project was started during the event or completed solo; those are participant/event rules to confirm separately.

This assessment is based on source and documentation inspection. The automated tests were not run as part of this review.
