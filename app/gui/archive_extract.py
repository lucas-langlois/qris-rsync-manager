"""Get files from an app archive on QRIScloud: pick members, then stream them here."""

from __future__ import annotations

import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from app.core.archive_extract import (
    ArchiveMember,
    ArchiveStreamError,
    ArchiveStreamWriter,
    append_extract_records,
    build_archive_info_command,
    build_extract_command,
    build_read_inventory_command,
    choose_members,
    inventory_path_for,
    local_name,
    member_list_bytes,
    parse_archive_info,
    parse_inventory,
    remove_empty_incoming,
)
from app.core.askpass import build_askpass_environment, scrub_askpass_environment
from app.core.logging_utils import new_log_file
from app.core.profiles import Profile, fallback_hosts, profile_with_host
from app.core.remote_dirs import format_bytes, is_on_tape
from app.gui.styles import PRIMARY_BUTTON_STYLE

SSH_CONNECT_FAILURE = 255
STOPPED = 130
SOME_FILES_MISSING = 23
# Log line the activity panel turns into the progress bar (see main_window._app_step_progress).
PROGRESS_LINE = "Getting files from the archive: {done:,} of {total:,} files, {percent}%\n"
RECORD_FLUSH_EVERY = 200


def _creationflags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0


def _auth_failed(text: str) -> bool:
    return "permission denied" in text.lower()


class ArchiveInfoWorker(QObject):
    """Checks the archive and its inventory are on disk, then reads the inventory.

    Reading a file on tape starts a recall, so the inventory is read only when
    neither file is on tape. Results: ``members``, or ``on_tape`` (path, size, blocks).
    """

    output = Signal(str)
    finished = Signal(int)

    def __init__(self, profile: Profile, tar_path: str, ssh_path: str, passphrase: str = "") -> None:
        super().__init__()
        self.profile = profile
        self.tar_path = tar_path
        self.ssh_path = ssh_path
        self.passphrase = passphrase
        self.members: list[ArchiveMember] | None = None
        self.on_tape: list[tuple[str, int, int]] = []
        # The inventory's (size, modified ns): which version of the archive the files come from.
        self.inventory_version: tuple[int, int] = (0, 0)
        self.problem = ""
        self._cancelled = threading.Event()
        self._process: subprocess.Popen | None = None

    @Slot()
    def run(self) -> None:
        try:
            code = self._run()
        except Exception as exc:  # Never leave the activity panel running.
            self.problem = f"Could not read the archive list: {exc}"
            code = 1
        if self.problem:
            self.output.emit(self.problem + "\n")
        self.finished.emit(STOPPED if self._cancelled.is_set() else code)

    def _run(self) -> int:
        inventory = inventory_path_for(self.tar_path)
        for host in fallback_hosts(self.profile):
            if self._cancelled.is_set():
                return STOPPED
            profile = profile_with_host(self.profile, host)
            self.output.emit(f"Checking the archive on {host}...\n")
            code, text = self._ssh(build_archive_info_command(profile, self.tar_path, self.ssh_path, not self.passphrase))
            if code == SSH_CONNECT_FAILURE and _auth_failed(text):
                self.problem = f"QRIScloud refused your SSH key.\n{text.strip()}"
                return code
            if code == SSH_CONNECT_FAILURE:
                self.output.emit(text)
                continue
            info = parse_archive_info(text)
            if self.tar_path not in info:
                self.problem = f"The archive was not found on QRIScloud: {self.tar_path}\n{text.strip()}"
                return code or 1
            if inventory not in info:
                self.problem = (
                    "This archive has no inventory beside it, so its file list cannot be shown. "
                    "Only archives made by this app can be opened."
                )
                return 1
            self.on_tape = [
                (path, size, blocks) for path, (size, blocks, _modified) in info.items() if is_on_tape(size, blocks)
            ]
            self.inventory_version = (info[inventory][0], info[inventory][2])
            if self.on_tape:
                self.output.emit("The archive is on tape; it must be recalled before files can be got from it.\n")
                return 0
            code, text = self._ssh(build_read_inventory_command(profile, self.tar_path, self.ssh_path, not self.passphrase))
            if code != 0:
                self.problem = f"Could not read the archive inventory (code {code}).\n{text.strip()}"
                return code
            try:
                self.members = parse_inventory(text)
            except ValueError as exc:
                self.problem = str(exc)
                return 1
            self.output.emit(f"The archive lists {len(self.members):,} files.\n")
            return 0
        self.problem = self.problem or "No QRIScloud host could be reached."
        return SSH_CONNECT_FAILURE

    def _ssh(self, command: list[str]) -> tuple[int, str]:
        env = build_askpass_environment(self.passphrase, ssh_path=self.ssh_path)
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=_creationflags(),
                env=env,
            )
            self._process = process
            if self._cancelled.is_set():
                process.terminate()
            out, err = process.communicate()
        finally:
            self._process = None
            scrub_askpass_environment(env)
        # Split on \n only: names may hold other line breaks.
        text = out.decode("utf-8", "replace")
        errors = "".join(
            line + "\n" for line in err.decode("utf-8", "replace").split("\n") if line.strip() and not line.startswith("**")
        )
        return process.returncode, text if process.returncode == 0 else text + errors

    @Slot()
    def cancel(self) -> None:
        self._cancelled.set()
        process = self._process
        if process is not None and process.poll() is None:
            process.terminate()


