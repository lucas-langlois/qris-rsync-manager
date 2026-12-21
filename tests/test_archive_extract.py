from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app.core.archive_extract import (
    ArchiveMember,
    ArchiveStreamError,
    ArchiveStreamWriter,
    ExtractRecord,
    append_extract_records,
    build_archive_info_command,
    build_extract_command,
    choose_members,
    is_safe_member_name,
    parse_archive_info,
    parse_inventory,
    parse_tar_mtime,
    read_extract_records,
)
from app.core.profiles import Profile
from app.core.sync_compare import (
    MODE_BOTH,
    FileRecord,
    SyncStatus,
    build_sync_plan,
    scan_local_for_sync,
)
from app.gui import archive_extract as gui_extract
from app.gui.archive_extract import ArchiveExtractDialog, ArchiveExtractWorker
from app.gui.main_window import MainWindow, _app_step_progress
from app.core.remote_dirs import RemoteEntry

PROFILE = Profile(name="t", username="user", host="ssh1.qriscloud.org.au", collection_id="Q0101", remote_path="/data/Q0101")
TAR = "/data/Q0101/survey/Raw imagery/Raw imagery_jpg.tar"
NS = 1_000_000_000

INVENTORY = (
    "# QRIS Rsync Manager archive inventory v1\n"
    "# archive: Raw imagery_jpg.tar\n"
    "# types: jpg\n"
    "# files: 3\n"
    "filename\tbytes\tmodified_utc\n"
    "#1 photo.jpg\t5\t2026-12-20T09:15:54.509238+00:00\n"
    "a b.jpg\t0\t2026-12-20T09:15:54+00:00\n"
    "Icon\r\t3\t2026-12-20T09:15:54.000001+00:00\n"
)


def frame(name: str, data: bytes, mtime: str = "1797758154.5092385") -> bytes:
    return f"{len(data)}".encode() + b"\0" + mtime.encode() + b"\0" + name.encode() + b"\0" + data


# Inventory and commands ------------------------------------------------------


def test_inventory_comments_are_only_the_header_so_a_file_may_start_with_a_hash() -> None:
    members = parse_inventory("\ufeff" + INVENTORY)
    assert [member.name for member in members] == ["#1 photo.jpg", "a b.jpg", "Icon\r"]
    assert members[0].size == 5
    assert members[0].modified_ns == 1797758154 * NS + 509238000


@pytest.mark.parametrize("text", ["", "# only a header\n", "filename\tbytes\tmodified_utc\n", "a.jpg\t5\tnow\n"])
def test_an_unusable_inventory_is_refused(text: str) -> None:
    with pytest.raises(ValueError):
        parse_inventory(text)


@pytest.mark.parametrize(
    "name, safe",
    [("a.jpg", True), ("-dash.txt", True), ("[x] a.txt", True), ("../a", False), ("sub/a", False),
     ("sub\\a", False), ("C:a", False), ("..", False), (" . ", False), ("", False),
     ("CON", False), ("nul.txt", False), ("com1.jpg", False), ("console.txt", True), ("a.", False), ("a ", False)],
)
def test_only_bare_file_names_are_written(name: str, safe: bool) -> None:
    assert is_safe_member_name(name) is safe


def test_the_extract_command_reads_literal_names_from_stdin() -> None:
    command = build_extract_command(PROFILE, TAR, ssh_path="ssh")
    remote = command[-1]
    assert remote.startswith("tar -xf '/data/Q0101/survey/Raw imagery/Raw imagery_jpg.tar' --no-wildcards --null -T - ")
    assert "--to-command=" in remote and "$TAR_FILENAME" in remote
    assert "PreferredAuthentications=publickey" in " ".join(command)


@pytest.mark.parametrize("path", ["/data/Q0101/a.zip", "/home/user/a.tar", "/data/Q0101/../Q0202/a.tar", "a.tar"])
def test_commands_refuse_other_paths(path: str) -> None:
    with pytest.raises(ValueError):
        build_extract_command(PROFILE, path, ssh_path="ssh")
    with pytest.raises(ValueError):
        build_archive_info_command(PROFILE, path, ssh_path="ssh")


