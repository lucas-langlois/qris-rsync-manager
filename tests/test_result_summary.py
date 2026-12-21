from __future__ import annotations

import time

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QApplication

from app.core.result_summary import NextStep, Outcome, summarize_result
from app.gui.main_window import MainWindow


def test_a_finished_transfer_counts_the_files_of_every_receipt_phase() -> None:
    log = (
        "Receipt checksums: 500 of 1,200 files\n"
        "Receipt checksums: 1,200 of 1,200 files\n"
        "Receipt checksums: 3 of 3 files\n"
    )
    result = summarize_result("Upload", 0, log)
    assert result.outcome is Outcome.DONE
    assert result.headline == "Upload finished. 1,203 file(s) copied."
    assert result.next_step is NextStep.NONE


def test_batched_runs_give_no_count_because_early_batches_scroll_out_of_the_log() -> None:
    log = "Receipt checksums: 3 of 3 files\n"
    assert summarize_result("Packaged upload", 0, log).headline == "Packaged upload finished."
    assert summarize_result("Synchronise: download", 0, log).headline == "Synchronise: download finished."


def test_a_failed_comparison_does_not_talk_about_copied_files() -> None:
    for code in (130, 12, 23):
        advice = summarize_result("Preview download", code, "").advice
        assert "copied" not in advice and "Nothing was changed" in advice, code


def test_an_old_refused_key_early_in_the_log_does_not_decide_the_message() -> None:
    log = "Permission denied (publickey).\n" + "x" * 5000
    assert summarize_result("Upload", 12, log).next_step is NextStep.RUN_AGAIN


def test_nothing_to_copy_and_dry_runs_say_so() -> None:
    assert summarize_result("Upload", 0, "No files were transferred, so no receipt was written.\n").headline == (
        "Upload finished. Nothing needed copying."
    )
    dry = summarize_result("Preview upload", 0, "")
    assert dry.headline == "Preview upload finished. Nothing was changed."
    assert "would be copied" in dry.advice


def test_a_rejected_key_points_to_setup_whatever_the_code() -> None:
    result = summarize_result("Download", 255, "user@ssh1: Permission denied (publickey).\n")
    assert result.outcome is Outcome.FAILED
    assert result.next_step is NextStep.SETUP
    assert "QSAC" in result.advice


def test_a_dropped_connection_offers_to_run_again() -> None:
    result = summarize_result("Upload", 12, "")
    assert result.outcome is Outcome.FAILED
    assert result.next_step is NextStep.RUN_AGAIN
    assert "tape" not in result.advice


def test_a_download_timeout_mentions_tape() -> None:
    assert "recall them first" in summarize_result("Download", 30, "").advice


def test_packaged_and_synchronise_runs_are_finished_with_synchronise() -> None:
    for label in ("Packaged upload", "Synchronise: download"):
        for code in (130, 23, 12, 124):
            assert summarize_result(label, code, "").next_step is NextStep.SYNCHRONISE, (label, code)


def test_partial_and_vanished_files_are_warnings() -> None:
    partial = summarize_result("Upload", 23, "")
    assert partial.outcome is Outcome.WARNING
    assert partial.next_step is NextStep.RUN_AGAIN
    vanished = summarize_result("Upload", 24, "")
    assert vanished.outcome is Outcome.WARNING
    assert vanished.next_step is NextStep.NONE


def test_other_codes_send_the_user_to_the_log() -> None:
    result = summarize_result("Upload", 5, "")
    assert result.headline == "Upload stopped with an error (code 5)."
    assert result.next_step is NextStep.OPEN_LOG


def test_stopped_and_full_destination() -> None:
    assert summarize_result("Download", 130, "").headline == "Download was stopped."
    full = summarize_result("Download", 11, "rsync: write failed: No space left on device (28)\n")
    assert "full" in full.headline
    assert full.next_step is NextStep.RUN_AGAIN


# Result row in the main window ---------------------------------------------


class _QuickWorker(QObject):
    output = Signal(str)
    finished = Signal(int)

    def __init__(self, code: int, text: str = "") -> None:
        super().__init__()
        self.code = code
        self.text = text

    @Slot()
    def run(self) -> None:
        if self.text:
            self.output.emit(self.text)
        self.finished.emit(self.code)

    @Slot()
    def cancel(self) -> None:
        pass


def _window(monkeypatch, tmp_path) -> MainWindow:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    QApplication.instance() or QApplication([])
    window = MainWindow()
    monkeypatch.setattr("app.gui.main_window.set_keep_awake", lambda on: True)
    return window


def _wait_until_idle(window: MainWindow) -> None:
    deadline = time.monotonic() + 20  # Generous: a loaded machine runs the worker thread late.
    while window.current_thread is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    QApplication.processEvents()


