"""Copying inside a pane, and dragging or pasting into the other pane."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QMessageBox

from app.core.local_copy import CopyCancelled, copy_local_paths, plan_local_copies
from app.core.profiles import Profile
from app.core.remote_dirs import RemoteEntry
from app.core.remote_ops import build_remote_copy_into_command
from app.gui.main_window import LocalCopyWorker, names_below_common_folder
from test_gui_lifecycle import _application, _file_action_window, _select_by_name

PROFILE = Profile(name="p", username="me", collection_id="Q9560", remote_path="/data/Q9560")


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "from" / "survey é"
    (source / "raw" / "empty").mkdir(parents=True)
    (source / "raw" / "a.jpg").write_bytes(b"photo")
    (source / "notes.txt").write_text("notes", encoding="utf-8")
    os.utime(source / "raw" / "a.jpg", (1_600_000_000, 1_600_000_000))
    os.utime(source / "raw", (1_500_000_000, 1_500_000_000))
    target = tmp_path / "to"
    target.mkdir()
    return source, target


def test_local_copy_keeps_contents_times_and_empty_folders(tmp_path) -> None:
    source, target = _tree(tmp_path)

    result = copy_local_paths(plan_local_copies([source], target))

    copy = target / source.name
    assert result == (2, 0)
    assert (copy / "raw" / "a.jpg").read_bytes() == b"photo"
    assert (copy / "raw" / "empty").is_dir()
    assert (copy / "raw" / "a.jpg").stat().st_mtime == 1_600_000_000
    assert (copy / "raw").stat().st_mtime == 1_500_000_000
    assert (source / "notes.txt").exists()
    assert not list(target.rglob("*.qris-part"))


def test_local_copy_refuses_to_replace_or_nest(tmp_path) -> None:
    source, target = _tree(tmp_path)
    with pytest.raises(ValueError, match="into itself"):
        plan_local_copies([source], source / "raw")
    with pytest.raises(ValueError, match="already in this folder"):
        plan_local_copies([source], source.parent)
    (target / source.name).mkdir()
    with pytest.raises(ValueError, match="already there"):
        plan_local_copies([source], target)


def test_local_copy_sees_through_another_path_to_the_same_folder(tmp_path) -> None:
    source, _target = _tree(tmp_path)
    alias = tmp_path / "alias"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(source), str(alias))
    else:
        alias.symlink_to(source)

    with pytest.raises(ValueError, match="into itself"):
        plan_local_copies([source], alias / "raw")
    with pytest.raises(ValueError, match="already in this folder"):
        plan_local_copies([source / "notes.txt"], alias)
    # Second guard: even a copy planned that way must not copy its own output.
    said: list[str] = []
    copied, skipped = copy_local_paths([(source, alias / "raw" / source.name)], report=said.append)
    assert (copied, skipped) == (2, 1)
    assert "the copy itself" in "".join(said)
    assert not (source / "raw" / source.name / "raw" / source.name).exists()


def test_local_copy_never_replaces_a_file_that_appears_meanwhile(tmp_path) -> None:
    source, target = _tree(tmp_path)
    copies = plan_local_copies([source / "notes.txt"], target)
    (target / "notes.txt").write_text("someone else's", encoding="utf-8")

    said: list[str] = []
    assert copy_local_paths(copies, report=said.append) == (0, 1)

    assert (target / "notes.txt").read_text(encoding="utf-8") == "someone else's"
    assert "Could not copy" in said[0]
    assert not list(target.rglob("*.qris-part"))


def test_a_stopped_local_copy_leaves_no_half_file_and_can_carry_on(tmp_path) -> None:
    source, target = _tree(tmp_path)
    copies = plan_local_copies([source], target)
    checks = iter([False, False, False, True])
    with pytest.raises(CopyCancelled):
        copy_local_paths(copies, lambda: next(checks, True))
    assert not list(target.rglob("*.qris-part"))

    copied, skipped = copy_local_paths(copies, resume=True)

    assert skipped == 0 and copied >= 1
    names = sorted(path.relative_to(target / source.name).as_posix() for path in (target / source.name).rglob("*"))
    assert names == ["notes.txt", "raw", "raw/a.jpg", "raw/empty"]


def test_remote_copy_never_replaces_moves_or_deletes() -> None:
    command = build_remote_copy_into_command(
        PROFILE, ["/data/Q9560/a b", "/data/Q9560/it's.txt"], "/data/Q9560/new", "/data/Q9560"
    )[-1]

    assert command.startswith("if [ -e '/data/Q9560/new/a b' ] || [ -L '/data/Q9560/new/a b' ] || [ -e ")
    assert "exit 73; fi; rsync " in command
    assert "--ignore-existing" in command and "--partial-dir=.qris-partial" in command
    assert " --partial " not in command
    assert "--delete" not in command and "--remove-source-files" not in command
    assert "--no-o --no-g" in command and "--chmod=Dg+s" in command
    assert command.endswith("/data/Q9560/new/")

    again = build_remote_copy_into_command(PROFILE, ["/data/Q9560/a"], "/data/Q9560/new", "/data/Q9560", resume=True)[-1]
    assert again.startswith("rsync ") and "--ignore-existing" in again


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("/data/Q9560", "/data/Q9560/new"),
        ("/data/Q9560/a", "/data/Q9560/a/b"),
        ("/data/Q9560/a", "/data/Q9560"),
        ("/data/Q9560/a", "/data/Q8940"),
    ],
)
def test_remote_copy_stays_inside_the_collection(source, target) -> None:
    with pytest.raises(ValueError):
        build_remote_copy_into_command(PROFILE, [source], target, "/data/Q9560")


def test_dropped_files_keep_the_subfolders_that_tell_them_apart(tmp_path) -> None:
    assert names_below_common_folder(["/data/Q1/a/x.txt", "/data/Q1/b/x.txt"], local=False) == (
        "/data/Q1",
        ["a/x.txt", "b/x.txt"],
    )
    paths = [str(tmp_path / "s" / "1.txt"), str(tmp_path / "s" / "2.txt")]
    assert names_below_common_folder(paths, local=True) == (str(tmp_path / "s"), ["1.txt", "2.txt"])


def _yes(monkeypatch) -> list[str]:
    asked: list[str] = []

    def answer(_parent, _title, text, *_args):
        asked.append(text)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    return asked


def _local_window(monkeypatch, tmp_path):
    window, started, errors = _file_action_window(monkeypatch, tmp_path)
    window.mode_combo.setCurrentIndex(window.mode_combo.findData("local"))
    window.local_folder_edit.setText(str(tmp_path))
    return window, started, errors


def test_copy_and_paste_inside_a_collection(monkeypatch, tmp_path) -> None:
    window, started, errors = _file_action_window(monkeypatch, tmp_path)
    asked = _yes(monkeypatch)
    _select_by_name(window.remote_table, "a.txt")
    window._copy_items("right")
    _select_by_name(window.remote_table, "archive")

    window._paste_items("right")

    assert not errors
    worker, label, kwargs = started[0]
    command = worker.command_factory(window.current_profile())[-1]
    assert label == "Copy on QRIScloud" and kwargs["refresh_remote"]
    assert command.endswith("-- /data/Q9560/a.txt /data/Q9560/archive/")
    assert "Nothing is replaced" in asked[0] and "quota" in asked[0]
    # Until rsync has started, Run again must check for taken names once more.
    worker.output.emit("Checking hosts\n")
    kwargs["run_again"]()
    assert started[1][0].command_factory(window.current_profile())[-1].startswith("if [ -e ")
    for piece in ("s", "ending incremental fi", "le list\n", "a.txt\n"):  # As it can arrive.
        started[1][0].output.emit(piece)
    started[1][2]["run_again"]()
    assert started[2][0].command_factory(window.current_profile())[-1].startswith("rsync ")
    assert window._can_paste("right")  # A copy can be pasted more than once.
    window.close()


def test_paste_right_after_copying_a_folder_aims_at_the_open_folder(monkeypatch, tmp_path) -> None:
    window, started, errors = _file_action_window(monkeypatch, tmp_path)
    _select_by_name(window.remote_table, "archive")
    window._copy_items("right")

    window._paste_items("right")

    assert not started
    assert "already in that remote folder" in errors[0][0]
    window.close()


def test_saying_no_starts_nothing(monkeypatch, tmp_path) -> None:
    window, started, _errors = _local_window(monkeypatch, tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.No)
    file = tmp_path / "a.csv"
    file.write_text("x", encoding="utf-8")
    entry = RemoteEntry("f", "a.txt", 1, "now", "/data/Q9560/a.txt")
    (tmp_path / "sub").mkdir()

    window._transfer_items("local", [file], "right", "/data/Q9560/archive")
    window._transfer_items("right", [entry], "local", str(tmp_path))
    window._copy_remote_items("right", [entry], "/data/Q9560/archive")
    window._copy_local_items([file], str(tmp_path / "sub"))

    assert not started
    window.close()


def test_copy_and_paste_between_local_folders(monkeypatch, tmp_path) -> None:
    window, started, errors = _local_window(monkeypatch, tmp_path)
    _yes(monkeypatch)
    source, target = _tree(tmp_path)
    monkeypatch.setattr(window, "_selected_local_paths", lambda: [source])
    window._cut_items("local")
    window._copy_items("local")
    assert not window._has_cut_items("local")
    monkeypatch.setattr(window, "_selected_local_paths", lambda: [])
    window.local_folder_edit.setText(str(target))

    window._paste_items("local")

    assert not errors
    worker = started[0][0]
    assert isinstance(worker, LocalCopyWorker)
    ended: list[int] = []
    worker.finished.connect(ended.append)
    worker.run()
    assert ended == [0] and (target / source.name / "notes.txt").exists()
    window.close()


def test_pasting_files_in_the_other_pane_uploads_into_the_selected_folder(monkeypatch, tmp_path) -> None:
    window, started, errors = _local_window(monkeypatch, tmp_path)
    asked = _yes(monkeypatch)
    files = [tmp_path / "1.txt", tmp_path / "2.txt"]
    for file in files:
        file.write_text("x", encoding="utf-8")
    monkeypatch.setattr(window, "_selected_local_paths", lambda: files)
    window._copy_items("local")
    _select_by_name(window.remote_table, "archive")

    window._paste_items("right")

    assert not errors
    assert "2 selected item(s)" in asked[0] and "/data/Q9560/archive" in asked[0]
    worker, label, kwargs = started[0]
    command = worker.command_factory(window.current_profile())
    assert label == "Upload"
    assert command[-1].rstrip("/").endswith(":/data/Q9560/archive")
    assert any(part.startswith("--files-from") for part in command)
    assert kwargs["remote_cache_invalidations"][0][1] == "/data/Q9560/archive"
    window.close()


def test_a_dropped_local_folder_is_scanned_then_asked_about(monkeypatch, tmp_path) -> None:
    window, started, errors = _local_window(monkeypatch, tmp_path)
    source, _target = _tree(tmp_path)

    window.remote_table.transferDropped.emit(window.local_tree, [str(source)], "/data/Q9560/archive")

    assert not errors
    worker, label, kwargs = started[0]
    assert label == "Analyse upload folder"
    asked = _yes(monkeypatch)
    worker.run()
    kwargs["after_finish"](worker, 0)
    assert "/data/Q9560/archive" in asked[0]
    command = started[1][0].command_factory(window.current_profile())
    assert command[-1].rstrip("/").endswith(":/data/Q9560/archive")
    assert not command[-2].endswith("/")  # The folder itself, not only what is in it.
    window.close()


def test_a_dropped_remote_folder_downloads_into_a_folder_of_its_name(monkeypatch, tmp_path) -> None:
    window, started, errors = _local_window(monkeypatch, tmp_path)
    asked = _yes(monkeypatch)
    checks: list[list[str]] = []
    monkeypatch.setattr(
        window, "_check_tape_before_download", lambda _p, paths, _s, go: (checks.append(paths), go()) and None
    )
    _select_by_name(window.remote_table, "archive")

    window.local_tree.transferDropped.emit(window.remote_table, ["/data/Q9560/archive"], str(tmp_path))

    assert not errors
    assert checks == [["/data/Q9560/archive"]]
    assert str(tmp_path / "archive") in asked[0]
    command = started[0][0].command_factory(window.current_profile())
    assert command[-2].endswith(":/data/Q9560/archive/")
    assert command[-1].rstrip("/").endswith("/archive")
    window.close()


def test_several_folders_at_once_are_refused(monkeypatch, tmp_path) -> None:
    window, started, errors = _local_window(monkeypatch, tmp_path)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()

    window._transfer_items("local", [tmp_path / "a", tmp_path / "b"], "right", "/data/Q9560")

    assert not started
    assert "one folder at a time" in errors[0][0]
    window.close()


def test_dropping_on_the_other_collection_copies_there(monkeypatch, tmp_path) -> None:
    window, started, errors = _file_action_window(monkeypatch, tmp_path)
    _yes(monkeypatch)
    _select_by_name(window.remote_table, "a.txt")

    window.collection_pane.table.transferDropped.emit(
        window.remote_table, ["/data/Q9560/a.txt"], "/data/Q8940/inbox"
    )

    assert not errors
    command = started[0][0].command_factory(window.current_profile())[-1]
    assert "/data/Q9560/a.txt" in command and "/data/Q8940/inbox" in command
    window.close()


def test_both_panes_on_one_collection_copy_inside_it(monkeypatch, tmp_path) -> None:
    window, started, errors = _file_action_window(monkeypatch, tmp_path)
    _yes(monkeypatch)
    _select_by_name(window.remote_table, "a.txt")

    window.collection_pane.table.transferDropped.emit(
        window.remote_table, ["/data/Q9560/a.txt"], "/data/Q9560/archive"
    )

    assert not errors
    assert started[0][1] == "Copy on QRIScloud"
    window.close()


def _drop(view, paths: list[Path], position) -> QDropEvent:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    event = QDropEvent(QPointF(position), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    view.dropEvent(event)
    event.kept_mime = mime  # The event does not own it.
    return event


def test_files_dropped_from_file_explorer_go_to_the_folder_under_the_mouse(monkeypatch, tmp_path) -> None:
    app = _application()
    window, _started, _errors = _local_window(monkeypatch, tmp_path)
    window.resize(1200, 800)
    window.show()
    app.processEvents()
    got: list[tuple] = []
    monkeypatch.setattr(window, "_transfer_items", lambda *args: got.append(args))
    table = window.remote_table
    row = next(i for i in range(table.topLevelItemCount()) if table.topLevelItem(i).text(0) == "archive")
    centre = table.visualItemRect(table.topLevelItem(row)).center()
    file = tmp_path / "a.txt"

    window.upload_button.setEnabled(False)  # An operation is running.
    assert not _drop(table, [file], centre).isAccepted()
    window.upload_button.setEnabled(True)
    assert not _drop(window.local_tree, [file], centre).isAccepted()
    event = _drop(table, [file], centre)
    assert event.isAccepted() and event.dropAction() == Qt.CopyAction
    app.processEvents()

    assert got == [("local", [file], "right", "/data/Q9560/archive")]
    window.close()


def test_changing_profile_forgets_copied_items(monkeypatch, tmp_path) -> None:
    window, _started, _errors = _file_action_window(monkeypatch, tmp_path)
    _select_by_name(window.remote_table, "a.txt")
    window._copy_items("right")
    window.profile_combo.setCurrentIndex((window.profile_combo.currentIndex() + 1) % window.profile_combo.count())
    assert window._copied is None
    window.close()
