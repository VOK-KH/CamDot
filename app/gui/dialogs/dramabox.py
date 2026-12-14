"""Find DramaBox dramas by title or trend and hand the picked ones to the grabber."""
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from app.core import dramabox_catalog as catalog
from app.core.i18n import tr


class DramaBoxDialog(QDialog):
    """Titles load on a background thread; only the newest request is shown.

    Another site's window overrides the texts and lists below, and `_browse`.
    """

    TITLE = "Browse DramaBox"
    SEARCH_HINT = "Search DramaBox titles…"
    NOTE = "Only episodes DramaBox offers for free are added."
    ADD_LABEL = "Add free episodes"
    BROWSE_MODES = (
        ("trending", "Trending"), ("latest", "Latest"),
        ("must-sees", "Must-sees"), ("hidden-gems", "Hidden gems"),
    )
    LANGUAGES = catalog.LANGUAGES

    loaded = Signal(int, object, str)

    def __init__(self, lang=catalog.DEFAULT_LANGUAGE, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr(self.TITLE))
        self.resize(720, 560)
        self._request = 0
        self._fetch = None
        self._page = 0
        self.loaded.connect(self._on_loaded)

        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr(self.SEARCH_HINT))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self._search)
        bar.addWidget(self.search_edit, 1)
        self.search_btn = self._button(tr("Search"), self._search)
        bar.addWidget(self.search_btn)
        self.lang_combo = QComboBox()
        for code, name in self.LANGUAGES:
            self.lang_combo.addItem(name, code)
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(lang)))
        self.lang_combo.currentIndexChanged.connect(lambda _index: self._load())
        bar.addWidget(self.lang_combo)
        self.lang_combo.setVisible(bool(self.LANGUAGES))
        layout.addLayout(bar)

        modes = QHBoxLayout()
        self.mode_btns = {}
        for mode, label in self.BROWSE_MODES:
            button = self._button(tr(label), lambda _=False, m=mode: self._browse(m))
            button.setCheckable(True)
            self.mode_btns[mode] = button
            modes.addWidget(button)
        modes.addStretch(1)
        layout.addLayout(modes)

        self.list = QTreeWidget()
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setHeaderLabels([tr("Name"), tr("Tags"), tr("Episodes")])
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(1, 220)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.list.itemSelectionChanged.connect(self._on_selection)
        self.list.itemDoubleClicked.connect(lambda *_args: self.accept())
        layout.addWidget(self.list, 1)

        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setFixedHeight(90)
        self.summary.setPlaceholderText(tr("Select a drama to read about it."))
        layout.addWidget(self.summary)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status, 1)
        self.more_btn = self._button(tr("More"), lambda: self._load(self._page + 1))
        self.more_btn.setEnabled(False)
        status_row.addWidget(self.more_btn)
        layout.addLayout(status_row)
        layout.addWidget(QLabel(tr(self.NOTE)))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.add_btn = buttons.addButton(
            tr(self.ADD_LABEL), QDialogButtonBox.ButtonRole.AcceptRole)
        self.add_btn.setAutoDefault(False)
        self.add_btn.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _button(self, text, slot):
        button = QPushButton(text)
        # Enter in the search field must search, not press a button.
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        return button

    def showEvent(self, event):
        super().showEvent(event)
        if self._fetch is None:
            self._browse(self.BROWSE_MODES[0][0])

    def language(self):
        return self.lang_combo.currentData()

    def selected_urls(self):
        return [
            item.data(0, Qt.ItemDataRole.UserRole)["url"]
            for item in self.list.selectedItems()
        ]

    def _search(self):
        query = self.search_edit.text().strip()
        if not query:
            return
        self._fetch = lambda lang, page: catalog.search(query, lang, page)
        self._mark_mode(None)
        self._load()

    def _browse(self, mode):
        self._fetch = lambda lang, page: catalog.browse(mode, lang, page)
        self._mark_mode(mode)
        self._load()

    def _mark_mode(self, current):
        for mode, button in self.mode_btns.items():
            button.setChecked(mode == current)

    def _load(self, page=1):
        """Show page 1 of the current search or list, or add a later page below it."""
        if self._fetch is None:
            return
        self._request += 1
        request, lang, fetch = self._request, self.language(), self._fetch
        self.more_btn.setEnabled(False)
        if page == 1:
            self._page = 0
            self.list.clear()
            self._on_selection()
        self.status.setText(tr("Loading…"))

        def run():
            result, error = None, ""
            try:
                result = fetch(lang, page)
            except catalog.CatalogError as exc:
                error = str(exc)
            except Exception as exc:
                error = f"Could not read this list: {exc}"
            try:
                self.loaded.emit(request, result, error)
            except RuntimeError:
                pass  # The dialog was closed while this was loading.

        threading.Thread(target=run, daemon=True, name="drama-catalog").start()

    def _on_loaded(self, request, result, error):
        if request != self._request:
            return
        if error:
            self.status.setText(tr(error))
            self.more_btn.setEnabled(self._page > 0)  # Let a failed "More" be retried.
            return
        shown = set(self._all_urls())
        for title in result["titles"]:
            if title["url"] in shown:
                continue  # The site's lists shift between page loads.
            item = QTreeWidgetItem(
                [title["name"], ", ".join(title["tags"]), str(title["episodes"] or "")])
            item.setData(0, Qt.ItemDataRole.UserRole, title)
            self.list.addTopLevelItem(item)
        self._page = result["page"]
        self.more_btn.setEnabled(bool(result["titles"]) and self._page < result["pages"])
        count = self.list.topLevelItemCount()
        if not count:
            self.status.setText(tr("No dramas found."))
        elif result["total"] > count:
            self.status.setText(f"{count} / {result['total']} {tr('dramas')}")
        else:
            self.status.setText(f"{count} {tr('dramas')}")

    def _all_urls(self):
        return [
            self.list.topLevelItem(row).data(0, Qt.ItemDataRole.UserRole)["url"]
            for row in range(self.list.topLevelItemCount())
        ]

    def _on_selection(self):
        items = self.list.selectedItems()
        self.add_btn.setEnabled(bool(items))
        label = tr(self.ADD_LABEL)
        self.add_btn.setText(f"{label} ({len(items)})" if len(items) > 1 else label)
        self.summary.setPlainText(
            items[-1].data(0, Qt.ItemDataRole.UserRole)["summary"] if items else "")
