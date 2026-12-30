from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic

from electrum import constants
from electrum.i18n import _
from electrum.plugin import BasePlugin, hook
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .backend import node_info, refresh
from .config import (
    DEFAULT_RELAYS,
    DEV_KEY,
    DEV_RELAY,
    Problem,
    Settings,
    guard,
    legacy,
    normalize_key,
)
from .guidance_i18n import translate
from .inputs import DefaultSpin, HintEdit, Number
from .live import PublicLive
from .trades import Trades

KEY = "plugins.mostro.testnet4"
PREFERENCES = "mostro_testnet4_public_settings"


def preference_keys():
    return tuple(
        k.replace("testnet4", constants.net.NET_NAME) for k in (KEY, PREFERENCES)
    )


def preferences(config):
    for key in preference_keys():
        saved = config.get(key)
        if isinstance(saved, dict):
            try:
                cfg = Settings(**saved)
                cfg.validate()
                return asdict(cfg)
            except (Problem, TypeError, ValueError):
                continue
    if (
        constants.net.NET_NAME == "testnet4"
        and (Path(config.path) / "mostro-testnet4.json").exists()
    ):
        return {"key": DEV_KEY, "relays": DEV_RELAY}
    return {
        "key": (
            "da23a31d75572138ab8149911a04224812a34bda679caba7cb1824fdf7c592ec"
            if constants.net.NET_NAME == "mainnet"
            else ""
        ),
        "relays": DEFAULT_RELAYS,
    }


def fetch(queue, cfg, path, network, cancel, read_currencies=True):
    try:
        if not legacy(cfg, network):
            currencies = node_info(cfg, path, network, cancel)
            queue.put((refresh(cfg, path, network, cancel), currencies))
            return
        orders = refresh(cfg, path, network, cancel)
        try:
            currencies = (
                node_info(cfg, path, network, cancel) if read_currencies else None
            )
        except (Problem, OSError, ValueError):
            currencies = None
        queue.put((orders, currencies))
    except Problem as exc:
        queue.put(str(exc))
    except Exception:  # noqa: BLE001 - never expose raw worker exceptions to Qt
        queue.put("Unexpected backend failure")


