"""Offscreen geometry checks and optional synthetic Rust-to-Qt benchmark."""

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from uuid import uuid4

from PyQt6.QtCore import QLocale, Qt, QTimer
from PyQt6.QtTest import QTest


def exercise(case, app, window, book, module):
    panel = book.panel
    desk = panel.desk
    panel.timer.stop()
    book.auto.stop()
    panel.notice.clear()
    order = sys.modules[module.__package__ + ".model"].Order
    public = order("buy", "EUR", 12, 35, "SEPA", 0, 0, "UTC", str(uuid4()))
    book.orders = [public]
    book.render()
    book.tree.setCurrentItem(book.tree.topLevelItem(0))
    book.render()
    case.assertTrue(book.tree.currentItem().isSelected())
    book.filters[1].setText("35")
    case.assertEqual(book.tree.topLevelItemCount(), 1)
    book.filters[1].setText("36")
    case.assertFalse(book.tree.topLevelItemCount())
    book.filters[1].clear()
    book.orders = []
    book.render()
    book.pages.setCurrentIndex(1)
    window.show()
    desk.set_node_currencies(["EUR", "USD"])
    desk.reset_form()
    desk.custom_enabled.setChecked(True)
    desk.custom_method.setText("SEPA")
    panel.amount_mode.setCurrentIndex(1)
    panel.side.setCurrentIndex(1)
    app.processEvents()
    out = os.getenv("MOSTRO_SHOTS")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
    for width, height in [
        (800, 600),
        (900, 800),
        (1024, 768),
        (1920, 1080),
        (960, 1080),
    ]:
        window.resize(width, height)
        window.tabs.resize(window.size())
        app.processEvents()
        case.assertLessEqual(book.width(), width)
        case.assertLessEqual(book.height(), height)
        case.assertTrue(desk.publish.isVisibleTo(book))
        case.assertLess(
            desk.publish.mapTo(window, desk.publish.rect().bottomRight()).y(), height
        )
        for field in (
            panel.fiat,
            panel.fiat_max,
            panel.premium,
            panel.expiration,
            desk.custom_method,
        ):
            desk.form_scroll.ensureWidgetVisible(field, 4, 4)
            app.processEvents()
            case.assertGreaterEqual(field.height(), field.fontMetrics().height() + 8)
            viewport = desk.form_scroll.viewport()
            case.assertTrue(
                viewport.rect().contains(field.mapTo(viewport, field.rect().center()))
            )
        desk.form_scroll.verticalScrollBar().setValue(0)
        if width == 800:
            case.assertEqual(panel.fiat.text(), "")
            panel.fiat.setFocus()
            app.processEvents()
            case.assertFalse(panel.fiat.placeholderText())
            QTest.keyClicks(panel.fiat, "12")
            QTest.keyClick(panel.fiat, Qt.Key.Key_Tab)
            case.assertTrue(panel.fiat_max.hasFocus())
            QTest.keyClicks(panel.fiat_max, "35")
            QTest.keyClick(panel.fiat_max, Qt.Key.Key_Backtab)
            case.assertTrue(panel.fiat.hasFocus())
            locale = panel.fiat.validator().locale()
            panel.fiat.validator().setLocale(QLocale("it_IT"))
            panel.fiat.setText("12,50")
            desk.update()
            case.assertFalse(desk.publish.isEnabled())
            case.assertTrue(desk.validation.isVisibleTo(book))
            panel.fiat.setText("12,00")
            case.assertEqual(panel.fiat.value(), 12)
            panel.fiat.setText("12")
            panel.fiat.validator().setLocale(locale)
            panel.premium.setFocus()
            app.processEvents()
            QTest.keyClicks(panel.premium, "-2")
            case.assertEqual(panel.premium.value(), -2)
            desk.set_node_currencies(["EUR", "GBP", "USD"])
            case.assertEqual(desk.custom_method.text(), "SEPA")
        case.assertEqual((panel.fiat.value(), panel.fiat_max.value()), (12, 35))
        desk.update()
        case.assertTrue(desk.publish.isEnabled())
        if out:
            app.processEvents()
            window.grab().save(f"{out}/create-{width}.png")
    panel.busy = panel.polling = True
    panel.action = module.Action("order.mine")
    desk.update()
    desk.publish.click()
    case.assertIsNotNone(panel.queued_new)
    case.assertFalse(desk.publish.isEnabled())
    panel.queued_new = panel.action = None
    panel.busy = panel.polling = False
    oid = str(uuid4())
    action = module.Action("order.take-buy", oid)
    key = "a" * 64
    desk.follow_new(oid, dict(order_id=oid, trade_pubkey=key), action)
    case.assertEqual(desk.selected, oid)
    case.assertEqual(desk.groups.currentIndex(), 0)
    case.assertFalse(desk.allowed())
    case.assertFalse(desk.messages.count())
    case.assertNotIn(oid, desk.guide.text())
    panel.private_live.dirty.clear()
    row = dict(
        id=oid,
        side="buy",
        status="waiting-buyer-invoice",
        role="buyer",
        verified=True,
        attempt_key=key,
        sats_amount="50100",
        fee=100,
        fiat_amount="35",
        fiat_currency="EUR",
        payment_method="SEPA",
    )
    snapshot = dict(view={oid: row}, threads={}, blocked=[], errors=[])
    desk.populate(snapshot, [])
    panel.polling = True
    panel.busy = True
    panel.action = module.Action("order.mine")
    desk.update()
    case.assertTrue(desk.buttons["order.add-invoice"].isEnabled())
    desk.buttons["order.add-invoice"].click()
    intent = panel.queued_action
    case.assertEqual(intent[1], oid)
    desk.buttons["order.add-invoice"].click()
    case.assertIs(intent, panel.queued_action)
    panel.busy = False
    panel.polling = False
    panel.queued_action = None
    panel.action = None
    desk.update()
    window.resize(900, 800)
    window.tabs.resize(window.size())
    app.processEvents()
    if out:
        window.grab().save(f"{out}/invoice.png")
    # Confirm a click cannot follow a stale amount or a different selection.
    row.update(status="active", authenticated=True)
    desk.update()
    if os.getenv("MOSTRO_LOCAL_LAB"):
        local_lab(case, app, panel, module, oid)
    panel.invoke("order.fiat-sent", oid)
    case.assertIsNotNone(panel.preflight)
    panel.private_live.dirty.pop(oid)
    row["fiat_amount"] = "36"
    panel.finish_preflight()
    case.assertEqual(panel.notice.text(), desk.tr("changed_review"))
    check_review(case, panel, module, row)
    check_priority(case, panel, module, oid)
    other = str(uuid4())
    other_key = "b" * 64
    second = dict(row, id=other, attempt_key=other_key, role="seller")
    desk.populate(dict(snapshot, view={oid: row, other: second}), [])
    desk.input.setText("retain draft")
    frame = dict(
        order=other,
        trade=other_key,
        events=["e" * 64],
        gap=False,
        ended=False,
        chat=[],
        peer=None,
    )
    panel.apply_event(frame)
    case.assertEqual(desk.selected, oid)
    case.assertEqual(desk.input.text(), "retain draft")
    case.assertTrue(desk.view[oid]["verified"])
    case.assertFalse(desk.view[other]["verified"])
    panel.private_live.dirty.clear()
    panel.apply_event(frame)
    case.assertFalse(panel.private_live.dirty)
    if os.getenv("MOSTRO_BENCH_BIN"):
        measure(case, app, window, book, module)
    window.hide()


