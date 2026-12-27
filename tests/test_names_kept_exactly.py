"""File names that tar, rsync, Windows or the app itself could read as another file."""

from __future__ import annotations

import os
import subprocess
import tarfile
import threading
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit

from app.core.archive_upload import analyze_upload_tree, build_upload_package, prepare_upload_package
from app.core.paths import path_for_rsync, write_rsync_file_list
from app.core.profiles import Profile
from app.core.remote_dirs import RemoteDirectoryCache, build_list_remote_entries_command
from app.core.remote_ops import (
    build_remote_copy_into_command,
    build_remote_delete_command,
    build_remote_move_command,
    build_remote_move_into_command,
)
from app.core.rsync_command import remote_source, remote_target
from app.core.sync_compare import (
    DOWNLOAD,
    MODE_BOTH,
    MODE_DOWNLOAD,
    MODE_UPLOAD,
    UPLOAD,
    FileRecord,
    SyncStatus,
    build_remote_manifest_command,
    build_sync_plan,
    write_files_from,
)

RSYNC = r"C:\msys64\usr\bin\rsync.exe"
needs_rsync = pytest.mark.skipif(not Path(RSYNC).is_file(), reason="MSYS2 rsync is not installed")
PROFILE = Profile(username="me", host="ssh1.qriscloud.org.au")


# --- archives -----------------------------------------------------------------------


def _archive(root: Path) -> tuple[dict[str, bytes], list[str]]:
    """Build the one archive of *root*: its members with their content, and the names in its inventory."""
    package = build_upload_package(analyze_upload_tree(root, min_same_type=2))
    try:
        (tar_path,) = [Path(folder) / name for folder, _dirs, names in os.walk("\\\\?\\" + str(package.payload_dir))
                       for name in names if name.endswith(".tar")]
        with tarfile.open(tar_path) as archive:
            names = archive.getnames()
            content = {member.name: archive.extractfile(member).read() for member in archive}
        assert len(names) == len(content), "a name is in the archive twice"
        lines = Path(f"{tar_path}.inventory.txt").read_text(encoding="utf-8").split("\n")
        return content, [line.split("\t")[0] for line in lines[lines.index("filename\tbytes\tmodified_utc") + 1:] if line]
    finally:
        package.cleanup()


@pytest.mark.parametrize(
    "names",
    [
        ("a1.jpg", "α1.jpg", "b.jpg"),  # tar.exe turned the Greek letter into "a" and exited 0
        ("1.jpg", "１.jpg", "b.jpg"),  # full-width digit
        ("照片一.jpg", "照片二.jpg", "照片三.jpg"),  # became "???.jpg", a wildcard
        ("ā.jpg", "d≥100.jpg", "cafe\u0301.jpg"),  # no close letter: tar.exe failed
        ("@img.jpg", "img.jpg", "-Canopy.jpg", "-C.jpg"),  # "@" and "-C" are tar.exe commands
        ("a[1].jpg", "a1.jpg", "100%.jpg", "it's.jpg", "a&b;c.jpg"),
        ("Icon\uf00d.jpg", "a.jpg", "b.jpg"),  # how Windows keeps a Mac name ending in "\r"
    ],
)
def test_an_archive_holds_exactly_the_files_of_its_inventory(tmp_path: Path, names) -> None:
    root = tmp_path / "survey"
    root.mkdir()
    for name in names:
        (root / name).write_bytes(name.encode("utf-8"))

    content, inventory = _archive(root)

    assert content == {name: name.encode("utf-8") for name in names}
    assert sorted(inventory) == sorted(names)


def test_an_archive_beside_an_at_name_is_not_unpacked_into_it(tmp_path: Path) -> None:
    root = tmp_path / "survey"
    root.mkdir()
    (root / "inside.txt").write_text("x")
    for name in ("run.zip", "@run.zip", "b.zip"):
        with tarfile.open(root / name, "w") as archive:
            archive.add(root / "inside.txt", "inside.txt")

    assert sorted(_archive(root)[0]) == ["@run.zip", "b.zip", "run.zip"]


def test_a_folder_name_tar_cannot_take_does_not_archive_its_neighbour(tmp_path: Path) -> None:
    for folder, content in (("a", b"latin"), ("α", b"greek")):
        (tmp_path / folder).mkdir()
        for index in range(3):
            (tmp_path / folder / f"{index}.jpg").write_bytes(content)

    assert set(_archive(tmp_path / "α")[0].values()) == {b"greek"}


