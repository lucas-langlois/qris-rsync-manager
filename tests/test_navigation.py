from __future__ import annotations

import json
import time

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.core.places import (
    FolderHistory,
    add_recent,
    load_places,
    name_matches,
    natural_key,
    path_segments,
    places_path,
    set_favourite,
)
from app.core.profiles import Profile, save_profiles
from app.core.remote_dirs import RemoteEntry
from app.gui.main_window import MainWindow


@pytest.fixture
def window(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    QApplication.instance() or QApplication([])
    save_profiles(
        [
            Profile(name="A", username="me", collection_id="Q0101", remote_path="/data/Q0101"),
            Profile(name="B", username="me", collection_id="Q0202", remote_path="/data/Q0202"),
        ]
    )
    window = MainWindow()
    window.errors = []
    monkeypatch.setattr(window, "_show_errors", lambda errors: window.errors.extend(errors))
    yield window
    window.close()


def _entries(folder: str, *names: str) -> list[RemoteEntry]:
    return [
        RemoteEntry("d" if name.endswith("/") else "f", name.rstrip("/"), 10, "", f"{folder}/{name.rstrip('/')}")
        for name in names
    ]


def _wait(condition) -> None:
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition()


def _names(tree) -> list[str]:
    items = [tree.topLevelItem(row) for row in range(tree.topLevelItemCount())]
    return [item.text(0) for item in items if not item.isHidden()]


# --- core --------------------------------------------------------------------------


def test_history_goes_back_and_forward_and_drops_the_old_branch() -> None:
    history = FolderHistory()
    for path in ("a", "b", "b", "c"):
        history.visit(path)
    assert history.peek(-1) == "b"
    history.go(-1)
    assert (history.peek(-1), history.peek(1)) == ("a", "c")
    history.visit("d")
    assert not history.can_go(1)
    assert history.peek(1) == ""
    assert history.peek(-1) == "b"


def test_recent_keeps_only_the_deepest_folder_of_a_walk() -> None:
    recent: list[str] = []
    for path in ("/data/Q1", "/data/Q1/a", "/data/Q1/a/b", "/data/Q1/a", "/data/Q1/ab", "/data/Q1/a/b"):
        recent = add_recent(recent, path, "remote")
    assert recent == ["/data/Q1/a/b", "/data/Q1/ab"]
    assert add_recent(["C:\\Data\\X"], "c:\\data", "local") == ["C:\\Data\\X"]


def test_path_segments() -> None:
    assert path_segments("/data/Q0101/a b/c/", "remote") == [
        ("Q0101", "/data/Q0101"),
        ("a b", "/data/Q0101/a b"),
        ("c", "/data/Q0101/a b/c"),
    ]
    assert path_segments("/data", "remote") == [("/", "/"), ("data", "/data")]
    assert path_segments("L:\\RES\\x", "local") == [("L:", "L:\\"), ("RES", "L:\\RES"), ("x", "L:\\RES\\x")]
    assert path_segments("\\\\server\\share\\x", "local") == [
        ("\\\\server\\share", "\\\\server\\share\\"),
        ("x", "\\\\server\\share\\x"),
    ]
    assert path_segments("", "local") == []


def test_filter_text_and_natural_order() -> None:
    assert name_matches("DJI_0012.JPG", "0012")
    assert name_matches("DJI_0012.JPG", "*.jpg")
    assert not name_matches("DJI_0012.JPG.txt", "*.jpg")
    assert name_matches("site [1].csv", "*[1]*")
    assert sorted(["img10", "IMG2", "img1", "2024", "²"], key=natural_key) == ["2024", "img1", "IMG2", "img10", "²"]


def test_favourites_survive_a_damaged_file(window) -> None:
    places_path().write_text('{"favourites": {"local": "x", "remote": [5, "/data/Q1"]}}', encoding="utf-8")
    assert load_places()["favourites"] == {"local": [], "remote": ["/data/Q1"]}
    set_favourite("/data/Q2", "remote", True)
    set_favourite("/data/Q1/", "remote", False)
    assert json.loads(places_path().read_text(encoding="utf-8"))["favourites"]["remote"] == ["/data/Q2"]


# --- filter: what is hidden must never be acted on ------------------------------------


def test_a_filtered_out_remote_item_is_never_selected(window) -> None:
    tree = window.remote_table
    entries = _entries("/data/Q0101/s", "keep.csv", "photo.jpg", "sub/")
    window.remote_path_edit.setText("/data/Q0101/s")
    window._apply_remote_entries(entries, "/data/Q0101/s")
    tree.set_children("/data/Q0101/s/sub", _entries("/data/Q0101/s/sub", "inner.csv"))
    tree.selectAll()
    tree.select_paths({"/data/Q0101/s/sub/inner.csv"})
    assert len(window._selected_remote_entries()) == 4

    window.remote_filter.setText("*.csv")

    assert _names(tree) == ["..", "keep.csv"]
    assert [entry.name for entry in window._selected_remote_entries()] == ["keep.csv"]
    # Even if a hidden row is selected by code or by a range, actions do not see it.
    tree.select_paths({entry.path for entry in entries} | {"/data/Q0101/s/sub/inner.csv"})
    assert [entry.name for entry in window._selected_remote_entries()] == ["keep.csv"]
    assert not window.remote_filter.note.isHidden()
    assert "1 of 3" in window.remote_filter.note.text()

    # A refresh of the same folder keeps the filter; another folder starts without it.
    window._apply_remote_entries(_entries("/data/Q0101/s", "keep.csv", "new.csv", "photo.jpg"), "/data/Q0101/s")
    assert _names(tree) == ["..", "keep.csv", "new.csv"]
    window._apply_remote_entries(_entries("/data/Q0101", "s/", "photo.jpg"), "/data/Q0101")
    assert window.remote_filter.text() == ""
    assert _names(tree) == ["..", "s", "photo.jpg"]
    assert window.remote_filter.note.isHidden()


def test_a_filtered_out_local_item_is_never_selected(window, tmp_path) -> None:
    folder = tmp_path / "local"
    (folder / "sub").mkdir(parents=True)
    for name in ("a.csv", "b.jpg", "c.csv"):
        (folder / name).write_text("x", encoding="utf-8")
    window._set_local_root(str(folder))
    tree, model = window.local_tree, window.local_model
    _wait(lambda: model.rowCount(tree.rootIndex()) == 4)
    tree.selectAll()
    assert len(window._selected_local_paths()) == 4

    window.local_filter.setText("csv")
    assert sorted(path.name for path in window._selected_local_paths()) == ["a.csv", "c.csv"]
    hidden = model.index(str(folder / "b.jpg"))
    tree.selectionModel().select(hidden, QItemSelectionModel.Select | QItemSelectionModel.Rows)
    assert "b.jpg" not in [path.name for path in window._selected_local_paths()]

    # A file that appears while the filter is on is filtered too.
    (folder / "d.jpg").write_text("x", encoding="utf-8")
    _wait(lambda: model.rowCount(tree.rootIndex()) == 5)
    index = model.index(str(folder / "d.jpg"))
    assert tree.isRowHidden(index.row(), index.parent())

    window._local_go_up()
    window._set_local_root(str(folder))
    assert window.local_filter.text() == ""
    assert not any(tree.isRowHidden(row, tree.rootIndex()) for row in range(model.rowCount(tree.rootIndex())))


# --- sorting --------------------------------------------------------------------------


def test_clicking_a_header_sorts_with_folders_first_and_keeps_the_selection(window) -> None:
    folder = "/data/Q0101"
    window.remote_path_edit.setText(folder)
    window._apply_remote_entries(
        [
            RemoteEntry("f", "img10.tif", 5, "2024-01-01 10:00", f"{folder}/img10.tif"),
            RemoteEntry("f", "img2.tif", 900, "2026-01-01 10:00", f"{folder}/img2.tif"),
            RemoteEntry("d", "raw", 0, "2025-01-01 10:00", f"{folder}/raw"),
        ],
        folder,
    )
    tree = window.remote_table
    assert _names(tree) == ["..", "raw", "img2.tif", "img10.tif"]
    tree.select_paths({f"{folder}/img2.tif"})
    tree.header().sectionClicked.emit(1)
    assert _names(tree) == ["..", "raw", "img10.tif", "img2.tif"]
    tree.header().sectionClicked.emit(1)
    assert _names(tree) == ["..", "raw", "img2.tif", "img10.tif"]
    assert [entry.name for entry in window._selected_remote_entries()] == ["img2.tif"]


# --- back, forward, path ------------------------------------------------------------------


def test_back_and_forward_in_the_remote_pane(window, monkeypatch) -> None:
    def open_now(force=False):
        path = window.remote_path_edit.text()
        window._apply_remote_entries([], path)

    monkeypatch.setattr(window, "_refresh_remote_table", open_now)
    navigation = window.remote_navigation
    for path in ("/data/Q0101", "/data/Q0101/a", "/data/Q0101/a/b"):
        window._navigate_remote_path(path)
    navigation.back_button.click()
    navigation.back_button.click()
    assert window.remote_path_edit.text() == "/data/Q0101"
    assert not navigation.back_button.isEnabled()
    navigation.forward_button.click()
    assert window.remote_path_edit.text() == "/data/Q0101/a"

    # Busy: Back follows Up.
    window.remote_up_button.setEnabled(False)
    assert not navigation.back_button.isEnabled()
    navigation.go(-1)
    assert window.remote_path_edit.text() == "/data/Q0101/a"
    window.remote_up_button.setEnabled(True)
    assert navigation.back_button.isEnabled()

    # Another profile may use another account: its history starts empty.
    window._load_profile_combo("B")
    assert not navigation.back_button.isEnabled()


def test_typing_a_local_path(window, tmp_path) -> None:
    folder = tmp_path / "typed here"
    folder.mkdir()
    start = window.local_folder_edit.text()
    bar, edit = window.local_navigation.path_bar, window.local_folder_edit
    window.show()

    bar.start_editing()
    edit.setText(f'"{folder}"')  # As pasted from File Explorer's Copy as path.
    QTest.keyClick(edit, Qt.Key_Return)
    assert not bar.is_editing()
    assert edit.text() == str(folder)
    assert [button.toolTip() for button in bar.crumbs.buttons][-1] == str(folder)

    bar.start_editing()
    edit.setText("Z:\\not here")
    QTest.keyClick(edit, Qt.Key_Escape)
    assert edit.text() == str(folder)

    bar.start_editing()
    edit.setText(str(tmp_path / "missing"))
    QTest.keyClick(edit, Qt.Key_Return)
    assert "not found" in window.errors[0]
    assert edit.text() == str(folder)

    window.local_navigation.back_button.click()
    assert edit.text() == start


def test_a_deep_path_keeps_the_open_folder_and_moves_the_rest_to_a_menu(window) -> None:
    window.remote_path_edit.setText("/data/Q0101/" + "/".join(f"a long folder name {n}" for n in range(9)))
    crumbs = window.remote_navigation.path_bar.crumbs
    crumbs.resize(320, 24)
    crumbs.show()
    crumbs._arrange()
    assert not crumbs.buttons[-1].isHidden()
    assert crumbs.buttons[0].isHidden()
    first = crumbs.more_button.menu().actions()[0]
    assert first.text() == "Q0101"
    opened: list[str] = []
    window.remote_navigation.openRequested.disconnect()
    window.remote_navigation.openRequested.connect(opened.append)
    first.trigger()
    assert opened == ["/data/Q0101"]


# --- places -------------------------------------------------------------------------------


def _menu(button) -> dict:
    button.menu().aboutToShow.emit()
    return {action.text(): action for action in button.menu().actions()}


def test_favourites_and_recent_folders(window, monkeypatch) -> None:
    monkeypatch.setattr(
        window, "_refresh_remote_table", lambda force=False: window._apply_remote_entries([], window.remote_path_edit.text())
    )
    window._navigate_remote_path("/data/Q0101/R&D")
    _menu(window.remote_places_button)["Add this folder to favourites"].trigger()
    window._navigate_remote_path("/data/Q0202/x")

    # The second collection pane shares the same favourites.
    assert "★  /data/Q0101/R&&D" in _menu(window.collection_places_button)
    menu = _menu(window.remote_places_button)
    assert [action.text() for action in menu["Recent folders"].menu().actions()] == ["/data/Q0101/R&&D"]
    menu["★  /data/Q0101/R&&D"].trigger()
    assert window.remote_path_edit.text() == "/data/Q0101/R&D"
    assert "Add this folder to favourites" not in _menu(window.remote_places_button)

    window.remote_up_button.setEnabled(False)  # Busy.
    assert not _menu(window.remote_places_button)["★  /data/Q0101/R&&D"].isEnabled()
    window.remote_up_button.setEnabled(True)

    _menu(window.remote_places_button)["Remove a favourite"].menu().actions()[0].trigger()
    assert load_places()["favourites"]["remote"] == []
    window.closeEvent(QCloseEvent())
    assert load_places()["recent"]["remote"] == ["/data/Q0101/R&D", "/data/Q0202/x"]


def test_switching_to_collection_mode_on_the_same_collection_moves_the_left_pane(window, monkeypatch) -> None:
    monkeypatch.setattr(window.collection_pane, "refresh", lambda force=False: None)
    window.collection_pane.path_edit.setText("/data/Q0101")
    window.mode_combo.setCurrentIndex(1)
    assert window.collection_pane.current_path() == "/data/Q0202"


# --- found in review -------------------------------------------------------------------------


def test_redrawing_a_big_filtered_folder_does_not_freeze(window) -> None:
    folder = "/data/Q0101/big"
    entries = _entries(folder, *(f"f{number}.jpg" for number in range(60_000)))
    window.remote_path_edit.setText(folder)
    window._apply_remote_entries(entries, folder)
    window.remote_filter.setText("12")
    started = time.monotonic()
    window._apply_remote_entries(entries, folder)
    filtered = time.monotonic() - started
    window.remote_filter.clear()
    started = time.monotonic()
    window._apply_remote_entries([], "/data/Q0101")
    left = time.monotonic() - started
    # About 2 s and 0.1 s. With Qt's own clear(), both grow with the square of the row count.
    assert filtered < 7
    assert left < 3


def test_a_failed_back_leaves_the_history_alone(window, monkeypatch) -> None:
    works = [True]

    def open_now(force=False):
        if works[0]:
            window._apply_remote_entries([], window.remote_path_edit.text())

    monkeypatch.setattr(window, "_refresh_remote_table", open_now)
    for path in ("/data/Q0101", "/data/Q0101/a"):
        window._navigate_remote_path(path)
    works[0] = False
    window.remote_navigation.back_button.click()
    assert window.remote_navigation.back_button.isEnabled()
    assert not window.remote_navigation.forward_button.isEnabled()
    works[0] = True
    window.remote_navigation.back_button.click()
    assert window.remote_entries_path == "/data/Q0101"
    assert window.remote_navigation.forward_button.isEnabled()


def test_leaving_a_remote_path_field_shows_the_open_folder_again(window) -> None:
    window._apply_remote_entries([], "/data/Q0101/s")
    window.collection_pane._apply([], "/data/Q0202/s")
    for edit, bar, opened in (
        (window.remote_path_edit, window.remote_navigation.path_bar, "/data/Q0101/s"),
        (window.collection_pane.path_edit, window.collection_pane.navigation.path_bar, "/data/Q0202/s"),
    ):
        edit.setText("/data/Q0101/never opened")
        bar.left.emit()
        assert edit.text() == opened


def test_the_second_pane_filters_and_goes_back(window, monkeypatch) -> None:
    pane = window.collection_pane
    monkeypatch.setattr(
        pane, "refresh", lambda force=False: pane._apply(_entries(pane.current_path(), "a.csv", "b.jpg"), pane.current_path())
    )
    pane.navigate("/data/Q0202")
    pane.navigate("/data/Q0202/x")
    pane.table.selectAll()
    pane.filter_box.setText("csv")
    assert [entry.name for entry in pane.selected_entries()] == ["a.csv"]
    pane.navigation.back_button.click()
    assert pane.entries_path == "/data/Q0202"
    assert pane.filter_box.text() == ""


def test_typing_a_remote_path_opens_it(window, monkeypatch) -> None:
    pane = window.collection_pane
    monkeypatch.setattr(
        window, "_refresh_remote_table", lambda force=False: window._apply_remote_entries([], window.remote_path_edit.text())
    )
    monkeypatch.setattr(pane, "refresh", lambda force=False: pane._apply([], pane.current_path()))
    window._apply_remote_entries([], "/data/Q0101/s")
    pane.navigate("/data/Q0202/s")
    window.left_stack.setCurrentWidget(pane)
    window.show()  # Focus only moves in a visible window.
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    for edit, bar, typed, opened in (
        (window.remote_path_edit, window.remote_navigation.path_bar, "/data/Q0101/x", lambda: window.remote_entries_path),
        (pane.path_edit, pane.navigation.path_bar, "/data/Q0202/x", lambda: pane.entries_path),
    ):
        bar.start_editing()
        assert edit.hasFocus()
        edit.setText(typed)
        QTest.keyClick(edit, Qt.Key_Return)
        assert (opened(), edit.text()) == (typed, typed)
        bar.start_editing()
        edit.setText("/data/Q0101/half ty")
        window.remote_table.setFocus()
        assert edit.text() == typed
        assert not bar.is_editing()
