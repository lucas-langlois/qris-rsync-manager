"""Upload folder must not silently replace an archive that differs."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QMessageBox

from app.core.archive_upload import analyze_upload_tree, archive_expectations
from app.core.profiles import Profile
from app.core.sync_compare import MODE_UPLOAD, build_archive_manifest_command
from app.gui.archive_guard import ExistingArchivesWorker, replace_warning
from test_gui_lifecycle import _file_action_window

PROFILE = Profile(name="p", username="me", collection_id="Q9560", remote_path="/data/Q9560")


def _plan(tmp_path):
    root = tmp_path / "Trip"
    (root / "raw").mkdir(parents=True)
    for number in range(51):
        (root / "raw" / f"{number}.txt").write_text(str(number), encoding="utf-8")
    return analyze_upload_tree(root)


def _listing(plan, size_change: int = 0, inventory: bool = True) -> str:
    part = archive_expectations(plan)[0].parts[0]
    lines = [f"raw/{part.archive_name}\t9000\t{part.modified}\t18\n"]
    if inventory:
        lines.append(f"raw/{part.inventory_name}\t{part.inventory_size + size_change}\t{part.modified}\t8\n")
    return "".join(lines)


def _run(monkeypatch, plan, *answers):
    worker = ExistingArchivesWorker(PROFILE, plan, "/data/Q9560/Trip", "ssh")
    replies = iter(answers)
    monkeypatch.setattr(worker, "_ssh", lambda _command: next(replies))
    ended: list[int] = []
    worker.finished.connect(ended.append)
    worker.run()
    return worker, ended[0]


def test_only_a_different_archive_stops_the_upload(monkeypatch, tmp_path) -> None:
    plan = _plan(tmp_path)
    for text, expected in (
        ("", []),  # Never uploaded.
        (_listing(plan), []),  # Same archive.
        (_listing(plan, inventory=False), []),  # Cut off: uploading again finishes it.
        (_listing(plan, size_change=40), ["raw"]),
        (_listing(plan, size_change=-40), ["raw"]),
    ):
        worker, code = _run(monkeypatch, plan, (0, text))
        assert (code, worker.would_replace) == (0, expected)


def test_a_failed_check_is_never_read_as_nothing_there(monkeypatch, tmp_path) -> None:
    plan = _plan(tmp_path)
    timeout = (255, "ssh: connect to host: Connection timed out\n")
    for answers in (
        [(1, "find: Permission denied\n")],
        [(0, "surprising text\n")],
        [(255, "Permission denied (publickey).\n")],
        [timeout] * 5,
    ):
        worker, code = _run(monkeypatch, plan, *answers)
        assert worker.would_replace is None and worker.problem and code != 0
    worker, code = _run(monkeypatch, plan, timeout, (0, ""))  # The second host answers.
    assert (code, worker.would_replace) == (0, [])


def test_the_check_only_lists_names() -> None:
    command = build_archive_manifest_command(PROFILE, "/data/Q9560/it's here")[-1]
    assert command.startswith("if [ -d '/data/Q9560/it'\"'\"'s here' ]; then cd ")
    assert "-name '*.tar.inventory.txt' \\) -printf '%P\\t%s\\t%T@\\t%b\\n'; fi" in command
    assert "\n" not in command and "\t" not in command


def test_the_warning_is_plain() -> None:
    text = replace_warning("Trip", [""])
    assert "“Trip” is already packed" in text and "Nothing has been sent" in text
    assert "- raw" in replace_warning("Trip", ["raw", "photos"])


@pytest.mark.parametrize("button", ["Compare first…", "Cancel"])
def test_a_dropped_folder_offers_the_comparison_instead(monkeypatch, tmp_path, button) -> None:
    window, started, errors = _file_action_window(monkeypatch, tmp_path)
    window.mode_combo.setCurrentIndex(window.mode_combo.findData("local"))
    plan = _plan(tmp_path)
    compared: list[tuple] = []
    monkeypatch.setattr(window, "_build_sync_selection", lambda *args: compared.append(args))
    monkeypatch.setattr(QMessageBox, "exec", lambda _box: 0)
    monkeypatch.setattr(
        QMessageBox, "clickedButton", lambda box: next(b for b in box.buttons() if b.text() == button)
    )

    window._transfer_items("local", [plan.root], "right", "/data/Q9560/archive")
    analysis, _label, kwargs = started[0]
    analysis.result = plan
    kwargs["after_finish"](analysis, 0)
    check, _label, kwargs = started[1]
    assert isinstance(check, ExistingArchivesWorker) and check.remote_root == "/data/Q9560/archive/Trip"
    check.would_replace = ["raw"]
    kwargs["after_finish"](check, 0)

    assert len(started) == 2 and not errors
    expected = [(MODE_UPLOAD, str(plan.root), "/data/Q9560/archive/Trip")] if button != "Cancel" else []
    assert compared == expected
    window.close()


def test_upload_continues_when_nothing_would_be_replaced_and_stops_when_unsure(monkeypatch, tmp_path) -> None:
    window, started, errors = _file_action_window(monkeypatch, tmp_path)
    plan = _plan(tmp_path)
    uploads: list[object] = []
    window._check_existing_archives(PROFILE, plan, "/data/Q9560/Trip", uploads.append)
    check, _label, kwargs = started[0]
    check.problem = "No QRIScloud host could be reached."
    kwargs["after_finish"](check, 255)
    assert not uploads and "Nothing was sent" in errors[0][0]
    kwargs["after_finish"](check, 130)
    assert not uploads and len(errors) == 1
    check.would_replace = []
    kwargs["after_finish"](check, 0)
    assert uploads == [plan]
    window.close()


def test_the_check_looks_where_the_upload_writes(monkeypatch, tmp_path) -> None:
    """A typed path can differ in letter case or go through a link; the upload uses the scanned folder's name."""
    window, started, _errors = _file_action_window(monkeypatch, tmp_path)
    plan = _plan(tmp_path)
    window._start_upload_scan(
        window.current_profile(), False, local_path=str(tmp_path / "tRIP"),
        include_source_directory=True, remote_path="/data/Q9560/archive",
    )
    started[0][0].result = plan
    started[0][2]["after_finish"](started[0][0], 0)
    assert started[1][0].remote_root == "/data/Q9560/archive/Trip"
    window.close()


