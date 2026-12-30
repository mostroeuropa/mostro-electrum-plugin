"""Conservative recovery of authenticated cancellation messages."""

import re
from time import time


def cancellation_evidence(data, oid, trade_pubkey, node_pubkey):
    """Return cancellation evidence, never payment authorization."""
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("messages"), list)
        or len(data["messages"]) > 200
        or data.get("node_pubkey") != node_pubkey
        or data.get("truncated") is not False
        or data.get("keys_not_read") != "0"
        or not re.fullmatch(r"[0-9a-f]{64}", trade_pubkey or "")
    ):
        return None

    records = []
    seen = {}
    for msg in data.get("messages", []):
        if not isinstance(msg, dict):
            return None
        if msg.get("order_id") != oid or msg.get("trade_pubkey") != trade_pubkey:
            continue

        event_id = msg.get("event_id", "")
        timestamp = msg.get("created_at_unix", "")

        if (
            not isinstance(event_id, str)
            or not re.fullmatch(r"[0-9a-f]{64}", event_id)
            or not isinstance(timestamp, str)
            or not timestamp.isascii()
            or not timestamp.isdecimal()
            or len(timestamp) > 12
        ):
            return None

        timestamp = int(timestamp)
        if not 0 < timestamp <= int(time()) + 300:
            return None

        if event_id in seen and seen[event_id] != msg:
            return None
        seen[event_id] = msg
        records.append((timestamp, msg))

    if not records:
        return None

    latest = max(t for t, _ in records)
    newest = [m for t, m in records if t == latest]

    if any(m.get("action") != "canceled" for m in newest):
        return None

    return {
        "order_id": oid,
        "trade_pubkey": trade_pubkey,
        "event_id": newest[0]["event_id"],
        "created_at_unix": str(latest),
        "action": "canceled",
    }


def historical_view(row, local, evidence):
    """Project historical evidence without changing the source snapshot."""
    if (
        not row.get("verified")
        and evidence
        and evidence.get("action") == "canceled"
        and evidence.get("order_id") == local.get("id")
        and evidence.get("trade_pubkey") == local.get("trade_pubkey")
        and re.fullmatch(r"[0-9a-f]{64}", local.get("trade_pubkey") or "")
        and row.get("status")
        not in {
            "success",
            "completed-by-admin",
            "settled-by-admin",
        }
    ):
        return dict(
            row,
            status="canceled",
            verified=False,
            step=None,
            historical_evidence=True,
        )
    return row
