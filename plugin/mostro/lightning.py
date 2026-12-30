"""Wallet-owned Lightning payments. Only Electrum may resolve an HTLC."""

import asyncio
import fcntl
import time
from contextlib import nullcontext
from uuid import UUID

from electrum import constants
from electrum.bolt11 import decode_bolt11_invoice
from electrum.invoices import PR_FAILED, PR_INFLIGHT, PR_PAID, PR_UNPAID, Invoice
from electrum.lnutil import (
    LOCAL,
    MIN_FINAL_CLTV_DELTA_ACCEPTED,
    MIN_FINAL_CLTV_DELTA_BUFFER_INVOICE,
    RECEIVED,
    SENT,
    PaymentFeeBudget,
)
from electrum.util import get_asyncio_loop

from .config import Problem, guard, require
from .recovery import active, invoice_event, mark, records, store_rows

PEER = "03b1d25b536fbefd0083defabeb1794cbc8b65197303620b230c8d42172cbd4dcd"


def worker(wallet):
    guard(constants.net.NET_NAME)
    ln = wallet.lnworker
    require(ln is not None, "Lightning unavailable")
    return ln


def capacity(wallet):
    ln = worker(wallet)
    channels = list(ln.channels.values())
    active = [c for c in channels if c.is_open() and c.is_active()]
    return (
        len(active),
        len(channels),
        int(ln.num_sats_can_send()),
        int(ln.num_sats_can_receive()),
    )


def validate(bolt, sats, peer=None):
    guard(constants.net.NET_NAME)
    require(
        type(sats) is int
        and sats > 0
        and bolt.startswith("lnbc" if constants.net.NET_NAME == "mainnet" else "lntb"),
        "Expected network invoice and positive sats",
    )
    decoded = decode_bolt11_invoice(bolt, net=constants.net)
    require(
        not decoded.is_expired() and decoded.get_amount_msat() == sats * 1000,
        "Expired or incorrect invoice amount",
    )
    require(
        decoded.pubkey.serialize().hex() == (peer or PEER), "Unexpected Lightning payee"
    )
    return Invoice.from_bech32(bolt)


def pending(ln, h):
    if hasattr(ln, "has_unresolved_sent_htlcs"):
        return ln.has_unresolved_sent_htlcs(h)
    # 4.8.1 lacks the LNWallet helper introduced in 4.9.
    return any(
        direction == SENT
        and item.payment_hash == h
        and not channel.hm.is_htlc_irrevocably_removed_yet(
            htlc_proposer=LOCAL, htlc_id=item.htlc_id
        )
        for channel in ln.channels.values()
        if not channel.is_redeemed()
        for direction, item in channel.hm.all_htlcs_ever()
    )


def status(ln, row, wallet=None):
    h = bytes.fromhex(row["hash"])
    incoming = row["role"] in ("Buyer", "Bond payout")
    direction = RECEIVED if incoming else SENT
    if not incoming and pending(ln, h):
        return "HTLC pending"
    info = ln.get_payment_info(h, direction=direction)
    if info and info.amount_msat != row["sats"] * 1000:
        return "Amount mismatch"
    if info and info.status == PR_PAID:
        if incoming and hasattr(ln, "get_payments"):
            received = sum(
                x.htlc.amount_msat
                for x in ln.get_payments(status="settled").get(h, [])
                if x.direction == RECEIVED
            )
            if received != row["sats"] * 1000:
                return "Verify settled payout"
        if not incoming and hasattr(ln, "get_payments"):
            settled = ln.get_payments(status="settled").get(h)
            if settled:
                _, _, fee, _ = ln.get_payment_value(info, settled)
                if fee is not None:
                    return f"Paid (fee {fee} msat)"
        return "Paid"
    if (info and info.status == PR_INFLIGHT) or (
        not incoming and h.hex() in ln.inflight_payments
    ):
        return "IN_FLIGHT"
    if info and info.status == PR_FAILED:
        return "Failed"
    if incoming and wallet is not None and row.get("state") == "Awaiting payout":
        if not info or info.status != PR_UNPAID:
            return "Payout unverified"
        request = wallet.get_request(row["hash"])
        if (
            not request
            or request.rhash != row["hash"]
            or request.get_amount_msat() != row["sats"] * 1000
        ):
            return "Payout unverified"
        if ln.get_payments(status="inflight").get(h):
            return "HTLC pending"
        if ln.get_payments(status="settled").get(h):
            return "Verify settled payout"
        if request.has_expired():
            return "Invoice expired • verify payout"
    if incoming and row.get("state"):
        return row["state"]
    return "Unverified legacy payout" if incoming else "Uncertain"


def reserve(path, oid, role, sats, h, *, locked=False):
    require(
        str(UUID(oid)) == oid and role in ("Buyer", "Bond payout", "Bond", "Escrow"),
        "Invalid payment reference",
    )
    with nullcontext() if locked else path.with_suffix(".lock").open("a") as lock:
        if not locked:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rows = records(path)
        require(
            all(row["hash"] != h for row in rows) and active(rows, oid, role) is None,
            "Duplicate or unresolved payment",
        )
        row = dict(id=oid, role=role, sats=sats, hash=h)
        if role in ("Buyer", "Bond payout"):
            row["state"] = "Prepared"
        rows.append(row)
        store_rows(path, rows)


