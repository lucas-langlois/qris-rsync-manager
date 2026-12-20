from __future__ import annotations

from pathlib import Path

import pytest

from app.core.archive_upload import UploadPackage, analyze_upload_tree
from app.core.profiles import Profile
from app.core.ssh_test import CommandResult
from app.gui.main_window import PackagedUploadWorker


def _plan(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "one.jpg").write_bytes(b"123")
    (source / "two.jpg").write_bytes(b"456")
    return analyze_upload_tree(source, min_same_type=1)


def test_packaged_worker_uploads_loose_tree_then_archive_payload_and_cleans_up(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    profile = Profile(
        name="Q0101",
        username="user",
        host="ssh1.qriscloud.org.au",
        remote_path="/data/Q0101",
        rsync_path=r"C:\msys64\usr\bin\rsync.exe",
    )
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False, ssh_path="ssh.exe")
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    commands: list[list[str]] = []

    def run(command, *_args, **_kwargs) -> int:
        commands.append(command)
        return 0

    monkeypatch.setattr(worker.runner, "run", run)
    results: list[int] = []
    worker.finished.connect(results.append)

    worker.run()

    assert results == [0]
    assert len(commands) == 2
    # The loose pass is an exact list: rsync never walks the archived files.
    assert any(part.startswith("--files-from=") for part in commands[0])
    assert not any(part.startswith("--exclude-from=") for part in commands[0])
    assert not any(part.startswith("--files-from=") for part in commands[1])
    assert not list(tmp_path.glob(".source.qris-upload-*"))


def test_packaged_worker_stops_after_loose_upload_failure_before_building_archives(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False)
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    commands: list[list[str]] = []
    monkeypatch.setattr(worker.runner, "run", lambda command, *_args, **_kwargs: commands.append(command) or 11)
    results: list[int] = []
    worker.finished.connect(results.append)

    worker.run()

    assert results == [11]
    assert len(commands) == 1
    # No archive was built, and the exclusion list was removed.
    assert not list(tmp_path.glob(".source.qris-upload-*"))


def test_vanished_loose_files_still_let_the_archives_go_up(monkeypatch, tmp_path: Path) -> None:
    # rsync 24 is normal on a share people are working in.
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False)
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    codes = iter([24, 0])
    commands: list[list[str]] = []
    monkeypatch.setattr(worker.runner, "run", lambda command, *_a, **_k: commands.append(command) or next(codes))
    results: list[int] = []
    worker.finished.connect(results.append)

    worker.run()

    assert results == [24]
    assert len(commands) == 2 and "--ignore-times" in commands[1]
    assert not list(tmp_path.glob(".source.qris-upload-*"))


def test_packaged_worker_preserves_source_folder_for_both_upload_phases(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    profile = Profile(
        name="Q0101",
        username="user",
        host="ssh1.qriscloud.org.au",
        rsync_path=r"C:\msys64\usr\bin\rsync.exe",
    )
    worker = PackagedUploadWorker(
        profile,
        plan,
        "/data/Q0101",
        dry_run=False,
        ssh_path="ssh.exe",
        include_source_directory=True,
    )
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    commands: list[list[str]] = []
    monkeypatch.setattr(worker.runner, "run", lambda command, *_args, **_kwargs: commands.append(command) or 0)

    worker.run()

    assert len(commands) == 2
    # Listed names start with "source/", so rsync is given the parent folder.
    assert commands[0][-2].rstrip("/").endswith(tmp_path.name)
    assert any(part.startswith("--files-from=") for part in commands[0])
    assert commands[0][-1] == "user@ssh1.qriscloud.org.au:/data/Q0101/"
    assert commands[1][-1] == "user@ssh1.qriscloud.org.au:/data/Q0101/source/"


def test_packaging_failure_is_written_to_its_own_log(monkeypatch, tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False)
    log_file = tmp_path / "packaged_failure.log"
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    monkeypatch.setattr("app.gui.main_window.new_log_file", lambda _prefix: log_file)
    monkeypatch.setattr(
        "app.gui.main_window.prepare_upload_package",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError("inventory path failed")),
    )
    results: list[int] = []
    worker.finished.connect(results.append)

    worker.run()

    assert results == [1]
    assert "Packaged upload failed: inventory path failed" in log_file.read_text(encoding="utf-8")