class Book(QDialog):
    tab_pos = 1000

    def __init__(self, parent, plugin, wallet=None):
        super().__init__(parent)
        self.wallet = wallet
        if wallet is not None:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.plugin = plugin
        self.fresh_until = 0
        self.orders = []
        self.results = Queue()
        self.cancel = Event()
        self.live = PublicLive()
        self.live_after = 0
        self.live_timer = QTimer(self)
        self.live_timer.timeout.connect(self.live_tick)
        self.setWindowTitle("Mostro • " + constants.net.NET_NAME)
        self.resize(980, 560)
        outer = QVBoxLayout(self)
        self.pages = QTabWidget()
        outer.addWidget(self.pages)
        book, trades, settings = QWidget(), QWidget(), QWidget()
        self.pages.addTab(book, self.tr_order("Order Book"))
        self.pages.addTab(trades, self.tr_order("My Trades"))
        self.pages.addTab(settings, self.tr_order("Settings"))
        self.trades = QVBoxLayout(trades)
        self.panel = Trades(self) if wallet is not None else None
        if self.panel is None:
            self.trades.addWidget(QLabel("Use the main wallet Mostro tab for trading."))
        layout = QVBoxLayout(book)
        layout.addWidget(
            QLabel(
                _(
                    "Public pending orders · Limited snapshot · Availability is not guaranteed."
                )
            )
        )
        self.form = QFormLayout()
        settings_layout = QVBoxLayout(settings)
        settings_layout.addLayout(self.form)
        self.form.addRow(
            self.tr_order("Network"), QLabel("Bitcoin " + constants.net.NET_NAME)
        )
        self.identity_label = QLabel(_("See My Trades for local identity"))
        self.identity_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.form.addRow(self.tr_order("Identity"), self.identity_label)
        saved = preferences(plugin.config)
        self.inputs = []
        for name, label in (
            ("binary", _("Embedded Mostro CLI")),
            ("key", _("Mostro (npub / hex)")),
            ("relays", _("Relays (wss://, comma-separated)")),
        ):
            field = QLineEdit(saved.get(name, ""))
            self.form.addRow(label, field)
            if not self.inputs:
                field.setText("embedded")
                field.setReadOnly(True)
            self.inputs.append(field)
        self.restore = restore = QPushButton(_("Restore default relays"))
        restore.clicked.connect(lambda: self.inputs[2].setText(DEFAULT_RELAYS))
        self.form.addRow(restore)
        self.check_button = QPushButton(
            _("Check each relay for signed node information")
        )
        self.check_button.clicked.connect(self.check_relays)
        self.form.addRow(self.check_button)
        self.relay_status = QLabel()
        self.relay_status.setTextFormat(Qt.TextFormat.PlainText)
        self.relay_status.setWordWrap(True)
        self.form.addRow(self.relay_status)
        self.check_timer = QTimer(self)
        self.check_timer.timeout.connect(self.check_results)
        self.check_queue = Queue()
        self.interval = DefaultSpin()
        self.interval.setRange(0, 3600)
        self.interval.setValue(saved.get("interval", 30))
        self.form.addRow(_("Refresh seconds (0 off, minimum 30)"), self.interval)
        self.button = QPushButton(self.tr_order("Save and refresh"))
        self.button.clicked.connect(lambda: self.start(apply=True))
        settings_layout.addWidget(self.button)
        settings_layout.addStretch()
        manual = QPushButton(self.tr_order("Refresh"))
        manual.clicked.connect(lambda: self.start())
        toolbar = QHBoxLayout()
        toolbar.addWidget(manual)
        if self.panel:
            self.new_order = QPushButton(self.tr_order("New order"))
            self.new_order.setEnabled(False)
            self.new_order.clicked.connect(self.open_new_order)
            toolbar.addWidget(self.new_order)
        layout.addLayout(toolbar)
        self.manual = manual
        filters = QHBoxLayout()
        layout.addLayout(filters)
        self.side = QComboBox()
        self.side.addItems([self.tr_order("All sides"), "BUY", "SELL"])
        filters.addWidget(self.side)
        self.side.currentIndexChanged.connect(self.render)
        self.filters = []
        for placeholder in (
            self.tr_order("Currency"),
            self.tr_order("Fiat amount"),
            self.tr_order("Payment method"),
        ):
            field = (
                Number(placeholder, 1000000, fiat=True)
                if len(self.filters) == 1
                else HintEdit()
            )
            field.setPlaceholderText(placeholder)
            field.textChanged.connect(self.render)
            filters.addWidget(field)
            self.filters.append(field)
        self.tree = QTreeWidget()
        if self.panel:
            self.tree.itemDoubleClicked.connect(self.panel.select)
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(
            [
                self.tr_order("Side"),
                _("Fiat"),
                _("Min"),
                _("Max"),
                self.tr_order("Method"),
                _("Premium %"),
                _("Sats"),
                self.tr_order("Created UTC"),
                _("Order ID"),
            ]
        )
        self.tree.setColumnHidden(8, True)
        layout.addWidget(self.tree)
        if self.panel:
            footer = QHBoxLayout()
            self.summary = QLabel(self.tr_order("Select order"))
            self.summary.setTextFormat(Qt.TextFormat.PlainText)
            footer.addWidget(self.summary, 1)
            self.take = QPushButton(self.tr_order("Take order"))
            self.take.setEnabled(False)
            self.take.clicked.connect(
                lambda: self.panel.select(self.tree.currentItem())
            )
            self.tree.itemSelectionChanged.connect(self.describe)
            footer.addWidget(self.take)
            layout.addLayout(footer)
        self.status = QLabel(_("Enter a verified Mostro key and refresh."))
        self.last = QLabel(_("Last update: never"))
        for label in (self.status, self.last):
            label.setTextFormat(Qt.TextFormat.PlainText)
            outer.addWidget(label)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.finish)
        self.age = QTimer(self)
        self.age.timeout.connect(self.check_age)
        self.age.start(5000)
        self.auto = QTimer(self)
        self.auto.setSingleShot(True)
        self.auto.timeout.connect(self.auto_refresh)
        self.finished.connect(self.shutdown)
        for widget in self.inputs:
            widget.textChanged.connect(self.settings_changed)
        self.interval.valueChanged.connect(self.settings_changed)
        if saved.get("binary") and self.interval.value():
            self.auto.start(500)

    def open_new_order(self):
        if not self.panel or not self.new_order.isEnabled():
            return
        self.pages.setCurrentIndex(1)
        self.panel.desk.reset_form()

    def tr_order(self, key):
        from PyQt6.QtCore import QLocale

        language = getattr(self.plugin.config, "LOCALIZATION_LANGUAGE", None)
        return translate(key, language or QLocale().name())

    def describe(self):
        item = self.tree.currentItem()
        if item is None or not item.isSelected():
            self.take.setEnabled(False)
            self.summary.setText(self.tr_order("Select order"))
            return
        fixed = item.text(2) == item.text(3)
        verb = (
            self.tr_order("Buy sats")
            if item.text(0) == "SELL"
            else self.tr_order("Sell sats")
        )
        self.summary.setText(
            f"{verb} · {item.text(2)} {item.text(1)} · {item.text(4)} · {item.text(5)}% · {item.text(6)}"
            if fixed
            else f"{verb} · {item.text(2)}–{item.text(3)} {item.text(1)} · {item.text(4)} · {item.text(5)}%"
        )
        self.take.setEnabled(monotonic() < self.fresh_until)

    def check_age(self):
        if (
            self.fresh_until
            and monotonic() > self.fresh_until
            and not self.poll.isActive()
        ):
            self.fresh_until = 0
            if self.panel:
                self.take.setEnabled(False)
            self.status.setText(_("Stale snapshot • Refresh before accepting an order"))

    def settings_changed(self, *_):
        self.relay_status.clear()

    def auto_refresh(self):
        if getattr(self, "cfg", None) is None:
            self.refresh_saved()
        else:
            self.start()

    def refresh_saved(self):
        saved = preferences(self.plugin.config)
        if not saved.get("binary"):
            return
        for field, key in zip(self.inputs, ("binary", "key", "relays"), strict=True):
            field.setText("embedded" if key == "binary" else saved[key])
        self.interval.setValue(saved["interval"])
        if saved["interval"]:
            self.start(apply=True)

    def reject(self):
        if self.wallet is None:
            super().reject()

    def live_tick(self):
        if self.cancel.is_set() or self.poll.isActive():
            return
        if monotonic() < self.live_after:
            return
        if not self.live.changed.is_set():
            return
        self.live.changed.clear()
        self.live_after = monotonic() + 0.25
        self.start(from_event=True)

    def check_relays(self):
        if self.check_timer.isActive() or self.cancel.is_set():
            return
        try:
            network = constants.net.NET_NAME
            guard(network)
            cfg = Settings(
                "embedded",
                normalize_key(self.inputs[1].text()),
                self.inputs[2].text(),
                0,
            )
            cfg.validate()
        except Problem as exc:
            self.relay_status.setText(str(exc))
            return
        path = self.plugin.config.path
        self.check_button.setEnabled(False)
        self.relay_status.setText(_("Checking relays…"))
        self.check_timer.start(100)

        def probe():
            lines = []
            for relay in cfg.relays.split(","):
                if self.cancel.is_set():
                    return
                try:
                    node_info(
                        Settings("embedded", cfg.key, relay, 0),
                        path,
                        network,
                        self.cancel,
                        probe=True,
                    )
                except (Problem, OSError, ValueError):
                    lines.append(relay + " — no verified reply")
                else:
                    lines.append(relay + " — verified")
            self.check_queue.put((cfg, "\n".join(lines)))

        Thread(target=probe, daemon=True).start()

    def check_results(self):
        try:
            cfg, report = self.check_queue.get_nowait()
        except Empty:
            return
        self.check_timer.stop()
        self.check_button.setEnabled(True)
        try:
            if (normalize_key(self.inputs[1].text()), self.inputs[2].text()) == (
                cfg.key,
                cfg.relays,
            ):
                self.relay_status.setText(report)
        except Problem:
            self.relay_status.clear()

    def reset(self):
        self.relay_status.clear()
        self.live_timer.stop()
        self.live.close()
        self.live.changed.clear()
        if self.panel and (self.panel.opened() or self.panel.busy):
            self.panel.lock_vault()
        self.auto.stop()
        if self.panel:
            self.panel.desk.set_node_currencies(None)
        self.fresh_until = 0
        self.orders = []
        self.render()
        self.last.setText(_("Last update: never"))
        self.status.setText(_("Refresh to apply changes."))

    def shutdown(self):
        self.check_timer.stop()
        self.live_timer.stop()
        self.live.close()
        self.auto.stop()
        self.poll.stop()
        self.age.stop()
        self.cancel.set()
        if self.panel:
            self.panel.shutdown()
        if hasattr(self, "worker"):
            self.worker.join(1)

    def busy(self, value):
        self.button.setEnabled(not value)
        self.manual.setEnabled(not value)

    def start(self, *, from_event=False, apply=False):
        if self.poll.isActive() or self.cancel.is_set():
            return
        previous = getattr(self, "cfg", None)
        try:
            guard(constants.net.NET_NAME)
            if (
                self.plugin.config.get_selected_chain().NET_NAME
                != constants.net.NET_NAME
            ):
                raise Problem("Network changed")
            if apply or previous is None:
                normalize_key(self.inputs[1].text())
                cfg = Settings(
                    "embedded",
                    normalize_key(self.inputs[1].text()),
                    self.inputs[2].text(),
                    self.interval.value(),
                )
                cfg.validate()
                changed = previous is not None and cfg != previous
                if changed:
                    if self.panel and (
                        self.panel.opened() or self.panel.busy or self.panel.reviewing
                    ):
                        raise Problem("Lock the vault before changing settings")
                    self.reset()
                for pref in preference_keys():
                    if self.plugin.config.get(pref) != asdict(cfg):
                        self.plugin.config.set_key(pref, asdict(cfg), save=True)
            else:
                cfg = previous
                cfg.validate()
        except Problem as exc:
            self.status.setText(_(str(exc)))
            return
        self.auto.stop()
        self.busy(True)
        if monotonic() >= self.fresh_until:
            self.status.setText(_("Checking backend and reading relays…"))
        self.cfg = cfg
        if cfg.interval:
            self.live.start(
                cfg,
                self.plugin.config.path,
                constants.net.NET_NAME,
            )
            self.live_timer.start(250)
        else:
            self.live_timer.stop()
            self.live.close()
        self.read_currencies = not (
            from_event and self.panel and self.panel.desk.currencies_fresh()
        )
        self.worker = Thread(
            target=fetch,
            args=(
                self.results,
                cfg,
                self.plugin.config.path,
                constants.net.NET_NAME,
                self.cancel,
                self.read_currencies,
            ),
            daemon=True,
        )
        self.worker.start()
        self.poll.start(100)

    def finish(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            return
        self.poll.stop()
        self.busy(False)
        if isinstance(result, str):
            if self.panel:
                self.panel.desk.set_node_currencies(None)
            self.fresh_until = 0
            self.status.setText(
                _(result)
                + (
                    " • " + self.tr_order("Stale snapshot")
                    if self.orders
                    else " • " + self.tr_order("Snapshot unavailable")
                )
            )
            self.plugin.logger.warning("Mostro public read failed")
        else:
            self.fresh_until = monotonic() + 60
            result, currencies = result
            self.orders = result
            if self.panel and self.read_currencies:
                self.panel.desk.set_node_currencies(currencies)
            self.last.setText(
                _("Last update: ")
                + datetime.now().astimezone().isoformat(timespec="seconds")
            )
            self.status.setText(
                self.tr_order("Pending orders") + " • " + str(len(result))
            )
            self.render()
        if self.cfg.interval:
            self.auto.start(self.cfg.interval * 1000)

    def render(self):
        item = self.tree.currentItem()
        selected = (
            tuple(item.text(i) for i in range(9))
            if item and item.isSelected()
            else None
        )
        self.tree.clear()
        side = ("", "buy", "sell")[self.side.currentIndex()]
        filters = [f.text().strip() for f in self.filters]
        if filters[1]:
            if not self.filters[1].hasAcceptableInput():
                return
            filters[1] = str(self.filters[1].value())
        for o in self.orders:
            if o.matches(side, *filters):
                item = QTreeWidgetItem(
                    self.tree,
                    [
                        o.side.upper(),
                        o.currency,
                        str(o.low),
                        str(o.high),
                        o.method,
                        str(o.premium),
                        str(o.sats) if o.sats else self.tr_order("Market price"),
                        o.created,
                        o.id,
                    ],
                )
                if selected and selected == tuple(item.text(i) for i in range(9)):
                    self.tree.setCurrentItem(item)


class Plugin(BasePlugin):
    dialog = None

    def __init__(self, *args):
        self.books = {}
        super().__init__(*args)
        if isinstance(QApplication.instance(), QApplication):
            for window in QApplication.topLevelWidgets():
                if (
                    getattr(window, "config", None) is self.config
                    and isinstance(getattr(window, "tabs", None), QTabWidget)
                    and getattr(window, "wallet", None) is not None
                ):
                    self.load_wallet(window.wallet, window)

    @hook
    def load_wallet(self, wallet, window):
        if (
            window.config is not self.config
            or constants.net.NET_NAME not in ("mainnet", "testnet4")
            or self.config.get_selected_chain().NET_NAME != constants.net.NET_NAME
        ):
            return
        if window in self.books:
            if self.books[window].wallet is wallet:
                return
            self.on_close_window(window)
        book = self.books[window] = Book(window.tabs, self, wallet)
        window.tabs.addTab(book, "Mostro")

    @hook
    def on_close_window(self, window):
        book = self.books.pop(window, None)
        if book is not None:
            book.shutdown()
            window.tabs.removeTab(window.tabs.indexOf(book))
            book.deleteLater()

    @hook
    def close_wallet(self, wallet):
        for window, book in list(self.books.items()):
            if book.wallet is wallet:
                self.on_close_window(window)

    def requires_settings(self):
        return True

    def settings_dialog(self, parent):
        dialog = self.dialog = Book(parent, self)
        try:
            dialog.pages.setCurrentIndex(2)
            dialog.exec()
        finally:
            dialog.shutdown()
            dialog.deleteLater()
            self.dialog = None

    def on_close(self):
        for window in list(self.books):
            self.on_close_window(window)
        if self.dialog:
            self.dialog.reject()