def test_folders_the_upload_leaves_out_do_not_stop_it(monkeypatch, tmp_path) -> None:
    plan = _plan(tmp_path)
    monkeypatch.setattr("app.gui.archive_guard.holds_extracted_files", lambda folder: folder.name == "raw")
    worker, code = _run(monkeypatch, plan, (0, _listing(plan, size_change=40)))
    assert (code, worker.would_replace) == (0, [])


def test_a_folder_that_changed_since_the_scan_is_not_sent(monkeypatch, tmp_path) -> None:
    plan = _plan(tmp_path)
    listing = _listing(plan)
    (plan.root / "raw" / "new.txt").write_text("new", encoding="utf-8")
    worker, code = _run(monkeypatch, plan, (0, listing))
    assert code == 1 and worker.would_replace is None and "Could not compare" in worker.problem


def test_preview_does_not_need_the_check(monkeypatch, tmp_path) -> None:
    window, started, _errors = _file_action_window(monkeypatch, tmp_path)
    plan = _plan(tmp_path)
    resolved: list[tuple] = []
    monkeypatch.setattr(window, "_start_resolved_rsync", lambda *args, **_kwargs: resolved.append(args))
    window._start_upload_scan(window.current_profile(), True, local_path=str(plan.root), include_source_directory=True)
    started[0][0].result = plan
    started[0][2]["after_finish"](started[0][0], 0)
    assert resolved and len(started) == 1
    window.close()


def test_the_comparison_does_not_nudge_towards_replacing(monkeypatch, tmp_path) -> None:
    from app.core.sync_compare import SyncItem, SyncPlan, SyncStatus
    from app.gui.sync_dialog import SynchronizeDialog
    from test_gui_lifecycle import _application

    _application()
    archive = archive_expectations(_plan(tmp_path))[0]
    row = SyncItem(path="raw", status=SyncStatus.ARCHIVE_SHRUNK, archive=archive)
    plan = SyncPlan([row], 1, 0, 0)
    plan.apply_mode(MODE_UPLOAD)
    dialog = SynchronizeDialog(plan, str(tmp_path), "/data/Q9560/Trip", mode=MODE_UPLOAD)

    assert "nothing will be sent" in dialog.summary_label.text()
    assert "stays as it is" in dialog.warning_label.text()
    dialog.close()