def test_packaged_worker_rechecks_host_and_plan_before_forced_payload_upload(monkeypatch, tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False, include_source_directory=True)
    work_dir = tmp_path / "work"
    payload_dir = work_dir / "payload"
    payload_dir.mkdir(parents=True)
    exclude_file = work_dir / "exclude"
    exclude_file.write_text("/source/one.jpg\n", encoding="utf-8")
    package = UploadPackage(work_dir, payload_dir, exclude_file, 1, 1)
    calls: list[dict[str, object]] = []
    hosts: list[object] = []

    def prepare(_plan, **kwargs):
        assert len(hosts) == (1 if not calls else 2)
        calls.append(kwargs)
        return package

    monkeypatch.setattr(
        "app.gui.main_window.prepare_upload_package",
        prepare,
    )
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: hosts.append(object()) or profile)
    commands: list[list[str]] = []
    monkeypatch.setattr(worker.runner, "run", lambda command, *_args, **_kwargs: commands.append(command) or 0)

    worker.run()

    # First the exclusion list only, then one archive batch.
    assert [call["build_archives"] for call in calls] == [False, True]
    for call in calls:
        assert call["cancel_event"] is worker._cancelled
        assert callable(call["progress_callback"])
        assert call["include_source_directory"] is True
    assert calls[1]["work_parent"] is not None
    assert len(hosts) == 3
    assert len(commands) == 2
    assert "--ignore-times" in commands[1]
    assert commands[1][-1] == "user@host:/data/Q0101/source/"


def test_packaged_dry_run_does_not_build_or_transfer_tar_payload(monkeypatch, tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=True)
    work_dir = tmp_path / "dry-work"
    payload_dir = work_dir / "payload"
    payload_dir.mkdir(parents=True)
    exclude_file = work_dir / "exclude"
    exclude_file.write_text("/one.jpg\n", encoding="utf-8")
    package = UploadPackage(work_dir, payload_dir, exclude_file, 1, 1)
    prep_kwargs: dict[str, object] = {}
    monkeypatch.setattr(
        "app.gui.main_window.prepare_upload_package",
        lambda _plan, **kwargs: prep_kwargs.update(kwargs) or package,
    )
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    commands: list[list[str]] = []
    monkeypatch.setattr(worker.runner, "run", lambda command, *_args, **_kwargs: commands.append(command) or 0)
    output: list[str] = []
    worker.output.connect(output.append)

    worker.run()

    assert prep_kwargs["build_archives"] is False
    assert len(commands) == 1
    assert "--dry-run" in commands[0]
    assert any("Would create and upload" in message for message in output)


def test_packaged_worker_retries_payload_with_delta_resume_and_cleans_after_success(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    first = Profile(
        name="Q0101",
        username="user",
        host="ssh1.qriscloud.org.au",
        rsync_path="rsync.exe",
    )
    second = Profile(
        name="Q0101",
        username="user",
        host="ssh2.qriscloud.org.au",
        rsync_path="rsync.exe",
    )
    worker = PackagedUploadWorker(first, plan, "/data/Q0101", dry_run=False)
    worker.RETRY_DELAYS_SECONDS = (0,)
    available = iter((first, first, first, second))
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: next(available))
    commands: list[list[str]] = []
    results_to_return = iter((0, 10, 0))

    def run(command, *_args, **_kwargs) -> int:
        commands.append(command)
        return next(results_to_return)

    monkeypatch.setattr(worker.runner, "run", run)
    results: list[int] = []
    output: list[str] = []
    worker.finished.connect(results.append)
    worker.output.connect(output.append)

    worker.run()

    assert results == [0]
    assert len(commands) == 3
    assert "-W" in commands[1]
    assert "--no-whole-file" not in commands[1]
    assert "-W" not in commands[2]
    assert "--no-whole-file" in commands[2]
    assert commands[2][-1].startswith("user@ssh2.qriscloud.org.au:")
    assert any("partial transfer was kept" in message for message in output)
    assert not list(tmp_path.glob(".source.qris-upload-*"))


def test_packaged_worker_deletes_failed_batch_after_retry_exhaustion(monkeypatch, tmp_path: Path) -> None:
    # Nothing reuses a failed batch, and a hidden leftover fills shared drives.
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False)
    worker.RETRY_DELAYS_SECONDS = (0, 0)
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    results_to_return = iter((0, 10, 12, 30))
    monkeypatch.setattr(worker.runner, "run", lambda *_args, **_kwargs: next(results_to_return))
    results: list[int] = []
    output: list[str] = []
    worker.finished.connect(results.append)
    worker.output.connect(output.append)

    worker.run()

    assert results == [30]
    assert list(tmp_path.glob(".source.qris-upload-*")) == []
    assert any("automatic retry attempts have been used" in message for message in output)
    assert any("temporary archives were deleted" in message for message in output)


