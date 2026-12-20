from __future__ import annotations

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app.core.medici import TapeFile, TapeStatus
from app.gui import main_window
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
    assert started[-1][1] == "Preview download"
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


# Synchronise -------------------------------------------------------------------


def test_the_synchronise_manifest_knows_which_files_are_on_tape() -> None:
    from app.core.sync_compare import parse_remote_manifest_line

    on_tape = parse_remote_manifest_line("a\tb.jpg\t9000000\t1700000000.0000000000\t1\n")
    assert on_tape.relative_path == "a\uf009b.jpg" and on_tape.on_tape  # A tab, as MSYS2 stores it.
    old = parse_remote_manifest_line("c.jpg\t9000000\t1700000000.0000000000\n")
    assert old.blocks is None and not old.on_tape


def test_send_and_get_open_synchronise_with_the_direction_preset(monkeypatch, tmp_path) -> None:
    from app.core.sync_compare import DOWNLOAD, MODE_DOWNLOAD, MODE_UPLOAD, UPLOAD, FileRecord, SyncItem, SyncPlan, SyncStatus
    from app.gui.sync_dialog import SynchronizeDialog

    def plan() -> SyncPlan:
        local = FileRecord("new.txt", 10, 2.0e9)
        remote = FileRecord("old.jpg", 9_000_000, 1.0e9, blocks=1)
        return SyncPlan(
            items=[
                SyncItem("new.txt", SyncStatus.LOCAL_ONLY, local=local),
                SyncItem("old.jpg", SyncStatus.REMOTE_ONLY, remote=remote, direction=DOWNLOAD),
            ]
        )

    QApplication.instance() or QApplication([])
    send = SynchronizeDialog(plan(), "C:/data", "/data/Q0101", mode=MODE_UPLOAD)
    assert [item.path for item in send.plan.chosen(UPLOAD)] == ["new.txt"] and not send.plan.chosen(DOWNLOAD)

    get = SynchronizeDialog(plan(), "C:/data", "/data/Q0101", mode=MODE_DOWNLOAD)
    assert [item.path for item in get.plan.chosen(DOWNLOAD)] == ["old.jpg"] and not get.plan.chosen(UPLOAD)
    assert "on tape" in get.tape_label.text() and not get.tape_banner.isHidden()
    assert "on tape" in get.confirmation_text()
    get.skip_tape_button.click()
    assert not get.plan.chosen(DOWNLOAD) and get.tape_banner.isHidden()


def test_the_three_synchronise_buttons_pass_their_direction(monkeypatch, tmp_path) -> None:
    from app.core.sync_compare import MODE_BOTH, MODE_DOWNLOAD, MODE_UPLOAD

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    QApplication.instance() or QApplication([])
    window = MainWindow()
    modes: list[str] = []
    monkeypatch.setattr(window, "_build_sync_selection", lambda mode=None: modes.append(mode))
    window.send_sync_button.click()
    window.get_sync_button.click()
    window.build_selection_button.click()
    assert modes == [MODE_UPLOAD, MODE_DOWNLOAD, MODE_BOTH]
    window.close()


def test_tooltips_follow_the_mode_and_the_result_row_sends_after_an_upload(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    QApplication.instance() or QApplication([])
    window = MainWindow()
    monkeypatch.setattr(window.collection_pane, "refresh", lambda *args, **kwargs: None)
    window.local_folder_edit.setText(str(tmp_path))
    assert str(tmp_path) in window.upload_button.toolTip()
    window.mode_combo.setCurrentIndex(window.mode_combo.findData("collections"))
    window.collection_pane.path_edit.setText("/data/Q0202/source")
    window._update_transfer_scope_ui()
    assert str(tmp_path) not in window.upload_button.toolTip()
    assert "/data/Q0202/source" in window.upload_button.toolTip()
    window.mode_combo.setCurrentIndex(window.mode_combo.findData("local"))

    monkeypatch.setattr(main_window, "set_keep_awake", lambda on: True)
    clicked: list[str] = []
    monkeypatch.setattr(window, "_build_sync_selection", lambda mode=None: clicked.append(mode))
    window._operation_chain_finished("Packaged upload", 23, show_result=True)
    window.result_button.click()
    window._operation_chain_finished("Synchronise: download", 12, show_result=True)
    window.result_button.click()
    from app.core.sync_compare import MODE_BOTH, MODE_UPLOAD

    assert clicked == [MODE_UPLOAD, MODE_BOTH]
    window.close()


def test_recall_from_synchronise_uses_the_real_qriscloud_names(monkeypatch, tmp_path) -> None:
    from app.core.sync_compare import DOWNLOAD, FileRecord, SyncItem, SyncStatus

    window, _started = _window(monkeypatch, tmp_path)
    seen = {}

    def fake_exec(dialog):
        seen["paths"] = [item.path for item in dialog.status.needs_recall]
        return QDialog.Accepted

    monkeypatch.setattr(TapeStatusDialog, "exec", fake_exec)
    recalled = []
    monkeypatch.setattr(window, "_recall_files", lambda _profile, paths, **_k: recalled.append(paths))
    # MSYS2 shows the Mac "Icon\r" file as "Icon\uf00d" on Windows.
    remote = FileRecord("photos/Icon\uf00d", 9_000_000, 1.0e9, blocks=1)
    items = [SyncItem("photos/Icon\uf00d", SyncStatus.REMOTE_ONLY, remote=remote, direction=DOWNLOAD, checked=True)]

    window._recall_sync_downloads(items, "/data/Q0101/survey/")

    assert seen["paths"] == ["/data/Q0101/survey/photos/Icon\r"]
    assert recalled == [["/data/Q0101/survey/photos/Icon\r"]]
    window.close()
