"""Uploads must stay usable by everyone in the collection's group."""

from __future__ import annotations

import pytest

from app.core.profiles import Profile
from app.core.rsync_command import UPLOAD_ACCESS_OPTIONS, build_rsync_command

PROFILE = Profile(name="p", username="me", collection_id="Q9560", remote_path="/data/Q9560")


@pytest.mark.parametrize(
    "extra",
    [{}, {"resume_partial": True}, {"dry_run": True}, {"include_source_directory": True},
     {"files_from": "list.txt", "remote_path": "/data/Q9560/it is (new)"}],
)
def test_every_upload_lets_the_group_change_new_items(tmp_path, extra) -> None:
    command = build_rsync_command(PROFILE, tmp_path, **extra)

    start = command.index(UPLOAD_ACCESS_OPTIONS[0])
    assert command[start : start + len(UPLOAD_ACCESS_OPTIONS)] == UPLOAD_ACCESS_OPTIONS
    # After -a, or -a would turn permissions back on.
    assert command.index("-a") < start
    # Existing files keep their permissions; new ones are group-writable and still readable by others.
    assert "--no-p" in command and "--chmod=ug+rwX" in command
    assert "--omit-dir-times" in command  # Setting a colleague's folder date would fail.
    assert "--rsync-path=umask 0002 && rsync" in command


def test_downloads_do_not_change_permissions_or_the_remote_command(tmp_path) -> None:
    command = build_rsync_command(PROFILE, tmp_path, direction="download")
    assert not set(UPLOAD_ACCESS_OPTIONS) & set(command)