def test_packaged_worker_cancellation_during_recovery_cleans_package(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False)
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    call_count = 0

    def run(*_args, **_kwargs) -> int:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return 0
        worker._cancelled.set()
        return 10

    monkeypatch.setattr(worker.runner, "run", run)
    results: list[int] = []
    worker.finished.connect(results.append)

    worker.run()

    assert results == [130]
    assert not list(tmp_path.glob(".source.qris-upload-*"))


def test_packaged_retry_prefers_the_other_qriscloud_host(monkeypatch, tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    profile = Profile(
        name="Q0101",
        username="user",
        host="ssh1.qriscloud.org.au",
        rsync_path="rsync.exe",
    )
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False)
    attempted_hosts: list[str] = []

    def ssh_test(attempt, **_kwargs):
        attempted_hosts.append(attempt.host)
        return type("Result", (), {"returncode": 0, "output": ""})()

    monkeypatch.setattr("app.gui.main_window.run_ssh_test", ssh_test)

    selected = worker._available_profile(avoid_host="ssh1.qriscloud.org.au")

    assert selected is not None
    assert selected.host == "ssh2.qriscloud.org.au"
    assert attempted_hosts == ["ssh2.qriscloud.org.au"]


@pytest.mark.parametrize("failure", [
    CommandResult(124, "SSH test timed out after 30 seconds."),
    CommandResult(255, "ssh: connect to host host port 22: Connection refused"),
])
def test_recovery_continues_after_transient_host_check_failure(monkeypatch, tmp_path: Path, failure) -> None:
    profile = Profile(name="test", username="user", host="host")
    worker = PackagedUploadWorker(profile, _plan(tmp_path), "/data/Q0101", dry_run=False)
    checks = iter([CommandResult(0, "OK"), failure, CommandResult(0, "OK")])
    monkeypatch.setattr("app.gui.main_window.run_ssh_test", lambda *_args, **_kwargs: next(checks))
    codes = iter([10, 0])
    monkeypatch.setattr(worker, "_run_command", lambda *_args: next(codes))
    delays = []
    monkeypatch.setattr(worker._cancelled, "wait", lambda delay: delays.append(delay) or False)
    resume_flags = []

    result = worker._run_transfer_with_retries(
        lambda _profile, retry: resume_flags.append(retry) or ["rsync"], tmp_path / "unused.log", "Upload",
    )

    assert result == 0
    assert delays == [10, 30]
    assert resume_flags == [False, True]


@pytest.mark.parametrize("failure", [
    CommandResult(255, "Permission denied (publickey)."),
    CommandResult(255, "Unknown SSH failure"),
    CommandResult(127, "SSH executable was not found"),
])
def test_recovery_does_not_retry_non_network_host_failure(monkeypatch, tmp_path: Path, failure) -> None:
    profile = Profile(name="test", username="user", host="host")
    worker = PackagedUploadWorker(profile, _plan(tmp_path), "/data/Q0101", dry_run=False)
    checks = iter([CommandResult(0, "OK"), failure])
    monkeypatch.setattr("app.gui.main_window.run_ssh_test", lambda *_args, **_kwargs: next(checks))
    monkeypatch.setattr(worker, "_run_command", lambda *_args: 10)
    delays = []
    monkeypatch.setattr(worker._cancelled, "wait", lambda delay: delays.append(delay) or False)

    assert worker._run_transfer_with_retries(lambda *_args: ["rsync"], tmp_path / "unused.log", "Upload") == 10
    assert delays == [10]


@pytest.mark.parametrize("cancel_during_wait", [False, True])
def test_repeated_host_timeouts_are_bounded_and_cancellable(monkeypatch, tmp_path: Path, cancel_during_wait) -> None:
    profile = Profile(name="test", username="user", host="host")
    worker = PackagedUploadWorker(profile, _plan(tmp_path), "/data/Q0101", dry_run=False)
    checks = []

    def ssh_test(*_args, **_kwargs):
        checks.append(True)
        return CommandResult(0, "OK") if len(checks) == 1 else CommandResult(124, "Timed out")

    monkeypatch.setattr("app.gui.main_window.run_ssh_test", ssh_test)
    monkeypatch.setattr(worker, "_run_command", lambda *_args: 10)
    delays = []

    def wait(delay):
        delays.append(delay)
        if cancel_during_wait and len(delays) == 2:
            worker._cancelled.set()
            return True
        return False

    monkeypatch.setattr(worker._cancelled, "wait", wait)

    result = worker._run_transfer_with_retries(lambda *_args: ["rsync"], tmp_path / "unused.log", "Upload")

    assert result == (130 if cancel_during_wait else 10)
    assert delays == ([10, 30] if cancel_during_wait else [10, 30, 60])
    assert len(checks) == (2 if cancel_during_wait else 4)


