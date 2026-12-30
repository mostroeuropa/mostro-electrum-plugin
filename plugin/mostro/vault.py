"""Single-writer encrypted wallet archive. CLI SQLite exists only in private tmpfs."""

import base64
import fcntl
import hashlib
import json
import logging
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from time import monotonic

from .backend import (
    SCHEMA,
    VERSION,
    ChatUncertain,
    NotPublished,
    Reconciled,
    Refused,
    run,
    selected_node,
)
from .client import merge_chat, peer_for, reconcile, refresh_private
from .config import DEV_KEY, Problem, guard, require
from .message_selection import select_message
from .model import check_schema, envelope
from .protocol import Action, verify
from .recovery import (
    ADD,
    active,
    invoice_event,
    mark,
    payout_plan,
    policy,
    records,
    reject_legacy,
    store_rows,
    terms,
)

# Private mkdtemp beneath a verified tmpfs, never the shared root itself.
RAM_ROOT = "/dev/shm"  # nosec B108


def location(profile, wallet, network="testnet4", node=DEV_KEY):
    guard(network)
    fingerprint = wallet.get_fingerprint()
    require(fingerprint and wallet.storage.path, "Standard wallet required")
    digest = hashlib.sha256(
        json.dumps(
            [os.path.realpath(wallet.storage.path), fingerprint]
            + ([] if (network, node) == ("testnet4", DEV_KEY) else [network, node])
        ).encode()
    ).hexdigest()
    return Path(profile) / ("mostro-" + digest + ".vault")