class ArchiveExtractWorker(QObject):
    """Streams the chosen members out of the archive into *destination*."""

    output = Signal(str)
    finished = Signal(int)

    def __init__(
        self,
        profile: Profile,
        tar_path: str,
        members: list[ArchiveMember],
        destination: Path,
        ssh_path: str,
        passphrase: str = "",
        inventory_version: tuple[int, int] = (0, 0),
    ) -> None:
        super().__init__()
        self.profile = profile
        self.tar_path = tar_path
        self.inventory_version = inventory_version
        self._auth_refused = False
        self.archive_name = tar_path.rsplit("/", 1)[-1]
        self.members = list(members)
        self.destination = Path(destination)
        self.ssh_path = ssh_path
        self.passphrase = passphrase
        self._cancelled = threading.Event()
        self._process: subprocess.Popen | None = None
        self._log_file: Path | None = None

    def _emit(self, text: str) -> None:
        self.output.emit(text)
        if self._log_file is not None:
            try:
                with open(self._log_file, "a", encoding="utf-8") as handle:
                    handle.write(text)
            except OSError:
                pass

    @Slot()
    def run(self) -> None:
        self._log_file = new_log_file("archive_get")
        try:
            code = self._run()
        except Exception as exc:
            self._emit(f"Getting files from the archive failed: {exc}\n")
            code = 1
        if self._cancelled.is_set():
            code = STOPPED
        self.output.emit(f"\nLog saved to: {self._log_file}\n")
        self.finished.emit(code)

    def _run(self) -> int:
        choice = choose_members(self.destination, self.members)
        self._emit(f"Archive: {self.tar_path}\nInto: {self.destination}\n")
        if choice.already_here:
            self._emit(f"{len(choice.already_here):,} file(s) are already here with the same size and time; skipped.\n")
        for member in choice.kept_local:
            self._emit(f"Kept your copy, not replaced (a different file with this name is here): {member.name}\n")
        wanted = choice.to_get
        if not wanted:
            self._emit("Nothing to get.\n")
            return SOME_FILES_MISSING if choice.kept_local else 0
        total = len(wanted)
        total_bytes = sum(member.size for member in wanted)
        self._emit(f"Getting {total:,} file(s), {format_bytes(total_bytes)}.\n")
        got = 0
        code = 1
        for host in fallback_hosts(self.profile):
            if self._cancelled.is_set():
                return STOPPED
            remaining = [member for member in wanted if not (self.destination / local_name(member.name)).exists()]
            code, done, missing = self._extract(profile_with_host(self.profile, host), remaining, got, total)
            got += done
            if code in (0, STOPPED) or missing or code != SSH_CONNECT_FAILURE or self._auth_refused:
                break
            self._emit(f"The connection to {host} failed; trying the other host.\n")
        remove_empty_incoming(self.destination)
        if code == STOPPED:
            return STOPPED
        self._emit(f"Got {got:,} of {total:,} file(s) into {self.destination}.\n")
        if code == 0 and choice.kept_local:
            return SOME_FILES_MISSING
        return code

    def _extract(
        self, profile: Profile, members: list[ArchiveMember], done_before: int, total: int
    ) -> tuple[int, int, list[ArchiveMember]]:
        pending_records: list[ArchiveMember] = []
        written: list[ArchiveMember] = []
        last_percent = [-1]
        total_bytes = max(1, sum(member.size for member in members))

        def flush_records() -> None:
            if pending_records:
                append_extract_records(self.destination, self.archive_name, pending_records, *self.inventory_version)
                pending_records.clear()

        def on_file(member: ArchiveMember) -> None:
            written.append(member)
            pending_records.append(member)
            if len(pending_records) >= RECORD_FLUSH_EVERY:
                flush_records()

        writer = ArchiveStreamWriter(self.destination, members, on_file)
        command = build_extract_command(profile, self.tar_path, self.ssh_path, not self.passphrase)
        env = build_askpass_environment(self.passphrase, ssh_path=self.ssh_path)
        errors: list[str] = []
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=_creationflags(),
                env=env,
            )
            self._process = process
            names = member_list_bytes(members)

            def send_names() -> None:
                try:
                    process.stdin.write(names)
                    process.stdin.close()
                except OSError:
                    pass

            def read_errors() -> None:
                for raw in process.stderr:
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line and not line.startswith("**") and len(errors) < 200:
                        errors.append(line)

            threads = [threading.Thread(target=send_names, daemon=True), threading.Thread(target=read_errors, daemon=True)]
            for thread in threads:
                thread.start()
            stream_error = ""
            try:
                while True:
                    chunk = process.stdout.read1(1 << 20)
                    if not chunk:
                        break
                    writer.feed(chunk)
                    percent = int(100 * writer.bytes_written / total_bytes)
                    if percent != last_percent[0]:
                        last_percent[0] = percent
                        self._emit(PROGRESS_LINE.format(done=done_before + len(written), total=total, percent=percent))
                missing = writer.finish()
            except (ArchiveStreamError, OSError) as exc:
                stream_error = str(exc)
                writer.abort()
                missing = []
                if process.poll() is None:
                    process.kill()
            code = process.wait()
            for thread in threads:
                thread.join(timeout=5)
        finally:
            self._process = None
            scrub_askpass_environment(env)
            writer.abort()
            flush_records()
        for line in errors:
            self._emit(line + "\n")
        self._auth_refused = _auth_failed("\n".join(errors))
        if self._cancelled.is_set():
            self._emit("Stopped. Files already got are kept; getting them again skips them.\n")
            return STOPPED, len(written), []
        if stream_error:
            self._emit(stream_error + "\n")
            return (code if code == SSH_CONNECT_FAILURE else 1), len(written), []
        if code == SSH_CONNECT_FAILURE:
            # ssh itself failed (refused key, lost network): nothing is known about the archive.
            return code, len(written), []
        if missing:
            for member in missing[:50]:
                self._emit(f"Not found in the archive: {member.name}\n")
            return SOME_FILES_MISSING, len(written), missing
        return code, len(written), []

    @Slot()
    def cancel(self) -> None:
        self._cancelled.set()
        process = self._process
        if process is not None and process.poll() is None:
            process.kill()


