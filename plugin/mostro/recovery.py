"""Invoice reconciliation. Caller holds the wallet vault lock."""

import json
import logging
import os
import tempfile
import time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .config import DEV_KEY, require
from .protocol import Action

ADD = "order.add-invoice"
WAIT = "waiting-buyer-invoice"


def records(path):
    file = path.with_suffix(".payments")
    return json.loads(file.read_bytes()) if file.exists() else []


def store_rows(path, rows):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(json.dumps(rows).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path.with_suffix(".payments"))
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def active(rows, oid, role="Buyer"):
    matches = [
        r
        for r in rows
        if r["id"] == oid
        and r["role"] == role
        and r.get("state") not in ("Rejected", "Superseded")
    ]
    require(len(matches) <= 1, "Conflicting journal entries")
    return matches[0] if matches else None


def mark(path, oid, h, status, role="Buyer"):
    rows = records(path)
    row = active(rows, oid, role)
    require(row and row["hash"] == h, "Invoice journal mismatch")
    row["state"] = status
    store_rows(path, rows)


def reject_legacy(path, oid, h, request_id):
    rows = records(path)
    matches = [
        r for r in rows if r["id"] == oid and r["role"] == "Buyer" and r["hash"] == h
    ]
    require(len(matches) == 1, "Invoice journal mismatch")
    row = matches[0]
    require(
        "state" not in row
        or (
            row.get("state") == "Rejected"
            and row.get("recovery_request_id") == request_id
        ),
        "Invalid recovery journal state",
    )
    row["state"] = "Rejected"
    row["recovery_request_id"] = request_id
    store_rows(path, rows)


def policy(path, node=None):
    if node is not None:
        return node.fee, node.window, node.ceiling
    cfg = json.loads(
        (Path(path).parent / "mostro-testnet4.json").read_bytes(), parse_float=Decimal
    )
    fee = Decimal(str(cfg.get("fee", 0)))
    window = cfg.get("invoice_expiration_window", 3600)
    ceiling = cfg.get("max_final_cltv_expiry_delta", 144)
    require(
        fee.is_finite()
        and 0 <= fee < 1
        and type(window) is int
        and 0 < window <= 86400
        and type(ceiling) is int
        and 0 < ceiling <= 2016,
        "Invalid node invoice policy",
    )
    return fee, window, ceiling


def terms(oid, info, mine, rate, buyer=True, recovery=False, node_key=DEV_KEY):
    require(
        info["node_pubkey"] == node_key
        and info["not_returned"] == []
        and len(info["orders"]) == 1,
        "Incomplete order.info",
    )
    remote = info["orders"][0]
    local = [r for r in mine if r["id"] == oid]
    key = remote["buyer_trade_pubkey" if buyer else "seller_trade_pubkey"]
    require(
        remote["id"] == oid
        and len(local) == 1
        and key
        and key == local[0]["trade_pubkey"],
        "Order or trade key mismatch",
    )
    require(
        (
            remote["status"] == (WAIT if buyer else "waiting-payment")
            or (buyer and recovery and remote["status"] == "canceled")
        ),
        "Remote order no longer waiting for this step",
    )
    gross = int(remote["sats_amount"])
    fee = int((rate * gross / 2).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    require(0 < gross <= 2100000000000000 and 0 <= fee < gross, "Invalid trade amount")
    return gross - fee if buyer else gross + fee, fee, key


def messages_for(data, oid, key, node_key=DEV_KEY):
    require(
        data["node_pubkey"] == node_key
        and data["truncated"] is False
        and data["keys_not_read"] == "0",
        "Incomplete daemon messages",
    )
    return [
        m for m in data["messages"] if m["order_id"] == oid and m["trade_pubkey"] == key
    ]


def payout_plan(path, state, oid, read, request_id, node_key=DEV_KEY, node=None):
    rate, window, ceiling = policy(path, node)
    mine = read(Action("order.mine"))["orders"]
    pending = state["pending"]
    if pending:
        local = [r for r in mine if r["id"] == oid]
        require(
            len(local) == 1 and local[0].get("trade_pubkey"),
            "Missing local recovery trade key",
        )
        key = local[0]["trade_pubkey"]
        net = None
        fee = None
    else:
        info = read(Action("order.info", oid))
        net, fee, key = terms(oid, info, mine, rate, node_key=node_key)
    rows = records(path)
    row = active(rows, oid)
    if pending and row is None:
        matches = [
            r
            for r in rows
            if r["id"] == oid
            and r["role"] == "Buyer"
            and r.get("state") == "Rejected"
            and r.get("recovery_request_id") == request_id
        ]
        require(len(matches) <= 1, "Conflicting recovery entries")
        row = matches[0] if matches else None
    token = Action(ADD, oid).token()
    require(token not in state["sent"], "Invoice already accepted")
    if pending:
        require(
            pending == [ADD, oid, token]
            and row
            and (
                "state" not in row
                or (
                    row.get("state") == "Rejected"
                    and row.get("recovery_request_id") == request_id
                )
            )
            and request_id.isdecimal()
            and 0 < int(request_id) < 2**64,
            "Unresolved write. Legacy retry needs the exact request_id from the daemon log.",
        )
    elif row:
        require(row.get("state") == "Prepared", "Existing invoice needs reconciliation")
    if pending:
        net = row["sats"]
        require(
            type(net) is int and 0 < net <= 2100000000000000,
            "Invalid legacy payout amount",
        )
    elif row:
        require(row["sats"] == net, "Existing payout amount mismatch")
    evidence = [
        d["order"]
        for name, d in state["history"]
        if name == "order.take-sell"
        and d.get("order_id") == oid
        and d.get("trade_pubkey") == key
        and d.get("next_step") == "add_invoice"
        and d.get("order")
    ]
    rejection = None
    if pending or not evidence:
        messages = messages_for(read(Action("message.list", oid)), oid, key, node_key)
        evidence.extend(
            m["payload"]["order"]
            for m in messages
            if m["next_step"] == "add_invoice" and m["payload"].get("order")
        )
        if pending:
            matched = [m for m in messages if m["request_id"] == request_id]
            require(
                len(matched) == 1
                and matched[0]["action"] == "cant-do"
                and matched[0]["payload"].get("kind") == "cant_do"
                and matched[0]["payload"].get("reason") == "invalid_invoice",
                "No unique correlated invalid_invoice refusal",
            )
            rejection = int(matched[0]["created_at_unix"])
    require(
        evidence
        and all(o["id"] == oid and int(o["sats_amount"]) == net for o in evidence),
        "Missing AddInvoice or net amount differs from node fee policy",
    )
    return dict(
        oid=oid,
        sats=net,
        fee=fee,
        window=window,
        ceiling=ceiling,
        previous=row,
        rejection=rejection,
        deadline=time.monotonic() + 60,
    )


# Never serialize a request, invoice, exception, hash or wallet identifier.
def invoice_event(path, stage):
    require(
        stage
        in {
            "review",
            "prepared",
            "validated",
            "publishing",
            "acknowledged",
            "interrupted",
            "cltv-limit",
            "expiry",
            "hash-or-amount",
            "invalid-invoice",
            "refused",
            "not-published",
            "uncertain",
        },
        "Invalid diagnostic",
    )
    try:
        fd = os.open(
            path.with_suffix(".diagnostics"),
            os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(fd, "a") as out:
            out.write(f"{int(time.time())} invoice {stage}\n")
            out.flush()
            os.fsync(out.fileno())
    except OSError:
        # Diagnostics must not change publication or journal state.
        logging.getLogger(__name__).warning("Mostro invoice diagnostic unavailable")
