import json
import unittest
from unittest.mock import patch

from pipeline import passwords


class Store:
    def __init__(self):
        self.items = {}

    def get_password(self, name, account):
        return self.items.get((name, account))

    def set_password(self, name, account, value):
        self.items[name, account] = value

    def delete_password(self, name, account):
        del self.items[name, account]


class Passwords(unittest.TestCase):
    def test_reuse_and_scoped_cleanup(self):
        state = {"instance": "first"}
        other = {"instance": "second"}
        snapshots = []
        store = Store()
        with patch("pipeline.passwords.backend", return_value=store):
            values = passwords.prepare(state, lambda: snapshots.append(json.dumps(state)))
            self.assertEqual(values, passwords.prepare(state, lambda: None))
            second = passwords.prepare(other, lambda: None)
            self.assertEqual(len(set(values + second)), 4)
            for value in values:
                self.assertNotIn(value, str(snapshots))
                self.assertRegex(value, r"^[a-zA-Z0-9_#!]{28}$")
            passwords.remove(state)
            passwords.remove(state)
            self.assertEqual(len(store.items), 2)
            self.assertEqual(second, passwords.prepare(other, lambda: None))
            with self.assertRaises(ValueError):
                passwords.prepare(state, lambda: None)

    def test_untracked_account_is_preserved(self):
        state = {"instance": "demo"}
        store = Store()
        store.set_password(passwords.service(state), "AIDP_DEMO", "existing")
        with patch("pipeline.passwords.backend", return_value=store):
            with self.assertRaises(ValueError):
                passwords.prepare(state, lambda: None)
            passwords.remove(state)
            self.assertEqual(len(store.items), 1)

    def test_no_insecure_fallback(self):
        with patch("keyring.get_keyring", return_value=Store()):
            with self.assertRaises(RuntimeError):
                passwords.backend()