def measure(case, app, window, book, module):
    live = sys.modules[module.__package__ + ".live"]
    panel = book.panel
    desk = panel.desk
    timings = {"chat": [], "transition": []}
    desk.tabs.setCurrentIndex(1)
    cancel = Event()
    timer = QTimer()
    timer.timeout.connect(panel.drain_frames)
    timer.start(panel.timer.interval())
    client = sys.modules[module.__package__ + ".client"]
    with (
        tempfile.TemporaryDirectory() as directory,
        subprocess.Popen(
            [
                os.environ["MOSTRO_BENCH_BIN"],
                "embedded_structured_stream",
                "--nocapture",
            ],
            stdout=subprocess.PIPE,
            env={**os.environ, "MOSTRO_QT_BENCH": "1"},
        ) as child,
    ):
        path = Path(directory) / "test.vault"
        (path.parent / "mostro-testnet4.json").write_text('{"fee":0.008}')
        lines = Queue()

        def relay_output():
            for sample in child.stdout:
                lines.put(sample)
            lines.put(None)

        reader = Thread(target=relay_output, daemon=True)
        reader.start()
        while True:
            try:
                line = lines.get_nowait()
            except Empty:
                QTest.qWait(2)
                continue
            if line is None:
                break
            if line.startswith(b"READY "):
                seed = json.loads(line[6:])
                oid = seed["order"]
                frames = live.PrivateFrames(
                    seed["node"],
                    oid,
                    seed["trade"],
                    lambda frame: panel.private_live.queue.put_nowait((cancel, frame)),
                )
                row = dict(
                    id=oid,
                    attempt_key=seed["trade"],
                    side="sell",
                    role="buyer",
                    status="active",
                    verified=True,
                    buyer_trade_pubkey=seed["trade"],
                    seller_trade_pubkey=seed["peer"],
                    sats_amount="25000",
                    fee=100,
                    fiat_amount="15",
                    fiat_currency="EUR",
                    payment_method="SEPA",
                )
                desk.populate(
                    dict(view={oid: row}, threads={}, errors=[], blocked=[]), []
                )
                state = dict(history=[], snapshots={oid: dict(row, authenticated=True)})
                local = dict(id=oid, side="sell", trade_pubkey=seed["trade"])
                desk.input.setText("draft")
            if not line.startswith(b"SAMPLE "):
                continue
            _, start, raw = line.split(b" ", 2)
            # Exercise the actual frame decoder and Qt consumer. No real wallet.
            frames.feed(raw)
            deadline = time.monotonic() + 1
            while not panel.private_live.queue.empty():
                case.assertLess(time.monotonic(), deadline)
                QTest.qWait(2)
            if oid in panel.private_live.dirty:
                kind = "transition"
                case.assertFalse(desk.allowed())
                panel.private_live.dirty.pop(oid)
                row = dict(
                    row,
                    status="fiat-sent" if row["status"] == "active" else "active",
                    verified=True,
                )

                def read(cmd, oid=oid, row=row):
                    case.assertEqual(cmd.name, "order.info")
                    case.assertEqual(cmd.order, oid)
                    return dict(
                        node_pubkey=client.DEV_KEY, orders=[row], not_returned=[]
                    )

                result = client.refresh_private(
                    state,
                    path,
                    [local],
                    read,
                    dict(
                        selected=oid,
                        target_only=oid,
                        attempt=seed["trade"],
                        live_chat=tuple(panel.private_live.pending_chat.items()),
                    ),
                )
                for key in result["saved_chat"]:
                    panel.private_live.pending_chat.pop(key, None)
                desk.populate(json.loads(json.dumps(result)), [])
                case.assertEqual(desk.view[oid]["status"], row["status"])
                case.assertTrue(desk.view[oid]["verified"])
            else:
                kind = "chat"
                case.assertEqual(desk.messages.count(), len(timings[kind]) + 1)
            app.processEvents()
            case.assertFalse(window.grab().isNull())
            timings[kind].append((time.time_ns() - int(start)) / 1e6)
        case.assertEqual(child.wait(timeout=10), 0)
    timer.stop()
    case.assertEqual(desk.input.text(), "draft")
    for kind, values in timings.items():
        case.assertEqual(len(values), 50)
        print(
            kind,
            len(values),
            statistics.median(values),
            sorted(values)[47],
            max(values),
        )


