from __future__ import annotations

import shlex
from collections import OrderedDict
from dataclasses import dataclass

from .paths import detect_ssh, ssh_host_key_options
from .profiles import Profile
from .rsync_command import KEY_ONLY_OPTIONS, SSH_KEEPALIVE_OPTIONS


# QRISdata collections are a disk cache of the Medici store. A file moved to
# tape keeps its full listed size but leaves only a stub on disk: checked live
# on /data/Q5722, a 7.7 MB photo on tape used 1 block (512 bytes). Reading it
# triggers a slow recall. GPFS stores files of up to about 4 KB inside the
# inode, so they use 0-1 blocks even on disk; they always count as on disk.
BLOCK_BYTES = 512
INODE_DATA_MAX_BYTES = 4096


def is_on_tape(size: int, blocks: int) -> bool:
    return size > INODE_DATA_MAX_BYTES and blocks * BLOCK_BYTES < size // 2


@dataclass
class RemoteEntry:
    kind: str
    name: str
    size: int
    modified: str
    path: str
    # Allocated 512-byte blocks; None when the listing did not include them.
    blocks: int | None = None

    @property
    def on_tape(self) -> bool:
        return self.kind == "f" and self.blocks is not None and is_on_tape(self.size, self.blocks)

    @property
    def is_dir(self) -> bool:
        return self.kind == "d"

    @property
    def type_label(self) -> str:
        if self.kind == "d":
            return "File Folder"
        if self.kind == "l":
            return "Symbolic Link"
        return "File on tape" if self.on_tape else "File"

    @property
    def size_label(self) -> str:
        if self.is_dir:
            return ""
        return format_bytes(self.size)


class RemoteDirectoryCache:
    """Bounded, session-only cache of remote directory listings."""

    def __init__(self, max_directories: int = 64, max_entries: int = 50_000) -> None:
        if max_directories < 1 or max_entries < 1:
            raise ValueError("Remote directory cache limits must be positive.")
        self.max_directories = max_directories
        self.max_entries = max_entries
        self._items: OrderedDict[tuple[tuple[object, ...], str], tuple[RemoteEntry, ...]] = OrderedDict()
        self._entry_count = 0

    def get(self, profile: Profile, remote_path: str) -> list[RemoteEntry] | None:
        key = (remote_cache_namespace(profile), _clean_remote_path(remote_path))
        entries = self._items.get(key)
        if entries is None:
            return None
        self._items.move_to_end(key)
        return list(entries)

    def put(self, profile: Profile, remote_path: str, entries: list[RemoteEntry]) -> None:
        key = (remote_cache_namespace(profile), _clean_remote_path(remote_path))
        previous = self._items.pop(key, None)
        if previous is not None:
            self._entry_count -= len(previous)
        if len(entries) > self.max_entries:
            return
        stored = tuple(entries)
        self._items[key] = stored
        self._entry_count += len(stored)
        while len(self._items) > self.max_directories or self._entry_count > self.max_entries:
            _, removed = self._items.popitem(last=False)
            self._entry_count -= len(removed)

    def invalidate(self, profile: Profile, remote_path: str, subdirectories: bool = False) -> None:
        namespace = remote_cache_namespace(profile)
        path = _clean_remote_path(remote_path)
        prefix = path.rstrip("/") + "/"
        keys = [
            key
            for key in self._items
            if key[0] == namespace and (key[1] == path or (subdirectories and key[1].startswith(prefix)))
        ]
        for key in keys:
            self._entry_count -= len(self._items.pop(key))

    def clear_profile(self, profile: Profile) -> None:
        namespace = remote_cache_namespace(profile)
        keys = [key for key in self._items if key[0] == namespace]
        for key in keys:
            self._entry_count -= len(self._items.pop(key))

    def clear(self) -> None:
        self._items.clear()
        self._entry_count = 0

    def __len__(self) -> int:
        return len(self._items)


def remote_cache_namespace(profile: Profile) -> tuple[object, ...]:
    clean = profile.normalized()
    return (clean.name, clean.username, clean.host, clean.ssh_port, clean.ssh_key_path)


