import base64
import hashlib
import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from plugin.mostro.backend import Reconciled, Refused, cli_failure
from plugin.mostro.config import DEV_KEY, DEV_RELAY, Problem
from plugin.mostro.protocol import Action
from plugin.mostro.recovery import ADD, WAIT, records, store_rows, terms
from plugin.mostro.vault import BadPassword, execute

OID = "da617cf0-f268-4909-a7bd-85ea45bfc18e"
RID = "10841647070096973805"
KEY = "ab" * 32
HASH = "4807adda2ecaa81aff5364d0270a8e7301c35b43d4689ece8a58b2edd92da1df"


def reply(name, data=None, status="ok", reason="invalid_invoice"):
    return json.dumps(
        dict(
            command=name,
            schema_version="1",
            data=data,
            status=status,
            warnings=[],
            error=None
            if status == "ok"
            else dict(code="node_refused", message="nsec1secret", reason=reason),
            meta=dict(
                publication="published",
                daemon_acceptance="accepted" if status == "ok" else "rejected",
                persistence="not_attempted",
            ),
        )
    )


class Hotfix(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "buyer.vault"
        (self.path.parent / "mostro-testnet4.json").write_text("{}")
        self.order = dict(
            id=OID, status=WAIT, sats_amount="22115", buyer_trade_pubkey=KEY
        )
        self.info = dict(node_pubkey=DEV_KEY, not_returned=[], orders=[self.order])
        self.mine = [dict(id=OID, trade_pubkey=KEY, status=WAIT)]
        self.action = Action(ADD, OID)

    def test_amount(self):
        for rate, net, fee in [("0", 22115, 0), ("0.01", 22004, 111)]:
            self.assertEqual(
                terms(OID, self.info, self.mine, Decimal(rate)), (net, fee, KEY)
            )
        self.order["status"] = "expired"
        with self.assertRaises(Problem):
            terms(OID, self.info, self.mine, Decimal("0"))

    def test_correlated_refusal(self):
        with self.assertRaisesRegex(Refused, "invalid_invoice"):
            cli_failure(self.action, reply(ADD, status="error"), 1, b"")
        for name, status in [(ADD, "uncertain"), ("order.release", "error")]:
            with self.assertRaises(Problem) as ctx:
                cli_failure(self.action, reply(name, status=status), 1, b"")
            self.assertNotIsInstance(ctx.exception, Refused)
        with self.assertRaises(Refused) as ctx:
            cli_failure(
                self.action,
                reply(ADD, status="error", reason="lntb123secret"),
                1,
                b"nsec1secret",
            )
        self.assertNotIn("secret", str(ctx.exception))

    @unittest.skipUnless(os.getenv("MOSTRO_CLI"), "Full Linux integration suite")
    def test_legacy_recovery(self):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        from plugin.mostro.backend import SCHEMA, VERSION

        password = "ephemeral test credential"
        salt, nonce = os.urandom(16), os.urandom(12)
        key = AESGCM(
            hashlib.scrypt(
                password.encode(),
                salt=salt,
                n=65536,
                r=8,
                p=1,
                maxmem=128 * 1024 * 1024,
                dklen=32,
            )
        )
        old = (
            "--output",
            "json",
            "order",
            "add-invoice",
            "--order",
            OID,
            "--invoice",
            "-",
            "--yes",
        )
        token = hashlib.sha256(json.dumps(old).encode()).hexdigest()
        state = dict(
            db=base64.b64encode(b"simulation").decode(),
            pending=[ADD, OID, token],
            sent=[],
            history=[
                [
                    "order.take-sell",
                    dict(
                        order_id=OID,
                        trade_pubkey=KEY,
                        next_step="add_invoice",
                        order=self.order,
                    ),
                ]
            ],
        )
        self.path.write_bytes(
            salt
            + nonce
            + key.encrypt(nonce, json.dumps(state).encode(), self.path.name.encode())
        )
        store_rows(self.path, [dict(id=OID, role="Buyer", sats=22115, hash=HASH)])
        cfg = Mock(key=DEV_KEY, relays=DEV_RELAY)
        cfg.authorize.side_effect = lambda _: nullcontext(3)
        args = (cfg, self.path, "testnet4", Event())
        writes = []
        unavailable = False

        def fake(cfg, cmd, *args, **kw):
            if cmd == VERSION:
                return "mostro-cli 0.17.1"
            if cmd == SCHEMA:
                return ""
            if cmd.name == "order.info" and unavailable:
                result = json.loads(reply(cmd.name, self.info))
                result["warnings"] = ["order unavailable"]
                return json.dumps(result)
            if cmd.name == ADD:
                writes.append(cmd.name)
                if len(writes) == 1:
                    cli_failure(cmd, reply(ADD, status="error"), 1, b"")
                raise Problem("Backend timeout")
            msg = dict(
                action="cant-do",
                order_id=OID,
                trade_pubkey=KEY,
                request_id=RID,
                created_at_unix="1798448181",
                payload=dict(kind="cant_do", reason="invalid_invoice"),
                next_step=None,
            )
            return reply(
                cmd.name,
                {
                    "order.mine": dict(orders=self.mine),
                    "order.info": self.info,
                    "message.list": dict(
                        node_pubkey=DEV_KEY,
                        truncated=False,
                        keys_not_read="0",
                        messages=[msg],
                    ),
                    "identity.show": dict(identity_pubkey=KEY),
                }[cmd.name],
            )

        def review(plan):
            if plan["rejection"]:
                self.assertEqual(plan["previous"]["hash"], HASH)
                return None
            rows = records(self.path)
            rows.append(
                dict(
                    id=OID,
                    role="Buyer",
                    sats=22115,
                    hash=os.urandom(32).hex(),
                    state="Prepared",
                )
            )
            store_rows(self.path, rows)
            return "lntb" + "a" * 100

        with (
            patch("plugin.mostro.vault.run", fake),
            patch("plugin.mostro.vault.verify"),
            patch("plugin.mostro.vault.check_schema"),
        ):
            with self.assertRaises(BadPassword):
                execute(*args, "wrong password here", self.action, review, RID)
            with self.assertRaisesRegex(Problem, "unique"):
                execute(*args, password, self.action, review, "17")
            self.assertEqual(writes, [])
            # Simulate interruption after journal persistence.
            from plugin.mostro.recovery import reject_legacy

            self.order["status"] = "canceled"
            reject_legacy(self.path, OID, HASH, RID)
            unavailable = True

            with self.assertRaisesRegex(Reconciled, "Reconciled"):
                execute(*args, password, self.action, review, RID)

            # New invoices still require a clean remote response.
            with self.assertRaisesRegex(Problem, "warnings"):
                execute(*args, password, self.action, review)

            unavailable = False

            # A canceled order must not accept a new invoice.
            with self.assertRaisesRegex(Problem, "no longer waiting"):
                execute(*args, password, self.action, review)

            self.assertEqual(writes, [])

            # Restore active order for subsequent independent scenarios.
            self.order["status"] = WAIT
            self.assertEqual(records(self.path)[0]["state"], "Rejected")
            self.assertEqual(writes, [])
            with self.assertRaises(Refused):
                execute(*args, password, self.action, review)
            self.assertEqual(records(self.path)[1]["state"], "Rejected")
            with self.assertRaisesRegex(Problem, "timeout"):
                execute(*args, password, self.action, review)
            with self.assertRaisesRegex(Problem, "Unresolved"):
                execute(*args, password, self.action, review, RID)
            self.assertEqual(len(writes), 2)
            self.assertEqual(records(self.path)[-1]["state"], "Uncertain")
