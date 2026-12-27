from __future__ import annotations

import re
import shlex
import os
import stat as stat_module
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from .archive_upload import (
    ArchiveCancelled,
    ArchiveFolderExpectation,
    UploadArchivePlan,
    analyze_upload_tree,
    archive_expectations,
)
from .archive_extract import INVENTORY_SUFFIX, ExtractRecord, read_extract_records
from .file_scan import CancelSignal, FolderScan
from .paths import (
    app_data_dir,
    is_excluded_folder_name,
    is_link_or_junction,
    path_for_rsync,
    remote_name_as_windows,
    rsync_list_entry,
)
from .profiles import Profile
from .receipts import RECEIPT_DIR_NAME
from .remote_dirs import build_remote_ssh_base, is_on_tape
from .rsync_command import COPY_PARTIAL_DIR


MTIME_TOLERANCE_SECONDS = 2.0


@dataclass
class FileRecord:
    relative_path: str
    size: int
    modified_timestamp: float
    # Allocated 512-byte blocks, for QRIScloud files only (None for local files).
    blocks: int | None = None

    @property
    def on_tape(self) -> bool:
        return self.blocks is not None and is_on_tape(self.size, self.blocks)


@dataclass
class ManifestScanProgress:
    """Live progress from :func:`scan_local_manifest`.

    The manifest returned by the scanner remains a plain dictionary for
    backwards compatibility.  This separate object lets callers update a UI
    or stop a scan without retaining directory entries or partial manifests.
    """

    files_scanned: int = 0
    directories_scanned: int = 0
    skipped_errors: int = 0
    cancelled: bool = False


ManifestProgressCallback = Callable[[ManifestScanProgress], None]


@dataclass
class SyncSelection:
    missing: list[FileRecord]
    changed: list[FileRecord]

    @property
    def selected(self) -> list[FileRecord]:
        return [*self.missing, *self.changed]


def scan_local_manifest(
    local_folder: str | Path,
    cancel_event: CancelSignal | None = None,
    progress_callback: ManifestProgressCallback | None = None,
) -> dict[str, FileRecord]:
    """Return regular files below *local_folder*, without following links.

    Cancellation returns the manifest collected so far. ``progress_callback``
    receives a live :class:`ManifestScanProgress` after each scanned entry.
    Directory traversal uses ``scandir`` and a small pending stack, rather
    than materialising the directory tree before scanning it.
    """
    root = Path(local_folder).expanduser()
    records: dict[str, FileRecord] = {}
    progress = ManifestScanProgress()
    if _manifest_cancelled(cancel_event):
        progress.cancelled = True
        _report_manifest_progress(progress_callback, progress)
        return records

    try:
        root_stat = root.stat(follow_symlinks=False)
    except (OSError, TypeError):
        progress.skipped_errors += 1
        _report_manifest_progress(progress_callback, progress)
        return records

    if _is_reparse_point(root_stat) or not stat_module.S_ISDIR(root_stat.st_mode):
        return records

    pending = [root]
    while pending:
        if _manifest_cancelled(cancel_event):
            progress.cancelled = True
            _report_manifest_progress(progress_callback, progress)
            break
        directory = pending.pop()
        try:
            entries = os.scandir(directory)
        except OSError:
            progress.skipped_errors += 1
            _report_manifest_progress(progress_callback, progress)
            continue
        progress.directories_scanned += 1
        with entries:
            for entry in entries:
                if _manifest_cancelled(cancel_event):
                    progress.cancelled = True
                    _report_manifest_progress(progress_callback, progress)
                    break
                try:
                    entry_stat = entry.stat(follow_symlinks=False)
                    if _is_reparse_point(entry_stat):
                        pass
                    elif stat_module.S_ISDIR(entry_stat.st_mode):
                        # Transfer receipts are managed by the app, not synced.
                        if entry.name != RECEIPT_DIR_NAME and not is_excluded_folder_name(entry.name):
                            pending.append(Path(entry.path))
                    elif stat_module.S_ISREG(entry_stat.st_mode):
                        relative_path = Path(entry.path).relative_to(root).as_posix()
                        records[relative_path] = FileRecord(
                            relative_path, entry_stat.st_size, entry_stat.st_mtime
                        )
                        progress.files_scanned += 1
                except OSError:
                    progress.skipped_errors += 1
                _report_manifest_progress(progress_callback, progress)
        if progress.cancelled:
            break
    return records


