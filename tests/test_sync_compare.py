from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from app.core.profiles import Profile
from app.core.sync_compare import (
    FileRecord,
    ManifestScanProgress,
    RemoteManifestCollector,
    build_remote_manifest_command,
    compare_manifests,
    files_from_argument,
    parse_remote_manifest,
    parse_remote_manifest_line,
    scan_local_manifest,
    split_manifest_lines,
    write_files_from,
)


def test_compare_manifests_selects_missing_and_changed() -> None:
    local = {
        "same.txt": FileRecord("same.txt", 10, 100.0),
        "missing.txt": FileRecord("missing.txt", 20, 100.0),
        "changed.txt": FileRecord("changed.txt", 30, 100.0),
    }
    remote = {
        "same.txt": FileRecord("same.txt", 10, 101.0),
        "changed.txt": FileRecord("changed.txt", 31, 100.0),
    }

    selection = compare_manifests(local, remote)

    assert [item.relative_path for item in selection.missing] == ["missing.txt"]
    assert [item.relative_path for item in selection.changed] == ["changed.txt"]


def test_parse_remote_manifest() -> None:
    output = "a.txt\t10\t100.5\nfolder/b.txt\t20\t101.0\n"

    records = parse_remote_manifest(output)

    assert records["a.txt"].size == 10
    assert records["folder/b.txt"].modified_timestamp == 101.0


def test_scan_local_manifest_uses_relative_posix_paths(tmp_path: Path) -> None:
    nested = tmp_path / "Folder With Spaces"
    nested.mkdir()
    file_path = nested / "a.txt"
    file_path.write_text("hello", encoding="utf-8")

    records = scan_local_manifest(tmp_path)

    assert "Folder With Spaces/a.txt" in records
    assert records["Folder With Spaces/a.txt"].size == 5


def test_scan_local_manifest_reports_progress_and_returns_partial_manifest_when_cancelled(tmp_path: Path) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    cancelled = threading.Event()
    updates: list[ManifestScanProgress] = []

    def on_progress(progress: ManifestScanProgress) -> None:
        updates.append(progress)
        cancelled.set()

    records = scan_local_manifest(tmp_path, cancel_event=cancelled, progress_callback=on_progress)

    assert len(records) == 1
    assert updates
    assert updates[-1].files_scanned == 1
    assert updates[-1].cancelled


def test_scan_local_manifest_does_not_follow_directory_symlink(tmp_path: Path) -> None:
    external = tmp_path.with_name(f"{tmp_path.name}-external")
    external.mkdir()
    (external / "outside.txt").write_text("outside", encoding="utf-8")
    linked = tmp_path / "linked"
    try:
        os.symlink(external, linked, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Directory symlinks are unavailable: {exc}")
    (tmp_path / "inside.txt").write_text("inside", encoding="utf-8")

    records = scan_local_manifest(tmp_path)

    assert set(records) == {"inside.txt"}


def test_incremental_remote_manifest_collector_ignores_malformed_lines() -> None:
    collector = RemoteManifestCollector()

    assert collector.feed_line("a.txt\t10\t100.5\n") == FileRecord("a.txt", 10, 100.5)
    assert collector.feed_line("** WARNING: banner\n") is None
    assert collector.feed_line("not a manifest row\n") is None
    assert collector.feed_line("bad-size.txt\tnope\t101\n") is None
    collector.feed_line("nested/b.txt\t20\t102.0\n")

    assert set(collector.records) == {"a.txt", "nested/b.txt"}
    assert collector.malformed_line_count == 2


def test_parse_remote_manifest_line_matches_bulk_parser() -> None:
    line = "folder/a.txt\t12\t123.25\n"

    record = parse_remote_manifest_line(line)

    assert record == FileRecord("folder/a.txt", 12, 123.25)
    assert parse_remote_manifest(line) == {"folder/a.txt": record}


def test_write_files_from_and_argument(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    file_list = write_files_from([FileRecord("a.txt", 1, 1.0)], "test")

    assert file_list.read_bytes() == b"a.txt\0"
    assert files_from_argument(file_list, r"C:\msys64\usr\bin\rsync.exe").startswith("--files-from=/")


def test_mac_icon_files_with_a_carriage_return_match_the_windows_copy(tmp_path: Path, monkeypatch) -> None:
    # Live case: Mac Finder "Icon\r" files. MSYS2 rsync stores them on Windows
    # as "Icon\uf00d"; QRIScloud lists them with the real carriage return.
    output = (
        "part 1/Icon\r\t0\t1594594705.0000000000\n"
        "part 1/a\tb.txt\t5\t10.0\n"
        "** WARNING: connection is not using a post-quantum key exchange algorithm.\r\n"
    )
    collector = RemoteManifestCollector()
    for line in split_manifest_lines(output):
        collector.feed_line(line)

    assert collector.malformed_line_count == 0
    # A tab is forbidden on Windows too, so it maps the same way.
    assert set(collector.records) == {"part 1/Icon\uf00d", "part 1/a\uf009b.txt"}

    local = {"part 1/Icon\uf00d": FileRecord("part 1/Icon\uf00d", 0, 1594594705.0)}
    selection = compare_manifests(local, collector.records)
    assert not selection.missing and not selection.changed

    # File lists hand rsync the real name, NUL-separated so the \r survives.
    monkeypatch.setenv("APPDATA", str(tmp_path))
    file_list = write_files_from([local["part 1/Icon\uf00d"]], "icon")
    assert file_list.read_bytes() == b"part 1/Icon\r\0"


def test_build_remote_manifest_command_is_read_only() -> None:
    profile = Profile(username="user", host="ssh1.qriscloud.org.au")

    command = build_remote_manifest_command(profile, "/data/Q8940", ssh_path="ssh.exe")

    assert "user@ssh1.qriscloud.org.au" in command
    assert "find . " in command[-1] and "-type f" in command[-1]
    # Skip the unreadable collection-root metadata folder and the app's receipts.
    assert "-path ./.afm" in command[-1] and "-name .qris-receipts" in command[-1] and "-prune" in command[-1]
    assert "rm " not in command[-1]


def test_openssh_post_quantum_notice_is_not_a_malformed_manifest_line() -> None:
    collector = RemoteManifestCollector()
    for line in (
        "** WARNING: connection is not using a post-quantum key exchange algorithm.\n",
        '** This session may be vulnerable to "store now, decrypt later" attacks.\n',
        "** The server may need to be upgraded. See https://openssh.com/pq.html\n",
        "a.txt\t1\t10.0\n",
    ):
        collector.feed_line(line)

    assert collector.malformed_line_count == 0
    assert list(collector.records) == ["a.txt"]


def test_malformed_manifest_lines_are_kept_as_examples() -> None:
    collector = RemoteManifestCollector()
    collector.feed_line("find: './locked': Permission denied\n")

    assert collector.malformed_line_count == 1
    assert collector.malformed_examples == ["find: './locked': Permission denied"]
