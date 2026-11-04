"""Offline tests for the real Google Workspace API wrappers."""

import base64
import json
import unittest
from email import message_from_bytes
from unittest import mock
from urllib.parse import parse_qs, urlparse

import httpx

from backend import google_api


class GoogleAPITests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            mock.patch.object(google_api.oauth_google, "access_token", return_value="token-123"),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def test_gmail_send_builds_rfc822(self):
        response = httpx.Response(200, json={"id": "msg-1", "threadId": "thread-1"})
        with mock.patch.object(google_api.httpx, "request", return_value=response) as request:
            result = google_api.gmail_send(1, "person@example.com", "Hello", "Body text")
        self.assertEqual(result, {"id": "msg-1", "thread_id": "thread-1"})
        args = request.call_args
        self.assertEqual(args.args[0], "POST")
        self.assertTrue(args.args[1].endswith("/messages/send"))
        raw = args.kwargs["json"]["raw"]
        message = message_from_bytes(base64.urlsafe_b64decode(raw))
        self.assertEqual(message["To"], "person@example.com")
        self.assertEqual(message["Subject"], "Hello")
        self.assertEqual(request.call_args.kwargs["headers"]["Authorization"], "Bearer token-123")

    def test_gmail_draft(self):
        response = httpx.Response(200, json={"id": "draft-1", "message": {"id": "msg-2"}})
        with mock.patch.object(google_api.httpx, "request", return_value=response):
            result = google_api.gmail_draft(1, "a@b.c", "Subject", "Body")
        self.assertEqual(result, {"draft_id": "draft-1", "message_id": "msg-2"})

    def test_gmail_search_parses_metadata(self):
        listing = httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t1"}]})
        message = httpx.Response(200, json={
            "id": "m1", "snippet": "snippet text",
            "payload": {"headers": [
                {"name": "Subject", "value": "Invoice"},
                {"name": "From", "value": "billing@example.com"},
                {"name": "Date", "value": "Mon, 3 Nov 2026"},
            ]},
        })
        with mock.patch.object(google_api.httpx, "request", side_effect=[listing, message]) as request:
            rows = google_api.gmail_search(1, "invoices", limit=3)
        self.assertEqual(rows[0]["subject"], "Invoice")
        self.assertEqual(rows[0]["from"], "billing@example.com")
        self.assertEqual(request.call_args_list[0].kwargs["params"], {"q": "invoices", "maxResults": 3})
        self.assertEqual(request.call_args_list[1].kwargs["params"][0], ("format", "metadata"))

    def test_gmail_read_decodes_nested_parts(self):
        body = base64.urlsafe_b64encode(b"Hello from the body").decode("ascii")
        response = httpx.Response(200, json={
            "id": "m1",
            "payload": {
                "headers": [{"name": "Subject", "value": "Hi"}],
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": body}},
                ],
            },
        })
        with mock.patch.object(google_api.httpx, "request", return_value=response):
            result = google_api.gmail_read(1, "m1")
        self.assertEqual(result["subject"], "Hi")
        self.assertEqual(result["body"], "Hello from the body")

    def test_google_error_is_surfaced(self):
        response = httpx.Response(403, json={"error": {"message": "Gmail API has not been used"}})
        with mock.patch.object(google_api.httpx, "request", return_value=response):
            with self.assertRaises(google_api.GoogleAPIError) as ctx:
                google_api.gmail_send(1, "a@b.c", "s", "b")
        self.assertIn("Gmail API has not been used", str(ctx.exception))
        self.assertIn("403", str(ctx.exception))

    def test_sheets_create(self):
        response = httpx.Response(200, json={
            "spreadsheetId": "sheet-1", "spreadsheetUrl": "https://docs.google.com/spreadsheets/d/sheet-1",
            "properties": {"title": "Budget"},
        })
        with mock.patch.object(google_api.httpx, "request", return_value=response) as request:
            result = google_api.sheets_create(1, "Budget")
        self.assertEqual(result["spreadsheet_id"], "sheet-1")
        body = request.call_args.kwargs["json"]
        self.assertEqual(body["properties"]["title"], "Budget")
        self.assertEqual(body["sheets"][0]["properties"]["title"], "Sheet1")

    def test_sheets_append_writes_header_then_rows(self):
        read_empty = httpx.Response(200, json={"values": []})
        header_write = httpx.Response(200, json={})
        append = httpx.Response(200, json={"updates": {"updatedRange": "Sheet1!A1:B2", "updatedRows": 2}})
        with mock.patch.object(google_api.httpx, "request",
                               side_effect=[read_empty, header_write, append]) as request:
            result = google_api.sheets_append(1, "sheet-1", {"name": "Milk", "cost": 42})
        self.assertEqual(result["rows"], 1)
        self.assertEqual(result["updated_rows"], 2)
        self.assertEqual(request.call_args_list[0].args[0], "GET")
        self.assertEqual(request.call_args_list[1].args[0], "PUT")
        self.assertEqual(request.call_args_list[1].kwargs["json"]["values"], [["name", "cost"]])
        self.assertEqual(request.call_args_list[2].args[0], "POST")
        self.assertEqual(request.call_args_list[2].kwargs["json"]["values"], [["Milk", 42]])

    def test_sheets_append_reorders_columns_to_existing_header(self):
        read_existing = httpx.Response(200, json={"values": [["cost", "name"]]})
        append = httpx.Response(200, json={"updates": {"updatedRows": 1}})
        with mock.patch.object(google_api.httpx, "request",
                               side_effect=[read_existing, append]) as request:
            google_api.sheets_append(1, "sheet-1", [{"name": "Milk", "cost": 42}])
        self.assertEqual(request.call_args_list[1].kwargs["json"]["values"], [[42, "Milk"]])

    def test_sheets_read(self):
        response = httpx.Response(200, json={"range": "A1:B2", "values": [["a", "b"]]})
        with mock.patch.object(google_api.httpx, "request", return_value=response):
            result = google_api.sheets_read(1, "sheet-1", "A1:B2")
        self.assertEqual(result["values"], [["a", "b"]])

    def test_docs_create_and_append(self):
        create = httpx.Response(200, json={"documentId": "doc-1", "title": "Notes"})
        document = httpx.Response(200, json={
            "documentId": "doc-1",
            "body": {"content": [{"endIndex": 10}]},
        })
        update = httpx.Response(200, json={})
        with mock.patch.object(google_api.httpx, "request", return_value=create):
            created = google_api.docs_create(1, "Notes")
        self.assertEqual(created["document_id"], "doc-1")
        self.assertEqual(created["url"], "https://docs.google.com/document/d/doc-1/edit")

        with mock.patch.object(google_api.httpx, "request",
                               side_effect=[document, update]) as request:
            appended = google_api.docs_append(1, "doc-1", "Hello")
        self.assertEqual(appended["inserted_characters"], 6)
        insert = request.call_args_list[1].kwargs["json"]["requests"][0]["insertText"]
        self.assertEqual(insert["location"]["index"], 9)
        self.assertEqual(insert["text"], "Hello\n")

    def test_docs_read_extracts_text(self):
        response = httpx.Response(200, json={
            "title": "Notes",
            "body": {"content": [
                {"paragraph": {"elements": [{"textRun": {"content": "Line one\n"}}]}},
                {"paragraph": {"elements": [{"textRun": {"content": "Line two\n"}}]}},
            ]},
        })
        with mock.patch.object(google_api.httpx, "request", return_value=response):
            result = google_api.docs_read(1, "doc-1")
        self.assertEqual(result["text"], "Line one\nLine two\n")

    def test_drive_search_escapes_query(self):
        response = httpx.Response(200, json={"files": [{
            "id": "f1", "name": "deck", "mimeType": "application/pdf",
            "webViewLink": "https://drive.google.com/file/d/f1", "modifiedTime": "2026-11-01T00:00:00Z",
        }]})
        with mock.patch.object(google_api.httpx, "request", return_value=response) as request:
            rows = google_api.drive_search(1, "O'Brien", limit=5)
        self.assertEqual(rows[0]["id"], "f1")
        q = request.call_args.kwargs["params"]["q"]
        self.assertIn("O\\'Brien", q)
        self.assertIn("trashed = false", q)
        self.assertEqual(request.call_args.kwargs["params"]["pageSize"], 5)

    def test_calendar_list_and_create(self):
        listing = httpx.Response(200, json={"items": [{
            "id": "e1", "summary": "Standup", "start": {"dateTime": "2026-11-04T09:00:00Z"},
            "end": {"dateTime": "2026-11-04T09:15:00Z"}, "htmlLink": "https://calendar.google.com/e1",
        }]})
        created = httpx.Response(200, json={
            "id": "e2", "summary": "Review", "htmlLink": "https://calendar.google.com/e2",
            "start": {"dateTime": "2026-11-04T10:00:00Z"}, "end": {"dateTime": "2026-11-04T10:30:00Z"},
        })
        with mock.patch.object(google_api.httpx, "request", return_value=listing) as request:
            rows = google_api.calendar_list(1, "2026-11-04T00:00:00Z", limit=4)
        self.assertEqual(rows[0]["title"], "Standup")
        self.assertEqual(request.call_args.kwargs["params"]["timeMin"], "2026-11-04T00:00:00Z")

        with mock.patch.object(google_api.httpx, "request", return_value=created) as request:
            event = google_api.calendar_create(1, "Review", "2026-11-04T10:00:00Z", "2026-11-04T10:30:00Z")
        self.assertEqual(event["id"], "e2")
        self.assertEqual(request.call_args.kwargs["json"]["summary"], "Review")


if __name__ == "__main__":
    unittest.main()
