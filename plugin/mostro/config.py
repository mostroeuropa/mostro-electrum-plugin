import fcntl
import hashlib
import json
import os
import platform
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


def resource_bytes(name):
    """Read from the same authorized loader as this module, including Electrum 4.9."""
    return __loader__.get_data(str(Path(__file__).parent / name))


class Problem(Exception):
    """Only fixed, public messages may reach the UI."""


def require(condition, message="Invalid backend response"):
    if not condition:
        raise Problem(message)


def guard(network):
    require(network in ("mainnet", "testnet4"), "Unsupported Bitcoin network")


@dataclass(frozen=True)
class Settings:
    binary: str
    key: str
    relays: str
    interval: int
    cltv_limit: int = 0
    cltv_node: str = ""

    def validate(self):
        require(
            type(self.cltv_limit) is int
            and 0 <= self.cltv_limit <= 2016
            and (
                (self.cltv_limit == 0 and self.cltv_node == "")
                or (self.cltv_limit > 0 and self.cltv_node == self.key)
            ),
            "Invalid manual CLTV policy for selected node",
        )
        require(
            self.binary == "embedded"
            or (
                isinstance(self.binary, str)
                and self.binary.startswith("/")
                and re.fullmatch(r"[/a-zA-Z0-9_.+ -]{1,512}", self.binary)
                and Path(self.binary).name == "mostro-cli"
            ),
            "Select an absolute mostro-cli path",
        )
        require(
            isinstance(self.key, str)
            and re.fullmatch("[0-9a-f]{64}", self.key)
            and int(self.key, 16) > 0,
            "Expected a lowercase hex public key",
        )
        require(
            type(self.interval) is int
            and (self.interval == 0 or 30 <= self.interval <= 3600),
            "Use 0 or 30–3600 seconds",
        )
        require(
            isinstance(self.relays, str) and 0 < len(self.relays) <= 2048,
            "Invalid relays",
        )
        urls = self.relays.split(",")
        require(
            len(urls) <= 8 and len(set(urls)) == len(urls),
            "Use up to eight distinct relays",
        )
        for url in urls:
            m = re.fullmatch(
                r"wss://([a-z0-9.-]{1,253})(?::([0-9]{1,5}))?(/[a-zA-Z0-9_/-]*)?", url
            )
            require(
                m
                and 1 <= int(m[2] or 443) <= 65535
                and all(
                    re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s)
                    for s in m[1].split(".")
                ),
                "Use comma-separated wss:// relays without spaces",
            )

    @contextmanager
    def authorize(self, directory):
        self.validate()
        policy = Path(directory) / "mostro-testnet4.json"
        pin = None
        if self.binary != "embedded" or (
            self.key == DEV_KEY and self.relays == DEV_RELAY
        ):
            require(
                policy.is_file()
                and not policy.stat().st_mode & 0o022
                and policy.stat().st_size <= 4096,
                "Missing Testnet4 lab policy",
            )
            try:
                pin = json.loads(policy.read_bytes())
            except ValueError as exc:
                raise Problem("Invalid policy JSON") from exc
            require(
                isinstance(pin, dict)
                and pin.get("network") == "testnet4"
                and pin.get("pubkey") == self.key
                and pin.get("relays") == self.relays,
                "Lab endpoints do not match Testnet4 policy",
            )
        if self.binary == "embedded":
            require(
                platform.system() == "Linux"
                and platform.machine() == "x86_64"
                and hasattr(os, "memfd_create"),
                "Unsupported embedded backend platform",
            )

            binary = resource_bytes("bin/linux-x86_64/mostro-cli")
            checksum = (
                resource_bytes("bin/linux-x86_64/mostro-cli.sha256")
                .decode("ascii")
                .split()[0]
            )

            require(
                re.fullmatch("[0-9a-f]{64}", checksum)
                and hashlib.sha256(binary).hexdigest() == checksum
                and (pin is None or checksum == pin.get("sha256")),
                "Untrusted embedded backend checksum",
            )

            fd = os.memfd_create(
                "mostro-cli",
                os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING,
            )
            try:
                with os.fdopen(os.dup(fd), "wb") as target:
                    target.write(binary)

                os.fchmod(fd, 0o500)
                # Linux x86_64 UAPI (linux/fcntl.h). Some bundled Python
                # builds omit the symbolic constants. Require kernel readback.
                seals = 0x0008 | 0x0004 | 0x0002 | 0x0001
                fcntl.fcntl(fd, getattr(fcntl, "F_ADD_SEALS", 1033), seals)
                actual = fcntl.fcntl(fd, getattr(fcntl, "F_GET_SEALS", 1034))
                require(actual & seals == seals, "Unsealed embedded backend")
                os.lseek(fd, 0, os.SEEK_SET)
                yield fd
            finally:
                os.close(fd)
            return

        path = Path(self.binary)
        require(
            path.is_file()
            and os.access(path, os.X_OK)
            and not path.stat().st_mode & 0o022,
            "Backend missing, not executable or writable by others",
        )
        with path.open("rb") as f:
            info = os.fstat(f.fileno())
            require(
                stat.S_ISREG(info.st_mode) and not info.st_mode & 0o022, "Unsafe binary"
            )
            require(
                hashlib.file_digest(f, "sha256").hexdigest() == pin.get("sha256"),
                "Untrusted backend checksum",
            )
            yield f.fileno()


# Public DEV defaults only. A local, checksum-bound policy is still mandatory.
DEV_KEY = "b4f15357d9825f812ce55644be74f59ef18279d5bcc8bfe1d89a0576865cdce6"
DEV_RELAY = "wss://relay-dev.shadowbip.com"

DEFAULT_RELAYS = (
    "wss://relay.shadowbip.com,wss://relay.mostro.network,wss://mostro-p2p.tech"
)


def normalize_key(value):
    from electrum.segwit_addr import Encoding, bech32_decode, convertbits

    value = value.strip()
    if value.lower().startswith("npub"):
        require(value.islower() or value.isupper(), "Mixed case npub")
    value = value.lower()
    if value.startswith("npub"):
        decoded = bech32_decode(value)
        require(
            decoded.hrp == "npub" and decoded.encoding == Encoding.BECH32,
            "Invalid npub checksum",
        )
        raw = convertbits(decoded.data, 5, 8, False)
        require(raw and len(raw) == 32, "Invalid npub length")
        value = bytes(raw).hex()
    require(re.fullmatch("[0-9a-f]{64}", value), "Expected npub or hex")
    prime = 2**256 - 2**32 - 977
    x = int(value, 16)
    require(
        0 < x < prime and pow((x**3 + 7) % prime, (prime - 1) // 2, prime) == 1,
        "Invalid Nostr public key",
    )
    return value


def legacy(cfg, network):
    return network == "testnet4" and cfg.key == DEV_KEY and cfg.relays == DEV_RELAY