def test_packaged_worker_writes_receipt_with_loose_files_and_archives(monkeypatch, tmp_path: Path) -> None:
    import hashlib
    import json

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    (plan.root / "notes.txt").write_bytes(b"loose")
    plan = analyze_upload_tree(plan.root, min_same_type=1)
    profile = Profile(
        name="Q0101",
        username="user",
        host="ssh1.qriscloud.org.au",
        collection_id="Q0101",
        remote_path="/data/Q0101",
        rsync_path=r"C:\msys64\usr\bin\rsync.exe",
    )
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False, ssh_path="ssh.exe")
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    commands: list[list[str]] = []
    tar_hash: list[str] = []
    outputs = [
        "<f+++++++++ notes.txt\n",
        "<f+++++++++ source_jpg.tar\n<f+++++++++ source_jpg.tar.inventory.txt\n",
    ]

    def run(command, _log_file, on_output, *_args, **_kwargs) -> int:
        commands.append(command)
        if len(commands) == 2:
            payload = Path(command[-2].rstrip("/"))
            if not payload.exists():  # MSYS-style /x/... path
                payload = Path(f"{command[-2][1].upper()}:{command[-2][2:]}")
            tar_hash.append(hashlib.md5((payload / "source_jpg.tar").read_bytes()).hexdigest())
        if len(commands) <= 2:
            on_output(outputs[len(commands) - 1])
        return 0

    monkeypatch.setattr(worker.runner, "run", run)
    results: list[int] = []
    worker.finished.connect(results.append)

    worker.run()

    assert results == [0]
    assert len(commands) == 3
    assert commands[2][-1] == "user@ssh1.qriscloud.org.au:/data/Q0101/.qris-receipts/"
    receipts = list((plan.root / ".qris-receipts").glob("*_upload.json"))
    assert not (tmp_path / "appdata" / "QRISRsyncManager" / "receipts").exists()
    receipt = json.loads(receipts[0].read_text(encoding="utf-8"))
    by_path = {item["path"]: item for item in receipt["files"]}
    assert set(by_path) == {"notes.txt", "source_jpg.tar", "source_jpg.tar.inventory.txt"}
    assert by_path["notes.txt"]["md5"] == hashlib.md5(b"loose").hexdigest()
    assert by_path["source_jpg.tar"]["md5"] == tar_hash[0]
    assert receipt["status"] == "complete"


def test_loose_pass_uses_the_file_list_and_reports_unreadable_folders(monkeypatch, tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=True, include_source_directory=True)
    work_dir = tmp_path / "list-work"
    payload_dir = work_dir / "payload"
    payload_dir.mkdir(parents=True)
    loose_list = work_dir / "loose-files.list"
    loose_list.write_bytes(b"source\0")
    locked = plan.root / "locked"
    package = UploadPackage(work_dir, payload_dir, work_dir / "exclude", 1, 1, (), loose_list, (locked,))
    prep_kwargs: dict[str, object] = {}
    monkeypatch.setattr(
        "app.gui.main_window.prepare_upload_package",
        lambda _plan, **kwargs: prep_kwargs.update(kwargs) or package,
    )
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    commands: list[list[str]] = []
    monkeypatch.setattr(worker.runner, "run", lambda command, *_args, **_kwargs: commands.append(command) or 0)
    output: list[str] = []
    results: list[int] = []
    worker.output.connect(output.append)
    worker.finished.connect(results.append)

    worker.run()

    assert prep_kwargs["write_loose_list"] is True
    command = commands[0]
    assert any(item.startswith("--files-from=") for item in command) and "--from0" in command
    assert not any(item.startswith("--exclude-from=") for item in command)
    # Names in the list start with the root folder, so rsync is given its parent.
    assert command[-2].rstrip("/").endswith(plan.root.parent.name)
    assert command[-1] == "user@host:/data/Q0101/"
    assert any(str(locked) in message for message in output)
    assert results == [23]


