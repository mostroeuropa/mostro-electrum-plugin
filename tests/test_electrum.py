import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.build import build


@unittest.skipUnless(os.getenv("TEST_ELECTRUM"), "Requires Electrum + Qt")
class Integration(unittest.TestCase):
    def test_zip_lifecycle(self):
        from electrum import constants
        from electrum.gui.qt.plugins_dialog import (
            PluginDialog,
            PluginsDialog,
            QFileDialog,
        )
        from electrum.plugin import Plugins
        from electrum.simple_config import SimpleConfig
        from electrum.version import ELECTRUM_VERSION
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication, QTabWidget, QWidget

        self.assertEqual(ELECTRUM_VERSION, os.environ["TEST_ELECTRUM"])
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        constants.BitcoinTestnet4.set_as_network()
        from electrum.util import create_and_start_event_loop

        loop, stop, thread = create_and_start_event_loop()
        self.addCleanup(thread.join, 5)
        self.addCleanup(loop.call_soon_threadsafe, stop.set_result, None)
        with tempfile.TemporaryDirectory() as d:
            config = SimpleConfig({"electrum_path": d, "testnet4": True})
            plugins = Plugins(config, "qt")
            self.addCleanup(plugins.join, 5)
            self.addCleanup(plugins.stop)
            archive = build(Path(d))
            manager = PluginsDialog(config, plugins)

            def authorize(dialog):
                dialog.do_authorize()
                return dialog.result()

            salt = os.urandom(32)
            private = plugins.derive_privkey(os.urandom(16).hex(), salt)
            with patch.object(
                plugins,
                "get_pubkey_bytes",
                return_value=(private.get_public_key_bytes(), salt),
            ):
                with (
                    patch.object(
                        QFileDialog, "getOpenFileName", return_value=(str(archive), "")
                    ),
                    patch.object(manager, "get_plugins_privkey", return_value=private),
                    patch.object(manager, "show_error", side_effect=AssertionError),
                    patch.object(
                        PluginDialog, "show_error", side_effect=AssertionError
                    ),
                    patch.object(PluginDialog, "exec", authorize),
                ):
                    manager.add_plugin_dialog()
                plugin = plugins.get("mostro")
                installed = Path(plugins.zip_plugin_path("mostro"))
                self.assertEqual(archive.read_bytes(), installed.read_bytes())
                # 4.8.1 applies version bounds on discovery, after the first Add.
                plugins.external_plugin_metadata.pop("mostro")
                plugins.find_zip_plugins(str(installed.parent), external=True)
                self.assertTrue(plugins.is_authorized("mostro"))
                self.assertTrue(plugin.is_enabled())
                self.assertTrue(plugin.requires_settings())
                seen = []

                from threading import Event

                from plugin.mostro.config import DEV_KEY, DEV_RELAY
                from plugin.mostro.model import parse_orders

                package = plugin.__module__.rsplit(".", 1)[0]
                backend = sys.modules[package + ".backend"]
                settings = sys.modules[package + ".config"]
                cfg = settings.Settings("embedded", DEV_KEY, DEV_RELAY, 0)
                checksum = (
                    settings.resource_bytes("bin/linux-x86_64/mostro-cli.sha256")
                    .decode()
                    .split()[0]
                )
                policy = Path(d) / "mostro-testnet4.json"
                pin = dict(
                    network="testnet4",
                    pubkey=DEV_KEY,
                    relays=DEV_RELAY,
                    sha256=checksum,
                )
                policy.write_text(json.dumps(pin))
                with cfg.authorize(d) as fd:
                    self.assertEqual(
                        backend.run(cfg, backend.VERSION, d, Event(), fd).strip(),
                        "mostro-cli 0.17.1",
                    )
                policy.write_text(json.dumps(dict(pin, sha256="0" * 64)))
                with self.assertRaises(settings.Problem), cfg.authorize(d):
                    self.fail("Accepted altered pin")
                policy.unlink()
                config.set_key(
                    "plugins.mostro.testnet4",
                    dict(binary="embedded", key=DEV_KEY, relays=DEV_RELAY, interval=0),
                )

                raw = (Path(__file__).parent / "fixtures/orders.json").read_text()
                rows = parse_orders(raw, json.loads(raw)["data"]["node_pubkey"], 1)

                def inspect():
                    dialog = plugin.dialog
                    if dialog.poll.isActive():
                        QTimer.singleShot(30, inspect)
                        return
                    seen.append(dialog.tree.topLevelItemCount())
                    dialog.side.setCurrentIndex(1)
                    seen.append(dialog.tree.topLevelItemCount())
                    seen.append(dialog.auto.isActive())
                    dialog.reject()

                def start():
                    dialog = plugin.dialog
                    seen.append([f.text() for f in dialog.inputs[1:]])
                    dialog.inputs[0].setText("/opt/dev/mostro-cli")
                    dialog.interval.setValue(30)
                    dialog.button.click()
                    QTimer.singleShot(30, inspect)

                with patch.object(
                    sys.modules[plugin.__module__], "refresh", return_value=rows
                ) as read:
                    QTimer.singleShot(0, start)
                    plugin.settings_dialog(None)
                    read.assert_called_once()
                    self.assertEqual(read.call_args.args[2], "testnet4")
                    self.assertTrue(read.call_args.args[3].is_set())
                self.assertEqual(seen, [[DEV_KEY, DEV_RELAY], 2, 1, True])
                restored = SimpleConfig({"electrum_path": d, "testnet4": True})
                self.assertTrue(restored.is_plugin_enabled("mostro"))
                self.assertEqual(
                    restored.get("plugins.mostro.testnet4")["interval"], 30
                )
                windows = [QWidget(), QWidget()]
                from electrum.plugin import run_hook

                for w in windows:
                    w.config = config
                    w.tabs = QTabWidget(w)
                    w.wallet = object()
                    for _ in range(2):
                        run_hook("load_wallet", w.wallet, w)
                    self.assertEqual(w.tabs.count(), 1)
                first, second = [plugin.books[w] for w in windows]
                self.assertIsNot(first.results, second.results)
                module = sys.modules[first.panel.__class__.__module__]
                panel = first.panel
                panel.locked = False
                panel.choice.setCurrentText("order.add-invoice")
                panel.show(module.BadPassword("Wrong passphrase"))
                self.assertFalse(panel.locked)
                self.assertEqual(panel.choice.currentText(), "order.add-invoice")
                self.assertIn("Retry", panel.notice.text())
                # Exercise the actual ZIP widgets with a synthetic authenticated view.
                from time import monotonic
                from uuid import uuid4

                desk = panel.desk
                oid = str(uuid4())
                panel.session.remember(Path(d) / "wallet", b"salt", object())
                panel.session_until = monotonic() + 900
                row = dict(
                    id=oid,
                    side="sell",
                    role="buyer",
                    verified=True,
                    status="active",
                    seller_trade_pubkey="ab" * 32,
                )
                thread = dict(
                    unread=["a"],
                    messages={
                        "a": dict(
                            sender="counterparty", text="<b>literal</b>", time=100
                        )
                    },
                )
                snapshot = dict(
                    view={oid: row}, threads={oid: thread}, blocked=[], errors=[]
                )
                desk.populate(snapshot, [])
                self.assertEqual(desk.selected, oid)
                self.assertIn("<b>literal</b>", desk.messages.item(0).text())
                self.assertFalse(desk.buttons["order.fiat-sent"].isHidden())
                self.assertTrue(desk.buttons["order.release"].isHidden())
                self.assertEqual(desk.tables[0].topLevelItem(0).text(8), "1")
                snapshot["view"] = {
                    oid: dict(row, verified=False, attempt_key="ab" * 32)
                }
                desk.populate(snapshot, [])
                self.assertEqual(desk.groups.currentIndex(), 2)
                deadline = desk.until
                desk.archive.click()
                self.assertEqual(desk.tables[4].topLevelItemCount(), 1)
                self.assertEqual(desk.until, deadline)
                self.assertFalse(desk.allowed())
                desk.archive.click()
                self.assertEqual(desk.groups.currentIndex(), 2)
                panel.method.setText("old")
                desk.reset_form()
                self.assertEqual((panel.fiat.value(), panel.method.text()), (0, ""))
                snapshot["view"] = {oid: dict(row, status="success")}
                desk.populate(snapshot, [])
                self.assertEqual(desk.tables[1].topLevelItemCount(), 1)
                self.assertTrue(desk.groups.isHidden())
                desk.tabs.setCurrentIndex(0)
                self.assertFalse(desk.buttons["order.rate"].isHidden())
                # Exercise the installed ZIP worker while the order lane is occupied.
                from PyQt6.QtTest import QTest

                with (
                    patch.object(first, "cfg", cfg, create=True),
                    patch.object(panel, "archive", return_value=panel.session.path),
                    patch.object(
                        module,
                        "execute",
                        side_effect=module.NotPublished("offline fixture"),
                    ) as publish,
                ):
                    panel.busy = panel.polling = True
                    panel.action = module.Action("order.mine")
                    desk.view[oid]["attempt_key"] = "cd" * 32
                    desk.threads[oid]["peer"] = "ab" * 32
                    desk.input.setText("draft fixture")
                    desk.update()
                    self.assertTrue(desk.send.isEnabled())
                    desk.send.click()
                    self.assertIsNotNone(panel.chat_job)
                    desk.send.click()
                    end = monotonic() + 2
                    while panel.chat_job and monotonic() < end:
                        QTest.qWait(5)
                    publish.assert_called_once()
                    self.assertIsNone(panel.chat_job)
                    self.assertTrue(panel.busy)
                    self.assertEqual(desk.input.text(), "draft fixture")
                    desk.input.clear()
                    panel.busy = panel.polling = False
                    panel.action = None
                from qt_lab import exercise

                exercise(self, app, windows[0], first, module)
                panel.busy = True
                panel.session_until = monotonic() - 1
                panel.tick()
                self.assertTrue(panel.private_cancel.is_set())
                self.assertIsNone(panel.session.key)
                self.assertEqual(desk.messages.count(), 0)
                panel.results.put("late private result")
                panel.tick()
                self.assertEqual(panel.notice.text(), "Vault locked")
                self.assertFalse(panel.busy)
                run_hook("close_wallet", windows[0].wallet)
                self.assertTrue(first.cancel.is_set())
                self.assertFalse(second.cancel.is_set())
                plugins.disable("mostro")
                self.assertTrue(second.cancel.is_set())
                self.assertEqual([w.tabs.count() for w in windows], [0, 0])
                self.assertIsNone(plugins.get("mostro"))
                plugins.uninstall("mostro")
                self.assertFalse(installed.exists())


