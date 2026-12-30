import json
import logging
import os
import re
import selectors
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from decimal import Decimal

from .config import Problem, guard, legacy, require, resource_bytes
from .model import check_schema, parse_orders, unique
from .protocol import INVOICE, Action

VERSION = ("--version",)
NODE_INFO = ("--output", "json", "node", "info")
NODE_WATCH = ("--output", "json", "node", "watch")
SCHEMA = ("--output", "json", "schema")
LIST = ("--output", "json", "order", "list", "--status", "pending")
LIMIT = 2 * 1024 * 1024


def diagnostic(code, stderr):
    data = stderr.lower()
    for category, markers in (
        ("TLS", (b"tls", b"certificate")),
        ("WebSocket", (b"websocket", b"handshake")),
        (
            "Relay unreachable",
            (b"connection refused", b"dns", b"unreachable", b"failed to connect"),
        ),
        ("Configuration", (b"config", b"invalid argument")),
    ):
        if any(marker in data for marker in markers):
            return f"Backend failed (exit {code}): {category}"
    return f"Backend failed (exit {code})"


class Reconciled(Problem):
    """Verified recovery persisted successfully."""


class NotPublished(Problem):
    """CLI explicitly attested no publication or persistence."""


CODES = (
    "counterparty_unknown",
    "store_unreadable",
    "invalid_arguments",
    "output_not_supported",
    "configuration_missing",
    "configuration_invalid",
    "relay_connection_failed",
    "relay_read_failed",
    "read_timeout",
    "read_limit_exceeded",
    "internal_error",
    "identity_missing",
    "identity_unreadable",
    "protocol_unsupported",
    "pow_required",
    "request_rejected",
    "node_refused",
    "order_declined",
    "store_unwritable",
    "order_unknown",
    "reply_timeout",
    "reply_malformed",
)
REASONS = (
    "invalid_signature",
    "invalid_trade_index",
    "invalid_amount",
    "invalid_invoice",
    "invalid_payment_request",
    "invalid_peer",
    "invalid_rating",
    "invalid_text_message",
    "invalid_order_kind",
    "invalid_order_status",
    "invalid_pubkey",
    "invalid_parameters",
    "invalid_payload",
    "order_already_canceled",
    "cant_create_user",
    "is_not_your_order",
    "not_allowed_by_status",
    "out_of_range_fiat_amount",
    "out_of_range_sats_amount",
    "price_too_stale",
    "is_not_your_dispute",
    "dispute_taken_by_admin",
    "not_authorized",
    "dispute_creation_error",
    "not_found",
    "invalid_dispute_status",
    "invalid_action",
    "pending_order_exists",
    "invalid_fiat_currency",
    "too_many_requests",
    "invalid_cashu_token",
    "cashu_mint_unavailable",
    "invalid_mint_url",
    "cashu_escrow_not_locked",
    "cashu_signature_missing",
    "maintenance_mode",
    "invalid_payment_hash",
    "payer_not_declared",
    "reputation_identity_required",
    "not_eligible_for_reputation_export",
    "reputation_bound_to_other_identity",
    "invalid_reputation_rebind",
    "invalid_reputation_attestation",
    "untrusted_reputation_issuer",
    "expired_reputation_attestation",
    "reputation_identity_mismatch",
    "reputation_already_imported",
    "unknown",
)


class Refused(Problem):
    """Pinned CLI verified the request ID of the daemon refusal."""


def safe_reason(value):
    return value if value in REASONS else "unspecified"


class ChatUncertain(Problem):
    pass


def cli_failure(action, out, exit_code, stderr):
    try:
        reply = json.loads(out, object_pairs_hook=unique)
    except ValueError:
        reply = None
    if (
        not isinstance(reply, dict)
        or reply.get("schema_version") != "1"
        or reply.get("command") != action.name
    ):
        raise Problem(diagnostic(exit_code, stderr))
    meta = reply.get("meta") or {}
    error = reply.get("error") or {}
    if not isinstance(meta, dict) or not isinstance(error, dict):
        raise Problem(diagnostic(exit_code, stderr))
    code = error.get("code")
    if action.name == "order.chat" and action.writes:
        if reply.get("status") == "uncertain" and meta.get("publication") == "unknown":
            failure = ChatUncertain(
                "Chat delivery unknown. Check history. No automatic retry."
            )
            failure.data = reply.get("data")
            raise failure
        if (
            reply.get("status") == "error"
            and reply.get("data") is None
            and meta.get("publication") in ("not_attempted", "not_applicable")
        ):
            raise NotPublished(
                "Chat not sent • "
                + (code if code in CODES else "relay or peer unavailable")
            )
    if code not in CODES:
        raise Problem(diagnostic(exit_code, stderr))
    message = f"{action.name} • {code} (exit {exit_code})"
    if error.get("reason") or code == "node_refused":
        message += " • " + safe_reason(error.get("reason"))
    if (
        reply.get("status") == "error"
        and reply.get("data") is None
        and "data" in reply
        and reply.get("warnings") == []
    ):
        if meta.get("persistence") == "not_attempted":
            if (
                meta.get("publication") == "not_attempted"
                and meta.get("daemon_acceptance") in ("not_applicable", "unknown")
                and code != "node_refused"
            ):
                raise NotPublished(message)
            if (
                exit_code == 1
                and code == "node_refused"
                and meta.get("publication") == "published"
                and meta.get("daemon_acceptance") == "rejected"
            ):
                raise Refused(message)
    raise Problem(message + (" • uncertain" if action.writes else ""))