def test_a_folder_beyond_windows_max_path_is_archived(tmp_path: Path) -> None:
    folder = tmp_path / "survey" / ("d" * 120) / ("e" * 120)
    os.makedirs("\\\\?\\" + str(folder))
    for index in range(3):
        with open("\\\\?\\" + str(folder / f"{index}.jpg"), "wb") as handle:
            handle.write(b"x")

    assert sorted(_archive(tmp_path / "survey")[0]) == ["0.jpg", "1.jpg", "2.jpg"]


def test_an_archive_that_misses_a_member_is_refused(monkeypatch, tmp_path: Path) -> None:
    import app.core.archive_upload as archive_upload

    root = tmp_path / "survey"
    root.mkdir()
    for index in range(4):
        (root / f"{index}.jpg").write_bytes(b"x")
    real = archive_upload._native_tar_commands
    # tar exits 0, but the last file never reaches the archive.
    monkeypatch.setattr(
        archive_upload, "_native_tar_commands", lambda *args, **kwargs: [real(*args, **kwargs)[0][:-1]]
    )

    with pytest.raises(RuntimeError, match="does not hold exactly"):
        build_upload_package(analyze_upload_tree(root, min_same_type=2))


def _greek_folder(tmp_path: Path) -> Path:
    root = tmp_path / "survey"
    root.mkdir()
    for index in range(4):
        (root / f"α{index}.jpg").write_bytes(b"x")
    return root


def test_stop_works_inside_a_file_when_tar_exe_is_not_used(monkeypatch, tmp_path: Path) -> None:
    import app.core.archive_upload as archive_upload

    root = _greek_folder(tmp_path)
    plan = analyze_upload_tree(root, min_same_type=2)
    stop = threading.Event()
    real = archive_upload.tarfile.TarFile.gettarinfo

    def stop_once_open(*args, **kwargs):
        stop.set()  # After the check between files: only the reader can still see it.
        return real(*args, **kwargs)

    monkeypatch.setattr(archive_upload.tarfile.TarFile, "gettarinfo", stop_once_open)
    with pytest.raises(archive_upload.ArchiveCancelled):
        build_upload_package(plan, stop)
    assert [path.name for path in tmp_path.iterdir()] == ["survey"]


def test_a_file_lost_while_packing_skips_its_folder_only(monkeypatch, tmp_path: Path) -> None:
    import app.core.archive_upload as archive_upload

    root = _greek_folder(tmp_path)
    plan = analyze_upload_tree(root, min_same_type=2)
    monkeypatch.setattr(archive_upload, "_read_ahead", lambda *_args: (root / "α3.jpg").unlink())

    # RuntimeError is what the batch loop skips a folder on; an OSError would end the upload.
    with pytest.raises(RuntimeError, match="Could not create"):
        build_upload_package(plan)


# --- rsync lists --------------------------------------------------------------------

ODD_LIST_NAMES = ["#1.jpg", ";a.txt", "#sub/b.txt", "sub/#c.txt", "ok.txt", "-dash.txt"]


