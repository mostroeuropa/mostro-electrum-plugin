import unittest
from copy import deepcopy
from time import time

from plugin.mostro.cancellation_recovery import cancellation_evidence


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.oid = "a9787457-0394-4080-9622-4f0ffd2dd8e2"
        self.key = "a" * 64
        self.node = "b" * 64
        self.data = {
            "node_pubkey": self.node,
            "truncated": False,
            "keys_not_read": "0",
            "messages": [
                {
                    "order_id": self.oid,
                    "trade_pubkey": self.key,
                    "event_id": "c" * 64,
                    "created_at_unix": str(int(time()) - 60),
                    "action": "canceled",
                }
            ],
        }

    def recover(self):
        return cancellation_evidence(self.data, self.oid, self.key, self.node)

    def test_valid_cancellation(self):
        self.assertEqual(self.recover()["action"], "canceled")

    def test_wrong_node(self):
        self.data["node_pubkey"] = "d" * 64
        self.assertIsNone(self.recover())

    def test_wrong_trade_key(self):
        self.data["messages"][0]["trade_pubkey"] = "d" * 64
        self.assertIsNone(self.recover())

    def test_wrong_order(self):
        self.data["messages"][0]["order_id"] = "other"
        self.assertIsNone(self.recover())

    def test_truncated(self):
        self.data["truncated"] = True
        self.assertIsNone(self.recover())

    def test_missing_keys(self):
        self.data["keys_not_read"] = "1"
        self.assertIsNone(self.recover())

    def test_future_event(self):
        self.data["messages"][0]["created_at_unix"] = str(int(time()) + 3600)
        self.assertIsNone(self.recover())

    def test_newer_action(self):
        msg = deepcopy(self.data["messages"][0])
        msg["action"] = "add-invoice"
        msg["event_id"] = "e" * 64
        msg["created_at_unix"] = str(int(time()))
        self.data["messages"].append(msg)
        self.assertIsNone(self.recover())

    def test_conflicting_actions(self):
        msg = deepcopy(self.data["messages"][0])
        msg["action"] = "add-invoice"
        msg["event_id"] = "e" * 64
        self.data["messages"].append(msg)
        self.assertIsNone(self.recover())

    def test_no_evidence(self):
        self.data["messages"] = []
        self.assertIsNone(self.recover())


class HistoricalViewTests(RecoveryTests):
    def projection(self, row, evidence):
        from plugin.mostro.cancellation_recovery import historical_view

        local = {
            "id": self.oid,
            "trade_pubkey": self.key,
        }
        return historical_view(row, local, evidence)

    def test_historical_cancellation(self):
        row = {
            "status": "waiting-payment",
            "verified": False,
        }
        result = self.projection(row, self.recover())
        self.assertEqual(result["status"], "canceled")
        self.assertFalse(result["verified"])
        self.assertTrue(result["historical_evidence"])
        self.assertEqual(row["status"], "waiting-payment")

    def test_verified_snapshot_preserved(self):
        row = {"status": "active", "verified": True}
        self.assertEqual(self.projection(row, self.recover()), row)

    def test_missing_evidence_preserved(self):
        row = {"status": "waiting-payment", "verified": False}
        self.assertEqual(self.projection(row, None), row)

    def test_different_attempt_preserved(self):
        row = {"status": "waiting-payment", "verified": False}
        evidence = self.recover()
        evidence["trade_pubkey"] = "f" * 64
        self.assertEqual(self.projection(row, evidence), row)

    def test_success_preserved(self):
        row = {"status": "success", "verified": False}
        self.assertEqual(self.projection(row, self.recover()), row)