@dataclass
class LocalSyncScan:
    """Local side of a Synchronise comparison, from one scan of the folder."""

    records: dict[str, FileRecord]
    archives: list[ArchiveFolderExpectation]
    plan: UploadArchivePlan | None
    cancelled: bool = False
    # Files got from archives on QRIScloud: {path: ExtractRecord with folder-relative archive name}.
    extracted: dict[str, ExtractRecord] = field(default_factory=dict)


def scan_local_for_sync(
    local_folder: str | Path,
    cancel_event: CancelSignal | None = None,
    progress_callback: Callable[[FolderScan], None] | None = None,
) -> LocalSyncScan:
    """List local files and the automatic archives an upload would create.

    One scan feeds both, so the comparison uses exactly the folders and
    archive members that a packaged upload would use.
    """
    root = Path(local_folder).expanduser().resolve()
    records: dict[str, FileRecord] = {}
    extracted: dict[str, ExtractRecord] = {}

    def add_file(snapshot) -> None:
        relative = snapshot.path.relative_to(root).as_posix()
        records[relative] = FileRecord(relative, snapshot.size, snapshot.modified_ns / 1_000_000_000)

    def add_extract_records(folder: Path) -> None:
        relative = folder.relative_to(root).as_posix()
        prefix = "" if relative == "." else f"{relative}/"
        for record in read_extract_records(folder):
            extracted[prefix + record.name] = replace(record, archive_name=prefix + record.archive_name)

    try:
        plan = analyze_upload_tree(
            root, cancel_event, progress_callback, file_callback=add_file, receipt_folder_callback=add_extract_records
        )
        archives = archive_expectations(plan, cancel_event)
    except ArchiveCancelled:
        return LocalSyncScan(records, [], None, cancelled=True)
    return LocalSyncScan(records, archives, plan, extracted=extracted)


def build_remote_manifest_command(
    profile: Profile,
    remote_path: str,
    ssh_path: str | None = None,
    batch_mode: bool = True,
) -> list[str]:
    clean_path = _clean_remote_path(remote_path)
    # Skip the root-owned, unreadable QRIScloud metadata folder in each
    # collection root (it would make find fail) and the app's own receipts.
    remote_command = (
        f"cd {shlex.quote(clean_path)} && find . "
        f"\\( -path ./.afm -o -name {RECEIPT_DIR_NAME} -o -name {COPY_PARTIAL_DIR} \\) -prune -o "
        # %b (allocated blocks) shows which files are on tape, without reading them.
        "-type f -printf '%P\\t%s\\t%T@\\t%b\\n'"
    )
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote_command]


def build_archive_manifest_command(
    profile: Profile, remote_path: str, ssh_path: str | None = None, batch_mode: bool = True
) -> list[str]:
    """Like the manifest, but only archives and their inventories. A folder that is not there yet has none."""
    folder = shlex.quote(_clean_remote_path(remote_path))
    remote_command = (
        f"if [ -d {folder} ]; then cd {folder} && find . "
        # Nothing can be replaced inside a folder this account cannot enter.
        f"\\( -path ./.afm -o -name {RECEIPT_DIR_NAME} -o -name {COPY_PARTIAL_DIR} "
        "-o -type d ! -executable \\) -prune -o "
        "-type f \\( -name '*.tar' -o -name '*.tar.inventory.txt' \\) "
        "-printf '%P\\t%s\\t%T@\\t%b\\n'; fi"
    )
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote_command]


