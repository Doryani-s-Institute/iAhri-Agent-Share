#!/usr/bin/env python3
"""Import official PoE2 audio OST (into music-library) and video B-Roll (into poe-knowledge/media/poe2)."""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
FFPROBE_BIN = WORKSPACE_ROOT / "tools" / "video-tools" / "ffmpeg" / "bin" / "ffprobe.exe"

AUDIO_SRC = Path(__file__).resolve().parents[1] / ".local/imports/audio_src"
VIDEO_SRC = Path(__file__).resolve().parents[1] / ".local/imports/video_src"
ARTSTATION_VIDEO_SRC = Path(__file__).resolve().parents[1] / ".local/imports/artstation_video_src"

MUSIC_LIB_DIR = WORKSPACE_ROOT / "music-library"
MUSIC_TRACKS_OST_DIR = MUSIC_LIB_DIR / "tracks" / "poe2-ost"
MUSIC_INDEX_PATH = MUSIC_LIB_DIR / "index.json"

MEDIA_POE2_DIR = WORKSPACE_ROOT / "poe-knowledge" / "media" / "poe2"
VIDEO_DEST_ROOT = MEDIA_POE2_DIR / "official-videos"
MEDIA_INDEX_PATH = MEDIA_POE2_DIR / "index.json"

IGNORED_EXTS = {".ds_store", ".wedrive", ".wydl", ".wycfg", ".part", ".crdownload", ".tmp"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def probe_media(path: Path) -> dict[str, Any]:
    res = subprocess.run(
        [
            str(FFPROBE_BIN),
            "-v",
            "error",
            "-show_entries",
            "format=duration,bit_rate:stream=codec_type,codec_name,sample_rate,channels,width,height,r_frame_rate",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if res.returncode != 0:
        return {"ok": False, "error": res.stderr.strip()}
    try:
        data = json.loads(res.stdout or "{}")
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid ffprobe json"}
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(fmt.get("duration") or 0)
    bit_rate = int(float(fmt.get("bit_rate") or 0))
    return {
        "ok": True,
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
        "duration_seconds": round(duration, 2),
        "bit_rate_bps": bit_rate,
        "video_codec": (v_stream or {}).get("codec_name", ""),
        "width": int((v_stream or {}).get("width") or 0),
        "height": int((v_stream or {}).get("height") or 0),
        "audio_codec": (a_stream or {}).get("codec_name", ""),
        "sample_rate_hz": int((a_stream or {}).get("sample_rate") or 0),
        "channels": int((a_stream or {}).get("channels") or 0),
    }


def slugify_id(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", text.strip().lower()).strip("-")
    return s[:64] or "track"


def extract_tags(category: str, sub_parts: list[str], title: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for item in [category, *sub_parts, title]:
        t = item.strip()
        if t and t not in seen:
            seen.add(t)
            tags.append(t)
        for p in re.split(r"[-_—–·&，,/\s【】()（）]+", item):
            p = p.strip()
            if len(p) >= 2 and p not in seen:
                seen.add(p)
                tags.append(p)
    return tags


def process_audio() -> dict[str, Any]:
    MUSIC_TRACKS_OST_DIR.mkdir(parents=True, exist_ok=True)
    music_idx = json.loads(MUSIC_INDEX_PATH.read_text(encoding="utf-8"))
    existing_tracks: list[dict[str, Any]] = list(music_idx.get("tracks") or [])
    preserved = [t for t in existing_tracks if not str(t.get("path", "")).startswith("tracks/poe2-ost/")]
    preserved_shas = {str(t.get("sha256", "")).upper(): t.get("path", "") for t in preserved if t.get("sha256")}

    src_files = sorted(
        p for p in AUDIO_SRC.rglob("*")
        if p.is_file() and p.suffix.lower() not in IGNORED_EXTS
    )

    def _one_audio(src: Path) -> dict[str, Any]:
        info = probe_media(src)
        sha = sha256_file(src)
        size = src.stat().st_size
        # Pure audio MP4 -> save as .m4a (byte-identical container) so all audio tools & HTML5 <audio> recognize natively
        target_ext = ".m4a" if (src.suffix.lower() == ".mp4" and not info.get("has_video")) else src.suffix.lower()
        target_name = src.stem + target_ext
        dest = MUSIC_TRACKS_OST_DIR / target_name
        copied = False
        if not (dest.exists() and dest.stat().st_size == size and sha256_file(dest) == sha):
            shutil.copy2(src, dest)
            copied = True
        title = re.sub(r"^\d+\s*-\s*", "", src.stem).strip()
        tid = "poe2-ost-" + slugify_id(src.stem)
        return {
            "copied": copied,
            "src_rel": src.relative_to(AUDIO_SRC).as_posix(),
            "info": info,
            "entry": {
                "id": tid,
                "title": title,
                "artist": "Kamil Orman-Janowski (PoE2 Official OST)",
                "category": "poe2_ost",
                "category_zh": "PoE2 官方原声 OST",
                "filename": target_name,
                "path": f"tracks/poe2-ost/{target_name}",
                "source_type": "official-pack",
                "license": "GGG Official Creator Asset Pack (PoE2 OST)",
                "style_zh": f"PoE2 官方原声配乐 · {title}",
                "recommended_for": "PoE2 攻略/宣传/剧情/Boss 演示与暗黑氛围铺底",
                "extension": target_ext,
                "bytes": size,
                "sha256": sha,
                "duration_seconds": info.get("duration_seconds", 0),
                "codec": info.get("audio_codec") or "aac",
                "sample_rate_hz": info.get("sample_rate_hz") or 48000,
                "channels": info.get("channels") or 2,
                "bit_rate_bps": info.get("bit_rate_bps") or 0,
            },
        }

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(_one_audio, src_files):
            results.append(res)

    # Ensure unique IDs
    used_ids = {t.get("id", "") for t in preserved}
    ost_entries: list[dict[str, Any]] = []
    sha_groups: dict[str, list[str]] = defaultdict(list)
    title_groups: dict[str, list[str]] = defaultdict(list)
    dup_with_existing: list[tuple[str, str]] = []
    invalid: list[str] = []
    has_video_tracks: list[str] = []
    copied_cnt = 0
    total_bytes = 0

    for r in results:
        e = r["entry"]
        if not r["info"].get("ok"):
            invalid.append(r["src_rel"])
        if r["info"].get("has_video"):
            has_video_tracks.append(r["src_rel"])
        if r["copied"]:
            copied_cnt += 1
        base_id = e["id"]
        cid = base_id
        n = 2
        while cid in used_ids:
            cid = f"{base_id}-{n}"
            n += 1
        e["id"] = cid
        used_ids.add(cid)
        sha_groups[e["sha256"]].append(r["src_rel"])
        title_groups[e["title"].lower()].append(r["src_rel"])
        if e["sha256"] in preserved_shas:
            dup_with_existing.append((r["src_rel"], preserved_shas[e["sha256"]]))
        total_bytes += e["bytes"]
        ost_entries.append(e)

    if not ost_entries or invalid:
        return {"error": "Missing or invalid audio input", "invalid": invalid}
    music_idx["tracks"] = preserved + ost_entries
    music_idx["updated_utc"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    MUSIC_INDEX_PATH.write_text(json.dumps(music_idx, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "preserved_tracks": len(preserved),
        "imported_ost": len(ost_entries),
        "total_tracks": len(music_idx["tracks"]),
        "copied": copied_cnt,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "invalid": invalid,
        "has_video_stream": has_video_tracks,
        "dup_with_existing": dup_with_existing,
        "exact_sha_dups": [v for v in sha_groups.values() if len(v) > 1],
        "same_title_dups": [v for v in title_groups.values() if len(v) > 1],
    }


def process_videos() -> dict[str, Any]:
    VIDEO_DEST_ROOT.mkdir(parents=True, exist_ok=True)
    media_idx = (json.loads(MEDIA_INDEX_PATH.read_text(encoding="utf-8"))
                 if MEDIA_INDEX_PATH.is_file() else {"game": "PoE2", "directory": "poe-knowledge/media/poe2/"})
    existing_assets: list[dict[str, Any]] = list(media_idx.get("assets") or [])
    preserved = [
        a for a in existing_assets
        if not str(a.get("path", "")).replace("\\", "/").startswith("poe-knowledge/media/poe2/official-videos/")
    ]
    preserved_shas = {str(a.get("sha256", "")).upper(): a.get("path", "") for a in preserved if a.get("sha256")}

    tasks: list[tuple[Path, Path]] = []
    skipped_meta = 0
    for src in sorted(VIDEO_SRC.rglob("*")):
        if not src.is_file():
            continue
        if src.suffix.lower() in IGNORED_EXTS or src.name.lower() in {".ds_store", ".wedrive"}:
            skipped_meta += 1
            continue
        rel = src.relative_to(VIDEO_SRC)
        tasks.append((src, rel))

    if ARTSTATION_VIDEO_SRC.exists():
        for src in sorted(ARTSTATION_VIDEO_SRC.rglob("*")):
            if src.is_file() and src.suffix.lower() == ".mp4":
                rel = Path("设定集_ArtStation视频素材") / src.relative_to(ARTSTATION_VIDEO_SRC)
                tasks.append((src, rel))

    def _one_video(item: tuple[Path, Path]) -> dict[str, Any]:
        src, rel = item
        rel_posix = rel.as_posix()
        size = src.stat().st_size
        dest = VIDEO_DEST_ROOT / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Copy first if missing or size differs, then hash destination (avoids double reading 21GB!)
        copied = False
        if not (dest.exists() and dest.stat().st_size == size):
            shutil.copy2(src, dest)
            copied = True
        sha = sha256_file(dest)
        info = probe_media(dest)
        parts = list(rel.parts)
        category = parts[0] if len(parts) > 1 else "未分类视频"
        sub_parts = parts[1:-1] if len(parts) > 2 else []
        subcategory = " / ".join(sub_parts)
        title = src.stem.strip()
        ws_rel = f"poe-knowledge/media/poe2/official-videos/{rel_posix}"
        vid_id = "poe2_vid_" + hashlib.sha1(rel_posix.encode("utf-8")).hexdigest()[:10]
        source_desc = f"PoE2 官方视频素材 · {category}" + (f" / {subcategory}" if subcategory else "") + f" · {title}"
        notes = [f"官方视频素材归档（来源：{rel_posix}）"]
        if info.get("width") and info.get("height"):
            notes.append(f"{info['width']}x{info['height']} {info.get('video_codec','').upper()}")
        if info.get("duration_seconds"):
            notes.append(f"时长 {info['duration_seconds']}s")
        return {
            "copied": copied,
            "rel_posix": rel_posix,
            "ok": info.get("ok", False),
            "entry": {
                "id": vid_id,
                "game": "PoE2",
                "media_type": "video",
                "version": "官方视频素材",
                "category": category,
                "subcategory": subcategory,
                "title": title,
                "filename": src.name,
                "path": ws_rel,
                "source": source_desc,
                "url": "",
                "format": "MP4",
                "codec": info.get("video_codec", ""),
                "width": info.get("width", 0),
                "height": info.get("height", 0),
                "duration_seconds": info.get("duration_seconds", 0),
                "bytes": size,
                "sha256": sha,
                "verified_clean": bool(info.get("ok", False)),
                "tags": extract_tags(category, sub_parts, title),
                "notes": "；".join(notes),
            },
        }

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for res in pool.map(_one_video, tasks):
            results.append(res)

    vid_entries: list[dict[str, Any]] = []
    sha_groups: dict[str, list[str]] = defaultdict(list)
    title_groups: dict[str, list[str]] = defaultdict(list)
    cat_counts: dict[str, int] = defaultdict(int)
    invalid: list[str] = []
    dup_with_existing: list[tuple[str, str]] = []
    copied_cnt = 0
    total_bytes = 0

    for r in results:
        e = r["entry"]
        if not r["ok"]:
            invalid.append(r["rel_posix"])
        if r["copied"]:
            copied_cnt += 1
        cat_counts[e["category"]] += 1
        total_bytes += e["bytes"]
        sha_groups[e["sha256"]].append(r["rel_posix"])
        title_groups[e["title"].lower()].append(r["rel_posix"])
        if e["sha256"] in preserved_shas:
            dup_with_existing.append((r["rel_posix"], preserved_shas[e["sha256"]]))
        vid_entries.append(e)

    if not vid_entries or invalid:
        return {"error": "Missing or invalid video input", "invalid": invalid}
    final_assets = preserved + vid_entries
    media_idx["schema_version"] = 2
    media_idx["updated_at"] = dt.date.today().isoformat()
    media_idx["total_assets"] = len(final_assets)
    media_idx["assets"] = final_assets
    MEDIA_INDEX_PATH.write_text(json.dumps(media_idx, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "preserved_media": len(preserved),
        "imported_videos": len(vid_entries),
        "total_media_in_index": len(final_assets),
        "copied": copied_cnt,
        "skipped_meta": skipped_meta,
        "total_gb": round(total_bytes / (1024 ** 3), 2),
        "category_counts": dict(cat_counts),
        "invalid": invalid,
        "dup_with_existing": dup_with_existing,
        "exact_sha_dups": [v for v in sha_groups.values() if len(v) > 1],
        "same_title_dups": [
            v for v in title_groups.values()
            if len(v) > 1 and len({next(r["entry"]["sha256"] for r in results if r["rel_posix"] == p) for p in v}) > 1
        ],
    }


def main() -> int:
    report = {}
    if AUDIO_SRC.is_dir():
        report["audio"] = process_audio()
    if VIDEO_SRC.is_dir() or ARTSTATION_VIDEO_SRC.is_dir():
        report["video"] = process_videos()
    if not report:
        raise SystemExit("Supply local media under .local/imports/{audio_src,video_src,artstation_video_src}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any("error" in row for row in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
