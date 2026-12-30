"""Select the actionable message without losing payment payloads."""

from .config import require


def select_message(messages, oid):
    matching = [m for m in messages if m["order_id"] == oid]
    if not matching:
        return {}

    if any("created_at_unix" in m for m in matching):
        require(
            all(
                isinstance(m.get("created_at_unix"), str)
                and m["created_at_unix"].isascii()
                and m["created_at_unix"].isdecimal()
                and len(m["created_at_unix"]) <= 12
                for m in matching
            ),
            "Invalid message time",
        )
        matching.sort(key=lambda m: int(m["created_at_unix"]))
        latest_time = int(matching[-1]["created_at_unix"])
        newest = [m for m in matching if int(m["created_at_unix"]) == latest_time]
        if any(
            m.get("next_step") in ("pay_hold_invoice", "pay_bond_invoice")
            for m in newest
        ):
            require(
                len(
                    {
                        (m.get("action"), m.get("next_step"), m.get("created_at"))
                        for m in newest
                    }
                )
                == 1,
                "Ambiguous payment step",
            )
        matching = newest
    latest = matching[-1]
    step = latest.get("next_step")

    if step not in ("pay_hold_invoice", "pay_bond_invoice"):
        return latest

    group = []
    for msg in reversed(matching):
        if (
            msg.get("created_at") != latest.get("created_at")
            or msg.get("action") != latest.get("action")
            or msg.get("next_step") != step
        ):
            break
        group.append(msg)

    candidates = [
        msg
        for msg in group
        if (msg.get("payload") or {}).get("kind") == "payment_request"
        and (msg.get("payload") or {}).get("invoice")
    ]

    if not candidates:
        return latest

    selected = candidates[0]
    require(
        all(msg["payload"] == selected["payload"] for msg in candidates),
        "Conflicting payment requests. Stop and reconcile.",
    )
    return selected
