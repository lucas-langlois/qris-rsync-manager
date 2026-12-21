from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QMimeData, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileIconProvider,
    QFileSystemModel,
    QHeaderView,
    QTreeView,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
)

from app.core.places import name_matches, natural_key


LOCAL_MOVE_MIME = "application/x-qris-local-move"
REMOTE_MOVE_MIME = "application/x-qris-remote-move"

# Item data roles (column 0) shared by the remote folder trees.
PATH_ROLE = Qt.UserRole
IS_DIR_ROLE = Qt.UserRole + 1
PARENT_ROW_ROLE = Qt.UserRole + 2
ENTRY_ROLE = Qt.UserRole + 3
LOADED_ROLE = Qt.UserRole + 4


def dropped_paths(event) -> list[str]:
    """The paths a drag carries: from one of the panes, or files from File Explorer."""
    mime = event.mimeData()
    for name in (LOCAL_MOVE_MIME, REMOTE_MOVE_MIME):
        if mime.hasFormat(name):
            try:
                return [str(path) for path in json.loads(bytes(mime.data(name)).decode("utf-8"))]
            except (UnicodeDecodeError, json.JSONDecodeError):
                return []
    return [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]


def populate_remote_table(tree: "RemoteMoveTree", entries: list, current_path: str) -> None:
    """Fill a remote folder tree, with a WinSCP-style ".." row first.

    The ".." row is a navigation and drop target only. It cannot be selected
    and is never part of the entries list, so no file action can apply to it.
    Folders get an expand arrow; their contents load when first expanded.
    """
    current = current_path.rstrip("/") or "/"
    # Rebuilding the items would otherwise lose the selection or, worse, keep
    # it on the wrong rows. When the same folder is redrawn, re-select by path
    # and re-open the folders that were open.
    same_folder = tree._populated_path == current
    keep: set[str] = set()
    if same_folder:
        keep = {str(item.data(0, PATH_ROLE) or "") for item in tree.selectedItems() if item.data(0, ENTRY_ROLE)}
    else:
        tree.expanded_paths.clear()
    reopen = set(tree.expanded_paths)
    tree.generation += 1
    tree.blockSignals(True)
    try:
        tree.clear()
    finally:
        tree.blockSignals(False)
    tree.setCurrentItem(None)
    if current != "/":
        parent = current.rsplit("/", 1)[0] or "/"
        item = QTreeWidgetItem(["..", "", "Parent folder", ""])
        item.setIcon(0, tree.folder_icon)
        item.setData(0, PATH_ROLE, parent)
        item.setData(0, IS_DIR_ROLE, True)
        item.setData(0, PARENT_ROW_ROLE, True)
        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsDropEnabled)
        item.setToolTip(0, f"Up to {parent}. Drop items here to move them up one level.")
        tree.addTopLevelItem(item)
    tree.addTopLevelItems([tree.make_item(entry) for entry in tree.sorted_entries(entries)])
    tree._populated_path = current
    tree._listed = list(entries)
    tree.current_remote_path = current
    if keep:
        tree.select_paths(keep)
    if tree.filter_text:
        tree.set_filter(tree.filter_text)
    tree.expanded_paths = reopen
    tree.reopen_children(None)


def selected_remote_entries(tree: "RemoteMoveTree", entries: list) -> list:
    """Return selected entries by their stored path, never by row position.

    Entries in the listed folder come from *entries*; entries inside expanded
    subfolders come from the item itself.
    """
    by_path = {entry.path: entry for entry in entries}
    result = []
    iterator = QTreeWidgetItemIterator(tree, QTreeWidgetItemIterator.Selected)
    while iterator.value() is not None:
        item = iterator.value()
        iterator += 1
        if item.data(0, PARENT_ROW_ROLE) or tree.is_filtered_out(item):
            continue
        stored = item.data(0, ENTRY_ROLE)
        if stored is None:
            continue
        entry = by_path.get(str(item.data(0, PATH_ROLE) or ""), stored)
        result.append(entry)
    return result