@unittest.skipUnless(os.getenv("TEST_ELECTRUM"), "Electrum required")
class Lightning(unittest.TestCase):
    def setUp(self):
        from electrum import constants

        constants.BitcoinTestnet4.set_as_network()

    def test_bolt11(self):
        from decimal import Decimal

        from electrum import constants
        from electrum.bolt11 import (
            BOLT11Addr,
            decode_bolt11_invoice,
            encode_bolt11_invoice,
        )

        from plugin.mostro import lightning
        from plugin.mostro.config import Problem

        addr = BOLT11Addr(
            paymenthash=os.urandom(32),
            payment_secret=os.urandom(32),
            amount=Decimal("0.00001000"),
            tags=[("d", "test")],
        )
        bolt = encode_bolt11_invoice(addr, os.urandom(32))
        payee = decode_bolt11_invoice(bolt).pubkey.serialize().hex()
        with self.assertRaises(Problem):
            lightning.validate(bolt, 1000)
        with patch.object(lightning, "PEER", payee):
            self.assertEqual(
                lightning.validate(bolt, 1000).rhash, addr.paymenthash.hex()
            )
            with self.assertRaises(Problem):
                lightning.validate(bolt, 1001)
            with (
                patch.object(constants, "net", constants.BitcoinMainnet),
                self.assertRaises(Problem),
            ):
                lightning.validate(bolt, 1000)

    def test_local_mainnet_invoice(self):
        from decimal import Decimal

        from electrum import constants
        from electrum.bolt11 import (
            BOLT11Addr,
            decode_bolt11_invoice,
            encode_bolt11_invoice,
        )

        from plugin.mostro.config import Problem
        from plugin.mostro.lightning import validate

        with patch.object(constants, "net", constants.BitcoinMainnet):
            invoice = BOLT11Addr(
                paymenthash=os.urandom(32),
                payment_secret=os.urandom(32),
                amount=Decimal("0.00001000"),
                tags=[("d", "offline fixture")],
            )
            bolt = encode_bolt11_invoice(invoice, os.urandom(32))
            peer = decode_bolt11_invoice(bolt).pubkey.serialize().hex()
            self.assertEqual(
                validate(bolt, 1000, peer).rhash, invoice.paymenthash.hex()
            )
        with self.assertRaises(Problem):
            validate(bolt, 1000, peer)

    def test_htlc_restart(self):
        from types import SimpleNamespace as Obj

        from electrum.invoices import PR_FAILED, PR_PAID
        from electrum.lnutil import SENT

        from plugin.mostro.lightning import status

        h = os.urandom(32)
        row = dict(hash=h.hex(), role="Escrow", sats=50)
        info = Obj(status=PR_FAILED, amount_msat=50000)
        ln = Obj(inflight_payments=set(), get_payment_info=lambda *a, **kw: info)
        item = Obj(payment_hash=h, htlc_id=1)
        hm = Obj(
            all_htlcs_ever=lambda: [(SENT, item)],
            is_htlc_irrevocably_removed_yet=lambda **kw: False,
        )
        ln.channels = {1: Obj(is_redeemed=lambda: False, hm=hm)}
        self.assertEqual(status(ln, row), "HTLC pending")
        ln.has_unresolved_sent_htlcs = lambda x: x == h
        self.assertEqual(status(ln, row), "HTLC pending")
        ln.has_unresolved_sent_htlcs = lambda x: False
        ln.inflight_payments.add(h.hex())
        self.assertEqual(status(ln, row), "IN_FLIGHT")
        ln.inflight_payments.clear()
        self.assertEqual(status(ln, row), "Failed")
        info.status = PR_PAID
        self.assertEqual(status(ln, row), "Paid")
        row["role"] = "Buyer"
        self.assertEqual(status(ln, row), "Paid")
        info = None
        row["role"] = "Bond"
        self.assertEqual(status(ln, row), "Uncertain")

    def test_expired_payout_is_not_settlement(self):
        from types import SimpleNamespace as Obj

        from electrum.invoices import PR_UNPAID

        from plugin.mostro.lightning import status

        h = os.urandom(32)
        row = dict(hash=h.hex(), role="Buyer", state="Awaiting payout", sats=50)
        req = Obj(
            rhash=h.hex(), get_amount_msat=lambda: 50000, has_expired=lambda: True
        )
        wallet = Obj(get_request=lambda key: req)
        ln = Obj(
            get_payment_info=lambda *a, **kw: Obj(status=PR_UNPAID, amount_msat=50000),
            get_payments=lambda **kw: {},
        )
        self.assertEqual(status(ln, row, wallet), "Invoice expired • verify payout")
        ln.get_payments = lambda **kw: {h: [1]}
        self.assertEqual(status(ln, row, wallet), "HTLC pending")
        req = None
        self.assertEqual(status(ln, row, wallet), "Payout unverified")
        self.assertEqual(row["state"], "Awaiting payout")

    def test_duplicate_payment(self):
        from uuid import uuid4

        from plugin.mostro.config import Problem
        from plugin.mostro.lightning import records, reserve

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "wallet.vault"
            oid = str(uuid4())
            reserve(path, oid, "Bond", 10, "ab" * 32)
            with self.assertRaises(Problem):
                reserve(path, oid, "Escrow", 10, "ab" * 32)
            with self.assertRaises(Problem):
                reserve(path, oid, "Bond", 10, "cd" * 32)
            reserve(path, oid, "Escrow", 100, "cd" * 32)
            self.assertEqual(len(records(path)), 2)

    def test_payout_request_is_reused(self):
        import time
        from decimal import Decimal
        from types import SimpleNamespace as Obj
        from unittest.mock import Mock
        from uuid import uuid4

        from electrum.bolt11 import BOLT11Addr, encode_bolt11_invoice
        from electrum.invoices import PR_UNPAID

        from plugin.mostro.config import Problem
        from plugin.mostro.lightning import buyer, check_buyer_bolt, records

        key = os.urandom(32).hex()
        now = int(time.time())

        def invoice(exp):
            addr = BOLT11Addr(
                paymenthash=bytes.fromhex(key),
                payment_secret=os.urandom(32),
                amount=Decimal("0.00022115"),
                tags=[("d", "Mostro Testnet4"), ("c", 147), ("x", exp)],
                date=now - 1,
            )
            return encode_bolt11_invoice(addr, os.urandom(32))

        short = invoice(3600)
        bolt = invoice(7200)
        with self.assertRaisesRegex(Problem, "lifetime"):
            check_buyer_bolt(short, key, 22115, 3600, 147)
        with self.assertRaisesRegex(Problem, "CLTV"):
            check_buyer_bolt(bolt, key, 22115, 3600, 144)
        request = Obj(rhash=key, time=now, exp=7200, get_amount_msat=lambda: 22115000)
        wallet = Obj(
            lnworker=Obj(
                channels={},
                num_sats_can_send=lambda: 0,
                num_sats_can_receive=lambda: 98100,
                get_payment_info=lambda *a, **kw: Obj(
                    amount_msat=22115000, status=PR_UNPAID
                ),
                get_payments=lambda **kw: {},
            ),
            create_request=Mock(return_value=key),
            get_request=lambda h: request,
            get_bolt11_invoice=lambda req: bolt,
        )
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "wallet.vault"
            oid = str(uuid4())
            with self.assertRaisesRegex(Problem, "CLTV"):
                buyer(wallet, path, oid, 22115)
            wallet.create_request.assert_not_called()
            for _ in range(2):
                self.assertEqual(buyer(wallet, path, oid, 22115, ceiling=147), bolt)
            wallet.create_request.assert_called_once_with(
                22115, "Mostro Testnet4", 7200, None
            )
            self.assertEqual(records(path)[0]["hash"], key)
