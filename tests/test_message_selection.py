import unittest

from plugin.mostro.config import Problem
from plugin.mostro.message_selection import select_message


class MessageSelectionTests(unittest.TestCase):
    def setUp(self):
        self.payment = {
            "order_id": "trade1",
            "created_at": "2026-12-28T10:48:50Z",
            "action": "pay-invoice",
            "next_step": "pay_hold_invoice",
            "payload": {
                "kind": "payment_request",
                "invoice": "test-invoice",
                "order": {"id": "trade1"},
            },
        }
        self.peer = dict(
            self.payment,
            payload={"kind": "peer"},
        )

    def test_payment_then_peer(self):
        self.assertEqual(
            select_message([self.payment, self.peer], "trade1"),
            self.payment,
        )

    def test_peer_then_payment(self):
        self.assertEqual(
            select_message([self.peer, self.payment], "trade1"),
            self.payment,
        )

    def test_no_old_invoice(self):
        later = dict(
            self.peer,
            created_at="2026-12-28T10:49:00Z",
        )
        self.assertEqual(
            select_message([self.payment, later], "trade1"),
            later,
        )

    def test_conflicting_invoices(self):
        conflict = dict(
            self.payment,
            payload=dict(
                self.payment["payload"],
                invoice="different-invoice",
            ),
        )
        with self.assertRaises(Problem):
            select_message([self.payment, conflict, self.peer], "trade1")

    def test_other_order(self):
        self.assertEqual(select_message([self.payment], "trade2"), {})

    def test_later_status(self):
        later = dict(
            self.peer,
            action="hold-invoice-payment-accepted",
            next_step=None,
        )
        self.assertEqual(
            select_message([self.payment, later], "trade1"),
            later,
        )


if __name__ == "__main__":
    unittest.main()
