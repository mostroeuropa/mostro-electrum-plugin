"""Verified trade guidance. Presentation only, never authorizes actions."""

from .client import CANCELLED, DONE, actions


def guidance(row, fresh=True):
    if not row:
        return "select", "none", None

    if not fresh or not row.get("verified"):
        return "unverified", "node", None

    status = row.get("status")
    role = row.get("role")
    allowed = actions(row)

    if status in CANCELLED:
        return "cancelled", "none", None

    if status in DONE:
        return "completed", "none", None

    if role not in ("buyer", "seller"):
        return "unverified", "node", None

    if status == "pending":
        return "waiting_counterparty", "peer", None

    if status in ("waiting-maker-bond", "waiting-taker-bond"):
        if "Pay Bond" in allowed:
            return "pay_bond", "you", "Pay Bond"
        return "waiting_bond", "unknown", None

    if status == "waiting-buyer-invoice":
        if role == "buyer" and "order.add-invoice" in allowed:
            return "generate_invoice", "you", "order.add-invoice"
        return "waiting_invoice", "buyer", None

    if status == "waiting-payment":
        if role == "seller" and "Pay Escrow" in allowed:
            return "pay_escrow", "you", "Pay Escrow"
        return "waiting_escrow", "seller", None

    if status == "active":
        if role == "buyer" and "order.fiat-sent" in allowed:
            return "send_fiat", "you", "order.fiat-sent"
        return "waiting_fiat", "buyer", None

    if status == "fiat-sent":
        if role == "seller" and "order.release" in allowed:
            return "verify_fiat_release", "you", "order.release"
        return "waiting_release", "seller", None

    if status == "settled-hold-invoice":
        return "waiting_settlement", "node", None

    if status == "dispute":
        return "dispute", "node", None

    return "unknown", "unknown", None
