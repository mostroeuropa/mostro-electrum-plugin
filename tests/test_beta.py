import os
import tempfile
import unittest
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from plugin.mostro.backend import parse_node, selected_node
from plugin.mostro.config import (
    DEFAULT_RELAYS,
    DEV_KEY,
    Problem,
    Settings,
    normalize_key,
)
from plugin.mostro.recovery import invoice_event
from plugin.mostro.vault import VaultSession, location, operation_lock


class Beta(unittest.TestCase):
    def test_isolation(self):
        wallet = Mock(storage=SimpleNamespace(path="/test/wallet"))
        wallet.get_fingerprint.return_value = "fixture"
        original = location("/test", wallet)
        self.assertEqual(original, location("/test", wallet, "testnet4", DEV_KEY))
        profiles = {
            original,
            location("/test", wallet, "mainnet", DEV_KEY),
            location("/test", wallet, "testnet4", "ab" * 32),
        }
        self.assertEqual(len({p.with_suffix(".payments") for p in profiles}), 3)
        session = VaultSession()
        session.remember(original, b"salt", object())
        with patch("plugin.mostro.vault.monotonic", return_value=session.deadline):
            self.assertIsNone(session.get(original, b"salt"))

    @unittest.skipUnless(os.getenv("TEST_ELECTRUM"), "Electrum")
    def test_npub(self):
        from electrum.segwit_addr import Encoding, bech32_encode, convertbits

        npub = bech32_encode(
            Encoding.BECH32, "npub", convertbits(bytes.fromhex(DEV_KEY), 8, 5)
        )
        self.assertEqual(normalize_key(npub), DEV_KEY)
        for bad in (npub + "x", npub[:-1], "ff" * 32, "nsec" + npub[4:]):
            with self.assertRaises(Problem):
                normalize_key(bad)

    def test_network(self):
        tags = dict(
            lnd_networks="mainnet",
            lnd_node_pubkey="02" + DEV_KEY,
            fee="0.008",
            min_order_amount="100",
            max_order_amount="10000",
            invoice_expiration_window="3600",
        )
        self.assertEqual(parse_node(tags, "mainnet", time()).minimum, 100)
        with self.assertRaises(Problem):
            parse_node(tags, "testnet4", time())
        for field, value in (
            ("fee", "NaN"),
            ("network", "testnet4"),
            ("maintenance_mode", "true"),
            ("invoice_expiration_window", "-1"),
        ):
            with self.assertRaises(Problem):
                parse_node(dict(tags, **{field: value}), "mainnet", time())
        with self.assertRaises(Problem):
            selected_node(Settings("embedded", DEV_KEY, DEFAULT_RELAYS, 30), "mainnet")

    def test_cltv_policy(self):
        tags = dict(
            lnd_networks="mainnet",
            lnd_node_pubkey="02" + DEV_KEY,
            fee="0.008",
            min_order_amount="100",
            max_order_amount="10000",
            invoice_expiration_window="3600",
        )
        self.assertIsNone(parse_node(tags, "mainnet", time()).ceiling)
        self.assertEqual(
            parse_node(tags, "mainnet", time(), manual_ceiling=150).ceiling,
            150,
        )
        for limit in (144, 147, 150, 432, 576):
            signed = dict(tags, max_final_cltv_expiry_delta=str(limit))
            self.assertEqual(
                parse_node(signed, "mainnet", time(), manual_ceiling=150).ceiling,
                limit,
            )
        for invalid in (-1, 2017, True):
            with self.assertRaises(Problem):
                parse_node(tags, "mainnet", time(), manual_ceiling=invalid)
        for invalid in ("0", "-1", "2017"):
            with self.assertRaises(Problem):
                parse_node(
                    dict(tags, max_final_cltv_expiry_delta=invalid),
                    "mainnet",
                    time(),
                    manual_ceiling=150,
                )

    def test_cltv_node_binding(self):
        Settings("embedded", DEV_KEY, DEFAULT_RELAYS, 30, 150, DEV_KEY).validate()
        for limit, key in (
            (150, ""),
            (150, "ab" * 32),
            (0, DEV_KEY),
            (-1, DEV_KEY),
            (2017, DEV_KEY),
            (True, DEV_KEY),
        ):
            with self.assertRaises(Problem):
                Settings("embedded", DEV_KEY, DEFAULT_RELAYS, 30, limit, key).validate()

    def test_relays(self):
        Settings("embedded", DEV_KEY, DEFAULT_RELAYS, 30).validate()
        for bad in (
            DEFAULT_RELAYS + "," + DEFAULT_RELAYS,
            ",".join(f"wss://host{i}" for i in range(9)),
            "ws://example.org",
        ):
            with self.assertRaises(Problem):
                Settings("embedded", DEV_KEY, bad, 30).validate()

    def test_diagnostics_and_lock(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "fixture.vault"
            with operation_lock(path, False, True), operation_lock(path, True, False):
                with self.assertRaises(Problem), operation_lock(path, False, False):
                    self.fail()
            invoice_event(path, "prepared")
            invoice_event(path, "interrupted")
            with self.assertRaises(Problem):
                invoice_event(path, "secret")
            data = path.with_suffix(".diagnostics").read_text()
            self.assertNotIn("secret", data)
            self.assertIn("interrupted", data)
