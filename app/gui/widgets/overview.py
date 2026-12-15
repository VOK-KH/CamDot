"""The Overview strip above the bottom tools: the totals for the current tab."""
from app.core.i18n import tr
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class OverviewPanel(QWidget):
    """A title line, two rows of readings, and a bar for how much of the list is done."""

    ROWS = 2
    MIN_HEIGHT = 68
    MAX_HEIGHT = 104
    close_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("overviewPanel")
        self.setMinimumHeight(self.MIN_HEIGHT)
        self.setMaximumHeight(self.MAX_HEIGHT)
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 2, 4, 2)
        column.setSpacing(1)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(5)
        glyph = QLabel()
        glyph.setProperty("iconName", "activity")
        self.title = QLabel(tr("Overview"))
        self.title.setObjectName("overviewTitle")
        self.close_btn = QToolButton()
        self.close_btn.setObjectName("overviewClose")
        self.close_btn.setProperty("iconName", "win-close")
        self.close_btn.setToolTip("Hide the overview (Ctrl+Shift+O)")
        self.close_btn.setIconSize(QSize(11, 11))
        self.close_btn.clicked.connect(self.close_clicked)
        head.addWidget(glyph)
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.close_btn)
        column.addLayout(head)

        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(0)
        column.addLayout(self.grid)

        self.bar = QProgressBar()
        self.bar.setObjectName("overviewBar")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.hide()
        column.addWidget(self.bar)
        column.addStretch(1)
        self._values = {}

    def show_readings(self, title, readings):
        """Fill the strip from `readings`, a sequence of (name, text) pairs."""
        self.title.setText(title)
        names = [name for name, _text in readings]
        if names != list(self._values):
            self._rebuild(names)
        for name, text in readings:
            self._values[name].setText(text)

    def show_progress(self, done, total):
        """Fill the bar to `done` of `total` items; no bar for an empty total."""
        self.bar.setVisible(total > 0)
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(done)

    def reading(self, name):
        """The value label for `name`, so callers can read what is on screen."""
        return self._values[name].text()

    def _rebuild(self, names):
        """Lay the cells out again; only a tab switch changes the names."""
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._values = {}
        # A value that grows must not shove its neighbours sideways every tick.
        width = self.fontMetrics().horizontalAdvance("888.8 MB/s")
        for index, name in enumerate(names):
            label = QLabel(f"{name}:")
            label.setObjectName("overviewName")
            pair, row = divmod(index, self.ROWS)
            label.setContentsMargins(14 if pair else 0, 0, 0, 0)
            value = QLabel("—")
            value.setObjectName("overviewValue")
            value.setMinimumWidth(width)
            self.grid.addWidget(label, row, pair * 2)
            self.grid.addWidget(value, row, pair * 2 + 1)
            self._values[name] = value
        # Spare width goes after the last reading, so the pairs stay together.
        spare = -(-len(names) // self.ROWS) * 2
        for column in range(max(self.grid.columnCount(), spare + 1)):
            self.grid.setColumnStretch(column, 1 if column == spare else 0)
