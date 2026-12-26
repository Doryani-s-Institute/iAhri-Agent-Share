"""Versioned archival and diff tracking for PoE1 / PoE2 knowledge assets.

When a game version changes (e.g. PoE2 0.5.5h -> 1.0.0) or existing icons/entries
change during a refresh:
- Old icon binaries are copied into ``poe-knowledge/archive/<game>/<old_version>/``
  before any overwrite so historical assets are never lost.
- Removed upstream entries are kept in ``icon-index.json`` with
  ``status: "archived"`` and ``archived_from`` / ``removed_in`` metadata instead
  of being deleted.
- A structured diff report and version manifest are written under
  ``poe-knowledge/archive/`` for auditability and portal display.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from sync_storage import write_atomically

ROOT = Path(__file__).resolve().parent
VERSIONS_FILE = ROOT / "versions.json"
ARCHIVE_DIR = ROOT / "archive"
MANIFEST_FILE = ARCHIVE_DIR / "manifest.json"


def sanitize_version(version: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (version or "unknown").strip())
    return cleaned.strip("._-") or "unknown"


def load_versions(root: Path = ROOT) -> dict[str, dict[str, Any]]:
    path = root / "versions.json"
    if not path.is_file():
        return {
            "poe1": {"version": "3.30", "league": "", "updated": ""},
            "poe2": {"version": "1.0.0", "league": "", "updated": ""},
        }
    return json.loads(path.read_text(encoding="utf-8"))


def save_versions(versions: dict[str, dict[str, Any]], root: Path = ROOT) -> None:
    write_atomically(
        root / "versions.json",
        (json.dumps(versions, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )


def load_manifest(root: Path = ROOT) -> dict[str, Any]:
    path = root / "archive" / "manifest.json"
    if not path.is_file():
        return {"archives": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(manifest: dict[str, Any], root: Path = ROOT) -> None:
    write_atomically(
        root / "archive" / "manifest.json",
        (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )


def archive_icon_bytes(
    root: Path,
    game: str,
    old_version: str,
    rel_icon_path: str,
    data: bytes,
) -> str:
    """Copy old icon bytes into ``archive/<game>/<old_version>/<rel_icon_path>``."""
    ver_dir = sanitize_version(old_version)
    rel_archive = f"archive/{game}/{ver_dir}/{rel_icon_path}"
    target = root / rel_archive
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != hashlib.sha256(data).hexdigest():
        write_atomically(target, data)
    return rel_archive


def record_archived_icon_version(
    row: dict[str, Any],
    old_version: str,
    archive_path: str,
    old_sha256: str,
    reason: str,
) -> None:
    history = list(row.get("archived_versions") or [])
    entry = {
        "version": old_version,
        "path": archive_path,
        "sha256": old_sha256,
        "reason": reason,
        "archived_at": dt.date.today().isoformat(),
    }
    if not any(h.get("version") == old_version and h.get("sha256") == old_sha256 for h in history):
        history.append(entry)
    row["archived_versions"] = history


def diff_icon_sets(
    previous_rows: list[dict[str, Any]],
    current_rows: list[dict[str, Any]],
    game: str,
    old_version: str,
    new_version: str,
) -> dict[str, Any]:
    """Compare previous and current icon rows for a single game."""
    prev_map = {r["path"]: r for r in previous_rows if r.get("game") == game}
    curr_map = {r["path"]: r for r in current_rows if r.get("game") == game}

    added: list[dict[str, Any]] = []
    icon_changed: list[dict[str, Any]] = []
    metadata_changed: list[dict[str, Any]] = []
    archived_removed: list[dict[str, Any]] = []

    for path, curr in sorted(curr_map.items()):
        prev = prev_map.get(path)
        if prev is None:
            added.append({
                "path": path,
                "category": curr.get("category", ""),
                "group": curr.get("group", ""),
                "names": curr.get("names", {}),
            })
            continue
        old_sha = prev.get("sha256")
        new_sha = curr.get("sha256")
        if old_sha and new_sha and old_sha != new_sha:
            icon_changed.append({
                "path": path,
                "old_sha256": old_sha,
                "new_sha256": new_sha,
                "names": curr.get("names", {}),
            })
        elif prev.get("names") != curr.get("names"):
            metadata_changed.append({
                "path": path,
                "old_names": prev.get("names", {}),
                "new_names": curr.get("names", {}),
            })
        if prev.get("status") != "archived" and curr.get("status") == "archived":
            archived_removed.append({
                "path": path,
                "category": curr.get("category", ""),
                "group": curr.get("group", ""),
                "names": curr.get("names", {}),
                "removed_in": curr.get("removed_in", new_version),
            })

    return {
        "game": game,
        "from_version": old_version,
        "to_version": new_version,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "counts": {
            "previous_total": len(prev_map),
            "current_total": len(curr_map),
            "added": len(added),
            "icon_changed": len(icon_changed),
            "metadata_changed": len(metadata_changed),
            "archived_removed": len(archived_removed),
        },
        "added": added[:200],
        "icon_changed": icon_changed,
        "metadata_changed": metadata_changed[:200],
        "archived_removed": archived_removed,
    }


def write_version_snapshot(
    root: Path,
    game: str,
    old_version: str,
    new_version: str,
    previous_rows: list[dict[str, Any]],
    diff_report: dict[str, Any],
) -> dict[str, Any]:
    """Persist previous version snapshot + diff report and update archive manifest."""
    old_dir = sanitize_version(old_version)
    new_dir = sanitize_version(new_version)
    ver_root = root / "archive" / game / old_dir

    snapshot_rel = f"archive/{game}/{old_dir}/icon-index.snapshot.json"
    game_prev = [r for r in previous_rows if r.get("game") == game]
    if game_prev and not (root / snapshot_rel).is_file():
        write_atomically(
            root / snapshot_rel,
            (json.dumps(game_prev, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )

    diff_rel = f"archive/{game}/{old_dir}/diff-{old_dir}-to-{new_dir}.json"
    write_atomically(
        root / diff_rel,
        (json.dumps(diff_report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )

    manifest = load_manifest(root)
    record = {
        "game": game,
        "from_version": old_version,
        "to_version": new_version,
        "date": dt.date.today().isoformat(),
        "snapshot": snapshot_rel if game_prev else "",
        "diff": diff_rel,
        "counts": diff_report["counts"],
    }
    archives = [
        item for item in manifest.get("archives", [])
        if not (
            item.get("game") == game
            and item.get("from_version") == old_version
            and item.get("to_version") == new_version
            and item.get("date") == record["date"]
        )
    ]
    archives.append(record)
    manifest["archives"] = archives
    save_manifest(manifest, root)
    return record
