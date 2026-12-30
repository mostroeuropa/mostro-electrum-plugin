"""Synthetic wallet cycles across lost responses and replacement trade keys."""

import json
import tempfile
import unittest
from pathlib import Path
from threading import Event
from time import time
from uuid import uuid4

from plugin.mostro.backend import WatchFrames
from plugin.mostro.client import actions, refresh_private
from plugin.mostro.config import DEV_KEY, Problem
from plugin.mostro.message_selection import select_message


class Simulation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.vault"
        self.path.with_name("mostro-testnet4.json").write_text("{}")
        self.orders = [
            dict(
                id=str(uuid4()),
                side="sell",
                trade_pubkey=f"{i + 1:064x}",
                status="waiting-buyer-invoice",
            )
            for i in range(10)
        ]
        self.state = dict(history=[])
        self.calls = []
        self.evidence = {}

    def read(self, action):
        self.calls.append(action.name)
        if action.name == "order.info":
            raise Problem("order.info: backend returned warnings (orders_not_returned)")
        self.assertEqual(action.name, "message.list")
        self.assertEqual(action.arguments()[-1], "10080")
        return dict(
            node_pubkey=DEV_KEY,
            truncated=False,
            keys_not_read="0",
            messages=self.evidence.get(action.order, []),
        )

    def test_round_robin_and_replacement(self):
        order = self.orders[-1]
        oid = order["id"]
        cancel = dict(
            order_id=oid,
            trade_pubkey=order["trade_pubkey"],
            event_id="e" * 64,
            created_at_unix=str(int(time()) - 5 * 86400),
            action="canceled",
        )
        self.evidence[oid] = [cancel, cancel]
        for turn in range(10):
            self.calls.clear()
            snapshot = refresh_private(
                self.state,
                self.path,
                self.orders,
                self.read,
                dict(selected=self.orders[0]["id"], turn=turn),
            )
            self.assertLessEqual(self.calls.count("order.info"), 3)
            self.assertEqual(self.calls.count("message.list"), 1)
            self.assertTrue(all(not actions(row) for row in snapshot["view"].values()))
            self.state = json.loads(json.dumps(self.state))
        self.assertTrue(snapshot["view"][oid]["historical_evidence"])
        self.assertEqual(
            snapshot["view"][self.orders[0]["id"]]["status"], "waiting-buyer-invoice"
        )
        self.state["conversations"][oid] = dict(peer="a" * 64, messages={}, unread=[])
        order["trade_pubkey"] = "d" * 64
        snapshot = refresh_private(
            self.state, self.path, [order], self.read, dict(selected=oid)
        )
        self.assertNotIn(oid, snapshot["threads"])
        self.assertNotIn("historical_evidence", snapshot["view"][oid])
        self.assertEqual(self.state["past_attempts"][0]["thread"]["peer"], "a" * 64)
        self.assertFalse(actions(snapshot["view"][oid]))

    def test_unlock_defers_then_recovers_history(self):
        refresh_private(
            self.state, self.path, self.orders, self.read, dict(initial=True)
        )
        self.assertIn("order.info", self.calls)
        self.assertNotIn("message.list", self.calls)
        self.calls.clear()
        refresh_private(self.state, self.path, self.orders, self.read, dict(turn=1))
        self.assertEqual(self.calls.count("message.list"), 1)

    def test_timeout_does_not_fan_out(self):
        def slow(action):
            self.calls.append(action.name)
            raise Problem("Backend timeout")

        snapshot = refresh_private(self.state, self.path, self.orders, slow, {})
        self.assertEqual(self.calls, ["order.info"])
        self.assertEqual(len(snapshot["view"]), 10)

    def test_conflicting_order_keys(self):
        with self.assertRaises(Problem):
            refresh_private(
                self.state,
                self.path,
                self.orders + [dict(self.orders[0], trade_pubkey="c" * 64)],
                self.read,
                {},
            )
        self.assertFalse(self.calls)

    def test_stale_invoice(self):
        old = dict(order_id="order", created_at_unix="10", next_step="pay_hold_invoice")
        later = dict(old, created_at_unix="11", next_step=None)
        self.assertEqual(select_message([later, old], "order"), later)
        with self.assertRaises(Problem):
            select_message([later, dict(old, created_at_unix="11")], "order")

    def test_pipe_framing(self):
        signal = Event()
        frames = WatchFrames(signal)
        frames.feed(b"ping\ncha")
        self.assertFalse(signal.is_set())
        frames.feed(b"nged\nping\n")
        self.assertTrue(signal.is_set())
        for data in (b"pay\n", b"12345678"):
            with self.assertRaises(Problem):
                WatchFrames(Event()).feed(data)

    def test_buyer_seller_projections(self):
        for role, side in (("buyer", "sell"), ("seller", "buy")):
            order = dict(self.orders[0], side=side)
            oid = order["id"]
            peer = "f" * 64
            other = "seller" if role == "buyer" else "buyer"
            keys = {
                role + "_trade_pubkey": order["trade_pubkey"],
                other + "_trade_pubkey": peer,
            }
            state = {"history": []}
            remote = dict(id=oid, side=side, sats_amount="10000", **keys)

            def daemon(action, remote=remote, oid=oid, order=order, peer=peer):
                if action.name == "order.info":
                    return dict(
                        node_pubkey=DEV_KEY, not_returned=[], orders=[dict(remote)]
                    )
                if action.name == "message.list":
                    return dict(
                        node_pubkey=DEV_KEY,
                        keys_not_read="0",
                        truncated=False,
                        messages=[
                            dict(
                                order_id=oid,
                                trade_pubkey=order["trade_pubkey"],
                                next_step="pay_hold_invoice"
                                if remote["status"] == "waiting-payment"
                                else "pay_bond_invoice",
                            )
                        ],
                    )
                self.assertEqual(action.name, "order.chat")
                return dict(
                    order_id=oid,
                    counterparty_pubkey=peer,
                    sent=None,
                    messages=[],
                    truncated=False,
                )

            for status in (
                "pending",
                "waiting-maker-bond",
                "waiting-buyer-invoice",
                "waiting-payment",
                "active",
                "fiat-sent",
                "success",
            ):
                remote["status"] = status
                result = refresh_private(
                    state, self.path, [order], daemon, dict(selected=oid)
                )
                row = result["view"][oid]
                self.assertTrue(row["verified"])
                self.assertEqual(row["role"], role)
                allowed = actions(row)
                self.assertEqual(
                    "order.release" in allowed,
                    role == "seller" and status == "fiat-sent",
                )
                self.assertEqual(
                    "Pay Escrow" in allowed,
                    role == "seller" and status == "waiting-payment",
                )
                self.assertEqual(
                    "order.fiat-sent" in allowed, role == "buyer" and status == "active"
                )
                state = json.loads(json.dumps(state))
