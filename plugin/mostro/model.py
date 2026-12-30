import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from .config import require

# Canonical command descriptor from v0.17.1, including input/output schemas.
CONTRACT = "987eb8bb7201b3310a8d2b0ca4ef1550180fe7667294d65ea3d4e1f9458c40d2"


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def envelope(raw, command):
    obj = json.loads(
        raw, object_pairs_hook=unique, parse_constant=lambda _: require(False)
    )
    require(obj["schema_version"] == "1", f"{command}: unsupported schema version")
    require(obj["command"] == command, f"{command}: response command mismatch")
    require(obj["status"] == "ok", f"{command}: backend status not OK")
    require(obj["error"] is None, f"{command}: backend returned an error")
    warnings = obj["warnings"]
    if warnings != []:
        allowed = {
            "orders_not_returned",
            "invalid_order_timestamp",
            "invalid_event_timestamp",
            "cleanup_incomplete",
            "local_status_stale",
            "trade_keys_limited",
        }
        codes = set()
        if isinstance(warnings, list):
            for warning in warnings:
                code = warning.get("code") if isinstance(warning, dict) else warning
                if isinstance(code, str) and code in allowed:
                    codes.add(code)
                else:
                    codes.add("unknown_warning")
        detail = ", ".join(sorted(codes)) or "unknown_warning"
        require(False, f"{command}: backend returned warnings ({detail})")
    return obj


def check_schema(raw):
    data = envelope(raw, "schema")["data"]
    require(
        data["schema_version"] == "1" and data["executable_version"] == "0.17.1",
        "Unsupported schema version",
    )
    commands = [c for c in data["commands"] if c["name"] == "order.list"]
    require(len(commands) == 1)
    descriptor = json.dumps(commands[0], sort_keys=True, separators=(",", ":")).encode()
    require(
        hashlib.sha256(descriptor).hexdigest() == CONTRACT,
        "Incompatible order.list schema",
    )


def number(s, signed=False):
    require(isinstance(s, str) and re.fullmatch(r"-?(0|[1-9][0-9]{0,18})", s))
    n = int(s)
    require((signed or n >= 0) and -(2**63) <= n < 2**63)
    return n


@dataclass(frozen=True)
class Order:
    side: str
    currency: str
    low: int
    high: int
    method: str
    premium: int
    sats: int
    created: str
    id: str

    def matches(self, side="", currency="", amount="", method=""):
        return (
            (not side or self.side == side)
            and self.currency.startswith(currency.upper())
            and (
                not amount
                or (
                    amount.isascii()
                    and amount.isdigit()
                    and len(amount) <= 19
                    and self.low <= int(amount) <= self.high
                )
            )
            and method.casefold() in self.method.casefold()
        )

    @classmethod
    def parse(cls, row):
        require(row["status"] == "pending" and row["side"] in ("buy", "sell"))
        require(str(UUID(row["id"])) == row["id"])
        require(re.fullmatch("[A-Z0-9]{2,12}", row["fiat_currency"]))
        method = row["payment_method"]
        require(
            isinstance(method, str)
            and 0 < len(method) <= 160
            and method.isprintable()
            and not any(c in method for c in "<>")
        )
        amount = number(row["fiat_amount"])
        lo, hi = row["fiat_amount_min"], row["fiat_amount_max"]
        if lo is None and hi is None:
            lo = hi = amount
        else:
            lo, hi = number(lo), number(hi)
        require(0 < lo <= hi)
        created = row["created_at"]
        require(
            isinstance(created, str)
            and created
            == datetime.fromtimestamp(number(row["created_at_unix"]), UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        )
        return cls(
            row["side"],
            row["fiat_currency"],
            lo,
            hi,
            method,
            number(row["premium_percent"], True),
            number(row["sats_amount"]),
            created,
            row["id"],
        )


def parse_orders(raw, key, count):
    obj = envelope(raw, "order.list")
    data = obj["data"]
    snap = obj["meta"]["snapshot"]
    require(
        snap["completion_policy"] == "all_relays_eose"
        and snap["configured_relays"] == snap["completed_relays"] == count,
        "Incomplete relay read",
    )
    require(
        data["node_pubkey"] == key
        and data["filters"] == {"side": None, "currency": None, "status": "pending"}
    )
    rows = data["orders"]
    require(isinstance(rows, list) and len(rows) <= 10000)
    orders = [Order.parse(r) for r in rows]
    require(len({o.id for o in orders}) == len(orders))
    return orders
