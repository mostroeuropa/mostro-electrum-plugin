import unittest
from pathlib import Path

from plugin.mostro.vault import VaultSession


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.session = VaultSession()
        self.path = Path("/tmp/buyer.vault")
        self.salt = b"a" * 16
        self.key = object()

    def test_initially_locked(self):
        self.assertIsNone(self.session.get(self.path, self.salt))

    def test_reuse_key(self):
        self.session.remember(self.path, self.salt, self.key)
        self.assertIs(self.session.get(self.path, self.salt), self.key)

    def test_other_wallet_denied(self):
        self.session.remember(self.path, self.salt, self.key)
        self.assertIsNone(self.session.get(Path("/tmp/seller.vault"), self.salt))

    def test_other_salt_denied(self):
        self.session.remember(self.path, self.salt, self.key)
        self.assertIsNone(self.session.get(self.path, b"b" * 16))

    def test_manual_lock(self):
        self.session.remember(self.path, self.salt, self.key)
        self.session.clear()
        self.assertIsNone(self.session.get(self.path, self.salt))

    def test_closed_session_cannot_reopen(self):
        self.session.remember(self.path, self.salt, self.key)
        self.session.close()
        self.session.remember(self.path, self.salt, self.key)
        self.assertIsNone(self.session.get(self.path, self.salt))

    def test_independent_sessions(self):
        other = VaultSession()
        self.session.remember(self.path, self.salt, self.key)
        self.assertIsNone(other.get(self.path, self.salt))


if __name__ == "__main__":
    unittest.main()
