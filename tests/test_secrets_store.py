"""Tests for installation-scoped secret storage (no real Keychain)."""

import os
import tempfile
import unittest
from unittest import mock

from backend import secrets_store


class SecretStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = {}
        self.patches = [
            mock.patch.object(secrets_store, "DATA_DIR", self.tmp.name),
            mock.patch.object(secrets_store, "INSTALL_ID_PATH", os.path.join(self.tmp.name, ".install_id")),
            mock.patch.object(secrets_store, "FALLBACK_PATH", os.path.join(self.tmp.name, "secrets.enc")),
            mock.patch.object(secrets_store, "KEY_PATH", os.path.join(self.tmp.name, ".secret.key")),
            mock.patch.object(secrets_store, "_INSTALL_ID", ""),
            mock.patch.object(secrets_store, "_keychain_available", return_value=True),
            mock.patch.object(secrets_store, "_keychain_set_account",
                              side_effect=lambda account, value: self.store.__setitem__(account, value) or True),
            mock.patch.object(secrets_store, "_keychain_get_account",
                              side_effect=lambda account: self.store.get(account)),
            mock.patch.object(secrets_store, "_keychain_delete_account",
                              side_effect=lambda account: self.store.pop(account, None)),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def test_install_id_is_stable_and_namespaced(self):
        install_id = secrets_store._install_id()
        self.assertEqual(len(install_id), 16)
        self.assertEqual(secrets_store._install_id(), install_id)
        account = secrets_store._account(7, "openai_api_key")
        self.assertEqual(account, f"install:{install_id}:user:7:openai_api_key")
        self.assertEqual(secrets_store._legacy_account(7, "openai_api_key"), "user:7:openai_api_key")

    def test_set_get_delete_roundtrip(self):
        secrets_store.set_secret(1, "gemini_api_key", "key-123")
        self.assertEqual(secrets_store.get_secret(1, "gemini_api_key"), "key-123")
        secrets_store.delete_secret(1, "gemini_api_key")
        self.assertEqual(secrets_store.get_secret(1, "gemini_api_key"), "")

    def test_other_installation_cannot_read_secret(self):
        secrets_store.set_secret(1, "gemini_api_key", "key-123")
        # Simulate a second install by rotating the installation id.
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        with mock.patch.object(secrets_store, "DATA_DIR", other.name), \
                mock.patch.object(secrets_store, "INSTALL_ID_PATH", os.path.join(other.name, ".install_id")), \
                mock.patch.object(secrets_store, "_INSTALL_ID", ""):
            self.assertEqual(secrets_store.get_secret(1, "gemini_api_key"), "")

    def test_legacy_key_is_migrated_and_claimed(self):
        self.store["user:1:gemini_api_key"] = "legacy-key"
        self.assertEqual(secrets_store.get_secret(1, "gemini_api_key"), "legacy-key")
        new_account = secrets_store._account(1, "gemini_api_key")
        self.assertEqual(self.store.get(new_account), "legacy-key")
        self.assertNotIn("user:1:gemini_api_key", self.store)

    def test_missing_secret_is_empty(self):
        self.assertEqual(secrets_store.get_secret(9, "openai_api_key"), "")

    def test_truncated_key_file_is_repaired(self):
        with open(secrets_store.KEY_PATH, "wb") as fh:
            fh.write(b"short")
        with mock.patch.object(secrets_store, "_keychain_available", return_value=False):
            secrets_store.set_secret(1, "gemini_api_key", "key-123")
            self.assertEqual(secrets_store.get_secret(1, "gemini_api_key"), "key-123")
        with open(secrets_store.KEY_PATH, "rb") as fh:
            self.assertEqual(len(fh.read()), 32)

    def test_concurrent_first_use_creates_one_valid_key(self):
        import threading
        results = []
        errors = []

        def worker():
            try:
                results.append(secrets_store._key_bytes())
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len({key for key in results}), 1)
        self.assertEqual(len(results[0]), 32)


if __name__ == "__main__":
    unittest.main()