def check_buyer_bolt(bolt, key, sats, window, ceiling):
    guard(constants.net.NET_NAME)
    require(
        bolt.startswith("lnbc" if constants.net.NET_NAME == "mainnet" else "lntb"),
        "network invoice required",
    )
    decoded = decode_bolt11_invoice(bolt, net=constants.net)
    require(
        decoded.paymenthash.hex() == key and decoded.get_amount_msat() == sats * 1000,
        "Incorrect invoice hash or net amount",
    )
    require(
        decoded.date + decoded.get_expiry() >= time.time() + window + 120,
        "Insufficient remaining invoice lifetime",
    )
    require(
        ceiling is None or decoded.get_min_final_cltv_delta() <= ceiling,
        "Invoice CLTV exceeds node limit",
    )


def check_previous(wallet, row, rejection):
    ln = worker(wallet)
    h = bytes.fromhex(row["hash"])
    req = wallet.get_request(row["hash"])
    info = ln.get_payment_info(h, direction=RECEIVED)
    require(
        req
        and req.rhash == row["hash"]
        and req.get_amount_msat() == row["sats"] * 1000
        and info
        and info.amount_msat == req.get_amount_msat()
        and info.status == PR_UNPAID
        and not ln.get_payments(status="inflight").get(h)
        and not ln.get_payments(status="settled").get(h),
        "Cannot establish unpaid local request",
    )
    if rejection is not None:
        require(
            0 <= rejection - req.time <= 60,
            "Refusal does not match original request time",
        )
    return req


def buyer(
    wallet, path, oid, sats, role="Buyer", *, window=3600, ceiling=144, locked=False
):
    require(role in ("Buyer", "Bond payout"), "Invalid payout type")
    worker(wallet)
    cltv = MIN_FINAL_CLTV_DELTA_ACCEPTED + MIN_FINAL_CLTV_DELTA_BUFFER_INVOICE
    require(
        ceiling is None or cltv <= ceiling,
        f"Electrum CLTV {cltv} exceeds node policy {ceiling}. Verify daemon max_final_cltv_expiry_delta.",
    )
    require(sats > 0 and capacity(wallet)[3] >= sats, "Insufficient inbound liquidity")
    history = records(path)
    for previous in history:
        if (
            previous["id"] == oid
            and previous["role"] == role
            and previous.get("state") in ("Rejected", "Superseded")
        ):
            check_previous(wallet, previous, None)
    row = active(history, oid, role)
    if row:
        require(
            row.get("state") == "Prepared" and row["sats"] == sats,
            "Existing payout needs reconciliation",
        )
        req = check_previous(wallet, row, None)
        if req.time + req.exp < time.time() + window + 120:
            mark(path, oid, row["hash"], "Superseded", role)
            row = None
    if not row:
        key = wallet.create_request(
            sats, "Mostro " + constants.net.NET_NAME.capitalize(), window + 3600, None
        )
        req = wallet.get_request(key)
        require(
            req.rhash == key and req.get_amount_msat() == sats * 1000,
            "Invalid buyer request",
        )
        reserve(path, oid, role, sats, key, locked=locked)
    invoice_event(path, "prepared")
    bolt = wallet.get_bolt11_invoice(req)
    try:
        check_buyer_bolt(bolt, req.rhash, sats, window, ceiling)
    except Problem as exc:
        reason = {
            "Invoice CLTV exceeds node limit": "cltv-limit",
            "Insufficient remaining invoice lifetime": "expiry",
            "Incorrect invoice hash or net amount": "hash-or-amount",
        }.get(str(exc), "invalid-invoice")
        invoice_event(path, reason)
        raise
    return bolt


def quote(wallet, config, bolt, sats, peer=None):
    invoice = validate(bolt, sats, peer)
    ln = worker(wallet)
    h = bytes.fromhex(invoice.rhash)
    require(
        not pending(ln, h)
        and not ln.get_payment_info(h, direction=SENT)
        and invoice.rhash not in ln.inflight_payments,
        "Known payment hash",
    )
    budget = PaymentFeeBudget.from_invoice_amount(
        invoice_amount_msat=sats * 1000, config=config
    )
    active, _, outbound, _ = capacity(wallet)
    require(
        active and outbound * 1000 >= sats * 1000 + budget.fee_msat,
        "Insufficient outbound liquidity",
    )
    return invoice, budget


def pay(wallet, path, oid, role, sats, invoice, budget, peer=None):
    ln = worker(wallet)
    require(role in ("Bond", "Escrow"), "Invalid purpose")
    validate(invoice.lightning_invoice, sats, peer)
    loop = get_asyncio_loop()
    require(loop.is_running(), "Electrum offline")
    reserve(path, oid, role, sats, invoice.rhash)
    # Electrum owns the task even after plugin unload. Never retry on exception.
    return asyncio.run_coroutine_threadsafe(
        ln.pay_invoice(invoice, budget=budget), loop
    )