def split_manifest_lines(text: str) -> list[str]:
    """Split on newlines only. ``str.splitlines`` also splits on a carriage
    return, which Mac "Icon\\r" files have at the end of their name."""
    lines = text.split("\n")
    return [line + "\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])


def parse_remote_manifest(output: str) -> dict[str, FileRecord]:
    collector = RemoteManifestCollector()
    for raw_line in split_manifest_lines(output):
        collector.feed_line(raw_line)
    return collector.records


def parse_remote_manifest_line(raw_line: str) -> FileRecord | None:
    """Parse one ``find -printf`` output line, ignoring non-manifest output.

    The name is the first field and may itself contain tabs, spaces or a
    carriage return, so the two numbers are split off the right-hand end.
    """
    line = raw_line[:-1] if raw_line.endswith("\n") else raw_line
    if not line.strip() or line.startswith("** WARNING:"):
        return None
    blocks: int | None = None
    parts = line.rsplit("\t", 3)
    if len(parts) == 4 and parts[0] and parts[3].isdigit():
        relative_path, size_text, modified_text, blocks_text = parts
        blocks = int(blocks_text)
    else:
        # The older manifest, without block counts.
        parts = line.rsplit("\t", 2)
        if len(parts) != 3 or not parts[0]:
            return None
        relative_path, size_text, modified_text = parts
    try:
        record = FileRecord(remote_name_as_windows(relative_path), int(size_text), float(modified_text), blocks)
    except ValueError:
        return None
    return record


class RemoteManifestCollector:
    """Incrementally collect remote-manifest records from process stdout."""

    MAX_EXAMPLES = 3

    def __init__(self) -> None:
        self.records: dict[str, FileRecord] = {}
        self.malformed_line_count = 0
        self.malformed_examples: list[str] = []

    def feed_line(self, raw_line: str) -> FileRecord | None:
        record = parse_remote_manifest_line(raw_line)
        if record is not None:
            self.records[record.relative_path] = record
        elif raw_line.strip() and not _is_ssh_notice(raw_line):
            self.malformed_line_count += 1
            if len(self.malformed_examples) < self.MAX_EXAMPLES:
                self.malformed_examples.append(raw_line.strip()[:200])
        return record


def _is_ssh_notice(raw_line: str) -> bool:
    """OpenSSH prints multi-line notices on stderr, every line starting "** ".

    OpenSSH 10 warns about post-quantum key exchange in three such lines. A
    real manifest line always has two tab-separated fields after the name, so
    these can never be mistaken for one.
    """
    return raw_line.strip().startswith("**")


def compare_manifests(
    local: dict[str, FileRecord],
    remote: dict[str, FileRecord],
    mtime_tolerance_seconds: float = MTIME_TOLERANCE_SECONDS,
) -> SyncSelection:
    missing: list[FileRecord] = []
    changed: list[FileRecord] = []
    for relative_path in sorted(local):
        local_record = local[relative_path]
        remote_record = remote.get(relative_path)
        if remote_record is None:
            missing.append(local_record)
            continue
        if local_record.size != remote_record.size:
            changed.append(local_record)
            continue
        if abs(local_record.modified_timestamp - remote_record.modified_timestamp) > mtime_tolerance_seconds:
            changed.append(local_record)
    return SyncSelection(missing=missing, changed=changed)


# --- Synchronise: side-by-side comparison --------------------------------------

UPLOAD = "upload"
DOWNLOAD = "download"

MODE_BOTH = "both"
MODE_UPLOAD = "upload"
MODE_DOWNLOAD = "download"


class SyncStatus(str, Enum):
    LOCAL_ONLY = "Only on this computer"
    REMOTE_ONLY = "Only on QRIScloud"
    LOCAL_NEWER = "Newer on this computer"
    REMOTE_NEWER = "Newer on QRIScloud"
    CONFLICT = "Different size, same time"
    ARCHIVE_NEW = "Folder to archive"
    ARCHIVE_CHANGED = "Archive differs: sending replaces it"
    # The archive on QRIScloud lists more than this computer has: replacing it may lose files.
    ARCHIVE_SHRUNK = "Archive on QRIScloud may hold files not here"
    REMOTE_ARCHIVE = "Archive only on QRIScloud"
    # Some parts are missing or have no inventory yet, and none differs: an upload was cut off.
    ARCHIVE_UNFINISHED = "Archive upload not finished"
    # Windows has one file where QRIScloud can have several, so a download would replace the file here.
    CASE_DIFFERS = "Name differs only in capitals"
    CASE_DUPLICATE = "Second name, differs only in capitals"


@dataclass
class SyncItem:
    """One row of the Synchronise window.

    A normal row is one file. An archive row stands for a local folder that an
    upload packs into ``folder.tar`` (see ``archive_upload``); its member
    files are never listed separately.
    """

    path: str
    status: SyncStatus
    local: FileRecord | None = None
    remote: FileRecord | None = None
    archive: ArchiveFolderExpectation | None = None
    direction: str = UPLOAD
    checked: bool = False

    @property
    def is_archive(self) -> bool:
        return self.archive is not None

    @property
    def allowed_directions(self) -> tuple[str, ...]:
        if self.status in (
            SyncStatus.LOCAL_ONLY,
            SyncStatus.ARCHIVE_NEW,
            SyncStatus.ARCHIVE_CHANGED,
            SyncStatus.ARCHIVE_SHRUNK,
            SyncStatus.ARCHIVE_UNFINISHED,
        ):
            return (UPLOAD,)
        if self.status in (SyncStatus.REMOTE_ONLY, SyncStatus.REMOTE_ARCHIVE, SyncStatus.CASE_DUPLICATE):
            return (DOWNLOAD,)
        return (UPLOAD, DOWNLOAD)

    @property
    def replaces_existing(self) -> bool:
        """True when the transfer overwrites a file that exists on the other side."""
        if self.status == SyncStatus.CASE_DIFFERS and self.direction == UPLOAD:
            return False  # QRIScloud keeps both names.
        return self.local is not None and self.remote is not None

    @property
    def replaces_newer(self) -> bool:
        """True when the chosen direction overwrites the newer copy."""
        if self.status in (SyncStatus.CASE_DIFFERS, SyncStatus.CASE_DUPLICATE):
            return (
                self.direction == DOWNLOAD
                and self.local is not None
                and self.remote is not None
                and self.local.modified_timestamp > self.remote.modified_timestamp + MTIME_TOLERANCE_SECONDS
            )
        return (self.direction == UPLOAD and self.status == SyncStatus.REMOTE_NEWER) or (
            self.direction == DOWNLOAD and self.status == SyncStatus.LOCAL_NEWER
        )

    def transfer_bytes(self) -> int:
        if self.archive is not None:
            return self.archive.member_bytes
        record = self.local if self.direction == UPLOAD else self.remote
        return record.size if record is not None else 0

    def set_direction(self, direction: str) -> None:
        if direction not in self.allowed_directions:
            raise ValueError(f"{self.path} cannot be transferred in direction {direction}.")
        self.direction = direction


@dataclass
class SyncPlan:
    items: list[SyncItem]
    identical_files: int = 0
    identical_archives: int = 0
    # Files here that were got from an archive still on QRIScloud: never sent back.
    from_archive_files: int = 0

    def apply_mode(self, mode: str) -> None:
        """Reset every row to the default tick and direction for *mode*."""
        for item in self.items:
            item.direction, item.checked = default_action(item.status, mode)

    def chosen(self, direction: str) -> list[SyncItem]:
        return [item for item in self.items if item.checked and item.direction == direction]


def default_action(status: SyncStatus, mode: str) -> tuple[str, bool]:
    """Return (direction, ticked) for a row, like WinSCP's synchronise defaults.

    The newer copy wins. Rows that would replace a newer file, conflicts, and
    archives that exist only on QRIScloud start unticked.
    """
    uploads = mode in (MODE_BOTH, MODE_UPLOAD)
    downloads = mode in (MODE_BOTH, MODE_DOWNLOAD)
    if status in (SyncStatus.LOCAL_ONLY, SyncStatus.ARCHIVE_NEW, SyncStatus.ARCHIVE_UNFINISHED):
        return UPLOAD, uploads
    if status == SyncStatus.REMOTE_ONLY:
        return DOWNLOAD, downloads
    if status in (SyncStatus.REMOTE_ARCHIVE, SyncStatus.CASE_DUPLICATE):
        return DOWNLOAD, False
    if status in (SyncStatus.ARCHIVE_CHANGED, SyncStatus.ARCHIVE_SHRUNK):
        # Sending rebuilds the archive from the files here and replaces the one on
        # QRIScloud, which drops anything no longer here. Always a person's decision.
        return UPLOAD, False
    if status == SyncStatus.LOCAL_NEWER:
        return (UPLOAD, True) if uploads else (DOWNLOAD, False)
    if status == SyncStatus.REMOTE_NEWER:
        return (DOWNLOAD, True) if downloads else (UPLOAD, False)
    # Same time but different size, or the same name in other capitals: no safe default.
    return (DOWNLOAD if mode == MODE_DOWNLOAD else UPLOAD), False


def build_sync_plan(
    local: dict[str, FileRecord],
    remote: dict[str, FileRecord],
    archives: Iterable[ArchiveFolderExpectation] = (),
    mode: str = MODE_BOTH,
    mtime_tolerance_seconds: float = MTIME_TOLERANCE_SECONDS,
    extracted: dict[str, ExtractRecord] | None = None,
) -> SyncPlan:
    """Compare two file lists, treating automatic-archive folders as one row each.

    *extracted* lists files got from archives (``LocalSyncScan.extracted``).
    While such a file is unchanged and its archive is still on QRIScloud, it
    is already stored there: it is neither sent loose nor packed into a
    smaller archive that would replace the full one.
    """
    local = {path: record for path, record in local.items() if not _is_receipt_path(path)}
    remote = {path: record for path, record in remote.items() if not _is_receipt_path(path)}
    items: list[SyncItem] = []
    identical_files = 0
    identical_archives = 0
    from_archive: set[str] = set()
    for path, got in (extracted or {}).items():
        record = local.get(path)
        # The same archive must still be there: its inventory unchanged since the file was got.
        inventory = remote.get(got.archive_name + INVENTORY_SUFFIX)
        if (
            record is not None
            and got.archive_name in remote
            and inventory is not None
            and inventory.size == got.inventory_size
            and abs(inventory.modified_timestamp - got.inventory_modified_ns / 1_000_000_000) <= mtime_tolerance_seconds
            and record.size == got.size
            and abs(record.modified_timestamp - got.modified_ns / 1_000_000_000) <= mtime_tolerance_seconds
        ):
            from_archive.add(path)
    from_archive_files = 0
    archived_members: set[str] = set()
    archive_files: set[str] = set()

    for archive in archives:
        prefix = f"{archive.relative_folder}/" if archive.relative_folder else ""
        archived_members.update(archive.member_paths)
        present = 0
        matching = 0
        differs = 0
        for part in archive.parts:
            # Archives uploaded before v1.3.3 are named after the folder only;
            # an up-to-date one under that name counts, so it is not re-sent.
            names = [(part.archive_name, part.inventory_name, part.inventory_size)]
            if part.legacy_archive_name:
                names.append((part.legacy_archive_name, part.legacy_inventory_name, part.legacy_inventory_size))
            part_present = part_matching = part_inventory = False
            for archive_name, inventory_name, inventory_size in names:
                tar_path = prefix + archive_name
                inventory_path = prefix + inventory_name
                tar = remote.get(tar_path)
                inventory = remote.get(inventory_path)
                if tar is not None or inventory is not None:
                    archive_files.update((tar_path, inventory_path))
                part_present = part_present or tar is not None
                part_inventory = part_inventory or inventory is not None
                if (
                    tar is not None
                    and inventory is not None
                    and inventory.size == inventory_size
                    and abs(inventory.modified_timestamp - part.modified) <= mtime_tolerance_seconds
                ):
                    part_matching = True
            archive_files.update((prefix + part.archive_name, prefix + part.inventory_name))
            present += part_present
            matching += part_matching
            # The inventory is sent after its .tar, so a part with a .tar but no
            # inventory is an upload that was cut off, not a different archive.
            differs += part_inventory and not part_matching
        if matching == len(archive.parts):
            identical_archives += 1
            continue
        if archive.member_paths and from_archive.issuperset(archive.member_paths):
            from_archive_files += len(archive.member_paths)
            continue
        if differs:
            status = SyncStatus.ARCHIVE_SHRUNK if _remote_archive_holds_more(archive, remote) else SyncStatus.ARCHIVE_CHANGED
        elif present or matching:
            status = SyncStatus.ARCHIVE_UNFINISHED
        else:
            status = SyncStatus.ARCHIVE_NEW
        items.append(SyncItem(path=archive.relative_folder, status=status, archive=archive))

    # QRIScloud names that Windows cannot tell from another one.
    case_rows: set[str] = set()
    for local_path, remote_paths in _windows_name_clashes(local, remote, archive_files):
        local_record = local.get(local_path) if local_path is not None else None
        paired = (
            len(remote_paths) == 1
            and local_path is not None
            and local_path not in remote
            and local_path not in archived_members
            and local_path not in from_archive
        )
        case_rows.update(remote_paths)
        if paired:
            case_rows.add(local_path)
        for path in remote_paths:
            remote_record = remote[path]
            if (
                local_record is not None
                and local_record.size == remote_record.size
                and abs(local_record.modified_timestamp - remote_record.modified_timestamp) <= mtime_tolerance_seconds
            ):
                identical_files += paired
                continue
            items.append(
                SyncItem(
                    path=local_path if paired else path,
                    status=SyncStatus.CASE_DIFFERS if paired else SyncStatus.CASE_DUPLICATE,
                    local=local_record,
                    remote=remote_record,
                )
            )

    for path in sorted(set(local) | set(remote), key=str.casefold):
        if path in archived_members or path in archive_files or path in case_rows:
            continue
        local_record = local.get(path)
        remote_record = remote.get(path)
        if path in from_archive and remote_record is None:
            from_archive_files += 1
            continue
        if local_record is not None and remote_record is not None:
            same_time = abs(local_record.modified_timestamp - remote_record.modified_timestamp) <= mtime_tolerance_seconds
            if same_time and local_record.size == remote_record.size:
                identical_files += 1
                continue
            if same_time:
                status = SyncStatus.CONFLICT
            elif local_record.modified_timestamp > remote_record.modified_timestamp:
                status = SyncStatus.LOCAL_NEWER
            else:
                status = SyncStatus.REMOTE_NEWER
        elif local_record is not None:
            status = SyncStatus.LOCAL_ONLY
        else:
            status = SyncStatus.REMOTE_ARCHIVE if _is_archive_file(path) else SyncStatus.REMOTE_ONLY
        items.append(SyncItem(path=path, status=status, local=local_record, remote=remote_record))

    plan = SyncPlan(items, identical_files, identical_archives, from_archive_files)
    plan.apply_mode(mode)
    return plan


def _windows_name_clashes(
    local: dict[str, FileRecord], remote: dict[str, FileRecord], skip: set[str]
) -> Iterable[tuple[str | None, list[str]]]:
    """QRIScloud files whose name here is taken by a differently spelled one.

    Gives the local path (None when there is none) and the QRIScloud paths,
    never one that is spelled as it is here. ``normcase`` follows Windows'
    own rules, unlike ``casefold``, which makes "ß" and "ss" the same.
    """
    by_name: dict[str, list[str]] = {}
    for path in sorted(remote):
        if path not in local and path not in skip:
            by_name.setdefault(os.path.normcase(path), []).append(path)
    if not by_name:
        return
    local_paths = {key: path for path in local if (key := os.path.normcase(path)) in by_name}
    for key, paths in by_name.items():
        if key in local_paths or len(paths) > 1:
            yield local_paths.get(key), paths


_PART_SUFFIX = re.compile(r"(\.part\d+)?\.tar$", re.IGNORECASE)


def _remote_archive_holds_more(archive: ArchiveFolderExpectation, remote: dict[str, FileRecord]) -> bool:
    """Whether the archive on QRIScloud looks bigger than the one an upload would write now.

    Uses only the listing: inventories are written from the members, one line
    each, so longer inventories on QRIScloud usually mean files were removed
    here. It only sees a net loss of lines: a folder refilled with as many new
    files looks the same, which is why every archive replacement needs a
    decision anyway. No inventory at all means it cannot be checked, which
    counts as "may".
    """
    prefix = f"{archive.relative_folder}/" if archive.relative_folder else ""
    stems = set()
    for part in archive.parts:
        for name in (part.archive_name, part.legacy_archive_name):
            if name:
                stems.add(_PART_SUFFIX.sub("", name).casefold())
    # Per name: a folder archived under both the current and the pre-1.3.3 name has two sets.
    inventory_bytes = dict.fromkeys(stems, 0)
    for path, record in remote.items():
        if not path.startswith(prefix) or "/" in path[len(prefix):]:
            continue
        name = path[len(prefix):].casefold()
        if not name.endswith(".tar.inventory.txt"):
            continue
        stem = _PART_SUFFIX.sub("", name[: -len(".inventory.txt")])
        if stem in inventory_bytes:
            inventory_bytes[stem] += record.size
    if not any(inventory_bytes.values()):
        return True
    return max(inventory_bytes.values()) > sum(part.inventory_size for part in archive.parts)


def _is_receipt_path(path: str) -> bool:
    return RECEIPT_DIR_NAME in path.split("/")


def _is_archive_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].casefold()
    return name.endswith(".tar") or name.endswith(".tar.inventory.txt")