def test_archive_info_is_read_without_opening_the_files() -> None:
    remote = build_archive_info_command(PROFILE, TAR, ssh_path="ssh")[-1]
    assert remote.startswith("find ") and "-printf '%s\\t%b\\t%T@\\t%p\\n'" in remote
    assert "cat" not in remote and "tar" not in remote.split("-printf")[1]
    info = parse_archive_info(f"6291456\t12288\t1797758154.5\t{TAR}\n3373\t1\t1797758154.0000000000\t{TAR}.inventory.txt\n")
    assert info[TAR] == (6291456, 12288, 1797758154 * NS + 500_000_000)
    assert info[TAR + ".inventory.txt"] == (3373, 1, 1797758154 * NS)


def test_tar_mtime_is_parsed_without_a_float() -> None:
    assert parse_tar_mtime("1797758154.5092385") == 1797758154 * NS + 509238500
    assert parse_tar_mtime("1797758154") == 1797758154 * NS
    assert parse_tar_mtime("soon") is None


# Stream writer -----------------------------------------------------------------


def _members(*items: tuple[str, int]) -> list[ArchiveMember]:
    return [ArchiveMember(name, size, 1797758154 * NS) for name, size in items]


def test_one_byte_chunks_write_files_with_their_time(tmp_path) -> None:
    wanted = _members(("a b.jpg", 5), ("empty.txt", 0), ("Icon\r", 3))
    got: list[str] = []
    writer = ArchiveStreamWriter(tmp_path, wanted, lambda member: got.append(member.name))
    stream = frame("a b.jpg", b"hello") + frame("empty.txt", b"") + frame("Icon\r", b"\0\1\2")
    for index in range(len(stream)):
        writer.feed(stream[index : index + 1])
    assert writer.finish() == []
    assert got == ["a b.jpg", "empty.txt", "Icon\r"]
    assert (tmp_path / "a b.jpg").read_bytes() == b"hello"
    assert (tmp_path / "empty.txt").read_bytes() == b""
    # Windows cannot hold \r in a name: MSYS2's private-use mapping, as rsync uses.
    assert (tmp_path / "Icon\uf00d").read_bytes() == b"\0\1\2"
    assert (tmp_path / "a b.jpg").stat().st_mtime_ns // 1000 == (1797758154 * NS + 509238500) // 1000
    assert not any((tmp_path / ".qris-receipts" / "incoming").iterdir())


@pytest.mark.parametrize(
    "stream, message",
    [
        (frame("other.jpg", b"hi"), "not asked for"),
        (frame("../a.jpg", b"hi"), "not asked for"),
        (frame("a.jpg", b"toolong"), "inventory says"),
        (b"x" * 9000, "too long"),
    ],
)
def test_an_unexpected_stream_stops_without_writing(tmp_path, stream: bytes, message: str) -> None:
    writer = ArchiveStreamWriter(tmp_path, _members(("a.jpg", 2), ("../a.jpg", 2)))
    with pytest.raises(ArchiveStreamError, match=message):
        writer.feed(stream)
    assert not (tmp_path / "other.jpg").exists() and not (tmp_path / "a.jpg").exists()


def test_a_stream_cut_mid_file_leaves_no_partial_file(tmp_path) -> None:
    writer = ArchiveStreamWriter(tmp_path, _members(("a.jpg", 5), ("b.jpg", 2)))
    writer.feed(frame("b.jpg", b"ok") + frame("a.jpg", b"hello")[:-2])
    with pytest.raises(ArchiveStreamError, match="middle of a.jpg"):
        writer.finish()
    assert (tmp_path / "b.jpg").read_bytes() == b"ok"
    assert not (tmp_path / "a.jpg").exists()
    assert not any((tmp_path / ".qris-receipts" / "incoming").iterdir())


