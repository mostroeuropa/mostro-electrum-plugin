import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from zipfile import ZipFile

from plugin.mostro import backend
from plugin.mostro.config import Problem, Settings
from plugin.mostro.model import check_schema, parse_orders
from scripts.build import build

FIX = Path(__file__).parent / "fixtures"
RAW = (FIX / "orders.json").read_text()
SCHEMA = (FIX / "schema.json").read_text()
KEY = json.loads(RAW)["data"]["node_pubkey"]


class Model(unittest.TestCase):
    def setUp(self):
        self.obj = json.loads(RAW)
        self.rows = self.obj["data"]["orders"]

    def parse(self):
        return parse_orders(json.dumps(self.obj), KEY, 1)

    def test_real_book(self):
        buy, sell = self.parse()
        self.assertEqual((buy.side, buy.low, buy.high), ("buy", 100, 100))
        self.assertEqual((sell.side, sell.low, sell.high), ("sell", 50, 200))

    def test_filters(self):
        order = self.parse()[1]
        self.assertTrue(order.matches("sell", "eur", "50", "SEPA"))
        self.assertTrue(order.matches(amount="200"))
        for arg in (
            dict(side="buy"),
            dict(currency="USD"),
            dict(amount="201"),
            dict(method="cash"),
            dict(amount="1.5"),
        ):
            self.assertFalse(order.matches(**arg))

    def test_empty(self):
        self.rows.clear()
        self.assertEqual(self.parse(), [])

    def test_missing(self):
        del self.rows[1]["id"]
        with self.assertRaises(KeyError):
            self.parse()

    def test_untrusted(self):
        for k, v in (
            ("status", "expired"),
            ("payment_method", "a\u202eb"),
            ("payment_method", "<img>"),
            ("side", "BUY"),
            ("fiat_amount", 1),
            ("fiat_amount", "-3"),
            ("fiat_amount_max", "5"),
        ):
            with self.subTest(field=k), self.assertRaises(Problem):
                self.rows[0] = dict(json.loads(RAW)["data"]["orders"][0], **{k: v})
                self.parse()

    def test_wrong_instance(self):
        with self.assertRaises(Problem):
            parse_orders(RAW, "0" * 64, 1)

    def test_incomplete(self):
        with self.assertRaises(Problem):
            parse_orders(RAW, KEY, 2)

    def test_contract(self):
        check_schema(SCHEMA)
        with self.assertRaises(Problem):
            check_schema(SCHEMA.replace("sats_amount", "satoshi"))

    def test_malformed(self):
        for raw in ("{", '{"x":1,"x":2}', "NaN"):
            with self.assertRaises((ValueError, Problem)):
                parse_orders(raw, KEY, 1)


