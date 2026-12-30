from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic
from uuid import UUID, uuid4

from electrum import constants
from electrum.bolt11 import decode_bolt11_invoice
from electrum.segwit_addr import Encoding, bech32_encode, convertbits
from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QInputDialog,
    QLineEdit,
    QMessageBox,
)

from .backend import NotPublished, Reconciled, Refused, safe_reason, selected_node
from .config import Problem, Settings, guard, require
from .desk import Desk
from .lightning import (
    PEER,
    buyer,
    capacity,
    check_previous,
    pay,
    quote,
    records,
    status,
)
from .live import PrivateLive
from .message_selection import select_message
from .protocol import INVOICE, LOCAL, Action
from .recovery import ADD, invoice_event, policy
from .vault import BadPassword, VaultSession, execute, location


def task(results, *args):
    try:
        results.put(execute(*args))
    except Problem as exc:
        if args[5].name == ADD:
            invoice_event(
                args[1],
                "not-published"
                if isinstance(exc, NotPublished)
                else "refused"
                if isinstance(exc, Refused)
                else "interrupted",
            )
        results.put(type(exc)(str(exc)))
    except Exception:  # noqa: BLE001 - no raw CLI or wallet errors
        if args[5].name == ADD:
            invoice_event(args[1], "uncertain")
        results.put("Operation unavailable. Check store, policy and CLI.")


class Wakeup(QObject):
    ready = pyqtSignal()


class Results(Queue):
    def __init__(self, book, callback):
        super().__init__()
        self.wake = Wakeup(book)
        self.wake.ready.connect(callback, Qt.ConnectionType.QueuedConnection)

    def put(self, item):
        super().put(item)
        self.wake.ready.emit()


