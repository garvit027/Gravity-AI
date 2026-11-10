# Gravity AI Bridge (Chrome extension)

This extension lets Gravity drive **Gmail, Google Docs, Google Sheets, Google
Calendar, Google Drive and WhatsApp Web** inside the Chrome profile you are
already signed into. It does not ask for Google OAuth and it does not read your
Google password.

## Install

1. Start Gravity AI.
2. Open **Settings → Browser bridge** and copy the bridge token.
3. Open `chrome://extensions`, turn on **Developer mode**, choose
   **Load unpacked**, and select this `extension/` folder.
4. Open the extension's **Settings**, paste `http://127.0.0.1:8765` and the
   token, then press **Save and test**.
5. Keep Chrome running. The extension long-polls the local Gravity server and
   reports a green status in its popup.

## What it can do

| Action | Page-level behaviour |
| --- | --- |
| `gmail.list`, `gmail.search` | Reads the real thread list, including sender, subject, snippet and unread state. |
| `gmail.read` | Opens a thread and returns its messages, senders and attachment names. |
| `gmail.send`, `gmail.draft` | Fills To/Cc/Bcc/subject/body, attaches local files, and only reports `sent: true` when Gmail shows its sent state. |
| `gmail.reply` | Opens the real reply editor and can send with the same confirmation rule. |
| `docs.create`, `docs.append`, `docs.read` | Creates a document, inserts text and reads it back. |
| `sheets.create`, `sheets.append`, `sheets.read` | Creates a spreadsheet and pastes TSV rows. Reading is best-effort because Sheets renders cells on a canvas. |
| `calendar.list`, `calendar.create` | Reads visible events and saves a real Calendar event through the event editor. |
| `drive.search` | Reads matching files from Drive search. |
| `whatsapp.send` | Opens WhatsApp Web, finds the chat and confirms the outgoing message appears. |

## Honesty rules

- A Gmail send is `sent: true` only after Gmail's own sent banner or compose
  close is observed.
- A Calendar event is `created: true` only after Calendar closes the editor or
  says the event was saved.
- If the extension is not installed, the Gravity server reports
  `bridge_unavailable` and falls back to its accessibility path where one
  exists. It never pretends the extension ran.

## Permissions

`tabs`, `scripting`, `storage` and `alarms`, plus host permissions for the
Google apps, WhatsApp Web and the local Gravity server. No remote code runs.
