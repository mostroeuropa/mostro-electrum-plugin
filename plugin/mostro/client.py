"""Bounded private refresh and authenticated trade projections."""

import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from time import time
from uuid import UUID

from .config import DEV_KEY, Problem, require
from .message_selection import select_message
from .protocol import Action
from .recovery import policy

CANCELLED = {"expired", "canceled", "canceled-by-admin", "cooperatively-canceled"}
DONE = CANCELLED | {"success", "completed-by-admin", "settled-by-admin"}
CHAT = {"active", "fiat-sent", "dispute", "settled-hold-invoice", "success"}
HEX = re.compile("[0-9a-f]{64}")


def role_for(row, local):
    key = local.get("trade_pubkey")
    if not key or not HEX.fullmatch(key) or local["id"] != row["id"]:
        return ""
    roles = [
        role for role in ("buyer", "seller") if row.get(role + "_trade_pubkey") == key
    ]
    return roles[0] if len(roles) == 1 else ""


def peer_for(row):
    role = row.get("role")
    if role not in ("buyer", "seller") or row["status"] not in CHAT:
        return None
    peer = row.get("seller_trade_pubkey" if role == "buyer" else "buyer_trade_pubkey")
    return peer if peer and HEX.fullmatch(peer) else None


def actions(row):
    if not row.get("verified") or not row.get("role"):
        return []
    status, role = row["status"], row["role"]
    out = []
    if status == "waiting-buyer-invoice" and role == "buyer":
        out.append("order.add-invoice")
    if (
        status == "waiting-payment"
        and role == "seller"
        and row.get("step") == "pay_hold_invoice"
    ):
        out.append("Pay Escrow")
    if (
        status in ("waiting-maker-bond", "waiting-taker-bond")
        and row.get("step") == "pay_bond_invoice"
    ):
        out.append("Pay Bond")
    if status == "active" and role == "buyer":
        out.append("order.fiat-sent")
    if status == "fiat-sent" and role == "seller":
        out.append("order.release")
    if status == "success" and not row.get("rated"):
        out.append("order.rate")
    if status in ("pending", "active") and not row.get("cancel_requested"):
        out.append("order.cancel")
    if status in ("active", "fiat-sent"):
        out.append("dispute.open")
    if peer_for(row):
        out.append("order.chat")
    return out


def merge_chat(store, oid, peer, data):
    require(
        str(UUID(oid)) == oid
        and data["order_id"] == oid
        and peer
        and HEX.fullmatch(peer)
        and data["counterparty_pubkey"] == peer,
        "Chat peer or trade mismatch",
    )
    old = store.get(oid, {"peer": peer, "messages": {}, "unread": []})
    require(old["peer"] == peer, "Chat peer changed")
    messages = dict(old["messages"])
    unread = set(old["unread"])
    sent = data["sent"]
    require(
        isinstance(data["messages"], list)
        and len(data["messages"]) <= 200
        and (sent is None or sent["from"] == "me"),
        "Invalid chat response",
    )
    for msg in data["messages"] + ([sent] if sent else []):
        mid = msg["message_id"]
        require(
            HEX.fullmatch(mid)
            and msg["from"] in ("me", "counterparty")
            and isinstance(msg["text"], str)
            and len(msg["text"].encode()) <= 4096
            and re.fullmatch("[0-9]{1,11}", msg["created_at_unix"]),
            "Invalid chat message",
        )
        item = dict(
            sender=msg["from"], text=msg["text"], time=int(msg["created_at_unix"])
        )
        if mid in messages:
            require(messages[mid] == item, "Conflicting chat event")
        elif item["sender"] == "counterparty":
            unread.add(mid)
        messages[mid] = item
    store[oid] = dict(
        peer=peer,
        messages=messages,
        unread=sorted(unread),
        truncated=bool(data["truncated"]),
    )