def test_members_that_never_arrive_are_reported(tmp_path) -> None:
    writer = ArchiveStreamWriter(tmp_path, _members(("a.jpg", 2), ("b.jpg", 2)))
    writer.feed(frame("a.jpg", b"ok"))
    assert [member.name for member in writer.finish()] == ["b.jpg"]


def test_a_local_file_is_skipped_when_the_same_and_kept_when_different(tmp_path) -> None:
    same, different, new = _members(("same.jpg", 2), ("different.jpg", 2), ("new.jpg", 2))
    (tmp_path / "same.jpg").write_bytes(b"ok")
    os.utime(tmp_path / "same.jpg", ns=(same.modified_ns + NS, same.modified_ns + NS))  # exFAT-style rounding
    (tmp_path / "different.jpg").write_bytes(b"mine!")
    choice = choose_members(tmp_path, [same, different, new])
    assert choice.already_here == [same] and choice.kept_local == [different] and choice.to_get == [new]


# Synchronise after getting files from an archive -------------------------------------


def _record(path: str, size: int, seconds: int) -> FileRecord:
    return FileRecord(path, size, float(seconds))


def test_extracted_files_are_not_sent_back_while_their_archive_is_on_qriscloud() -> None:
    local = {"raw/a.jpg": _record("raw/a.jpg", 5, 100), "raw/b.jpg": _record("raw/b.jpg", 7, 300)}
    remote = {
        "raw/raw_jpg.tar": _record("raw/raw_jpg.tar", 9000, 100),
        "raw/raw_jpg.tar.inventory.txt": _record("raw/raw_jpg.tar.inventory.txt", 90, 100),
    }
    extracted = {
        "raw/a.jpg": ExtractRecord("raw/raw_jpg.tar", "a.jpg", 5, 100 * NS, 90, 100 * NS),
        # Edited since: sent as a new file.
        "raw/b.jpg": ExtractRecord("raw/raw_jpg.tar", "b.jpg", 7, 200 * NS, 90, 100 * NS),
    }
    plan = build_sync_plan(local, remote, mode=MODE_BOTH, extracted=extracted)
    rows = {item.path: item for item in plan.items}
    assert plan.from_archive_files == 1
    assert "raw/a.jpg" not in rows
    assert rows["raw/b.jpg"].status == SyncStatus.LOCAL_ONLY and rows["raw/b.jpg"].checked
    # Once the archive is gone from QRIScloud, the file is the only copy: send it.
    plan = build_sync_plan(local, {}, mode=MODE_BOTH, extracted=extracted)
    assert {item.path for item in plan.items} == {"raw/a.jpg", "raw/b.jpg"}
    # An archive replaced under the same name is not the one the file came from.
    replaced = dict(remote, **{"raw/raw_jpg.tar.inventory.txt": _record("raw/raw_jpg.tar.inventory.txt", 60, 500)})
    plan = build_sync_plan(local, replaced, mode=MODE_BOTH, extracted=extracted)
    assert plan.from_archive_files == 0 and "raw/a.jpg" in {item.path for item in plan.items}


def test_many_extracted_files_are_not_packed_into_a_smaller_archive(tmp_path) -> None:
    folder = tmp_path / "raw"
    folder.mkdir()
    members = []
    for index in range(60):
        path = folder / f"p{index:02d}.jpg"
        path.write_bytes(b"x" * 10)
        stamp = 1797758154 * NS
        os.utime(path, ns=(stamp, stamp))
        members.append(ArchiveMember(path.name, 10, stamp))
    append_extract_records(folder, "raw_jpg.tar", members[:30], 99_999, 100 * NS)
    append_extract_records(folder, "raw_jpg.tar", members[30:], 99_999, 100 * NS)
    assert len(read_extract_records(folder)) == 60
    scan = scan_local_for_sync(tmp_path)
    assert scan.extracted["raw/p00.jpg"] == ExtractRecord(
        "raw/raw_jpg.tar", "p00.jpg", 10, 1797758154 * NS, 99_999, 100 * NS
    )
    remote = {
        "raw/raw_jpg.tar": _record("raw/raw_jpg.tar", 10_000_000, 100),
        "raw/raw_jpg.tar.inventory.txt": _record("raw/raw_jpg.tar.inventory.txt", 99_999, 100),
    }
    without = build_sync_plan(scan.records, remote, scan.archives, mode=MODE_BOTH)
    assert [item.status for item in without.items] == [SyncStatus.ARCHIVE_SHRUNK]
    plan = build_sync_plan(scan.records, remote, scan.archives, mode=MODE_BOTH, extracted=scan.extracted)
    assert plan.items == [] and plan.from_archive_files == 60