def build_remote_ssh_base(
    profile: Profile,
    ssh_path: str | None = None,
    batch_mode: bool = True,
    key_only: bool = True,
) -> list[str]:
    """ssh up to the remote command. ``key_only=False`` is for Bunya, which also asks for an MFA code."""
    clean = profile.normalized()
    executable = ssh_path or detect_ssh()
    command = [
        executable,
        "-p",
        str(clean.ssh_port),
        *SSH_KEEPALIVE_OPTIONS,
        *(KEY_ONLY_OPTIONS if key_only else []),
        *ssh_host_key_options(executable),
        "-o",
        "ConnectTimeout=15",
    ]
    if batch_mode:
        command.extend(["-o", "BatchMode=yes"])
    if clean.ssh_key_path:
        command.extend(["-i", clean.ssh_key_path])
    command.append(f"{clean.username}@{clean.host}")
    return command


def build_list_remote_entries_command(
    profile: Profile,
    remote_path: str,
    ssh_path: str | None = None,
    batch_mode: bool = True,
) -> list[str]:
    clean_path = _clean_remote_path(remote_path)
    remote_command = (
        f"find {shlex.quote(clean_path)} -mindepth 1 -maxdepth 1 "
        # %b (allocated blocks) tells files on tape apart without reading them.
        "-printf '%y\\t%f\\t%s\\t%TY-%Tm-%Td %TH:%TM\\t%b\\t%p\\n'"
    )
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote_command]


def parse_remote_entries(output: str) -> list[RemoteEntry]:
    entries: list[RemoteEntry] = []
    # Split on "\n" only and keep names whole: a name may end in "\r" or a space.
    for line in output.split("\n"):
        if not line or line.startswith("** WARNING:"):
            continue
        parts = line.split("\t", 5)
        if len(parts) == 6:
            kind, name, size_text, modified, blocks_text, path = parts
            blocks = int(blocks_text) if blocks_text.isdigit() else None
        elif len(parts) == 5:
            # The older listing format, without block counts.
            kind, name, size_text, modified, path = parts
            blocks = None
        else:
            continue
        try:
            size = int(size_text)
        except ValueError:
            size = 0
        entries.append(RemoteEntry(kind=kind, name=name, size=size, modified=modified, path=path, blocks=blocks))
    entries.sort(key=lambda item: (not item.is_dir, item.name.lower()))
    return entries


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        value /= 1024
        if value < 1024:
            return f"{value:.2f} {unit}"
    return f"{value:.2f} PiB"


def build_list_remote_dirs_command(
    profile: Profile,
    remote_path: str,
    ssh_path: str | None = None,
    batch_mode: bool = True,
) -> list[str]:
    clean_path = _clean_remote_path(remote_path)
    remote_command = f"find {shlex.quote(clean_path)} -mindepth 1 -maxdepth 1 -type d -print | sort"
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote_command]


def build_find_remote_dirs_command(
    profile: Profile,
    remote_path: str,
    query: str,
    ssh_path: str | None = None,
    batch_mode: bool = True,
    max_depth: int = 6,
    limit: int = 500,
) -> list[str]:
    clean_path = _clean_remote_path(remote_path)
    clean_query = query.strip()
    if not clean_query:
        raise ValueError("Search text is required.")
    depth = max(1, int(max_depth))
    count = max(1, int(limit))
    pattern = f"*{clean_query}*"
    remote_command = (
        f"find {shlex.quote(clean_path)} -maxdepth {depth} -type d "
        f"-iname {shlex.quote(pattern)} -print | sort | head -{count}"
    )
    return [*build_remote_ssh_base(profile, ssh_path=ssh_path, batch_mode=batch_mode), remote_command]


def _clean_remote_path(remote_path: str) -> str:
    clean = remote_path.lstrip()  # Never the end: a name may end in a space or "\r".
    if not clean:
        raise ValueError("Remote path is required.")
    if not clean.startswith("/"):
        raise ValueError("Remote path must start with '/'.")
    return clean.rstrip("/") or "/"
