"""WinSCP-style Synchronise window: side-by-side differences with tick boxes."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableView,
    QToolButton,
    QVBoxLayout,
)

from app.core.remote_dirs import format_bytes
from app.gui.drag_views import TAPE_COLOUR
from app.gui.styles import PRIMARY_BUTTON_STYLE
from app.core.sync_compare import (
    DOWNLOAD,
    MODE_BOTH,
    MODE_DOWNLOAD,
    MODE_UPLOAD,
    UPLOAD,
    SyncItem,
    SyncPlan,
    SyncStatus,
)

COL_TICK, COL_NAME, COL_LOCAL_SIZE, COL_LOCAL_TIME, COL_ACTION, COL_REMOTE_SIZE, COL_REMOTE_TIME, COL_STATUS = range(8)
HEADERS = [
    "",
    "Name",
    "Size here",
    "Modified here",
    "Action",
    "Size on QRIScloud",
    "Modified on QRIScloud",
    "Note",
]

# Only the Action cell is coloured, like a label: whole-row tints made every
# ticked row look selected. Text is forced dark so it stays readable in dark mode.
UPLOAD_COLOUR = QColor("#e3f4e1")
UPLOAD_TEXT = QColor("#0b5a31")
DOWNLOAD_COLOUR = QColor("#e1ecfa")
DOWNLOAD_TEXT = QColor("#1238b8")
CONFLICT_COLOUR = QColor("#fdf0d5")
CONFLICT_TEXT = QColor("#7a4300")
SKIP_COLOUR = QColor("#eceef2")
UNTICKED_TEXT = QColor("#6b7178")
DARK_TEXT = QColor("#1f2a33")
ROW_COLOUR = QColor("#ffffff")
ROW_ALT_COLOUR = QColor("#f6f7fa")

STATUS_HELP = {
    SyncStatus.LOCAL_ONLY: "Not on QRIScloud yet.",
    SyncStatus.REMOTE_ONLY: "Not on this computer yet.",
    SyncStatus.LOCAL_NEWER: "This computer has a newer copy.",
    SyncStatus.REMOTE_NEWER: "QRIScloud has a newer copy.",
    SyncStatus.CONFLICT: "Same time but different size. Check which one you want.",
    SyncStatus.CASE_DIFFERS: (
        "The same name with other capitals. Windows treats both as one file, so downloading replaces the file "
        "here. QRIScloud keeps both names, so uploading adds a second file there."
    ),
    SyncStatus.CASE_DUPLICATE: (
        "QRIScloud has more than one file with this name, in different capitals. Windows can hold only one of "
        "them, so downloading this one replaces the file here."
    ),
    SyncStatus.ARCHIVE_NEW: "Many files of one type: uploaded as one .tar archive.",
    SyncStatus.ARCHIVE_CHANGED: (
        "This folder differs from its archive on QRIScloud. Sending rebuilds the archive from exactly the "
        "files now here and replaces the one on QRIScloud: any archived file no longer here is lost from QRIScloud."
    ),
    SyncStatus.REMOTE_ARCHIVE: "Archive on QRIScloud only. Downloading copies the .tar; it is not unpacked.",
    SyncStatus.ARCHIVE_UNFINISHED: (
        "An earlier upload of this archive was cut off: some parts or their inventories never arrived. "
        "Sending finishes it."
    ),
    SyncStatus.ARCHIVE_SHRUNK: (
        "The archive on QRIScloud lists more than this folder now holds: some archived files are probably no "
        "longer here. Sending would replace it with a smaller archive and lose those files from QRIScloud. "
        "Leave it unticked, and put new files in a new folder."
    ),
}

# Rows that need a person's decision: they start unticked and Tick all leaves them alone.
REPLACES_ARCHIVE = (SyncStatus.ARCHIVE_CHANGED, SyncStatus.ARCHIVE_SHRUNK)
CASE_CLASH = (SyncStatus.CASE_DIFFERS, SyncStatus.CASE_DUPLICATE)
NEEDS_DECISION = (SyncStatus.CONFLICT, *REPLACES_ARCHIVE, *CASE_CLASH)
NOT_TICKED_BY_TICK_ALL = (*REPLACES_ARCHIVE, SyncStatus.REMOTE_ARCHIVE, *CASE_CLASH)
REPLACE_WORD = "REPLACE"


def _when(timestamp: float | None) -> str:
    if timestamp is None:
        return ""
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def _archive_label(item: SyncItem) -> str:
    archive = item.archive
    assert archive is not None
    folder = f"{archive.relative_folder}/" if archive.relative_folder else "(this folder)/"
    names = archive.parts[0].archive_name if len(archive.parts) == 1 else f"{len(archive.parts)} .tar parts"
    return f"\U0001F4E6 {folder}  — {archive.member_count:,} {archive.category} files → {names}"


# Built once: Qt asks for the flags of every cell when all rows are selected.
CELL_FLAGS = Qt.ItemIsEnabled | Qt.ItemIsSelectable
TICK_FLAGS = CELL_FLAGS | Qt.ItemIsUserCheckable


class SyncTableModel(QAbstractTableModel):
    changed = Signal()

    def __init__(self, plan: SyncPlan, parent=None) -> None:
        super().__init__(parent)
        self.plan = plan

    # --- Qt model API -------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802 (Qt API)
        return 0 if parent.isValid() else len(self.plan.items)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return HEADERS[section]
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        return TICK_FLAGS if index.column() == COL_TICK else CELL_FLAGS

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        item = self.plan.items[index.row()]
        column = index.column()
        if role == Qt.CheckStateRole and column == COL_TICK:
            return Qt.Checked if item.checked else Qt.Unchecked
        if role == Qt.DisplayRole:
            return self._display(item, column)
        if role == Qt.BackgroundRole:
            if column == COL_ACTION:
                return QBrush(self._action_colours(item)[0])
            return None  # The view stripes rows in display order.
        if role == Qt.ForegroundRole:
            if column == COL_ACTION:
                return QBrush(self._action_colours(item)[1])
            if column == COL_STATUS and item.checked and item.remote is not None and item.remote.on_tape:
                return QBrush(TAPE_COLOUR)
            return QBrush(DARK_TEXT if item.checked else UNTICKED_TEXT)
        if role == Qt.FontRole and column == COL_ACTION:
            font = QFont()
            font.setBold(item.checked or item.status in NEEDS_DECISION)
            return font
        if role == Qt.TextAlignmentRole and column in (COL_LOCAL_SIZE, COL_REMOTE_SIZE):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.TextAlignmentRole and column == COL_ACTION:
            return int(Qt.AlignCenter)
        if role == Qt.ToolTipRole:
            tip = STATUS_HELP.get(item.status, "")
            if column == COL_ACTION and not item.checked:
                would = "upload" if item.direction == UPLOAD else "download"
                tip += f"\nNot copied. Tick it to {would} it."
            elif column == COL_ACTION and len(item.allowed_directions) > 1:
                tip += "\nClick to change the direction."
            if item.remote is not None and item.remote.on_tape:
                tip += "\nOn tape: downloading it waits for a tape recall, which can take hours."
            if item.checked and item.replaces_newer:
                tip += "\nWarning: this replaces the newer copy."
            return tip
        return None

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        if index.isValid() and index.column() == COL_TICK and role == Qt.CheckStateRole:
            item = self.plan.items[index.row()]
            item.checked = Qt.CheckState(value) == Qt.Checked
            self._row_changed(index.row())
            return True
        return False

    # --- helpers ----------------------------------------------------------------

    @staticmethod
    def _action_colours(item: SyncItem) -> tuple[QColor, QColor]:
        if item.checked:
            return (UPLOAD_COLOUR, UPLOAD_TEXT) if item.direction == UPLOAD else (DOWNLOAD_COLOUR, DOWNLOAD_TEXT)
        if item.status in NEEDS_DECISION:
            return CONFLICT_COLOUR, CONFLICT_TEXT
        return SKIP_COLOUR, UNTICKED_TEXT

    def _display(self, item: SyncItem, column: int) -> str:
        if column == COL_NAME:
            if item.status == SyncStatus.CASE_DIFFERS:
                return f"{item.path}  (on QRIScloud: {item.remote.relative_path})"
            return _archive_label(item) if item.is_archive else item.path
        if column == COL_LOCAL_SIZE:
            if item.is_archive:
                return format_bytes(item.archive.member_bytes)
            return format_bytes(item.local.size) if item.local else ""
        if column == COL_LOCAL_TIME:
            return _when(item.local.modified_timestamp) if item.local else ""
        if column == COL_REMOTE_SIZE:
            return format_bytes(item.remote.size) if item.remote else ""
        if column == COL_REMOTE_TIME:
            if item.status == SyncStatus.ARCHIVE_CHANGED:
                return "older archive"
            return _when(item.remote.modified_timestamp) if item.remote else ""
        if column == COL_ACTION:
            if item.checked:
                return "↑ Upload" if item.direction == UPLOAD else "↓ Download"
            return "? Check" if item.status in NEEDS_DECISION else "Skip"
        if column == COL_STATUS:
            return ("On tape · " if item.remote and item.remote.on_tape else "") + item.status.value
        return ""

    def sort_value(self, item: SyncItem, column: int):
        if column == COL_TICK:
            return int(item.checked)
        if column == COL_LOCAL_SIZE:
            return item.archive.member_bytes if item.is_archive else (item.local.size if item.local else -1)
        if column == COL_LOCAL_TIME:
            return item.local.modified_timestamp if item.local else -1.0
        if column == COL_REMOTE_SIZE:
            return item.remote.size if item.remote else -1
        if column == COL_REMOTE_TIME:
            return item.remote.modified_timestamp if item.remote else -1.0
        if column == COL_NAME:
            return item.path.casefold()
        return self._display(item, column)

    def _row_changed(self, row: int) -> None:
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(HEADERS) - 1))
        self.changed.emit()

    def toggle_direction(self, row: int) -> None:
        item = self.plan.items[row]
        directions = item.allowed_directions
        if len(directions) > 1:
            item.set_direction(DOWNLOAD if item.direction == UPLOAD else UPLOAD)
            item.checked = True
        else:
            item.checked = not item.checked
        self._row_changed(row)

    def update_rows(self, rows: list[int], *, checked: bool | None = None, direction: str | None = None) -> int:
        """Bulk-edit rows. Rows that cannot go in *direction* are left alone."""
        changed = 0
        for row in rows:
            item = self.plan.items[row]
            if direction is not None:
                if direction not in item.allowed_directions:
                    continue
                item.set_direction(direction)
            if checked is not None:
                item.checked = checked
            changed += 1
        if rows:
            self.dataChanged.emit(self.index(min(rows), 0), self.index(max(rows), len(HEADERS) - 1))
            self.changed.emit()
        return changed

    def reset_to_mode(self, mode: str) -> None:
        self.beginResetModel()
        self.plan.apply_mode(mode)
        self.endResetModel()
        self.changed.emit()


SHOW_ALL, SHOW_TICKED, SHOW_UPLOADS, SHOW_DOWNLOADS, SHOW_CHECK, SHOW_TAPE = (
    "all", "ticked", "uploads", "downloads", "check", "tape"
)
SHOW_CHOICES = (
    (SHOW_ALL, "All"),
    (SHOW_TICKED, "Ticked"),
    (SHOW_UPLOADS, "Uploads"),
    (SHOW_DOWNLOADS, "Downloads"),
    (SHOW_CHECK, "To check"),
    (SHOW_TAPE, "On tape"),
)


def shows(show: str, item: SyncItem) -> bool:
    """Whether a row belongs in the Show choice. Uploads and downloads are the ticked ones."""
    if show == SHOW_TICKED:
        return item.checked
    if show == SHOW_UPLOADS:
        return item.checked and item.direction == UPLOAD
    if show == SHOW_DOWNLOADS:
        return item.checked and item.direction == DOWNLOAD
    if show == SHOW_CHECK:
        return item.status in NEEDS_DECISION or (item.checked and item.replaces_newer)
    if show == SHOW_TAPE:
        return item.remote is not None and item.remote.on_tape
    return True


class SyncFilterProxy(QAbstractTableModel):
    """The rows of a SyncTableModel that the filters let through, in sorted order.

    Not a QSortFilterProxyModel: that asks Python twice for every comparison,
    which froze the window for 15 s with 20,000 rows. Edits do not move or
    hide rows; filters and sorting apply when chosen.
    """

    def __init__(self, source: SyncTableModel, parent=None) -> None:
        super().__init__(parent)
        self.source = source
        self.text = ""
        self.ticked_only = False
        self.show_choice = SHOW_ALL
        self.sort_column = COL_NAME
        self.sort_order = Qt.AscendingOrder
        self.source_rows = self._wanted_rows()  # source row of each shown row
        source.dataChanged.connect(self._source_changed)
        source.modelAboutToBeReset.connect(self.beginResetModel)
        source.modelReset.connect(self._source_reset)

    def set_text(self, text: str) -> None:
        self.text = text.casefold().strip()
        self._rearrange()

    def set_ticked_only(self, enabled: bool) -> None:
        self.ticked_only = enabled
        self._rearrange()

    def set_show(self, show: str) -> None:
        self.show_choice = show
        self._rearrange()

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        self.sort_column, self.sort_order = column, order
        self._rearrange()

    def mapToSource(self, index) -> QModelIndex:  # noqa: N802
        return self.source.index(self.source_rows[index.row()], index.column()) if index.isValid() else QModelIndex()

    def _shows(self, item: SyncItem) -> bool:
        if self.ticked_only and not item.checked:
            return False
        if not shows(self.show_choice, item):
            return False
        return not self.text or self.text in item.path.casefold()

    def _wanted_rows(self) -> list[int]:
        items = self.source.plan.items
        rows = [row for row, item in enumerate(items) if self._shows(item)]
        if 0 <= self.sort_column < len(HEADERS):
            rows.sort(
                key=lambda row: self.source.sort_value(items[row], self.sort_column),
                reverse=self.sort_order == Qt.DescendingOrder,
            )
        return rows

    def _rearrange(self) -> None:
        """Filter and sort again; the selection follows its rows, and leaves with the hidden ones."""
        self.layoutAboutToBeChanged.emit()
        before = self.persistentIndexList()
        sources = [self.source_rows[index.row()] for index in before]
        self.source_rows = self._wanted_rows()
        if before:
            shown = {source: row for row, source in enumerate(self.source_rows)}
            self.changePersistentIndexList(before, [
                self.index(shown[source], index.column()) if source in shown else QModelIndex()
                for source, index in zip(sources, before)
            ])
        self.layoutChanged.emit()

    def _source_reset(self) -> None:
        self.source_rows = self._wanted_rows()
        self.endResetModel()

    def _source_changed(self, *_range) -> None:
        if self.source_rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.source_rows) - 1, len(HEADERS) - 1))

    # --- Qt model API -------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.source_rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return self.source.columnCount(parent)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        return self.source.headerData(section, orientation, role)

    def flags(self, index):
        return self.source.flags(index)

    def data(self, index, role=Qt.DisplayRole):
        return self.source.data(self.mapToSource(index), role)

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        return self.source.setData(self.mapToSource(index), value, role)


class SynchronizeDialog(QDialog):
    """Review differences, tick what to transfer, and pick each direction.

    Result codes: Accepted (transfer the ticked rows), Rejected, or
    RECOMPARE / RECOMPARE_SUGGESTED (the caller runs the comparison again).
    """

    RECOMPARE = 2
    RECOMPARE_SUGGESTED = 3
    RECALL_TAPE = 4  # The caller offers to recall tape_downloads().

    def __init__(
        self,
        plan: SyncPlan,
        local_folder: str,
        remote_path: str,
        parent=None,
        *,
        suggested_remote_path: str | None = None,
        confirm=None,
        mode: str = MODE_BOTH,
    ) -> None:
        super().__init__(parent)
        self.plan = plan
        self.local_folder = local_folder
        self.remote_path = remote_path
        self.suggested_remote_path = suggested_remote_path
        # Replaceable in tests; returns True to go ahead.
        self._confirm = confirm or self._ask_confirmation
        self.setWindowTitle("Synchronise folders")
        self.resize(1180, 720)
        self.setSizeGripEnabled(True)

        layout = QVBoxLayout(self)
        layout.addWidget(self._summary_box())
        layout.addWidget(self._tape_banner())
        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet("color: #c25e00; font-weight: 600;")  # Readable on light and dark.
        layout.addWidget(self.warning_label)
        if suggested_remote_path:
            layout.addWidget(self._suggestion_banner(suggested_remote_path))
        layout.addLayout(self._mode_row())
        layout.addLayout(self._filter_row())

        self.model = SyncTableModel(plan, self)
        self.proxy = SyncFilterProxy(self.model, self)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COL_NAME, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # Light stripes in the view's own order (sorted and filtered). The palette is
        # fixed so the forced dark text stays readable in Windows dark mode.
        self.table.setAlternatingRowColors(True)
        palette = self.table.palette()
        palette.setColor(QPalette.Base, ROW_COLOUR)
        palette.setColor(QPalette.AlternateBase, ROW_ALT_COLOUR)
        self.table.setPalette(palette)
        self.table.setShowGrid(False)
        self.table.setTextElideMode(Qt.ElideMiddle)  # Long names keep their distinct end.
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        for column, width in (
            (COL_TICK, 28),
            (COL_LOCAL_SIZE, 75),
            (COL_LOCAL_TIME, 120),
            (COL_ACTION, 100),
            (COL_REMOTE_SIZE, 115),
            (COL_REMOTE_TIME, 140),
            (COL_STATUS, 205),
        ):
            self.table.setColumnWidth(column, width)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_menu)
        self.table.clicked.connect(self._cell_clicked)
        layout.addWidget(self.table, stretch=1)

        hint = QLabel(
            "Click an Action to change its direction. Use Selected rows ▾ or right-click to tick, "
            "untick or change several rows. Nothing is ever deleted."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addLayout(self._button_row())

        self.model.changed.connect(self._update_summary)
        if mode != MODE_BOTH:
            # Opened from Send to / Get from QRIScloud: preset the direction.
            for button in self.mode_buttons.buttons():
                if button.property("mode") == mode:
                    button.setChecked(True)
            self.model.reset_to_mode(mode)
        self._update_summary()

    # --- layout -------------------------------------------------------------

    def _summary_box(self) -> QFrame:
        """What will happen, in one line, above the folders it happens between."""
        frame = QFrame()
        frame.setObjectName("syncSummary")
        frame.setStyleSheet(
            "#syncSummary { background: palette(base); border: 1px solid palette(mid); border-radius: 5px; }"
        )
        grid = QGridLayout(frame)
        grid.setContentsMargins(12, 8, 12, 8)
        grid.setVerticalSpacing(2)
        self.summary_label = QLabel()
        summary_font = self.summary_label.font()
        summary_font.setPointSizeF(summary_font.pointSizeF() + 3)
        summary_font.setBold(True)
        self.summary_label.setFont(summary_font)
        grid.addWidget(self.summary_label, 0, 0, 1, 2)
        for row, (title, path) in enumerate((("This computer", self.local_folder), ("QRIScloud", self.remote_path)), 1):
            grid.addWidget(QLabel(f"<b>{title}</b>"), row, 0)
            label = QLabel(path)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setTextFormat(Qt.PlainText)
            grid.addWidget(label, row, 1)
        grid.setColumnStretch(1, 1)
        counts = QLabel(self._counts_text())
        grid.addWidget(counts, 1, 2, 2, 1, Qt.AlignRight | Qt.AlignVCenter)
        return frame

    def _counts_text(self) -> str:
        same = self.plan.identical_files + self.plan.identical_archives
        parts = [f"{len(self.plan.items):,} difference(s)", f"{same:,} already the same"]
        kept = [
            item for item in self.plan.items
            if item.status == SyncStatus.REMOTE_ARCHIVE and item.path.casefold().endswith(".tar")
        ]
        if kept:
            size = format_bytes(sum(item.remote.size for item in kept if item.remote))
            parts.append(f"{len(kept):,} archive(s) kept only on QRIScloud ({size}), not downloaded")
        if self.plan.from_archive_files:
            parts.append(
                f"{self.plan.from_archive_files:,} file(s) here were got from an archive on QRIScloud, not sent back"
            )
        return "<br>".join(parts)

    def _tape_banner(self) -> QFrame:
        self.tape_banner = QFrame()
        self.tape_banner.setObjectName("tapeBanner")
        self.tape_banner.setStyleSheet(
            "#tapeBanner { background: #f1ecff; border: 1px solid #cdbcf5; border-radius: 5px; }"
            "#tapeBanner QLabel { color: #3f2490; }"
        )
        row = QHBoxLayout(self.tape_banner)
        row.setContentsMargins(10, 6, 10, 6)
        self.tape_label = QLabel()
        self.tape_label.setWordWrap(True)
        row.addWidget(self.tape_label, stretch=1)
        self.skip_tape_button = QPushButton("Untick files on tape")
        self.skip_tape_button.setToolTip("Leave out the files that would wait for a tape recall.")
        self.skip_tape_button.clicked.connect(self._untick_tape_downloads)
        self.recall_tape_button = QPushButton("Recall them first…")
        self.recall_tape_button.setToolTip(
            "Close this window and ask QRIScloud to bring these files back from tape. "
            "Run Synchronise again once they are on disk."
        )
        self.recall_tape_button.clicked.connect(lambda: self.done(self.RECALL_TAPE))
        row.addWidget(self.skip_tape_button)
        row.addWidget(self.recall_tape_button)
        self.tape_banner.hide()
        return self.tape_banner

    def _suggestion_banner(self, path: str) -> QFrame:
        frame = QFrame()
        frame.setStyleSheet("QFrame { background: #fff4d6; border: 1px solid #e3c27a; border-radius: 4px; }")
        row = QHBoxLayout(frame)
        folder = self.local_folder.rstrip("\\/").rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
        text = QLabel(
            f"Nothing matches between the two folders, but QRIScloud has a folder named <b>{folder}</b> here. "
            f"Did you mean to compare with <b>{path}</b>?"
        )
        text.setWordWrap(True)
        button = QPushButton("Compare with that folder")
        button.clicked.connect(lambda: self.done(self.RECOMPARE_SUGGESTED))
        row.addWidget(text, stretch=1)
        row.addWidget(button)
        return frame

    def _mode_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("<b>Direction</b>"))
        self.mode_buttons = QButtonGroup(self)
        for mode, text, tip in (
            (MODE_BOTH, "Both ways (newer file wins)", "Copy missing files both ways and replace older copies."),
            (MODE_UPLOAD, "Upload only", "Only tick files to send from this computer to QRIScloud."),
            (MODE_DOWNLOAD, "Download only", "Only tick files to bring from QRIScloud to this computer."),
        ):
            button = QRadioButton(text)
            button.setToolTip(tip + " You can still change any row.")
            button.setProperty("mode", mode)
            self.mode_buttons.addButton(button)
            row.addWidget(button)
            if mode == MODE_BOTH:
                button.setChecked(True)
        self.mode_buttons.buttonClicked.connect(lambda button: self.model.reset_to_mode(button.property("mode")))
        row.addSpacing(24)
        row.addWidget(QLabel("<b>Show</b>"))
        self.show_buttons = QButtonGroup(self)
        self.show_buttons.setExclusive(True)
        for show, text in SHOW_CHOICES:
            button = QPushButton(text)
            button.setCheckable(True)
            button.setProperty("show", show)
            button.setProperty("label", text)
            button.setStyleSheet(
                "QPushButton { border: 1px solid palette(mid); border-radius: 10px; padding: 2px 10px; }"
                "QPushButton:checked { background: #1240e0; color: white; border-color: #1240e0; }"
            )
            self.show_buttons.addButton(button)
            row.addWidget(button)
            if show == SHOW_ALL:
                button.setChecked(True)
        self.show_buttons.buttonClicked.connect(lambda button: self.proxy.set_show(button.property("show")))
        row.addStretch()
        return row

    def mode(self) -> str:
        button = self.mode_buttons.checkedButton()
        return button.property("mode") if button is not None else MODE_BOTH

    def _filter_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by name…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.proxy_text_changed)
        row.addWidget(self.filter_edit, stretch=1)
        return row

    def proxy_text_changed(self, text: str) -> None:
        self.proxy.set_text(text)

    def replaced_archives(self) -> list[SyncItem]:
        """Ticked archive rows whose upload replaces an archive on QRIScloud."""
        return [item for item in self.plan.chosen(UPLOAD) if item.status in REPLACES_ARCHIVE]

    def tape_downloads(self) -> list[SyncItem]:
        """Ticked downloads whose QRIScloud copy is on tape."""
        return [item for item in self.plan.chosen(DOWNLOAD) if item.remote is not None and item.remote.on_tape]

    def _untick_tape_downloads(self) -> None:
        tape = {id(item) for item in self.tape_downloads()}
        rows = [row for row, item in enumerate(self.plan.items) if id(item) in tape]
        self.model.update_rows(rows, checked=False)

    def _button_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.selected_rows_button = QToolButton()
        self.selected_rows_button.setText("Selected rows")
        self.selected_rows_button.setPopupMode(QToolButton.InstantPopup)
        self.selected_rows_button.setToolTip("Tick, untick or change the direction of the selected rows.")
        menu = QMenu(self.selected_rows_button)
        self._add_row_actions(menu)
        self.selected_rows_button.setMenu(menu)
        row.addWidget(self.selected_rows_button)
        tick_all = QPushButton("Tick all")
        untick_all = QPushButton("Untick all")
        tick_all.setToolTip("Tick every row shown in the list.")
        untick_all.setToolTip("Untick every row shown in the list.")
        tick_all.clicked.connect(lambda: self._bulk(checked=True, all_rows=True))
        untick_all.clicked.connect(lambda: self._bulk(checked=False, all_rows=True))
        row.addWidget(tick_all)
        row.addWidget(untick_all)
        recompare = QPushButton("Compare again")
        recompare.clicked.connect(lambda: self.done(self.RECOMPARE))
        row.addWidget(recompare)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.sync_button = QPushButton("Synchronise")
        self.sync_button.setStyleSheet(PRIMARY_BUTTON_STYLE)
        self.sync_button.setDefault(True)
        self.sync_button.clicked.connect(self._synchronise_clicked)
        row.addWidget(cancel)
        row.addWidget(self.sync_button)
        return row

    # --- behaviour -----------------------------------------------------------

    def _selected_source_rows(self) -> list[int]:
        rows = {self.proxy.mapToSource(index).row() for index in self.table.selectionModel().selectedRows()}
        return sorted(rows)

    def _bulk(self, *, checked: bool | None = None, direction: str | None = None, all_rows: bool = False) -> None:
        if all_rows:
            rows = list(self.proxy.source_rows)
            if checked:
                # Never tick a whole archive download, or an archive that would lose files, in bulk.
                rows = [row for row in rows if self.plan.items[row].status not in NOT_TICKED_BY_TICK_ALL]
        else:
            rows = self._selected_source_rows()
        if not rows:
            return
        self.model.update_rows(rows, checked=checked, direction=direction)

    def _cell_clicked(self, proxy_index) -> None:
        if proxy_index.column() == COL_ACTION:
            self.model.toggle_direction(self.proxy.mapToSource(proxy_index).row())

    def _show_menu(self, position) -> None:
        index = self.table.indexAt(position)
        if index.isValid() and not self.table.selectionModel().isRowSelected(index.row(), QModelIndex()):
            self.table.selectRow(index.row())
        menu = QMenu(self)
        self._add_row_actions(menu)
        menu.exec(self.table.viewport().mapToGlobal(position))

    def _add_row_actions(self, menu: QMenu) -> None:
        menu.addAction("Tick", lambda: self._bulk(checked=True))
        menu.addAction("Untick", lambda: self._bulk(checked=False))
        menu.addSeparator()
        menu.addAction("↑ Upload to QRIScloud", lambda: self._bulk(checked=True, direction=UPLOAD))
        menu.addAction("↓ Download to this computer", lambda: self._bulk(checked=True, direction=DOWNLOAD))

    def totals(self) -> dict[str, tuple[int, int]]:
        result = {}
        for direction in (UPLOAD, DOWNLOAD):
            items = self.plan.chosen(direction)
            result[direction] = (len(items), sum(item.transfer_bytes() for item in items))
        return result

    def _nothing_ticked_text(self) -> str:
        if self.plan.items and all(item.status in REPLACES_ARCHIVE for item in self.plan.items):
            return "Nothing is ticked, so nothing will be sent."
        return "Nothing ticked yet: tick the rows to copy."

    def _update_summary(self) -> None:
        totals = self.totals()
        up_count, up_bytes = totals[UPLOAD]
        down_count, down_bytes = totals[DOWNLOAD]
        parts = []
        if down_count:
            parts.append(f"Download {down_count:,} item(s) ({format_bytes(down_bytes)})")
        if up_count:
            archives = sum(1 for item in self.plan.chosen(UPLOAD) if item.is_archive)
            extra = f", {archives:,} as archives" if archives else ""
            parts.append(f"Upload {up_count:,} item(s) ({format_bytes(up_bytes)}{extra})")
        self.summary_label.setText("  ·  ".join(parts) if parts else self._nothing_ticked_text())
        self.sync_button.setText(self._action_text(up_count, down_count))
        newer = [item for item in (*self.plan.chosen(UPLOAD), *self.plan.chosen(DOWNLOAD)) if item.replaces_newer]
        conflicts = sum(
            1 for item in self.plan.items if item.checked and item.status == SyncStatus.CONFLICT
        )
        warnings = []
        if newer:
            warnings.append(f"⚠ {len(newer):,} ticked file(s) will replace a newer copy.")
        if conflicts:
            warnings.append(f"⚠ {conflicts:,} ticked file(s) differ in size but have the same time.")
        replaced = self.replaced_archives()
        undecided = sum(1 for item in self.plan.items if item.status in REPLACES_ARCHIVE and not item.checked)
        if undecided:
            warnings.append(
                f"{undecided:,} packed folder(s) (? Check) differ from the archive on QRIScloud. Unticked: the archive "
                "stays as it is. Ticked: it is replaced by only the files here. To add new files safely, put them in "
                "a new folder."
            )
        if replaced:
            warnings.append(
                f"⚠ {len(replaced):,} ticked archive(s) on QRIScloud will be replaced by exactly the files now "
                "here. Archived files no longer here are lost from QRIScloud."
            )
        self.warning_label.setText("  ".join(warnings))
        self.warning_label.setVisible(bool(warnings))
        tape = self.tape_downloads()
        if tape:
            self.tape_label.setText(
                f"<b>{len(tape):,} of the downloads are on tape ({format_bytes(sum(item.remote.size for item in tape))}).</b> "
                "Each waits for a tape recall, which can take hours."
            )
        self.tape_banner.setVisible(bool(tape))
        self.skip_tape_button.setVisible(bool(tape))
        self._update_show_counts()
        self.sync_button.setEnabled(up_count + down_count > 0)

    @staticmethod
    def _action_text(up_count: int, down_count: int) -> str:
        if up_count and down_count:
            return f"Download {down_count:,} and upload {up_count:,}"
        if up_count:
            return f"Upload {up_count:,} item(s)"
        if down_count:
            return f"Download {down_count:,} item(s)"
        return "Nothing ticked"

    def _update_show_counts(self) -> None:
        # One pass over the rows. The list is not refiltered here, so a row being
        # edited under a Show choice stays visible until the choice is clicked again.
        counts = dict.fromkeys((show for show, _text in SHOW_CHOICES), 0)
        for item in self.plan.items:
            for show in counts:
                if shows(show, item):
                    counts[show] += 1
        for button in self.show_buttons.buttons():
            button.setText(f"{button.property('label')} {counts[button.property('show')]:,}")

    def confirmation_text(self) -> str:
        totals = self.totals()
        up_count, up_bytes = totals[UPLOAD]
        down_count, down_bytes = totals[DOWNLOAD]
        uploads = self.plan.chosen(UPLOAD)
        downloads = self.plan.chosen(DOWNLOAD)
        lines = []
        if up_count:
            lines.append(f"Upload {up_count:,} item(s), {format_bytes(up_bytes)}, to:\n    {self.remote_path}")
            archives = [item for item in uploads if item.is_archive]
            if archives:
                archived_bytes = sum(item.archive.member_bytes for item in archives)
                lines.append(
                    f"    {len(archives):,} folder(s) are packed into .tar archives first. "
                    f"This needs about {format_bytes(archived_bytes)} of free space beside the local folder."
                )
            replaced = sum(1 for item in uploads if item.replaces_existing)
            if replaced:
                lines.append(f"    {replaced:,} existing file(s) on QRIScloud will be replaced.")
        if down_count:
            lines.append(f"Download {down_count:,} item(s), {format_bytes(down_bytes)}, to:\n    {self.local_folder}")
            replaced = sum(1 for item in downloads if item.replaces_existing)
            if replaced:
                lines.append(f"    {replaced:,} existing file(s) on this computer will be replaced.")
            tape = self.tape_downloads()
            if tape:
                lines.append(f"    {len(tape):,} of them are on tape and wait for a recall (can take hours).")
        replaced = self.replaced_archives()
        if replaced:
            likely = sum(1 for item in replaced if item.status == SyncStatus.ARCHIVE_SHRUNK)
            lines.append(
                f"\n⚠ {len(replaced):,} archive(s) on QRIScloud will be REPLACED by exactly the files now here. "
                "Any archived file no longer here will be LOST from QRIScloud."
                + (f" {likely:,} of them look bigger on QRIScloud than here." if likely else "")
            )
        newer = sum(1 for item in (*uploads, *downloads) if item.replaces_newer)
        if newer:
            lines.append(f"\n⚠ {newer:,} of the replaced file(s) are newer than the copy replacing them.")
        if not replaced:
            lines.append("\nNothing is deleted on either side.")
        return "\n".join(lines)

    def _ask_confirmation(self) -> bool:
        replaced = self.replaced_archives()
        if not replaced:
            return (
                QMessageBox.question(self, "Start synchronising?", self.confirmation_text(), QMessageBox.Yes | QMessageBox.No)
                == QMessageBox.Yes
            )
        # Replacing an archive can lose files on QRIScloud, like a remote delete: type a word.
        names = "\n".join(f"- {item.path or '(this folder)'}" for item in replaced[:10])
        if len(replaced) > 10:
            names += f"\n... and {len(replaced) - 10:,} more"
        typed, accepted = QInputDialog.getText(
            self,
            "Replace archives on QRIScloud?",
            f"{self.confirmation_text()}\n\nArchives to replace:\n{names}\n\nType {REPLACE_WORD} to go ahead.",
        )
        return accepted and typed.strip() == REPLACE_WORD

    def _synchronise_clicked(self) -> None:
        if not (self.plan.chosen(UPLOAD) or self.plan.chosen(DOWNLOAD)):
            return
        if self._confirm():
            self.accept()