# Worker ------------------------------------------------------------------------------


class _FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes = b"", code: int = 0) -> None:
        self.stdin = io.BytesIO()
        self.stdin.close = lambda: None
        self.stdout = io.BufferedReader(io.BytesIO(stdout))
        self.stderr = io.BytesIO(stderr)
        self.returncode = code

    def poll(self):
        return self.returncode

    def wait(self):
        return self.returncode

    def kill(self):
        pass


def _run_worker(monkeypatch, tmp_path, members, process: _FakeProcess):
    monkeypatch.setattr(gui_extract.subprocess, "Popen", lambda *_a, **_k: process)
    worker = ArchiveExtractWorker(PROFILE, TAR, members, tmp_path, ssh_path="ssh")
    lines: list[str] = []
    codes: list[int] = []
    worker.output.connect(lines.append)
    worker.finished.connect(codes.append)
    worker.run()
    return codes[0], "".join(lines), process


def test_the_worker_gets_files_and_records_them(monkeypatch, tmp_path) -> None:
    members = _members(("a.jpg", 2), ("b.jpg", 3))
    code, log, process = _run_worker(monkeypatch, tmp_path, members, _FakeProcess(frame("a.jpg", b"ok") + frame("b.jpg", b"abc")))
    assert code == 0, log
    assert process.stdin.getvalue() == b"a.jpg\0b.jpg\0"
    assert [record.name for record in read_extract_records(tmp_path)] == ["a.jpg", "b.jpg"]
    assert "Getting files from the archive: 2 of 2 files, 100%" in log
    assert not (tmp_path / ".qris-receipts" / "incoming").exists()


def test_a_missing_member_and_tar_error_end_with_code_23(monkeypatch, tmp_path) -> None:
    members = _members(("a.jpg", 2), ("gone.jpg", 3))
    process = _FakeProcess(frame("a.jpg", b"ok"), b"tar: gone.jpg: Not found in archive\n", code=2)
    code, log, _ = _run_worker(monkeypatch, tmp_path, members, process)
    assert code == 23
    assert "Not found in the archive: gone.jpg" in log and "Got 1 of 2" in log
    assert [record.name for record in read_extract_records(tmp_path)] == ["a.jpg"]


def test_a_cut_connection_keeps_finished_files(monkeypatch, tmp_path) -> None:
    members = _members(("a.jpg", 2), ("b.jpg", 30))
    process = _FakeProcess(frame("a.jpg", b"ok") + frame("b.jpg", b"x" * 30)[:-5], code=1)
    code, log, _ = _run_worker(monkeypatch, tmp_path, members, process)
    assert code == 1 and "middle of b.jpg" in log
    assert (tmp_path / "a.jpg").exists() and not (tmp_path / "b.jpg").exists()
    assert [record.name for record in read_extract_records(tmp_path)] == ["a.jpg"]


def test_a_different_local_file_is_never_replaced(monkeypatch, tmp_path) -> None:
    (tmp_path / "a.jpg").write_bytes(b"mine")
    code, log, process = _run_worker(monkeypatch, tmp_path, _members(("a.jpg", 2)), _FakeProcess(b""))
    assert code == 23 and "Kept your copy" in log
    assert (tmp_path / "a.jpg").read_bytes() == b"mine"


