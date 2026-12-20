from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QApplication

from app.core.profiles import Profile
from app.core.receipt_recorder import ReceiptPlan
from app.core.rsync_command import build_rsync_command
from app.core.ssh_test import CommandResult
from app.gui import main_window
from app.gui.main_window import FallbackCommandWorker, MainWindow

PROFILE = Profile(name="Q0101", username="user", host="ssh1.qriscloud.org.au", rsync_path="rsync.exe")


def _download_worker(tmp_path: Path, *, resumable: bool = True, receipt: bool = False) -> FallbackCommandWorker:
    def factory(profile: Profile, is_retry: bool = False) -> list[str]:
        return build_rsync_command(
            profile, tmp_path, remote_path="/data/Q0101/x", direction="download", itemize=True, resume_partial=is_retry
        )

    worker = FallbackCommandWorker(
        PROFILE,
        factory,
        "download_test",
        receipt_plan=ReceiptPlan("download", tmp_path, "/data/Q0101/x") if receipt else None,
        receipt_base=(tmp_path, "/data/Q0101/x") if receipt else None,
        resumable=resumable,
    )
    worker.RETRY_DELAYS_SECONDS = (0, 0, 0)
    worker.HOST_WAIT_SECONDS = (0,)
    return worker


def _run(worker: FallbackCommandWorker) -> tuple[list[int], str]:
    results: list[int] = []
    output: list[str] = []
    worker.finished.connect(results.append)
    worker.output.connect(output.append)
    worker.run()
    return results, "".join(output)


def test_a_download_dropped_overnight_resumes_from_the_partial_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    worker = _download_worker(tmp_path)
    monkeypatch.setattr(main_window, "run_ssh_test", lambda *a, **k: CommandResult(0, "QRIS_SSH_OK"))
    commands: list[list[str]] = []
    codes = iter((12, 0))  # The connection drops, then the retry finishes.
    monkeypatch.setattr(worker.runner, "run", lambda command, *a, **k: commands.append(command) or next(codes))

    results, output = _run(worker)

    assert results == [0]
    assert len(commands) == 2
    assert "-W" in commands[0] and "--no-whole-file" not in commands[0]
    assert "-W" not in commands[1] and "--no-whole-file" in commands[1]
    assert "partial transfer was kept" in output


def test_a_download_is_not_retried_after_a_login_failure(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    worker = _download_worker(tmp_path)
    checks: list[str] = []

    def refused(profile, **_kwargs):
        checks.append(profile.host)
        return CommandResult(255, "user@host: Permission denied (publickey).")

    monkeypatch.setattr(main_window, "run_ssh_test", refused)
    monkeypatch.setattr(worker.runner, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rsync must not run")))

    results, output = _run(worker)

    assert results == [124]
    # One failed login: the other host would refuse the same key, and no waiting round.
    assert checks == ["ssh1.qriscloud.org.au"]
    assert "Waiting" not in output


def test_a_download_waits_for_qriscloud_when_no_host_answers(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    worker = _download_worker(tmp_path)
    answers = iter([CommandResult(255, "ssh: connect to host x port 22: Connection timed out")] * 2
                   + [CommandResult(0, "QRIS_SSH_OK")])
    monkeypatch.setattr(main_window, "run_ssh_test", lambda *a, **k: next(answers))
    monkeypatch.setattr(worker.runner, "run", lambda *a, **k: 0)

    results, output = _run(worker)

    assert results == [0]
    assert "Waiting 1 minute(s), then checking again" in output


def test_a_retried_download_writes_one_receipt(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    worker = _download_worker(tmp_path, receipt=True)
    monkeypatch.setattr(main_window, "run_ssh_test", lambda *a, **k: CommandResult(0, "QRIS_SSH_OK"))
    codes = iter((12, 0))
    monkeypatch.setattr(worker.runner, "run", lambda *a, **k: next(codes))
    receipts: list[tuple] = []
    monkeypatch.setattr(
        main_window, "record_transfer_receipt", lambda plan, profile, completed, **k: receipts.append((profile.host, completed))
    )

    results, _output = _run(worker)

    assert results == [0]
    # The retry moves to the other host; the receipt names the host that finished.
    assert receipts == [("ssh2.qriscloud.org.au", True)]


def test_commands_that_are_not_transfers_still_run_once(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    worker = FallbackCommandWorker(PROFILE, lambda profile: ["ssh", "mkdir"], "remote_mkdir")
    monkeypatch.setattr(main_window, "run_ssh_test", lambda *a, **k: CommandResult(0, "QRIS_SSH_OK"))
    calls: list[list[str]] = []
    monkeypatch.setattr(worker.runner, "run", lambda command, *a, **k: calls.append(command) or 12)

    results, _output = _run(worker)

    assert results == [12]
    assert calls == [["ssh", "mkdir"]]


def _window(monkeypatch, tmp_path) -> MainWindow:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    QApplication.instance() or QApplication([])
    return MainWindow()


class _QuickWorker(QObject):
    output = Signal(str)
    finished = Signal(int)

    def __init__(self, code: int) -> None:
        super().__init__()
        self.code = code

    @Slot()
    def run(self) -> None:
        self.finished.emit(self.code)

    @Slot()
    def cancel(self) -> None:
        pass


def _wait_until_idle(window: MainWindow) -> None:
    deadline = time.monotonic() + 5
    while (window.current_thread is not None or window._operation_started is not None) and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def test_the_pc_stays_awake_for_a_whole_chain_and_one_notice_comes_at_the_end(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    awake: list[bool] = []
    monkeypatch.setattr(main_window, "set_keep_awake", lambda on: awake.append(on) or True)
    alerts: list[object] = []
    monkeypatch.setattr(QApplication, "alert", lambda widget, *a: alerts.append(widget))
    monkeypatch.setattr(main_window.QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    window.NOTIFY_AFTER_SECONDS = 0

    # Like Synchronise: the upload's after_finish starts the download.
    def start_download(_worker, code: int) -> None:
        window._start_worker(_QuickWorker(1), "Synchronise: download")

    window._start_worker(_QuickWorker(0), "Synchronise: upload", after_finish=start_download)
    _wait_until_idle(window)

    assert awake == [True, False]
    assert alerts == [window]
    assert window.windowTitle() == "QRIS Rsync Manager"
    window.close()


def test_a_short_operation_brings_no_notice(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    monkeypatch.setattr(main_window, "set_keep_awake", lambda on: True)
    alerts: list[object] = []
    monkeypatch.setattr(QApplication, "alert", lambda widget, *a: alerts.append(widget))
    window._operation_started = main_window.time.monotonic()

    window._operation_chain_finished("Rename", 0)

    assert alerts == []


def test_progress_shows_in_the_window_title(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window.current_label = "Download"

    window._update_transfer_progress("  1,234,567  41%   12.00MB/s    0:05:00 (xfr#3, to-chk=10/20)\r")

    assert window.windowTitle() == "41% Download - QRIS Rsync Manager"


def test_an_error_in_a_follow_up_step_still_lets_the_pc_sleep(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    awake: list[bool] = []
    monkeypatch.setattr(main_window, "set_keep_awake", lambda on: awake.append(on) or True)
    errors: list[BaseException] = []
    monkeypatch.setattr(main_window.sys, "excepthook", lambda kind, error, trace: errors.append(error))

    def broken_follow_up(_worker, _code: int) -> None:
        raise RuntimeError("follow-up failed")

    window._start_worker(_QuickWorker(0), "Upload", after_finish=broken_follow_up)
    _wait_until_idle(window)

    assert awake == [True, False]
    assert window._operation_started is None
    window.close()
