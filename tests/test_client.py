import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from plugin.mostro.backend import ChatUncertain, NotPublished, cli_failure
from plugin.mostro.client import (
    actions,
    chat_lines,
    merge_chat,
    project,
    reconcile,
    refresh_private,
)
from plugin.mostro.config import DEV_KEY, Problem
from plugin.mostro.protocol import Action

OID = str(uuid4())
BUYER = "aa" * 32
SELLER = "bb" * 32


def event(i, origin="counterparty", text="test"):
    return dict(
        message_id=f"{i:064x}",
        created_at_unix=str(1700000000 + i),
        text=text,
        **{"from": origin},
    )


def chat(messages, sent=None, oid=OID):
    return dict(
        order_id=oid,
        counterparty_pubkey=SELLER,
        messages=messages,
        sent=sent,
        truncated=False,
    )


def personal(status="active", key=BUYER):
    local = dict(id=OID, status="pending", side="sell", trade_pubkey=key)
    remote = dict(
        id=OID,
        side="sell",
        status=status,
        sats_amount="13281",
        buyer_trade_pubkey=BUYER,
        seller_trade_pubkey=SELLER,
        fiat_amount="10",
        fiat_currency="EUR",
        payment_method="Cash",
    )
    return local, remote


class Client(unittest.TestCase):
    def test_chat_sender_dedup_and_plain_text(self):
        threads = {}
        payload = "<img src='https://invalid'>\u202e"
        merge_chat(
            threads,
            OID,
            SELLER,
            chat([event(2, text=payload), event(1)], event(3, "me")),
        )
        merge_chat(threads, OID, SELLER, chat([event(3, "me"), event(1)]))
        thread = threads[OID]
        self.assertEqual(len(thread["unread"]), 2)
        lines = list(chat_lines(thread))
        self.assertEqual([x[1] for x in lines], ["counterparty", "counterparty", "me"])
        self.assertNotIn("\u202e", lines[1][-1])
        with self.assertRaises(Problem):
            merge_chat(threads, OID, SELLER, chat([event(1, text="changed")]))
        self.assertEqual(list(chat_lines(thread)), lines)

    def test_chat_isolation(self):
        other = str(uuid4())
        for oid, peer in [(other, SELLER), (OID, BUYER)]:
            with self.assertRaises(Problem):
                merge_chat({}, oid, peer, chat([event(1)]))
        threads = {}
        for oid in (OID, other):
            merge_chat(threads, oid, SELLER, chat([event(1, text=oid)], oid=oid))
        self.assertEqual(list(chat_lines(threads[other]))[0][-1], other)
        with self.assertRaises(Problem):
            merge_chat(threads, OID, BUYER, dict(chat([]), counterparty_pubkey=BUYER))

    def test_chat_failures(self):
        action = Action("order.chat", OID, value="private")
        self.assertEqual(action.arguments()[-2:], ("--message-stdin", "--yes"))
        self.assertNotIn("--yes", Action("order.chat", OID).arguments())
        for publication, expected in [
            ("not_attempted", NotPublished),
            ("unknown", ChatUncertain),
        ]:
            data = (
                chat([], event(1, "me", "private"))
                if publication == "unknown"
                else None
            )
            out = dict(
                command=action.name,
                status="uncertain" if data else "error",
                data=data,
                meta=dict(publication=publication),
                schema_version="1",
                error=dict(code="request_rejected", message="private"),
            )
            with self.assertRaises(expected) as ctx:
                cli_failure(action, json.dumps(out), 1, b"private")
            self.assertNotIn("private", str(ctx.exception))

    def test_sell_workflow_and_roles(self):
        for status, who, label in [
            ("waiting-buyer-invoice", BUYER, "order.add-invoice"),
            ("active", BUYER, "order.fiat-sent"),
            ("fiat-sent", SELLER, "order.release"),
            ("success", SELLER, "order.rate"),
            ("pending", SELLER, "order.cancel"),
            ("active", SELLER, "dispute.open"),
        ]:
            local, remote = personal(status, who)
            row = project(local, remote, {}, Decimal("0.01"))
            self.assertEqual(row["fee"], 66)
            self.assertEqual(row["role"], "buyer" if who == BUYER else "seller")
            self.assertIn(label, actions(row))
            self.assertEqual(actions(dict(row, verified=False)), [])
        self.assertNotIn(
            "order.release", actions(project(*personal("fiat-sent"), {}, Decimal(0)))
        )
        with self.assertRaises(Problem):
            project(*personal("active", "cc" * 32), {}, Decimal(0))
        with self.assertRaises(Problem):
            project(*personal(), {"status": "success"}, Decimal(0))

    def test_bond_and_payment(self):
        row = project(*personal("waiting-payment", SELLER), {}, Decimal(0))
        self.assertNotIn("Pay Escrow", actions(row))
        self.assertIn("Pay Escrow", actions(dict(row, step="pay_hold_invoice")))
        self.assertIn(
            "Pay Bond",
            actions(dict(row, status="waiting-maker-bond", step="pay_bond_invoice")),
        )
        self.assertNotIn("order.rate", actions(dict(row, status="success", rated=True)))

    def test_reconciliation(self):
        rows = [
            dict(id=OID, role="Buyer", state=s)
            for s in ("Awaiting payout", "Uncertain", "Rejected")
        ]
        rows.append(dict(id=OID, role="Escrow", state="IN_FLIGHT"))
        self.assertTrue(reconcile(rows, {OID: dict(verified=True, status="canceled")}))
        self.assertEqual(
            [r["state"] for r in rows],
            ["Order cancelled / expired", "Uncertain", "Rejected", "IN_FLIGHT"],
        )

    def test_explicit_intents(self):
        a, b = [
            Action(
                "order.new",
                side="sell",
                amount=10,
                currency="EUR",
                method="Cash",
                intent=str(uuid4()),
            )
            for _ in range(2)
        ]
        self.assertEqual(a.arguments(), b.arguments())
        self.assertNotEqual(a.token(), b.token())
        self.assertEqual(a.token(), a.token())
        with self.assertRaises(Problem):
            Action("order.release", OID, intent=str(uuid4())).token()

    def test_poll_and_restart(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "wallet.vault"
            (p.parent / "mostro-testnet4.json").write_text("{}")
            local, remote = personal()

            def read(cmd):
                if cmd.name == "order.info":
                    return dict(node_pubkey=DEV_KEY, orders=[remote], not_returned=[])
                self.assertEqual(cmd.name, "order.chat")
                self.assertFalse(cmd.writes)
                return chat([event(1), event(2, "me")])

            state = dict(
                history=[], chat_pending={OID: dict(id=event(2)["message_id"])}
            )
            result = refresh_private(state, p, [local], read, dict(selected=OID))
            self.assertFalse(result["blocked"])
            self.assertEqual(len(result["threads"][OID]["unread"]), 1)
            state = json.loads(json.dumps(state))
            remote["status"] = "success"
            result = refresh_private(
                state,
                p,
                [local],
                read,
                dict(selected=OID, seen=[event(1)["message_id"]]),
            )
            self.assertEqual(result["view"][OID]["status"], "success")
            self.assertEqual(result["threads"][OID]["unread"], [])

    def test_batch_warning_isolates_failed_order(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "wallet.vault"
            (p.parent / "mostro-testnet4.json").write_text("{}")
            local, remote = personal()
            other = str(uuid4())
            bad = dict(local, id=other)
            calls = []

            def read(cmd):
                if cmd.name == "order.info":
                    calls.append(cmd.order)
                    if cmd.extra or cmd.order == other:
                        raise Problem("order.info: backend returned warnings")
                    return dict(
                        node_pubkey=DEV_KEY,
                        orders=[remote],
                        not_returned=[],
                    )
                if cmd.name == "message.list":
                    self.assertEqual(cmd.order, other)
                    self.assertEqual(cmd.arguments()[-1], "10080")
                    return dict(
                        node_pubkey=DEV_KEY,
                        truncated=False,
                        keys_not_read="0",
                        messages=[],
                    )
                self.assertEqual(cmd.name, "order.chat")
                return chat([event(1)])

            result = refresh_private(
                dict(history=[]),
                p,
                [local, bad],
                read,
                dict(selected=OID),
            )
            self.assertTrue(result["view"][OID]["verified"])
            self.assertFalse(result["view"][other]["verified"])
            self.assertEqual(actions(result["view"][other]), [])
            self.assertIn("order.fiat-sent", actions(result["view"][OID]))
            self.assertEqual(len(calls), 3)
            self.assertEqual(len(result["errors"]), 1)
            self.assertEqual(len(result["threads"][OID]["unread"]), 1)


class GuidedCycles(unittest.TestCase):
    def test_both_sides_and_participants(self):
        from plugin.mostro.guidance import guidance

        for side in ("buy", "sell"):
            for key in (BUYER, SELLER):
                previous = {}
                for status, buyer, seller in (
                    ("pending", None, None),
                    ("waiting-buyer-invoice", "order.add-invoice", None),
                    ("waiting-payment", None, "Pay Escrow"),
                    ("active", "order.fiat-sent", None),
                    ("fiat-sent", None, "order.release"),
                    ("settled-hold-invoice", None, None),
                    ("success", None, None),
                ):
                    local, remote = personal(status, key)
                    local["side"] = remote["side"] = side
                    row = project(local, remote, previous, Decimal("0.01"))
                    if status == "waiting-payment":
                        row["step"] = "pay_hold_invoice"
                    self.assertEqual(
                        guidance(row)[2], buyer if key == BUYER else seller
                    )
                    self.assertIsNone(guidance(row, False)[2])
                    previous = row

    def test_relisted_range_and_targeted_chat_recovery(self):
        local, remote = personal("pending")
        row = project(
            local,
            dict(remote, fiat_amount_min="5", fiat_amount_max="35"),
            {},
            Decimal("0.01"),
        )
        self.assertEqual(row["fiat_amount"], "0")
        local, remote = personal()
        other = dict(local, id=str(uuid4()))
        row = project(local, remote, {}, Decimal("0.01"))
        state = dict(history=[], snapshots={OID: dict(row, attempt_key=BUYER)})
        msg = event(42)
        scope = (OID, BUYER, SELLER, msg["message_id"])

        def read(cmd):
            self.assertEqual((cmd.name, cmd.order, cmd.extra), ("order.info", OID, ()))
            return dict(node_pubkey=DEV_KEY, orders=[remote], not_returned=[])

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "wallet.vault"
            (path.parent / "mostro-testnet4.json").write_text("{}")
            opts = dict(
                target_only=OID, selected=OID, attempt=BUYER, live_chat=[(scope, msg)]
            )
            result = refresh_private(state, path, [local, other], read, opts)
            self.assertEqual(result["saved_chat"], [scope])
            self.assertIn(
                scope[-1],
                json.loads(json.dumps(state))["conversations"][OID]["messages"],
            )
            with self.assertRaises(Problem):
                refresh_private(
                    state, path, [local, other], read, dict(opts, attempt=SELLER)
                )
