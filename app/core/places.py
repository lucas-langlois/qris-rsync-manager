"""Moving between folders: back/forward history, favourites, recent folders and path parts."""

from __future__ import annotations

import json
import os
import re
from fnmatch import fnmatchcase
from pathlib import Path, PureWindowsPath

from .paths import app_data_dir

RECENT_LIMIT = 10
PLACE_KINDS = ("local", "remote")
_COLLECTION_ROOTS = ("data", "QRISdata")


class FolderHistory:
    """The folders opened in one pane, like a web browser's Back and Forward."""

    def __init__(self, limit: int = 100) -> None:
        self._limit = limit
        self._paths: list[str] = []
        self._index = -1

    def visit(self, path: str) -> None:
        """Record an opened folder. Opening the current one again changes nothing."""
        if self._index >= 0 and self._paths[self._index] == path:
            return
        self._paths = [*self._paths[: self._index + 1], path][-self._limit :]
        self._index = len(self._paths) - 1

    def can_go(self, step: int) -> bool:
        return 0 <= self._index + step < len(self._paths)

    def peek(self, step: int) -> str:
        """The folder one step back (-1) or forward (+1), or "" at either end."""
        return self._paths[self._index + step] if self.can_go(step) else ""

    def go(self, step: int) -> None:
        if self.can_go(step):
            self._index += step

    def clear(self) -> None:
        self._paths = []
        self._index = -1


def _parts(path: str, kind: str) -> tuple[str, ...]:
    if kind == "local":
        return tuple(part.casefold() for part in PureWindowsPath(path).parts)
    return tuple(part for part in path.split("/") if part)


def add_recent(recent: list[str], path: str, kind: str) -> list[str]:
    """Put *path* first in the recent folders.

    Only the deepest folder of a walk is kept: opening A, A/B and A/B/C leaves
    one entry, and going back up from it adds none.
    """
    parts = _parts(path, kind)
    if not parts:
        return recent
    if recent:
        last = _parts(recent[0], kind)
        if last[: len(parts)] == parts:
            return recent
        if parts[: len(last)] == last:
            recent = recent[1:]
    return [path, *(item for item in recent if _parts(item, kind) != parts)][:RECENT_LIMIT]


def same_folder(first: str, second: str, kind: str) -> bool:
    return _parts(first, kind) == _parts(second, kind)


def places_path() -> Path:
    return app_data_dir() / "places.json"


def load_places() -> dict[str, dict[str, list[str]]]:
    """Return {"favourites": {kind: paths}, "recent": {kind: paths}}; damaged parts read as empty."""
    try:
        raw = json.loads(places_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    result: dict[str, dict[str, list[str]]] = {}
    for group in ("favourites", "recent"):
        stored = raw.get(group) if isinstance(raw, dict) else None
        result[group] = {}
        for kind in PLACE_KINDS:
            paths = stored.get(kind) if isinstance(stored, dict) else None
            result[group][kind] = [item for item in paths if isinstance(item, str) and item] if isinstance(paths, list) else []
    return result


def _save_places(places: dict[str, dict[str, list[str]]]) -> None:
    target = places_path()
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(json.dumps(places, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, target)


def set_favourite(path: str, kind: str, favourite: bool) -> None:
    """Add or remove one favourite, keeping what another open window saved."""
    places = load_places()
    others = [item for item in places["favourites"][kind] if not same_folder(item, path, kind)]
    places["favourites"][kind] = [*others, path] if favourite else others
    _save_places(places)


def save_recent(recent: dict[str, list[str]]) -> None:
    places = load_places()
    places["recent"] = recent
    _save_places(places)


def path_segments(path: str, kind: str) -> list[tuple[str, str]]:
    """Split a folder path into (label, folder to open) steps, outermost first.

    A QRIScloud path starts at its collection: the folder above lists every
    collection and is of no use to most people.
    """
    path = path.strip() if kind == "local" else path.lstrip()
    if not path:
        return []
    if kind == "local":
        pure = PureWindowsPath(path)
        steps = [pure, *pure.parents][::-1]
        if not pure.anchor:
            steps = steps[1:]  # A relative path: drop the "." step.
        return [(step.name or str(step).rstrip("\\") or str(step), str(step)) for step in steps]
    parts = [part for part in path.split("/") if part]
    folders = ["/" + "/".join(parts[: count + 1]) for count in range(len(parts))]
    segments = list(zip(parts, folders))
    if len(parts) >= 2 and parts[0] in _COLLECTION_ROOTS:
        return segments[1:]
    return [("/", "/"), *segments]


def name_matches(name: str, text: str) -> bool:
    """Whether a file name matches the filter box: any part of the name, or a pattern such as *.jpg."""
    name, text = name.casefold(), text.strip().casefold()
    if "*" in text or "?" in text:
        return fnmatchcase(name, text.replace("[", "[[]"))
    return text in name


_DIGITS = re.compile(r"([0-9]+)")


def natural_key(name: str) -> list:
    """Sort key that puts img2 before img10, like File Explorer."""
    return [int(part) if index % 2 else part for index, part in enumerate(_DIGITS.split(name.casefold()))]