def local_lab(case, app, panel, module, oid):
    """Time Qt scheduling with synthetic private data, no network or writes."""
    from unittest.mock import patch

    desk = panel.desk
    times = {"popup": [], "enqueue": [], "dispatch": [], "event": []}
    live = sys.modules[module.__package__ + ".live"]
    client = sys.modules[module.__package__ + ".client"]
    key = desk.view[oid]["attempt_key"]
    desk.view[oid]["seller_trade_pubkey"] = "b" * 64
    stop = Event()

    def deliver(frame):
        panel.private_live.queue.put((stop, frame))
        if getattr(panel.private_live, "notify", None):
            panel.private_live.notify()

    decoder = live.PrivateFrames(client.DEV_KEY, oid, key, deliver)
    duration = int(os.environ["MOSTRO_LOCAL_LAB"])
    start = time.monotonic()

    def resources():
        proc = Path("/proc/self")
        rss = next(
            line
            for line in (proc / "status").read_text().splitlines()
            if line.startswith("VmRSS")
        )
        print(len(times["event"]), rss, len(list((proc / "fd").iterdir())), flush=True)

    resources()
    with (
        patch.object(panel, "update_private_live", panel.drain_frames),
        patch.object(panel, "show", lambda result: None),
        patch.object(panel, "review") as review,
    ):
        desk.threads[oid] = dict(messages={}, unread=[], peer="b" * 64)
        desk.input.setText("draft")
        i = 0
        while i < 30 or time.monotonic() - start < duration:
            desk.until = time.monotonic() + 60
            panel.session.deadline = panel.session_until = time.monotonic() + 900
            desk.view[oid]["verified"] = True
            panel.next_chat_poll = panel.next_poll = time.monotonic() + 60
            panel.busy = panel.polling = True
            panel.action = module.Action("order.mine")
            desk.update()
            t = time.monotonic()
            panel.invoke("order.fiat-sent", oid)
            app.processEvents()
            times["popup"].append((time.monotonic() - t) * 1000)
            panel._preflight_box.reject()
            case.assertIsNone(panel.preflight)
            panel.private_live.dirty.clear()
            panel.timer.start()
            QTest.qWait(i * 17 % 99)
            t = time.monotonic()
            desk.send.click()
            case.assertIsNotNone(panel.queued_chat)
            times["enqueue"].append((time.monotonic() - t) * 1000)
            panel.results.put(object())
            while panel.queued_chat:
                QTest.qWait(2)
                case.assertLess(time.monotonic() - t, 1)
            review.assert_called_once_with("order.chat", oid)
            review.reset_mock()
            times["dispatch"].append((time.monotonic() - t) * 1000)
            QTest.qWait(i * 13 % 93)
            t = time.monotonic()
            decoder.feed(
                json.dumps(
                    dict(
                        v=2,
                        node=client.DEV_KEY,
                        order=oid,
                        trade=key,
                        events=[f"{i + 1:064x}"],
                        peer=None,
                        gap=i % 10 == 0,
                        ended=False,
                        chat=[],
                    )
                ).encode()
                + b"\n"
            )
            panel.busy = True
            while not panel.private_live.queue.empty():
                QTest.qWait(2)
                case.assertLess(time.monotonic() - t, 1)
            panel.timer.stop()
            case.assertFalse(desk.view[oid]["verified"])
            panel.private_live.dirty.clear()
            times["event"].append((time.monotonic() - t) * 1000)
            i += 1
            if i % 100 == 0:
                resources()
            if duration:
                QTest.qWait(730)
    panel.busy = panel.polling = False
    desk.view[oid]["verified"] = True
    desk.threads.clear()
    desk.input.clear()
    resources()
    for label, values in times.items():
        print(
            label,
            statistics.median(values),
            sorted(values)[(95 * i - 1) // 100],
            max(values),
            flush=True,
        )


def check_review(case, panel, module, row):
    """Drive the nonmodal dialog. Never launch a financial command."""
    from unittest.mock import patch

    oid = row["id"]
    desk = panel.desk
    yes = module.QMessageBox.StandardButton.Yes
    with (
        patch.object(module, "location", return_value=Path("/tmp/mock.vault")),
        patch.object(panel, "launch") as launch,
    ):

        def verified_box(name="order.fiat-sent"):
            request = panel.request
            panel.invoke(name, oid)
            box = panel._preflight_box
            case.assertFalse(box.button(yes).isEnabled())
            panel.private_live.dirty.pop(oid)
            panel.last_poll = time.monotonic()
            panel.action = module.Action("order.mine")
            panel.polling = True
            snapshot = dict(
                targeted=oid,
                target=oid,
                view={oid: row},
                threads={},
                blocked=[],
                errors=[],
                request={},
            )
            panel.show(
                (dict(identity_pubkey="aa" * 32), [], [], None, dict(client=snapshot))
            )
            panel.polling = False
            if name.startswith("Pay "):
                panel.request = request
            panel.finish_preflight()
            case.assertIs(panel._preflight_box, box, panel.notice.text())
            case.assertTrue(box.button(yes).isEnabled())
            return box

        box = verified_box()
        row["fee"] += 1
        box.button(yes).click()
        launch.assert_not_called()
        row["fee"] -= 1
        box = verified_box()
        box.reject()
        launch.assert_not_called()
        box = verified_box()
        box.button(yes).click()
        launch.assert_called_once()
        case.assertEqual(launch.call_args.args[3].name, "order.fiat-sent")
        launch.reset_mock()
        row.update(role="seller", status="fiat-sent")
        verified_box("order.release").button(yes).click()
        launch.assert_called_once()
        case.assertEqual(launch.call_args.args[3].name, "order.release")
        from types import SimpleNamespace

        for role, status, step in (
            ("Bond", "waiting-maker-bond", "pay_bond_invoice"),
            ("Escrow", "waiting-payment", "pay_hold_invoice"),
        ):
            row.update(status=status, step=step)
            with (
                patch.object(module, "pay") as pay,
                patch.object(
                    module,
                    "quote",
                    return_value=(
                        SimpleNamespace(rhash="00" * 32),
                        SimpleNamespace(fee_msat=100),
                    ),
                ),
            ):
                panel.request = (oid, role, "fixture", time.monotonic() + 60, 50100)
                box = verified_box("Pay " + role)
                panel.request = None
                box.button(yes).click()
                pay.assert_not_called()
                panel.request = (oid, role, "fixture", time.monotonic() + 60, 50100)
                verified_box("Pay " + role).button(yes).click()
                pay.assert_called_once()
                desk.until = time.monotonic() + 60
        row.pop("step")
        row.update(role="buyer", status="active")
        case.assertIsNone(panel.approval)
        case.assertIsNone(panel.preflight)
        desk.until = time.monotonic() + 60


def check_priority(case, panel, module, oid):
    from unittest.mock import patch

    desk = panel.desk
    with (
        patch.object(module, "location", return_value=Path("/tmp/mock.vault")),
        patch.object(panel, "launch") as launch,
    ):
        panel.turn = 0
        panel.refresh()
        case.assertFalse(launch.call_args.args[-1]["sync"])
        case.assertTrue(launch.call_args.args[-1]["initial"])
        panel.refresh()
        case.assertTrue(launch.call_args.args[-1]["sync"])
        case.assertFalse(launch.call_args.args[-1]["initial"])
    desk.threads[oid] = dict(peer="b" * 64, unread=[], messages={})
    panel.busy = True
    panel.polling = False
    panel.private_cancel = Event()
    panel.action = module.Action("order.chat", oid)
    desk.input.setText("pending draft")
    desk.update()
    desk.send.click()
    case.assertTrue(panel.private_cancel.is_set())
    case.assertTrue(panel.read_priority.is_set())
    case.assertIsNotNone(panel.queued_chat)
    desk.select_draft("")
    case.assertIsNone(panel.queued_chat)
    desk.select_draft(oid)
    case.assertEqual(desk.input.text(), "pending draft")
    panel.busy = False
    panel.private_cancel = Event()
    desk.threads.clear()
    desk.update()
