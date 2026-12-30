import hashlib
import json
import re
from dataclasses import dataclass
from uuid import UUID

from .config import require
from .model import envelope

# Canonical v0.17.1 descriptors from mostro-cli --output json schema.
PINS = {
    "bond.add-invoice": "03a66cf0aae96bf6c2d66a0ebf5ade6100fccb2275707a2b795bb038f6c42084",
    "dispute.open": "c8fa7a129953682538a1069061b0c34de012b7dc39befc7927701852cc090b44",
    "identity.init": "0738268082e99bde841faba25536ee06a9d63d1c1beb93b1541411c17647c150",
    "identity.show": "f811c64c5ba084fe3669220d459d62d380a4d5fc66ea323678d43d43b78f19c4",
    "message.list": "e3d499abeec9bdcf1c371bf27c52c5e900a470ec22165a3ffc20fba30de907ed",
    "order.add-invoice": "d7b923ce8d80672ca2d1757bb0755953cb564b56b122d1189e817e1b2e2b8b87",
    "order.cancel": "94c6e792e31abcc9b0e32cd87e6698ba6d9991f1e3b2e1a057887218be8ff524",
    "order.chat": "bc1506c96782c81ffbbe7f87a41c4e98de5c19a5cfa34a0c55658f19f31d53d4",
    "order.fiat-sent": "7f5cee14aca57e1a4032c321d59ea353e440ba6cbd61146398ee6c1f049a5048",
    "order.info": "1e4f1382e17128c0ceb430fc6d29e70d2429a290d5a25a49b6289a3295c5a588",
    "order.mine": "3948d9c5a476f0c56094b1bb269277000fd85869411800c4fc2be505d4947475",
    "order.new": "1582847e69d35f102c3b2ac0f32a1cf0824e6699abc4b283ee9109f7d0cb541a",
    "order.rate": "5503767634e091e038522a74a4ef7d7431f990a549d91b3e590a5c2fbf39dc61",
    "order.release": "f25df2c9c2912422bdbc1df37ac0a350d1078c51cfb486f2187f8022dd9308dd",
    "order.sync": "cb2e61632bbc33373a9a56922530ac8a1a8831ace18656096b7093ea29e0d8f6",
    "order.take-buy": "6ebb2749ab13bbcf81426fe940da2d6397dda271a00078573c86c21aa64ef939",
    "order.take-sell": "84d81d3069fae42950b6279e1533aaa89e2c0d9e3b95b0d8e99c64512087668f",
}

LOCAL = ("identity.init", "identity.show", "order.mine")
READ = ("order.info", "message.list", "order.chat")
STEPS = (
    "order.take-buy",
    "order.take-sell",
    "order.cancel",
    "order.fiat-sent",
    "order.release",
    "dispute.open",
)
INVOICE = ("order.add-invoice", "bond.add-invoice")


def verify(raw):
    commands = envelope(raw, "schema")["data"]["commands"]
    relevant = [c for c in commands if c["name"] in PINS]
    require(
        len(relevant) == len(PINS)
        and {
            c["name"]: hashlib.sha256(
                json.dumps(c, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            for c in relevant
        }
        == PINS,
        "Unsupported trading schema",
    )


@dataclass(frozen=True)
class Action:
    name: str
    order: str = ""
    side: str = ""
    currency: str = ""
    amount: int = 0
    method: str = ""
    value: str = ""
    intent: str = ""
    extra: tuple = ()
    premium: int = 0
    amount_max: int = 0
    sats: int = 0
    expiration_days: int = 0
    historical: bool = False

    @property
    def writes(self):
        return self.name not in LOCAL + READ or (
            self.name == "order.chat" and bool(self.value)
        )

    def arguments(self):
        require(self.name in PINS, "Command denied")
        if self.intent:
            require(
                self.name in ("order.new", "order.chat")
                and str(UUID(self.intent)) == self.intent,
                "Invalid intent",
            )
        args = ["--output", "json", *self.name.split(".")]
        if self.name == "order.new":
            require(
                self.side in ("buy", "sell")
                and re.fullmatch("[A-Z]{3}", self.currency)
                and type(self.amount) is int
                and 0 < self.amount <= 1000000
                and type(self.premium) is int
                and -50 <= self.premium <= 50
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ,.()+/-]{0,63}", self.method),
                "Invalid fiat terms",
            )
            args += [
                "--side",
                self.side,
                "--currency",
                self.currency,
                "--fiat-amount",
                str(self.amount),
                "--payment-method",
                self.method,
            ]
            require(
                type(self.amount_max) is int
                and (self.amount_max == 0 or self.amount < self.amount_max <= 1000000)
                and type(self.sats) is int
                and 0 <= self.sats <= 2100000000000000
                and type(self.expiration_days) is int
                and 0 <= self.expiration_days <= 365
                and not (self.amount_max and self.sats)
                and not (self.sats and self.premium),
                "Invalid range, price or expiration",
            )
            if self.amount_max:
                args += ["--fiat-amount-max", str(self.amount_max)]
            if self.sats:
                args += ["--sats", str(self.sats)]
            if self.expiration_days:
                args += ["--expiration-days", str(self.expiration_days)]
            if self.premium:
                args += [f"--premium={self.premium}"]
        elif self.name not in (*LOCAL, "order.sync"):
            require(str(UUID(self.order)) == self.order, "Invalid order ID")
            args += ["--order", self.order]
            if self.name in ("order.take-buy", "order.take-sell"):
                require(
                    type(self.amount) is int and 0 <= self.amount <= 1000000,
                    "Invalid take amount",
                )
                if self.amount:
                    args += ["--amount", str(self.amount)]
            if self.name in INVOICE:
                require(
                    re.fullmatch("ln(?:tb|bc)[0-9a-z]{50,8100}", self.value),
                    "Invalid test invoice",
                )
                args += ["--invoice", "-"]
            elif self.name == "order.rate":
                require(re.fullmatch("[1-5]", self.value), "Rating must be 1–5")
                args += ["--rating", self.value]
            elif self.name == "order.chat" and self.value:
                require(
                    self.value.isprintable()
                    and len(self.value) <= 500
                    and len(self.value.encode("utf-8")) <= 4096,
                    "Invalid message",
                )
                args += ["--message-stdin"]
            else:
                require(self.name in STEPS + READ, "Command denied")
        if self.extra:
            require(self.name == "order.info" and len(self.extra) <= 9, "Invalid batch")
            for oid in self.extra:
                require(str(UUID(oid)) == oid, "Invalid order ID")
                args += ["--order", oid]
        if self.name == "message.list":
            args += ["--since", "10080" if self.historical else "1440"]
        if self.writes and self.name != "order.sync":
            args += ["--yes"]
        return tuple(args)

    def token(self):
        # Both take directions share one reservation. A different invoice cannot silently replace a previous one.
        if self.name in INVOICE:
            # Preserve the 0.0.3a1 digest even before the invoice exists.
            key = (
                "--output",
                "json",
                *self.name.split("."),
                "--order",
                self.order,
                "--invoice",
                "-",
                "--yes",
            )
        elif self.name == "order.chat" and self.value:
            key = tuple(
                part
                for arg in self.arguments()
                for part in (
                    ("--message", self.value) if arg == "--message-stdin" else (arg,)
                )
            )
        else:
            key = self.arguments()
        if self.intent:
            key = (self.name, self.intent)
        if self.name.startswith("order.take-"):
            key = ("take", self.order)
        return hashlib.sha256(json.dumps(key).encode()).hexdigest()
