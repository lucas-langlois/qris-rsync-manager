"""Get some or all files out of an app archive on QRIScloud.

GNU tar runs on QRIScloud and sends only the chosen members, so the rest of
a large archive never crosses the network. Each member arrives as a frame:
``size NUL mtime NUL name NUL`` then exactly ``size`` bytes of data (tar's
``--to-command`` runs one small shell per member, about 200 members a second;
checked live with GNU tar 1.26 on 20 Dec 2026).

Files that were got from an archive are noted in ``.qris-receipts/from-archives.tsv``
in their folder, so Synchronise does not send them back as loose copies while
the archive is still on QRIScloud (see ``build_sync_plan``).
"""

from __future__ import annotations

import os
import shlex
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .paths import remote_name_as_windows
from .profiles import Profile
from .receipts import RECEIPT_DIR_NAME
from .remote_dirs import build_remote_ssh_base
from .remote_ops import clean_remote_path
from .rsync_command import collection_of_remote_path

INVENTORY_SUFFIX = ".inventory.txt"
EXTRACT_RECORD_NAME = "from-archives.tsv"
# Same tolerance as Synchronise: FAT and exFAT disks round modification times.
MTIME_TOLERANCE_SECONDS = 2.0
PART_SUFFIX = ".qris-part"
# Half-written files wait here: uploads and Synchronise never see this folder.
INCOMING_DIR_NAME = "incoming"
# Antivirus or a folder view can hold a new file open for a moment on Windows.
BUSY_RETRY_SECONDS = 10.0
_WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}
)
INVENTORY_COLUMNS = "filename\tbytes\tmodified_utc"
_FRAME_FIELDS = 3


@dataclass(frozen=True)
class ArchiveMember:
    name: str
    size: int
    modified_ns: int


@dataclass
class ExtractionChoice:
    """What a run will do with the members a person ticked."""

    to_get: list[ArchiveMember] = field(default_factory=list)
    already_here: list[ArchiveMember] = field(default_factory=list)
    # A different file with the same name is here: it is never replaced.
    kept_local: list[ArchiveMember] = field(default_factory=list)


@dataclass(frozen=True)
class ExtractRecord:
    archive_name: str
    name: str
    size: int
    modified_ns: int
    # The archive's inventory when the file was got: a replaced archive no longer counts.
    inventory_size: int
    inventory_modified_ns: int


def is_archive_path(remote_path: str) -> bool:
    return remote_path.lower().endswith(".tar")


def inventory_path_for(tar_path: str) -> str:
    return tar_path + INVENTORY_SUFFIX


def _validated_tar_path(tar_path: str) -> str:
    clean = clean_remote_path(tar_path)
    collection_of_remote_path(clean)
    if not is_archive_path(clean):
        raise ValueError(f"Not a .tar archive: {clean}")
    return clean


def build_archive_info_command(
    profile: Profile, tar_path: str, ssh_path: str | None = None, batch_mode: bool = True
) -> list[str]:
    """Size, disk blocks and time of the archive and its inventory. Reads no file data."""
    clean = _validated_tar_path(tar_path)
    paths = " ".join(shlex.quote(path) for path in (clean, inventory_path_for(clean)))
    remote = f"find {paths} -maxdepth 0 -printf '%s\\t%b\\t%T@\\t%p\\n'"
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote]


def build_read_inventory_command(
    profile: Profile, tar_path: str, ssh_path: str | None = None, batch_mode: bool = True
) -> list[str]:
    clean = _validated_tar_path(tar_path)
    remote = "cat -- " + shlex.quote(inventory_path_for(clean))
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote]


def build_extract_command(
    profile: Profile, tar_path: str, ssh_path: str | None = None, batch_mode: bool = True
) -> list[str]:
    """Send the members named on stdin (NUL-separated), framed, on stdout.

    ``--no-wildcards`` keeps names such as ``[x] a.txt`` literal, and
    ``--null -T -`` reads names that start with a dash as names.
    """
    clean = _validated_tar_path(tar_path)
    frame = 'printf "%s\\0%s\\0%s\\0" "$TAR_SIZE" "$TAR_MTIME" "$TAR_FILENAME"; cat'
    remote = (
        f"tar -xf {shlex.quote(clean)} --no-wildcards --null -T - --to-command={shlex.quote(frame)}"
    )
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote]


def member_list_bytes(members: list[ArchiveMember]) -> bytes:
    return b"".join(member.name.encode("utf-8") + b"\0" for member in members)


