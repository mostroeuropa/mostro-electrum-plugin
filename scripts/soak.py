"""Loopback-only sustained public relay test. Run as python -m scripts.soak."""

import json
import os
import tempfile
import time
from pathlib import Path
from threading import Event, Lock, Thread
from uuid import uuid4

from nostr_sdk import EventBuilder, Keys, Kind, Tag
from websockets.sync.server import serve

from plugin.mostro.backend import NODE_WATCH, run
from plugin.mostro.config import Problem, Settings


def main():
    keys = Keys.generate()
    changed, stop = Event(), Event()
    requests, samples, errors = [], [], []
    start = time.monotonic()
    duration = int(os.environ.get("SOAK_SECONDS", "1800"))

    connections = peak = 0
    lock = Lock()
    drained = Event()

    def relay(ws):
        nonlocal connections, peak
        with lock:
            drained.clear()
            connections += 1
            peak = max(peak, connections)
        try:
            stream(ws)
        finally:
            with lock:
                connections -= 1
                if connections == 0:
                    drained.set()

    def stream(ws):
        for raw in ws:
            cmd, sub, *_ = json.loads(raw)
            if cmd != "REQ":
                continue
            requests.append(time.monotonic())
            ws.send(json.dumps(["EOSE", sub]))
            for _ in range(25):
                if stop.is_set():
                    return
                ev = (
                    EventBuilder(Kind(38383), "")
                    .tags([Tag.parse(["d", str(uuid4())])])
                    .finalize(keys)
                )
                frame = json.dumps(["EVENT", sub, json.loads(ev.as_json())])
                changed.clear()
                ws.send(frame)
                ws.send(frame)
                if not changed.wait(3):
                    if not stop.is_set():
                        errors.append("timeout")
                    return
                samples.append(time.monotonic())
                if stop.wait(1):
                    return
            return

    with (
        serve(relay, "127.0.0.1", 0) as server,
        tempfile.TemporaryDirectory() as home,
        open(os.environ["MOSTRO_CLI"], "rb") as binary,
    ):
        cfg = Settings(
            binary.name,
            keys.public_key().to_hex(),
            f"ws://127.0.0.1:{server.socket.getsockname()[1]}",
            0,
        )

        def watch():
            try:
                run(
                    cfg,
                    NODE_WATCH,
                    home,
                    stop,
                    binary.fileno(),
                    timeout=30,
                    changed=changed,
                )
            except Problem:
                if not stop.is_set():
                    errors.append("backend")

        Thread(target=server.serve_forever, daemon=True).start()
        worker = Thread(target=watch)
        worker.start()
        try:
            while time.monotonic() - start < duration and worker.is_alive():
                time.sleep(min(10, duration))
                children = []
                for path in Path("/proc").glob("[0-9]*/status"):
                    try:
                        if f"PPid:\t{os.getpid()}\n" in path.read_text():
                            children.append(path.parent.name)
                    except (FileNotFoundError, PermissionError, ProcessLookupError):
                        continue
                stats = []
                for pid in children:
                    proc = Path("/proc") / pid
                    stats.append(
                        (
                            pid,
                            len(list((proc / "fd").iterdir())),
                            int((proc / "statm").read_text().split()[1]) * 4,
                        )
                    )
                print(
                    round(time.monotonic() - start),
                    len(requests),
                    len(samples),
                    stats,
                    connections,
                    len(list(Path(home).iterdir())),
                    flush=True,
                )
        finally:
            stop.set()
            worker.join(4)
            server.shutdown()
        if (
            errors
            or not drained.wait(5)
            or peak > 1
            or any(Path(home).iterdir())
            or worker.is_alive()
            or len(samples) < duration // 2
            or len(requests) < duration // 40
        ):
            raise RuntimeError("Soak failed")
        print("PASS", "peak", peak, "active", connections)


if __name__ == "__main__":
    main()
