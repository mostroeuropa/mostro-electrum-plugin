import unittest

from plugin.mostro.guidance import guidance


class GuidanceTests(unittest.TestCase):
    def row(self, status, role, **extra):
        return dict(status=status, role=role, verified=True, **extra)

    def test_pending(self):
        self.assertEqual(
            guidance(self.row("pending", "seller")),
            ("waiting_counterparty", "peer", None),
        )

    def test_buyer_invoice(self):
        self.assertEqual(
            guidance(self.row("waiting-buyer-invoice", "buyer")),
            ("generate_invoice", "you", "order.add-invoice"),
        )

    def test_escrow(self):
        self.assertEqual(
            guidance(self.row("waiting-payment", "seller", step="pay_hold_invoice")),
            ("pay_escrow", "you", "Pay Escrow"),
        )

    def test_escrow_without_request(self):
        self.assertIsNone(guidance(self.row("waiting-payment", "seller"))[2])

    def test_buyer_fiat(self):
        self.assertEqual(
            guidance(self.row("active", "buyer"))[2],
            "order.fiat-sent",
        )

    def test_seller_waits(self):
        self.assertEqual(
            guidance(self.row("active", "seller")),
            ("waiting_fiat", "buyer", None),
        )

    def test_release(self):
        self.assertEqual(
            guidance(self.row("fiat-sent", "seller"))[2],
            "order.release",
        )

    def test_buyer_waits_release(self):
        self.assertIsNone(guidance(self.row("fiat-sent", "buyer"))[2])

    def test_stale(self):
        self.assertEqual(
            guidance(self.row("fiat-sent", "seller"), False),
            ("unverified", "node", None),
        )

    def test_terminal(self):
        for status in ("success", "expired", "canceled"):
            self.assertIsNone(guidance(self.row(status, "seller"))[2])

    def test_unknown(self):
        self.assertIsNone(guidance(self.row("unexpected", "seller"))[2])
