import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

from plugin.mostro.config import DEV_KEY, DEV_RELAY, Problem, Settings
from plugin.mostro.protocol import Action
from plugin.mostro.vault import execute, location


class Trading(unittest.TestCase):
    def test_allowlist(self):
        for side in ("buy", "sell"):
            new = Action(
                "order.new", side=side, currency="EUR", amount=10, method="Cash"
            )
            self.assertEqual(
                new.arguments(),
                (
                    "--output",
                    "json",
                    "order",
                    "new",
                    "--side",
                    side,
                    "--currency",
                    "EUR",
                    "--fiat-amount",
                    "10",
                    "--payment-method",
                    "Cash",
                    "--yes",
                ),
            )
            oid = str(uuid4())
            take = Action("order.take-" + side, oid)
            self.assertEqual(
                take.arguments()[3:], ("take-" + side, "--order", oid, "--yes")
            )
        for name in ("admin.settle", "pay", "order.new"):
            with self.assertRaises(Problem):
                Action(name).arguments()

    def test_wallet_scope(self):
        wallet = SimpleNamespace(
            storage=SimpleNamespace(path="/tmp/buyer"), get_fingerprint=lambda: "public"
        )
        a = location("/tmp", wallet)
        wallet.storage.path = "/tmp/seller"
        self.assertNotEqual(a, location("/tmp", wallet))
        self.assertNotEqual(location("/tmp", wallet), location("/tmp/other", wallet))

    @unittest.skipUnless(os.getenv("MOSTRO_CLI"), "Requires pinned Rust CLI")
    def test_real_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = os.environ["MOSTRO_CLI"]
            cfg = Settings(binary, DEV_KEY, DEV_RELAY, 30)
            with open(binary, "rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            (root / "mostro-testnet4.json").write_text(
                json.dumps(
                    dict(
                        network="testnet4",
                        pubkey=DEV_KEY,
                        relays=DEV_RELAY,
                        sha256=digest,
                    )
                )
            )
            path = root / "wallet.vault"
            args = (cfg, path, "testnet4", Event(), "ephemeral test credential")
            first = execute(*args, Action("identity.init"))
            self.assertEqual(
                first, (*execute(*args, Action("identity.show"))[:4], first[-1])
            )
            self.assertEqual(first[1], [])
            self.assertNotIn(b"SQLite", path.read_bytes())
            with self.assertRaises(Problem):
                execute(*args, Action("identity.init"))
            with self.assertRaises(Problem):
                execute(*args[:-1], "another test credential", Action("identity.show"))

            # Keep real CLI identity, schema, encrypted store and mine. No network calls.
            from unittest.mock import patch

            from plugin.mostro.backend import run

            oid = str(uuid4())

            import fcntl

            from plugin.mostro.vault import VaultSession

            session = VaultSession()
            execute(*args, Action("identity.show"), session=session)
            deadline = session.deadline
            cached = (*args[:-1], None)
            with path.with_suffix(".lock").open("a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                with self.assertRaisesRegex(Problem, "busy"):
                    execute(*cached, Action("order.mine"), session=session, poll={})

            def local_chat(cfg, cmd, *rest, **opts):
                if not isinstance(cmd, Action) or cmd.name == "identity.show":
                    return run(cfg, cmd, *rest, **opts)
                row = dict(id=oid, trade_pubkey="aa" * 32, status="active", side="sell")
                remote = dict(
                    row,
                    buyer_trade_pubkey="aa" * 32,
                    seller_trade_pubkey="bb" * 32,
                    sats_amount="13281",
                )
                incoming = dict(
                    message_id="cc" * 32,
                    created_at_unix="105",
                    text="private fixture",
                    **{"from": "counterparty"},
                )
                sent = (
                    dict(
                        incoming, message_id="dd" * 32, text=cmd.value, **{"from": "me"}
                    )
                    if cmd.value
                    else None
                )
                data = {
                    "order.mine": dict(orders=[row]),
                    "order.info": dict(
                        node_pubkey=DEV_KEY, orders=[remote], not_returned=[]
                    ),
                    "order.chat": dict(
                        order_id=oid,
                        counterparty_pubkey="bb" * 32,
                        messages=[incoming],
                        sent=sent,
                        truncated=False,
                    ),
                }[cmd.name]
                return json.dumps(
                    dict(
                        schema_version="1",
                        command=cmd.name,
                        status="ok",
                        data=data,
                        error=None,
                        warnings=[],
                        meta=dict(
                            publication="published" if sent else "not_applicable",
                            persistence="not_applicable",
                            daemon_acceptance="not_applicable",
                        ),
                    )
                )

            with patch("plugin.mostro.vault.run", local_chat):
                snapshot = execute(
                    *cached,
                    Action("order.mine"),
                    session=session,
                    poll=dict(selected=oid),
                )[-1]["client"]
                self.assertEqual(snapshot["threads"][oid]["unread"], ["cc" * 32])
                outgoing = Action(
                    "order.chat", oid, value="reply fixture", intent=str(uuid4())
                )
                from concurrent.futures import ThreadPoolExecutor
                from time import monotonic

                entered, release = Event(), Event()

                def slow(cfg, cmd, *rest, **opts):
                    if isinstance(cmd, Action) and cmd.name == "order.info":
                        entered.set()
                        self.assertTrue(release.wait(10))
                    return local_chat(cfg, cmd, *rest, **opts)

                scope = (DEV_KEY, "aa" * 32, "bb" * 32)
                for wrong in (
                    ("ab" * 32, *scope[1:]),
                    (DEV_KEY, "cc" * 32, scope[2]),
                    (DEV_KEY, scope[1], "dd" * 32),
                ):
                    with self.assertRaisesRegex(Problem, "scope"):
                        execute(*cached, outgoing, session=session, scope=wrong)
                with (
                    patch("plugin.mostro.vault.run", slow),
                    ThreadPoolExecutor(1) as pool,
                ):
                    syncing = pool.submit(
                        execute,
                        *cached,
                        Action("order.mine"),
                        session=session,
                        poll=dict(selected=oid),
                    )
                    try:
                        self.assertTrue(entered.wait(5))
                        start = monotonic()
                        execute(*cached, outgoing, session=session, scope=scope)
                        elapsed = monotonic() - start
                        print(
                            f"Simulated chat during blocked order.info: {elapsed * 1000:.1f} ms"
                        )
                        self.assertFalse(syncing.done())
                        self.assertLess(elapsed, 2)
                    finally:
                        release.set()
                    self.assertEqual(
                        len(syncing.result()[-1]["client"]["threads"][oid]["messages"]),
                        2,
                    )
                self.assertEqual(session.deadline, deadline)
                self.assertNotIn(b"private fixture", path.read_bytes())
                self.assertNotIn(b"reply fixture", path.read_bytes())
                with self.assertRaisesRegex(Problem, "Duplicate"):
                    execute(*cached, outgoing, session=session)
                session.close()
                with self.assertRaisesRegex(Problem, "locked"):
                    execute(*cached, Action("order.mine"), session=session, poll={})
                restored = execute(
                    *args, Action("order.mine"), poll=dict(selected=oid)
                )[-1]["client"]
                self.assertEqual(len(restored["threads"][oid]["messages"]), 2)

            def simulated(cfg, cmd, *rest, **options):
                if isinstance(cmd, Action) and cmd.writes:
                    if cmd.name == "order.release":
                        raise Problem("Backend timeout")
                    return json.dumps(
                        dict(
                            schema_version="1",
                            command=cmd.name,
                            status="ok",
                            error=None,
                            warnings=[],
                            meta=dict(
                                persistence="applied",
                                publication="published",
                                daemon_acceptance="accepted",
                            ),
                            data=dict(order_id=oid, node_pubkey=DEV_KEY),
                        )
                    )
                return run(cfg, cmd, *rest, **options)

            with patch("plugin.mostro.vault.run", simulated):
                for side in ("buy", "sell"):
                    new = Action(
                        "order.new", side=side, currency="EUR", amount=10, method="Cash"
                    )
                    self.assertEqual(execute(*args, new)[-1]["order_id"], oid)
                    with self.assertRaisesRegex(Problem, "Duplicate"):
                        execute(*args, new)
                from dataclasses import replace

                for _ in range(2):
                    confirmed = replace(new, intent=str(uuid4()))
                    execute(*args, confirmed)
                    with self.assertRaisesRegex(Problem, "Duplicate"):
                        execute(*args, confirmed)
                take = Action("order.take-buy", oid)
                execute(*args, take)
                with self.assertRaisesRegex(Problem, "Duplicate"):
                    execute(*args, Action("order.take-sell", oid))
                with self.assertRaisesRegex(Problem, "timeout"):
                    execute(*args, Action("order.release", oid))
                pending = execute(*args, Action("identity.show"))[3]
                self.assertEqual(pending[:2], ["order.release", oid])
                with self.assertRaisesRegex(Problem, "locked"):
                    execute(*args, Action("order.release", oid))
