"""Tests for the .env loader used by the Finder-launched app."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.env_file import load_env_files, parse_env_file


class EnvFileTests(unittest.TestCase):
    def test_parses_quotes_comments_and_export(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / ".env"
            path.write_text(
                "# comment\n"
                "export GRAVITY_GOOGLE_CLIENT_ID=abc.apps.googleusercontent.com\n"
                'GRAVITY_GOOGLE_CLIENT_SECRET="secret value"\n'
                "GRAVITY_GOOGLE_CLOUD_PROJECT=project  # inline\n"
                "IGNORED LINE\n",
                encoding="utf-8",
            )
            values = parse_env_file(str(path))
        self.assertEqual(values["GRAVITY_GOOGLE_CLIENT_ID"], "abc.apps.googleusercontent.com")
        self.assertEqual(values["GRAVITY_GOOGLE_CLIENT_SECRET"], "secret value")
        self.assertEqual(values["GRAVITY_GOOGLE_CLOUD_PROJECT"], "project")
        self.assertNotIn("IGNORED LINE", values)

    def test_later_file_wins_and_process_env_is_protected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "root.env"
            data = Path(temp) / "data.env"
            root.write_text("A=root\nB=root\n", encoding="utf-8")
            data.write_text("A=data\nC=data\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"B": "process"}, clear=False):
                os.environ.pop("A", None)
                os.environ.pop("C", None)
                load_env_files([str(root), str(data)], protected=set(os.environ))
                self.assertEqual(os.environ["A"], "data")
                self.assertEqual(os.environ["B"], "process")
                self.assertEqual(os.environ["C"], "data")
                os.environ.pop("A", None)
                os.environ.pop("C", None)

    def test_missing_file_is_silent(self):
        self.assertEqual(parse_env_file("/does/not/exist/.env"), {})


if __name__ == "__main__":
    unittest.main()