class Backend(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "mostro-cli"
        self.cfg = Settings(str(self.path), KEY, "wss://lab.example", 0)
        self.cancel = Event()

    def binary(self, code):
        self.path.write_text("#!/usr/bin/python3\n" + code)
        self.path.chmod(0o700)
        policy = dict(
            network="testnet4",
            pubkey=KEY,
            relays=self.cfg.relays,
            sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),
        )
        (self.root / "mostro-testnet4.json").write_text(json.dumps(policy))

    def load(self, network="testnet4"):
        return backend.refresh(self.cfg, self.root, network, self.cancel)

    def test_profile_and_allowlist(self):
        self.binary(f"""import os,sys
from pathlib import Path
p=os.environ['MCLI_DIR']
assert p==os.getcwd()==os.environ['HOME']
assert set(os.environ)<=set('MCLI_DIR HOME RELAYS TRANSPORT MOSTRO_PUBKEY LC_CTYPE'.split())
with open({str(self.root / "log")!r},'a') as f: print(p,file=f)
print('untrusted stderr',file=sys.stderr)
print({{'--version':'mostro-cli 0.17.1','--output json schema':{SCHEMA!r},'--output json order list --status pending':{RAW!r}}}[' '.join(sys.argv[1:])])
""")
        for _ in range(2):
            self.assertEqual(len(self.load()), 2)
        paths = (self.root / "log").read_text().splitlines()
        self.assertEqual(len(paths), 6)
        self.assertEqual(len(set(paths)), 2)
        self.assertFalse(any(Path(p).exists() for p in paths))

    def test_financial_commands(self):
        for op in (
            "new",
            "take-buy",
            "take-sell",
            "release",
            "fiat-sent",
            "add-invoice",
            "cancel",
            "pay",
            ";id",
        ):
            with self.assertRaisesRegex(Problem, "denied"):
                backend.run(self.cfg, ("order", op), str(self.root), self.cancel, -1)

    def test_network(self):
        for net in ("mainnet", "testnet", "regtest", "signet", None):
            with self.assertRaisesRegex(
                Problem, "Testnet4 only|Unsupported Bitcoin network"
            ):
                self.load(net)

    def test_bad_config(self):
        for change in (
            dict(key=KEY + ";id"),
            dict(relays="wss://host;id"),
            dict(binary="/bin/sh"),
            dict(relays="ws://lab"),
            dict(relays="wss://user@host"),
            dict(interval=1),
            dict(key=""),
            dict(binary="mostro-cli"),
        ):
            with self.assertRaises(Problem):
                replace(self.cfg, **change).validate()

    def test_unpinned(self):
        with self.assertRaisesRegex(Problem, "policy"):
            self.load()
        self.binary("pass")
        with self.assertRaisesRegex(Problem, "endpoints"):
            with replace(self.cfg, relays="wss://other.example").authorize(self.root):
                self.fail()
        self.path.write_text("changed")
        with self.assertRaisesRegex(Problem, "checksum"):
            self.load()

    def test_version(self):
        self.binary("print('mostro-cli 0.17.2')")
        with self.assertRaisesRegex(Problem, "Expected"):
            self.load()

    def test_failure(self):
        self.binary("raise SystemExit(1)")
        with self.assertRaisesRegex(Problem, "Backend failed"):
            self.load()

    def test_timeout(self):
        self.binary("import time; time.sleep(5)")
        with self.assertRaisesRegex(Problem, "timeout"):
            with self.cfg.authorize(self.root) as fd:
                backend.run(
                    self.cfg, backend.VERSION, str(self.root), self.cancel, fd, 0.05
                )

    def test_limit(self):
        self.binary("print('a'*2100000)")
        with self.assertRaisesRegex(Problem, "too large"):
            self.load()

    def test_package(self):
        zip_path = build(self.root)
        first = zip_path.read_bytes()
        self.assertEqual(first, build(self.root).read_bytes())
        self.assertEqual(
            hashlib.sha256(first).hexdigest(),
            zip_path.with_suffix(".zip.sha256").read_text().split()[0],
        )
        with ZipFile(zip_path) as archive:
            self.assertEqual(
                sorted(archive.namelist()),
                sorted(
                    [
                        "mostro/LICENSE",
                        "mostro/manifest.json",
                        "mostro/fiat_currencies.json",
                        "mostro/payment_methods.json",
                        "mostro/bin/linux-x86_64/mostro-cli",
                        "mostro/bin/linux-x86_64/mostro-cli.sha256",
                        *[
                            "mostro/" + p.name
                            for p in (
                                Path(__file__).resolve().parents[1] / "plugin/mostro"
                            ).glob("*.py")
                        ],
                    ]
                ),
            )


class Diagnostics(unittest.TestCase):
    def test_redaction(self):
        from plugin.mostro.backend import diagnostic

        for marker, label in [
            (b"certificate", "TLS"),
            (b"DNS", "Relay unreachable"),
            (b"handshake", "WebSocket"),
            (b"config", "Configuration"),
        ]:
            self.assertEqual(
                diagnostic(2, marker + b" nsec1secret lntb123"),
                f"Backend failed (exit 2): {label}",
            )
