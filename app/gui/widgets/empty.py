"""Empty-state artwork shown when a table has no rows."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.core import icons
from app.core.i18n import tr


class EmptyTableHint(QWidget):
    """Centered illustration over a table viewport while that table has no rows."""

    def __init__(self, table, message="No items", detail="", actions=(), total=None):
        super().__init__(table.viewport())
        self._table = table
        self._total = total
        self._message = message
        self._filtered = False
        self.setObjectName("emptyTable")

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(8)
        art = self._art = QLabel()
        art.setObjectName("emptyTableArt")
        art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        art.setPixmap(icons.art("empty", "list", 150))
        self._caption = QLabel(message)
        self._caption.setObjectName("emptyTableHint")
        self._caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(art)
        layout.addWidget(self._caption)

        self._detail_source = detail
        self._detail = QLabel(tr(detail))
        self._detail.setObjectName("emptyTableDetail")
        self._detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._detail.setVisible(bool(detail))
        layout.addWidget(self._detail)

        row = QHBoxLayout()
        row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.setSpacing(8)
        self.buttons = []
        for source, slot in actions:
            button = QPushButton(tr(source))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, run=slot: run())
            row.addWidget(button)
            self.buttons.append((button, source))
        layout.addLayout(row)

        self._art_room = self.sizeHint().height()
        table.viewport().installEventFilter(self)
        model = table.model()
        if model is not None:
            model.modelReset.connect(self.sync)
            model.layoutChanged.connect(self.sync)
            model.rowsInserted.connect(self.sync)
            model.rowsRemoved.connect(self.sync)
        self.sync()

    def set_message(self, message):
        self._message = message
        for button, source in self.buttons:
            button.setText(tr(source))
        self._show_text()

    def _show_text(self):
        if self._filtered:
            self._caption.setText(tr("Nothing matches the current filter"))
            self._detail.setText(tr("Clear the search, or tick more boxes under Views."))
        else:
            self._caption.setText(self._message)
            self._detail.setText(tr(self._detail_source))
        for button, _source in self.buttons:
            button.setVisible(not self._filtered)

    def _place(self):
        rect = self._table.viewport().rect()
        self._art.setVisible(rect.height() >= self._art_room)
        self.setGeometry(rect)

    def eventFilter(self, watched, event):
        if watched is self._table.viewport() and event.type() == QEvent.Type.Resize:
            self._place()
        return False

    def sync(self, *_args):
        model = self._table.model()
        empty = model is None or model.rowCount() == 0
        self.setVisible(empty)
        if empty:
            self._filtered = self._total is not None and self._total() > 0
            self._show_text()
            self._place()
            self.raise_()
