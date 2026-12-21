"""Copy local files and folders into another local folder, never replacing anything."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path

from .archive_extract import _retry_while_busy
from .local_move import _deduplicate_sources
from .paths import is_link_or_junction

_CHUNK = 4 * 1024 * 1024
PART_SUFFIX = ".qris-part"


class CopyCancelled(Exception):
    pass


def plan_local_copies(source_paths: list[str | Path], destination_directory: str | Path) -> list[tuple[Path, Path]]:
    destination_dir = Path(destination_directory).expanduser().absolute()
    if not destination_dir.is_dir():
        raise ValueError(f"The destination folder was not found: {destination_dir}")
    # Real paths: a mapped drive and its network path, or a junction, are one folder.
    real_destination = _real(destination_dir)
    copies: list[tuple[Path, Path]] = []
    names: set[str] = set()
    for source in _deduplicate_sources(source_paths):
        if not source.exists():
            raise ValueError(f"This item no longer exists: {source}")
        if real_destination.is_relative_to(_real(source)):
            raise ValueError("A folder cannot be copied into itself or one of its subfolders.")
        if _real(source.parent) == real_destination:
            raise ValueError(f"{source.name} is already in this folder. Open another folder to paste a copy there.")
        destination = destination_dir / source.name
        if source.name.casefold() in names:
            raise ValueError("Two selected items have the same name, so they cannot be copied into one folder.")
        names.add(source.name.casefold())
        if destination.exists() or destination.is_symlink():
            raise ValueError(f"Something with this name is already there: {destination}")
        copies.append((source, destination))
    if not copies:
        raise ValueError("Select one or more items to copy.")
    return copies


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def copy_local_paths(
    copies: list[tuple[Path, Path]],
    is_cancelled: Callable[[], bool] = lambda: False,
    report: Callable[[str], None] = lambda _text: None,
    resume: bool = False,
) -> tuple[int, int]:
    """Copy each (source, destination) and return (files copied, items left out).

    A file gets its real name only once it is whole, and a name that exists by
    then is left alone. ``resume`` carries on from a stopped copy: files that
    have their name are done. Links are left out: following one could copy a whole drive.
    """
    copied = skipped = 0
    pending = [(str(source), str(destination)) for source, destination in reversed(copies)]
    folders: list[tuple[str, str]] = []
    tops = {str(destination) for _source, destination in copies}
    created: set[tuple[int, int]] = set()  # Never copied themselves, whatever path leads to them.
    while pending:
        if is_cancelled():
            raise CopyCancelled
        source, destination = pending.pop()
        try:
            info = os.lstat(source)
            if is_link_or_junction(info):
                report(f"Left out, it is a link: {source}\n")
                skipped += 1
            elif os.path.isdir(source):
                if info.st_ino and (info.st_dev, info.st_ino) in created:
                    report(f"Left out, it is the copy itself: {source}\n")
                    skipped += 1
                    continue
                names = sorted(os.listdir(source), reverse=True)
                if not (resume and os.path.isdir(destination)):
                    os.mkdir(destination)
                if destination in tops:
                    made = os.lstat(destination)
                    created.add((made.st_dev, made.st_ino))
                folders.append((source, destination))
                pending.extend((os.path.join(source, name), os.path.join(destination, name)) for name in names)
            elif not (resume and os.path.lexists(destination)):
                _copy_file(source, destination, is_cancelled)
                copied += 1
                if copied % 500 == 0:
                    report(f"Copied {copied:,} files so far.\n")
        except OSError as exc:
            report(f"Could not copy {source}: {exc}\n")
            skipped += 1
    for source, destination in reversed(folders):
        try:
            shutil.copystat(source, destination)  # Last, because adding files changes a folder's time.
        except OSError:
            pass
    return copied, skipped


def _copy_file(source: str, destination: str, is_cancelled: Callable[[], bool]) -> None:
    part = destination + PART_SUFFIX
    with open(source, "rb") as reader, open(part, "xb") as writer:  # "x": never reuse a file that is not ours.
        try:
            while chunk := reader.read(_CHUNK):
                if is_cancelled():
                    raise CopyCancelled
                writer.write(chunk)
        except BaseException:
            writer.close()
            _retry_while_busy(lambda: os.unlink(part))
            raise
    try:
        shutil.copystat(source, part)
        # Virus scanners can hold a new file for a moment.
        _retry_while_busy(lambda: os.rename(part, destination))  # On Windows this fails when the name exists.
    except OSError:
        _retry_while_busy(lambda: os.unlink(part))
        raise
