"""Editors for integral Mostro 0.17.1 order terms."""

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import QLineEdit, QSpinBox


class HintEdit(QLineEdit):
    def focusInEvent(self, event):
        self.hint = self.placeholderText()
        self.setPlaceholderText("")
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.setPlaceholderText(getattr(self, "hint", ""))


class WholeFiat(QIntValidator):
    """Keep fractional input visible but never round it for the integer CLI."""

    def amount(self, text):
        units, sep, fraction = text.partition(self.locale().decimalPoint())
        if not units.isdecimal() or (sep and fraction not in ("0", "00")):
            return 0
        value, valid = self.locale().toInt(units)
        return value if valid and self.bottom() <= value <= self.top() else 0

    def validate(self, text, pos):
        if self.amount(text):
            state = self.State.Acceptable
        elif all(
            c.isdecimal() or c in (".", ",", self.locale().decimalPoint()) for c in text
        ):
            state = self.State.Intermediate
        else:
            state = self.State.Invalid
        return state, text, pos


class Number(HintEdit):
    def __init__(self, hint, maximum, *, fiat=False):
        super().__init__()
        self.setAccessibleName(hint)
        self.setPlaceholderText(hint)
        self.setMaxLength(16)
        self.setValidator((WholeFiat if fiat else QIntValidator)(1, maximum, self))

    def value(self):
        if isinstance(self.validator(), WholeFiat):
            return self.validator().amount(self.text())
        if not self.hasAcceptableInput():
            return 0
        return self.validator().locale().toInt(self.text())[0]

    def setValue(self, value):
        self.setText(str(value) if value else "")


class DefaultSpin(QSpinBox):
    def focusInEvent(self, event):
        super().focusInEvent(event)
        QTimer.singleShot(0, self.selectAll)
