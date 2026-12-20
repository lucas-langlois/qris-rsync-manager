"""The last local and QRIScloud folder each profile had open, so the app reopens there."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .paths import app_data_dir
from .profiles import Profile
from .rsync_command import collection_key

LastFolders = dict[str, dict[str, str]]
FOLDER_KINDS = ("local", "remote")


def last_folders_path() -> Path:
    return app_data_dir() / "last_folders.json"


def load_last_folders(path: str | Path | None = None) -> LastFolders:
    """Read the saved folders; a missing or damaged file just means none are remembered."""
    try:
        raw = json.loads(Path(path or last_folders_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    folders: LastFolders = {}
    for profile_name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        kept = {kind: entry[kind] for kind in FOLDER_KINDS if isinstance(entry.get(kind), str) and entry[kind]}
        if kept:
            folders[profile_name] = kept
    return folders


def save_last_folders(folders: LastFolders, path: str | Path | None = None) -> None:
    target = Path(path or last_folders_path())
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(json.dumps(folders, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, target)


def start_remote_path(folders: LastFolders, profile: Profile) -> str:
    """The QRIScloud folder to open for a profile: the last one, if it is in the profile's collection.

    A folder from another collection is ignored, so editing a profile's
    collection opens the new collection rather than the old folder.
    """
    remembered = folders.get(profile.name, {}).get("remote", "")
    try:
        if remembered and collection_key(remembered)[0] == collection_key(profile.remote_path)[0]:
            return remembered
    except ValueError:
        pass
    return profile.remote_path