class _MemberModel(QAbstractTableModel):
    """Archive members with a tick box, filtered by name; light enough for 150,000 rows.

    Filtering here, not in a proxy, keeps it to one list comprehension
    instead of one Python call per row.
    """

    HEADERS = ("Name", "Size", "Modified")
    ticks_changed = Signal()

    def __init__(self, members: list[ArchiveMember], parent=None) -> None:
        super().__init__(parent)
        self.members = members
        self.checked = [False] * len(members)
        self._folded = [member.name.casefold() for member in members]
        self.rows = list(range(len(members)))  # Shown members, by index.

    def set_filter(self, text: str) -> None:
        needle = text.strip().casefold()
        self.beginResetModel()
        self.rows = [index for index, name in enumerate(self._folded) if needle in name]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        return None

    def flags(self, index):
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        return base | Qt.ItemIsUserCheckable if index.column() == 0 else base

    def data(self, index, role=Qt.DisplayRole):
        position = self.rows[index.row()]
        member = self.members[position]
        column = index.column()
        if role == Qt.CheckStateRole and column == 0:
            return Qt.Checked if self.checked[position] else Qt.Unchecked
        if role == Qt.DisplayRole:
            if column == 0:
                return member.name
            if column == 1:
                return format_bytes(member.size)
            try:
                return datetime.fromtimestamp(member.modified_ns / 1_000_000_000).strftime("%Y-%m-%d %H:%M")
            except (OSError, OverflowError, ValueError):
                return ""  # Windows cannot show dates before 1970 or after 3000.
        if role == Qt.TextAlignmentRole and column == 1:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def setData(self, index, value, role=Qt.EditRole) -> bool:
        if role != Qt.CheckStateRole or index.column() != 0:
            return False
        self.checked[self.rows[index.row()]] = Qt.CheckState(value) == Qt.Checked
        self.dataChanged.emit(index, index, [Qt.CheckStateRole])
        self.ticks_changed.emit()
        return True

    def set_checked(self, checked: bool, shown_only: bool) -> None:
        for position in self.rows if shown_only else range(len(self.members)):
            self.checked[position] = checked
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0), [Qt.CheckStateRole])
        self.ticks_changed.emit()