def _sent(tmp_path: Path, listing: Path, names: list[str]) -> tuple[list[str], list[str]]:
    """Copy with real rsync from a list: the files that arrived, and the names rsync printed for the receipt."""
    source, target = tmp_path / "source", tmp_path / "target"
    for name in names:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(name, encoding="utf-8")
    target.mkdir()
    output = subprocess.run(
        [RSYNC, "-a", "-W", "--out-format=%n", "--from0", f"--files-from={path_for_rsync(listing, RSYNC)}",
         path_for_rsync(source, RSYNC) + "/", path_for_rsync(target, RSYNC) + "/"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    arrived = sorted(path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file())
    return arrived, sorted(line for line in output.splitlines() if line and not line.endswith("/"))


@needs_rsync
def test_rsync_sends_names_that_look_like_comments(tmp_path: Path) -> None:
    listing = write_rsync_file_list(tmp_path / "list", ODD_LIST_NAMES)

    assert _sent(tmp_path, listing, ODD_LIST_NAMES) == (sorted(ODD_LIST_NAMES), sorted(ODD_LIST_NAMES))


@needs_rsync
def test_synchronise_sends_names_that_look_like_comments(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    listing = write_files_from([FileRecord(name, 1, 1.0) for name in ODD_LIST_NAMES])

    assert _sent(tmp_path, listing, ODD_LIST_NAMES)[0] == sorted(ODD_LIST_NAMES)


@needs_rsync
def test_the_loose_pass_of_a_folder_named_like_a_comment_sends_its_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    for name in ("#old/a.jpg", "#old/b.jpg", "#old/c.jpg", "#old/notes.txt", "#old/#sub/d.txt"):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("x")
    package = prepare_upload_package(
        analyze_upload_tree(source / "#old", min_same_type=2),
        build_archives=False, include_source_directory=True, write_loose_list=True,
    )
    try:
        assert _sent(tmp_path, package.loose_list, [])[0] == ["#old/#sub/d.txt", "#old/notes.txt"]
    finally:
        package.cleanup()


# --- names that differ only in capitals ------------------------------------------------


def _plan(local: list[tuple[str, int, float]], remote: list[tuple[str, int, float]], mode: str = MODE_BOTH):
    return build_sync_plan(
        {path: FileRecord(path, size, when) for path, size, when in local},
        {path: FileRecord(path, size, when) for path, size, when in remote},
        mode=mode,
    )


@pytest.mark.parametrize("mode", [MODE_BOTH, MODE_DOWNLOAD, MODE_UPLOAD])
@pytest.mark.parametrize("local_time", [500.0, 100.0, 50.0])
def test_a_file_whose_name_differs_only_in_capitals_is_one_unticked_row(mode, local_time) -> None:
    plan = _plan([("Site/photo.jpg", 9, local_time)], [("site/Photo.JPG", 5, 100.0)], mode)

    (row,) = plan.items
    assert row.status == SyncStatus.CASE_DIFFERS and not row.checked
    assert (row.local.relative_path, row.remote.relative_path) == ("Site/photo.jpg", "site/Photo.JPG")
    assert row.allowed_directions == (UPLOAD, DOWNLOAD)
    row.set_direction(DOWNLOAD)
    assert row.replaces_existing and row.replaces_newer == (local_time == 500.0)
    row.set_direction(UPLOAD)  # QRIScloud keeps both names: nothing there is replaced.
    assert not row.replaces_newer and not row.replaces_existing


def test_the_same_file_under_other_capitals_is_already_in_sync() -> None:
    plan = _plan([("site1/a.jpg", 9, 100.0)], [("Site1/a.jpg", 9, 101.0)])
    assert plan.items == [] and plan.identical_files == 1


def test_a_second_name_on_qriscloud_never_replaces_the_synchronised_file() -> None:
    plan = _plan([("a.txt", 9, 500.0)], [("a.txt", 9, 500.0), ("A.txt", 5, 100.0)])

    (row,) = plan.items
    assert (row.path, row.status, row.checked) == ("A.txt", SyncStatus.CASE_DUPLICATE, False)
    assert row.allowed_directions == (DOWNLOAD,)
    assert row.replaces_existing and row.replaces_newer
    assert plan.identical_files == 1


def test_two_names_on_qriscloud_that_are_one_file_on_windows_are_not_ticked() -> None:
    plan = _plan([], [("a.txt", 9, 500.0), ("A.txt", 5, 100.0), ("b.txt", 1, 1.0)])

    rows = {item.path: item for item in plan.items}
    assert {path for path, row in rows.items() if row.checked} == {"b.txt"}
    assert rows["a.txt"].status == rows["A.txt"].status == SyncStatus.CASE_DUPLICATE


def test_letters_windows_keeps_apart_are_not_mixed_up() -> None:
    plan = _plan([("straße.txt", 9, 100.0)], [("strasse.txt", 9, 100.0)])
    assert {item.status for item in plan.items} == {SyncStatus.LOCAL_ONLY, SyncStatus.REMOTE_ONLY}


def test_a_loose_copy_of_an_archived_file_under_other_capitals_is_not_ticked(tmp_path: Path) -> None:
    from app.core.sync_compare import scan_local_for_sync

    folder = tmp_path / "survey" / "photos"
    folder.mkdir(parents=True)
    for index in range(60):
        (folder / f"img_{index}.jpg").write_bytes(b"new")
    scan = scan_local_for_sync(tmp_path / "survey")
    remote = {"photos/IMG_1.JPG": FileRecord("photos/IMG_1.JPG", 9, 100.0)}

    rows = {item.path: item for item in build_sync_plan(scan.records, remote, scan.archives).items}
    assert rows["photos/IMG_1.JPG"].status == SyncStatus.CASE_DUPLICATE
    assert not rows["photos/IMG_1.JPG"].checked


def test_the_window_asks_for_a_decision_on_names_that_differ_in_capitals() -> None:
    from app.gui.sync_dialog import SHOW_CHECK, STATUS_HELP, SynchronizeDialog, shows

    QApplication.instance() or QApplication([])
    plan = _plan([("photo.jpg", 9, 500.0), ("a.txt", 1, 1.0)], [("Photo.JPG", 5, 100.0), ("a.txt", 1, 1.0), ("A.txt", 2, 2.0)])
    dialog = SynchronizeDialog(plan, r"C:\data", "/data/Q0101")
    try:
        assert all(shows(SHOW_CHECK, item) and STATUS_HELP[item.status] for item in plan.items)
        dialog._bulk(checked=True, all_rows=True)
        assert not any(item.checked for item in plan.items)
    finally:
        dialog.deleteLater()


# --- QRIScloud names that end in a space or "\r" -----------------------------------------


@pytest.mark.parametrize("name", ["data ", "Icon\r", " "])
def test_remote_commands_act_on_the_exact_item(name: str) -> None:
    item, root = f"/data/Q0101/sub/{name}", "/data/Q0101"

    assert build_remote_delete_command(PROFILE, [item], ssh_path="ssh.exe")[-1] == f"rm -rf -- '{item}'"
    assert f"mv -- '{item}' /data/Q0101/sub/new" in build_remote_move_command(
        PROFILE, item, "/data/Q0101/sub/new", ssh_path="ssh.exe"
    )[-1]
    for build in (build_remote_move_into_command, build_remote_copy_into_command):
        command = build(PROFILE, [item], "/data/Q0101/other", root, ssh_path="ssh.exe")[-1]
        assert f"'{item}'" in command and f"'/data/Q0101/other/{name}'" in command


def test_a_name_can_lose_its_last_space() -> None:
    command = build_remote_move_command(PROFILE, "/data/Q0101/data ", "/data/Q0101/data", ssh_path="ssh.exe")[-1]
    assert "mv -- '/data/Q0101/data ' /data/Q0101/data" in command


def test_listing_and_transfers_use_the_exact_folder() -> None:
    folder = "/data/Q0101/data "

    for build in (build_list_remote_entries_command, build_remote_manifest_command):
        assert f"'{folder}'" in build(PROFILE, folder, ssh_path="ssh.exe")[-1]
    assert remote_target(PROFILE, folder).endswith(":/data/Q0101/data /")
    assert remote_source(PROFILE, folder, is_file=True).endswith(":/data/Q0101/data ")
    cache = RemoteDirectoryCache()
    cache.put(PROFILE, "/data/Q0101/data", [])
    assert cache.get(PROFILE, folder) is None


def test_spaces_are_only_trimmed_from_a_path_someone_typed() -> None:
    from app.gui.path_bar import remote_folder_text

    QApplication.instance() or QApplication([])
    edit = QLineEdit()
    edit.setText("/data/Q0101/data /")
    assert remote_folder_text(edit) == "/data/Q0101/data "
    edit.selectAll()
    edit.insert(" /data/Q0101/data/ ")  # as typing or pasting does
    assert remote_folder_text(edit) == "/data/Q0101/data"
    edit.setText("")
    assert remote_folder_text(edit) == "/"


def test_the_folder_picker_opens_and_returns_the_exact_folder(monkeypatch) -> None:
    from app.gui import remote_browser_dialog
    from app.gui.remote_browser_dialog import RemoteBrowserDialog

    QApplication.instance() or QApplication([])
    listed: list[str] = []

    def record(_profile, path, **_kwargs):
        listed.append(path)
        raise ValueError("no network in tests")

    monkeypatch.setattr(remote_browser_dialog, "build_list_remote_entries_command", record)
    monkeypatch.setattr(remote_browser_dialog.QMessageBox, "warning", lambda *_args: None)
    dialog = RemoteBrowserDialog(PROFILE, "ssh.exe", "/data/Q0101/data ", "")
    try:
        dialog.refresh(force=True)
        assert listed and set(listed) == {"/data/Q0101/data "}
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize("side", ["right", "left"])
def test_opening_a_folder_whose_name_ends_in_a_space_never_shows_its_neighbour(monkeypatch, tmp_path, side) -> None:
    from app.core.profiles import save_profiles
    from app.gui.main_window import MainWindow

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    QApplication.instance() or QApplication([])
    save_profiles([Profile(name="A", username="me", collection_id="Q0101", remote_path="/data/Q0101")])
    window = MainWindow()
    try:
        opened: list[str] = []
        if side == "right":
            monkeypatch.setattr(window, "_refresh_remote_table", lambda force=False: None)
            window._navigate_remote_path("/data/Q0101/data ")
            crumbs = window.remote_navigation.path_bar.crumbs
        else:
            monkeypatch.setattr(window.collection_pane, "refresh", lambda force=False: None)
            window.collection_pane.navigate("/data/Q0101/data ")
            crumbs = window.collection_pane.navigation.path_bar.crumbs
        assert window._remote_pane_state(side)[0] == "/data/Q0101/data "
        crumbs.opened.connect(opened.append)
        crumbs.buttons[-1].click()
        assert opened == ["/data/Q0101/data "]
    finally:
        window.close()