class Trades:
    def __init__(self, book):
        self.book = book
        self.wallet = book.wallet
        self.config = book.plugin.config
        self.results = Results(book, self.consume)
        self.chat_job = None
        self.chat_results = Results(book, self.finish_chat)
        self.ready_review = self.approval = None
        self.busy = False
        self.payment_states = {}
        self.private_live = PrivateLive()
        self.frames_ready = Wakeup(book)
        self.frames_ready.ready.connect(
            self.consume_frames, Qt.ConnectionType.QueuedConnection
        )
        self.private_live.notify = self.frames_ready.ready.emit
        self.queued_new = None
        self.queued_take = None
        self.session = VaultSession()
        self.session_until = 0
        self.request = None
        self.locked = True
        self.bond_amount = None
        self.reviewing = False
        self.polling = False
        self.discard = False
        self.read_priority = Event()
        self.private_cancel = Event()
        self.next_poll = 0
        self.queued_action = None
        self.preflight = None
        self.target_only = None
        self.resume_poll = 0
        self.last_poll = 0
        self.next_chat_poll = 0
        self.queued_chat = None
        self.manual_sync_pending = False
        self.queued_rate = None
        self.startup_sync = False
        self.turn = 0
        self.focus = False
        self.failures = 0
        self.desk = Desk(self)
        self.timer = QTimer(book)
        self.timer.timeout.connect(self.tick)
        self.timer.start(100)
        self.tick()

    def consume(self):
        if not self.book.cancel.is_set() and not self.results.empty():
            self.tick()

    def opened(self):
        return self.session.key is not None and monotonic() < min(
            self.session.deadline, self.session_until
        )

    def select(self, item, *_):
        if item is None:
            return
        self.book.pages.setCurrentIndex(1)
        if self.locked or not self.opened():
            self.notice.setText(
                self.desk.tr("Unlock your vault, then select Take order again.")
            )
            return
        self.invoke("order.take-" + item.text(0).lower(), item.text(8))

    def reading(self):
        return (
            self.busy
            and self.action is not None
            and (
                self.polling
                or (self.action.name == "order.chat" and not self.action.writes)
            )
        )

    def start_chat(self, oid):
        cfg = getattr(self.book, "cfg", None)
        row = self.desk.view.get(oid, {})
        thread = self.desk.threads.get(oid, {})
        if not (
            cfg
            and row.get("verified")
            and row.get("attempt_key")
            and thread.get("peer")
        ):
            return False
        if not (
            self.opened()
            and not self.locked
            and not self.reviewing
            and not self.chat_job
            and oid == self.desk.selected
            and oid not in self.desk.blocked
            and self.queued_chat is None
            and (not self.busy or self.reading())
        ):
            return True
        if (
            cfg.key != self.book.inputs[1].text()
            or cfg.relays != self.book.inputs[2].text()
        ):
            self.notice.setText("Refresh to apply changes.")
            return True
        text = self.desk.input.text().strip()
        if not text:
            return True
        action = Action("order.chat", oid, value=text, intent=str(uuid4()))
        scope = (cfg.key, row["attempt_key"], thread["peer"])
        cancel = Event()
        session = self.session
        path = self.archive()
        network = constants.net.NET_NAME
        if (
            self.config.get_selected_chain().NET_NAME != network
            or session.path != path.resolve()
        ):
            return True

        def publish():
            queue = Queue()
            task(
                queue,
                cfg,
                path,
                network,
                cancel,
                None,
                action,
                None,
                "",
                session,
                None,
                scope,
            )
            self.chat_results.put((cancel, session, action, scope, queue.get()))

        worker = Thread(target=publish, daemon=True)
        self.chat_job = (cancel, worker)
        self.desk.update()
        worker.start()
        return True

    def finish_chat(self):
        cancel, session, action, scope, result = self.chat_results.get()
        if not self.chat_job or cancel is not self.chat_job[0]:
            return
        self.chat_job = None
        oid = action.order
        if (
            session is not self.session
            or not self.opened()
            or cancel.is_set()
            or scope
            != (
                self.book.cfg.key,
                self.desk.view.get(oid, {}).get("attempt_key"),
                self.desk.threads.get(oid, {}).get("peer"),
            )
        ):
            return
        if isinstance(result, tuple):
            threads = {oid: result[-1]["thread"]}
            self.desk.keep_live_chat(threads, oid)
            self.desk.threads.update(threads)
            if self.desk.drafts.get(oid, "").strip() == action.value:
                self.desk.drafts.pop(oid, None)
            if self.desk.selected == oid:
                if self.desk.input.text().strip() == action.value:
                    self.desk.input.clear()
                self.desk.detail()
            self.notice.setText(self.desk.tr("Message accepted by relay"))
        else:
            if not isinstance(result, NotPublished):
                self.desk.blocked.append(oid)
            self.incident.setText(str(result))
            self.notice.setText(str(result))
            self.next_poll = 0
        self.desk.update()

    def cancel_chat(self):
        if self.chat_job:
            self.chat_job[0].set()
            self.chat_job = None

    def archive(self):
        return location(
            self.config.path,
            self.wallet,
            constants.net.NET_NAME,
            self.book.inputs[1].text(),
        )

    def invoke(self, name, oid=""):
        if name == "order.new" and self.reading():
            if self.desk.publish.isEnabled() and self.queued_new is None:
                self.read_priority.set()
                self.queued_new = self.desk.form_terms(), monotonic() + 25
                self.notice.setText(self.desk.tr("queued"))
                self.desk.update()
            return
        if name in ("Pay Escrow", "Pay Bond", "order.fiat-sent", "order.release"):
            row = self.desk.view.get(oid, {})
            if (
                self.preflight is None
                and not self.reviewing
                and (not self.busy or self.reading())
                and oid == self.desk.selected
                and self.opened()
                and not self.locked
                and row.get("attempt_key")
                and name in self.desk.allowed()
            ):
                self.read_priority.set()
                self.preflight = (name, oid, self.review_terms(row), monotonic() + 25)
                self.private_live.dirty[oid] = row["attempt_key"]
                self.notice.clear()
                self.desk.update()
                self.show_preflight()
                if not self.busy:
                    QTimer.singleShot(0, self.start_review)
                elif not self.polling:
                    self.private_cancel.set()
            return
        if (
            self.reading()
            and name not in ("order.chat", "order.rate")
            and name in self.desk.allowed()
        ):
            if (
                self.queued_action is None
                and oid == self.desk.selected
                and self.opened()
                and not self.locked
            ):
                self.read_priority.set()
                self.queued_action = (
                    name,
                    oid,
                    self.desk.view[oid].get("attempt_key"),
                    monotonic() + 25,
                )
                self.notice.setText(self.desk.tr("queued"))
                self.desk.update()
            return
        if name == "order.rate" and self.reading():
            if (
                self.opened()
                and not self.locked
                and oid == self.desk.selected
                and name in self.desk.allowed()
                and self.queued_rate is None
            ):
                self.read_priority.set()
                self.queued_rate = oid
                self.notice.setText(self.desk.tr("Rating queued…"))
                self.desk.update()
            return
        if name == "order.chat" and self.start_chat(oid):
            return
        if name == "order.chat" and (self.reading() or name not in self.desk.allowed()):
            if (
                self.queued_chat is None
                and self.opened()
                and not self.locked
                and oid == self.desk.selected
                and oid not in self.desk.blocked
                and oid in self.desk.threads
                and not self.reviewing
                and (not self.busy or self.reading())
            ):
                text = self.desk.input.text().strip()
                if text:
                    self.read_priority.set()
                    if self.reading() and not self.polling:
                        self.private_cancel.set()
                    self.queued_chat = (oid, text)
                    self.chat_scope = (
                        self.desk.view[oid].get("attempt_key"),
                        self.desk.threads[oid].get("peer"),
                    )
                    self.chat_started = monotonic()
                    self.queued_chat_until = monotonic() + 90
                    self.queued_chat_checked = False
                    self.notice.setText(self.desk.tr("Message queued…"))
                    self.desk.update()
            return
        self.review(name, oid)

    def refresh_chat(self):
        if self.chat_job:
            return
        if (
            self.busy
            or self.reviewing
            or not self.opened()
            or self.book.cancel.is_set()
            or not self.desk.messages.isVisible()
            or not self.book.window().isActiveWindow()
            or "order.chat" not in self.desk.allowed()
            or self.desk.selected not in self.desk.threads
        ):
            return

        self.next_chat_poll = monotonic() + 2
        self.review("order.chat", self.desk.selected, chat_read=True)

    def refresh(self, manual=False, target=None):
        if manual and self.reading():
            self.manual_sync_pending = True
            self.focus = True
            return
        if (
            self.busy
            or self.reviewing
            or not self.opened()
            or self.book.cancel.is_set()
        ):
            return
        try:
            guard(constants.net.NET_NAME)
            require(
                self.config.get_selected_chain().NET_NAME == constants.net.NET_NAME,
                "Network changed",
            )
            cfg = Settings(
                *(f.text() for f in self.book.inputs), self.book.interval.value()
            )
            cfg.validate()
            self.last_poll = monotonic()
            options = dict(
                selected=target or self.desk.selected,
                turn=self.turn,
                seen=tuple(self.desk.seen),
                live_chat=tuple(self.private_live.pending_chat.items()),
                sync=not target
                and (
                    manual
                    or self.startup_sync
                    or (self.turn > 0 and self.turn % 10 == 0)
                ),
                initial=not target and not manual and self.turn == 0,
                focus=self.focus,
            )
            self.focus = False
            self.target_only = target
            if target:
                self.resume_poll = self.next_poll
                options.update(
                    target_only=target, attempt=self.private_live.dirty.pop(target)
                )
            else:
                self.turn += 1
                self.startup_sync = options["initial"]
            self.launch(
                cfg,
                self.archive(),
                None,
                Action("order.mine"),
                options,
            )
        except Problem as exc:
            self.notice.setText(str(exc))
            self.next_poll = monotonic() + 60
        except Exception:  # noqa: BLE001
            self.lock_vault()
            self.notice.setText(
                self.desk.tr("Sync unavailable. Check the wallet and settings.")
            )

    def prepare(self, plan):
        # The worker owns the vault lock. Wallet access and confirmation stay in Qt.
        result = Queue()
        self.results.put((plan, result))
        while not self.private_cancel.is_set() and self.opened():
            try:
                value = result.get(timeout=0.1)
            except Empty:
                continue
            if isinstance(value, Problem):
                raise value
            return value
        raise Problem("Cancelled")

    def approve(self, plan):
        require(self.opened(), "Vault locked")
        require(
            self.config.get_selected_chain().NET_NAME == constants.net.NET_NAME,
            "Network changed",
        )
        oid = plan["oid"]
        require(
            self.oid.text().strip() == oid and monotonic() < plan["deadline"],
            "Stale review",
        )
        if plan["rejection"] is not None:
            row = plan["previous"]
            require(
                self.confirm(
                    f"Reconcile invalid_invoice for {oid}?\nRejected hash {row['hash']}\nThis step sends nothing."
                ),
                "Cancelled",
            )
            require(monotonic() < plan["deadline"], "Refresh before reconciling")
            require(self.opened(), "Vault locked")
            check_previous(self.wallet, row, plan["rejection"])
            return None
        sats = plan["sats"]
        require(
            self.confirm(
                self.desk.tr("confirm_invoice").format(
                    sats=sats, fee=plan["fee"], seconds=plan["window"] + 3600
                )
            ),
            "Cancelled",
        )
        require(
            monotonic() < plan["deadline"]
            and oid == self.desk.selected
            and oid not in self.private_live.dirty,
            "Refresh before submitting",
        )
        require(self.opened(), "Vault locked")
        return buyer(
            self.wallet,
            self.archive(),
            oid,
            sats,
            window=plan["window"],
            ceiling=plan["ceiling"],
            locked=True,
        )

    def lock_vault(self):
        self.cancel_chat()
        self.close_preflight()
        self.queued_action = None
        self.preflight = None
        self.target_only = None
        self.queued_take = None
        self.queued_new = None
        self.private_live.close()
        self.queued_rate = None
        self.manual_sync_pending = False
        self.queued_chat = None
        self.next_chat_poll = 0
        self.discard = self.busy
        self.private_cancel.set()
        self.session.close()
        self.payment_states = {}
        self.session = VaultSession()
        self.session_until = 0
        self.locked = True
        self.request = None
        self.startup_sync = False
        self.turn = 0
        self.last_poll = 0
        self.action = None
        self.bond_amount = None
        self.desk.wipe()
        self.incident.clear()
        self.notice.setText(self.desk.tr("Vault locked"))

    def update_private_live(self):
        live = self.private_live
        cfg = getattr(self.book, "cfg", None)
        if not self.opened() or self.locked or cfg is None or self.book.cancel.is_set():
            if live.scope is not None:
                live.close()
            return
        try:
            if live.scope is not None or any(
                row.get("authenticated") for row in self.desk.view.values()
            ):
                live.start(
                    cfg,
                    self.archive(),
                    constants.net.NET_NAME,
                    self.session,
                    self.desk.view,
                    self.desk.selected,
                )
            self.drain_frames()
        except (Problem, KeyError, ValueError, TypeError, AttributeError, OSError):
            self.desk.until = 0
            self.request = None
            self.next_poll = 0

    def consume_frames(self):
        if self.opened() and not self.locked and not self.book.cancel.is_set():
            self.drain_frames()

    def drain_frames(self):
        live = self.private_live
        for _ in range(12):
            try:
                cancel, frame = live.queue.get_nowait()
            except Empty:
                break
            if cancel.is_set():
                continue
            self.apply_event(frame)

    def apply_event(self, frame):
        live = self.private_live
        oid = frame["order"]
        if self.desk.view.get(oid, {}).get("attempt_key") != frame["trade"]:
            return
        changed = (
            frame["gap"]
            or frame["ended"]
            or any(
                (oid, frame["trade"], event) not in live.seen
                for event in frame["events"]
            )
        )
        if live.accept(frame, self.desk.view, self.desk.threads):
            if oid == self.desk.selected:
                self.desk.detail()
            QApplication.alert(self.book.window(), 2000)
        if changed and oid in live.dirty:
            self.read_priority.set()
            self.desk.view[oid]["verified"] = False
            if self.preflight and self.preflight[1] == oid:
                self.close_preflight()
                self.notice.setText(self.desk.tr("changed_review"))
            if oid == self.desk.selected:
                self.request = None
                self.bond_amount = None
        self.desk.update()

    def review_terms(self, row):
        fields = (
            "attempt_key",
            "role",
            "status",
            "buyer_trade_pubkey",
            "seller_trade_pubkey",
            "sats_amount",
            "fee",
            "fiat_amount",
            "fiat_currency",
            "payment_method",
            "step",
        )
        return tuple(row.get(k) for k in fields) + (
            self.request[2] if self.request else None,
        )

    def start_review(self):
        if self.preflight and self.preflight[1] in self.private_live.dirty:
            self.refresh(target=self.preflight[1])

    def show_preflight(self):
        box = QMessageBox(self.book)
        box.setWindowTitle("Mostro • " + constants.net.NET_NAME)
        name, oid, _, _ = self.preflight
        row = self.desk.view[oid]
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(
            f"{self.desk.tr('checking')}\n{oid}\n{row.get('fiat_amount', '')} {row.get('fiat_currency', '')} • {row.get('sats_amount', '')} sats"
        )
        box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
        )
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.button(QMessageBox.StandardButton.Yes).setEnabled(False)
        self._preflight_box = box
        self.review_session = self.session
        self.review_node = tuple(f.text() for f in self.book.inputs)
        self.review_verified = False

        def finished(code):
            if self._preflight_box is not box:
                return
            if code == QMessageBox.StandardButton.Yes:
                self.consume_frames()
            ready = self.ready_review
            accepted = (
                code == QMessageBox.StandardButton.Yes
                and ready
                and self.private_live.queue.empty()
                and self.valid_review()
            )
            self._preflight_box = None
            self.ready_review = self.preflight = None
            box.deleteLater()
            if accepted:
                self.approval = ready
                try:
                    self.review(name, oid)
                finally:
                    self.approval = None
            self.desk.update()

        box.finished.connect(finished)
        box.show()

    def close_preflight(self):
        box = getattr(self, "_preflight_box", None)
        self._preflight_box = self.preflight = self.ready_review = None
        if box is not None:
            box.close()
            box.deleteLater()

    def valid_review(self):
        if not self.preflight:
            return False
        name, oid, terms, deadline = self.preflight
        return (
            monotonic() < deadline
            and self.review_verified
            and self.session is self.review_session
            and self.review_node == tuple(f.text() for f in self.book.inputs)
            and self.opened()
            and not self.locked
            and not self.busy
            and not self.book.cancel.is_set()
            and oid == self.desk.selected
            and name in self.desk.allowed()
            and terms == self.review_terms(self.desk.view[oid])
            and (
                not name.startswith("Pay ")
                or (self.request and monotonic() < self.request[3])
            )
        )

    def finish_preflight(self):
        if self.valid_review():
            self.review(*self.preflight[:2])
        else:
            self.notice.setText(self.desk.tr("changed_review"))
        if not self.ready_review:
            self.close_preflight()

    def financial_confirm(self, name, oid, text, budget=None):
        signature = (name, oid, self.review_terms(self.desk.view[oid]), text, budget)
        if self.approval is not None:
            require(signature == self.approval, self.desk.tr("changed_review"))
            self.approval = None
            return True
        require(
            self.valid_review() and self.preflight[:2] == (name, oid),
            self.desk.tr("changed_review"),
        )
        self.ready_review = signature
        self._preflight_box.setText(f"{oid}\n{text}")
        self._preflight_box.button(QMessageBox.StandardButton.Yes).setEnabled(True)
        self.book.plugin.logger.info(
            f"Mostro PERF review: {(monotonic() - (self.preflight[3] - 25)) * 1000:.1f} ms"
        )
        return False

    def queued_review(self):
        name, oid, key, deadline = self.queued_action
        self.queued_action = None
        if (
            monotonic() < deadline
            and self.opened()
            and not self.locked
            and oid == self.desk.selected
            and self.desk.view.get(oid, {}).get("attempt_key") == key
            and name in self.desk.allowed()
        ):
            self.review(name, oid)
        else:
            self.notice.setText(self.desk.tr("changed_review"))

    def tick(self):
        if self.book.cancel.is_set():
            return
        if (
            self.preflight is None
            or monotonic() >= self.preflight[3]
            or (self.ready_review and not self.valid_review())
        ):
            self.close_preflight()
        if self.session.key is not None and not self.opened():
            self.lock_vault()
        self.update_private_live()
        self.desk.update()
        try:
            result = self.results.get_nowait()
        except Empty:
            pass
        else:
            if isinstance(result, tuple) and len(result) == 2:
                plan, response = result
                if self.discard:
                    response.put(Problem("Vault locked"))
                    return
                try:
                    response.put(self.approve(plan))
                except Problem as exc:
                    response.put(Problem(str(exc)))
                except Exception:  # noqa: BLE001
                    response.put(Problem("Wallet invoice validation failed"))
                return
            self.busy = False
            if not self.discard and hasattr(self, "_perf_started"):
                elapsed = (monotonic() - self._perf_started) * 1000
                self.book.plugin.logger.info(
                    f"Mostro PERF {self.action.name}: {elapsed:.0f} ms"
                )
            if self.discard:
                self.discard = False
                self.desk.update()
                return
            if (
                not self.polling
                and self.action.name == "order.chat"
                and not self.action.writes
                and self.private_cancel.is_set()
                and isinstance(result, Problem)
                and str(result) == "Cancelled"
            ):
                self.next_chat_poll = monotonic() + 3
                QTimer.singleShot(0, self.tick)
                return
            failed = isinstance(result, (str, Problem))
            if self.polling:
                if failed:
                    self.desk.until = 0
                self.failures = min(3, self.failures + 1) if failed else 0
                self.next_poll = monotonic() + 30 * 2**self.failures
                self.next_chat_poll = monotonic() + 20
            elif self.action.name == "order.chat":
                self.next_chat_poll = monotonic() + (10 if failed else 20)
            elif not failed or self.action.writes:
                self.next_poll = monotonic()
            try:
                self.show(result)
            except Problem as exc:
                self.notice.setText(str(exc))
            except Exception:  # noqa: BLE001
                self.notice.setText(
                    self.desk.tr("Invalid reply. Reconcile before retrying.")
                )
                self.locked = True

            # Give user actions a scheduling window after reconciliation.
            now = monotonic()
            if self.polling and self.target_only:
                self.next_poll = min(
                    self.resume_poll, now + 5 if failed else self.resume_poll
                )
                self.target_only = None
            elif self.polling:
                self.next_poll = (
                    now + (3 if self.desk.view else 0)
                    if self.startup_sync
                    else max(self.next_poll, now + 3)
                )
            self.next_chat_poll = max(self.next_chat_poll, now + 3)
            self.desk.update()
            if self.opened() and not self.reviewing:
                QTimer.singleShot(0, self.tick)
            return

        try:
            if self.opened() and not self.busy and not self.reviewing:
                now = monotonic()
                pending = self.private_live.dirty
                if self.desk.selected in pending and not self.locked:
                    self.refresh(target=self.desk.selected)
                elif self.preflight:
                    if not self.ready_review:
                        self.finish_preflight()
                elif self.queued_action:
                    self.queued_review()
                elif self.queued_take is not None:
                    name, oid, deadline = self.queued_take
                    self.queued_take = None

                    if (
                        not self.locked
                        and now < deadline
                        and now < self.book.fresh_until
                        and any(
                            o.id == oid and name == "order.take-" + o.side
                            for o in self.book.orders
                        )
                    ):
                        self.review(name, oid)
                    else:
                        self.notice.setText(
                            "Order review expired. Select the order again."
                        )

                elif self.queued_chat is not None:
                    oid, text = self.queued_chat
                    valid = (
                        oid == self.desk.selected
                        and self.desk.input.text().strip() == text
                        and not self.locked
                        and oid not in self.desk.blocked
                        and oid in self.desk.threads
                        and self.chat_scope
                        == (
                            self.desk.view.get(oid, {}).get("attempt_key"),
                            self.desk.threads[oid].get("peer"),
                        )
                        and now < self.queued_chat_until
                    )
                    if not valid:
                        self.queued_chat = None
                        self.notice.setText(
                            self.desk.tr("Queued message cancelled. Draft preserved.")
                        )
                    elif "order.chat" in self.desk.allowed():
                        self.queued_chat = None
                        self.book.plugin.logger.info(
                            f"Mostro PERF chat queue: {(now - self.chat_started) * 1000:.1f} ms"
                        )
                        self.review("order.chat", oid)
                    elif not self.queued_chat_checked:
                        self.queued_chat_checked = True
                        self.focus = True
                        self.notice.setText(
                            self.desk.tr("Verifying chat before sending…")
                        )
                        self.refresh()
                    else:
                        self.queued_chat = None
                        self.notice.setText(
                            self.desk.tr(
                                "Chat verification unavailable. Draft preserved."
                            )
                        )
                elif self.queued_rate is not None:
                    oid = self.queued_rate
                    self.queued_rate = None
                    if (
                        oid == self.desk.selected
                        and not self.locked
                        and "order.rate" in self.desk.allowed()
                    ):
                        self.review("order.rate", oid)
                    else:
                        self.notice.setText(
                            self.desk.tr("Rating cancelled. Select trade again.")
                        )
                elif self.queued_new is not None:
                    terms, deadline = self.queued_new
                    self.queued_new = None
                    self.desk.update()
                    if (
                        self.desk.tabs.currentIndex() == 2
                        and now < deadline
                        and self.desk.publish.isEnabled()
                        and terms == self.desk.form_terms()
                    ):
                        self.review("order.new")
                    else:
                        self.notice.setText(self.desk.tr("changed_review"))
                elif pending and not self.locked:
                    self.refresh(target=next(iter(pending)))
                elif self.manual_sync_pending:
                    self.manual_sync_pending = False
                    self.refresh(manual=True)
                elif now >= self.next_poll:
                    self.refresh()
                elif now >= self.next_chat_poll:
                    self.refresh_chat()
            now = monotonic()
            if now < getattr(self, "_next_wallet_check", 0):
                return
            self._next_wallet_check = now + 2
            active, total, outbound, inbound = capacity(self.wallet)
            self.balance.setText(
                self.desk.tr("channels_summary").format(
                    a=active, n=total, out=outbound, inc=inbound
                )
            )
            if not self.opened():
                return
            rows = records(self.archive())
            updates = {
                r["hash"]: status(self.wallet.lnworker, r, self.wallet) for r in rows
            }
            if any(self.payment_states.get(h, s) != s for h, s in updates.items()):
                QApplication.alert(self.book.window(), 4000)
                self.next_poll = min(self.next_poll, monotonic() + 2)
            self.payment_states = updates
            journal = (
                "\n".join(
                    f"{r['role']} {r['sats']} sats • {updates[r['hash']]} • {r['id']} • {r['hash']}"
                    for r in rows
                )
                or "No payments initiated"
            )
            if self.monitor.toPlainText() != journal:
                self.monitor.setPlainText(journal)
        except Exception:  # noqa: BLE001
            self.balance.setText(
                self.desk.tr("Lightning or payment journal unavailable")
            )
            self.monitor.setPlainText("Payment status unknown")

    def show(self, result):
        if isinstance(result, BadPassword):
            self.session.clear()
            self.session_until = 0
            self.request = None
            self.bond_amount = None
            self.desk.until = 0
            self.notice.setText(str(result) + " • Retry Review")
            return
        if self.action.name != "order.chat" and not self.polling:
            self.request = None
        if isinstance(result, Problem):
            self.close_preflight()
            if self.polling:
                self.request = None
                self.bond_amount = None
            if isinstance(result, Reconciled):
                self.locked = False
                self.incident.setText(str(result))
                self.notice.setText(str(result))
                return
            definite = isinstance(result, (NotPublished, Refused))
            if (
                not definite
                and self.action.writes
                and self.action.name not in (ADD, "order.chat")
            ):
                self.locked = True
            if self.action.name == "order.chat" and self.action.writes and not definite:
                self.desk.blocked.append(self.action.order)
            if not self.polling:
                self.incident.setText(str(result))
            self.notice.setText(str(result))
            return
        if isinstance(result, str):
            self.incident.setText(result)
            self.locked = True
            self.notice.setText(result)
            return
        identity, orders, history, pending, data = result
        self.locked = bool(pending)
        self.identity.setText(
            bech32_encode(
                Encoding.BECH32,
                "npub",
                convertbits(bytes.fromhex(identity["identity_pubkey"]), 8, 5),
            )
        )
        self.book.identity_label.setText(self.identity.text())
        if self.polling:
            snapshot = data["client"]
            target = snapshot.get("targeted")
            for key in snapshot.get("saved_chat", ()):
                self.private_live.pending_chat.pop(key, None)
            for oid, row in snapshot["view"].items():
                previous = self.desk.view.get(oid, {})
                if (
                    target
                    and oid != target
                    and previous.get("attempt_key") == row.get("attempt_key")
                ):
                    snapshot["view"][oid] = row = previous
                elif row.get("verified"):
                    row["fresh_until"] = self.last_poll + 60
                if oid in self.private_live.dirty:
                    row["verified"] = False
                if previous.get("attempt_key") == row.get("attempt_key"):
                    self.desk.keep_live_chat(snapshot["threads"], oid)
            if (
                self.preflight
                and target == self.preflight[1]
                and target not in self.private_live.dirty
            ):
                self.review_verified = bool(
                    not snapshot["errors"]
                    and snapshot["view"].get(target, {}).get("verified")
                )
            notice = self.desk.populate(snapshot, history)
            self.desk.until = min(self.desk.until, self.last_poll + 60)
            if any(row.get("verified") for row in snapshot["view"].values()):
                self.failures = 0
                self.next_poll = monotonic() + 30
            elif snapshot["errors"]:
                self.failures = min(3, self.failures + 1)
                self.next_poll = monotonic() + 30 * 2**self.failures
            else:
                self.failures = 0
                self.next_poll = monotonic() + 30
            if pending:
                self.notice.setText(self.desk.tr("uncertain"))
            elif snapshot["errors"]:
                self.notice.setText(notice)
            else:
                self.notice.setText("")
            # Never retain payment authorization across a new snapshot
            # unless the current authenticated response renews it.
            if not target or target == self.desk.selected:
                self.request = None
                self.bond_amount = None
            if (
                not pending
                and self.desk.selected not in self.private_live.dirty
                and snapshot["target"] == self.desk.selected
                and snapshot["request"]
            ):
                payload = snapshot["request"]
                self.payment_request(
                    select_message(payload["messages"], snapshot["target"]),
                    payload,
                    snapshot["target"],
                )
            self.desk.update()
            return
        if self.action.name == "order.chat":
            self.desk.keep_live_chat(
                {self.action.order: data["thread"]}, self.action.order
            )
            self.desk.threads[self.action.order] = data["thread"]
            if self.action.writes:
                saved = self.desk.drafts.get(self.action.order, "")
                if saved.strip() == self.action.value:
                    self.desk.drafts.pop(self.action.order, None)
            if self.desk.selected == self.action.order:
                if (
                    self.action.writes
                    and self.desk.input.text().strip() == self.action.value
                ):
                    self.desk.input.setText("")
                self.desk.detail()
            if self.action.writes:
                self.notice.setText(self.desk.tr("Message accepted by relay"))
            self.action = Action("order.chat", self.action.order)
            return
        if self.action.name == "order.new":
            self.desk.reset_form()
            self.desk.tabs.setCurrentIndex(0)
        if self.action.writes:
            self.desk.until = 0
        lines = []
        current = data
        oid = data.get("order_id") or (data.get("order") or {}).get("id")
        for msg in data.get("messages", []):
            if self.action.name == "order.chat":
                lines.append(f"Chat {msg['from']} • {msg['text']}")
            elif msg["order_id"] == self.action.order:
                lines.append(
                    f"{msg['created_at']}  {msg['action']}  {msg['next_step']}"
                )
                if msg["action"] == "cant-do":
                    lines.append(
                        f"CantDo • {safe_reason((msg.get('payload') or {}).get('reason'))} • request_id {msg['request_id']}"
                    )
                oid = msg["order_id"]
        if self.action.name == "message.list":
            current = select_message(data.get("messages", []), self.action.order)
        if oid:
            self.oid.setText(oid)
            if self.action.name in ("order.new", "order.take-buy", "order.take-sell"):
                self.desk.follow_new(oid, data, self.action)
                self.next_poll = 0
                self.focus = True
                return
        order = current.get("order") or (current.get("payload") or {}).get("order")
        if order:
            lines.append(
                f"{order['id']}  {order['status']}  {order.get('sats_amount', '')} sats"
            )
        if current.get("next_step"):
            lines.append(f"Next step • {current['next_step']}")
        self.payment_request(current, data, oid)
        self.orders.setPlainText("\n".join(lines) or "No local orders")
        if self.action.name == "identity.show" and not pending:
            self.notice.clear()
            return
        self.notice.setText(
            f"Uncertain {pending[0]} {pending[1]} • writes blocked"
            if pending
            else self.action.name + " • OK"
        )

    def payment_request(self, current, data, oid):
        order = current.get("order") or (current.get("payload") or {}).get("order")
        step = current.get("next_step")
        payload = current.get("payload") or {}
        invoice = current.get("payment_request") or payload.get("invoice")
        if invoice and step in ("pay_bond_invoice", "pay_hold_invoice") and oid:
            role = "Bond" if step == "pay_bond_invoice" else "Escrow"
            decoded = decode_bolt11_invoice(invoice, net=constants.net)
            msat = decoded.get_amount_msat()
            require(msat and msat > 0 and msat % 1000 == 0, "Invalid payment amount")
            sats = msat // 1000
            if role == "Escrow":
                require(
                    order
                    and order["id"] == oid
                    and int(order["sats_amount"]) == sats == data["escrow_sats"],
                    "Escrow amount mismatch",
                )

            self.request = (oid, role, invoice, monotonic() + 60, sats)
            self.notice.setText(
                f"{self.desk.tr('Pay escrow' if role == 'Escrow' else 'Pay bond')} • {sats} sats"
            )
        self.bond_amount = None
        if step == "add_bond_invoice" and payload.get("amount"):
            self.bond_amount = (oid, int(payload["amount"]))

    def confirm(self, text):
        box = QMessageBox(self.book)
        box.setWindowTitle("Mostro • " + constants.net.NET_NAME)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return (
            box.exec() == QMessageBox.StandardButton.Yes
            and not self.book.cancel.is_set()
        )

    def review(self, name=None, oid="", chat_read=False):
        if self.chat_job:
            self.notice.setText("Waiting for chat publication")
            return
        if self.reviewing or self.book.cancel.is_set():
            return

        if self.busy:
            if name in ("order.take-buy", "order.take-sell"):
                if self.reading() and self.opened() and not self.locked:
                    if self.queued_take is None:
                        self.read_priority.set()
                        self.queued_take = (name, oid, monotonic() + 90)
                        self.notice.setText(
                            self.desk.tr(
                                "Order selected. Waiting for current read to finish…"
                            )
                        )
                    else:
                        self.notice.setText(
                            self.desk.tr("An order review is already queued.")
                        )
                else:
                    self.notice.setText(
                        self.desk.tr(
                            "Another operation is in progress. Wait before retrying."
                        )
                    )
            return
        self.reviewing = True
        self.desk.update()
        try:
            if name is None:
                name = self.choice.currentText()
                oid = self.oid.text().strip()
            self.dispatch(name, oid, chat_read=chat_read)
        except Problem as exc:
            self.notice.setText(str(exc))
        except Exception:  # noqa: BLE001
            self.notice.setText(
                "Check order ID, invoice, store and wallet. Reconcile before retrying."
            )
        finally:
            self.reviewing = False
            self.desk.update()

    def dispatch(self, name, oid, chat_read=False):
        guard(constants.net.NET_NAME)
        require(
            self.config.get_selected_chain().NET_NAME == constants.net.NET_NAME,
            "Network changed",
        )
        path = self.archive()
        session = self.session
        if (
            name not in LOCAL
            and name
            not in (
                "order.info",
                "message.list",
                "order.mine",
                ADD,
                "bond.add-invoice",
                "order.new",
            )
            and not name.startswith("order.take-")
        ):
            require(
                self.opened()
                and oid == self.desk.selected
                and name in self.desk.allowed(),
                "Refresh the selected trade",
            )
        if name == ADD:
            self.oid.setText(oid)
        cfg = Settings(
            *(f.text() for f in self.book.inputs), self.book.interval.value()
        )
        node = selected_node(cfg, constants.net.NET_NAME)
        peer = node.peer if node else PEER
        if name.startswith("Pay "):
            role = name.split()[1]
            require(
                not self.locked
                and self.session.key is not None
                and monotonic() < self.session_until
                and self.request
                and self.request[:2] == (oid, role)
                and monotonic() < self.request[3],
                "Refresh message.list for this order and verify the requested step",
            )
            reviewed_request = self.request
            sats = reviewed_request[4]
            bolt = reviewed_request[2]
            invoice, budget = quote(self.wallet, self.config, bolt, sats, peer)
            if self.financial_confirm(
                name,
                oid,
                self.desk.tr("confirm_pay").format(
                    action=self.desk.tr(
                        "Pay escrow" if role == "Escrow" else "Pay bond"
                    ),
                    sats=sats,
                    fee=budget.fee_msat,
                )
                + f"\nLND {peer}\nHash {invoice.rhash}",
                budget,
            ):
                require(
                    self.opened()
                    and self.session is session
                    and not self.locked
                    and self.request == reviewed_request
                    and self.desk.selected == oid
                    and monotonic() < self.request[3]
                    and name in self.desk.allowed(),
                    "Request expired or vault locked",
                )
                invoice, budget_now = quote(self.wallet, self.config, bolt, sats, peer)
                require(budget_now == budget, "Fee budget changed")
                self.request = None
                self.desk.until = 0
                self.next_poll = monotonic()
                require(
                    selected_node(cfg, constants.net.NET_NAME) == node,
                    "Node terms changed",
                )
                pay(self.wallet, path, oid, role, sats, invoice, budget, peer)
                self.notice.setText(
                    self.desk.tr(
                        "Submitted to Electrum. Check payment status in Advanced."
                    )
                )
            return
        cfg = Settings(
            *(f.text() for f in self.book.inputs), self.book.interval.value()
        )
        cfg.validate()
        detail = ""
        if name in (*LOCAL, "order.sync", "order.new"):
            oid = ""
        else:
            require(str(UUID(oid)) == oid, "Invalid order UUID")
        action = Action(name, oid)
        if name == "order.new":
            require(self.desk.valid_terms(), self.desk.tr("invalid_terms"))
            currency = self.currency.currentText().strip().upper()
            require(
                self.desk.currencies_fresh() and currency in self.desk.node_currencies,
                "Currency not verified for this node",
            )

            ranged = self.amount_mode.currentIndex() == 1
            fixed = self.price_mode.currentIndex() == 1

            amount = self.fiat.value()
            maximum = self.fiat_max.value() if ranged else 0
            method = self.method.text().strip()

            require(amount > 0, "Enter a positive fiat amount")
            require(
                not ranged or maximum > amount,
                "Maximum must exceed minimum",
            )
            require(bool(method), "Select a payment method")
            require(
                not (ranged and fixed),
                "Range orders require market pricing",
            )

            sats = 0
            if fixed:
                raw = self.fixed_sats.text().strip()
                require(
                    raw.isascii() and raw.isdecimal(),
                    "Enter a valid amount in sats",
                )
                sats = int(raw)
                require(sats > 0, "Sats must be positive")

            if node and fixed:
                require(
                    node.minimum <= sats <= node.maximum, "Amount outside node limits"
                )
            action = Action(
                name,
                side=self.side.currentText().lower(),
                currency=currency,
                amount=amount,
                amount_max=maximum,
                method=method,
                premium=0 if fixed else self.premium.value(),
                sats=sats,
                expiration_days=self.expiration.value(),
                intent=str(uuid4()),
            )

            fiat = f"{amount}–{maximum}" if ranged else str(amount)
            price = (
                f"{sats} sats"
                if fixed
                else f"{self.desk.tr('Market price')} {action.premium:+d}%"
            )
            expiry = (
                f"{action.expiration_days} {self.desk.tr('days')}"
                if action.expiration_days
                else self.desk.tr("Node default")
            )
            detail = (
                f"{action.side.upper()} Bitcoin"
                f"\n{self.desk.tr('Fiat amount')} • {fiat} {currency}"
                f"\n{self.desk.tr('Payment method')} • {method}"
                f"\n{self.desk.tr('Pricing')} • {price}"
                f"\n{self.desk.tr('Expiration')} • {expiry}"
            )
        elif name.startswith("order.take-"):
            row = next(
                (
                    o
                    for o in self.book.orders
                    if o.id == oid and name == "order.take-" + o.side
                ),
                None,
            )
            require(
                row and monotonic() < self.book.fresh_until,
                "Refresh the order book",
            )
            if node and row.sats:
                require(
                    node.minimum <= row.sats <= node.maximum,
                    "Amount outside node limits",
                )
            amount = row.low
            if row.low != row.high:
                require(
                    0 < row.low < row.high <= 1000000,
                    "Invalid order range",
                )
                amount, ok = QInputDialog.getInt(
                    self.book,
                    self.desk.tr("Fiat amount"),
                    row.currency,
                    row.low,
                    row.low,
                    row.high,
                )
                if not ok:
                    return
                require(
                    row.low <= amount <= row.high,
                    "Amount outside order range",
                )
                action = Action(name, oid, amount=amount)
            verb = "BUY" if row.side == "sell" else "SELL"
            detail = f"{verb} Bitcoin • {amount} {row.currency} • {row.method} • {row.premium:+d}% • {str(row.sats) + ' sats' if row.sats else self.desk.tr('Market price')}"
        elif name in ("order.rate", "order.chat"):
            if name == "order.rate":
                rating, ok = QInputDialog.getInt(
                    self.book,
                    self.desk.tr("Rate counterparty"),
                    self.desk.tr("Stars"),
                    5,
                    1,
                    5,
                )
                if not ok:
                    return
                detail = str(rating)
                action = Action(name, oid, value=detail)
            elif chat_read:
                detail = ""
                action = Action(name, oid)
            else:
                detail = self.desk.input.text().strip()
                require(detail and oid not in self.desk.blocked, "Chat unavailable")
                action = Action(name, oid, value=detail, intent=str(uuid4()))
        elif name == "bond.add-invoice":
            require(
                self.bond_amount and self.bond_amount[0] == oid,
                "Refresh bond payout request",
            )
            sats = self.bond_amount[1]
            detail = f"Generate and submit an Electrum invoice for {sats} sats"
        if name not in INVOICE:
            action.arguments()
        if name in ("order.new", "order.take-buy", "order.take-sell"):
            rate, _, _ = policy(path, node)
            detail += f"\nNode fee per side: {rate * 50:f}% (rounded to sats)"
        if (action.writes and name != ADD) or name == "identity.init":
            require(
                not self.locked or name == "identity.init",
                "Load identity first or reconcile pending operation",
            )
            if name == "order.release":
                detail = self.desk.tr("verify_fiat_release")
            if name == "order.cancel":
                detail = self.desk.tr("May confirm cooperative cancellation.")
            title = {
                "order.new": self.desk.tr("Review and publish"),
                "order.take-buy": self.desk.tr("Sell sats"),
                "order.take-sell": self.desk.tr("Buy sats"),
                "order.chat": "Send private message",
                "order.fiat-sent": "Confirm fiat sent",
                "order.release": "Release sats",
                "order.cancel": "Cancel order",
                "dispute.open": "Open dispute",
                "order.rate": "Rate counterparty",
                "identity.init": self.desk.tr("Create identity"),
            }.get(name, name)
            if name in self.desk.buttons:
                title = self.desk.buttons[name].text()
            if name in ("order.release", "order.fiat-sent"):
                verified = self.desk.view[oid]
                detail += f"\n{verified['fiat_amount']} {verified['fiat_currency']} • {verified['payment_method']} • {verified['sats_amount']} sats"
                if not self.financial_confirm(name, oid, f"{title}?\n{detail}"):
                    return
            elif name != "order.chat" and not self.confirm(f"{title}?\n{detail}"):
                return
        require(
            session is self.session and not self.book.cancel.is_set(), "Vault locked"
        )
        if action.writes and name != ADD:
            require(self.opened(), "Session expired")
            if name not in ("order.new", "bond.add-invoice") and not name.startswith(
                "order.take-"
            ):
                require(
                    self.desk.selected == oid and name in self.desk.allowed(),
                    "Review expired. Sync first.",
                )
        password = None
        if (
            name == "identity.init"
            or self.session.key is None
            or monotonic() >= self.session_until
        ):
            self.session.clear()
            password, ok = QInputDialog.getText(
                self.book,
                "Mostro • " + constants.net.NET_NAME,
                "Separate vault passphrase (14+ characters)",
                QLineEdit.EchoMode.Password,
            )
            if not ok or self.book.cancel.is_set():
                return
            if name == "identity.init":
                repeat, ok = QInputDialog.getText(
                    self.book,
                    "Mostro • " + constants.net.NET_NAME,
                    "Repeat passphrase",
                    QLineEdit.EchoMode.Password,
                )
                require(ok and repeat == password, "Passphrases differ")
                repeat = None
        if name == "order.new":
            require(
                self.opened()
                and not self.locked
                and self.desk.currencies_fresh()
                and currency in self.desk.node_currencies
                and self.currency.currentText().strip().upper() == currency,
                "Currency verification expired. Review order again.",
            )
        if name.startswith("order.take-"):
            require(
                monotonic() < self.book.fresh_until and row in self.book.orders,
                "Refresh order and review terms again",
            )
        if name == "bond.add-invoice":
            require(
                self.opened()
                and not self.locked
                and self.desk.selected == oid
                and self.bond_amount == (oid, sats)
                and monotonic() < self.desk.until,
                "Bond request expired. Sync and review again.",
            )
            _, window, ceiling = policy(path, node)
            action = Action(
                name,
                oid,
                value=buyer(
                    self.wallet,
                    path,
                    oid,
                    sats,
                    "Bond payout",
                    window=window,
                    ceiling=ceiling,
                ),
            )
        require(
            session is self.session and not self.book.cancel.is_set(), "Vault locked"
        )
        require(
            selected_node(cfg, constants.net.NET_NAME) == node,
            "Node terms changed. Review again.",
        )
        if password is not None:
            self.session_until = monotonic() + 900
        self.launch(cfg, path, password, action)

    def launch(self, cfg, path, password, action, poll=None):
        name = action.name
        self.polling = poll is not None
        self.read_priority = Event()
        self.private_cancel = Event()
        if poll is not None:
            poll["priority"] = self.read_priority
        self.action = action
        if name != "order.chat" and poll is None:
            self.request = None
        self.worker = Thread(
            target=task,
            args=(
                self.results,
                cfg,
                path,
                constants.net.NET_NAME,
                self.private_cancel,
                password,
                action,
                self.prepare if name == ADD else None,
                self.value.text().strip() if name == ADD else "",
                self.session,
                poll,
            ),
            daemon=True,
        )
        self.busy = True
        self.desk.update()
        self._perf_started = monotonic()
        self.worker.start()
        if not self.polling and (name != "order.chat" or action.writes):
            self.notice.setText(
                self.desk.tr(
                    "Message queued…" if name == "order.chat" else "Waiting for CLI…"
                )
            )

    def shutdown(self):
        self.cancel_chat()
        self.close_preflight()
        self.queued_take = None
        self.queued_new = None
        self.private_live.close(wait=True)
        self.timer.stop()
        self.book.cancel.set()
        self.private_cancel.set()
        self.session.close()
        if hasattr(self, "worker"):
            self.worker.join(2)
        self.session_until = 0
        self.request = None
