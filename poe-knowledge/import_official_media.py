#!/usr/bin/env python3
"""Import and verify official PoE2 graphic assets into poe-knowledge/media/poe2/."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shutil
import struct
from pathlib import Path
from typing import Any

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
MEDIA_POE2_DIR = WORKSPACE_ROOT / "poe-knowledge" / "media" / "poe2"
INDEX_PATH = MEDIA_POE2_DIR / "index.json"
DEFAULT_SOURCE = Path(__file__).resolve().parents[1] / ".local/imports/default_source"
PACK_SUBDIR = "official-pack"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
IGNORED_EXTS = {".ds_store", ".wedrive", ".wydl", ".wycfg", ".part", ".crdownload", ".tmp"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def inspect_image_header(path: Path) -> tuple[str | None, int, int]:
    """Validate image magic header and extract (format, width, height) using stdlib only."""
    with path.open("rb") as f:
        head = f.read(32)
        if len(head) < 12:
            return None, 0, 0

        # PNG
        if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
            w, h = struct.unpack(">II", head[16:24])
            return "PNG", w, h

        # WEBP
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            chunk = head[12:16]
            if chunk == b"VP8X" and len(head) >= 30:
                w = 1 + int.from_bytes(head[24:27], "little")
                h = 1 + int.from_bytes(head[27:30], "little")
                return "WEBP", w, h
            if chunk == b"VP8 " and len(head) >= 30:
                w = struct.unpack("<H", head[26:28])[0] & 0x3FFF
                h = struct.unpack("<H", head[28:30])[0] & 0x3FFF
                return "WEBP", w, h
            if chunk == b"VP8L" and len(head) >= 25:
                bits = struct.unpack("<I", head[21:25])[0]
                w = (bits & 0x3FFF) + 1
                h = ((bits >> 14) & 0x3FFF) + 1
                return "WEBP", w, h
            return "WEBP", 0, 0

        # JPEG
        if head[:2] == b"\xff\xd8":
            f.seek(2)
            while True:
                marker_prefix = f.read(1)
                if not marker_prefix:
                    break
                while marker_prefix != b"\xff":
                    marker_prefix = f.read(1)
                    if not marker_prefix:
                        return "JPEG", 0, 0
                marker = f.read(1)
                while marker == b"\xff":
                    marker = f.read(1)
                if not marker:
                    break
                m = marker[0]
                if m in (0xD8, 0xD9):
                    continue
                if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    seg = f.read(7)
                    if len(seg) == 7:
                        _, _, h, w = struct.unpack(">HBHH", seg)
                        return "JPEG", w, h
                    break
                seg_len_bytes = f.read(2)
                if len(seg_len_bytes) < 2:
                    break
                seg_len = struct.unpack(">H", seg_len_bytes)[0]
                if seg_len < 2:
                    break
                f.seek(seg_len - 2, 1)
            return "JPEG", 0, 0

    return None, 0, 0


def extract_tags(category: str, sub_parts: list[str], title: str) -> list[str]:
    raw_tokens: list[str] = [category, *sub_parts, title]
    tags: list[str] = []
    seen: set[str] = set()

    def add(tok: str) -> None:
        t = tok.strip()
        if not t or t in seen:
            return
        seen.add(t)
        tags.append(t)

    for item in raw_tokens:
        add(item)
        for part in re.split(r"[-_—–·&，,/\s]+", item):
            p = part.strip()
            if len(p) >= 2:
                add(p)
    return tags


def make_stable_id(rel_posix: str) -> str:
    digest = hashlib.sha1(rel_posix.encode("utf-8")).hexdigest()[:10]
    return f"poe2_pack_{digest}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Import official PoE2 graphic assets into poe-knowledge/media/poe2/")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help="Source folder containing official graphic assets")
    parser.add_argument("--dry-run", action="store_true", help="Scan and report without copying or writing index.json")
    args = parser.parse_args()

    src_root: Path = args.source
    if not src_root.exists():
        raise SystemExit(f"Source directory not found: {src_root}")

    dest_root = MEDIA_POE2_DIR / PACK_SUBDIR
    existing_index: dict[str, Any] = {}
    if INDEX_PATH.exists():
        existing_index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))

    existing_assets: list[dict[str, Any]] = list(existing_index.get("assets") or [])
    preserved_assets = [
        a for a in existing_assets
        if not str(a.get("path", "")).replace("\\", "/").startswith(f"poe-knowledge/media/poe2/{PACK_SUBDIR}/")
    ]
    preserved_sha = {str(a.get("sha256", "")).upper(): a.get("path", "") for a in preserved_assets if a.get("sha256")}

    all_files = sorted(p for p in src_root.rglob("*") if p.is_file())
    skipped_meta: list[str] = []
    skipped_non_image: list[dict[str, Any]] = []
    invalid_images: list[str] = []
    imported_assets: list[dict[str, Any]] = []
    copied_count = 0
    reused_count = 0
    dup_with_existing: list[tuple[str, str]] = []
    sha_seen_in_pack: dict[str, list[str]] = {}
    category_counts: dict[str, int] = {}
    total_bytes = 0

    for src_file in all_files:
        rel_path = src_file.relative_to(src_root)
        rel_posix = rel_path.as_posix()
        ext = src_file.suffix.lower()

        if ext in IGNORED_EXTS or src_file.name.lower() in {".ds_store", ".wedrive", "thumbs.db", "desktop.ini"}:
            skipped_meta.append(rel_posix)
            continue

        if ext not in IMAGE_EXTS:
            skipped_non_image.append({"path": rel_posix, "ext": ext, "bytes": src_file.stat().st_size})
            continue

        fmt, width, height = inspect_image_header(src_file)
        if not fmt:
            invalid_images.append(rel_posix)
            continue

        file_bytes = src_file.stat().st_size
        src_sha = sha256_file(src_file)
        dest_file = dest_root / rel_path
        ws_rel = f"poe-knowledge/media/poe2/{PACK_SUBDIR}/{rel_posix}"

        if not args.dry_run:
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            need_copy = True
            if dest_file.exists() and dest_file.stat().st_size == file_bytes:
                if sha256_file(dest_file) == src_sha:
                    need_copy = False
                    reused_count += 1
            if need_copy:
                shutil.copy2(src_file, dest_file)
                copied_count += 1

        parts = list(rel_path.parts)
        category = parts[0] if len(parts) > 1 else "未分类"
        sub_parts = parts[1:-1] if len(parts) > 2 else []
        subcategory = " / ".join(sub_parts)
        title = src_file.stem.strip()

        source_desc = f"PoE2 官方平面素材包 · {category}"
        if subcategory:
            source_desc += f" / {subcategory}"
        source_desc += f" · {title}"

        tags = extract_tags(category, sub_parts, title)
        note_parts = [f"官方平面素材包归档（来源目录：平面素材/{rel_posix}）"]
        if width and height:
            note_parts.append(f"分辨率 {width}x{height}（{fmt}）")

        if src_sha in preserved_sha:
            dup_with_existing.append((rel_posix, preserved_sha[src_sha]))
        sha_seen_in_pack.setdefault(src_sha, []).append(rel_posix)

        category_counts[category] = category_counts.get(category, 0) + 1
        total_bytes += file_bytes

        imported_assets.append({
            "id": make_stable_id(rel_posix),
            "game": "PoE2",
            "version": "官方素材包",
            "category": category,
            "subcategory": subcategory,
            "title": title,
            "filename": src_file.name,
            "path": ws_rel,
            "source": source_desc,
            "url": "",
            "format": fmt,
            "width": width,
            "height": height,
            "bytes": file_bytes,
            "sha256": src_sha,
            "verified_clean": True,
            "tags": tags,
            "notes": "；".join(note_parts),
        })

    if not imported_assets or invalid_images:
        print(json.dumps({"error": "No valid complete image pack", "invalid": invalid_images}))
        return 1
    final_assets = preserved_assets + imported_assets
    new_index = {
        "schema_version": 2,
        "updated_at": dt.date.today().isoformat(),
        "game": "PoE2",
        "directory": "poe-knowledge/media/poe2/",
        "total_assets": len(final_assets),
        "assets": final_assets,
    }

    if not args.dry_run:
        INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
        INDEX_PATH.write_text(json.dumps(new_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    pack_dups = {k: v for k, v in sha_seen_in_pack.items() if len(v) > 1}
    summary = {
        "dry_run": args.dry_run,
        "source": str(src_root),
        "dest": str(dest_root),
        "preserved_existing": len(preserved_assets),
        "imported_images": len(imported_assets),
        "total_assets_in_index": len(final_assets),
        "copied_files": copied_count,
        "reused_files": reused_count,
        "total_imported_mb": round(total_bytes / (1024 * 1024), 2),
        "category_counts": category_counts,
        "skipped_meta_count": len(skipped_meta),
        "skipped_non_image": skipped_non_image,
        "invalid_images": invalid_images,
        "dup_with_existing_count": len(dup_with_existing),
        "dup_within_pack_groups": len(pack_dups),
        "dup_within_pack_examples": list(pack_dups.values())[:10],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not invalid_images else 1


if __name__ == "__main__":
    raise SystemExit(main())