class WatchFrames:
    def __init__(self, changed):
        self.changed = changed
        self.pending = b""

    def feed(self, chunk):
        *lines, self.pending = (self.pending + chunk).split(b"\n")
        require(len(self.pending) <= 7, "Oversized watch frame")
        for line in lines:
            require(line in (b"ping", b"changed"), "Invalid watch frame")
            if line == b"changed":
                self.changed.set()
        return bool(lines)


def run(cfg, args, profile, cancel, fd, timeout=25, *, changed=None, chat_scope=None):
    require(not cancel.is_set(), "Cancelled")
    source = subprocess.DEVNULL
    action = args if type(args) is Action else None
    if action is not None:
        command = args.arguments()
        if args.name in INVOICE or (args.name == "order.chat" and args.writes):
            source = os.memfd_create("mostro")
            try:
                payload = (args.value + ("\n" if args.name in INVOICE else "")).encode(
                    "utf-8"
                )
                require(os.write(source, payload) == len(payload), "Incomplete stdin")
                os.lseek(source, 0, 0)
            except BaseException:
                os.close(source)
                raise
        args = command
    else:
        require(
            (
                args in (VERSION, SCHEMA, LIST, NODE_INFO, NODE_WATCH)
                or valid_watch(args)
            ),
            "Command denied",
        )
    env = {
        "HOME": profile,
        "MCLI_DIR": profile,
        "MOSTRO_PUBKEY": cfg.key,
        "RELAYS": cfg.relays,
        "TRANSPORT": "nip44",
    }
    if chat_scope is not None:
        env["MOSTRO_CHAT_SCOPE"] = chat_scope
    if changed is not None:
        if args == NODE_WATCH:
            env["MOSTRO_PUBLIC_STREAM"] = "1"
        else:
            require(valid_watch(args) and args[-1] == "600", "Invalid stream command")
            env["MOSTRO_PRIVATE_STREAM"] = "2"
        frames = WatchFrames(changed) if args == NODE_WATCH else changed
    end = time.monotonic() + timeout
    try:
        started = time.monotonic()
        process = subprocess.Popen(
            [cfg.binary, *args],
            executable=f"/proc/self/fd/{fd}",
            pass_fds=(fd,),
            cwd=profile,
            env=env,
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
    except OSError as exc:
        raise Problem("Backend launch failed") from exc
    finally:
        if source != subprocess.DEVNULL:
            os.close(source)
    with process as proc, selectors.DefaultSelector() as streams:
        logging.getLogger(__name__).info(
            "Mostro PERF spawn %.1f ms", (time.monotonic() - started) * 1000
        )
        try:
            out = bytearray()
            errors = bytearray()
            remaining = LIMIT
            for stream in (proc.stdout, proc.stderr):
                streams.register(stream, selectors.EVENT_READ)
            while streams.get_map() or proc.poll() is None:
                require(not cancel.is_set(), "Cancelled")
                require(time.monotonic() < end, "Backend timeout")
                # Both pipes can close just before exit. An empty selector
                # would sleep the full cancellation interval on every race.
                if not streams.get_map():
                    try:
                        proc.wait(timeout=0.05)
                    except subprocess.TimeoutExpired:
                        pass
                    continue
                for key, _ in streams.select(0.1):
                    chunk = os.read(key.fd, 65536)
                    remaining -= len(chunk)
                    require(remaining >= 0, "Backend output too large")
                    if not chunk:
                        streams.unregister(key.fileobj)
                    elif key.fileobj is proc.stdout:
                        if changed is None:
                            out.extend(chunk)
                        elif frames.feed(chunk):
                            end = time.monotonic() + timeout
                    else:
                        errors.extend(chunk[: 8192 - len(errors)])
            if proc.returncode in (1, 2) and action:
                cli_failure(action, out, proc.returncode, errors)
            require(
                proc.returncode == 0,
                diagnostic(proc.returncode, errors),
            )
            return out.decode("utf-8")
        finally:
            if proc.poll() is None:
                proc.kill()


def refresh(cfg, directory, network, cancel):
    guard(network)
    if network == "mainnet" or cfg.binary == "embedded":
        selected_node(cfg, network)
    try:
        with (
            cfg.authorize(directory) as fd,
            tempfile.TemporaryDirectory(prefix="mostro-testnet4-") as profile,
        ):
            require(
                run(cfg, VERSION, profile, cancel, fd).strip() == "mostro-cli 0.17.1",
                "Expected mostro-cli 0.17.1",
            )
            check_schema(run(cfg, SCHEMA, profile, cancel, fd))
            return parse_orders(
                run(cfg, LIST, profile, cancel, fd), cfg.key, len(cfg.relays.split(","))
            )
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise Problem("Invalid backend JSON/schema") from exc
    except OSError as exc:
        raise Problem("Policy, executable or profile access failed") from exc


@dataclass(frozen=True)
class Node:
    peer: str
    fee: Decimal
    window: int
    ceiling: int | None
    minimum: int
    maximum: int
    expires: float = field(compare=False)

    def same_terms(self, other):
        return self == other


_nodes = {}


def parse_node(tags, network, created, *, manual_ceiling=0):
    guard(network)
    require(
        tags.get("lnd_networks") == network and tags.get("network", network) == network,
        "Mostro network mismatch",
    )
    require(time.time() - 3600 <= created <= time.time() + 60, "Stale node information")
    require(tags.get("maintenance_mode", "false") == "false", "Node under maintenance")
    peer = tags.get("lnd_node_pubkey", "")
    require(re.fullmatch("0[23][a-f0-9]{64}", peer), "Invalid Lightning node")
    fee = tags.get("fee", "")
    require(re.fullmatch(r"0(?:[.]\d{1,12})?", fee), "Invalid node fee")
    minimum = int(tags["min_order_amount"])
    maximum = int(tags["max_order_amount"])
    window = int(tags["invoice_expiration_window"])
    require(
        type(manual_ceiling) is int and 0 <= manual_ceiling <= 2016,
        "Invalid manual CLTV limit",
    )
    ceiling = (
        int(tags["max_final_cltv_expiry_delta"])
        if "max_final_cltv_expiry_delta" in tags
        else manual_ceiling or None
    )
    require(
        0 < minimum <= maximum <= 2100000000000000
        and 0 < window <= 86400
        and (ceiling is None or 0 < ceiling <= 2016),
        "Invalid node limits",
    )
    return Node(
        peer, Decimal(fee), window, ceiling, minimum, maximum, time.monotonic() + 300
    )


def selected_node(cfg, network):
    guard(network)
    if legacy(cfg, network):
        return None
    require(cfg.binary == "embedded", "Testnet4 only for external CLI")
    node = _nodes.get((cfg, network))
    require(node and node.expires > time.monotonic(), "Refresh and verify Mostro node")
    return node


def node_info(cfg, directory, network, cancel, *, probe=False):

    guard(network)

    try:
        with (
            cfg.authorize(directory) as fd,
            tempfile.TemporaryDirectory(prefix="mostro-node-info-") as profile,
        ):
            reply = json.loads(
                run(cfg, NODE_INFO, profile, cancel, fd, timeout=8 if probe else 25),
                object_pairs_hook=unique,
            )

        require(reply["schema_version"] == "1", "Invalid node schema")
        require(reply["command"] == "node.info", "Invalid node response")
        require(reply["status"] == "ok", "Node information unavailable")
        require(reply["error"] is None, "Node information error")
        require(reply["warnings"] == [], "Node information incomplete")

        data = reply["data"]
        require(data["pubkey"] == cfg.key, "Unexpected node identity")

        created = data["created_at"]
        require(type(created) is int, "Invalid node timestamp")
        require(
            0 <= created <= time.time() + 300,
            "Invalid node timestamp",
        )

        tags = data["tags"]
        require(tags.get("protocol_version") == "2", "Unsupported protocol")

        raw = tags.get("fiat_currencies_accepted")
        require(isinstance(raw, str), "Node currencies unavailable")
        require(len(raw) <= 4096, "Currency list too large")

        if not raw.strip():
            codes = json.loads(resource_bytes("fiat_currencies.json"))
        else:
            codes = [code.strip().upper() for code in raw.split(",")]

        require(
            bool(codes)
            and all(
                isinstance(code, str)
                and len(code) == 3
                and code.isascii()
                and code.isalpha()
                and code.isupper()
                for code in codes
            ),
            "Invalid node currency list",
        )

        if not legacy(cfg, network):
            node = parse_node(tags, network, created)
            if not probe:
                _nodes[cfg, network] = node
        return sorted(set(codes))

    except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
        raise Problem("Invalid node information") from exc


def valid_watch(args):
    from uuid import UUID

    if not isinstance(args, tuple) or len(args) != 10:
        return False
    if args[:5] != ("--output", "json", "order", "watch", "--order"):
        return False
    try:
        if str(UUID(args[5])) != args[5]:
            return False
    except (ValueError, TypeError, AttributeError):
        return False
    if args[6:8] == ("--since", "1"):
        return len(args) == 10 and args[8] == "--timeout" and args[9] in ("15", "600")
    if args[6] != "--after" or args[8:] != ("--timeout", "15"):
        return False
    import re

    cursor = args[7]
    return bool(
        isinstance(cursor, str)
        and len(cursor) <= 13020
        and re.fullmatch(
            r"(?:0|[1-9][0-9]{0,19})(?::[0-9a-f]{64}(?:,[0-9a-f]{64}){0,199})?", cursor
        )
        and int(cursor.split(":")[0]) < 2**64
    )
