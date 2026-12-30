"""Qt trade list and private messages. Treat all relay text as plain text."""

import json
import re
from time import monotonic

from electrum import constants
from PyQt6.QtCore import QRegularExpression, Qt
from PyQt6.QtGui import QRegularExpressionValidator
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .client import CANCELLED, DONE, actions, chat_lines
from .config import resource_bytes
from .guidance import guidance
from .guidance_i18n import translate
from .inputs import DefaultSpin, HintEdit, Number

GROUPS = ("Active", "History", "Reconcile", "Unavailable", "Archived")
STEPS = (
    "Order",
    "Match",
    "Invoice / bond",
    "Escrow",
    "Fiat",
    "Confirmation",
    "Release",
)
STAGES = {
    "pending": 1,
    "waiting-maker-bond": 2,
    "waiting-taker-bond": 2,
    "waiting-buyer-invoice": 2,
    "waiting-payment": 3,
    "active": 4,
    "fiat-sent": 5,
    "settled-hold-invoice": 6,
    "success": 7,
    "completed-by-admin": 7,
    "settled-by-admin": 7,
}

LABELS = {
    "order.add-invoice": "Generate invoice",
    "Pay Escrow": "Pay escrow",
    "Pay Bond": "Pay bond",
    "order.fiat-sent": "Fiat sent",
    "order.release": "Release sats",
    "order.cancel": "Cancel order",
    "dispute.open": "Open dispute",
    "order.rate": "Rate counterparty",
    "order.chat": "Chat",
}


def button(layout, text, callback):
    b = QPushButton(text)
    b.clicked.connect(lambda checked=False: callback())
    layout.addWidget(b)
    return b


