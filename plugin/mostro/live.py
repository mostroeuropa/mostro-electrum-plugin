"""Public order notifications through the authorized embedded backend."""

import json
import secrets
import tempfile
from queue import Queue
from threading import Event, Thread
from time import monotonic

from .backend import LIMIT, NODE_WATCH, run
from .client import DONE, HEX, merge_chat, peer_for
from .config import Problem, guard, require
from .model import unique


class PublicLive:
    def __init__(self):
        self.changed = Event()
        self.stop = Event()
        self.worker = None

    def start(self, cfg, path, network):
        if self.worker and self.worker.is_alive():
            return
        guard(network)

        self.stop.clear()
        self.worker = Thread(
            target=self.run,
            args=(cfg, path, network),
            daemon=True,
        )
        self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(0.5)

    def run(self, cfg, path, network):
        delay = 2

        while not self.stop.is_set():
            started = monotonic()
            try:
                guard(network)

                with (
                    cfg.authorize(path) as fd,
                    tempfile.TemporaryDirectory(
                        prefix="mostro-public-watch-"
                    ) as profile,
                ):
                    run(
                        cfg,
                        NODE_WATCH,
                        profile,
                        self.stop,
                        fd,
                        timeout=30,
                        changed=self.changed,
                    )
            except (Problem, OSError, ValueError):
                pass
            if monotonic() - started > 30:
                delay = 2
            if self.stop.wait(delay + secrets.randbelow(1000) / 1000):
                break
            self.changed.set()  # request an authoritative snapshot after a gap
            delay = min(delay * 2, 60)


class PrivateFrames:
    """One pipe per immutable session, wallet and trade key."""

    def __init__(self, node, oid, attempt, deliver):
        self.scope = (node, oid, attempt)
        self.deliver = deliver
        self.pending = b""

    def feed(self, chunk):
        *lines, self.pending = (self.pending + chunk).split(b"\n")
        require(len(self.pending) <= LIMIT, "Oversized private frame")
        for line in lines:
            frame = json.loads(line, object_pairs_hook=unique)
            require(
                isinstance(frame, dict)
                and set(frame)
                == {
                    "v",
                    "order",
                    "trade",
                    "node",
                    "peer",
                    "chat",
                    "events",
                    "gap",
                    "ended",
                }
                and type(frame["v"]) is int
                and frame["v"] == 2
                and (frame["node"], frame["order"], frame["trade"]) == self.scope
                and type(frame["gap"]) is bool
                and type(frame["ended"]) is bool
                and isinstance(frame["events"], list)
                and len(frame["events"]) <= 200
                and all(
                    isinstance(e, str) and HEX.fullmatch(e) for e in frame["events"]
                )
                and isinstance(frame["chat"], list)
                and len(frame["chat"]) <= 200
                and (
                    frame["peer"] is None
                    or isinstance(frame["peer"], str)
                    and HEX.fullmatch(frame["peer"])
                ),
                "Invalid private event",
            )
            if frame["chat"]:
                merge_chat({}, frame["order"], frame["peer"], chat_data(frame))
            self.deliver(frame)
        return bool(lines)


def chat_data(frame):
    return dict(
        order_id=frame["order"],
        counterparty_pubkey=frame["peer"],
        messages=frame["chat"],
        sent=None,
        truncated=frame["gap"],
    )


class PrivateLive:
    """Bounded watch set. Keep selection pinned and rotate overflow fairly."""

    limit = 4

    def __init__(self):
        self.workers = {}
        self.notify = None
        self.queue = Queue(maxsize=64)
        self.dirty = {}
        self.pending_chat = {}
        self.seen = {}
        self.rotation = 0
        self.rotate_at = 0
        self.scope = None

    def close(self, wait=False):
        for stop, worker in self.workers.values():
            stop.set()
            if wait:
                worker.join(1)
        self.scope = None
        self.dirty.clear()
        self.pending_chat.clear()
        self.seen.clear()
        self.queue = Queue(maxsize=64)

    def start(self, cfg, path, network, session, rows, selected):
        scope = (cfg, path, network, session)
        if scope != self.scope:
            if self.scope is not None:
                self.close()
            self.scope = scope
        keys = sorted(
            (oid, r["attempt_key"])
            for oid, r in rows.items()
            if r.get("authenticated")
            and (r.get("status") not in DONE or (oid == selected and peer_for(r)))
            and r.get("attempt_key")
        )
        preferred = [k for k in keys if k[0] == selected]
        rest = [k for k in keys if k[0] != selected]
        if len(keys) > self.limit and monotonic() >= self.rotate_at:
            self.rotation += 1
            self.rotate_at = monotonic() + 15
        offset = self.rotation % max(1, len(rest))
        wanted = (preferred + rest[offset:] + rest[:offset])[: self.limit]
        for key, (stop, worker) in list(self.workers.items()):
            if key not in wanted:
                stop.set()
            if not worker.is_alive():
                del self.workers[key]
        for key in wanted:
            if key in self.workers or len(self.workers) >= self.limit:
                continue
            stop = Event()
            worker = Thread(
                target=self.run,
                args=(scope, key, stop, self.queue),
                daemon=True,
            )
            self.workers[key] = (stop, worker)
            worker.start()

    def run(self, scope, key, cancel, queue):
        from .vault import watch_private

        cfg, path, network, session = scope
        oid, attempt = key
        delay = 2

        def deliver(frame):
            if not cancel.is_set():
                queue.put_nowait((cancel, frame))
                if self.notify:
                    self.notify()

        while not cancel.is_set():
            started = monotonic()
            try:
                frames = PrivateFrames(cfg.key, oid, attempt, deliver)
                watch_private(cfg, path, network, cancel, session, oid, frames)
            except Exception:  # noqa: BLE001 - never log private material
                if monotonic() - started > 30:
                    delay = 2
            else:
                delay = 2
            if cancel.wait(delay + secrets.randbelow(1000) / 1000):
                return
            delay = min(delay * 2, 60)

    def accept(self, frame, rows, threads):
        oid = frame["order"]
        row = rows.get(oid, {})
        key = frame["trade"]
        if row.get("attempt_key") != key:
            return False
        completed = row.get("status") in DONE
        events = [] if completed else [(oid, key, e) for e in frame["events"]]
        if not completed and (
            any(e not in self.seen for e in events) or frame["gap"] or frame["ended"]
        ):
            self.dirty[oid] = key
        for event in events:
            self.seen[event] = True
        while len(self.seen) > 4096:
            self.seen.pop(next(iter(self.seen)))
        if frame["chat"] and frame["peer"] == peer_for(row):
            old = threads.get(oid, {})
            data = chat_data(frame)
            data["truncated"] |= old.get("truncated", False)
            merge_chat(threads, oid, frame["peer"], data)
            for message in frame["chat"]:
                mid = message["message_id"]
                if mid not in old.get("messages", {}):
                    self.pending_chat[(oid, key, frame["peer"], mid)] = message
            while len(self.pending_chat) > 800:
                self.pending_chat.pop(next(iter(self.pending_chat)))
                if not completed:
                    self.dirty[oid] = key
            return len(threads[oid]["messages"]) > len(old.get("messages", {}))
        return False