def parse_archive_info(text: str) -> dict[str, tuple[int, int, int]]:
    """{path: (size, blocks, modified ns)} from ``build_archive_info_command`` output."""
    found: dict[str, tuple[int, int, int]] = {}
    for line in text.split("\n"):
        parts = line.rstrip("\r").split("\t", 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
            modified = parse_tar_mtime(parts[2])
            if modified is not None:
                found[parts[3]] = (int(parts[0]), int(parts[1]), modified)
    return found


def parse_inventory(text: str) -> list[ArchiveMember]:
    """Members listed in an app inventory (``filename TAB bytes TAB modified_utc``)."""
    members: list[ArchiveMember] = []
    in_header = True
    for line in text.lstrip("\ufeff").split("\n"):
        line = line.rstrip("\r")
        if in_header:
            # Comments come only before the column titles: a file may be named "#1.jpg".
            if line == INVENTORY_COLUMNS:
                in_header = False
            elif line and not line.startswith("#"):
                raise ValueError(f"Unexpected line in the archive inventory: {line[:200]}")
            continue
        if not line:
            continue
        parts = line.rsplit("\t", 2)
        if len(parts) != 3 or not parts[1].isdigit():
            raise ValueError(f"Unexpected line in the archive inventory: {line[:200]}")
        try:
            modified = datetime.fromisoformat(parts[2])
        except ValueError as exc:
            raise ValueError(f"Unexpected time in the archive inventory: {line[:200]}") from exc
        stamp = int(modified.timestamp()) * 1_000_000_000 + modified.microsecond * 1000
        members.append(ArchiveMember(parts[0], int(parts[1]), stamp))
    if in_header or not members:
        raise ValueError("The archive inventory lists no files.")
    return members


def is_safe_member_name(name: str) -> bool:
    """App archives hold bare file names: never a folder, drive, '..' or a device name."""
    if not name or name in {".", ".."} or "\0" in name:
        return False
    if "/" in name or "\\" in name or ":" in name:
        return False
    if name.strip(" .") == "" or name.endswith((" ", ".")):
        return False
    return name.split(".", 1)[0].strip().upper() not in _WINDOWS_DEVICE_NAMES


def local_name(member_name: str) -> str:
    return remote_name_as_windows(member_name)


def choose_members(destination: Path, members: list[ArchiveMember]) -> ExtractionChoice:
    """Split ticked members into: get, already here (same size and time), keep the local copy."""
    choice = ExtractionChoice()
    for member in members:
        if not is_safe_member_name(member.name):
            raise ValueError(f"Unsafe file name in the archive inventory: {member.name!r}")
        target = destination / local_name(member.name)
        try:
            info = target.stat()
        except FileNotFoundError:
            choice.to_get.append(member)
            continue
        same_time = abs(info.st_mtime_ns - member.modified_ns) <= MTIME_TOLERANCE_SECONDS * 1_000_000_000
        if info.st_size == member.size and same_time:
            choice.already_here.append(member)
        else:
            choice.kept_local.append(member)
    return choice


def parse_tar_mtime(value: str) -> int | None:
    """``TAR_MTIME`` ("1797758154.5092385") as integer nanoseconds, without a float."""
    whole, _dot, fraction = value.strip().partition(".")
    if not whole.lstrip("-").isdigit() or (fraction and not fraction.isdigit()):
        return None
    return int(whole) * 1_000_000_000 + int((fraction + "000000000")[:9])


class ArchiveStreamError(RuntimeError):
    pass


class ArchiveStreamWriter:
    """Writes the framed members from ``build_extract_command`` into *destination*.

    The stream is untrusted: a member is written only if it was asked for,
    has a bare name, and its size matches the inventory. Each file is written
    to a temporary name, given its time, then renamed; an existing file is
    never replaced.
    """

    def __init__(
        self,
        destination: Path,
        wanted: list[ArchiveMember],
        on_file: Callable[[ArchiveMember], None] | None = None,
    ) -> None:
        self.destination = destination
        self.wanted = {member.name: member for member in wanted}
        self.on_file = on_file
        self.done: list[ArchiveMember] = []
        self.bytes_written = 0
        self._header = bytearray()
        self._fields: list[bytes] = []
        self._member: ArchiveMember | None = None
        self._mtime_ns: int | None = None
        self._remaining = 0
        self._handle = None
        self._temp: Path | None = None
        self._target: Path | None = None

    def feed(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            if self._member is None:
                view = self._read_header(view)
            else:
                take = min(len(view), self._remaining)
                self._handle.write(view[:take])
                self._remaining -= take
                self.bytes_written += take
                view = view[take:]
                if self._remaining == 0:
                    self._finish_member()

    def _read_header(self, view: memoryview) -> memoryview:
        while view and self._member is None:
            byte = view[0]
            view = view[1:]
            if byte != 0:
                self._header.append(byte)
                if len(self._header) > 8192:
                    raise ArchiveStreamError("Unexpected data from QRIScloud: a file header is too long.")
                continue
            self._fields.append(bytes(self._header))
            self._header.clear()
            if len(self._fields) == _FRAME_FIELDS:
                self._start_member()
        return view

    def _start_member(self) -> None:
        raw_size, raw_mtime, raw_name = self._fields
        self._fields = []
        try:
            name = raw_name.decode("utf-8")
            size = int(raw_size.decode("ascii"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ArchiveStreamError("Unexpected data from QRIScloud: unreadable file header.") from exc
        member = self.wanted.pop(name, None)
        if member is None or not is_safe_member_name(name):
            raise ArchiveStreamError(f"QRIScloud sent a file that was not asked for: {name!r}")
        if size != member.size:
            raise ArchiveStreamError(
                f"{name}: the archive holds {size:,} bytes but its inventory says {member.size:,}."
            )
        target = self.destination / local_name(name)
        incoming = self.destination / RECEIPT_DIR_NAME / INCOMING_DIR_NAME
        incoming.mkdir(parents=True, exist_ok=True)
        temp = incoming / f"{local_name(name)}{PART_SUFFIX}"
        self._handle = open(temp, "wb")
        self._temp = temp
        self._member = member
        self._mtime_ns = parse_tar_mtime(raw_mtime.decode("ascii", "replace"))
        self._remaining = size
        self._target = target
        if size == 0:
            self._finish_member()

    def _finish_member(self) -> None:
        member, temp, target = self._member, self._temp, self._target
        self._handle.close()
        self._handle = None
        mtime_ns = self._mtime_ns if self._mtime_ns is not None else member.modified_ns
        _retry_while_busy(lambda: os.utime(temp, ns=(mtime_ns, mtime_ns)))
        # os.rename refuses to replace an existing file on Windows.
        try:
            _retry_while_busy(lambda: os.rename(temp, target))
        except FileExistsError as exc:
            raise ArchiveStreamError(
                f"{target.name}: a file with this name is already here (it appeared during the run, or two "
                "archived names mean the same on Windows). It was not replaced."
            ) from exc
        self._member = None
        self._temp = None
        self.done.append(member)
        if self.on_file is not None:
            self.on_file(member)

    def finish(self) -> list[ArchiveMember]:
        """Members asked for that did not arrive. Raises if the stream stopped mid-file."""
        if self._member is not None or self._header or self._fields:
            name = self._member.name if self._member else "a file header"
            self.abort()
            raise ArchiveStreamError(f"The connection ended in the middle of {name}.")
        return list(self.wanted.values())

    def abort(self) -> None:
        """Remove the half-written file, if any."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None
        if self._temp is not None:
            temp = self._temp
            try:
                _retry_while_busy(lambda: temp.unlink(missing_ok=True))
            except OSError:
                pass
            self._temp = None
        self._member = None


def _retry_while_busy(action: Callable[[], None], seconds: float = BUSY_RETRY_SECONDS) -> None:
    """Run *action*, retrying while Windows reports the file in use (error 32)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            action()
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


def remove_empty_incoming(folder: Path) -> None:
    try:
        (folder / RECEIPT_DIR_NAME / INCOMING_DIR_NAME).rmdir()
    except OSError:
        pass  # Missing, or a file is still being removed: harmless, never uploaded.


def holds_extracted_files(folder: Path) -> bool:
    """True when *folder* still holds a file got from an archive on QRIScloud.

    Archiving such a folder would build a smaller archive under the same name
    and replace the full one, so packaged uploads leave it to Synchronise.
    """
    return any((folder / record.name).exists() for record in read_extract_records(folder))


def record_path(folder: Path) -> Path:
    return folder / RECEIPT_DIR_NAME / EXTRACT_RECORD_NAME


def append_extract_records(
    folder: Path,
    archive_name: str,
    members: list[ArchiveMember],
    inventory_size: int,
    inventory_modified_ns: int,
) -> None:
    """Note files got from *archive_name* (a file name in the same folder on QRIScloud)."""
    if not members:
        return
    path = record_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        if new_file:
            handle.write("# Files got from archives on QRIScloud (QRIS Rsync Manager)\n")
            handle.write("archive\tfilename\tbytes\tmodified_ns\tinventory_bytes\tinventory_modified_ns\n")
        for member in members:
            handle.write(
                f"{archive_name}\t{local_name(member.name)}\t{member.size}\t{member.modified_ns}"
                f"\t{inventory_size}\t{inventory_modified_ns}\n"
            )


def read_extract_records(folder: Path) -> list[ExtractRecord]:
    """Records in *folder*; unreadable or malformed lines are ignored."""
    try:
        text = record_path(folder).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    records: list[ExtractRecord] = []
    for line in text.split("\n"):
        parts = line.rstrip("\r").split("\t")
        if len(parts) != 6 or line.startswith("#") or not parts[2].isdigit():
            continue
        try:
            records.append(ExtractRecord(parts[0], parts[1], *(int(part) for part in parts[2:])))
        except ValueError:
            continue
    return records