def write_files_from(records: list[FileRecord], name: str = "sync_selection") -> Path:
    path = app_data_dir() / "filelists" / f"{name}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            delete=False,
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        ) as handle:
            temporary_path = Path(handle.name)
            # NUL-separated for --from0: a name may hold a carriage return.
            for record in records:
                handle.write(rsync_list_entry(record.relative_path))
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path.replace(path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()
    return path


def files_from_argument(path: str | Path, rsync_path: str) -> str:
    return f"--files-from={path_for_rsync(path, rsync_path)}"  # Lists are NUL-separated: pair with --from0.


def _clean_remote_path(remote_path: str) -> str:
    clean = remote_path.lstrip()  # Never the end: a name may end in a space or "\r".
    if not clean:
        raise ValueError("Remote path is required.")
    if not clean.startswith("/"):
        raise ValueError("Remote path must start with '/'.")
    return clean.rstrip("/") or "/"


def _is_reparse_point(stat: os.stat_result) -> bool:
    return is_link_or_junction(stat)


def _manifest_cancelled(cancel_event: CancelSignal | None) -> bool:
    return bool(cancel_event and cancel_event.is_set())


def _report_manifest_progress(callback: ManifestProgressCallback | None, progress: ManifestScanProgress) -> None:
    if callback is not None:
        callback(progress)
