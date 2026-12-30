"""Only tests use plain ws on loopback. No external relay is involved."""

import json
import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from threading import Event, Thread

from plugin.mostro.backend import LIST, SCHEMA, VERSION, run
from plugin.mostro.config import Settings
from plugin.mostro.model import check_schema, parse_orders


@unittest.skipUnless(
    os.getenv("MOSTRO_CLI"), "Set MOSTRO_CLI to a verified v0.17.1 build"
)
class RealCli(unittest.TestCase):
    def test_dev_identity(self):
        from nostr_sdk import PublicKey

        from plugin.mostro.config import DEV_KEY, DEV_RELAY

        npub = "npub1knc4x47esf0czt892eztua84nmccy7w4hnytlcwcngzhdpjumnnqayj455"
        self.assertEqual(PublicKey.parse(npub).to_hex(), DEV_KEY)
        self.assertEqual(PublicKey.parse(DEV_KEY).to_bech32(), npub)
        template = (
            Path(__file__).resolve().parents[1] / "config/mostro-testnet4.json.in"
        )
        self.assertEqual(
            json.loads(template.read_text()),
            {
                "network": "testnet4",
                "pubkey": DEV_KEY,
                "relays": DEV_RELAY,
                "sha256": "@CLI_SHA256@",
            },
        )
        self.assertEqual(DEV_RELAY, "wss://relay-dev.shadowbip.com")

    def test_local_relay(self):
        from nostr_sdk import EventBuilder, Keys, Kind, Tag
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.server import serve

        keys = Keys.generate()
        violations = []

        def handler(ws):
            complete = False
            while True:
                try:
                    msg = ws.recv()
                except ConnectionClosed:
                    if not complete:
                        violations.append("premature close")
                    return
                cmd, sub, *_ = json.loads(msg)
                if cmd == "EVENT":
                    violations.append(cmd)
                if cmd != "REQ":
                    continue
                for side, amount in [("buy", ["100"]), ("sell", ["50", "200"])]:
                    # Public order tags from Mostro v0.20.5 src/nip33.rs.
                    now = int(time.time())
                    tags = [
                        ["d", str(uuid.uuid4())],
                        ["k", side],
                        ["s", "pending"],
                        ["f", "EUR"],
                        ["amt", "0"],
                        ["fa", *amount],
                        ["pm", "sepa"],
                        ["premium", "1"],
                        ["network", "testnet4"],
                        ["layer", "lightning"],
                        ["published_at", str(now)],
                        ["expires_at", str(now + 1800)],
                        ["expiration", str(now + 3600)],
                        ["y", "mostro"],
                        ["z", "order"],
                    ]
                    event = (
                        EventBuilder(Kind(38383), "")
                        .tags([Tag.parse(t) for t in tags])
                        .finalize(keys)
                    )
                    ws.send(json.dumps(["EVENT", sub, json.loads(event.as_json())]))
                ws.send(json.dumps(["EOSE", sub]))
                complete = True

        with (
            serve(handler, "127.0.0.1", 0) as server,
            tempfile.TemporaryDirectory() as d,
        ):
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            with open(os.environ["MOSTRO_CLI"], "rb") as executable:
                self.read(server, keys, d, executable.fileno())
            server.shutdown()
            thread.join(3)
            self.assertFalse(violations)

    def read(self, server, keys, d, fd):
        cfg = Settings(
            os.environ["MOSTRO_CLI"],
            keys.public_key().to_hex(),
            f"ws://127.0.0.1:{server.socket.getsockname()[1]}",
            0,
        )
        cancel = Event()
        self.assertEqual(run(cfg, VERSION, d, cancel, fd).strip(), "mostro-cli 0.17.1")
        check_schema(run(cfg, SCHEMA, d, cancel, fd))
        orders = parse_orders(run(cfg, LIST, d, cancel, fd), cfg.key, 1)
        self.assertEqual(
            {(o.side, o.low, o.high) for o in orders},
            {("buy", 100, 100), ("sell", 50, 200)},
        )

    def test_persistent_public_pipe(self):
        from nostr_sdk import EventBuilder, Keys, Kind, Tag
        from websockets.sync.server import serve

        from plugin.mostro.backend import NODE_WATCH
        from plugin.mostro.config import Problem

        keys = Keys.generate()
        cancel, changed = Event(), Event()
        requests, errors, latencies = [], [], []

        def handler(ws):
            for raw in ws:
                cmd, sub, *_ = json.loads(raw)
                if cmd != "REQ":
                    continue
                requests.append(sub)
                ws.send(json.dumps(["EOSE", sub]))
                for _ in range(3):
                    event = (
                        EventBuilder(Kind(38383), "")
                        .tags([Tag.parse(["d", str(uuid.uuid4())])])
                        .finalize(keys)
                    )
                    frame = json.dumps(["EVENT", sub, json.loads(event.as_json())])
                    start = time.monotonic()
                    ws.send(frame)
                    if not changed.wait(3):
                        errors.append("missing invalidation")
                        return
                    latencies.append(time.monotonic() - start)
                    changed.clear()
                    ws.send(frame)
                    if changed.wait(0.1):
                        errors.append("duplicate")
                        return
                cancel.set()
                return

        with (
            serve(handler, "127.0.0.1", 0) as server,
            tempfile.TemporaryDirectory() as d,
            open(os.environ["MOSTRO_CLI"], "rb") as binary,
        ):
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cfg = Settings(
                binary.name,
                keys.public_key().to_hex(),
                f"ws://127.0.0.1:{server.socket.getsockname()[1]}",
                0,
            )
            try:
                with self.assertRaisesRegex(Problem, "Cancelled"):
                    run(
                        cfg,
                        NODE_WATCH,
                        d,
                        cancel,
                        binary.fileno(),
                        timeout=6,
                        changed=changed,
                    )
            finally:
                server.shutdown()
                thread.join(3)
        self.assertEqual(errors, [])
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(latencies), 3)
        print("Public loopback ms", [round(v * 1000, 2) for v in latencies])