def _host_wait_worker(monkeypatch, tmp_path: Path, checks: list[CommandResult]):
    profile = Profile(name="test", username="user", host="host")
    worker = PackagedUploadWorker(profile, _plan(tmp_path), "/data/Q0101", dry_run=False)
    remaining = iter(checks)
    seen: list[CommandResult] = []

    def ssh_test(*_args, **_kwargs):
        result = next(remaining)
        seen.append(result)
        return result

    monkeypatch.setattr("app.gui.main_window.run_ssh_test", ssh_test)
    commands: list[list[str]] = []
    monkeypatch.setattr(worker, "_run_command", lambda command, *_args: commands.append(command) or 0)
    delays: list[float] = []
    output: list[str] = []
    worker.output.connect(output.append)
    return worker, seen, commands, delays, output


def test_waits_for_qriscloud_when_no_host_answers_before_a_batch(monkeypatch, tmp_path: Path) -> None:
    timeout = CommandResult(124, "SSH test timed out after 30 seconds.")
    worker, seen, commands, delays, output = _host_wait_worker(
        monkeypatch, tmp_path, [timeout, timeout, CommandResult(0, "OK")]
    )
    monkeypatch.setattr(worker._cancelled, "wait", lambda delay: delays.append(delay) or False)

    result = worker._run_transfer_with_retries(lambda *_args: ["rsync"], tmp_path / "unused.log", "Upload")

    assert result == 0
    assert delays == [60, 180]
    assert commands == [["rsync"]]
    assert sum("Waiting" in line for line in output) == 2


def test_gives_up_after_the_last_host_wait(monkeypatch, tmp_path: Path) -> None:
    timeout = CommandResult(124, "SSH test timed out after 30 seconds.")
    worker, seen, commands, delays, _output = _host_wait_worker(monkeypatch, tmp_path, [timeout] * 4)
    monkeypatch.setattr(worker._cancelled, "wait", lambda delay: delays.append(delay) or False)

    result = worker._run_transfer_with_retries(lambda *_args: ["rsync"], tmp_path / "unused.log", "Upload")

    assert result == 124
    assert delays == [60, 180, 300]
    assert len(seen) == 4
    assert commands == []


def test_does_not_wait_after_an_authentication_failure(monkeypatch, tmp_path: Path) -> None:
    worker, seen, commands, delays, _output = _host_wait_worker(
        monkeypatch, tmp_path, [CommandResult(255, "Permission denied (publickey).")]
    )
    monkeypatch.setattr(worker._cancelled, "wait", lambda delay: delays.append(delay) or False)

    assert worker._run_transfer_with_retries(lambda *_args: ["rsync"], tmp_path / "unused.log", "Upload") == 124
    assert delays == []
    assert len(seen) == 1


def test_stop_ends_the_host_wait(monkeypatch, tmp_path: Path) -> None:
    timeout = CommandResult(124, "SSH test timed out after 30 seconds.")
    worker, seen, commands, delays, _output = _host_wait_worker(monkeypatch, tmp_path, [timeout] * 4)

    def wait(delay):
        delays.append(delay)
        worker._cancelled.set()
        return True

    monkeypatch.setattr(worker._cancelled, "wait", wait)

    assert worker._run_transfer_with_retries(lambda *_args: ["rsync"], tmp_path / "unused.log", "Upload") == 130
    assert delays == [60]
    assert len(seen) == 1
    assert commands == []


def test_a_folder_holding_files_got_from_an_archive_is_never_archived_again(monkeypatch, tmp_path: Path) -> None:
    # Packing the files got from a 200-file archive would replace it under the same name.
    from app.core.archive_extract import ArchiveMember, append_extract_records

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    plan = _plan(tmp_path)
    source = tmp_path / "source"
    append_extract_records(source, "source_jpg.tar", [ArchiveMember("one.jpg", 3, 0)], 90, 0)
    profile = Profile(name="Q0101", username="user", host="host", rsync_path="rsync.exe")
    worker = PackagedUploadWorker(profile, plan, "/data/Q0101", dry_run=False)
    monkeypatch.setattr(worker, "_available_profile", lambda *args, **kwargs: profile)
    sent: list[bytes] = []

    def run(command, *_args, **_kwargs) -> int:
        for part in command:
            if part.startswith("--files-from="):
                sent.append(Path(part.split("=", 1)[1]).read_bytes())
        return 0

    monkeypatch.setattr(worker.runner, "run", run)
    lines: list[str] = []
    results: list[int] = []
    worker.output.connect(lines.append)
    worker.finished.connect(results.append)

    worker.run()

    assert results == [23]
    assert b"one.jpg" not in b"".join(sent) and b"two.jpg" not in b"".join(sent)
    log = "".join(lines)
    assert "holds files got from an archive on QRIScloud" in log and "Use Synchronise" in log
    assert "Creating archive" not in log and len(sent) == 1  # Only the loose pass ran.