def test_the_activity_panel_shows_the_progress() -> None:
    assert _app_step_progress("Getting files from the archive: 7 of 61 files, 42%\n") == (
        42, "Getting files from the archive: 7 of 61", True
    )


# Window ----------------------------------------------------------------------------


def test_the_dialog_ticks_shown_files_and_names_the_button() -> None:
    QApplication.instance() or QApplication([])
    members = _members(("raw_001.jpg", 10), ("raw_002.jpg", 10), ("notes.jpg", 10))
    dialog = ArchiveExtractDialog(TAR, members, Path("C:/data/raw"))
    assert not dialog.get_button.isEnabled()
    dialog.filter_edit.setText("RAW_")
    assert dialog.model.rowCount() == 2
    dialog.tick_shown_button.click()
    assert [member.name for member in dialog.chosen()] == ["raw_001.jpg", "raw_002.jpg"]
    assert dialog.get_button.text() == "Get 2 file(s)"
    dialog.tick_all_button.click()
    assert dialog.get_button.text() == "Unpack all files"


def _window(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    QApplication.instance() or QApplication([])
    window = MainWindow()
    started: list[tuple[object, str, dict]] = []
    monkeypatch.setattr(window, "_start_worker", lambda worker, label, **kwargs: started.append((worker, label, kwargs)))
    monkeypatch.setattr(window, "_get_session_passphrase", lambda _profile: "")
    monkeypatch.setattr(window, "_profile_errors", lambda *_a, **_k: [])
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: QMessageBox.Ok)
    window.local_folder_edit.setText(str(tmp_path))
    window.remote_path_edit.setText("/data/Q0101/survey")
    return window, started


def _select(monkeypatch, window, entry: RemoteEntry) -> None:
    monkeypatch.setattr(window, "_selected_remote_entries", lambda: [entry])