class Desk:
    def tr(self, text):
        return text if text in ("Fiat", "Sats") else translate(text, self.language())

    def __init__(self, controller):
        c = self.c = controller
        self.just_opened = None
        self.turn_alerts = {}
        self.view = {}
        self.threads = {}
        self.selected = ""
        self.drafts = {}
        self.archived = set()
        self.blocked = []
        self.seen = set()
        self.until = 0
        self.errors = []
        self.lines = []
        layout = c.book.trades
        top = QHBoxLayout()
        layout.addLayout(top)
        self.unlock = button(top, self.tr("Unlock"), lambda: c.invoke("identity.show"))
        self.create = button(
            top, self.tr("Create identity"), lambda: c.invoke("identity.init")
        )
        self.refresh = button(top, self.tr("Sync"), lambda: c.refresh(True))
        self.archive = button(top, self.tr("Archive until lock"), self.toggle_archive)
        top.addStretch()
        self.connection = QLabel()
        top.addWidget(self.connection)
        c.vault_lock = button(top, self.tr("Lock vault"), c.lock_vault)
        c.balance = QLabel()
        layout.addWidget(c.balance)
        self.groups = QTabWidget()
        self.tables = []
        for title in GROUPS:
            tree = QTreeWidget()
            tree.setRootIsDecorated(False)
            tree.setHeaderLabels(
                [
                    self.tr(label)
                    for label in [
                        "Order",
                        "You",
                        "Fiat",
                        "Method",
                        "Sats",
                        "Fee",
                        "Status",
                        "Next",
                        "Unread",
                    ]
                ]
            )
            tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            tree.itemSelectionChanged.connect(self.choose)
            self.groups.addTab(tree, self.tr(title))
            self.tables.append(tree)
        self.groups.currentChanged.connect(self.choose)
        self.groups.setMinimumHeight(98)
        layout.addWidget(self.groups, 1)
        self.guide = QLabel()
        self.guide.setTextFormat(Qt.TextFormat.PlainText)
        self.guide.setWordWrap(True)
        self.guide.setMargin(10)
        layout.addWidget(self.guide)
        from PyQt6.QtWidgets import QProgressBar

        self.trade_progress = QProgressBar()
        self.trade_progress.setRange(0, 7)
        self.trade_progress.setTextVisible(False)
        self.trade_progress.setFixedHeight(8)
        self.trade_progress.hide()
        layout.addWidget(self.trade_progress)

        self.timeline = QLabel()
        self.timeline.setTextFormat(Qt.TextFormat.PlainText)
        self.timeline.setWordWrap(True)
        layout.addWidget(self.timeline)

        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.buttons = {
            name: button(controls, self.tr(label), lambda n=name: self.act(n))
            for name, label in LABELS.items()
        }
        self.tabs = QTabWidget()
        self.tabs.setMinimumHeight(190)
        layout.addWidget(self.tabs, 2)
        c.orders = QPlainTextEdit()
        c.orders.setReadOnly(True)
        self.tabs.addTab(c.orders, self.tr("Details and activity"))
        chat = QWidget()
        box = QVBoxLayout(chat)
        self.messages = QListWidget()
        self.messages.setWordWrap(True)
        self.messages.setSpacing(6)
        self.messages.setAlternatingRowColors(True)
        self.messages.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        box.addWidget(self.messages)
        compose = QHBoxLayout()
        box.addLayout(compose)
        self.input = HintEdit()
        self.input.setPlaceholderText(self.tr("Type a message and press Enter"))
        self.input.setToolTip(self.tr("Private chat"))
        self.input.setMaxLength(500)
        compose.addWidget(self.input)
        self.send = button(compose, self.tr("Send"), self.send_chat)
        self.input.returnPressed.connect(self.send_chat)
        privacy = QLabel(self.tr("Privacy"))
        privacy.setWordWrap(True)
        box.addWidget(privacy)
        self.tabs.addTab(chat, self.tr("Chat"))
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        form = QWidget()
        self.form_scroll.setWidget(form)
        form_layout = QVBoxLayout(form)
        form_layout.addWidget(
            QLabel(self.tr("Create order") + " • " + constants.net.NET_NAME)
        )

        form_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        terms = QFormLayout()
        terms.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        terms.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        terms.setVerticalSpacing(8)
        form_layout.addLayout(terms)

        c.side = QComboBox()
        c.side.addItems(["BUY", "SELL"])
        terms.addRow(self.tr("I want to"), c.side)

        c.currency = QComboBox()
        terms.addRow(self.tr("Currency"), c.currency)

        self.currency_status = QLabel(self.tr("Waiting for verified node information"))
        self.currency_status.setWordWrap(True)
        form_layout.addWidget(self.currency_status)

        c.amount_mode = QComboBox()
        c.amount_mode.addItems([self.tr("Fixed amount"), self.tr("Amount range")])
        terms.addRow(self.tr("Amount type"), c.amount_mode)

        c.fiat = Number(self.tr("Amount"), 1000000, fiat=True)
        terms.addRow(self.tr("Fiat amount / minimum"), c.fiat)

        c.fiat_max = Number(self.tr("Maximum"), 1000000, fiat=True)
        terms.addRow(self.tr("Maximum amount"), c.fiat_max)

        c.price_mode = QComboBox()
        c.price_mode.addItems([self.tr("Market price"), self.tr("Fixed sats")])
        terms.addRow(self.tr("Pricing"), c.price_mode)

        c.premium = DefaultSpin()
        c.premium.setRange(-50, 50)
        c.premium.setSuffix(" %")
        terms.addRow(self.tr("Market premium"), c.premium)

        c.fixed_sats = HintEdit()
        c.fixed_sats.setValidator(
            QRegularExpressionValidator(
                QRegularExpression("[1-9][0-9]{0,15}"), c.fixed_sats
            )
        )
        c.fixed_sats.setMaxLength(16)
        c.fixed_sats.setPlaceholderText(self.tr("Amount in sats"))
        terms.addRow(self.tr("Fixed sats"), c.fixed_sats)

        c.expiration = Number(self.tr("Node default"), 365)
        terms.addRow(self.tr("Expiration"), c.expiration)

        form_layout.addWidget(QLabel(self.tr("Payment methods")))
        self.payment_catalog = json.loads(resource_bytes("payment_methods.json"))
        self.payment_list = QListWidget()
        self.payment_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.payment_list.setFixedHeight(
            max(110, self.payment_list.fontMetrics().height() * 5)
        )
        form_layout.addWidget(self.payment_list)

        self.custom_enabled = QCheckBox(self.tr("Custom payment method"))
        form_layout.addWidget(self.custom_enabled)

        self.custom_method = HintEdit()
        self.custom_method.setPlaceholderText(self.tr("Enter custom payment method"))
        self.custom_method.setMaxLength(64)
        form_layout.addWidget(self.custom_method)

        c.method = QLineEdit()
        c.method.setReadOnly(True)
        c.method.setPlaceholderText(self.tr("Selected payment methods"))
        form_layout.addWidget(c.method)

        self.preview = QLabel()
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        self.preview.setWordWrap(True)
        form_layout.addWidget(self.preview)

        page = QWidget()
        footer = QVBoxLayout(page)
        footer.setContentsMargins(0, 0, 0, 0)
        footer.addWidget(self.form_scroll)
        self.validation = QLabel(self.tr("invalid_terms"))
        self.validation.setWordWrap(True)
        footer.addWidget(self.validation)
        self.publish = button(
            footer, self.tr("Review and publish"), lambda: c.invoke("order.new")
        )
        form_layout.addStretch()

        c.currency.currentTextChanged.connect(self.load_methods)
        self.payment_list.itemChanged.connect(self.form_changed)
        self.custom_enabled.toggled.connect(self.form_changed)
        self.custom_method.textChanged.connect(self.form_changed)

        for field in (c.side, c.amount_mode, c.price_mode):
            field.currentIndexChanged.connect(self.form_changed)

        c.premium.valueChanged.connect(self.form_changed)
        for field in (c.fiat, c.fiat_max, c.expiration):
            field.textChanged.connect(self.form_changed)
        for widget in form.findChildren(QWidget):
            if isinstance(widget, (QLineEdit, QComboBox, DefaultSpin, QCheckBox)):
                widget.setMinimumHeight(max(32, widget.fontMetrics().height() + 12))
            elif isinstance(widget, QLabel):
                widget.setWordWrap(True)

        c.fixed_sats.textChanged.connect(self.form_changed)

        self.node_currencies = None
        self.form_changed()
        self.tabs.addTab(page, self.tr("Create order"))
        advanced = QWidget()
        tech = QVBoxLayout(advanced)
        c.identity = QLineEdit()
        c.identity.setReadOnly(True)
        tech.addWidget(c.identity)
        c.oid = HintEdit()
        c.oid.setPlaceholderText("Trade ID for diagnostics or legacy recovery")
        tech.addWidget(c.oid)
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        tech.addWidget(self.diagnostics)
        row = QHBoxLayout()
        tech.addLayout(row)
        c.choice = QComboBox()
        c.choice.addItems(
            [
                "identity.show",
                "order.mine",
                "order.info",
                "message.list",
                "order.add-invoice",
                "bond.add-invoice",
            ]
        )
        c.value = HintEdit()
        c.value.setPlaceholderText("Legacy CantDo request ID")
        row.addWidget(c.choice)
        row.addWidget(c.value)
        c.go = button(row, self.tr("Review"), c.review)
        self.tabs.addTab(advanced, self.tr("Advanced"))
        self.tabs.currentChanged.connect(self.update)
        c.monitor = QPlainTextEdit()
        c.monitor.setReadOnly(True)
        c.monitor.setMaximumHeight(64)
        tech.addWidget(c.monitor)
        c.notice = QLabel(
            self.tr("Unlock to sync your orders or create a Mostro identity.")
        )
        c.notice.setTextFormat(Qt.TextFormat.PlainText)
        c.notice.setWordWrap(True)
        layout.addWidget(c.notice)
        c.incident = QLabel()
        c.incident.setTextFormat(Qt.TextFormat.PlainText)
        c.incident.setWordWrap(True)
        tech.addWidget(c.incident)
        self.update()

    def currencies_fresh(self):
        from time import monotonic

        return bool(self.node_currencies) and monotonic() < getattr(
            self, "currencies_until", 0
        )

    def set_node_currencies(self, codes):
        from time import monotonic

        self.currencies_until = monotonic() + 300 if codes else 0
        c = self.c
        if codes is None:
            self.currencies_until = 0
            self.currency_status.setText(
                self.tr("Waiting for verified node information")
            )
            self.update()
            return

        codes = sorted(set(codes))
        self.currency_status.setText(f"{self.tr('Currency')} • {len(codes)}")
        if self.node_currencies == codes:
            return

        previous = c.currency.currentText()
        self.node_currencies = codes
        c.currency.blockSignals(True)
        c.currency.clear()
        c.currency.addItems(codes)
        if previous in codes:
            c.currency.setCurrentText(previous)
        c.currency.blockSignals(False)

        if c.currency.currentText() != previous:
            self.load_methods()

    def load_methods(self, *args):
        code = self.c.currency.currentText()
        methods = (
            self.payment_catalog.get(
                code,
                self.payment_catalog.get(
                    "default", ["Bank Transfer", "Cash in person"]
                ),
            )
            if code
            else []
        )

        self.payment_list.blockSignals(True)
        self.payment_list.clear()
        for method in methods:
            item = QListWidgetItem(method)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.payment_list.addItem(item)
        self.payment_list.blockSignals(False)
        self.custom_method.clear()
        self.custom_enabled.setChecked(False)
        self.form_changed()

    def form_changed(self, *args):
        c = self.c
        ranged = c.amount_mode.currentIndex() == 1

        c.fiat_max.setEnabled(ranged)
        c.price_mode.setEnabled(not ranged)

        if ranged:
            c.price_mode.setCurrentIndex(0)

        fixed = c.price_mode.currentIndex() == 1
        c.fixed_sats.setEnabled(fixed)
        c.premium.setEnabled(not fixed)

        self.custom_method.setEnabled(self.custom_enabled.isChecked())

        methods = [
            self.payment_list.item(i).text()
            for i in range(self.payment_list.count())
            if self.payment_list.item(i).checkState() == Qt.CheckState.Checked
        ]

        if self.custom_enabled.isChecked():
            custom = self.custom_method.text().strip()
            if custom:
                methods.append(custom)

        c.method.setText(", ".join(dict.fromkeys(methods)))

        amount = str(c.fiat.value())
        if ranged:
            amount += f"–{c.fiat_max.value()}"

        price = (
            f"{c.fixed_sats.text()} sats"
            if fixed
            else f"{self.tr('Market price')} {c.premium.value():+d}%"
        )

        self.preview.setText(
            f"{c.side.currentText()} BTC • "
            f"{amount} {c.currency.currentText()} • {price}"
            f"\\n{self.tr('Payment method')} • {c.method.text() or '—'}"
        )

    def form_terms(self):
        c = self.c
        return (
            c.side.currentText(),
            c.currency.currentText(),
            c.amount_mode.currentIndex(),
            c.fiat.text(),
            c.fiat_max.text(),
            c.price_mode.currentIndex(),
            c.fixed_sats.text(),
            c.premium.value(),
            c.expiration.text(),
            c.method.text(),
        )

    def valid_terms(self):
        c = self.c
        ranged = c.amount_mode.currentIndex() == 1
        return bool(
            c.fiat.value()
            and (not ranged or c.fiat_max.value() > c.fiat.value())
            and (not c.expiration.text() or c.expiration.hasAcceptableInput())
            and c.premium.hasAcceptableInput()
            and (
                not c.price_mode.currentIndex()
                or c.fixed_sats.hasAcceptableInput()
                and int(c.fixed_sats.text()) <= 2100000000000000
            )
            and c.method.text().strip()
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ,.()+/-]{0,63}", c.method.text())
            and (
                not self.custom_enabled.isChecked() or self.custom_method.text().strip()
            )
        )

    def reset_form(self):
        c = self.c
        c.fiat.setValue(0)
        c.fiat_max.setValue(0)
        c.amount_mode.setCurrentIndex(0)
        c.price_mode.setCurrentIndex(0)
        c.fixed_sats.clear()
        c.expiration.setValue(0)
        c.side.setCurrentIndex(0)
        c.premium.setValue(0)
        self.load_methods()
        self.tabs.setCurrentIndex(2)
        self.form_scroll.verticalScrollBar().setValue(0)

    def wipe(self):
        self._rendered_snapshot = None
        self._rendered_chat = None
        self.just_opened = None
        self.turn_alerts = {}
        self.view = {}
        self.threads = {}
        self.errors = []
        self.lines = []
        self.blocked = []
        self.selected = ""
        self.drafts.clear()
        self.archived.clear()
        self.seen.clear()
        self.until = 0
        self.input.setText("")
        self.messages.clear()
        self.c.orders.clear()
        self.diagnostics.clear()
        self.c.identity.clear()
        self.c.book.identity_label.clear()
        self.c.value.setText("")
        self.c.fiat.setValue(0)
        self.c.premium.setValue(0)
        self.c.fiat_max.setValue(0)
        self.c.fixed_sats.clear()
        self.c.expiration.setValue(0)
        self.load_methods()
        self.unread = 0
        self.c.oid.clear()
        self.c.monitor.clear()
        self.tabs.setCurrentIndex(0)
        self.c.book.pages.setTabText(1, self.tr("My Trades"))
        self.groups.blockSignals(True)
        for i, tree in enumerate(self.tables):
            tree.blockSignals(True)
            tree.clear()
            tree.blockSignals(False)
            self.groups.setTabText(i, self.tr(GROUPS[i]))
        self.groups.blockSignals(False)
        self.update()

    def choose(self, *args):
        item = self.tables[self.groups.currentIndex()].currentItem()
        oid = item.data(0, Qt.ItemDataRole.UserRole) if item else ""
        if self.selected != oid:
            self.select_draft(oid)
            self.c.value.setText("")
            self.seen.clear()
            self.c.oid.setText(oid)
            self.c.request = None
            self.c.next_poll = min(self.c.next_poll, monotonic() + 2)
            self.c.focus = True
            self.c.next_chat_poll = 0
            self.detail()
        self.update()

    def toggle_archive(self):
        # Presentation only. Never refresh the authorization deadline here.
        index = self.groups.currentIndex()
        tree = self.tables[index]
        item = tree.currentItem()
        row = self.view.get(self.selected, {})
        key = row.get("attempt_key")
        if not item or index not in (2, 4) or row.get("verified") or not key:
            return
        scope = (self.selected, key)
        if index == 2:
            self.archived.add(scope)
        else:
            self.archived.discard(scope)
        dest = 4 if index == 2 else 2
        tree.blockSignals(True)
        moved = tree.takeTopLevelItem(tree.indexOfTopLevelItem(item))
        tree.blockSignals(False)
        other = self.tables[dest]
        other.addTopLevelItem(moved)
        other.setCurrentItem(moved)
        self.groups.setCurrentIndex(dest)
        for i in (index, dest):
            self.groups.setTabText(
                i, f"{self.tr(GROUPS[i])} ({self.tables[i].topLevelItemCount()})"
            )
        self.update()

    def select_draft(self, oid):
        if oid != self.selected:
            self.c.close_preflight()
            self.c.queued_chat = None
        if self.selected:
            self.drafts[self.selected] = self.input.text()
        self.selected = oid
        self.input.setText(self.drafts.get(oid, ""))

    def keep_live_chat(self, threads, oid):
        old = self.threads.get(oid)
        incoming = threads.get(oid)
        if old and not incoming:
            threads[oid] = old
            return
        if not old or incoming["peer"] != old["peer"]:
            return
        missing = old["messages"].keys() - incoming["messages"].keys()
        for mid in missing:
            incoming["messages"][mid] = old["messages"][mid]
        incoming["unread"] = sorted(
            set(incoming["unread"]) | (missing & set(old["unread"]))
        )

    def follow_new(self, oid, data, action):
        row = data.get("order") or {}
        new = action.name == "order.new"
        key = data.get("trade_pubkey")
        self.c.request = None
        self.c.bond_amount = None
        self.c.book.pages.setCurrentIndex(1)
        self.tabs.setCurrentIndex(0)
        self.select_draft(oid)
        self.input.clear()
        self.drafts.pop(oid, None)
        self.threads.pop(oid, None)
        self.seen.clear()
        self.c.oid.setText(oid)
        self.c.value.clear()
        self.c.private_live.dirty.pop(oid, None)
        self.just_opened = (
            oid,
            "published"
            if new and row.get("status") == "pending"
            else "creating"
            if new
            else "accepted",
        )
        placeholder = dict(
            id=oid,
            side=row.get("side") or action.side or action.name.split("-")[-1],
            status=row.get("status") or "in-progress",
            verified=False,
            role="",
            attempt_key=key,
            starting=True,
        )
        self.populate(
            dict(
                view={**self.view, oid: placeholder},
                threads=self.threads,
                blocked=self.blocked,
                errors=[],
            ),
            self.lines,
        )
        self.until = 0
        if key:
            self.c.private_live.dirty[oid] = key
        self.c.notice.setText(self.tr(self.just_opened[1]))
        self.update()

    def populate(self, result, history):
        old = self.view
        self.view = result["view"]
        for oid in old.keys() & self.view.keys():
            if old[oid].get("attempt_key") != self.view[oid].get("attempt_key"):
                self.drafts.pop(oid, None)
                if self.selected == oid:
                    self.input.clear()
                    self.seen.clear()
                    self.c.request = None
                    self.c.queued_chat = None
        self.threads = result["threads"]
        self.blocked = result["blocked"]
        self.until = monotonic() + 60
        self.lines = history
        self.errors = result["errors"]
        signature = (
            self.view,
            self.threads,
            self.blocked,
            history,
        )
        if signature == getattr(self, "_rendered_snapshot", None):
            self.update()
            return self.tr("incomplete" if result["errors"] else "Synced")
        from copy import deepcopy

        self._rendered_snapshot = deepcopy(signature)
        unread = 0
        selected = None
        notices = []
        for tree in self.tables:
            tree.blockSignals(True)
            tree.clear()
        for oid, r in self.view.items():
            count = len(self.threads.get(oid, {}).get("unread", []))
            unread += count
            state = r["status"]
            scope = (oid, r.get("attempt_key"))
            if r["verified"] or r.get("historical_evidence"):
                self.archived.discard(scope)
            if state in DONE and (
                r["verified"] or r.get("authenticated") or r.get("historical_evidence")
            ):
                idx = 1
                status_text = self.tr(
                    "Cancelled" if state in CANCELLED else "Completed"
                )
            elif r.get("starting"):
                idx = 0
                status_text = self.tr("checking")
            elif not r["verified"]:
                idx = 2 if r.get("role") or r.get("attempt_key") else 3
                status_text = self.tr(GROUPS[idx])
                if scope in self.archived:
                    idx = 4
            else:
                idx = 0
                status_text = (
                    self.tr(STEPS[STAGES[state]])
                    if state in STAGES
                    else translate(
                        "dispute" if state == "dispute" else "unknown", self.language()
                    )
                )
            if oid in old and state != old[oid]["status"]:
                notices.append(status_text)
            key, _, primary = guidance(r, monotonic() < self.until)
            next_action = (
                self.tr(LABELS[primary])
                if primary
                else (
                    "—"
                    if state in DONE
                    else self.tr("Waiting")
                    if r.get("verified")
                    else self.tr("Reconcile")
                )
            )
            amount = r.get("fiat_amount")
            minimum = r.get("min_amount")
            maximum = r.get("max_amount")
            if minimum is None:
                minimum = r.get("fiat_amount_min")
            if maximum is None:
                maximum = r.get("fiat_amount_max")

            if state == "pending" and minimum and maximum:
                display = f"{minimum}–{maximum}"
            elif amount not in (None, "", 0, "0"):
                display = str(amount)
            elif minimum and maximum:
                display = f"{minimum}–{maximum}"
            else:
                display = "—"

            fiat = f"{display} {r.get('fiat_currency') or ''}".strip()
            item = QTreeWidgetItem(
                [
                    r["side"].upper(),
                    self.tr(r["role"].title()) if r.get("role") else "—",
                    fiat,
                    r.get("payment_method") or "—",
                    str(r["sats_amount"])
                    if r.get("sats_amount") not in (0, "0", None, "")
                    else "—",
                    str(r.get("fee", "—"))
                    if r.get("sats_amount") not in (0, "0", None, "")
                    else "—",
                    status_text,
                    next_action,
                    str(count) if count else "",
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, oid)
            self.tables[idx].addTopLevelItem(item)
            if oid == self.selected:
                selected = (idx, item)
        self.groups.blockSignals(True)
        for i, tree in enumerate(self.tables):
            self.groups.setTabText(
                i, f"{self.tr(GROUPS[i])} ({tree.topLevelItemCount()})"
            )
            for col in range(9):
                tree.resizeColumnToContents(col)
                tree.setColumnWidth(
                    col, min(tree.columnWidth(col) + 8, 320 if col == 7 else 200)
                )
        if selected:
            self.groups.setCurrentIndex(selected[0])
            self.tables[selected[0]].setCurrentItem(selected[1])
        else:
            if not self.tables[0].topLevelItemCount():
                self.groups.setCurrentIndex(
                    next(
                        (i for i, t in enumerate(self.tables) if t.topLevelItemCount()),
                        0,
                    )
                )
            tree = self.tables[self.groups.currentIndex()]
            tree.setCurrentItem(tree.topLevelItem(0))
        self.groups.blockSignals(False)
        for tree in self.tables:
            tree.blockSignals(False)
        if unread > getattr(self, "unread", 0) or notices:
            QApplication.alert(self.c.book.window(), 4000)
        self.unread = unread
        self.c.book.pages.setTabText(
            1, f"{self.tr('My Trades')} ({unread})" if unread else self.tr("My Trades")
        )
        self.choose()
        self.detail()
        return (
            self.tr("incomplete")
            if result["errors"]
            else " • ".join(notices) or self.tr("Synced")
        )

    def detail(self):
        oid = self.selected
        r = self.view.get(oid, {})
        lines = [oid] if oid else [self.tr("Select order")]
        if r:
            lines.append(
                f"{r['side'].upper()} • {r.get('role', '')} • {r['status']} • gross {r.get('sats_amount', '—')} sats • estimated fee {r.get('fee', '—')} sats"
            )
            for name, data in self.lines:
                if oid == (data.get("order_id") or (data.get("order") or {}).get("id")):
                    lines.append(
                        name
                        + "  "
                        + str(data.get("result") or data.get("next_step") or "")
                    )
        diagnostics = "\n".join(lines + getattr(self, "errors", []))
        if self.diagnostics.toPlainText() != diagnostics:
            self.diagnostics.setPlainText(diagnostics)
        details = self.tr("Select order")
        if r:
            key, _, _ = guidance(r, monotonic() < self.until)
            if r.get("historical_evidence"):
                key = "cancelled"
            if r.get("verified") and not r.get("starting"):
                role = self.tr(r["role"].title()) if r.get("role") else "—"
                amount = r.get("fiat_amount") or "—"
                low = r.get("min_amount") or r.get("fiat_amount_min")
                high = r.get("max_amount") or r.get("fiat_amount_max")
                if r.get("status") == "pending" and low and high:
                    amount = f"{low}–{high}"
                details = (
                    f"{self.tr('Order')} • {r['side'].upper()}    {self.tr('You')} • {role}\n"
                    f"{self.tr('Fiat amount')} • {amount} {r.get('fiat_currency', '')}\n"
                    f"{self.tr('Payment method')} • {r.get('payment_method') or '—'}"
                )
            else:
                details = translate(key, self.language())
            if r.get("sats_amount") not in (0, "0", None, ""):
                details += f"\n{r['sats_amount']} sats • {self.tr('Fee')} ≈ {r.get('fee', '—')} sats"
            if (
                r.get("verified")
                and r.get("status") == "pending"
                and r.get("expires_at")
            ):
                details += f"\n{self.tr('Expiration')} • {r['expires_at']}"
        if self.c.orders.toPlainText() != details:
            self.c.orders.setPlainText(details)
        thread = self.threads.get(oid, {})
        signature = (
            oid,
            bool(thread.get("truncated")),
            oid in self.blocked,
            tuple(chat_lines(thread)),
        )
        if signature == getattr(self, "_rendered_chat", None):
            self.update()
            return
        self._rendered_chat = signature
        self.messages.clear()
        if thread.get("truncated"):
            self.messages.addItem(self.tr("Relay history incomplete"))
        if oid in self.blocked:
            self.messages.addItem(
                self.tr("Delivery unknown • Send disabled until reconciled")
            )
        for _mid, sender, stamp, text in chat_lines(thread):
            mine = sender == "me"
            item = QListWidgetItem(
                f"{self.tr('You' if mine else 'Peer')}  ·  {stamp}   {text}"
            )
            item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight if mine else Qt.AlignmentFlag.AlignLeft
            )
            self.messages.addItem(item)
        self.messages.scrollToBottom()
        self.update()

    def language(self):
        from PyQt6.QtCore import QLocale

        config = self.c.config
        if config is not None:
            language = getattr(config, "LOCALIZATION_LANGUAGE", None)
            if isinstance(language, str) and language:
                return language
        return QLocale().name()

    def fresh(self):
        return (
            monotonic()
            < min(
                self.until,
                self.view.get(self.selected, {}).get("fresh_until", self.until),
            )
            and self.selected not in self.c.private_live.dirty
        )

    def allowed(self):
        return actions(self.view.get(self.selected, {})) if self.fresh() else []

    def update_progress(self):
        row = self.view.get(self.selected)
        stage = STAGES.get(row.get("status")) if row else None
        if (
            stage is None
            or not row.get("verified")
            or not self.c.opened()
            or not self.fresh()
            or self.c.locked
        ):
            self.timeline.hide()
            self.trade_progress.hide()
            return
        self.timeline.setText(
            "   ›   ".join(
                ("✓ " if i < stage else "● " if i == stage else "○ ") + self.tr(label)
                for i, label in enumerate(STEPS)
            )
        )
        self.timeline.show()
        self.trade_progress.setValue(stage)
        self.trade_progress.show()

    def update(self, *args):
        editing = self.tabs.currentIndex() == 2
        self.groups.setVisible(not editing)
        self.guide.setVisible(not editing)
        if editing:
            self.timeline.hide()
            self.trade_progress.hide()
        else:
            self.update_progress()
        c = self.c
        opened = c.opened()
        status = "Offline"
        if opened:
            if c.reading():
                status = "Syncing"
            elif c.failures:
                status = "Reconnecting"
            elif self.until > monotonic():
                status = "Live"
        self.connection.setText(self.tr(status))
        idle = not c.busy and not c.reviewing
        self.unlock.setVisible(not opened)
        self.create.setVisible(not opened)
        for w in (self.unlock, self.create, c.go):
            w.setEnabled(idle)
        c.vault_lock.setEnabled(opened or c.busy)
        browsing = opened and not c.reviewing and (idle or c.reading())
        self.refresh.setEnabled(browsing)
        idx = self.groups.currentIndex()
        self.archive.setVisible(
            idx in (2, 4) and bool(self.view.get(self.selected, {}).get("attempt_key"))
        )
        self.archive.setEnabled(browsing)
        self.archive.setText(self.tr("Restore" if idx == 4 else "Archive until lock"))
        usable = browsing and not c.locked and c.queued_new is None
        if hasattr(c.book, "new_order"):
            c.book.new_order.setEnabled(browsing and not c.locked)
        valid = self.valid_terms()
        self.validation.setVisible(not valid)
        self.publish.setEnabled(
            usable
            and valid
            and self.currencies_fresh()
            and c.currency.currentText() in self.node_currencies
        )
        allowed = self.allowed()
        key, actor, primary_action = guidance(
            self.view.get(self.selected, {}),
            opened and not c.locked and self.fresh(),
        )
        row = self.view.get(self.selected, {})
        if (
            self.just_opened
            and self.just_opened[0] == self.selected
            and row.get("starting")
        ):
            key = self.just_opened[1]
        elif row.get("historical_evidence"):
            key = "cancelled"
        elif self.selected in self.c.private_live.dirty:
            key = "checking"
        elif (
            row.get("authenticated")
            and row.get("status") in DONE
            and not row.get("verified")
        ):
            key = "cached_terminal"
        message = translate(key, self.language())
        if self.fresh() and row.get("verified"):
            if key in ("generate_invoice", "pay_escrow") and row.get("sats_amount"):
                fee = row["fee"]
                total = int(row["sats_amount"]) + (fee if key == "pay_escrow" else -fee)
                message += f"  {total} sats • {self.tr('Fee')} {fee} sats"
            elif key in ("send_fiat", "verify_fiat_release"):
                message += f"  {row.get('fiat_amount', '—')} {row.get('fiat_currency', '')} • {row.get('payment_method', '')}"
            scope = (self.selected, row.get("attempt_key"))
            if primary_action and self.turn_alerts.get(scope) != primary_action:
                QApplication.alert(c.book.window(), 2500)
            self.turn_alerts[scope] = primary_action
        if key == "completed":
            message += " " + self.tr("settlement_note")
        if self.guide.text() != message:
            self.guide.setText(message)
        style = (
            "font-weight: bold; border: 1px solid palette(mid);border-radius: 6px;"
            if actor == "you"
            else "border: 1px solid palette(mid); border-radius: 6px;"
        )
        if self.guide.styleSheet() != style:
            self.guide.setStyleSheet(style)
        for name, b in self.buttons.items():
            b.setVisible(
                not editing
                and (
                    name in allowed
                    or (name == "order.chat" and self.selected in self.threads)
                )
            )
            primary = name == primary_action and name in allowed
            if b.font().bold() != primary:
                font = b.font()
                font.setBold(primary)
                b.setFont(font)
            b.setEnabled(
                (
                    opened and (self.selected in self.threads or name in allowed)
                    if name == "order.chat"
                    else (
                        browsing and not c.locked and c.queued_rate is None
                        if name == "order.rate"
                        else browsing
                        and not c.locked
                        and c.queued_action is None
                        and c.preflight is None
                    )
                )
                and (
                    not name.startswith("Pay ")
                    or bool(
                        c.request and c.request[:2] == (self.selected, name.split()[1])
                    )
                )
            )
        can_chat = self.selected in self.threads and bool(self.selected)
        chat_ready = (
            opened
            and not c.locked
            and not c.reviewing
            and can_chat
            and self.selected not in self.blocked
            and c.queued_chat is None
            and not c.chat_job
            and (idle or c.reading())
        )
        self.send.setEnabled(chat_ready)
        compose_enabled = bool(
            opened and self.selected and self.selected in self.threads
        )
        if self.input.isEnabled() != compose_enabled:
            self.input.setEnabled(compose_enabled)
        self.input.setReadOnly(c.queued_chat is not None)
        if self.messages.isVisible() and self.c.book.window().isActiveWindow():
            self.seen.update(self.threads.get(self.selected, {}).get("unread", []))

        unread = 0
        for tree in self.tables:
            for i in range(tree.topLevelItemCount()):
                item = tree.topLevelItem(i)
                oid = item.data(0, Qt.ItemDataRole.UserRole)
                ids = set(self.threads.get(oid, {}).get("unread", []))
                if oid == self.selected:
                    ids -= self.seen
                count = len(ids)
                unread += count
                label = str(count) if count else ""
                if item.text(8) != label:
                    item.setText(8, label)

        self.unread = unread
        label = f"{self.tr('My Trades')} ({unread})" if unread else self.tr("My Trades")
        if self.c.book.pages.tabText(1) != label:
            self.c.book.pages.setTabText(1, label)

    def act(self, name):
        if name == "order.chat":
            if not self.c.opened():
                return
            self.tabs.setCurrentIndex(1)
            self.c.focus = True
            self.c.next_chat_poll = 0
            if self.selected not in self.threads:
                self.c.next_poll = 0
                self.c.refresh()
            self.update()
            if self.input.isEnabled():
                self.input.setFocus()
        elif name in self.allowed():
            self.c.invoke(name, self.selected)

    def send_chat(self):
        if self.send.isEnabled() and self.input.text().strip():
            self.c.invoke("order.chat", self.selected)
