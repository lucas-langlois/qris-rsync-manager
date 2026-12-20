from __future__ import annotations

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app.core.medici import TapeFile, TapeStatus
from app.gui.main_window import FallbackCommandWorker, MainWindow
from app.gui.tape_status import TapeStatusDialog, TapeStatusWorker


def _window(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    QApplication.instance() or QApplication([])
    window = MainWindow()
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    started: list[tuple[object, str, dict]] = []
    monkeypatch.setattr(window, "_start_worker", lambda worker, label, **kwargs: started.append((worker, label, kwargs)))
    monkeypatch.setattr(window, "_get_session_passphrase", lambda _profile: "")
    return window, started


def _download(window, tmp_path) -> None:
    window._start_resolved_rsync(
        window.current_profile(), False, "download", "folder", [], [], None, None,
        str(tmp_path), "/data/Q0101/survey", None, None,
    )


def _finish_check(started, status: TapeStatus | None, code: int = 0) -> None:
    worker, label, kwargs = started[-1]
    assert isinstance(worker, TapeStatusWorker) and label == "Check tape before download"
    worker.result = status
    kwargs["after_finish"](worker, code)


def _status(*files: TapeFile) -> TapeStatus:
    status = TapeStatus()
    for item in files:
        status.add(item)
    return status


ON_DISK = TapeFile("/data/Q0101/survey/a.jpg", 9_000_000, 17_600)
ON_TAPE = TapeFile("/data/Q0101/survey/b.jpg", 9_000_000, 1)


def test_a_download_checks_the_tape_first_and_starts_when_all_is_on_disk(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    _download(window, tmp_path)
    assert started[0][0].remote_paths == ["/data/Q0101/survey"]

    _finish_check(started, _status(ON_DISK))

    worker, label, kwargs = started[-1]
    assert isinstance(worker, FallbackCommandWorker) and label == "Download"
    assert kwargs["clear_log"] is False  # The check's lines stay in the log.
    kwargs["run_again"]()
    assert isinstance(started[-1][0], TapeStatusWorker)  # Run again checks again.
    window.close()


def test_files_on_tape_can_be_recalled_before_the_download(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    monkeypatch.setattr(TapeStatusDialog, "exec", lambda self: QDialog.Accepted)
    recalled: list[list[str]] = []
    after_recall = []
    monkeypatch.setattr(
        window,
        "_recall_files",
        lambda _profile, files, after_finish=None: (recalled.append(files), after_recall.append(after_finish)),
    )
    _download(window, tmp_path)
    _finish_check(started, _status(ON_DISK, ON_TAPE))

    assert recalled == [[ON_TAPE.path]]
    count = len(started)
    after_recall[0](None, 1)  # A failed recall does not start the download.
    assert len(started) == count
    after_recall[0](None, 0)
    assert started[-1][1] == "Download"
    window.close()


def test_download_anyway_and_cancel(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    outcome = [TapeStatusDialog.DOWNLOAD_ANYWAY]
    monkeypatch.setattr(TapeStatusDialog, "exec", lambda self: outcome[0])
    _download(window, tmp_path)
    _finish_check(started, _status(ON_TAPE))
    assert started[-1][1] == "Download"

    outcome[0] = QDialog.Rejected
    _download(window, tmp_path)
    _finish_check(started, _status(ON_TAPE))
    assert started[-1][1] == "Check tape before download"
    window.close()


def test_a_check_that_fails_does_not_block_the_download_but_stop_does(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    _download(window, tmp_path)
    _finish_check(started, None, code=255)
    assert started[-1][1] == "Download"

    _download(window, tmp_path)
    _finish_check(started, None, code=130)
    assert started[-1][1] == "Check tape before download"
    window.close()


def test_dry_runs_skip_the_check(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    window._start_resolved_rsync(
        window.current_profile(), True, "download", "folder", [], [], None, None,
        str(tmp_path), "/data/Q0101/survey", None, None,
    )
    assert started[-1][1] == "Compare download"
    window.close()


def test_a_refused_key_during_the_check_does_not_try_the_download(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    _download(window, tmp_path)
    window.log_output.append("u@ssh1.qriscloud.org.au: Permission denied (publickey).")
    _finish_check(started, None, code=255)

    assert started[-1][1] == "Check tape before download"
    assert window.result_button.text() == "First-time setup…"
    window.close()


def test_a_recall_lists_its_folders_again_so_the_tape_colour_goes(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    window._recall_files(window.current_profile(), ["/data/Q0101/a/x.jpg", "/data/Q0101/a/y.jpg", "/data/Q0101/b/z.jpg"])

    _worker, label, kwargs = started[-1]
    assert label == "Recall tape" and kwargs["refresh_remote"] is True
    assert [(path, sub) for _profile, path, sub in kwargs["remote_cache_invalidations"]] == [
        ("/data/Q0101/a", False),
        ("/data/Q0101/b", False),
    ]
    window.close()