class LocalMoveTreeView(QTreeView):
    moveDropped = Signal(object, str)
    transferDropped = Signal(object, object, str)  # Dragged from (None: File Explorer), paths, folder.
    filterChanged = Signal(int, int)  # Rows shown, rows in the folder.

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(True)
        self.filter_text = ""
        # Set by the window: whether a drag from elsewhere may start a transfer here.
        self.takes_from = lambda _event: False
        # Rows come and go one by one, so count them once they settle.
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(100)
        self._filter_timer.timeout.connect(self._announce_filter)

    def setModel(self, model) -> None:
        super().setModel(model)
        # The model lists folders in the background, so rows arrive after the filter is set.
        model.rowsInserted.connect(self._rows_added)
        model.rowsRemoved.connect(lambda *_args: self._filter_timer.start())

    def _rows_added(self, parent, first: int, last: int) -> None:
        if self.filter_text and parent == self.rootIndex():
            self._filter_rows(first, last)
            self._filter_timer.start()

    def set_filter(self, text: str) -> None:
        """Hide the rows of the open folder that do not match, and drop them from the selection."""
        self.filter_text = text.strip()
        self._filter_rows(0, self.model().rowCount(self.rootIndex()) - 1)
        self._announce_filter()

    def _filter_rows(self, first: int, last: int) -> None:
        root = self.rootIndex()
        for row in range(first, last + 1):
            name = str(self.model().index(row, 0, root).data() or "")
            hidden = bool(self.filter_text) and not name_matches(name, self.filter_text)
            if hidden != self.isRowHidden(row, root):
                self.setRowHidden(row, root, hidden)
        for index in self.selectionModel().selectedRows(0):
            if self.is_filtered_out(index):
                self.selectionModel().select(index, QItemSelectionModel.Deselect | QItemSelectionModel.Rows)

    def _announce_filter(self) -> None:
        self._filter_timer.stop()
        root = self.rootIndex()
        total = self.model().rowCount(root)
        self.filterChanged.emit(sum(not self.isRowHidden(row, root) for row in range(total)), total)

    def is_filtered_out(self, index) -> bool:
        """Whether a row, or the folder it sits in, is hidden by the filter."""
        while index.isValid() and index != self.rootIndex():
            if self.isRowHidden(index.row(), index.parent()):
                return True
            index = index.parent()
        return False

    def selected_paths(self) -> list[str]:
        """Selected paths, never one the filter hides: a file action must not reach what is not shown."""
        return [
            self.model().filePath(index)
            for index in self.selectionModel().selectedRows(0)
            if not self.is_filtered_out(index)
        ]

    def startDrag(self, _supported_actions) -> None:
        model = self.model()
        if not isinstance(model, QFileSystemModel):
            return
        paths = self.selected_paths()
        if not paths:
            return
        mime = QMimeData()
        mime.setData(LOCAL_MOVE_MIME, json.dumps(paths).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.MoveAction | Qt.CopyAction, Qt.MoveAction)

    def dragEnterEvent(self, event) -> None:
        if event.source() is self and event.mimeData().hasFormat(LOCAL_MOVE_MIME):
            event.acceptProposedAction()
        elif self.takes_from(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        target = self._target_folder(event.position().toPoint())
        if event.source() is self and target:
            event.acceptProposedAction()
        elif target and self.takes_from(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        target = self._target_folder(event.position().toPoint())
        paths = dropped_paths(event)
        if not target or not paths:
            event.ignore()
        elif event.source() is self:
            self.moveDropped.emit(paths, target)
            event.acceptProposedAction()
        elif self.takes_from(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
            # Later, so the question it opens does not hold up the program dragged from.
            source = event.source()
            QTimer.singleShot(0, lambda: self.transferDropped.emit(source, paths, target))
        else:
            event.ignore()

    def _target_folder(self, position) -> str:
        model = self.model()
        if not isinstance(model, QFileSystemModel):
            return ""
        index = self.indexAt(position)
        if not index.isValid():
            return model.rootPath()
        path = Path(model.filePath(index))
        return str(path if path.is_dir() else path.parent)


# Files on tape are shown in blue-grey, with "File on tape" as their type.
TAPE_COLOUR = QColor("#4a6d8c")


class RemoteMoveTree(QTreeWidget):
    """QRIScloud folder browser that looks like the local pane.

    Folders show an expand arrow. Expanding one for the first time emits
    ``folderExpandRequested(path)``; the owner lists that folder and calls
    :meth:`set_children`. Double-clicking a folder opens it instead.
    """

    moveDropped = Signal(object, str)
    transferDropped = Signal(object, object, str)  # Dragged from (None: File Explorer), paths, folder.
    folderExpandRequested = Signal(str)
    filterChanged = Signal(int, int)  # Rows shown, rows in the folder.

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.current_remote_path = ""
        self._populated_path: str | None = None
        self.expanded_paths: set[str] = set()
        # Bumped on every repopulate, so late folder listings can be ignored.
        self.generation = 0
        icons = QFileIconProvider()
        self.folder_icon = icons.icon(QFileIconProvider.Folder)
        self.file_icon = icons.icon(QFileIconProvider.File)
        self.setColumnCount(4)
        self.setHeaderLabels(["Name", "Size", "Type", "Date Modified"])
        header = self.header()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        for column, width in ((0, 280), (1, 90), (2, 110), (3, 150)):
            self.setColumnWidth(column, width)
        self.setUniformRowHeights(True)
        self.setRootIsDecorated(True)
        self.setAllColumnsShowFocus(True)
        self.setExpandsOnDoubleClick(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(True)
        self.filter_text = ""
        # Set by the window: whether a drag from elsewhere may start a transfer here.
        self.takes_from = lambda _event: False
        self._listed: list = []
        self.sort_column = 0
        self.sort_descending = False
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, Qt.AscendingOrder)
        header.sectionClicked.connect(self._header_clicked)
        self.itemExpanded.connect(self._expanded)
        self.itemCollapsed.connect(self._collapsed)

    # --- sorting and filtering --------------------------------------------------

    def sorted_entries(self, entries: list) -> list:
        """Entries in the order of the clicked column, folders always first."""
        keys = {
            1: lambda entry: entry.size,
            2: lambda entry: entry.type_label,
            3: lambda entry: entry.modified,
        }
        by_name_descending = self.sort_descending and self.sort_column not in keys
        ordered = sorted(entries, key=lambda entry: natural_key(entry.name), reverse=by_name_descending)
        if self.sort_column in keys:
            ordered.sort(key=keys[self.sort_column], reverse=self.sort_descending)
        return [entry for entry in ordered if entry.is_dir] + [entry for entry in ordered if not entry.is_dir]

    def _header_clicked(self, column: int) -> None:
        self.sort_descending = column == self.sort_column and not self.sort_descending
        self.sort_column = column
        self.header().setSortIndicator(column, Qt.DescendingOrder if self.sort_descending else Qt.AscendingOrder)
        if self._populated_path is not None and self.topLevelItemCount():
            populate_remote_table(self, self._listed, self._populated_path)

    def set_filter(self, text: str) -> None:
        """Hide the rows of the open folder that do not match, and drop them from the selection."""
        self.filter_text = text.strip()
        shown = total = 0
        top = self.rootIndex()
        for row in range(self.topLevelItemCount()):
            item = self.topLevelItem(row)
            if item.data(0, PARENT_ROW_ROLE):
                continue
            hidden = bool(self.filter_text) and not name_matches(item.text(0), self.filter_text)
            if hidden != self.isRowHidden(row, top):
                self.setRowHidden(row, top, hidden)
            total += 1
            shown += not hidden
        for item in self.selectedItems():
            if self.is_filtered_out(item):
                item.setSelected(False)
        self.filterChanged.emit(shown, total)

    def clear(self) -> None:
        # Qt's own clear() takes minutes on a big tree whose rows were ever hidden by the filter.
        self.invisibleRootItem().takeChildren()
        super().clear()

    def is_filtered_out(self, item: QTreeWidgetItem) -> bool:
        """Whether a row, or the folder it sits in, is hidden by the filter."""
        while item is not None:
            if item.isHidden():
                return True
            item = item.parent()
        return False

    # --- items ------------------------------------------------------------------

    def make_item(self, entry) -> QTreeWidgetItem:
        item = QTreeWidgetItem([entry.name, entry.size_label, entry.type_label, entry.modified])
        item.setIcon(0, self.folder_icon if entry.is_dir else self.file_icon)
        item.setData(0, PATH_ROLE, entry.path)
        item.setData(0, IS_DIR_ROLE, entry.is_dir)
        item.setData(0, ENTRY_ROLE, entry)
        item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        if entry.is_dir:
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        if getattr(entry, "on_tape", False):
            tip = (
                "Stored on tape. Downloading it waits for a tape recall, which can take hours. "
                "Use Tape status and recall first."
            )
            for column in range(item.columnCount()):
                item.setForeground(column, TAPE_COLOUR)
                item.setToolTip(column, tip)
        return item

    def _note_item(self, text: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([text, "", "", ""])
        item.setFlags(Qt.ItemIsEnabled)
        font = item.font(0)
        font.setItalic(True)
        item.setFont(0, font)
        return item

    def find_folder(self, path: str) -> QTreeWidgetItem | None:
        iterator = QTreeWidgetItemIterator(self)
        while iterator.value() is not None:
            item = iterator.value()
            iterator += 1
            if item.data(0, IS_DIR_ROLE) and not item.data(0, PARENT_ROW_ROLE) and item.data(0, PATH_ROLE) == path:
                return item
        return None

    def select_paths(self, paths: set[str]) -> None:
        iterator = QTreeWidgetItemIterator(self)
        selection = self.selectionModel()
        while iterator.value() is not None:
            item = iterator.value()
            iterator += 1
            if item.data(0, ENTRY_ROLE) and str(item.data(0, PATH_ROLE) or "") in paths:
                selection.select(self.indexFromItem(item), QItemSelectionModel.Select | QItemSelectionModel.Rows)

    def set_children(self, path: str, entries: list | None, error: str = "") -> None:
        """Show a folder's contents after it was listed (or why it could not be)."""
        item = self.find_folder(path)
        if item is None:
            return
        keep = {str(child.data(0, PATH_ROLE) or "") for child in self.selectedItems() if child.parent() is item}
        item.takeChildren()
        if entries is None:
            item.setData(0, LOADED_ROLE, False)
            item.addChild(self._note_item(f"Could not load this folder: {error.strip().splitlines()[0] if error.strip() else 'unknown error'}"))
            return
        item.setData(0, LOADED_ROLE, True)
        if entries:
            item.addChildren([self.make_item(entry) for entry in self.sorted_entries(entries)])
        else:
            item.addChild(self._note_item("(empty folder)"))
        if keep:
            self.select_paths(keep)
        self.reopen_children(item)

    def reopen_children(self, parent: QTreeWidgetItem | None) -> None:
        """Re-open folders the user had open, after a refresh."""
        count = self.topLevelItemCount() if parent is None else parent.childCount()
        for index in range(count):
            child = self.topLevelItem(index) if parent is None else parent.child(index)
            if child.data(0, IS_DIR_ROLE) and child.data(0, PATH_ROLE) in self.expanded_paths:
                child.setExpanded(True)

    def _expanded(self, item: QTreeWidgetItem) -> None:
        path = str(item.data(0, PATH_ROLE) or "")
        if not path or item.data(0, PARENT_ROW_ROLE):
            return
        self.expanded_paths.add(path)
        if item.data(0, LOADED_ROLE):
            return
        item.takeChildren()
        item.addChild(self._note_item("Loading…"))
        self.folderExpandRequested.emit(path)

    def _collapsed(self, item: QTreeWidgetItem) -> None:
        self.expanded_paths.discard(str(item.data(0, PATH_ROLE) or ""))

    # --- drag and drop ------------------------------------------------------------

    def startDrag(self, _supported_actions) -> None:
        paths = [
            str(item.data(0, PATH_ROLE))
            for item in self.selectedItems()
            if item.data(0, ENTRY_ROLE) and item.data(0, PATH_ROLE) and not self.is_filtered_out(item)
        ]
        if not paths:
            return
        mime = QMimeData()
        mime.setData(REMOTE_MOVE_MIME, json.dumps(paths).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.MoveAction | Qt.CopyAction, Qt.MoveAction)

    def dragEnterEvent(self, event) -> None:
        if event.source() is self and event.mimeData().hasFormat(REMOTE_MOVE_MIME):
            event.acceptProposedAction()
        elif self.takes_from(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        target = self._target_folder(event.position().toPoint())
        if event.source() is self and target:
            event.acceptProposedAction()
        elif target and self.takes_from(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        target = self._target_folder(event.position().toPoint())
        paths = dropped_paths(event)
        if not target or not paths:
            event.ignore()
        elif event.source() is self:
            self.moveDropped.emit(paths, target)
            event.acceptProposedAction()
        elif self.takes_from(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
            # Later, so the question it opens does not hold up the program dragged from.
            source = event.source()
            QTimer.singleShot(0, lambda: self.transferDropped.emit(source, paths, target))
        else:
            event.ignore()

    def _target_folder(self, position) -> str:
        item = self.itemAt(position)
        if item is None:
            return self.current_remote_path
        if not bool(item.data(0, IS_DIR_ROLE)):
            return ""
        return str(item.data(0, PATH_ROLE) or "")
