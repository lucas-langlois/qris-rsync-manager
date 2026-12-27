"""Faults found by the December 2026 audit, each run the way it happened."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QAbstractItemModelTester, QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app.core import archive_upload, login_process, receipts
from app.core.archive_upload import analyze_upload_tree, archive_expectations, plan_archive_batches
from app.core.bunya import BunyaJob, BunyaSettings
from app.core.medici import TapeFile, TapeStatus
from app.core.paths import ssh_host_key_options, windows_path_to_msys
from app.core.profiles import Profile
from app.core.rsync_command import build_ssh_transport
from app.core.sync_compare import DOWNLOAD, MODE_DOWNLOAD, UPLOAD, FileRecord, build_sync_plan
from app.gui import main_window as mw
from app.gui import recall_jobs, tape_status
from app.gui.sync_dialog import COL_ACTION, COL_LOCAL_SIZE, COL_NAME, SHOW_TICKED, SynchronizeDialog

MSYS_SSH = Path("C:/msys64/usr/bin/ssh.exe")
MSYS_RSYNC = Path("C:/msys64/usr/bin/rsync.exe")
PROFILE = Profile(
    name="Q0101", username="user", host="ssh1.qriscloud.org.au", rsync_path=sys.executable, remote_path="/data/Q0101"
)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _wait(condition, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        _app().processEvents()
        time.sleep(0.005)
    return bool(condition())


# --- 5. Operations that follow each other ----------------------------------------------


@pytest.fixture
def window(monkeypatch, tmp_path):
    """A window whose workers only note that they ran; ``ran`` also holds the listings."""
    _app()
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    ran: list[str] = []

    def runs(name: str, code: int = 0):
        def run(self) -> None:
            ran.append(name)
            self.finished.emit(code)

        return run

    def list_folder(self) -> None:
        ran.append("listing")
        self.finished.emit([], "")

    for box in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, box, lambda *args, **_k: ran.append(f"message: {args[2]}"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    monkeypatch.setattr(mw, "set_keep_awake", lambda _on: True)
    monkeypatch.setattr(mw.RemoteListWorker, "run", list_folder)
    monkeypatch.setattr(mw.SyncUploadWorker, "run", runs("upload"))
    monkeypatch.setattr(mw.RecallMediciWorker, "run", runs("recall"))
    monkeypatch.setattr(mw.FallbackCommandWorker, "run", runs("download"))
    window = mw.MainWindow()
    window.profiles = [PROFILE]
    window._load_profile_combo("Q0101")
    window.detected_ssh = sys.executable
    monkeypatch.setattr(window, "_get_session_passphrase", lambda _profile: "")
    window.ran = ran
    window.runs = runs
    window.is_idle = lambda: window.current_thread is None and window.remote_thread is None
    assert _wait(window.is_idle)
    ran.clear()
    yield window
    _wait(window.is_idle)
    window.close()


def _both_ways():
    plan = build_sync_plan({"a.txt": FileRecord("a.txt", 1, 1000.0)}, {"b.txt": FileRecord("b.txt", 2, 1000.0)})
    assert len(plan.chosen(UPLOAD)) == len(plan.chosen(DOWNLOAD)) == 1
    return plan


def test_synchronise_both_ways_downloads_after_the_upload(window, tmp_path) -> None:
    window._start_sync_transfer(_both_ways(), None, str(tmp_path), "/data/Q0101")

    assert _wait(lambda: "listing" in window.ran and window.is_idle())
    # The QRIScloud pane is listed once, when both steps are done.
    assert window.ran == ["upload", "download", "listing"]


def test_a_failed_download_still_refreshes_what_the_upload_changed(window, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(mw.FallbackCommandWorker, "run", window.runs("download", 23))

    window._start_sync_transfer(_both_ways(), None, str(tmp_path), "/data/Q0101")

    assert _wait(lambda: "listing" in window.ran and window.is_idle())
    assert window.ran == ["upload", "download", "listing"]


def test_a_failed_upload_downloads_nothing_and_refreshes(window, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(mw.SyncUploadWorker, "run", window.runs("upload", 23))

    window._start_sync_transfer(_both_ways(), None, str(tmp_path), "/data/Q0101")

    assert _wait(lambda: "listing" in window.ran and window.is_idle())
    assert window.ran == ["upload", "listing"]


def test_recall_then_download_does_download(window, monkeypatch, tmp_path) -> None:
    def tape_check(self) -> None:
        window.ran.append("tape check")
        self.result = TapeStatus()
        self.result.add(TapeFile("/data/Q0101/x", 10**7, 1))
        self.finished.emit(0)

    monkeypatch.setattr(mw.TapeStatusWorker, "run", tape_check)
    monkeypatch.setattr(mw.TapeStatusDialog, "exec", lambda _self: QDialog.Accepted)

    window._start_resolved_rsync(
        PROFILE, False, "download", "folder", [], [], None, None, str(tmp_path), "/data/Q0101", None, None
    )

    assert _wait(lambda: "listing" in window.ran and window.is_idle())
    assert window.ran == ["tape check", "recall", "download", "listing"]


# --- 6. Files with odd dates, and files deleted while packing ---------------------------


def _photos(folder: Path, count: int = 3) -> Path:
    folder.mkdir(parents=True)
    for index in range(count):
        path = folder / f"p{index}.jpg"
        path.write_bytes(b"x" * (index + 1))
        os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))
    return folder


ODD_DATES = {
    "1960": -315_619_200 * 10**9,
    "1601": -11_644_473_600 * 10**9 + 100,
    "3079": 35_000_000_000 * 10**9,
    "11476": 300_000_000_000 * 10**9,
}


@pytest.mark.parametrize("year", ODD_DATES)
def test_a_file_with_an_odd_date_is_archived(tmp_path, year) -> None:
    root = _photos(tmp_path / "share")
    os.utime(root / "p1.jpg", ns=(ODD_DATES[year], ODD_DATES[year]))
    plan = analyze_upload_tree(root, min_same_type=1)

    package = archive_upload.prepare_upload_package(plan, build_archives=True)
    try:
        inventory = next(package.payload_dir.rglob("*.inventory.txt"))
        lines = inventory.read_text(encoding="utf-8").splitlines()
        # Synchronise expects what the upload wrote.
        part = archive_expectations(plan)[0].parts[0]
        assert part.inventory_size == inventory.stat().st_size
        assert part.modified == pytest.approx(inventory.stat().st_mtime, abs=1)
    finally:
        package.cleanup()
    odd = next(line for line in lines if line.startswith("p1.jpg"))
    assert odd.split("\t")[2] == {"1960": "1960-01-01T00:00:00+00:00", "1601": "1601-01-01T00:00:00+00:00",
                                  "3079": "3079-02-08T14:13:20+00:00", "11476": "unknown"}[year]


def test_a_folder_of_only_old_files_keeps_a_date_windows_can_store(tmp_path) -> None:
    root = _photos(tmp_path / "share")
    for path in root.iterdir():
        os.utime(path, ns=(ODD_DATES["1601"], ODD_DATES["1601"]))
    plan = analyze_upload_tree(root, min_same_type=1)

    package = archive_upload.prepare_upload_package(plan, build_archives=True)
    try:
        written = next(package.payload_dir.rglob("*.tar")).stat().st_mtime
    finally:
        package.cleanup()

    assert written == archive_expectations(plan)[0].parts[0].modified == 0


def test_normal_dates_are_written_as_before(tmp_path) -> None:
    """Any other text would make every archive already on QRIScloud look changed."""
    for ns in (0, 1, 999_999_999, 1_700_000_000_123_456_700, 1_798_403_067_734_119_050, 1_234_567_890_000_000_500):
        assert receipts.utc_from_ns(ns) == datetime.fromtimestamp(ns / 1_000_000_000, timezone.utc)


def test_receipt_keeps_the_checksum_of_a_file_with_an_odd_date(tmp_path) -> None:
    root = _photos(tmp_path / "share", 2)
    os.utime(root / "p0.jpg", ns=(ODD_DATES["1960"], ODD_DATES["1960"]))
    os.utime(root / "p1.jpg", ns=(ODD_DATES["11476"], ODD_DATES["11476"]))

    files = receipts.hash_transferred_files({"p0.jpg": "a" * 32, "p1.jpg": "b" * 32}, root, "/data/Q1")

    assert [file.md5 for file in files] == ["a" * 32, "b" * 32]
    assert files[0].modified_utc == "1960-01-01T00:00:00+00:00" and files[1].modified_utc is None


def _batch_worker(monkeypatch, tmp_path, plan, codes: list[int]):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    worker = mw.PackagedUploadWorker(PROFILE, plan, "/data/Q1", dry_run=False)
    monkeypatch.setattr(worker, "_available_profile", lambda *_a, **_k: PROFILE)
    sent: list[list[str]] = []

    def run(command, *_args, **_kwargs) -> int:
        payload = next(Path(tmp_path).glob(".share.qris-upload-*")) / "payload"
        sent.append(sorted(path.name for path in payload.rglob("*.tar")))
        return codes.pop(0) if codes else 0

    monkeypatch.setattr(worker.runner, "run", run)
    output: list[str] = []
    worker.output.connect(output.append)
    return worker, sent, output


def _sites(tmp_path, count: int = 3) -> Path:
    for index in range(count):
        _photos(tmp_path / "share" / f"site{index}")
    return tmp_path / "share"


def test_a_file_deleted_while_packing_skips_only_its_folder(monkeypatch, tmp_path) -> None:
    root = _sites(tmp_path)
    plan = analyze_upload_tree(root, min_same_type=1)
    worker, sent, output = _batch_worker(monkeypatch, tmp_path, plan, [])
    write_tar = archive_upload._write_tar

    def write_after_delete(destination, source_folder, *args, **kwargs) -> None:
        if source_folder.name == "site1":
            (source_folder / "p2.jpg").unlink(missing_ok=True)
        write_tar(destination, source_folder, *args, **kwargs)

    monkeypatch.setattr(archive_upload, "_write_tar", write_after_delete)

    code = worker._upload_archives_in_batches(plan, "/data/Q1", tmp_path / "log.txt")

    assert code == mw.PackagedUploadWorker.PARTIAL_TRANSFER_CODE
    assert sorted(name for batch in sent for name in batch) == ["site0_jpg.tar", "site2_jpg.tar"]
    assert "site1" in "".join(output)
    assert not list(tmp_path.glob(".share.qris-upload-*"))


def test_a_new_archive_held_open_for_a_moment_is_waited_for(monkeypatch, tmp_path) -> None:
    plan = analyze_upload_tree(_photos(tmp_path / "share"), min_same_type=1)
    busy = {"replace": 2, "utime": 2}
    for name in busy:
        real = getattr(os, name)

        def once_free(*args, _name=name, _real=real, **kwargs):
            if ".qris-upload-" in str(args[0]) and busy[_name]:
                busy[_name] -= 1
                raise PermissionError(13, "The file is in use")
            return _real(*args, **kwargs)

        monkeypatch.setattr(archive_upload.os, name, once_free)

    package = archive_upload.prepare_upload_package(plan, build_archives=True)
    package.cleanup()

    assert package.archive_count == 1 and busy == {"replace": 0, "utime": 0}


# --- 9. A batch that ends with some files refused ----------------------------------------


def _one_folder_batches(monkeypatch) -> None:
    def split(plan, *args, **kwargs):
        batches = plan_archive_batches(plan, *args, **kwargs)
        return replace(batches, batches=[part for batch in batches.batches
                                         for part in archive_upload.split_batch_by_folder(batch)])

    monkeypatch.setattr(mw, "plan_archive_batches", split)


@pytest.mark.parametrize("refused", [23, 24])
def test_a_partly_refused_batch_does_not_stop_the_later_ones(monkeypatch, tmp_path, refused) -> None:
    plan = analyze_upload_tree(_sites(tmp_path), min_same_type=1)
    _one_folder_batches(monkeypatch)
    worker, sent, output = _batch_worker(monkeypatch, tmp_path, plan, [refused, 0, 0])

    code = worker._upload_archives_in_batches(plan, "/data/Q1", tmp_path / "log.txt")

    assert sent == [["site0_jpg.tar"], ["site1_jpg.tar"], ["site2_jpg.tar"]]
    assert code == mw.PackagedUploadWorker.PARTIAL_TRANSFER_CODE
    text = "".join(output)
    assert "site0" in text and "Run Synchronise later" in text and "All archives were uploaded" not in text
    assert not list(tmp_path.glob(".share.qris-upload-*"))


def test_a_lost_connection_still_stops_the_later_batches(monkeypatch, tmp_path) -> None:
    plan = analyze_upload_tree(_sites(tmp_path), min_same_type=1)
    _one_folder_batches(monkeypatch)
    worker, sent, _output = _batch_worker(monkeypatch, tmp_path, plan, [])
    monkeypatch.setattr(worker, "_run_transfer_with_retries", lambda *_a, **_k: 255)

    assert worker._upload_archives_in_batches(plan, "/data/Q1", tmp_path / "log.txt") == 255
    assert sent == []


# --- 7. The known_hosts path ---------------------------------------------------------------


def _hosts_file_ssh_uses(command: list[str]) -> str:
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    line = next((line for line in result.stdout.splitlines() if line.startswith("userknownhostsfile ")), "")
    assert line, result.stderr
    return line.partition(" ")[2]


@pytest.mark.skipif(not MSYS_SSH.exists(), reason="needs MSYS2 ssh")
@pytest.mark.parametrize("folder", ["Jane Smith", "plain", "Ann #2"])
def test_ssh_reads_one_known_hosts_file_whatever_the_profile_folder(monkeypatch, tmp_path, folder) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / folder))
    options = ssh_host_key_options(MSYS_SSH)
    # ssh -G shows one path with a space and two paths the same way, so the quotes are checked too.
    value = options[-1].partition("=")[2]
    assert value.startswith('"') == (" " in folder)

    shown = _hosts_file_ssh_uses([str(MSYS_SSH), "-G", "-F", "none", *options, "example.invalid"])

    assert shown.endswith(f"/{folder}/QRISRsyncManager/known_hosts")


@pytest.mark.skipif(not (MSYS_SSH.exists() and MSYS_RSYNC.exists()), reason="needs MSYS2 rsync and ssh")
def test_rsync_hands_ssh_the_whole_known_hosts_path(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "Jane Smith"))
    transport = build_ssh_transport(replace(PROFILE, rsync_path=str(MSYS_RSYNC)), str(MSYS_SSH))
    # A stand-in for ssh that only prints its arguments; nothing connects.
    dump = tmp_path / "dump.sh"
    dump.write_bytes(b'#!/bin/sh\nfor a in "$@"; do printf "<%s>\\n" "$a" >&2; done\nexit 1\n')
    program = transport.split(" ", 1)[0]
    fake = f"/usr/bin/sh '{windows_path_to_msys(dump)}'"

    result = subprocess.run(
        [str(MSYS_RSYNC), "-e", transport.replace(program, fake, 1), "example.invalid:/x", windows_path_to_msys(tmp_path / "out")],
        capture_output=True, text=True, encoding="utf-8",
    )

    options = [line[1:-1] for line in result.stderr.splitlines() if line.startswith("<UserKnownHostsFile")]
    assert len(options) == 1, result.stderr
    assert options[0].startswith('UserKnownHostsFile="/') and options[0].endswith('/Jane Smith/QRISRsyncManager/known_hosts"')


# --- 8. Closing the Recall jobs window while it works -----------------------------------------

STARTS_A_WINDOW = (
    "import subprocess,sys,time;"
    "subprocess.Popen([sys.executable,'-c','import time;time.sleep(20)']);"
    "print('started',flush=True);time.sleep(20)"
)


@pytest.fixture
def jobs_dialog(monkeypatch, tmp_path):
    _app()
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    file_list = tmp_path / "files.txt"
    file_list.write_text("/QRISdata/Q0101/a\n", encoding="utf-8")
    job = BunyaJob("1", "x", "u", "f", "s", str(file_list), 1)
    # Like ssh with its password window: a child keeps the output pipe open.
    waiting = [sys.executable, "-c", STARTS_A_WINDOW]
    monkeypatch.setattr(recall_jobs, "load_jobs", lambda: [job])
    monkeypatch.setattr(recall_jobs, "build_listed_files_status_command",
                        lambda *_a, **_k: [sys.executable, "-c", "import time;time.sleep(20)"])
    monkeypatch.setattr(recall_jobs, "build_job_status_command", lambda *_a, **_k: waiting)
    monkeypatch.setattr(recall_jobs, "build_interactive_askpass_environment", lambda *_a: dict(os.environ))
    monkeypatch.setattr(BunyaSettings, "load", classmethod(lambda cls, username="": cls("a", username, "", "f")))
    dialog = recall_jobs.RecallJobsDialog(lambda: PROFILE, lambda _profile: "", "ssh.exe")
    dialog.show()
    yield dialog
    assert _wait(lambda: dialog.thread is None, 30)


@pytest.mark.parametrize("action", ["check_progress", "show_bunya_log"])
@pytest.mark.parametrize("how", ["escape", "close"])
def test_recall_jobs_window_closes_only_when_its_work_has_stopped(jobs_dialog, action, how) -> None:
    dialog = jobs_dialog
    ended: list[bool] = []
    dialog.finished.connect(lambda _code: ended.append(dialog.thread is None))
    getattr(dialog, action)()
    QTest.qWait(700)
    assert dialog.thread is not None

    started = time.monotonic()
    if how == "escape":
        QTest.keyClick(dialog, Qt.Key_Escape)
    else:
        dialog.close()

    assert _wait(lambda: bool(ended), 10)
    assert ended == [True] and not dialog.isVisible()
    assert time.monotonic() - started < 8


def test_stop_ends_a_bunya_submission_whose_login_window_is_open(monkeypatch, tmp_path) -> None:
    _app()
    script, file_list = tmp_path / "a.slurm", tmp_path / "a.txt"
    script.write_bytes(b"x")
    file_list.write_bytes(b"y")
    monkeypatch.setattr(tape_status, "build_bunya_submit_command", lambda *_a, **_k: [sys.executable, "-c", STARTS_A_WINDOW])
    monkeypatch.setattr(tape_status, "build_interactive_askpass_environment", lambda *_a: dict(os.environ))
    worker = tape_status.BunyaSubmitWorker(BunyaSettings("a", "u", "", "f"), script, file_list, "ssh.exe")
    codes: list[int] = []
    worker.finished.connect(codes.append)
    threading.Timer(0.7, worker.cancel).start()
    started = time.monotonic()

    worker.run()

    assert codes == [130] and time.monotonic() - started < 8


def test_login_without_an_answer_ends_on_time() -> None:
    started = time.monotonic()

    code, output = login_process.run_login([sys.executable, "-c", STARTS_A_WINDOW], dict(os.environ), timeout=1)

    assert code == login_process.TIMED_OUT and b"started" in output
    assert time.monotonic() - started < 8


# --- 10. The Synchronise window with many rows ------------------------------------------------


def _many_rows(count: int):
    local = {f"Site/IMG_{i:06d}.JPG": FileRecord(f"Site/IMG_{i:06d}.JPG", (i * 7919) % 100_003, 1000.0 + i)
             for i in range(count)}
    return build_sync_plan(local, {})


def _names(dialog) -> list[str]:
    return [dialog.plan.items[dialog.proxy.mapToSource(dialog.proxy.index(row, 0)).row()].path
            for row in range(dialog.proxy.rowCount())]


def test_synchronise_stays_quick_with_many_rows(monkeypatch) -> None:
    _app()
    plan = _many_rows(20_000)
    started = time.monotonic()

    dialog = SynchronizeDialog(plan, "C:/x", "/data/Q1")
    dialog.table.sortByColumn(COL_LOCAL_SIZE, Qt.DescendingOrder)
    dialog.proxy.set_text("IMG_0000")
    dialog.proxy.set_text("")

    assert time.monotonic() - started < 4  # 15 s to open alone before.
    sizes = [dialog.plan.items[dialog.proxy.mapToSource(dialog.proxy.index(row, 0)).row()].local.size
             for row in range(dialog.proxy.rowCount())]
    assert len(sizes) == 20_000 and sizes == sorted(sizes, reverse=True)


def test_synchronise_list_keeps_to_the_rules_of_a_qt_model() -> None:
    _app()
    dialog = SynchronizeDialog(_many_rows(30), "C:/x", "/data/Q1")
    tester = QAbstractItemModelTester(dialog.proxy, QAbstractItemModelTester.FailureReportingMode.Fatal)
    for column in range(dialog.proxy.columnCount()):
        for order in (Qt.AscendingOrder, Qt.DescendingOrder):
            dialog.table.sortByColumn(column, order)
    dialog.proxy.set_text("nothing has this name")
    assert dialog.proxy.rowCount() == 0
    assert dialog.proxy.headerData(COL_NAME, Qt.Horizontal) == "Name"
    dialog.proxy.set_text("")
    dialog.model.reset_to_mode(MODE_DOWNLOAD)
    assert dialog.proxy.rowCount() == 30
    del tester


def test_selected_rows_follow_sorting_and_leave_with_the_filter() -> None:
    _app()
    dialog = SynchronizeDialog(_many_rows(20), "C:/x", "/data/Q1")
    names = _names(dialog)
    assert names == sorted(names)
    for row in (2, 5):
        dialog.table.selectionModel().select(
            dialog.proxy.index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows
        )

    dialog.table.sortByColumn(COL_LOCAL_SIZE, Qt.DescendingOrder)
    selected = [dialog.plan.items[row].path for row in dialog._selected_source_rows()]
    assert selected == [names[2], names[5]]

    dialog.proxy.set_text(names[5])
    assert [dialog.plan.items[row].path for row in dialog._selected_source_rows()] == [names[5]]
    dialog._bulk(checked=False)
    assert [item.path for item in dialog.plan.items if not item.checked] == [names[5]]


def test_editing_a_row_neither_moves_nor_hides_it() -> None:
    _app()
    dialog = SynchronizeDialog(_many_rows(6), "C:/x", "/data/Q1")
    dialog.table.sortByColumn(COL_ACTION, Qt.AscendingOrder)
    dialog.proxy.set_show(SHOW_TICKED)
    before = _names(dialog)
    index = dialog.proxy.index(3, 0)

    assert dialog.proxy.setData(index, Qt.Unchecked, Qt.CheckStateRole)

    assert _names(dialog) == before
    assert Qt.CheckState(dialog.proxy.data(index, Qt.CheckStateRole)) == Qt.Unchecked