def save(path, key, salt, state):
    nonce = os.urandom(12)
    data = key.encrypt(nonce, json.dumps(state).encode(), path.name.encode())
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(salt + nonce + data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class BadPassword(Problem):
    pass


class VaultSession:
    """In-memory credential scoped to one wallet archive."""

    def __init__(self):
        self._lock = RLock()
        self._closed = False
        self.clear()

    def clear(self):
        with self._lock:
            self.deadline = 0
            self.key = None
            self.path = None
            self.salt = None

    def close(self):
        with self._lock:
            self._closed = True
            self.clear()

    def get(self, path, salt):
        with self._lock:
            if (
                monotonic() < self.deadline
                and not self._closed
                and self.key is not None
                and self.path == path.resolve()
                and self.salt == salt
            ):
                return self.key
            return None

    def remember(self, path, salt, key):
        with self._lock:
            if self._closed:
                return
            self.deadline = monotonic() + 900
            self.path = path.resolve()
            self.salt = salt
            self.key = key


@contextmanager
def operation_lock(path, chat, polling):
    # A poll and a chat can coexist. All financial operations remain exclusive.
    with (
        path.with_suffix(".lock").open("a") as gate,
        path.with_suffix(".chat-lock" if chat else ".order-lock").open("a") as lane,
    ):
        try:
            mode = fcntl.LOCK_SH if chat or polling else fcntl.LOCK_EX
            fcntl.flock(gate, mode | fcntl.LOCK_NB)
            fcntl.flock(lane, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Problem("Wallet busy") from exc
        yield


def commit_refresh(path, key, salt, state, original):
    # Chat never owns SQLite. Import only concurrent chat deltas into the
    # order writer's snapshot, preserving its reconciliation and unread flags.
    with path.with_suffix(".commit").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        latest = path.read_bytes()
        if latest != original:

            def decode(blob):
                require(blob[:16] == salt, "Vault changed")
                return json.loads(
                    key.decrypt(blob[16:28], blob[28:], path.name.encode())
                )

            current = decode(latest)
            before = decode(original)
            for oid, thread in current.get("conversations", {}).items():
                if thread == before.get("conversations", {}).get(oid):
                    continue
                target = state.get("conversations", {}).get(oid)
                attempt = current["snapshots"][oid].get("attempt_key")
                if (
                    not target
                    or target["peer"] != thread["peer"]
                    or state["snapshots"][oid].get("attempt_key") != attempt
                ):
                    state.setdefault("prior_chat", []).append([oid, attempt, thread])
                    continue
                for mid, item in thread["messages"].items():
                    require(
                        target["messages"].setdefault(mid, item) == item,
                        "Conflicting chat event",
                    )
                target["unread"] = sorted(
                    set(target["unread"])
                    | (
                        set(thread["unread"])
                        - set(before["conversations"][oid]["unread"])
                    )
                )
            old = before.get("chat_pending", {})
            new = current.get("chat_pending", {})
            for oid in old.keys() | new.keys():
                if old.get(oid) != new.get(oid):
                    pending = state.setdefault("chat_pending", {})
                    if oid in new:
                        pending[oid] = new[oid]
                    else:
                        pending.pop(oid, None)
            state["sent"] = current["sent"]
        save(path, key, salt, state)


def execute(
    cfg,
    path,
    network,
    cancel,
    password,
    action,
    review=None,
    request_id="",
    session=None,
    poll=None,
    scope=None,
):
    started = monotonic()
    guard(network)
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:
        raise Problem("AES-GCM module unavailable in this Electrum build") from exc
    node = selected_node(cfg, network)
    if action.name != ADD:
        action.arguments()
    if password is not None and len(password) < 14:
        raise BadPassword("Passphrase needs at least 14 characters")

    require(
        any(
            line.split()[1:3] == [RAM_ROOT, "tmpfs"]
            for line in Path("/proc/mounts").read_text().splitlines()
        )
        and len(Path("/proc/swaps").read_text().splitlines()) == 1,
        "Private store requires tmpfs and no active swap",
    )
    chat_lane = action.name == "order.chat" and action.writes
    shared_read = poll is not None or (
        action.name == "order.chat" and not action.writes
    )
    with (
        operation_lock(path, chat_lane, shared_read),
        path.with_suffix(".commit").open("a") as commit,
    ):
        if chat_lane:
            # Only poll commits wait for a chat. A slow poll never holds this lock.
            fcntl.flock(commit, fcntl.LOCK_EX)
        log = logging.getLogger(__name__)
        log.info("Mostro PERF lock %.1f ms", (monotonic() - started) * 1000)
        opened_at = monotonic()
        creating = action.name == "identity.init"
        require(creating != path.exists(), "Identity already exists or missing")
        blob = b"" if creating else path.read_bytes()
        salt = os.urandom(16) if creating else blob[:16]
        if password is None:
            key = (
                session.get(path, salt)
                if session is not None and not creating
                else None
            )
            if key is None:
                raise BadPassword("Vault locked. Enter passphrase")
        else:
            key = AESGCM(
                hashlib.scrypt(
                    password.encode(),
                    salt=salt,
                    dklen=32,
                    n=2**16,
                    r=8,
                    p=1,
                    maxmem=128 * 1024 * 1024,
                )
            )
        password = None
        state = {"sent": [], "history": [], "pending": None}
        if not creating:
            try:
                state = json.loads(
                    key.decrypt(blob[16:28], blob[28:], path.name.encode())
                )
            except InvalidTag as exc:
                if session is not None:
                    session.clear()
                raise BadPassword(
                    "Wrong passphrase, wallet or damaged archive"
                ) from exc
        if session is not None and not creating and session.get(path, salt) is None:
            require(not cancel.is_set(), "Cancelled")
            session.remember(path, salt, key)
        log.info("Mostro PERF vault %.1f ms", (monotonic() - opened_at) * 1000)
        with (
            cfg.authorize(path.parent) as fd,
            tempfile.TemporaryDirectory(dir=RAM_ROOT, prefix="mostro-") as directory,
        ):
            deadline = monotonic() + 20

            def call(command):
                if session is not None and not creating:
                    require(session.get(path, salt) is key, "Vault locked")
                timeout = 45
                if (
                    poll is not None
                    and isinstance(command, Action)
                    and not command.writes
                ):
                    timeout = {
                        "order.info": 8,
                        "message.list": 10,
                        "order.chat": 8,
                    }.get(command.name, 5)
                if poll is not None:
                    timeout = min(timeout, deadline - monotonic())
                    require(timeout > 0, "Private refresh timeout")
                stop = cancel
                if (
                    poll
                    and poll.get("priority")
                    and isinstance(command, Action)
                    and not command.writes
                    and (command.historical or command.name == "order.chat")
                ):

                    class OptionalRead:
                        def is_set(self):
                            return cancel.is_set() or poll["priority"].is_set()

                    stop = OptionalRead()
                before = monotonic()
                try:
                    if (
                        isinstance(command, Action)
                        and command.name == "order.chat"
                        and command.writes
                    ):
                        attempt = state["snapshots"][command.order]["attempt_key"]
                        require(attempt and peer, "Missing chat scope")
                        return run(
                            cfg,
                            command,
                            directory,
                            stop,
                            fd,
                            timeout=timeout,
                            chat_scope=f"{command.order}:{attempt}:{peer}",
                        )
                    return run(cfg, command, directory, stop, fd, timeout=timeout)
                finally:
                    label = command.name if isinstance(command, Action) else "contract"
                    if label == "order.chat" and command.writes:
                        label = "chat.publish"
                    log.info(
                        "Mostro PERF %s %.1f ms", label, (monotonic() - before) * 1000
                    )

            require(call(VERSION).strip() == "mostro-cli 0.17.1", "Expected CLI 0.17.1")
            schema = call(SCHEMA)
            check_schema(schema)
            verify(schema)
            db = Path(directory) / "mcli.db"
            if not creating:
                db.write_bytes(base64.b64decode(state["db"]))
                db.chmod(0o600)

            def read(query):
                reply = envelope(call(query), query.name)["data"]
                require(
                    reply.get("node_pubkey", cfg.key) == cfg.key, "Unexpected daemon"
                )
                return reply

            if action.name == ADD:
                require(
                    review is not None and not action.value,
                    "Buyer invoice requires wallet review",
                )
                plan = payout_plan(
                    path, state, action.order, read, request_id, cfg.key, node
                )
                invoice_event(path, "review")
                bolt = review(plan)
                require(not cancel.is_set(), "Cancelled")
                if plan["rejection"] is not None:
                    reject_legacy(
                        path,
                        action.order,
                        plan["previous"]["hash"],
                        request_id,
                    )
                    state["history"].append(
                        [
                            "invalid_invoice",
                            dict(order_id=action.order, request_id=request_id),
                        ]
                    )
                    require(
                        list(Path(directory).glob("mcli.db*")) == [db],
                        "Uncheckpointed SQLite store. Stop.",
                    )
                    state["db"] = base64.b64encode(db.read_bytes()).decode()
                    state["pending"] = None
                    save(path, key, salt, state)
                    raise Reconciled(
                        "Reconciled invalid_invoice. Original request rejected. Refresh order status before continuing."
                    )
                invoice_event(path, "validated")
                action = Action(ADD, action.order, value=bolt)
                action.arguments()
                row = active(records(path), action.order)
                require(
                    row and row["state"] == "Prepared" and row["sats"] == plan["sats"],
                    "Missing wallet reservation",
                )
            chat = action.name == "order.chat"
            if chat:
                if scope is not None:
                    row = state["snapshots"][action.order]
                    require(
                        scope == (cfg.key, row.get("attempt_key"), peer_for(row))
                        and scope[1],
                        "Chat scope changed",
                    )
                    matched = [
                        o["trade_pubkey"]
                        for o in read(Action("order.mine"))["orders"]
                        if o["id"] == action.order
                    ]
                    require(matched == [scope[1]], "Trade key changed")
                thread = state.setdefault("conversations", {}).get(action.order, {})
                peer = peer_for(state.get("snapshots", {}).get(action.order, {}))
                require(
                    state.get("snapshots", {}).get(action.order, {}).get("verified")
                    and peer
                    and thread.get("peer") == peer,
                    "Refresh chat and verify peer before sending",
                )
            if action.writes:
                if session is not None:
                    require(
                        not cancel.is_set() and session.get(path, salt) is key,
                        "Vault locked",
                    )
                require(
                    not state["pending"],
                    "Uncertain operation locked. Reconcile before continuing.",
                )
                if node is not None:
                    require(
                        selected_node(cfg, network).same_terms(node),
                        "Node terms changed",
                    )
                if action.token() in state["sent"]:
                    raise NotPublished("Duplicate operation blocked")
                if action.name == ADD:
                    mark(path, action.order, row["hash"], "Uncertain")
                if chat:
                    outbox = state.setdefault("chat_pending", {})
                    require(action.order not in outbox, "Chat delivery unresolved")
                    outbox[action.order] = {"token": action.token()}
                else:
                    state["pending"] = [action.name, action.order, action.token()]
                save(path, key, salt, state)
            result = None
            try:
                if poll is not None:
                    require(action.name == "order.mine", "Invalid refresh")
                    sync_error = None
                    if poll.get("sync") and not state["pending"]:
                        try:
                            sync = read(Action("order.sync"))
                            require(
                                sync["node_pubkey"] == cfg.key
                                and not sync["truncated"]
                                and sync["keys_not_read"] == "0",
                                "Incomplete order sync",
                            )
                        except Problem as exc:
                            sync_error = str(exc)
                if action.writes and node is not None:
                    fresh = selected_node(cfg, network)
                    require(fresh and fresh.same_terms(node), "Node terms changed")
                if chat and scope is not None:
                    require(
                        not cancel.is_set() and session.get(path, salt) is key,
                        "Vault locked",
                    )
                if action.name == ADD:
                    invoice_event(path, "publishing")
                result = envelope(call(action), action.name)
                data = result["data"]
                require(
                    data.get("node_pubkey", cfg.key) == cfg.key, "Unexpected daemon"
                )
                if action.order:
                    require(
                        data.get("order_id", action.order) == action.order,
                        "Wrong order",
                    )
                if poll is not None:
                    snapshot = refresh_private(
                        state, path, data["orders"], read, poll, cfg.key, node
                    )
                    if sync_error:
                        snapshot["errors"].append(sync_error)
                    rows = records(path)
                    if reconcile(rows, snapshot["view"]):
                        store_rows(path, rows)
                    data = dict(data, client=snapshot)
                if chat:
                    if action.writes:
                        require(
                            result["meta"]["publication"] == "published"
                            and data["sent"]
                            and data["sent"]["text"] == action.value,
                            "Unconfirmed chat message",
                        )
                    merge_chat(state["conversations"], action.order, peer, data)
                    if action.writes:
                        del outbox[action.order]
                if action.writes:
                    meta = result["meta"]
                    require(
                        meta["persistence"] != "failed"
                        and meta["publication"] != "unknown"
                        and meta["daemon_acceptance"] not in ("unknown", "rejected"),
                        "Uncertain result",
                    )
                    if action.name in (
                        "order.new",
                        "order.take-buy",
                        "order.take-sell",
                    ):
                        require(
                            meta["publication"] == "published"
                            and meta["daemon_acceptance"] == "accepted"
                            and data.get("node_pubkey") == cfg.key,
                            "Missing order acknowledgement",
                        )
                    if action.name == ADD:
                        require(
                            meta["daemon_acceptance"] == "accepted"
                            and meta["publication"] == "published"
                            and data["order_id"] == action.order
                            and data["node_pubkey"] == cfg.key,
                            "Unverified invoice acknowledgement",
                        )
                        mark(path, action.order, row["hash"], "Awaiting payout")
                        invoice_event(path, "acknowledged")
                    if action.name != "order.sync":
                        state["sent"].append(action.token())
                    if not chat and action.name != "order.sync":
                        state["history"].append([action.name, data])
                    state["pending"] = None
                if action.name == "message.list":
                    require(
                        not data["truncated"] and data["keys_not_read"] == "0",
                        "Incomplete messages",
                    )
                    state["history"] = [
                        row
                        for row in state["history"]
                        if row[0] != "message.list"
                        or row[1].get("filter") != action.order
                    ]
                    state["history"].append(
                        [action.name, dict(data, filter=action.order)]
                    )
            except ChatUncertain as exc:
                if chat and action.writes and isinstance(exc.data, dict):
                    attempted = exc.data
                    sent = attempted.get("sent")
                    if (
                        sent
                        and attempted["order_id"] == action.order
                        and attempted["counterparty_pubkey"] == peer
                        and sent["from"] == "me"
                        and sent["text"] == action.value
                    ):
                        outbox[action.order]["id"] = sent["message_id"]
                raise
            except Refused:
                if action.name == ADD:
                    mark(path, action.order, row["hash"], "Rejected")
                    state["history"].append(
                        ["Invoice rejected", dict(order_id=action.order)]
                    )
                if action.writes:
                    state["pending"] = None
                raise
            except NotPublished:
                if chat and action.writes:
                    del outbox[action.order]
                if action.name == ADD:
                    mark(path, action.order, row["hash"], "Prepared")
                if action.writes:
                    state["pending"] = None
                raise
            finally:
                if db.exists() and (not creating or result is not None):
                    require(
                        list(Path(directory).glob("mcli.db*")) == [db],
                        "Uncheckpointed SQLite store. Stop.",
                    )
                    if not chat:
                        state["db"] = base64.b64encode(db.read_bytes()).decode()
                    if not shared_read:
                        save(path, key, salt, state)
                    else:
                        commit_refresh(path, key, salt, state, blob)
                        if result and "client" in data:
                            data["client"]["blocked"] = list(
                                state.get("chat_pending", {})
                            )
            if chat_lane and scope is not None:
                return (
                    None,
                    [],
                    [],
                    None,
                    dict(data, thread=state["conversations"][action.order]),
                )
            identity = (
                data
                if action.name == "identity.show"
                else read(Action("identity.show"))
            )
            orders = (
                data["orders"]
                if action.name == "order.mine"
                else read(Action("order.mine"))["orders"]
            )
            current = data
            if action.name == "message.list":
                current = select_message(data["messages"], action.order)
            if current.get("next_step") == "pay_hold_invoice":
                oid = current["order_id"]
                amount, fee, _ = terms(
                    oid,
                    read(Action("order.info", oid)),
                    orders,
                    policy(path, node)[0],
                    node_key=cfg.key,
                    buyer=False,
                )
                data = dict(data, escrow_sats=amount, seller_fee=fee)
            if creating and session is not None and not cancel.is_set():
                session.remember(path, salt, key)
            if chat:
                data = dict(data, thread=state["conversations"][action.order])
            return identity, orders, state["history"], state["pending"], data


def watch_private(cfg, path, network, cancel, session, oid, changed):
    """Read-only watch on an isolated, short-lived RAM snapshot."""
    guard(network)
    selected_node(cfg, network)
    require(
        any(
            line.split()[1:3] == [RAM_ROOT, "tmpfs"]
            for line in Path("/proc/mounts").read_text().splitlines()
        )
        and len(Path("/proc/swaps").read_text().splitlines()) == 1,
        "Private store requires tmpfs and no active swap",
    )
    require(not cancel.is_set(), "Cancelled")

    with (
        cfg.authorize(path.parent) as fd,
        tempfile.TemporaryDirectory(dir=RAM_ROOT, prefix="mostro-watch-") as directory,
    ):
        with path.with_suffix(".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Problem("Wallet busy") from exc

            blob = path.read_bytes()
            salt = blob[:16]
            key = session.get(path, salt)
            require(key is not None, "Vault locked")

            state = json.loads(key.decrypt(blob[16:28], blob[28:], path.name.encode()))
            db = Path(directory) / "mcli.db"
            db.touch(mode=0o600, exist_ok=False)
            db.write_bytes(base64.b64decode(state["db"], validate=True))
            del state, blob

        require(
            not cancel.is_set() and session.get(path, salt) is key,
            "Vault locked",
        )
        del key

        args = (
            "--output",
            "json",
            "order",
            "watch",
            "--order",
            oid,
            "--since",
            "1",
            "--timeout",
            "600",
        )
        run(cfg, args, directory, cancel, fd, timeout=620, changed=changed)
        require(
            not cancel.is_set() and session.get(path, salt) is not None, "Vault locked"
        )
