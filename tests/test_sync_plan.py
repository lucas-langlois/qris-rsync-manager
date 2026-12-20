"""Synchronise window: comparison rules, archive awareness, and the dialog."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.core.archive_upload import build_upload_package
from app.core.sync_compare import (
    DOWNLOAD,
    MODE_BOTH,
    MODE_DOWNLOAD,
    MODE_UPLOAD,
    UPLOAD,
    FileRecord,
    SyncStatus,
    build_sync_plan,
    scan_local_for_sync,
)


def _rec(path: str, size: int, mtime: float) -> FileRecord:
    return FileRecord(path, size, mtime)


def _by_path(plan):
    return {item.path: item for item in plan.items}


def _sample_plan(mode=MODE_BOTH):
    local = {
        "same.txt": _rec("same.txt", 5, 100.0),
        "new_here.txt": _rec("new_here.txt", 1, 100.0),
        "edited_here.txt": _rec("edited_here.txt", 9, 500.0),
        "edited_there.txt": _rec("edited_there.txt", 9, 100.0),
        "odd.txt": _rec("odd.txt", 3, 100.0),
        ".qris-receipts/r.json": _rec(".qris-receipts/r.json", 1, 1.0),
    }
    remote = {
        "same.txt": _rec("same.txt", 5, 101.0),
        "new_there.txt": _rec("new_there.txt", 1, 100.0),
        "edited_here.txt": _rec("edited_here.txt", 8, 100.0),
        "edited_there.txt": _rec("edited_there.txt", 8, 500.0),
        "odd.txt": _rec("odd.txt", 4, 100.5),
        "old/stuff.tar": _rec("old/stuff.tar", 10, 1.0),
        "sub/.qris-receipts/r.sha256": _rec("sub/.qris-receipts/r.sha256", 1, 1.0),
    }
    return build_sync_plan(local, remote, mode=mode)


def test_statuses_and_defaults_both_ways() -> None:
    plan = _sample_plan()
    rows = _by_path(plan)

    assert plan.identical_files == 1
    assert set(rows) == {"new_here.txt", "edited_here.txt", "edited_there.txt", "odd.txt", "new_there.txt", "old/stuff.tar"}
    expected = {
        "new_here.txt": (SyncStatus.LOCAL_ONLY, UPLOAD, True),
        "edited_here.txt": (SyncStatus.LOCAL_NEWER, UPLOAD, True),
        "edited_there.txt": (SyncStatus.REMOTE_NEWER, DOWNLOAD, True),
        "new_there.txt": (SyncStatus.REMOTE_ONLY, DOWNLOAD, True),
        # No safe default: same time, different size.
        "odd.txt": (SyncStatus.CONFLICT, UPLOAD, False),
        # Big archives on QRIScloud are never downloaded by default.
        "old/stuff.tar": (SyncStatus.REMOTE_ARCHIVE, DOWNLOAD, False),
    }
    for path, (status, direction, checked) in expected.items():
        assert (rows[path].status, rows[path].direction, rows[path].checked) == (status, direction, checked), path


def test_one_way_modes_never_tick_the_other_direction() -> None:
    upload = _by_path(_sample_plan(MODE_UPLOAD))
    assert not upload["new_there.txt"].checked
    assert upload["edited_there.txt"].direction == UPLOAD and not upload["edited_there.txt"].checked
    assert upload["new_here.txt"].checked and upload["edited_here.txt"].checked

    download = _by_path(_sample_plan(MODE_DOWNLOAD))
    assert not download["new_here.txt"].checked
    assert download["edited_here.txt"].direction == DOWNLOAD and not download["edited_here.txt"].checked
    assert download["new_there.txt"].checked and download["edited_there.txt"].checked


def test_one_sided_rows_cannot_be_sent_the_wrong_way() -> None:
    rows = _by_path(_sample_plan())
    assert rows["new_here.txt"].allowed_directions == (UPLOAD,)
    assert rows["new_there.txt"].allowed_directions == (DOWNLOAD,)
    with pytest.raises(ValueError):
        rows["new_here.txt"].set_direction(DOWNLOAD)


def test_replacing_a_newer_copy_is_flagged() -> None:
    rows = _by_path(_sample_plan())
    item = rows["edited_there.txt"]
    assert not item.replaces_newer
    item.set_direction(UPLOAD)
    assert item.replaces_newer and item.replaces_existing


# --- automatic archives -------------------------------------------------------------


def _photo_folder(tmp_path: Path, count: int = 60) -> Path:
    root = tmp_path / "survey"
    photos = root / "photos"
    photos.mkdir(parents=True)
    for index in range(count):
        path = photos / f"IMG_{index:04d}.jpg"
        path.write_bytes(b"x" * (index + 1))
        os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))
    (root / "notes.txt").write_text("hello", encoding="utf-8")
    return root


def test_local_scan_groups_archive_members(tmp_path: Path) -> None:
    root = _photo_folder(tmp_path)

    scan = scan_local_for_sync(root)

    assert "notes.txt" in scan.records and "photos/IMG_0000.jpg" in scan.records
    assert len(scan.archives) == 1
    archive = scan.archives[0]
    assert archive.relative_folder == "photos" and archive.member_count == 60
    assert archive.parts[0].archive_name == "photos_jpg.tar"


def test_archive_folder_is_one_row_until_uploaded(tmp_path: Path) -> None:
    root = _photo_folder(tmp_path)
    scan = scan_local_for_sync(root)

    plan = build_sync_plan(scan.records, {}, scan.archives)

    rows = _by_path(plan)
    assert set(rows) == {"notes.txt", "photos"}
    assert rows["photos"].status == SyncStatus.ARCHIVE_NEW and rows["photos"].checked
    assert rows["photos"].allowed_directions == (UPLOAD,)


def test_uploaded_archive_matching_local_files_is_up_to_date(tmp_path: Path) -> None:
    root = _photo_folder(tmp_path)
    scan = scan_local_for_sync(root)
    # Build the real archive, then present its files as the remote listing.
    package = build_upload_package(scan.plan)
    try:
        payload = package.payload_dir / "photos"
        remote = {
            f"photos/{path.name}": FileRecord(f"photos/{path.name}", path.stat().st_size, path.stat().st_mtime)
            for path in payload.iterdir()
        }
    finally:
        package.cleanup()
    remote["notes.txt"] = scan.records["notes.txt"]

    plan = build_sync_plan(scan.records, remote, scan.archives)

    assert plan.items == []
    assert plan.identical_archives == 1 and plan.identical_files == 1


def test_changed_member_makes_the_archive_out_of_date(tmp_path: Path) -> None:
    root = _photo_folder(tmp_path)
    scan = scan_local_for_sync(root)
    part = scan.archives[0].parts[0]
    remote = {
        "photos/photos_jpg.tar": FileRecord("photos/photos_jpg.tar", 99_999, part.modified),
        "photos/photos_jpg.tar.inventory.txt": FileRecord(
            "photos/photos_jpg.tar.inventory.txt", part.inventory_size, part.modified
        ),
    }
    (root / "photos" / "IMG_0003.jpg").write_bytes(b"changed and longer")

    rescanned = scan_local_for_sync(root)
    plan = build_sync_plan(rescanned.records, remote, rescanned.archives)

    rows = _by_path(plan)
    assert rows["photos"].status == SyncStatus.ARCHIVE_CHANGED
    # Members and the remote archive files are never listed one by one.
    assert not any(path.startswith("photos/") for path in rows)


# --- dialog ---------------------------------------------------------------------------


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _dialog(plan=None, **kwargs):
    from app.gui.sync_dialog import SynchronizeDialog

    _app()
    return SynchronizeDialog(plan or _sample_plan(), r"C:\data\survey", "/data/Q0101/survey", **kwargs)


def test_dialog_summary_and_direction_toggle() -> None:
    from app.gui.sync_dialog import COL_ACTION, COL_TICK

    dialog = _dialog()
    model = dialog.model
    row = next(i for i, item in enumerate(dialog.plan.items) if item.path == "edited_there.txt")

    assert "Upload 2" in dialog.summary_label.text() and "Download 2" in dialog.summary_label.text()
    model.toggle_direction(row)
    assert dialog.plan.items[row].direction == UPLOAD
    assert "replace a newer copy" in dialog.warning_label.text()

    model.setData(model.index(row, COL_TICK), Qt.Unchecked, Qt.CheckStateRole)
    assert not dialog.plan.items[row].checked
    assert model.data(model.index(row, COL_ACTION)) == "Skip"
    dialog.close()


def test_bulk_download_skips_rows_that_cannot_download() -> None:
    dialog = _dialog()
    rows = list(range(len(dialog.plan.items)))

    dialog.model.update_rows(rows, checked=True, direction=DOWNLOAD)

    items = _by_path(dialog.plan)
    assert items["new_here.txt"].direction == UPLOAD  # only exists locally
    assert items["edited_here.txt"].direction == DOWNLOAD
    dialog.close()


def test_mode_buttons_reset_rows() -> None:
    dialog = _dialog()
    upload_button = next(b for b in dialog.mode_buttons.buttons() if b.property("mode") == MODE_UPLOAD)

    upload_button.click()

    assert not _by_path(dialog.plan)["new_there.txt"].checked
    dialog.close()


def test_confirmation_lists_replacements_and_never_deletes() -> None:
    dialog = _dialog()

    text = dialog.confirmation_text()

    assert "Upload 2 item(s)" in text and "Download 2 item(s)" in text
    assert "existing file(s) on QRIScloud will be replaced" in text
    assert "Nothing is deleted" in text
    dialog.close()


def test_synchronise_needs_confirmation() -> None:
    from PySide6.QtWidgets import QDialog

    answers = [False, True]
    dialog = _dialog(confirm=lambda: answers.pop(0))

    dialog._synchronise_clicked()
    assert dialog.result() != QDialog.Accepted
    dialog._synchronise_clicked()
    assert dialog.result() == QDialog.Accepted


def test_filter_and_ticked_only() -> None:
    dialog = _dialog()
    dialog.proxy.set_text("edited")
    assert dialog.proxy.rowCount() == 2
    dialog.proxy.set_text("")
    dialog.proxy.set_ticked_only(True)
    assert dialog.proxy.rowCount() == sum(1 for item in dialog.plan.items if item.checked)
    dialog.close()


def test_archive_uploaded_under_the_old_folder_only_name_counts_as_up_to_date(tmp_path: Path) -> None:
    # Before v1.3.3 photos/ was archived as photos.tar; it must not be sent
    # again as photos_jpg.tar.
    root = _photo_folder(tmp_path)
    scan = scan_local_for_sync(root)
    part = scan.archives[0].parts[0]
    assert (part.archive_name, part.legacy_archive_name) == ("photos_jpg.tar", "photos.tar")
    remote = {
        "notes.txt": scan.records["notes.txt"],
        "photos/photos.tar": FileRecord("photos/photos.tar", 99_999, part.modified),
        "photos/photos.tar.inventory.txt": FileRecord(
            "photos/photos.tar.inventory.txt", part.legacy_inventory_size, part.modified
        ),
    }

    plan = build_sync_plan(scan.records, remote, scan.archives)

    assert plan.identical_archives == 1 and plan.items == []


def test_archive_names_say_which_types_they_hold(tmp_path: Path) -> None:
    from app.core.archive_upload import analyze_upload_tree

    root = tmp_path / "PILOT"
    root.mkdir()
    for index in range(3):
        (root / f"L{index}.txt").write_text("x", encoding="utf-8")
        (root / f"R{index}").write_text("x", encoding="utf-8")
    (root / "I79.TIF").write_bytes(b"tif")

    names = [group.archive_name for group in analyze_upload_tree(root, min_same_type=2).groups]

    assert names == ["PILOT_noext_txt.tar"]


def test_show_buttons_filter_rows_and_count_them() -> None:
    from app.gui.sync_dialog import SHOW_CHECK, SHOW_DOWNLOADS, SHOW_TICKED, SHOW_UPLOADS

    dialog = _dialog()
    labels = {button.property("show"): button.text() for button in dialog.show_buttons.buttons()}
    uploads = len(dialog.plan.chosen(UPLOAD))
    assert labels[SHOW_UPLOADS] == f"Uploads {uploads}"
    for show, expected in (
        (SHOW_UPLOADS, uploads),
        (SHOW_DOWNLOADS, len(dialog.plan.chosen(DOWNLOAD))),
        (SHOW_TICKED, sum(1 for item in dialog.plan.items if item.checked)),
    ):
        dialog.proxy.set_show(show)
        assert dialog.proxy.rowCount() == expected
    dialog.proxy.set_show(SHOW_CHECK)
    assert dialog.proxy.rowCount() == sum(1 for item in dialog.plan.items if item.status.name == "CONFLICT")
    dialog.close()


def test_the_main_button_says_what_will_happen() -> None:
    dialog = _dialog()
    assert dialog.sync_button.text() == "Download 2 and upload 2"
    assert dialog.summary_label.text().startswith("Download 2 item(s)")
    dialog._bulk(checked=False, all_rows=True)
    assert dialog.sync_button.text() == "Nothing ticked" and not dialog.sync_button.isEnabled()
    dialog.close()


def test_unticked_conflicts_ask_to_be_checked() -> None:
    from app.core.sync_compare import SyncItem, SyncPlan, SyncStatus
    from app.gui.sync_dialog import COL_ACTION

    local, remote = FileRecord("a.txt", 10, 1.0e9), FileRecord("a.txt", 12, 1.0e9)
    plan = SyncPlan(items=[SyncItem("a.txt", SyncStatus.CONFLICT, local=local, remote=remote, checked=False)])
    dialog = _dialog(plan)
    assert dialog.model.data(dialog.model.index(0, COL_ACTION)) == "? Check"
    dialog.close()


def test_stripes_follow_the_view_and_edited_rows_stay_visible() -> None:
    from app.gui.sync_dialog import COL_NAME, SHOW_UPLOADS

    dialog = _dialog()
    assert dialog.table.alternatingRowColors()
    assert dialog.model.data(dialog.model.index(0, COL_NAME), Qt.BackgroundRole) is None
    dialog.proxy.set_show(SHOW_UPLOADS)
    shown = dialog.proxy.rowCount()
    dialog.model.toggle_direction(dialog.proxy.mapToSource(dialog.proxy.index(0, 0)).row())
    assert dialog.proxy.rowCount() == shown  # Not refiltered while editing.
    dialog.close()


def _uploaded_listing(scan) -> dict[str, FileRecord]:
    """Build the real archives for *scan* and list them as QRIScloud would."""
    package = build_upload_package(scan.plan)
    try:
        listing = {}
        for path in package.payload_dir.rglob("*"):
            if path.is_file():
                relative = path.relative_to(package.payload_dir).as_posix()
                listing[relative] = FileRecord(relative, path.stat().st_size, path.stat().st_mtime)
        return listing
    finally:
        package.cleanup()


def _big_photo_folder(tmp_path: Path, count: int = 80) -> Path:
    root = tmp_path / "survey"
    photos = root / "photos"
    photos.mkdir(parents=True)
    for index in range(count):
        path = photos / f"IMG_{index:04d}.jpg"
        path.write_bytes(bytes([index % 251]) * 20_000)
        os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))
    return root


def test_an_archive_holding_files_deleted_here_is_never_replaced_by_default(tmp_path: Path) -> None:
    root = _big_photo_folder(tmp_path)
    remote = _uploaded_listing(scan_local_for_sync(root))
    for index in range(20):  # Free space: delete some images after the upload.
        (root / "photos" / f"IMG_{index:04d}.jpg").unlink()

    scan = scan_local_for_sync(root)
    for mode in (MODE_BOTH, MODE_UPLOAD):
        row = _by_path(build_sync_plan(scan.records, remote, scan.archives, mode=mode))["photos"]
        assert row.status == SyncStatus.ARCHIVE_SHRUNK
        assert not row.checked and row.allowed_directions == (UPLOAD,)


def test_new_files_after_deleting_an_archived_folder_do_not_replace_its_archive(tmp_path: Path) -> None:
    root = _big_photo_folder(tmp_path)
    remote = _uploaded_listing(scan_local_for_sync(root))
    for path in (root / "photos").iterdir():
        path.unlink()
    for index in range(60):  # New images in a folder of the same name.
        path = root / "photos" / f"NEW_{index:04d}.jpg"
        path.write_bytes(b"n" * 5_000)

    scan = scan_local_for_sync(root)
    row = _by_path(build_sync_plan(scan.records, remote, scan.archives))["photos"]

    assert row.status == SyncStatus.ARCHIVE_SHRUNK and not row.checked


def test_every_archive_replacement_is_a_decision(tmp_path: Path) -> None:
    root = _big_photo_folder(tmp_path)
    remote = _uploaded_listing(scan_local_for_sync(root))
    (root / "photos" / "IMG_9999.jpg").write_bytes(b"z" * 20_000)  # Added: rebuilding is safe.

    scan = scan_local_for_sync(root)
    row = _by_path(build_sync_plan(scan.records, remote, scan.archives))["photos"]
    assert row.status == SyncStatus.ARCHIVE_CHANGED and not row.checked

    for path in (root / "photos").iterdir():  # Emptied and refilled with more files than before.
        path.unlink()
    for index in range(100):
        (root / "photos" / f"NEW_{index:04d}.jpg").write_bytes(b"n" * 30_000)
    scan = scan_local_for_sync(root)
    row = _by_path(build_sync_plan(scan.records, remote, scan.archives))["photos"]
    assert row.status in (SyncStatus.ARCHIVE_CHANGED, SyncStatus.ARCHIVE_SHRUNK) and not row.checked


def test_a_full_local_copy_still_compares_as_up_to_date(tmp_path: Path) -> None:
    root = _big_photo_folder(tmp_path)
    scan = scan_local_for_sync(root)
    plan = build_sync_plan(scan.records, _uploaded_listing(scan), scan.archives)
    assert plan.items == [] and plan.identical_archives == 1


def test_the_window_guards_an_archive_that_would_lose_files(tmp_path: Path) -> None:
    from app.gui.sync_dialog import COL_ACTION, SHOW_CHECK

    root = _big_photo_folder(tmp_path)
    remote = _uploaded_listing(scan_local_for_sync(root))
    remote["old/run1_tif.tar"] = FileRecord("old/run1_tif.tar", 5_000_000_000, 1.6e9)
    remote["old/run1_tif.tar.inventory.txt"] = FileRecord("old/run1_tif.tar.inventory.txt", 9_000, 1.6e9)
    for index in range(20):
        (root / "photos" / f"IMG_{index:04d}.jpg").unlink()
    scan = scan_local_for_sync(root)
    dialog = _dialog(build_sync_plan(scan.records, remote, scan.archives))
    rows = _by_path(dialog.plan)
    row = list(dialog.plan.items).index(rows["photos"])

    assert dialog.model.data(dialog.model.index(row, COL_ACTION)) == "? Check"
    assert "1 archive(s) kept only on QRIScloud" in dialog._counts_text()
    dialog.proxy.set_show(SHOW_CHECK)
    assert dialog.proxy.rowCount() == 1
    dialog.proxy.set_show("all")

    dialog._bulk(checked=True, all_rows=True)  # Tick all leaves both archives alone.
    assert not rows["photos"].checked and not rows["old/run1_tif.tar"].checked

    dialog.model.update_rows([row], checked=True)  # Ticked on purpose: warned, and No is the default.
    assert "LOST from QRIScloud" in dialog.confirmation_text()
    assert "Nothing is deleted" not in dialog.confirmation_text()
    assert "will be replaced" in dialog.warning_label.text()
    dialog.close()


def test_replacing_an_archive_needs_the_typed_word(monkeypatch, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QInputDialog

    root = _big_photo_folder(tmp_path)
    remote = _uploaded_listing(scan_local_for_sync(root))
    (root / "photos" / "IMG_0000.jpg").unlink()
    scan = scan_local_for_sync(root)
    dialog = _dialog(build_sync_plan(scan.records, remote, scan.archives))
    dialog.model.update_rows([0], checked=True)
    for typed, expected in ((("yes", True), False), (("replace", True), False), (("REPLACE", False), False), (("REPLACE", True), True)):
        monkeypatch.setattr(QInputDialog, "getText", lambda *_a, typed=typed, **_k: typed)
        assert dialog._ask_confirmation() is expected
    dialog.close()


def test_an_interrupted_archive_upload_is_finished_by_send(tmp_path: Path) -> None:
    root = _big_photo_folder(tmp_path)
    scan = scan_local_for_sync(root)
    listing = _uploaded_listing(scan)
    # Cut off: the .tar arrived (kept by --partial) but its inventory did not.
    remote = {path: record for path, record in listing.items() if not path.endswith(".inventory.txt")}
    for mode in (MODE_BOTH, MODE_UPLOAD):
        row = _by_path(build_sync_plan(scan.records, remote, scan.archives, mode=mode))["photos"]
        assert row.status == SyncStatus.ARCHIVE_UNFINISHED and row.checked


def test_missing_parts_of_a_multi_part_archive_are_sent_without_replace(tmp_path: Path) -> None:
    from app.core.archive_upload import ArchiveFolderExpectation, ArchivePartExpectation

    parts = tuple(
        ArchivePartExpectation(f"photos_jpg.part{n:02d}.tar", f"photos_jpg.part{n:02d}.tar.inventory.txt", 900 + n, 1.7e9)
        for n in (1, 2, 3)
    )
    archive = ArchiveFolderExpectation("photos", "jpg", ("photos/a.jpg",), 10, parts)
    remote = {}
    for part in parts[:2]:  # Parts 1 and 2 finished, part 3 never started.
        remote["photos/" + part.archive_name] = FileRecord("photos/" + part.archive_name, 5_000, 1.7e9)
        remote["photos/" + part.inventory_name] = FileRecord("photos/" + part.inventory_name, part.inventory_size, 1.7e9)
    row = _by_path(build_sync_plan({}, remote, [archive]))["photos"]
    assert row.status == SyncStatus.ARCHIVE_UNFINISHED and row.checked

    remote["photos/" + parts[0].inventory_name] = FileRecord("photos/" + parts[0].inventory_name, 1, 1.7e9)
    row = _by_path(build_sync_plan({}, remote, [archive]))["photos"]
    assert row.status in (SyncStatus.ARCHIVE_CHANGED, SyncStatus.ARCHIVE_SHRUNK) and not row.checked