def chat_lines(thread):
    for mid, m in sorted(
        thread.get("messages", {}).items(), key=lambda pair: (pair[1]["time"], pair[0])
    ):
        stamp = (
            datetime.fromtimestamp(m["time"], UTC).astimezone().strftime("%d %b %H:%M")
        )
        text = "".join(ch if ch.isprintable() else " " for ch in m["text"])
        yield mid, m["sender"], stamp, text


def reconcile(rows, view):
    changed = False
    for payment in rows:
        order = view.get(payment["id"], {})
        if (
            order.get("verified")
            and not order.get("reused_id")
            and order["status"] in CANCELLED
            and payment["role"] == "Buyer"
            and payment.get("state") in (None, "Awaiting payout", "Prepared")
        ):
            payment["state"] = "Order cancelled / expired"
            changed = True
    return changed


def project(local, remote, previous, rate):
    role = role_for(remote, local)
    status = remote["status"]
    require(
        local["id"] == remote["id"]
        and remote["side"] in ("buy", "sell")
        and remote["side"] == local["side"]
        and status
        in DONE
        | CHAT
        | {
            "pending",
            "waiting-maker-bond",
            "waiting-taker-bond",
            "waiting-payment",
            "waiting-buyer-invoice",
            "in-progress",
        },
        "Invalid order snapshot",
    )
    if previous.get("status") in DONE:
        require(status == previous["status"], "Terminal state conflict")
    require(
        isinstance(remote["sats_amount"], str)
        and re.fullmatch(r"0|[1-9][0-9]{0,15}", remote["sats_amount"]),
        "Invalid gross amount",
    )
    gross = int(remote["sats_amount"])
    require(0 <= gross <= 2100000000000000, "Invalid gross amount")
    fee = int((rate * gross / 2).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    require(0 <= fee <= gross, "Invalid fee")
    row = dict(remote, role=role, fee=fee, verified=True, authenticated=True)
    row.pop("step", None)
    if (
        status == "pending"
        and row.get("fiat_amount_min")
        and row.get("fiat_amount_max")
    ):
        row["fiat_amount"] = "0"
    if not role:
        raise Problem("Unverified trade identity")
    return row


def refresh_private(state, path, orders, read, options, node_key=DEV_KEY, node=None):
    from .cancellation_recovery import (
        cancellation_evidence,
        historical_view,
    )

    rate = policy(path, node)[0]
    threads = state.setdefault("conversations", {})
    view = state.setdefault("snapshots", {})
    local = {o["id"]: o for o in orders}
    require(len(local) == len(orders), "Ambiguous local trade keys")
    errors = []
    priority = options.get("priority")
    target_only = options.get("target_only")
    if target_only:
        require(
            target_only in local
            and local[target_only].get("trade_pubkey") == options.get("attempt"),
            "Trade key changed",
        )
    for oid in list(view):
        if not target_only or oid == target_only:
            view[oid]["verified"] = False
    selected = options.get("selected")
    retries = state.setdefault("snapshot_retries", {})
    now = int(time())

    for oid in list(retries):
        if oid not in local:
            del retries[oid]

    # Preserve old projections inside the encrypted vault, never reuse their
    # terminal state or messages for a replacement trading identity.
    for oid, order in local.items():
        previous = view.get(oid, {})
        key = order.get("trade_pubkey")
        if (
            previous
            and previous.get("attempt_key", previous.get("trade_pubkey")) != key
            and (
                "attempt_key" in previous
                or "trade_pubkey" in previous
                or not role_for(previous, order)
            )
        ):
            state.setdefault("past_attempts", []).append(
                dict(snapshot=view.pop(oid), thread=threads.pop(oid, None))
            )
            state.setdefault("imported_chats", []).append(oid)
            retries.pop(oid, None)
        if oid in view:
            view[oid]["attempt_key"] = key

    saved_chat = []
    batches = {}
    for scope, msg in options.get("live_chat", ()):
        oid, attempt, peer, mid = scope
        row = view.get(oid, {})
        if row.get("attempt_key") != attempt:
            saved_chat.append(scope)
            continue
        if (
            row.get("authenticated")
            and peer_for(row) == peer
            and mid == msg["message_id"]
        ):
            batches.setdefault((oid, peer), []).append(msg)
            saved_chat.append(scope)
    for (oid, peer), messages in batches.items():
        for start in range(0, len(messages), 200):
            merge_chat(
                threads,
                oid,
                peer,
                dict(
                    order_id=oid,
                    counterparty_pubkey=peer,
                    messages=messages[start : start + 200],
                    sent=None,
                    truncated=threads.get(oid, {}).get("truncated", False),
                ),
            )

    def finished(row):
        return row.get("status") in DONE and row.get("authenticated")

    def eligible(oid):
        return oid == selected or retries.get(oid, {}).get("after", 0) <= now

    def failed(oid):
        count = min(retries.get(oid, {}).get("count", 0) + 1, 8)
        retries[oid] = {
            "count": count,
            "after": now + min(30 * 2 ** (count - 1), 900),
        }

    ids = [oid for oid in local if not finished(view.get(oid, {})) and eligible(oid)]
    turn = options.get("turn", 0)
    if ids:
        start = turn % len(ids)
        ids = ids[start:] + ids[:start]
    if selected in local:
        ids = [selected] + [oid for oid in ids if oid != selected]

    if target_only:
        ids = [target_only]

    def refresh_batch(batch):
        info = read(Action("order.info", batch[0], extra=tuple(batch[1:])))
        require(
            info["node_pubkey"] == node_key
            and info["not_returned"] == []
            and sorted(o["id"] for o in info["orders"]) == sorted(batch),
            "Incomplete personal snapshot",
        )
        updates = {}
        for remote in info["orders"]:
            oid = remote["id"]
            previous = view.get(oid, {})
            updates[oid] = project(
                local[oid],
                remote,
                previous if previous.get("authenticated") else {},
                rate,
            )
        view.update(updates)
        for oid in updates:
            view[oid]["attempt_key"] = local[oid].get("trade_pubkey")
            retries.pop(oid, None)

    if ids:
        batch = ids[:10]
        try:
            refresh_batch(batch)
        except Problem as exc:
            # Isolate at most two orders. Never multiply a transport timeout.
            if len(batch) > 1 and (
                "warning" in str(exc) or "Incomplete personal snapshot" in str(exc)
            ):
                for oid in batch[:2]:
                    try:
                        refresh_batch([oid])
                    except Problem as individual:
                        failed(oid)
                        errors.append(str(individual))
                if batch[2:]:
                    errors.append("Partial snapshot")
                for oid in batch[2:]:
                    retries.setdefault(oid, {"count": 0, "after": 0})
            else:
                for oid in batch:
                    failed(oid)
                errors.append(str(exc))
    for oid, order in local.items():
        if oid not in view:
            view[oid] = dict(
                order, verified=False, role="", attempt_key=order.get("trade_pubkey")
            )
    # Historical evidence is scoped to the current trade key.
    recovered = state.setdefault("cancellation_evidence", {})

    for oid in list(recovered):
        if (
            oid not in local
            or recovered[oid].get("trade_pubkey") != local[oid].get("trade_pubkey")
            or view[oid].get("verified")
        ):
            recovered.pop(oid, None)

    # One bounded historical read per cycle, independent of UI selection.
    unresolved = sorted(
        oid
        for oid in retries
        if not view[oid].get("verified") and not finished(view[oid])
    )
    if (
        not target_only
        and not options.get("initial")
        and unresolved
        and not (priority and priority.is_set())
        and not any("timeout" in e.lower() for e in errors)
    ):
        cursor = state.get("history_cursor", "")
        oid = next((item for item in unresolved if item > cursor), unresolved[0])
        state["history_cursor"] = oid
        try:
            data = read(Action("message.list", oid, historical=True))
            evidence = cancellation_evidence(
                data, oid, local[oid].get("trade_pubkey"), node_key
            )
            if evidence:
                recovered[oid] = evidence
            else:
                recovered.pop(oid, None)
        except Problem as exc:
            errors.append(str(exc))

    reused = {a["snapshot"]["id"] for a in state.get("past_attempts", [])}
    for oid in reused & view.keys():
        # Legacy journal entries carry only the UUID. Never resolve an older
        # payment using evidence about a replacement trading key.
        view[oid]["reused_id"] = True
    for name, item in state["history"]:
        oid = item.get("order_id") or (item.get("order") or {}).get("id")
        if oid in view and oid not in reused:
            if (
                name == "order.chat"
                and oid not in state.setdefault("imported_chats", [])
                and peer_for(view[oid])
            ):
                if peer_for(view[oid]) == item.get("counterparty_pubkey"):
                    merge_chat(threads, oid, peer_for(view[oid]), item)
            if name == "order.rate":
                view[oid]["rated"] = True
            if name == "order.cancel" and item.get("result") == "cancel_requested":
                view[oid]["cancel_requested"] = True
    for oid in list(threads):
        if oid not in state.setdefault("imported_chats", []):
            state["imported_chats"].append(oid)
    candidates = [
        oid
        for oid in ids[:10]
        if view[oid]["verified"]
        and peer_for(view[oid])
        and view[oid]["status"] != "success"
    ]
    target = selected if selected in local else (ids[0] if ids else None)
    request = {}
    if (
        target
        and view[target]["verified"]
        and view[target]["status"]
        in (
            "waiting-payment",
            "waiting-maker-bond",
            "waiting-taker-bond",
            "waiting-buyer-invoice",
        )
    ):
        try:
            data = read(Action("message.list", target))
            require(
                data["node_pubkey"] == node_key
                and data["truncated"] is False
                and data["keys_not_read"] == "0",
                "Incomplete daemon messages",
            )
            msgs = [
                m
                for m in data["messages"]
                if m["trade_pubkey"] == local[target]["trade_pubkey"]
            ]
            msg = select_message(msgs, target)
            view[target]["step"] = msg.get("next_step")
            if msg.get("next_step") in ("pay_bond_invoice", "pay_hold_invoice"):
                request = dict(data, messages=msgs)
                if msg["next_step"] == "pay_hold_invoice":
                    request.update(
                        escrow_sats=int(view[target]["sats_amount"])
                        + view[target]["fee"],
                        seller_fee=view[target]["fee"],
                    )
        except Problem as exc:
            errors.append(str(exc))
    focused = target and view[target]["verified"] and peer_for(view[target])
    if focused and (not candidates or turn % 3 != 2 or options.get("focus")):
        chat = target
    else:
        chat = candidates[(turn // 3) % len(candidates)] if candidates else None
    if (
        chat
        and not target_only
        and not options.get("initial")
        and not (priority and priority.is_set())
    ):
        try:
            data = read(Action("order.chat", chat))
            require(data["sent"] is None, "Invalid chat read")
            merge_chat(threads, chat, peer_for(view[chat]), data)
            pending = state.setdefault("chat_pending", {}).get(chat)
            if (
                pending
                and threads[chat]["messages"].get(pending.get("id"), {}).get("sender")
                == "me"
            ):
                del state["chat_pending"][chat]
        except Problem as exc:
            errors.append(str(exc))
    if selected in threads and not target_only:
        thread = threads[selected]
        thread["unread"] = sorted(set(thread["unread"]) - set(options.get("seen", ())))
    return dict(
        view={k: historical_view(view[k], local[k], recovered.get(k)) for k in local},
        threads=threads,
        errors=errors,
        request=request,
        target=target,
        targeted=target_only,
        saved_chat=saved_chat,
        blocked=list(state.get("chat_pending", {})),
    )