def test_run_again_repeats_the_same_operation(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    runs: list[int] = []

    def start(code: int) -> None:
        runs.append(code)
        window._start_worker(_QuickWorker(code), "Upload", show_result=True, run_again=lambda: start(0))

    start(12)
    _wait_until_idle(window)
    assert not window.result_banner.isHidden()
    assert window.result_button.text() == "Run again"
    assert "connection to QRIScloud dropped" in window.result_label.text()

    window.result_button.click()
    assert window.result_banner.isHidden()  # A new run clears the old result.
    _wait_until_idle(window)

    assert runs == [12, 0]
    assert window.result_label.text().startswith("Upload finished.")
    assert window.result_button.isHidden()
    window.close()


def test_the_end_of_a_chain_is_reported_once(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)

    def start_download(_worker: object, code: int) -> None:
        window._start_worker(
            _QuickWorker(0, "Receipt checksums: 4 of 4 files\n"), "Synchronise: download", clear_log=False, show_result=True
        )

    window._start_worker(_QuickWorker(0), "Synchronise: upload", after_finish=start_download, show_result=True)
    _wait_until_idle(window)

    assert window.result_label.text() == "Synchronise: download finished."
    window.close()


def test_operations_without_a_result_leave_the_row_hidden(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window._start_worker(_QuickWorker(1), "Rename")
    _wait_until_idle(window)
    assert window.result_banner.isHidden()
    window.close()


def test_without_run_again_the_button_is_hidden_and_a_profile_change_clears_the_row(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window._start_worker(_QuickWorker(12), "Collection copy", show_result=True)
    _wait_until_idle(window)
    assert not window.result_banner.isHidden()
    assert window.result_button.isHidden()

    window._profile_changed()
    assert window.result_banner.isHidden()
    window.close()


def test_a_rejected_key_opens_setup(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    opened: list[bool] = []
    monkeypatch.setattr(window, "_open_setup_guide", lambda: opened.append(True))
    window._start_worker(_QuickWorker(255, "Permission denied (publickey).\n"), "Download", show_result=True)
    _wait_until_idle(window)

    assert window.result_button.text() == "First-time setup…"
    window.result_button.click()
    assert opened == [True]
    window.close()


def test_dry_run_leftovers() -> None:
    assert summarize_result("Preview packaged upload", 12, "").next_step is NextStep.RUN_AGAIN
    assert summarize_result("Preview upload", 24, "").advice.endswith("checked.")
    assert "tape" not in summarize_result("Preview download", 30, "").advice


# Activity panel --------------------------------------------------------------


def test_the_bar_shows_the_whole_job_and_receipt_checks_do_not_move_it(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window.current_label = "Packaged upload"
    window._reset_transfer_progress("Packaged upload")
    window._job_size(400.0)
    window._job_stage("Uploading files that are not archived", 100.0)
    window._update_transfer_progress("  1,000  100%   1.00MB/s    0:00:00 (xfr#1, to-chk=0/1)\r")
    assert window.transfer_progress.value() == 25
    window._job_stage("Building archive batch 1 of 1", 150.0)
    window._update_transfer_progress("Creating a_jpg.tar: approximately 50% written\n")
    assert window.transfer_progress.value() == 43  # (100 + 75) / 400
    assert window.transfer_status_label.text() == "Building a_jpg.tar: 50%"
    window._update_transfer_progress("Receipt checksums: 1 of 10 files\n")
    assert window.transfer_progress.value() == 43
    window._job_stage("Uploading archive batch 1 of 1", 150.0)
    assert window.transfer_status_label.text() == "Packaged upload: Uploading archive batch 1 of 1"
    window._update_transfer_progress("  5,000  50%   2.00MB/s    0:00:05 (xfr#1, to-chk=1/2)\r")
    assert window.transfer_progress.value() == 81  # (250 + 75) / 400
    assert "sent at 2.00MB/s" in window.transfer_detail_label.text()
    window.close()


def test_details_are_hidden_by_default_and_the_choice_is_remembered(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    assert window.log_output.isHidden()
    window.details_button.click()
    assert not window.log_output.isHidden()
    window.close()

    window = _window(monkeypatch, tmp_path)
    assert not window.log_output.isHidden()
    window.close()


def test_an_unexplained_failure_opens_the_details_without_changing_the_preference(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window._start_worker(_QuickWorker(1), "Rename")
    _wait_until_idle(window)
    assert not window.log_output.isHidden()
    window.close()

    window = _window(monkeypatch, tmp_path)
    assert window.log_output.isHidden()
    window.close()


def test_a_comparison_shows_its_findings(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window._start_worker(_QuickWorker(0), "Preview upload", show_result=True)
    _wait_until_idle(window)
    assert not window.log_output.isHidden()
    window.close()


def test_a_successful_operation_keeps_the_details_closed(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window._start_worker(_QuickWorker(0), "SSH test", show_result=True)
    _wait_until_idle(window)
    assert window.log_output.isHidden()
    assert window.result_label.text() == "SSH test passed: QRIScloud accepted your key."
    window.close()


def test_profile_problems_at_start_open_the_details(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    folder = tmp_path / "QRISRsyncManager"
    folder.mkdir()
    (folder / "profiles.json").write_text("{ damaged", encoding="utf-8")
    QApplication.instance() or QApplication([])
    window = MainWindow()
    assert not window.log_output.isHidden()
    assert "Profile settings:" in window.log_output.toPlainText()
    window.close()


def test_a_taken_name_says_that_nothing_was_changed() -> None:
    summary = summarize_result("Copy on QRIScloud", 73, "")
    assert "already has an item with this name" in summary.headline
    assert "Nothing was changed" in summary.advice
    assert summary.next_step is NextStep.NONE
