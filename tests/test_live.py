import unittest

from plugin.mostro.backend import valid_watch


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.args = (
            "--output",
            "json",
            "order",
            "watch",
            "--order",
            "90ac9bb4-2b78-4de4-aaec-b3a38655a7fd",
            "--since",
            "1",
            "--timeout",
            "15",
        )

    def test_valid(self):
        self.assertTrue(valid_watch(self.args))

    def test_cursor(self):
        self.assertFalse(valid_watch(self.args + ("--after", "abc123")))
        self.assertTrue(
            valid_watch(
                self.args[:6] + ("--after", "123:" + "a" * 64, "--timeout", "15")
            )
        )

    def test_invalid_order(self):
        args = list(self.args)
        args[5] = "invalid"
        self.assertFalse(valid_watch(tuple(args)))

    def test_extra_argument(self):
        self.assertFalse(valid_watch(self.args + ("--yes",)))

    def test_invalid_cursor(self):
        for cursor in ("", "a b", "a\nb", "a" * 65537):
            self.assertFalse(valid_watch(self.args + ("--after", cursor)))

    def test_invalid_timeout(self):
        self.assertFalse(valid_watch(self.args[:-1] + ("300",)))

    def test_write_command_denied(self):
        args = list(self.args)
        args[3] = "release"
        self.assertFalse(valid_watch(tuple(args)))


class StructuredStream(unittest.TestCase):
    def setUp(self):
        from plugin.mostro.live import PrivateFrames, PrivateLive

        self.live = PrivateLive()
        self.frames = []
        self.oid = "90ac9bb4-2b78-4de4-aaec-b3a38655a7fd"
        self.key = "a" * 64
        self.peer = "b" * 64
        self.decoder = PrivateFrames("c" * 64, self.oid, self.key, self.frames.append)
        self.frame = dict(
            v=2,
            node="c" * 64,
            trade=self.key,
            order=self.oid,
            peer=self.peer,
            chat=[],
            events=["d" * 64],
            gap=False,
            ended=False,
        )
        self.rows = {
            self.oid: dict(
                attempt_key=self.key,
                role="buyer",
                status="active",
                seller_trade_pubkey=self.peer,
            )
        }

    def test_fragmented_replay_and_replacement(self):
        import json

        raw = json.dumps(self.frame).encode() + b"\n"
        self.assertFalse(self.decoder.feed(raw[:30]))
        self.assertTrue(self.decoder.feed(raw[30:] + raw))
        self.assertEqual(len(self.frames), 2)
        self.live.accept(self.frames[0], self.rows, {})
        self.assertEqual(self.live.dirty.pop(self.oid), self.key)
        self.live.accept(self.frames[1], self.rows, {})
        self.assertFalse(self.live.dirty)
        self.rows[self.oid]["attempt_key"] = "f" * 64
        self.live.accept(dict(self.frame, gap=True), self.rows, {})
        self.assertFalse(self.live.dirty)

    def test_reject_wrong_scope_and_unknown_fields(self):
        import json

        from plugin.mostro.config import Problem

        for changes in (
            dict(node=self.peer),
            dict(order=""),
            dict(trade=self.peer),
            dict(invoice=""),
            dict(events=["bad"]),
            dict(v=True),
        ):
            with self.assertRaises(Problem):
                self.decoder.feed(
                    json.dumps(dict(self.frame, **changes)).encode() + b"\n"
                )
        self.assertFalse(self.frames)

    def test_chat_order_and_duplicates(self):
        from plugin.mostro.client import chat_lines

        threads = {}
        for i in (2, 1, 1):
            msg = {
                "from": "counterparty",
                "message_id": str(i) * 64,
                "created_at_unix": str(i),
                "text": str(i),
            }
            self.live.accept(
                dict(self.frame, events=[], chat=[msg]), self.rows, threads
            )
        self.assertFalse(self.live.dirty)
        self.assertEqual([x[-1] for x in chat_lines(threads[self.oid])], ["1", "2"])
        self.assertEqual(len(threads[self.oid]["unread"]), 2)

    def test_completed_chat_without_financial_refresh(self):
        self.rows[self.oid]["status"] = "success"
        threads = {}
        msg = {
            "from": "counterparty",
            "message_id": "1" * 64,
            "created_at_unix": "1",
            "text": "completed chat",
        }
        frame = dict(self.frame, chat=[msg], ended=True)
        self.assertTrue(self.live.accept(frame, self.rows, threads))
        self.assertFalse(self.live.dirty)
        self.assertFalse(self.live.accept(frame, self.rows, threads))
        self.assertEqual(len(threads[self.oid]["messages"]), 1)
        self.assertFalse(self.live.dirty)

    def test_worker_limit_rotation_and_shutdown(self):
        from unittest.mock import patch
        from uuid import uuid4

        rows = {
            str(uuid4()): dict(
                attempt_key=f"{i:064x}", status="active", authenticated=True
            )
            for i in range(7)
        }
        chosen = sorted(rows)[-1]
        session = object()
        args = (None, None, "testnet4", session, rows, chosen)

        def idle(scope, key, stop, queue):
            stop.wait(10)

        live = self.live
        with patch.object(live, "run", idle):
            try:
                live.start(*args)
                self.assertEqual(len(live.workers), live.limit)
                selected = (chosen, rows[chosen]["attempt_key"])
                self.assertIn(selected, live.workers)
                watched = set(live.workers)
                for _ in range(len(rows)):
                    live.rotate_at = 0
                    live.start(*args)
                    for stop, worker in live.workers.values():
                        if stop.is_set():
                            worker.join(1)
                    live.start(*args)
                    self.assertLessEqual(len(live.workers), live.limit)
                    self.assertIn(selected, live.workers)
                    watched.update(live.workers)
                self.assertEqual({oid for oid, key in watched}, set(rows))
                old_queue = live.queue
                live.pending_chat["test"] = {}
            finally:
                live.close(wait=True)
            self.assertIsNot(old_queue, live.queue)
            self.assertFalse(live.pending_chat)
            self.assertFalse(
                any(thread.is_alive() for _, thread in live.workers.values())
            )
