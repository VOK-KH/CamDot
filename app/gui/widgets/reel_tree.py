"""Tree view adapter: package rows with Video / Audio / Image children."""
from PySide6.QtCore import QAbstractProxyModel, QModelIndex, Qt, QTimer

from app.core.download import is_series_package


# Progress ticks from every download thread are folded into one repaint per
# interval instead of one per event.
DATA_FLUSH_MS = 80


class _TreeNode:
    __slots__ = ("flat_row", "key", "parent", "children", "row")

    def __init__(self, flat_row, key, parent=None):
        self.flat_row = flat_row
        self.key = key
        self.parent = parent
        self.children = []
        self.row = 0


def _reel_key(reel):
    return (reel.url, reel.variant or "")


def _number_rows(nodes):
    """Store each node's row under its parent so parent()/mapFromSource are O(1)."""
    for row, node in enumerate(nodes):
        node.row = row
        if node.children:
            _number_rows(node.children)


class ReelTreeProxy(QAbstractProxyModel):
    """Present the flat reel filter model as a package tree for QTreeView."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._roots = []
        self._nodes = {}
        self._by_flat_row = {}
        self._folder_group = False
        self._dirty_rows = set()
        self._dirty_all = False
        self._data_timer = QTimer(self)
        self._data_timer.setSingleShot(True)
        self._data_timer.setInterval(DATA_FLUSH_MS)
        self._data_timer.timeout.connect(self.flush_data_changed)

    def set_folder_group(self, enabled):
        enabled = bool(enabled)
        if enabled == self._folder_group:
            return
        self._folder_group = enabled
        self._rebuild()

    def setSourceModel(self, model):
        old = self.sourceModel()
        if old is not None:
            for signal in (
                old.modelReset,
                old.layoutChanged,
                old.rowsInserted,
                old.rowsRemoved,
            ):
                try:
                    signal.disconnect(self._rebuild)
                except (RuntimeError, TypeError):
                    pass
            try:
                old.dataChanged.disconnect(self._on_source_data_changed)
            except (RuntimeError, TypeError):
                pass
        super().setSourceModel(model)
        if model is not None:
            model.modelReset.connect(self._rebuild)
            model.layoutChanged.connect(self._rebuild)
            model.rowsInserted.connect(self._rebuild)
            model.rowsRemoved.connect(self._rebuild)
            model.dataChanged.connect(self._on_source_data_changed)
        self._rebuild()

    def _on_source_data_changed(self, top_left, bottom_right, _roles=()):
        """Queue changed rows; the view repaints them on the next flush."""
        if not top_left.isValid() or not bottom_right.isValid():
            return
        first, last = top_left.row(), bottom_right.row()
        if last - first > 256:
            self._dirty_all = True
        elif not self._dirty_all:
            self._dirty_rows.update(range(first, last + 1))
        if not self._data_timer.isActive():
            self._data_timer.start()

    def flush_data_changed(self):
        """Emit dataChanged for every queued row (one signal per contiguous run)."""
        self._data_timer.stop()
        dirty_all, rows = self._dirty_all, self._dirty_rows
        self._dirty_all, self._dirty_rows = False, set()
        last_col = self.columnCount() - 1
        if last_col < 0 or not self._nodes:
            return
        if dirty_all:
            rows = self._by_flat_row.keys()
        by_parent = {}
        for flat_row in rows:
            node = self._by_flat_row.get(flat_row)
            if node is not None:
                by_parent.setdefault(node.parent, []).append(node.row)
        for parent, child_rows in by_parent.items():
            parent_index = (
                QModelIndex() if parent is None
                else self.createIndex(parent.row, 0, id(parent))
            )
            child_rows.sort()
            start = prev = child_rows[0]
            for row in child_rows[1:] + [None]:
                if row is not None and row == prev + 1:
                    prev = row
                    continue
                self.dataChanged.emit(
                    self.index(start, 0, parent_index),
                    self.index(prev, last_col, parent_index),
                )
                if row is not None:
                    start = prev = row

    def _reel_model(self):
        source = self.sourceModel()
        if source is None:
            return None
        return source.sourceModel()

    def _node(self, index):
        if not index.isValid():
            return None
        return self._nodes.get(index.internalId())

    def _visible(self, src_row):
        source = self.sourceModel()
        if source is None:
            return False
        return source.filterAcceptsRow(src_row, QModelIndex())

    def _build_tree(self):
        """Return (roots, nodes) for the current flat model without touching the view."""
        roots = []
        nodes = {}
        model = self._reel_model()
        if model is None:
            return roots, nodes

        packages = {}
        series_packages = {}
        visible = [
            src_row for src_row in range(model.rowCount())
            if self._visible(src_row)
        ]

        def register(node):
            nodes[id(node)] = node
            return node

        for src_row in visible:
            reel = model.reel_at(src_row)
            if not is_series_package(reel):
                continue
            node = register(_TreeNode(src_row, _reel_key(reel)))
            key = reel.series_url or reel.url
            series_packages[key] = node
            packages[reel.url] = node
            roots.append(node)

        for src_row in visible:
            reel = model.reel_at(src_row)
            if is_series_package(reel):
                continue
            if reel.variant and self._folder_group:
                parent = packages.get(reel.url)
                if parent is None:
                    continue
                node = register(_TreeNode(src_row, _reel_key(reel), parent))
                parent.children.append(node)
                continue
            series_key = getattr(reel, "series_url", "") or ""
            if series_key and series_key in series_packages:
                parent = series_packages[series_key]
                node = register(_TreeNode(src_row, _reel_key(reel), parent))
                parent.children.append(node)
                packages[reel.url] = node
                continue
            node = register(_TreeNode(src_row, _reel_key(reel)))
            if self._folder_group and not reel.variant:
                packages[reel.url] = node
            roots.append(node)
        _number_rows(roots)
        return roots, nodes

    @staticmethod
    def _topology(roots):
        def walk(nodes):
            return tuple((node.key, walk(node.children)) for node in nodes)

        return walk(roots)

    def _patch_flat_rows(self, old_roots, new_roots):
        for old, new in zip(old_roots, new_roots):
            old.flat_row = new.flat_row
            self._patch_flat_rows(old.children, new.children)

    def _index_flat_rows(self):
        self._by_flat_row = {node.flat_row: node for node in self._nodes.values()}

    def _rebuild(self, *_args):
        new_roots, new_nodes = self._build_tree()
        # Same nesting → update row pointers only (keeps expand + scroll).
        if self._roots and self._topology(self._roots) == self._topology(new_roots):
            self._patch_flat_rows(self._roots, new_roots)
            self._index_flat_rows()
            return
        self._dirty_rows.clear()
        self._dirty_all = False
        self._data_timer.stop()
        self.beginResetModel()
        self._roots = new_roots
        self._nodes = new_nodes
        self._index_flat_rows()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        node = self._node(parent)
        if node is None:
            return len(self._roots)
        return len(node.children)

    def columnCount(self, parent=QModelIndex()):
        source = self.sourceModel()
        return source.columnCount() if source is not None else 0

    def index(self, row, column, parent=QModelIndex()):
        if row < 0 or column < 0:
            return QModelIndex()
        node = self._node(parent)
        if node is None:
            if row >= len(self._roots):
                return QModelIndex()
            child = self._roots[row]
        else:
            if row >= len(node.children):
                return QModelIndex()
            child = node.children[row]
        return self.createIndex(row, column, id(child))

    def parent(self, index):
        if not index.isValid():
            return QModelIndex()
        node = self._node(index)
        if node is None or node.parent is None:
            return QModelIndex()
        parent = node.parent
        return self.createIndex(parent.row, 0, id(parent))

    def mapToSource(self, proxy_index):
        if not proxy_index.isValid():
            return QModelIndex()
        node = self._node(proxy_index)
        source = self.sourceModel()
        if node is None or source is None:
            return QModelIndex()
        # flat_row counts every reel; the filter model below has only the ones it lets through.
        return source.mapFromSource(
            self._reel_model().index(node.flat_row, proxy_index.column()))

    def mapFromSource(self, source_index):
        if not source_index.isValid():
            return QModelIndex()
        node = self._by_flat_row.get(source_index.row())
        if node is None:
            return QModelIndex()
        return self.createIndex(node.row, source_index.column(), id(node))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        source = self.mapToSource(index)
        model = self.sourceModel()
        return model.data(source, role) if model is not None and source.isValid() else None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        source = self.mapToSource(index)
        model = self.sourceModel()
        return model.setData(source, value, role) if model is not None and source.isValid() else False

    def flags(self, index):
        source = self.mapToSource(index)
        model = self.sourceModel()
        return model.flags(source) if model is not None and source.isValid() else Qt.ItemFlag.NoItemFlags

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        source = self.sourceModel()
        return source.headerData(section, orientation, role) if source is not None else None

    def hasChildren(self, parent=QModelIndex()):
        node = self._node(parent)
        if node is None:
            return bool(self._roots)
        return bool(node.children)
