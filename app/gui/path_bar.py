"""Back, Forward, Up and a clickable path for a file pane, plus its filter box."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QToolButton,
    QWidget,
)

from app.core.places import FolderHistory, path_segments

_LONGEST_LABEL = 28
_EDIT_SPACE = 30  # Always left free on the right for the pencil.


def menu_text(text: str) -> str:
    """Text for a menu or button, where a single & would become an underline."""
    return text.replace("&", "&&")


class _Crumbs(QWidget):
    """The folders of a path as buttons. The outer ones move into a … menu when space is short."""

    opened = Signal(str)
    editRequested = Signal()

    def __init__(self, kind: str, parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.path = ""
        self.buttons: list[QToolButton] = []
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setObjectName("crumbs")
        self.setStyleSheet(
            "#crumbs { background: palette(base); border: 1px solid palette(mid); border-radius: 3px; }"
            "#crumbs QToolButton { border: none; padding: 1px 3px; }"
            "#crumbs QToolButton:hover:enabled { background: palette(midlight); border-radius: 3px; }"
            "#crumbs QToolButton::menu-indicator { image: none; }"
        )
        self.setToolTip("Click a folder to open it. Click the empty space or the pencil to type or paste a path.")
        self.setCursor(Qt.IBeamCursor)
        self.more_button = self._button("…", "Folders further up")
        self.more_button.setPopupMode(QToolButton.InstantPopup)
        self.more_button.setMenu(QMenu(self.more_button))
        self.edit_button = self._button("✎", "Type or paste a path (Ctrl+L)")
        self.edit_button.clicked.connect(self.editRequested.emit)
        self._segments: list[tuple[str, str]] = []

    def _button(self, text: str, tooltip: str) -> QToolButton:
        button = QToolButton(self)
        button.setText(text)
        button.setToolTip(tooltip)
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.PointingHandCursor)
        return button

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.edit_button.sizeHint().height() + 2)

    def sizeHint(self) -> QSize:
        return QSize(300, self.minimumSizeHint().height())

    def set_path(self, path: str) -> None:
        if path == self.path:
            return
        self.path = path
        for button in self.buttons:
            button.hide()
            button.deleteLater()
        self._segments = path_segments(path, self.kind)
        self.buttons = []
        for position, (label, target) in enumerate(self._segments):
            last = position == len(self._segments) - 1
            short = label if len(label) <= _LONGEST_LABEL else label[: _LONGEST_LABEL - 1] + "…"
            button = self._button(menu_text(short) + ("" if last else "  ›"), target)
            if last:
                font = button.font()
                font.setBold(True)
                button.setFont(font)
            button.clicked.connect(lambda _checked=False, target=target: self.opened.emit(target))
            self.buttons.append(button)
        self._arrange()

    def _arrange(self) -> None:
        height = self.height()

        def place(button: QToolButton, x: int, width: int) -> int:
            button.setGeometry(x, 1, width, height - 2)
            button.show()
            return x + width

        widths = [button.sizeHint().width() for button in self.buttons]
        more = self.more_button.sizeHint().width()
        space = self.width() - _EDIT_SPACE - 4
        first = 0
        while first < len(widths) - 1 and sum(widths[first:]) + (more if first else 0) > space:
            first += 1
        x = 2
        self.more_button.setVisible(first > 0)
        if first:
            menu = self.more_button.menu()
            menu.clear()
            for label, target in self._segments[:first]:
                menu.addAction(menu_text(label), lambda target=target: self.opened.emit(target))
            x = place(self.more_button, x, more)
        for position, button in enumerate(self.buttons):
            if position < first:
                button.hide()
            else:
                # One very long folder name may still not fit: cut it, never the pencil.
                x = place(button, x, max(20, min(widths[position], self.width() - _EDIT_SPACE - x)))
        place(self.edit_button, self.width() - _EDIT_SPACE, _EDIT_SPACE - 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.editRequested.emit()


def remote_folder_text(edit: QLineEdit) -> str:
    """The QRIScloud folder in *edit*, without a trailing "/".

    Spaces at the end are dropped only from text someone typed: a folder that
    was opened may really end in one, and without it the path is another folder.
    """
    text = edit.text().strip() if edit.isModified() else edit.text().lstrip()
    return text.rstrip("/") or "/"


class PathBar(QStackedWidget):
    """Shows *edit*'s path as clickable folders, and *edit* itself while typing.

    The line edit stays the one place that holds the path, so code that reads
    or sets its text needs to know nothing about this widget.
    """

    opened = Signal(str)
    typed = Signal(str)  # Enter was pressed.
    left = Signal()  # The field was left without Enter.

    def __init__(self, edit: QLineEdit, kind: str, parent=None) -> None:
        super().__init__(parent)
        self.edit = edit
        self.crumbs = _Crumbs(kind)
        self.addWidget(self.crumbs)
        self.addWidget(edit)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.TabFocus)
        self._before = ""
        self._editing = False
        edit.textChanged.connect(self._text_changed)
        edit.installEventFilter(self)
        self.crumbs.opened.connect(self.opened.emit)
        self.crumbs.editRequested.connect(self.start_editing)
        self._text_changed()
        self.crumbs.setEnabled(edit.isEnabled())

    def is_editing(self) -> bool:
        return self._editing

    def start_editing(self) -> None:
        if not self.edit.isEnabled() or self.is_editing():
            return
        self._before = self.edit.text()
        self._editing = True
        self.setCurrentWidget(self.edit)
        self.edit.setFocus(Qt.OtherFocusReason)
        self.edit.selectAll()

    def _stop_editing(self) -> None:
        # First, so the focus lost by hiding the field does not count as leaving it.
        self._editing = False
        self.setCurrentWidget(self.crumbs)
        self._text_changed()

    def _text_changed(self, *_args) -> None:
        if not self.is_editing():
            self.crumbs.set_path(self.edit.text())

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.start_editing()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.edit:
            if event.type() == QEvent.EnabledChange:
                self.crumbs.setEnabled(self.edit.isEnabled())
            elif self.is_editing() and event.type() == QEvent.KeyPress:
                if event.key() == Qt.Key_Escape:
                    self.edit.setText(self._before)
                    self._stop_editing()
                    return True
                if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                    self._stop_editing()
                    self.typed.emit(self.edit.text().strip().strip('"'))
                    return True
            elif (
                self.is_editing()
                and event.type() == QEvent.FocusOut
                # A right-click menu or another window: still typing.
                and event.reason() not in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason)
            ):
                self._stop_editing()
                self.left.emit()
        return super().eventFilter(watched, event)


class NavigationRow(QWidget):
    """One pane's Back, Forward, Up, Refresh and path, with the pane's own buttons after them.

    Back and Forward work whenever Up does, so they follow the same busy rules.
    """

    openRequested = Signal(str)

    def __init__(
        self,
        edit: QLineEdit,
        kind: str,
        up_button: QPushButton,
        refresh_button: QPushButton,
        view: QAbstractItemView,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.history = FolderHistory()
        self._going: tuple[int, str] | None = None  # Back or Forward, until its folder has opened.
        self.view = view
        self.up_button = up_button
        self.back_button = QPushButton()
        self.forward_button = QPushButton()
        self.path_bar = PathBar(edit, kind)
        for button, icon, name, tooltip in (
            (self.back_button, QStyle.SP_ArrowBack, "Back", "Back to the previous folder (Alt+Left)"),
            (self.forward_button, QStyle.SP_ArrowForward, "Forward", "Forward (Alt+Right)"),
            (up_button, QStyle.SP_ArrowUp, "Up", "Up one level (Backspace)"),
            (refresh_button, QStyle.SP_BrowserReload, "Refresh", "Refresh: read this folder again (F5)"),
        ):
            button.setIcon(self.style().standardIcon(icon))
            button.setText("")
            button.setAccessibleName(name)
            button.setToolTip(tooltip)
            button.setFixedWidth(30)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        for button in (self.back_button, self.forward_button, up_button, refresh_button):
            self._layout.addWidget(button)
        self._layout.addWidget(self.path_bar, stretch=1)
        self.back_button.clicked.connect(lambda: self.go(-1))
        self.forward_button.clicked.connect(lambda: self.go(1))
        self.path_bar.opened.connect(self.openRequested.emit)
        self.path_bar.typed.connect(lambda _path: view.setFocus())
        up_button.installEventFilter(self)
        view.viewport().installEventFilter(self)
        self._update_buttons()

    def add_button(self, button: QWidget) -> None:
        self._layout.addWidget(button)

    def opened(self, path: str) -> None:
        """The pane now shows *path*."""
        if self._going is not None and self._going[1] == path:
            self.history.go(self._going[0])
        else:
            self.history.visit(path)
        self._going = None
        self._update_buttons()

    def reset(self, path: str = "") -> None:
        self.history.clear()
        self._going = None
        if path:
            self.history.visit(path)
        self._update_buttons()

    def can_go(self, step: int) -> bool:
        return self.up_button.isEnabled() and self.history.can_go(step)

    def go(self, step: int) -> None:
        if self.can_go(step):
            # The history moves once the folder has opened, so a failed Back changes nothing.
            self._going = (step, self.history.peek(step))
            self.openRequested.emit(self._going[1])

    def _update_buttons(self) -> None:
        self.back_button.setEnabled(self.can_go(-1))
        self.forward_button.setEnabled(self.can_go(1))

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.EnabledChange and watched is self.up_button:
            self._update_buttons()
        elif event.type() == QEvent.MouseButtonPress and event.button() in (Qt.BackButton, Qt.ForwardButton):
            self.go(-1 if event.button() == Qt.BackButton else 1)
            return True
        return super().eventFilter(watched, event)


class FilterBox(QLineEdit):
    """Narrows a pane to matching names. *note* says how much is hidden.

    Only what the pane shows changes: the folder buttons still use everything.
    """

    def __init__(self, view, on_changed: Callable[[], None] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.view = view
        self.setPlaceholderText("Filter this folder")
        self.setToolTip("Show only names containing this text, or matching a pattern such as *.jpg (Ctrl+F).")
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(70)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.hide()
        self._on_changed = on_changed
        self.textChanged.connect(self._apply)
        view.filterChanged.connect(self._show_note)

    def _apply(self, text: str) -> None:
        self.view.set_filter(text)
        if self._on_changed is not None:
            self._on_changed()

    def _show_note(self, shown: int, total: int) -> None:
        self.note.setVisible(bool(self.text().strip()))
        self.note.setText(
            f"Filter on: showing {shown:,} of {total:,} items. "
            "Transfers of the current folder still include everything in it."
        )

    def start(self) -> None:
        self.setFocus(Qt.ShortcutFocusReason)
        self.selectAll()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.clear()
            self.view.setFocus()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Down):
            self.view.setFocus()
            return
        super().keyPressEvent(event)
