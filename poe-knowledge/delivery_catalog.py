"""Explicit manifest-driven catalog loader for workbench deliverables."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
import fnmatch
import json
import os
from pathlib import Path
import re
import stat

MANIFEST_FILENAME = "deliveries.json"
ALLOWED_CATEGORIES = frozenset({"video", "doc", "program", "image", "data"})
_FORBIDDEN_NAMES = frozenset({".git", "node_modules"})

_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)$")
_DATE_SUFFIX_RE = re.compile(r"^(.+)_(\d{4}-\d{2}-\d{2})$")
_DATE_ONLY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")

_IO_REPARSE_TAG_SYMLINK = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
_IO_REPARSE_TAG_MOUNT_POINT = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_FILE_ATTRIBUTE_HIDDEN = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2)

__all__ = [
    "ALLOWED_CATEGORIES",
    "MANIFEST_FILENAME",
    "format_delivery_title",
    "iter_deliveries",
]


def _is_valid_iso_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _split_dir_name(dir_name: str) -> tuple[str, str | None]:
    match = _DATE_PREFIX_RE.match(dir_name)
    if match and _is_valid_iso_date(match.group(1)):
        return match.group(2), match.group(1)

    match = _DATE_SUFFIX_RE.match(dir_name)
    if match and _is_valid_iso_date(match.group(2)):
        return match.group(1), match.group(2)

    match = _DATE_ONLY_RE.match(dir_name)
    if match and _is_valid_iso_date(match.group(1)):
        return "", match.group(1)

    return dir_name, None


def format_delivery_title(dir_name: str, custom_title: str | None = None) -> str:
    """Format a delivery title as ``<name>_YYYY-MM-DD`` using the date from ``dir_name``."""
    parsed_name, date_str = _split_dir_name(dir_name)
    override = custom_title.strip() if isinstance(custom_title, str) else ""
    name = override or parsed_name
    if date_str:
        return f"{name}_{date_str}" if name else date_str
    return name


def _lstat_safe(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except OSError:
        return None


def _safe_child(path: Path, *, directory: bool) -> bool:
    """Validate each path component before descending or reading."""
    if not _valid_name(path.name):
        return False
    st = _lstat_safe(path)
    if st is None or getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_HIDDEN:
        return False
    if not directory and st.st_nlink != 1:
        return False
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in (
        _IO_REPARSE_TAG_SYMLINK, _IO_REPARSE_TAG_MOUNT_POINT
    ):
        return False
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(st.st_mode):
        return False
    try:
        return path.resolve(strict=True) == path.parent.resolve(strict=True) / path.name
    except (OSError, RuntimeError):
        return False


def _valid_name(name: str) -> bool:
    return bool(name and not name.startswith(".") and not name.endswith((" ", "."))
                and name.casefold() not in _FORBIDDEN_NAMES and ":" not in name and "\x00" not in name)


def _segments(raw: object) -> list[str]:
    if not isinstance(raw, str) or "**" in raw:
        return []
    parts = raw.replace("\\", "/").split("/")
    return parts if all(_valid_name(part) for part in parts) else []


def _matching_children(parent: Path, part: str, *, directory: bool) -> Iterator[Path]:
    # Prefer exact filenames, including literal square brackets, without enumerating siblings.
    if "*" not in part and "?" not in part:
        candidate = parent / part
        if _safe_child(candidate, directory=directory):
            yield candidate
            return
        if "[" not in part:
            return
    try:
        names = sorted(os.listdir(parent))
    except OSError:
        return
    for name in names:
        if fnmatch.fnmatch(name, part) and _safe_child(parent / name, directory=directory):
            yield parent / name


def _collect_project_files(item: Path, patterns: object) -> list[Path]:
    if not isinstance(patterns, list):
        return []
    files: dict[Path, None] = {}
    for pattern in patterns:
        parts = _segments(pattern)
        if not parts:
            continue
        parents = [item]
        for part in parts[:-1]:
            parents = [p for parent in parents for p in _matching_children(parent, part, directory=True)]
        for parent in parents:
            for path in _matching_children(parent, parts[-1], directory=False):
                files[path] = None
    return list(files)


def iter_deliveries(base_dir: Path) -> Iterator[tuple[Path, str, list[Path]]]:
    """Yield ``(item, title, files)`` for each valid delivery in ``base_dir/deliveries.json``."""
    manifest_path = base_dir / MANIFEST_FILENAME
    if not _safe_child(manifest_path, directory=False):
        return
    entries = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if not isinstance(entries, list):
        raise ValueError(f"{MANIFEST_FILENAME} must contain a JSON array")

    seen: set[Path] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        parts = _segments(entry["path"].rstrip("/\\"))
        if len(parts) != 2 or parts[0] not in ALLOWED_CATEGORIES:
            continue
        item = base_dir.joinpath(*parts)
        if item in seen or not _safe_child(item.parent, directory=True) or not _safe_child(item, directory=True):
            continue
        files = _collect_project_files(item, entry.get("files"))
        if files:
            seen.add(item)
            yield item, format_delivery_title(item.name, entry.get("title")), files