class ArchiveExtractDialog(QDialog):
    """Tick the files to get out of one archive. Tick all to unpack it."""

    def __init__(self, tar_path: str, members: list[ArchiveMember], destination: Path, parent=None) -> None:
        super().__init__(parent)
        self.members = members
        self.destination = destination
        name = tar_path.rsplit("/", 1)[-1]
        self.setWindowTitle(f"Get files from {name}")
        self.resize(820, 620)
        layout = QVBoxLayout(self)

        heading = QLabel(
            f"<b>{name}</b> on QRIScloud holds {len(members):,} files "
            f"({format_bytes(sum(m.size for m in members))}). Tick the ones you need; only those are sent."
        )
        heading.setWordWrap(True)
        heading.setTextFormat(Qt.RichText)
        layout.addWidget(heading)
        where = QLabel(f"They go into: {destination}")
        where.setWordWrap(True)
        where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        where.setStyleSheet("color: #5b6670;")
        layout.addWidget(where)

        filter_row = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Show names containing…")
        self.filter_edit.setClearButtonEnabled(True)
        filter_row.addWidget(self.filter_edit, stretch=1)
        self.tick_shown_button = QPushButton("Tick shown")
        self.untick_shown_button = QPushButton("Untick shown")
        filter_row.addWidget(self.tick_shown_button)
        filter_row.addWidget(self.untick_shown_button)
        layout.addLayout(filter_row)

        self.model = _MemberModel(members, self)
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().setVisible(False)
        self.view.setWordWrap(False)
        self.view.setTextElideMode(Qt.ElideMiddle)
        header = self.view.horizontalHeader()
        header.setResizeContentsPrecision(200)  # Measure 200 rows, not 150,000.
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        layout.addWidget(self.view, stretch=1)

        note = QLabel(
            "Files already here with the same size and time are skipped. "
            "A different file with the same name is never replaced. "
            "Synchronise remembers these files came from this archive and does not send them back."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #5b6670;")
        layout.addWidget(note)

        buttons = QHBoxLayout()
        self.tick_all_button = QPushButton("Tick all (unpack everything)")
        self.untick_all_button = QPushButton("Untick all")
        buttons.addWidget(self.tick_all_button)
        buttons.addWidget(self.untick_all_button)
        buttons.addStretch(1)
        self.summary_label = QLabel()
        buttons.addWidget(self.summary_label)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.get_button = QPushButton()
        self.get_button.setStyleSheet(PRIMARY_BUTTON_STYLE)
        self.get_button.clicked.connect(self.accept)
        buttons.addWidget(self.get_button)
        layout.addLayout(buttons)

        self.filter_edit.textChanged.connect(self.model.set_filter)
        self.tick_shown_button.clicked.connect(lambda: self._tick(True, shown_only=True))
        self.untick_shown_button.clicked.connect(lambda: self._tick(False, shown_only=True))
        self.tick_all_button.clicked.connect(lambda: self._tick(True, shown_only=False))
        self.untick_all_button.clicked.connect(lambda: self._tick(False, shown_only=False))
        self.model.ticks_changed.connect(self._update_summary)
        self._update_summary()

    def _tick(self, checked: bool, shown_only: bool) -> None:
        self.model.set_checked(checked, shown_only)

    def chosen(self) -> list[ArchiveMember]:
        return [member for member, checked in zip(self.members, self.model.checked) if checked]

    def _update_summary(self, *_args) -> None:
        chosen = self.chosen()
        size = format_bytes(sum(member.size for member in chosen))
        if not chosen:
            self.summary_label.setText("Nothing ticked")
            self.get_button.setText("Get files")
            self.get_button.setEnabled(False)
            return
        everything = len(chosen) == len(self.members)
        self.summary_label.setText(f"{len(chosen):,} of {len(self.members):,} ticked ({size})")
        self.get_button.setText("Unpack all files" if everything else f"Get {len(chosen):,} file(s)")
        self.get_button.setEnabled(True)