def test_the_archive_goes_into_the_matching_local_subfolder(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    entry = RemoteEntry("f", "Raw imagery_jpg.tar", 9000, "", TAR, blocks=20)
    _select(monkeypatch, window, entry)
    assert window._archive_destination(entry) == tmp_path / "Raw imagery"
    window._get_from_archive()
    worker, label, kwargs = started[-1]
    assert label == "Read archive list" and worker.tar_path == TAR
    worker.members = _members(("a.jpg", 2))
    worker.inventory_version = (90, 5 * NS)
    monkeypatch.setattr(ArchiveExtractDialog, "exec", lambda self: (self._tick(True, False), QDialog.Accepted)[1])
    kwargs["after_finish"](worker, 0)
    worker, label, kwargs = started[-1]
    assert isinstance(worker, ArchiveExtractWorker) and label == "Download from archive"
    assert worker.destination == tmp_path / "Raw imagery" and [m.name for m in worker.members] == ["a.jpg"]
    assert kwargs["show_result"] and kwargs["run_again"] is not None
    assert worker.inventory_version == (90, 5 * NS)


def test_an_archive_on_tape_offers_a_recall_instead(monkeypatch, tmp_path) -> None:
    window, started = _window(monkeypatch, tmp_path)
    entry = RemoteEntry("f", "Raw imagery_jpg.tar", 9_000_000, "", TAR, blocks=1)
    _select(monkeypatch, window, entry)
    recalled: list = []
    monkeypatch.setattr(window, "_recall_archive", lambda _profile, files: recalled.append(files))
    window._get_from_archive()
    # The check runs first in every case, so an inventory on tape joins the same recall.
    worker, label, kwargs = started[-1]
    assert label == "Read archive list"
    worker.on_tape = [(TAR, 9_000_000, 1), (TAR + ".inventory.txt", 90_000, 1)]
    kwargs["after_finish"](worker, 0)
    assert recalled == [[(TAR, 9_000_000, 1), (TAR + ".inventory.txt", 90_000, 1)]]
    assert len(started) == 1


def test_only_a_single_tar_opens_and_stop_reaches_the_worker(monkeypatch, tmp_path) -> None:
    window, _started = _window(monkeypatch, tmp_path)
    _select(monkeypatch, window, RemoteEntry("f", "a.jpg", 9, "", "/data/Q0101/survey/a.jpg"))
    assert window._selected_archive_entry() is None
    worker = ArchiveExtractWorker(PROFILE, TAR, [], tmp_path, ssh_path="ssh")
    window.current_worker = worker
    window._cancel_current()
    assert worker._cancelled.is_set()
    window.current_worker = None


def test_a_refused_key_is_not_tried_on_the_other_host(monkeypatch, tmp_path) -> None:
    calls: list[int] = []

    def popen(*_a, **_k):
        calls.append(1)
        return _FakeProcess(b"", b"user@ssh1: Permission denied (publickey).\n", code=255)

    monkeypatch.setattr(gui_extract.subprocess, "Popen", popen)
    worker = ArchiveExtractWorker(PROFILE, TAR, _members(("a.jpg", 2)), tmp_path, ssh_path="ssh")
    codes: list[int] = []
    worker.finished.connect(codes.append)
    worker.run()
    assert codes == [255] and len(calls) == 1


def test_a_name_that_appears_during_the_run_is_kept_with_a_clear_message(tmp_path) -> None:
    writer = ArchiveStreamWriter(tmp_path, _members(("a.jpg", 2)))
    (tmp_path / "a.jpg").write_bytes(b"mine")
    with pytest.raises(ArchiveStreamError, match="already here"):
        writer.feed(frame("a.jpg", b"ok"))
    assert (tmp_path / "a.jpg").read_bytes() == b"mine"


MSYS_BASH = Path(r"C:\msys64\usr\bin\bash.exe")


@pytest.mark.skipif(not MSYS_BASH.exists(), reason="MSYS2 is not installed")
def test_the_remote_command_works_with_real_gnu_tar(tmp_path) -> None:
    import subprocess
    import tarfile

    from app.core.paths import windows_path_to_msys

    source = tmp_path / "source"
    source.mkdir()
    names = ["-dash.txt", "[x] a.txt", "#1 $x.txt", "it's.txt", "café 日本.txt", "skip.txt", "empty.txt"]
    for index, name in enumerate(names):
        (source / name).write_bytes(os.urandom(index * 1000))
    archive = tmp_path / "raw_txt.tar"
    with tarfile.open(archive, "w", format=tarfile.PAX_FORMAT) as tar:
        for name in names:
            tar.add(source / name, arcname=name)
    remote = build_extract_command(PROFILE, TAR, ssh_path="ssh")[-1]
    quoted = "'/data/Q0101/survey/Raw imagery/Raw imagery_jpg.tar'"
    assert quoted in remote
    remote = remote.replace(quoted, "'" + windows_path_to_msys(archive) + "'")
    wanted = [ArchiveMember(name, (source / name).stat().st_size, 0) for name in names if name != "skip.txt"]
    result = subprocess.run(
        [str(MSYS_BASH), "-c", remote], input=b"".join(m.name.encode() + b"\0" for m in wanted),
        capture_output=True, timeout=60,
        # Started from PowerShell, bash would otherwise find Windows' own tar.exe first.
        env={**os.environ, "PATH": str(MSYS_BASH.parent) + os.pathsep + os.environ["PATH"]},
    )
    assert result.returncode == 0, result.stderr
    out = tmp_path / "out"
    writer = ArchiveStreamWriter(out, wanted)
    writer.feed(result.stdout)
    assert writer.finish() == []
    for member in wanted:
        assert (out / member.name).read_bytes() == (source / member.name).read_bytes()
        assert abs((out / member.name).stat().st_mtime - (source / member.name).stat().st_mtime) < 1
    assert not (out / "skip.txt").exists()
