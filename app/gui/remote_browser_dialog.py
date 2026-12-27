from __future__ import annotations

import subprocess
import sys
import threading

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from app.gui.path_bar import remote_folder_text
from app.gui.worker_thread import run_when_started

from app.core.askpass import build_askpass_environment, scrub_askpass_environment, ssh_key_was_rejected
from app.core.profiles import Profile, fallback_hosts, profile_with_host
from app.core.remote_dirs import (
    RemoteDirectoryCache,
    RemoteEntry,
    build_list_remote_entries_command,
    parse_remote_entries,
)


class RemoteListWorker(QObject):
    finished = Signal(object, str)
    STOP_GRACE_SECONDS = 5.0

    def __init__(self, command: list[str], passphrase: str, attempts: list[tuple[str, list[str]]] | None = None) -> None:
        super().__init__()
        self.command = command
        self.passphrase = passphrase
        self.attempts = attempts or [("remote", command)]
        self._cancelled = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None

    @Slot()
    def run(self) -> None:
        creationflags = 0
        if sys.platform.startswith("win"):
            creationflags = subprocess.CREATE_NO_WINDOW
        errors: list[str] = []
        for host, command in self.attempts:
            if self._cancelled.is_set():
                self.finished.emit([], "Remote listing was cancelled.")
                return
            env = build_askpass_environment(self.passphrase, ssh_path=command[0])
            try:
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    shell=False,
                    creationflags=creationflags,
                    env=env,
                )
                self._process = process
                if self._cancelled.is_set():
                    self._stop_process(process)
                    self.finished.emit([], "Remote listing was cancelled.")
                    return
                try:
                    output = _decode(process.communicate(timeout=60)[0])
                except subprocess.TimeoutExpired:
                    output = self._stop_process(process)
                    errors.append(f"{host}: remote listing timed out after 60 seconds.")
                    continue
                if self._cancelled.is_set():
                    self.finished.emit([], "Remote listing was cancelled.")
                    return
                if process.returncode == 0:
                    self.finished.emit(parse_remote_entries(output), "")
                    return
                errors.append(f"{host}: {output or f'exit code {process.returncode}'}")
                if ssh_key_was_rejected(output):
                    # The other host would refuse the same key: one failed login, not two.
                    break
            except OSError as exc:
                errors.append(f"{host}: remote listing failed to start: {exc}")
            finally:
                self._process = None
                scrub_askpass_environment(env)
        self.finished.emit([], "\n".join(errors) or "Remote listing failed.")

    @Slot()
    def cancel(self) -> None:
        self._cancelled.set()
        process = self._process
        if process and process.poll() is None:
            process.terminate()
            killer = threading.Timer(self.STOP_GRACE_SECONDS, self._kill_if_running, args=(process,))
            killer.daemon = True
            killer.start()

    @staticmethod
    def _kill_if_running(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.kill()

    @staticmethod
    def _stop_process(process: subprocess.Popen[bytes]) -> str:
        if process.poll() is not None:
            return _decode(process.communicate()[0])
        process.terminate()
        try:
            output, _ = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
        return _decode(output)


def _decode(output: bytes | None) -> str:
    # Bytes, not text mode: text mode turns a lone "\r" in a file name
    # (Mac "Icon\r") into a line break.
    return (output or b"").decode("utf-8", errors="replace")


class RemoteBrowserDialog(QDialog):
    def __init__(self, profile: Profile, ssh_path: str, start_path: str, passphrase: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Remote Browser")
        self.resize(860, 560)
        self.profile = profile
        self.ssh_path = ssh_path
        self.passphrase = passphrase
        self.selected_path = start_path.lstrip() or profile.remote_path
        self._thread: QThread | None = None
        self._pending_path: str | None = None
        self._pending_force = False
        self._reject_when_stopped = False
        self._entries: list[RemoteEntry] = []
        self._directory_cache = RemoteDirectoryCache()

        self.path_edit = QLineEdit(self.selected_path)
        self.status_label = QLabel()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Type", "Name", "Path"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.itemDoubleClicked.connect(self._open_row)

        self.up_button = QPushButton("Up")
        self.refresh_button = QPushButton("Refresh")
        self.open_button = QPushButton("Open")
        self.use_button = QPushButton("Use selected/current path")
        self.cancel_button = QPushButton("Cancel")

        self._build_ui()
        self._connect()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("Remote path"))
        path_row.addWidget(self.path_edit, stretch=1)
        path_row.addWidget(self.up_button)
        path_row.addWidget(self.refresh_button)
        layout.addLayout(path_row)

        layout.addWidget(self.table, stretch=1)
        layout.addWidget(self.status_label)

        button_row = QHBoxLayout()
        button_row.addWidget(self.open_button)
        button_row.addStretch()
        button_row.addWidget(self.use_button)
        button_row.addWidget(self.cancel_button)
        layout.addLayout(button_row)

    def _connect(self) -> None:
        self.up_button.clicked.connect(self.go_up)
        self.refresh_button.clicked.connect(lambda: self.refresh(force=True))
        self.open_button.clicked.connect(self.open_selected)
        self.use_button.clicked.connect(self.use_path)
        self.cancel_button.clicked.connect(self.reject)
        self.path_edit.returnPressed.connect(lambda: self.refresh(force=True))

    def refresh(self, force: bool = False) -> None:
        requested_path = remote_folder_text(self.path_edit)
        if self._thread:
            self._pending_path = requested_path
            self._pending_force = self._pending_force or force
            cached = None if force else self._directory_cache.get(self.profile, requested_path)
            if cached is not None:
                self._entries = cached
                self._populate_table(cached)
                self.status_label.setText(f"Showing cached {requested_path}. Use Refresh to reload.")
                self.table.setEnabled(True)
                self.up_button.setEnabled(True)
            else:
                self.status_label.setText(f"Waiting to open {requested_path}...")
            return
        cached = None if force else self._directory_cache.get(self.profile, requested_path)
        if cached is not None:
            self.selected_path = requested_path
            self._entries = cached
            self._populate_table(cached)
            self.status_label.setText(f"Showing cached {requested_path}. Use Refresh to reload.")
            return
        path = remote_folder_text(self.path_edit) if self.path_edit.text().strip() else ""
        try:
            attempts = [
                (
                    host,
                    build_list_remote_entries_command(
                        profile_with_host(self.profile, host),
                        path,
                        ssh_path=self.ssh_path,
                        batch_mode=not bool(self.passphrase),
                    ),
                )
                for host in fallback_hosts(self.profile)
            ]
        except ValueError as exc:
            QMessageBox.warning(self, "Remote path", str(exc))
            return
        self.selected_path = requested_path
        self.status_label.setText("Loading...")
        self._set_busy(True)
        worker = RemoteListWorker(attempts[0][1], self.passphrase, attempts=attempts)
        worker.cache_profile = self.profile
        worker.cache_path = requested_path
        thread = QThread(self)
        thread.worker = worker
        worker.moveToThread(thread)
        worker.finished.connect(self._listing_finished)
        thread.finished.connect(self._thread_finished)
        thread.finished.connect(thread.deleteLater)
        run_when_started(thread, worker)
        self._thread = thread
        thread.start()

    @Slot(object, str)
    def _listing_finished(self, entries: object, error: str) -> None:
        worker = self.sender()
        if not isinstance(worker, RemoteListWorker):
            return
        try:
            current_path = remote_folder_text(self.path_edit)
            if current_path != worker.cache_path:
                return
            if error:
                if "cancelled" in error.lower():
                    self.status_label.setText("Remote listing cancelled.")
                    return
                self.status_label.setText("Listing failed.")
                QMessageBox.warning(self, "Remote listing failed", error)
                return
            self._entries = list(entries)
            self._directory_cache.put(worker.cache_profile, worker.cache_path, self._entries)
            self._populate_table(self._entries)
            self.status_label.setText(f"{len(self._entries)} items in {worker.cache_path}")
        finally:
            if self._thread is not None and getattr(self._thread, "worker", None) is worker:
                worker.deleteLater()
                self._thread.quit()

    @Slot()
    def _thread_finished(self) -> None:
        self._thread = None
        self._set_busy(False)
        if self._reject_when_stopped:
            self._reject_when_stopped = False
            super().reject()
            return
        pending_path = self._pending_path
        pending_force = self._pending_force
        self._pending_path = None
        self._pending_force = False
        if pending_path:
            self.path_edit.setText(pending_path)
            self.refresh(force=pending_force)

    def reject(self) -> None:
        if self._thread and self._thread.isRunning():
            self._reject_when_stopped = True
            self._pending_path = None
            self._pending_force = False
            self.status_label.setText("Cancelling remote listing...")
            self.cancel_button.setEnabled(False)
            if hasattr(self._thread, "worker"):
                self._thread.worker.cancel()
            return
        super().reject()

    def _populate_table(self, entries: list[RemoteEntry]) -> None:
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            type_item = QTableWidgetItem("Folder" if entry.is_dir else "File")
            name_item = QTableWidgetItem(entry.name)
            path_item = QTableWidgetItem(entry.path)
            for item in (type_item, name_item, path_item):
                item.setData(Qt.UserRole, entry.path)
                item.setData(Qt.UserRole + 1, entry.is_dir)
            self.table.setItem(row, 0, type_item)
            self.table.setItem(row, 1, name_item)
            self.table.setItem(row, 2, path_item)

    def _open_row(self, item: QTableWidgetItem) -> None:
        if item.data(Qt.UserRole + 1):
            path = str(item.data(Qt.UserRole))
            QTimer.singleShot(0, lambda path=path: self._navigate_to(path))

    def _navigate_to(self, path: str) -> None:
        self.path_edit.setText(path)
        self.refresh()

    def open_selected(self) -> None:
        item = self._selected_name_item()
        if item:
            self._open_row(item)

    def use_path(self) -> None:
        item = self._selected_name_item()
        if item and item.data(Qt.UserRole + 1):
            self.selected_path = str(item.data(Qt.UserRole))
        else:
            self.selected_path = remote_folder_text(self.path_edit)
        self.accept()

    def go_up(self) -> None:
        current = remote_folder_text(self.path_edit)
        if current == "/":
            return
        parent = current.rsplit("/", 1)[0] or "/"
        self.path_edit.setText(parent)
        self.refresh()

    def _selected_name_item(self) -> QTableWidgetItem | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.table.item(rows[0].row(), 1)

    def _set_busy(self, busy: bool) -> None:
        self.up_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)
        self.open_button.setEnabled(not busy)
        self.use_button.setEnabled(not busy)
        self.path_edit.setEnabled(not busy)
