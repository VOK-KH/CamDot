"""CamDot's own file browser, used instead of sending the user to the system's file manager."""
import os
import re
from datetime import datetime

from PySide6.QtCore import QDir, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from app.core import icons, sysinfo, theme
from app.core.i18n import tr
from app.core.model import output_file_kind

PATH_ROLE = Qt.ItemDataRole.UserRole
DIR_ROLE = Qt.ItemDataRole.UserRole + 1
COL_NAME, COL_SIZE, COL_DATE = range(3)


def natural_key(name):
    """Sort key that puts Episode 2 before Episode 10."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
            for part in re.split(r"([0-9]+)", name) if part]


def read_folder(path):
    """(name, full path, is folder, size, modified) for each entry; raises OSError."""
    rows = []
    with os.scandir(path) as entries:
        for entry in entries:
            try:
                is_dir, info = entry.is_dir(), entry.stat()
            except OSError:
                continue  # Deleted or locked while we were reading.
            rows.append((entry.name, entry.path, is_dir, info.st_size, info.st_mtime))
    return rows


class FilesDialog(QDialog):
    """Walk folders and open files; with `choose`, pick a folder instead."""

    def __init__(self, folder, parent=None, *, select="", choose=False, title="", places=(),
                 subfolders=None):
        super().__init__(parent)
        self.choose = choose
        self.folder = ""
        self._rows = []
        self._sort = (COL_NAME, False)
        self.setWindowTitle(title or tr("Choose a folder" if choose else "Files"))
        self.resize(760, 500)
        dark = self.palette().color(QPalette.ColorRole.Base).lightness() < 128
        self._color = theme.icon_fg(dark)

        layout = QVBoxLayout(self)
        if choose:
            current = QLabel(f"{tr('Current folder')}: {folder}")
            current.setObjectName("filesCurrent")
            current.setTextFormat(Qt.TextFormat.PlainText)
            current.setWordWrap(True)
            layout.addWidget(current)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.up_btn = self._icon_button("move-up", "Parent folder (Backspace)", self.go_up)
        self.refresh_btn = self._icon_button("refresh", "Refresh (F5)", self.refresh)
        self.path_edit = QLineEdit()
        self.path_edit.setToolTip(tr("Type a folder and press Enter"))
        self.path_edit.returnPressed.connect(lambda: self.go(self.path_edit.text().strip()))
        self.places = QComboBox()
        self.places.addItem(tr("Go to…"), "")
        for name, path in self._all_places(places):
            self.places.addItem(name, path)
        self.places.activated.connect(self._go_to_place)
        for widget in (self.up_btn, self.refresh_btn):
            top.addWidget(widget)
        top.addWidget(self.path_edit, 1)
        top.addWidget(self.places)
        layout.addLayout(top)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(tr("Filter this folder…"))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(lambda _text: self._fill())
        layout.addWidget(self.filter_edit)

        self.list = QTreeWidget()
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setAlternatingRowColors(True)
        self.list.setIconSize(QSize(16, 16))
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setHeaderLabels([tr("Name"), tr("Size"), tr("Modified")])
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_menu)
        self.list.itemActivated.connect(lambda item, _column: self.open_item(item))
        self.list.itemSelectionChanged.connect(self._sync_buttons)
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.resizeSection(COL_SIZE, 90)
        header.resizeSection(COL_DATE, 140)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(COL_NAME, Qt.SortOrder.AscendingOrder)
        header.sectionClicked.connect(self._sort_by)
        layout.addWidget(self.list, 1)

        self.subfolder_box = None
        if subfolders is not None:
            self.subfolder_box = QCheckBox(tr("Make a subfolder for each item"))
            self.subfolder_box.setChecked(subfolders)
            layout.addWidget(self.subfolder_box)

        bottom = QHBoxLayout()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        if choose:
            self.new_btn = self._button("New folder…", self._new_folder)
            self.action_btn = self._button("Use folder", self.accept)
            self.close_btn = self._button("Cancel", self.reject)
            bottom.addWidget(self.new_btn)
        else:
            self.action_btn = self._button("Open", self._open_selected)
            self.close_btn = self._button("Close", self.reject)
        bottom.addWidget(self.action_btn)
        bottom.addWidget(self.close_btn)
        layout.addLayout(bottom)

        back = QShortcut(QKeySequence(Qt.Key.Key_Backspace), self.list, self.go_up)
        back.setContext(Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_F5), self, self.refresh)

        self.go(folder, select)
        self.list.setFocus()

    def _button(self, text, slot):
        button = QPushButton(tr(text))
        button.setAutoDefault(False)  # Enter belongs to the list and the path field.
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _icon_button(self, name, tip, slot):
        button = QToolButton()
        button.setIcon(icons.icon(name, self._color))
        button.setToolTip(tr(tip))
        button.setAutoRaise(True)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    @staticmethod
    def _all_places(extra):
        yield from extra
        yield tr("Home"), os.path.expanduser("~")
        for drive in QDir.drives():
            path = QDir.toNativeSeparators(drive.absoluteFilePath())
            yield path, path

    def _go_to_place(self, index):
        path = self.places.itemData(index)
        self.places.setCurrentIndex(0)
        if path:
            self.go(path)

    def go(self, folder, select=""):
        """Show `folder`; one that cannot be read keeps the current list and says why."""
        folder = os.path.abspath(folder or self.folder or os.path.expanduser("~"))
        try:
            rows = read_folder(folder)
        except OSError as error:
            self.path_edit.setText(self.folder or folder)
            self.status.setText(
                f"{tr('Cannot open this folder')}: {folder} ({error.strerror or error})")
            self._sync_buttons(keep_status=True)
            return False
        changed = folder != self.folder
        self.folder, self._rows = folder, rows
        self.path_edit.setText(folder)
        if changed and self.filter_edit.text():
            self.filter_edit.blockSignals(True)
            self.filter_edit.clear()
            self.filter_edit.blockSignals(False)
        self._fill(select)
        return True

    def go_up(self):
        parent = os.path.dirname(self.folder)
        if parent and parent != self.folder:
            self.go(parent, select=self.folder)

    def refresh(self):
        item = self.list.currentItem()
        self.go(self.folder, item.data(COL_NAME, PATH_ROLE) if item else "")

    def _sort_by(self, column):
        current, descending = self._sort
        self._sort = (column, not descending if column == current else column != COL_NAME)
        self.list.header().setSortIndicator(
            column, Qt.SortOrder.DescendingOrder if self._sort[1] else Qt.SortOrder.AscendingOrder)
        self._fill()

    def _visible_rows(self):
        wanted = self.filter_edit.text().strip().casefold()
        rows = [row for row in self._rows
                if wanted in row[0].casefold() and (row[2] or not self.choose)]
        column, descending = self._sort
        key = {COL_NAME: lambda row: natural_key(row[0]), COL_SIZE: lambda row: row[3],
               COL_DATE: lambda row: row[4]}[column]
        rows.sort(key=key, reverse=descending)
        rows.sort(key=lambda row: not row[2])  # Folders stay on top either way.
        return rows

    def _fill(self, select=""):
        self.list.clear()
        rows = self._visible_rows()
        items = []
        for name, path, is_dir, size, modified in rows:
            item = QTreeWidgetItem([
                name, "" if is_dir else sysinfo.human_bytes(size),
                datetime.fromtimestamp(modified).strftime("%Y-%m-%d %H:%M")])
            kind = output_file_kind(path)
            glyph = "folder" if is_dir else f"kind-{kind}" if kind else "log"
            item.setIcon(COL_NAME, icons.icon(glyph, self._color))
            item.setToolTip(COL_NAME, name)
            item.setTextAlignment(
                COL_SIZE, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setData(COL_NAME, PATH_ROLE, path)
            item.setData(COL_NAME, DIR_ROLE, is_dir)
            items.append(item)
        self.list.addTopLevelItems(items)
        if select:
            target = os.path.normcase(os.path.abspath(select))
            for item in items:
                if os.path.normcase(item.data(COL_NAME, PATH_ROLE)) == target:
                    self.list.setCurrentItem(item)
                    self.list.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
                    break
        self._sync_buttons()

    def _summary(self):
        rows = self._visible_rows()
        files = [row for row in rows if not row[2]]
        folders = len(rows) - len(files)
        if not rows:
            return tr("Nothing here")
        if self.choose:
            return tr("{n} folder(s)").format(n=folders)
        total = sysinfo.human_bytes(sum(row[3] for row in files))
        return (f"{tr('{n} folder(s)').format(n=folders)} · "
                f"{tr('{n} file(s)').format(n=len(files))} · {total}")

    def _selected(self):
        items = self.list.selectedItems()
        return items[0] if items else None

    def _sync_buttons(self, keep_status=False):
        self.up_btn.setEnabled(bool(self.folder) and os.path.dirname(self.folder) != self.folder)
        if self.choose:
            self.action_btn.setEnabled(bool(self.folder))
            self.new_btn.setEnabled(bool(self.folder))
            target = self.chosen_folder()
            self.action_btn.setToolTip(target)
            name = os.path.basename(target) or target
            if len(name) > 28:
                name = name[:27] + "…"
            # A plain & would become a keyboard mnemonic.
            self.action_btn.setText(f"{tr('Use folder')}: {name}".replace("&", "&&"))
        else:
            self.action_btn.setEnabled(self._selected() is not None)
        if not keep_status:
            self.status.setText(self._summary() if self.folder else "")

    def chosen_folder(self):
        """The highlighted subfolder, or the folder on screen."""
        item = self._selected()
        return item.data(COL_NAME, PATH_ROLE) if self.choose and item else self.folder

    def _open_selected(self):
        item = self._selected()
        if item is not None:
            self.open_item(item)

    def open_item(self, item):
        path = item.data(COL_NAME, PATH_ROLE)
        if item.data(COL_NAME, DIR_ROLE):
            self.go(path)
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.status.setText(f"{tr('No app can open this file')}: {os.path.basename(path)}")

    def _new_folder(self):
        name, ok = QInputDialog.getText(self, tr("New folder…"), tr("Name"))
        name = name.strip()
        if not ok or not name:
            return
        if name in (".", "..") or re.search(r'[\\/:*?"<>|]', name):
            self.status.setText(tr('A folder name cannot contain \\ / : * ? " < > |'))
            return
        path = os.path.join(self.folder, name)
        try:
            os.mkdir(path)
        except OSError as error:
            self.status.setText(f"{tr('Cannot create the folder')}: {error.strerror or error}")
            return
        self.go(self.folder, select=path)

    def build_menu(self, item):
        menu = QMenu(self)
        if item is not None:
            path = item.data(COL_NAME, PATH_ROLE)
            menu.addAction(tr("Open"), lambda: self.open_item(item))
        else:
            path = self.folder
        menu.addAction(tr("Copy path"), lambda: QGuiApplication.clipboard().setText(path))
        menu.addSeparator()
        menu.addAction(tr("Refresh"), self.refresh)
        return menu

    def _show_menu(self, position):
        if self.folder:
            self.build_menu(self.list.itemAt(position)).exec(
                self.list.viewport().mapToGlobal(position))


def choose_folder(parent, start="", title="", places=(), subfolders=None, on_subfolders=None):
    """Ask for a folder; an empty string when the dialog was cancelled.

    With `subfolders` (the current choice) the dialog also offers a folder per item,
    and `on_subfolders` gets the answer when a folder is accepted.
    """
    start = os.path.abspath(start) if start else os.path.expanduser("~")
    while not os.path.isdir(start) and os.path.dirname(start) != start:
        start = os.path.dirname(start)  # A folder not created yet: begin at its parent.
    if not os.path.isdir(start):
        start = os.path.expanduser("~")
    dialog = FilesDialog(
        start, parent, choose=True, title=title, places=places, subfolders=subfolders)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    path = dialog.chosen_folder() if accepted else ""
    if accepted and dialog.subfolder_box is not None and on_subfolders is not None:
        on_subfolders(dialog.subfolder_box.isChecked())
    dialog.deleteLater()
    return path
