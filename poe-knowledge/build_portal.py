#!/usr/bin/env python3
"""Build the offline visual knowledge portal (资料总览.html).

Run from workspace root:
    ./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/build_portal.py
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from delivery_catalog import iter_deliveries
from sync_storage import write_atomically

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
KNOWLEDGE_DIR = WORKSPACE_ROOT / "poe-knowledge"
PORTAL_HTML = WORKSPACE_ROOT / "资料总览.html"
PORTAL_DATA_JS = KNOWLEDGE_DIR / "portal-data.js"
PORTAL_ICONS_JS = KNOWLEDGE_DIR / "portal-icons-data.js"
PORTAL_WIKI_JS = KNOWLEDGE_DIR / "portal-wiki-data.js"
MEDIA_THUMBS_DIR = KNOWLEDGE_DIR / "media" / "thumbnails"
FFMPEG_BIN = WORKSPACE_ROOT / "tools" / "video-tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
GENERATED_GITIGNORED_PATHS = (
    "poe-knowledge/portal-data.js",
    "poe-knowledge/portal-icons-data.js",
    "poe-knowledge/portal-wiki-data.js",
    "poe-knowledge/media/thumbnails/",
    "poe-knowledge/mods/poe1/",
    "poe-knowledge/mods/poe2/",
    "poe-knowledge/mods/js/",
)


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_text(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def rel_from_portal(path: Path) -> str:
    """Return a relative POSIX path from workspace root (资料总览.html) to target path."""
    return path.resolve().relative_to(WORKSPACE_ROOT.resolve()).as_posix()


def to_js_assignment(var_name: str, payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    raw = raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return f"window.{var_name} = {raw};\n"


def collect_icons() -> list[dict[str, Any]]:
    index_items = read_json(KNOWLEDGE_DIR / "icon-index.json", [])
    override_items = read_json(KNOWLEDGE_DIR / "icon-overrides.json", [])
    override_paths = {item.get("path") for item in override_items if isinstance(item, dict)}

    icons: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for raw in index_items:
        if not isinstance(raw, dict):
            continue
        path = raw.get("path", "")
        if not path or path in seen_paths:
            continue
        seen_paths.add(path)
        names = raw.get("names") or {}
        icons.append({
            "game": raw.get("game", ""),
            "category": raw.get("category", ""),
            "group": raw.get("group", ""),
            "section": raw.get("exchange_section", ""),
            "id": raw.get("id", ""),
            "path": f"poe-knowledge/{path}" if path and not path.startswith("poe-knowledge/") else path,
            "zh_CN": names.get("zh_CN", ""),
            "zh_TW": names.get("zh_TW", ""),
            **({"aliases": " ".join(
                part for alias in raw["aliases"]
                for part in [alias.get("id"), *(alias.get("names") or {}).values()] if part
            )} if raw.get("aliases") else {}),
            "en": names.get("en", ""),
            "entry": raw.get("entry", ""),
            "url": raw.get("url", ""),
            "bytes": raw.get("bytes", 0),
            "sha256": raw.get("sha256", ""),
            "override": path in override_paths,
            "version": raw.get("version", ""),
            "status": raw.get("status", "active"),
            "removed_in": raw.get("removed_in", ""),
            "archived_versions": raw.get("archived_versions") or [],
        })

    # Also scan all unindexed icon/UI/affix assets on disk under poe-knowledge/icons/<poe2|poe1>/
    ui_group_labels = {
        "backgrounds": "背景底纹",
        "frames": "边框装饰",
        "rings": "插槽圆环",
        "sockets": "插槽孔位",
        "headers": "标题栏",
        "separators": "分隔线",
        "symbols": "符号徽记",
        "armoury": "武器套组与栏位",
    }
    img_exts = {".png", ".webp", ".jpg", ".jpeg", ".gif", ".svg"}
    for game in ("poe2", "poe1"):
        game_root = KNOWLEDGE_DIR / "icons" / game
        if not game_root.is_dir():
            continue
        for f in sorted(game_root.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in img_exts:
                continue
            rel_from_kb = f.relative_to(KNOWLEDGE_DIR).as_posix()
            if rel_from_kb in seen_paths:
                continue
            seen_paths.add(rel_from_kb)
            parts = f.relative_to(game_root).parts
            cat = parts[0] if len(parts) >= 2 else "misc"
            sub_group = parts[1] if len(parts) >= 3 else cat
            stem = f.stem
            if cat == "ui":
                cn_group = ui_group_labels.get(sub_group, sub_group)
                section = f"官方UI·{cn_group}"
                label = f"{cn_group} · {stem}"
                entry_desc = f"Official UI ({sub_group})"
            elif cat == "affix":
                section = "官方词缀与亵渎素材"
                label = f"亵渎/词缀素材 · {stem}"
                entry_desc = "Official Affix Art"
            else:
                section = f"本地补充·{cat}/{sub_group}"
                label = stem
                entry_desc = f"Local Asset ({cat}/{sub_group})"
            icons.append({
                "game": game,
                "category": cat,
                "group": sub_group,
                "section": section,
                "id": f"{game}/{cat}/{sub_group}/{stem}",
                "path": f"poe-knowledge/{rel_from_kb}",
                "zh_CN": label,
                "zh_TW": label,
                "en": stem,
                "entry": entry_desc,
                "url": "",
                "bytes": f.stat().st_size,
                "sha256": "",
                "override": rel_from_kb in override_paths,
                "version": "",
                "status": "active",
                "removed_in": "",
                "archived_versions": [],
            })
    return icons


def collect_wiki_section(section: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    articles: list[dict[str, Any]] = []
    bodies: dict[str, str] = {}

    for game in ("poe1", "poe2"):
        sec_dir = KNOWLEDGE_DIR / section
        idx_path = sec_dir / game / "wiki-index.json"
        idx = read_json(idx_path, {})
        if not isinstance(idx, dict):
            continue
        for art in idx.get("articles", []):
            art_id = art.get("id", "")
            rel_path = art.get("path", "")
            full_path = sec_dir / rel_path
            key = f"{section}/{game}/{art_id}"
            body = read_text(full_path)
            bodies[key] = body
            articles.append({
                "key": key,
                "section": section,
                "game": game,
                "id": art_id,
                "category": art.get("category", section),
                "topic": art.get("topic", ""),
                "title": art.get("title", art_id),
                "path": f"poe-knowledge/{section}/{rel_path}",
                "href": f"{section}/{rel_path}",
                "source": art.get("source", ""),
                "retrieved": art.get("retrieved", idx.get("retrieved", "")),
                "bytes": len(body.encode("utf-8")),
                "stale": bool(art.get("stale", False)),
            })
    return articles, bodies


def collect_archive_data(archived_samples: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    versions = read_json(KNOWLEDGE_DIR / "versions.json", {})
    manifest = read_json(KNOWLEDGE_DIR / "archive" / "manifest.json", {"archives": []})
    outdated_notes = read_json(KNOWLEDGE_DIR / "outdated-notes.json", [])
    archives: list[dict[str, Any]] = []
    for item in manifest.get("archives", []):
        diff_rel = item.get("diff", "")
        diff_data = read_json(KNOWLEDGE_DIR / diff_rel, {}) if diff_rel else {}
        archives.append({
            **item,
            "diff_detail": {
                "added": (diff_data.get("added") or [])[:40],
                "icon_changed": diff_data.get("icon_changed") or [],
                "metadata_changed": (diff_data.get("metadata_changed") or [])[:40],
                "archived_removed": diff_data.get("archived_removed") or [],
            },
        })
    return {
        "versions": versions if isinstance(versions, dict) else {},
        "archives": list(reversed(archives)),
        "outdated_notes": outdated_notes if isinstance(outdated_notes, list) else [],
        "archived_samples": archived_samples or [],
    }


def collect_mods_index() -> dict[str, Any]:
    data = read_json(KNOWLEDGE_DIR / "mods" / "index.json", {"games": {}})
    return data if isinstance(data, dict) else {"games": {}}


def build_mod_js_bundles() -> int:
    """Generate per-item-class JS files for offline on-demand loading via <script>."""
    mods_root = KNOWLEDGE_DIR / "mods"
    js_root = mods_root / "js"
    written = 0
    for game in ("poe1", "poe2"):
        src_dir = mods_root / game
        if not src_dir.exists():
            continue
        out_dir = js_root / game
        out_dir.mkdir(parents=True, exist_ok=True)
        for src in sorted(src_dir.glob("*.json")):
            dst = out_dir / f"{src.stem}.js"
            if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
                continue
            raw = src.read_text(encoding="utf-8")
            raw = raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
            key = f"{game}/{src.stem}"
            js_text = (
                "window.__MOD_PAYLOADS=window.__MOD_PAYLOADS||{};"
                f"window.__MOD_PAYLOADS[{json.dumps(key)}]={raw};\n"
            )
            write_atomically(dst, js_text.encode("utf-8"))
            written += 1
    return written


def collect_docs() -> list[dict[str, Any]]:
    doc_specs = [
        ("cross-diff", "mechanics", "both", "PoE1 vs PoE2 跨代差异与版本基线对照", KNOWLEDGE_DIR / "cross-game-differences.md"),
        ("mech-poe1", "mechanics", "poe1", "PoE1 核心机制摘要", KNOWLEDGE_DIR / "mechanics/poe1/reference.md"),
        ("mech-poe2", "mechanics", "poe2", "PoE2 核心机制摘要", KNOWLEDGE_DIR / "mechanics/poe2/reference.md"),
        ("mech-readme", "mechanics", "both", "跨代机制总索引与计算入口", KNOWLEDGE_DIR / "mechanics/README.md"),
        ("craft-poe1", "crafting", "poe1", "PoE1 装备工艺参考", KNOWLEDGE_DIR / "crafting/poe1/reference.md"),
        ("craft-poe2", "crafting", "poe2", "PoE2 装备工艺参考", KNOWLEDGE_DIR / "crafting/poe2/reference.md"),
        ("wf-doc", "workflow", "common", "离线攻略制作工作流", WORKSPACE_ROOT / "workflows/DOCUMENT-WORKFLOW.md"),
        ("wf-video", "workflow", "common", "视频剪辑与制作工作流", WORKSPACE_ROOT / "workflows/VIDEO-WORKFLOW.md"),
        ("wf-craft-doc", "workflow", "both", "工艺文档制作流程", WORKSPACE_ROOT / "workflows/crafting-document-workflow.md"),
        ("wf-craft", "workflow", "both", "装备工艺建模与成本流程", WORKSPACE_ROOT / "workflows/crafting-workflow.md"),
        ("wf-selfcheck", "workflow", "common", "工作流自检与迭代机制", WORKSPACE_ROOT / "workflows/SELF-CHECK.md"),
        ("wf-issues", "workflow", "common", "问题台账（ISSUES）", WORKSPACE_ROOT / "workflows/ISSUES.md"),
    ]
    docs: list[dict[str, Any]] = []
    for doc_id, section, game, title, path in doc_specs:
        if not path.exists():
            continue
        content = read_text(path)
        docs.append({
            "id": doc_id,
            "section": section,
            "game": game,
            "title": title,
            "rel_workspace": path.relative_to(WORKSPACE_ROOT).as_posix(),
            "href": rel_from_portal(path),
            "bytes": len(content.encode("utf-8")),
            "mtime": dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
            "content": content,
        })
    return docs


def collect_pob_snapshots() -> list[dict[str, Any]]:
    snapshots: list[dict[str, Any]] = []
    p1 = read_json(KNOWLEDGE_DIR / "mechanics/poe1/pob/manifest.json")
    if isinstance(p1, dict):
        snapshots.append({
            "game": "poe1",
            "title": "PoE1 PoB 源码快照（同源路线 A 引擎）",
            "version": p1.get("release") or p1.get("version") or p1.get("tag") or "v2.69.1",
            "tree_version": p1.get("tree_version") or "3.30",
            "path": "poe-knowledge/mechanics/poe1/pob/",
            "cli": "./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode inspect --xml <build.xml>",
            "files_count": len(p1.get("files", [])) if isinstance(p1.get("files"), list) else 0,
        })
    p2 = read_json(KNOWLEDGE_DIR / "mechanics/poe2/pob/snapshot.json")
    if isinstance(p2, dict):
        raw_tree = str(p2.get("tree_version") or p2.get("treeVersion") or "1.0").replace("_", ".")
        snapshots.append({
            "game": "poe2",
            "title": "PoE2 PoB 源码快照（同源路线 A 引擎）",
            "version": p2.get("latestStableRelease") or p2.get("version") or p2.get("commit", "")[:12] or "v0.26.0",
            "tree_version": raw_tree,
            "path": "poe-knowledge/mechanics/poe2/pob/",
            "cli": "./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe2 --mode inspect --url <pob分享链>",
            "files_count": len(p2.get("files", [])) if isinstance(p2.get("files"), list) else 0,
        })
    return snapshots


def _generate_one_thumb(task: tuple[Path, Path, bool]) -> bool:
    src, dst, is_video = task
    if dst.exists() and dst.stat().st_size > 0:
        return True
    if not FFMPEG_BIN.exists():
        return False
    tmp = dst.with_suffix(".tmp.webp")
    attempts = [["-ss", "1"], []] if is_video else [[]]
    for extra in attempts:
        try:
            cmd = [
                str(FFMPEG_BIN),
                "-y",
                "-v",
                "error",
                *extra,
                "-i",
                str(src),
                "-vf",
                "scale='min(480,iw)':-2",
                "-frames:v",
                "1",
                "-c:v",
                "libwebp",
                "-quality",
                "78",
                "-compression_level",
                "4",
                str(tmp),
            ]
            res = subprocess.run(cmd, capture_output=True, timeout=30)
            if res.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                tmp.replace(dst)
                return True
        except Exception:
            pass
    try:
        if tmp.exists():
            tmp.unlink()
    except OSError:
        pass
    return False


def collect_official_media() -> list[dict[str, Any]]:
    media_root = KNOWLEDGE_DIR / "media"
    if not media_root.exists():
        return []
    result: list[dict[str, Any]] = []
    thumb_jobs: list[tuple[int, Path, Path]] = []
    MEDIA_THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    for idx_path in sorted(media_root.glob("*/index.json")):
        idx = read_json(idx_path, {})
        if not isinstance(idx, dict):
            continue
        default_game = str(idx.get("game") or idx_path.parent.name).strip()
        for a in idx.get("assets", []) or []:
            if not isinstance(a, dict):
                continue
            rel_path = str(a.get("path") or "").strip().replace("\\", "/")
            if not rel_path and a.get("filename"):
                rel_path = f"poe-knowledge/media/{idx_path.parent.name}/{a['filename']}"
            full_path = WORKSPACE_ROOT / rel_path if rel_path else None
            exists = bool(full_path and full_path.exists())
            game_raw = str(a.get("game") or default_game).strip()
            game_norm = "poe1" if "1" in game_raw.lower() and "2" not in game_raw.lower() else "poe2"
            size_bytes = int(a.get("bytes") or (full_path.stat().st_size if exists and full_path else 0))
            width = int(a.get("width") or 0)
            height = int(a.get("height") or 0)
            sha = str(a.get("sha256") or "")
            media_type = str(a.get("media_type") or "").strip().lower()
            if not media_type:
                media_type = "video" if (full_path and full_path.suffix.lower() in {".mp4", ".webm", ".mov", ".mkv"}) else "image"
            is_video = media_type == "video"
            item_idx = len(result)
            thumb_href = ""
            if exists and full_path and (is_video or size_bytes >= 250_000 or width > 640):
                key = (sha[:16] if sha else hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:16]).lower()
                thumb_path = MEDIA_THUMBS_DIR / f"{key}.webp"
                if thumb_path.exists() and thumb_path.stat().st_size > 0:
                    thumb_href = rel_from_portal(thumb_path)
                else:
                    thumb_jobs.append((item_idx, full_path, thumb_path, is_video))
            result.append({
                "id": str(a.get("id") or ""),
                "game": game_norm,
                "game_label": game_raw or game_norm.upper(),
                "media_type": media_type,
                "version": str(a.get("version") or ""),
                "category": str(a.get("category") or ""),
                "subcategory": str(a.get("subcategory") or ""),
                "title": str(a.get("title") or ""),
                "filename": str(a.get("filename") or (full_path.name if full_path else "")),
                "workspace_path": rel_path,
                "href": rel_from_portal(full_path) if full_path else rel_path,
                "thumb_href": thumb_href,
                "source": str(a.get("source") or ""),
                "url": str(a.get("url") or ""),
                "format": str(a.get("format") or ""),
                "codec": str(a.get("codec") or ""),
                "width": width,
                "height": height,
                "duration_seconds": round(float(a.get("duration_seconds") or 0), 1),
                "bytes": size_bytes,
                "sha256": sha,
                "verified_clean": bool(a.get("verified_clean", False)),
                "tags": list(a.get("tags") or []),
                "notes": str(a.get("notes") or ""),
                "exists": exists,
            })
    if thumb_jobs and FFMPEG_BIN.exists():
        print(f"Generating {len(thumb_jobs)} media thumbnails (480px WebP)...")
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futs = {pool.submit(_generate_one_thumb, (src, dst, is_vid)): (idx, dst) for idx, src, dst, is_vid in thumb_jobs}
            for fut in concurrent.futures.as_completed(futs):
                idx, dst = futs[fut]
                if fut.result() and dst.exists():
                    result[idx]["thumb_href"] = rel_from_portal(dst)
    return result


def collect_music() -> list[dict[str, Any]]:
    music_dir = WORKSPACE_ROOT / "music-library"
    idx = read_json(music_dir / "index.json", {})
    tracks = idx.get("tracks", []) if isinstance(idx, dict) else []
    result: list[dict[str, Any]] = []
    for t in tracks:
        rel_track = t.get("path", "")
        full_path = music_dir / rel_track
        result.append({
            "id": t.get("id", ""),
            "filename": t.get("filename", ""),
            "workspace_path": f"music-library/{rel_track}",
            "href": rel_from_portal(full_path) if full_path.exists() else f"music-library/{rel_track}",
            "extension": t.get("extension", ""),
            "duration_seconds": round(float(t.get("duration_seconds", 0)), 1),
            "codec": t.get("codec", ""),
            "sample_rate_hz": t.get("sample_rate_hz", 0),
            "channels": t.get("channels", 0),
            "bit_rate_bps": t.get("bit_rate_bps", 0),
            "bytes": t.get("bytes", 0),
            "exists": full_path.exists(),
        })
    return result


def template_projects(archived: bool):
    """Only registered, active previews are eligible for reuse."""
    registry = read_json(WORKSPACE_ROOT / "templates/registry.json", {})
    folders = {}
    if archived:
        base = WORKSPACE_ROOT / "templates/archive"
        for cat in sorted(base.iterdir()) if base.is_dir() else ():
            if cat.is_dir():
                for item in sorted(cat.iterdir()):
                    if item.is_dir():
                        folders[item] = sorted(f for f in item.rglob("*") if f.is_file())
    for row in registry.get("templates", []):
        active = row.get("reusable") is True and row.get("status") == "active"
        if (archived and active) or (not archived and not active):
            continue
        paths = [row.get(k) for k in ("preview_path", "source_path", "outro_path", "spec_path")]
        for value in paths + row.get("additional_previews", []):
            rel = Path(value or "")
            if len(rel.parts) < 4 or rel.parts[0] != "templates" or rel.parts[1] not in ("card", "doc", "video") or ".." in rel.parts:
                continue
            path = WORKSPACE_ROOT / rel
            item = WORKSPACE_ROOT.joinpath(*rel.parts[:3])
            if path.is_file() and path not in folders.setdefault(item, []):
                folders[item].append(path)
    for item, files in folders.items():
        if files:
            yield item, item.name, files


def scan_library_folder(
    base_dir: Path, kind: str, text_store: dict[str, str] | None = None, *, archived: bool = False
) -> list[dict[str, Any]]:
    """Select listed assets before reading metadata or embedding text."""
    groups: dict[str, list[dict[str, Any]]] = {}
    img_exts = {".png", ".webp", ".jpg", ".jpeg", ".gif"}
    vid_exts = {".mp4", ".mov", ".mkv", ".webm"}
    txt_exts = {".md", ".txt", ".csv", ".srt", ".json"}

    def build_file_meta(f: Path, base: Path) -> dict[str, Any]:
        ext = f.suffix.lower()
        rel_name = f.relative_to(base).as_posix() if base.is_dir() else f.name
        size = f.stat().st_size
        text_key = ""
        if text_store is not None and ext in txt_exts and size <= 80_000:
            text_key = f"sample-text/{f.relative_to(WORKSPACE_ROOT).as_posix()}"
            text_store[text_key] = read_text(f)
        return {
            "name": rel_name,
            "href": rel_from_portal(f),
            "workspace_path": f.relative_to(WORKSPACE_ROOT).as_posix(),
            "ext": ext,
            "bytes": size,
            "text_key": text_key,
        }

    projects = iter_deliveries(base_dir) if kind == "output" else template_projects(archived)
    for item, title, files in projects:
        cat_dir = item.parent
        entries = groups.setdefault(cat_dir.name, [])
        metas = [build_file_meta(f, item) for f in files]
        # Prefer shallow files first for preview selection
        metas_shallow = sorted(metas, key=lambda m: (m["name"].count("/"), m["name"]))
        images = [m for m in metas_shallow if m["ext"] in img_exts]
        videos = [m for m in metas_shallow if m["ext"] in vid_exts]
        htmls = [m for m in metas_shallow if m["ext"] == ".html"]
        texts = [m for m in metas_shallow if m["text_key"]]
        total_size = sum(m["bytes"] for m in metas)

        entries.append({
            "kind": kind,
            "category": cat_dir.name,
            "name": title,
            "is_dir": item.is_dir(),
            "workspace_path": item.relative_to(WORKSPACE_ROOT).as_posix(),
            "file_count": len(metas),
            "bytes": total_size,
            "mtime": dt.datetime.fromtimestamp(max(f.stat().st_mtime for f in files)).strftime("%Y-%m-%d"),
            "preview_img": images[0]["href"] if images else "",
            "preview_vid": videos[0]["href"] if videos else "",
            "html_href": htmls[0]["href"] if htmls else "",
            "video_href": videos[0]["href"] if videos else "",
            "images": images[:40],
            "videos": videos[:20],
            "htmls": htmls[:10],
            "texts": texts[:20],
            "top_files": metas,
        })
    return [
        {"kind": kind, "category": cat, "workspace_path": (base_dir / cat).relative_to(WORKSPACE_ROOT).as_posix(), "entries": entries}
        for cat, entries in groups.items()
    ]


def build_commands() -> list[dict[str, str]]:
    return [
        {
            "title": "刷新本可视化资料库",
            "desc": "新增图标、UI 纹理、Wiki、音乐、模板或交付物后一键重新聚合",
            "cmd": "./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/build_portal.py",
        },
        {
            "title": "启动 PoE2 三语联动工作台",
            "desc": "启动 poe-knowledge/kb/poe2_trilingual.db 对应的本地三语检索与 workbench.html",
            "cmd": ".\\poe-knowledge\\启动三语联动工作台.cmd",
        },
        {
            "title": "检索或校验可复用模板库",
            "desc": "校验 templates/registry.json 完整性或按分类/名称查找挡板与卡片模板",
            "cmd": "./tools/resolve-template.ps1 -ValidateRegistry -Json",
        },
        {
            "title": "PoE1 无头构筑解析与计算（路线 A pob-bridge）",
            "desc": "基于官方 MIT PoB1 + LuaJIT 一次输出 DPS/EHP 与装备/技能/天赋详情",
            "cmd": "./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode inspect --xml <build.xml>",
        },
        {
            "title": "PoE2 无头构筑解析与计算（路线 A pob-bridge）",
            "desc": "直接拉取 PoB 分享链或本地导入码完成 PoE2 1.0 全量解析与计算",
            "cmd": "./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe2 --mode inspect --url <pob分享链>",
        },
        {
            "title": "PoE2 1.0 无头天赋路线求解与高清出图",
            "desc": "Steiner 最优路径、S01–S60 寻孔与离线 HTML 高清截图",
            "cmd": "./tools/poe-kit/passive-solver/passive_solver.cmd info",
        },
        {
            "title": "同步两代机制 Wiki 快照",
            "desc": "更新 poe-knowledge/mechanics 下的 PoE1/PoE2 离线 Wiki",
            "cmd": "./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/sync_mechanics_wiki.py",
        },
        {
            "title": "同步两代工艺 Wiki 快照",
            "desc": "更新 poe-knowledge/crafting 下的 PoE1/PoE2 工艺 Wiki",
            "cmd": "./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/sync_mechanics_wiki.py --section crafting",
        },
        {
            "title": "运行工作区自检脚本",
            "desc": "按模块或全量检查视频、文档、知识库与工具入口",
            "cmd": "./workflows/self-check.ps1 -Scope All",
        },
    ]


def build_html() -> str:
    return r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>PoE 工作区资料库门户</title>
<style>
  :root {
    --bg: #0c0e14;
    --bg-elev: #131722;
    --bg-card: #181d2b;
    --bg-hover: #1f2638;
    --border: #273046;
    --border-strong: #3a4766;
    --text: #e6ebf5;
    --text-dim: #9aa7c2;
    --text-muted: #6c7a96;
    --gold: #d9ac56;
    --gold-soft: rgba(217, 172, 86, 0.14);
    --poe1: #e56b50;
    --poe1-soft: rgba(229, 107, 80, 0.16);
    --poe2: #4ea8de;
    --poe2-soft: rgba(78, 168, 222, 0.16);
    --green: #48bb78;
    --green-soft: rgba(72, 187, 120, 0.15);
    --radius: 10px;
    --shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
    --font-sans: "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
    --font-mono: "Cascadia Code", Consolas, "Courier New", monospace;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; height: 100%;
    background: var(--bg); color: var(--text);
    font-family: var(--font-sans); font-size: 14px; line-height: 1.55;
  }
  a { color: var(--gold); text-decoration: none; }
  a:hover { text-decoration: underline; }
  button, input, select { font: inherit; color: inherit; }

  .app {
    display: grid;
    grid-template-columns: 236px 1fr;
    grid-template-rows: 60px 1fr;
    height: 100vh;
    overflow: hidden;
  }

  /* Topbar */
  .topbar {
    grid-column: 1 / -1;
    display: flex; align-items: center; gap: 14px;
    padding: 0 18px;
    background: var(--bg-elev);
    border-bottom: 1px solid var(--border);
    z-index: 20;
  }
  .brand {
    display: flex; align-items: center; gap: 10px;
    min-width: 218px; font-weight: 700; letter-spacing: 0.3px;
  }
  .brand-mark {
    width: 30px; height: 30px; border-radius: 8px;
    background: linear-gradient(135deg, #d9ac56, #8f5d1f);
    color: #10131c; display: grid; place-items: center; font-weight: 900; font-size: 14px;
  }
  .brand small { display: block; font-size: 11px; color: var(--text-muted); font-weight: 400; }

  .search-wrap {
    flex: 1; max-width: 580px; position: relative;
  }
  .search-input {
    width: 100%; height: 36px; padding: 0 72px 0 34px;
    background: var(--bg); border: 1px solid var(--border);
    border-radius: 8px; outline: none; transition: border-color .15s;
  }
  .search-input:focus { border-color: var(--gold); }
  .search-icon {
    position: absolute; left: 11px; top: 50%; transform: translateY(-50%);
    color: var(--text-muted); pointer-events: none; font-size: 13px;
  }
  .search-kbd {
    position: absolute; right: 9px; top: 50%; transform: translateY(-50%);
    font-size: 11px; color: var(--text-muted);
    border: 1px solid var(--border); border-radius: 4px; padding: 1px 6px;
    background: var(--bg-elev);
  }

  .game-pills {
    display: flex; gap: 6px; background: var(--bg);
    padding: 3px; border-radius: 8px; border: 1px solid var(--border);
  }
  .pill {
    border: 0; background: transparent; color: var(--text-dim);
    padding: 4px 10px; border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600;
  }
  .pill.active { background: var(--bg-hover); color: var(--text); }
  .pill[data-game="poe1"].active { background: var(--poe1-soft); color: var(--poe1); }
  .pill[data-game="poe2"].active { background: var(--poe2-soft); color: var(--poe2); }

  .meta-stamp { margin-left: auto; font-size: 12px; color: var(--text-muted); white-space: nowrap; }

  /* Sidebar */
  .sidebar {
    background: var(--bg-elev);
    border-right: 1px solid var(--border);
    padding: 12px 10px;
    overflow-y: auto;
    display: flex; flex-direction: column; gap: 4px;
  }
  .nav-group-label {
    font-size: 11px; text-transform: uppercase; letter-spacing: 0.7px;
    color: var(--text-muted); padding: 10px 10px 4px;
  }
  .nav-btn {
    width: 100%; display: flex; align-items: center; justify-content: space-between;
    gap: 8px; padding: 9px 11px; border: 1px solid transparent;
    border-radius: 8px; background: transparent; cursor: pointer;
    text-align: left; color: var(--text-dim); transition: .12s;
  }
  .nav-btn:hover { background: var(--bg-hover); color: var(--text); }
  .nav-btn.active {
    background: var(--gold-soft); border-color: rgba(217, 172, 86, 0.35);
    color: var(--gold); font-weight: 600;
  }
  .nav-badge {
    font-size: 11px; padding: 1px 7px; border-radius: 99px;
    background: var(--bg); color: var(--text-muted);
  }
  .nav-btn.active .nav-badge { background: rgba(217, 172, 86, 0.22); color: var(--gold); }

  /* Main */
  .main {
    overflow-y: auto;
    padding: 20px 24px 48px;
  }
  .section-head {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; margin-bottom: 16px;
  }
  .section-head h1 { margin: 0; font-size: 20px; font-weight: 700; }
  .section-head p { margin: 2px 0 0; color: var(--text-dim); font-size: 13px; }

  /* Cards & Grids */
  .stat-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(175px, 1fr));
    gap: 12px; margin-bottom: 20px;
  }
  .stat-card {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 14px 16px; cursor: pointer;
    transition: transform .12s, border-color .12s;
  }
  .stat-card:hover { transform: translateY(-2px); border-color: var(--gold); }
  .stat-num { font-size: 26px; font-weight: 800; color: var(--gold); line-height: 1.2; }
  .stat-label { font-size: 13px; color: var(--text); margin-top: 4px; font-weight: 600; }
  .stat-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }

  .panel {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 16px; margin-bottom: 16px;
  }
  .panel h2 { margin: 0 0 12px; font-size: 15px; font-weight: 700; color: var(--text); }

  .cmd-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 10px;
  }
  .cmd-card {
    background: var(--bg); border: 1px solid var(--border);
    border-radius: 8px; padding: 11px 12px;
  }
  .cmd-card-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .cmd-title { font-weight: 600; font-size: 13px; }
  .cmd-desc { font-size: 12px; color: var(--text-muted); margin: 3px 0 7px; }
  .cmd-code {
    font-family: var(--font-mono); font-size: 11.5px; color: #b9d7ff;
    background: #0a0d13; border: 1px solid var(--border); border-radius: 6px;
    padding: 6px 8px; overflow-x: auto; white-space: nowrap;
  }

  .btn {
    border: 1px solid var(--border-strong); background: var(--bg-hover);
    color: var(--text); padding: 5px 11px; border-radius: 6px;
    cursor: pointer; font-size: 12px; display: inline-flex; align-items: center; gap: 5px;
    transition: .12s;
  }
  .btn:hover { border-color: var(--gold); color: var(--gold); }
  .btn-primary { background: var(--gold-soft); border-color: rgba(217, 172, 86, 0.5); color: var(--gold); }
  .btn-sm { padding: 3px 8px; font-size: 11.5px; }

  .tag {
    display: inline-block; font-size: 11px; padding: 1px 7px; border-radius: 99px;
    font-weight: 600; background: var(--bg-hover); color: var(--text-dim);
  }
  .tag-poe1 { background: var(--poe1-soft); color: var(--poe1); }
  .tag-poe2 { background: var(--poe2-soft); color: var(--poe2); }
  .tag-gold { background: var(--gold-soft); color: var(--gold); }
  .tag-green { background: var(--green-soft); color: var(--green); }

  /* Toolbar / Filters */
  .toolbar {
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
    margin-bottom: 14px;
  }
  .select, .input-sm {
    height: 32px; padding: 0 10px; background: var(--bg-card);
    border: 1px solid var(--border); border-radius: 7px; outline: none; font-size: 12.5px;
  }
  .select:focus, .input-sm:focus { border-color: var(--gold); }

  .tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 14px; }
  .tab {
    padding: 6px 12px; border-radius: 7px; border: 1px solid var(--border);
    background: var(--bg-card); color: var(--text-dim); cursor: pointer; font-size: 13px;
  }
  .tab.active {
    background: var(--gold-soft); border-color: rgba(217, 172, 86, 0.45);
    color: var(--gold); font-weight: 600;
  }

  /* Icon Gallery */
  .icon-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
    gap: 10px;
  }
  .icon-card {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: 9px; padding: 10px 8px 8px; cursor: pointer;
    display: flex; flex-direction: column; align-items: center; gap: 6px;
    text-align: center; transition: .12s; position: relative;
  }
  .icon-card:hover { border-color: var(--gold); background: var(--bg-hover); transform: translateY(-1px); }
  .icon-thumb-box {
    width: 56px; height: 56px; border-radius: 8px;
    background: radial-gradient(circle, #22293d 0%, #121622 100%);
    display: grid; place-items: center; overflow: hidden;
  }
  .icon-thumb-box img { max-width: 48px; max-height: 48px; object-fit: contain; }
  .icon-name {
    font-size: 12px; font-weight: 600; color: var(--text);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; width: 100%;
  }
  .icon-sub {
    font-size: 11px; color: var(--text-muted);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; width: 100%;
  }
  .icon-corner { position: absolute; top: 6px; right: 6px; font-size: 10px; padding: 0 5px; }

  .pager {
    display: flex; align-items: center; justify-content: center; gap: 10px;
    margin-top: 16px;
  }

  /* Catalog / Lists */
  .card-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
    gap: 12px;
  }
  .item-card {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 13px 14px;
    display: flex; flex-direction: column; gap: 8px;
  }
  .item-card-head { display: flex; align-items: center; gap: 10px; }
  .item-card-head img { width: 38px; height: 38px; object-fit: contain; background: var(--bg); border-radius: 7px; padding: 3px; }
  .item-title { font-weight: 700; font-size: 14px; }
  .item-meta { font-size: 12px; color: var(--text-muted); }

  /* Wiki List */
  .wiki-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 10px;
  }
  .wiki-card {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: 8px; padding: 11px 13px; cursor: pointer; transition: .12s;
  }
  .wiki-card:hover { border-color: var(--gold); background: var(--bg-hover); }

  /* Markdown Reader */
  .md-layout { display: grid; grid-template-columns: 1fr 220px; gap: 16px; align-items: start; }
  .md-body {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 20px 24px; overflow-x: auto;
  }
  .md-toc {
    position: sticky; top: 12px; background: var(--bg-card);
    border: 1px solid var(--border); border-radius: var(--radius);
    padding: 12px; max-height: calc(100vh - 120px); overflow-y: auto;
  }
  .md-toc-title { font-size: 12px; font-weight: 700; color: var(--text-muted); margin-bottom: 8px; }
  .md-toc a {
    display: block; font-size: 12px; color: var(--text-dim); padding: 3px 0;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .md-toc a:hover { color: var(--gold); }
  .md-body h1, .md-body h2, .md-body h3 { color: #f3f6fc; margin-top: 1.2em; margin-bottom: 0.5em; }
  .md-body h1 { font-size: 20px; border-bottom: 1px solid var(--border); padding-bottom: 6px; margin-top: 0; }
  .md-body h2 { font-size: 16px; color: var(--gold); }
  .md-body h3 { font-size: 14.5px; }
  .md-body p { margin: 0.55em 0; }
  .md-body ul, .md-body ol { padding-left: 20px; margin: 0.5em 0; }
  .md-body code {
    font-family: var(--font-mono); font-size: 12px;
    background: #0b0e15; padding: 1px 5px; border-radius: 4px; color: #b9d7ff;
  }
  .md-body pre {
    background: #0a0d13; border: 1px solid var(--border); border-radius: 8px;
    padding: 12px; overflow-x: auto;
  }
  .md-body pre code { background: none; padding: 0; }
  .md-body table { width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 13px; }
  .md-body th, .md-body td {
    border: 1px solid var(--border); padding: 7px 10px; text-align: left; vertical-align: top;
  }
  .md-body th { background: var(--bg-elev); color: var(--gold); }
  .md-body blockquote {
    margin: 10px 0; padding: 8px 14px; border-left: 3px solid var(--gold);
    background: rgba(217, 172, 86, 0.08); color: var(--text-dim);
  }

  /* Music */
  .track-card {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 14px 16px;
    display: flex; flex-direction: column; gap: 10px; margin-bottom: 10px;
  }
  .track-top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
  .track-card audio { width: 100%; height: 36px; filter: invert(0.88) hue-rotate(180deg); }

  /* Project Folder Cards (Level 1) + Asset Gallery (Level 2) */
  .folder-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(248px, 1fr)); gap: 14px;
  }
  .folder-card {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: 10px; padding: 10px; cursor: pointer;
    display: flex; flex-direction: column; gap: 8px; transition: .13s;
  }
  .folder-card:hover { border-color: var(--gold); background: var(--bg-hover); transform: translateY(-2px); }
  .folder-thumb {
    aspect-ratio: 16 / 9; border-radius: 7px; background: #0c1018;
    display: grid; place-items: center; overflow: hidden; position: relative;
  }
  .folder-thumb img, .folder-thumb video { width: 100%; height: 100%; object-fit: cover; display: block; }
  .folder-badges {
    position: absolute; top: 6px; right: 6px; display: flex; gap: 4px;
  }
  .folder-pill {
    font-size: 10.5px; font-weight: 600; padding: 1px 6px; border-radius: 99px;
    background: rgba(12, 14, 20, 0.85); color: var(--text);
    border: 1px solid rgba(255,255,255,0.12);
  }
  .folder-title-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .folder-name { font-size: 13.5px; font-weight: 700; min-width: 0; overflow-wrap: anywhere; line-height: 1.5; }
  .folder-meta { font-size: 11.5px; color: var(--text-muted); }
  .breadcrumb-bar {
    display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 14px;
    padding: 9px 13px; background: var(--bg-card); border: 1px solid var(--border); border-radius: 9px;
  }

  .asset-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(172px, 1fr)); gap: 11px;
  }
  .asset-card {
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: 9px; padding: 8px; cursor: pointer;
    display: flex; flex-direction: column; gap: 6px;
    transition: .12s; position: relative;
  }
  .asset-card:hover { border-color: var(--gold); background: var(--bg-hover); transform: translateY(-1px); }
  .asset-thumb {
    aspect-ratio: 16 / 10; border-radius: 6px; background: #0c1018;
    display: grid; place-items: center; overflow: hidden; position: relative;
  }
  .asset-thumb img, .asset-thumb video { width: 100%; height: 100%; object-fit: cover; display: block; }
  .asset-play-dot {
    position: absolute; width: 32px; height: 32px; border-radius: 50%;
    background: rgba(12, 14, 20, 0.78); border: 1.5px solid var(--gold);
    color: var(--gold); display: grid; place-items: center; font-size: 13px; padding-left: 2px;
  }
  .asset-corner {
    position: absolute; top: 5px; right: 5px; font-size: 10px; padding: 1px 6px;
    border-radius: 99px; background: rgba(12, 14, 20, 0.85); color: var(--text);
    border: 1px solid rgba(255,255,255,0.12); font-weight: 600;
  }
  .asset-corner-vid { color: var(--gold); border-color: rgba(217, 172, 86, 0.45); }
  .asset-corner-img { color: var(--poe2); border-color: rgba(78, 168, 222, 0.45); }
  .asset-corner-html { color: var(--green); border-color: rgba(72, 187, 120, 0.45); }
  .asset-name {
    font-size: 12px; font-weight: 600; color: var(--text);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .asset-sub {
    font-size: 11px; color: var(--text-muted);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .sample-empty-bar {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
    padding: 10px 14px; border-radius: 8px; background: var(--bg-card);
    border: 1px dashed var(--border); color: var(--text-dim); font-size: 12.5px; margin-top: 14px;
  }

  /* Drawer Modal */
  .drawer-backdrop {
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.62);
    z-index: 50; display: none; justify-content: flex-end;
  }
  .drawer-backdrop.open { display: flex; }
  .drawer {
    width: min(680px, 95vw); height: 100%;
    background: var(--bg-elev); border-left: 1px solid var(--border-strong);
    box-shadow: var(--shadow); display: flex; flex-direction: column;
  }
  .drawer-head {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    padding: 14px 18px; border-bottom: 1px solid var(--border);
  }
  .drawer-body { padding: 18px; overflow-y: auto; flex: 1; }
  .wiki-pre {
    white-space: pre-wrap; word-break: break-word;
    font-family: var(--font-mono); font-size: 12.5px; line-height: 1.6;
    background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 14px;
  }

  /* Toast */
  .toast {
    position: fixed; bottom: 22px; right: 24px; z-index: 80;
    background: #1b2436; border: 1px solid var(--gold); color: var(--gold);
    padding: 9px 15px; border-radius: 8px; box-shadow: var(--shadow);
    opacity: 0; transform: translateY(10px); pointer-events: none; transition: .18s;
  }
  .toast.show { opacity: 1; transform: translateY(0); }

  .empty {
    text-align: center; padding: 36px 16px; color: var(--text-muted);
    background: var(--bg-card); border: 1px dashed var(--border); border-radius: var(--radius);
  }

  /* Mod Library (Craft of Exile / poe2ggg inspired) */
  .mod-game-bar {
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    margin-bottom: 14px;
  }
  .mod-game-tabs {
    display: inline-flex; gap: 6px; padding: 4px;
    background: var(--bg-elev); border: 1px solid var(--border); border-radius: 10px;
  }
  .mod-game-tab {
    padding: 7px 14px; border: 0; border-radius: 7px; background: transparent;
    color: var(--text-dim); cursor: pointer; font-size: 13px; font-weight: 600;
    display: inline-flex; align-items: center; gap: 8px;
  }
  .mod-game-tab:hover { background: var(--bg-hover); color: var(--text); }
  .mod-game-tab.active.poe2 { background: var(--poe2-soft); color: #7cc4f0; box-shadow: inset 0 0 0 1px rgba(78,168,222,0.45); }
  .mod-game-tab.active.poe1 { background: var(--poe1-soft); color: #f49782; box-shadow: inset 0 0 0 1px rgba(229,107,80,0.45); }

  .mod-cat-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 12px; align-items: start;
  }
  .mod-cat-card {
    background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
    overflow: hidden; transition: border-color 0.12s;
  }
  .mod-cat-card.open { border-color: var(--border-strong); }
  .mod-cat-card.full-span { grid-column: 1 / -1; }
  .mod-cat-head {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 13px 16px; cursor: pointer; user-select: none; transition: background 0.12s;
  }
  .mod-cat-head:hover { background: var(--bg-hover); }
  .mod-cat-card.open > .mod-cat-head {
    background: rgba(217, 172, 86, 0.06); border-bottom: 1px solid var(--border);
  }
  .mod-cat-chev {
    display: inline-flex; align-items: center; justify-content: center;
    width: 18px; height: 18px; font-size: 12px; color: var(--gold); flex-shrink: 0;
  }
  .mod-cat-title { font-size: 14.5px; font-weight: 700; color: var(--text); display: flex; align-items: center; gap: 8px; }
  .mod-cat-card.open .mod-cat-title { color: var(--gold); }
  .mod-cat-sub { font-size: 12px; color: var(--text-muted); text-align: right; }
  .mod-cat-body {
    padding: 12px 16px 14px; display: flex; flex-direction: column; gap: 10px;
  }

  /* Per-source pool dividers inside All-Pools view */
  .mod-src-head {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 7px 12px; cursor: pointer; user-select: none;
    background: var(--bg-elev); border-top: 1px solid var(--border); border-bottom: 1px solid var(--border);
    border-left: 3px solid var(--border-strong); font-size: 12px; font-weight: 700;
  }
  .mod-src-head:hover { filter: brightness(1.12); }
  .mod-src-head.src-normal { border-left-color: #4ea8de; background: rgba(78,168,222,0.1); color: #8bd0f7; }
  .mod-src-head.src-desecrated { border-left-color: #48bb78; background: rgba(72,187,120,0.12); color: #7ae2a6; }
  .mod-src-head.src-essence { border-left-color: #f6ad55; background: rgba(246,173,85,0.12); color: #fbd38d; }
  .mod-src-head.src-crafting { border-left-color: #38bdf8; background: rgba(56,189,248,0.1); color: #7dd3fc; }
  .mod-src-head.src-influence { border-left-color: #ec4899; background: rgba(236,72,153,0.12); color: #f9a8d4; }
  .mod-src-head.src-corrupted { border-left-color: #ef4444; background: rgba(239,68,68,0.12); color: #fca5a5; }
  .mod-src-head.src-socket { border-left-color: #a855f7; background: rgba(168,85,247,0.12); color: #d8b4fe; }
  .mod-src-head.src-other { border-left-color: #94a3b8; background: rgba(148,163,184,0.1); color: #cbd5e1; }
  .mod-src-title { display: inline-flex; align-items: center; gap: 6px; }
  .mod-src-stats { font-family: var(--font-mono); font-size: 11px; font-weight: 500; opacity: 0.85; }
  .mod-subrow {
    display: grid; grid-template-columns: 78px 1fr; gap: 10px; align-items: start;
  }
  .mod-subrow-label {
    font-size: 12px; font-weight: 600; color: var(--text-dim); padding-top: 6px;
  }
  .mod-item-chips {
    display: flex; flex-wrap: wrap; gap: 7px;
  }
  .mod-item-chip {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 6px 11px; border-radius: 7px;
    background: var(--bg-elev); border: 1px solid var(--border);
    color: var(--text); cursor: pointer; font-size: 12.5px; font-weight: 500;
    transition: border-color 0.12s, background 0.12s, transform 0.1s;
  }
  .mod-item-chip:hover {
    border-color: var(--gold); background: var(--bg-hover); transform: translateY(-1px);
  }
  .mod-item-chip .chip-cnt {
    font-size: 11px; color: var(--text-muted); font-family: var(--font-mono);
  }
  .mod-item-chip.unreleased {
    opacity: 0.5; border-style: dashed;
  }
  .mod-item-chip.unreleased:hover { opacity: 0.85; border-color: var(--poe1); }

  /* Affix Explorer View */
  .mod-exp-header {
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    padding: 12px 16px; background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); margin-bottom: 12px;
  }
  .mod-exp-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .mod-exp-title { font-size: 17px; font-weight: 700; display: flex; align-items: center; gap: 8px; }
  .mod-exp-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

  .mod-controls {
    display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
    padding: 10px 14px; background: var(--bg-elev); border: 1px solid var(--border);
    border-radius: var(--radius); margin-bottom: 10px;
  }
  .mod-search-input {
    min-width: 210px; flex: 1; max-width: 340px;
    padding: 6px 10px; border-radius: 7px;
    background: var(--bg-card); border: 1px solid var(--border); color: var(--text); font-size: 13px;
  }
  .mod-search-input:focus { outline: none; border-color: var(--gold); }
  .mod-ilvl-wrap {
    display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-dim);
  }
  .mod-ilvl-input {
    width: 60px; padding: 5px 7px; border-radius: 6px; text-align: center;
    background: var(--bg-card); border: 1px solid var(--border); color: var(--gold);
    font-family: var(--font-mono); font-weight: 700;
  }
  .mod-ilvl-presets { display: inline-flex; gap: 3px; }
  .mod-ilvl-btn {
    padding: 3px 7px; border-radius: 5px; border: 1px solid var(--border);
    background: var(--bg-card); color: var(--text-muted); cursor: pointer; font-size: 11px;
    font-family: var(--font-mono);
  }
  .mod-ilvl-btn:hover { color: var(--text); border-color: var(--border-strong); }
  .mod-ilvl-btn.active { background: var(--gold-soft); color: var(--gold); border-color: rgba(217,172,86,0.5); }

  .mod-pool-bar {
    display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 10px;
  }
  .mod-pool-pill {
    padding: 5px 10px; border-radius: 7px; border: 1px solid var(--border);
    background: var(--bg-card); color: var(--text-dim); cursor: pointer;
    font-size: 12px; display: inline-flex; align-items: center; gap: 5px;
  }
  .mod-pool-pill:hover { border-color: var(--border-strong); color: var(--text); }
  .mod-pool-pill.active {
    background: var(--gold-soft); color: var(--gold); border-color: rgba(217,172,86,0.55); font-weight: 600;
  }
  .mod-pool-pill .cnt { font-family: var(--font-mono); font-size: 11px; opacity: 0.8; }

  /* Base Profile Filter Bar (for Wands / Staves with base-specific mod pools) */
  .mod-base-panel {
    background: var(--bg-card); border: 1px solid rgba(78,168,222,0.32); border-radius: var(--radius);
    padding: 10px 14px; margin-bottom: 10px;
  }
  .mod-base-head {
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
    margin-bottom: 8px; font-size: 12px; color: var(--text-dim);
  }
  .mod-base-bar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .mod-base-pill {
    padding: 4px 10px; border-radius: 6px; border: 1px solid var(--border);
    background: var(--bg-elev); color: var(--text-dim); cursor: pointer;
    font-size: 12px; display: inline-flex; align-items: center; gap: 5px;
  }
  .mod-base-pill:hover { border-color: rgba(78,168,222,0.55); color: var(--text); }
  .mod-base-pill.active {
    background: var(--poe2-soft); color: #7cc4f0; border-color: rgba(78,168,222,0.65); font-weight: 600;
  }
  .mod-base-note {
    margin-top: 7px; font-size: 11.5px; color: var(--text-muted); line-height: 1.5;
  }
  .mod-mutex-badge {
    display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 4px;
    font-size: 10px; background: rgba(217,172,86,0.12); color: var(--gold);
    border: 1px solid rgba(217,172,86,0.28); cursor: pointer;
    transition: background 0.12s, border-color 0.12s, transform 0.08s;
  }
  .mod-mutex-badge:hover {
    background: rgba(217,172,86,0.24); border-color: rgba(217,172,86,0.65); transform: translateY(-0.5px);
  }
  .mod-mutex-badge.active {
    background: var(--gold); color: #161412; border-color: var(--gold); font-weight: 700;
  }
  .mod-group.mutex-highlight {
    border-color: rgba(217,172,86,0.85) !important;
    box-shadow: 0 0 0 1px rgba(217,172,86,0.55), 0 0 14px rgba(217,172,86,0.18);
    background: rgba(217,172,86,0.06);
  }
  .mod-group.mutex-dim { opacity: 0.45; }
  .mod-mutex-banner {
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
    background: rgba(217,172,86,0.12); border: 1px solid rgba(217,172,86,0.45);
    border-radius: var(--radius); padding: 8px 14px; margin-bottom: 10px;
    font-size: 12.5px; color: var(--gold);
  }
  .mod-special-panel {
    background: var(--bg-card); border: 1px solid rgba(217,172,86,0.28); border-radius: var(--radius);
    padding: 10px 14px; margin-bottom: 10px;
  }
  .mod-special-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 6px 10px; margin-top: 8px;
  }
  .mod-special-item {
    display: flex; align-items: baseline; gap: 7px; font-size: 11.5px; line-height: 1.45;
    padding: 4px 8px; border-radius: 6px; background: var(--bg-elev); border: 1px solid var(--border);
  }
  .mod-special-slots {
    font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--gold); white-space: nowrap;
  }
  .chip-base-tag {
    font-size: 10px; padding: 0 4px; border-radius: 3px;
    background: rgba(78,168,222,0.16); color: #7cc4f0; border: 1px solid rgba(78,168,222,0.32);
  }

  /* Tag Filter Bar */
  .mod-tag-panel {
    background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 10px 14px; margin-bottom: 14px;
  }
  .mod-tag-head {
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
    margin-bottom: 8px; font-size: 12px; color: var(--text-dim);
  }
  .mod-tag-mode { display: inline-flex; gap: 4px; align-items: center; }
  .mod-mode-btn {
    padding: 2px 8px; border-radius: 5px; border: 1px solid var(--border);
    background: var(--bg-elev); color: var(--text-muted); cursor: pointer; font-size: 11.5px;
  }
  .mod-mode-btn.active { background: var(--poe2-soft); color: #7cc4f0; border-color: rgba(78,168,222,0.5); font-weight: 600; }
  .mod-mode-btn.active.mode-not { background: var(--poe1-soft); color: #f49782; border-color: rgba(229,107,80,0.5); }
  .mod-tag-list { display: flex; flex-wrap: wrap; gap: 5px; }
  .mtag {
    display: inline-flex; align-items: center; gap: 4px;
    padding: 3px 8px; border-radius: 5px; font-size: 11.5px; font-weight: 500;
    border: 1px solid transparent; cursor: pointer; user-select: none;
    transition: transform 0.08s, filter 0.1s, box-shadow 0.1s;
  }
  .mtag:hover { filter: brightness(1.18); transform: translateY(-0.5px); }
  .mtag.mini { padding: 1px 6px; font-size: 10.5px; border-radius: 4px; }
  .mtag.active { box-shadow: 0 0 0 1.5px #fff, 0 0 8px rgba(255,255,255,0.22); font-weight: 700; }
  .mtag.active-not { box-shadow: 0 0 0 1.5px #f56565; text-decoration: line-through; opacity: 0.9; }
  .mtag .tcnt { font-family: var(--font-mono); font-size: 10px; opacity: 0.78; }

  .mtag-fire { background: rgba(229,83,61,0.2); color: #ff8e7a; border-color: rgba(229,83,61,0.4); }
  .mtag-cold { background: rgba(56,161,219,0.2); color: #7ad3ff; border-color: rgba(56,161,219,0.4); }
  .mtag-lightning { background: rgba(217,172,56,0.2); color: #ffe074; border-color: rgba(217,172,56,0.42); }
  .mtag-chaos { background: rgba(168,85,247,0.22); color: #d8a6ff; border-color: rgba(168,85,247,0.45); }
  .mtag-elemental { background: rgba(236,154,60,0.18); color: #f6b86b; border-color: rgba(236,154,60,0.38); }
  .mtag-life { background: rgba(220,53,69,0.22); color: #ff8090; border-color: rgba(220,53,69,0.45); }
  .mtag-mana { background: rgba(59,130,246,0.22); color: #8ec5ff; border-color: rgba(59,130,246,0.42); }
  .mtag-defences { background: rgba(45,180,150,0.2); color: #6be6cb; border-color: rgba(45,180,150,0.4); }
  .mtag-physical { background: rgba(168,153,132,0.22); color: #dfd2c0; border-color: rgba(168,153,132,0.4); }
  .mtag-attack { background: rgba(234,120,70,0.2); color: #f7a67e; border-color: rgba(234,120,70,0.4); }
  .mtag-caster { background: rgba(110,120,245,0.22); color: #a7b0ff; border-color: rgba(110,120,245,0.42); }
  .mtag-critical { background: rgba(245,158,11,0.22); color: #fcd34d; border-color: rgba(245,158,11,0.45); }
  .mtag-speed { background: rgba(132,204,22,0.2); color: #bef264; border-color: rgba(132,204,22,0.4); }
  .mtag-attribute { background: rgba(148,163,184,0.2); color: #cbd5e1; border-color: rgba(148,163,184,0.38); }
  .mtag-minion { background: rgba(20,184,166,0.2); color: #5eead4; border-color: rgba(20,184,166,0.4); }
  .mtag-gem { background: rgba(16,185,129,0.22); color: #6ee7b7; border-color: rgba(16,185,129,0.42); }
  .mtag-influence { background: rgba(236,72,153,0.2); color: #f9a8d4; border-color: rgba(236,72,153,0.4); }
  .mtag-default { background: rgba(100,116,139,0.2); color: #b8c4d8; border-color: rgba(100,116,139,0.36); }

  /* Prefix / Suffix Two-Column Grid */
  .mod-columns {
    display: grid; grid-template-columns: 1fr 1fr; gap: 14px; align-items: start;
  }
  .mod-col {
    background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
    overflow: hidden;
  }
  .mod-col-head {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 10px 14px; border-bottom: 1px solid var(--border);
    font-weight: 700; font-size: 13.5px;
  }
  .mod-col-head.prefix { background: linear-gradient(90deg, rgba(78,168,222,0.16), transparent); border-left: 3px solid var(--poe2); color: #8bd0f7; }
  .mod-col-head.suffix { background: linear-gradient(90deg, rgba(217,172,86,0.16), transparent); border-left: 3px solid var(--gold); color: #f0ca7a; }
  .mod-col-head.other { background: linear-gradient(90deg, rgba(168,85,247,0.16), transparent); border-left: 3px solid #a855f7; color: #d8a6ff; }
  .mod-col-stats { font-size: 11.5px; font-weight: 500; color: var(--text-dim); font-family: var(--font-mono); }

  .mod-group { border-bottom: 1px solid rgba(39,48,70,0.75); }
  .mod-group:last-child { border-bottom: 0; }
  .mod-group-head {
    display: flex; align-items: flex-start; gap: 8px;
    padding: 8px 12px; cursor: pointer; transition: background 0.1s;
  }
  .mod-group-head:hover { background: var(--bg-hover); }
  .mod-group.expanded > .mod-group-head { background: rgba(217,172,86,0.06); }
  .mod-chevron {
    width: 16px; flex-shrink: 0; color: var(--text-muted); font-size: 11px; padding-top: 3px; text-align: center;
  }
  .mod-group-main { flex: 1; min-width: 0; }
  .mod-group-text {
    font-size: 13px; color: #c7d9f8; font-weight: 500; word-break: break-word; line-height: 1.4;
  }
  .mod-group-sub {
    display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-top: 4px;
  }
  .mod-group-right {
    display: flex; flex-direction: column; align-items: flex-end; gap: 3px; flex-shrink: 0;
    font-family: var(--font-mono); font-size: 11px;
  }
  .mod-pct-pill {
    padding: 1px 6px; border-radius: 4px; background: rgba(78,168,222,0.14); color: #8bd0f7; font-weight: 600;
  }
  .mod-weight-meta { color: var(--text-muted); font-size: 10.5px; }
  .mod-tier-cnt {
    padding: 1px 5px; border-radius: 4px; background: var(--bg-elev); border: 1px solid var(--border);
    color: var(--gold); font-family: var(--font-mono); font-size: 10.5px;
  }

  .mod-tiers-wrap {
    background: var(--bg-elev); border-top: 1px dashed var(--border); padding: 6px 10px 8px 28px;
  }
  .mod-tiers-tbl {
    width: 100%; border-collapse: collapse; font-size: 12px;
  }
  .mod-tiers-tbl th {
    text-align: left; font-size: 10.5px; color: var(--text-muted); font-weight: 600;
    padding: 3px 6px; border-bottom: 1px solid var(--border);
  }
  .mod-tiers-tbl td {
    padding: 4px 6px; border-bottom: 1px solid rgba(39,48,70,0.45); vertical-align: middle;
  }
  .mod-tiers-tbl tr:last-child td { border-bottom: 0; }
  .mod-tiers-tbl tr:hover td { background: rgba(255,255,255,0.03); }
  .mod-tier-badge {
    display: inline-block; min-width: 28px; text-align: center;
    padding: 1px 5px; border-radius: 4px; font-family: var(--font-mono); font-size: 11px; font-weight: 700;
    background: rgba(148,163,184,0.14); color: var(--text-dim);
  }
  .mod-tier-badge.t1 { background: rgba(217,172,86,0.25); color: #f6d57a; border: 1px solid rgba(217,172,86,0.5); }
  .mod-tier-badge.t2 { background: rgba(78,168,222,0.2); color: #8bd0f7; }
  .mod-affix-name { color: var(--text-dim); font-size: 11.5px; white-space: nowrap; }
  .mod-affix-val { color: #dbe7ff; cursor: pointer; }
  .mod-affix-val:hover { color: var(--gold); text-decoration: underline; }
  .mod-num { font-family: var(--font-mono); font-size: 11.5px; text-align: right; white-space: nowrap; color: var(--text-dim); }

  /* Trash Bin UI */
  .btn-danger {
    background: rgba(220, 68, 68, 0.14);
    border-color: rgba(229, 96, 96, 0.42);
    color: #ff9c9c;
  }
  .btn-danger:hover {
    background: rgba(220, 68, 68, 0.28);
    border-color: rgba(245, 115, 115, 0.72);
    color: #ffd0d0;
  }
  .nav-badge.trash-has-items {
    background: rgba(220, 68, 68, 0.24);
    color: #ff9c9c;
    border: 1px solid rgba(229, 96, 96, 0.45);
  }
  .trash-card-btn {
    position: absolute;
    top: 6px;
    left: 6px;
    z-index: 4;
    padding: 3px 7px;
    border-radius: 6px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(12, 15, 22, 0.82);
    color: #c8d2e0;
    font-size: 12px;
    line-height: 1.1;
    cursor: pointer;
    opacity: 0.78;
    transition: opacity 0.12s, background 0.12s, border-color 0.12s, color 0.12s;
  }
  .folder-card:hover .trash-card-btn,
  .asset-card:hover .trash-card-btn,
  .trash-card-btn:hover {
    opacity: 1;
  }
  .trash-card-btn:hover {
    background: rgba(210, 56, 56, 0.92);
    border-color: rgba(255, 140, 140, 0.8);
    color: #fff;
  }
  .trash-banner {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 14px 16px;
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    margin-bottom: 14px;
  }
  .trash-status-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
  }
  .trash-status-pill.online {
    background: rgba(52, 211, 153, 0.14);
    border: 1px solid rgba(52, 211, 153, 0.4);
    color: #6ee7b7;
  }
  .trash-status-pill.offline {
    background: rgba(148, 163, 184, 0.12);
    border: 1px solid rgba(148, 163, 184, 0.3);
    color: var(--text-dim);
  }
  .trash-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .trash-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 14px;
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 10px;
  }
  .trash-row:hover {
    border-color: var(--border-strong);
  }
  .trash-row-main {
    min-width: 0;
    flex: 1;
  }
  .trash-row-title {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    font-weight: 600;
    font-size: 13.5px;
  }
  .trash-row-path {
    font-family: var(--font-mono);
    font-size: 11.5px;
    color: var(--text-muted);
    margin-top: 3px;
    word-break: break-all;
  }

  @media (max-width: 1080px) {
    .mod-columns { grid-template-columns: 1fr; }
    .mod-cat-grid { grid-template-columns: 1fr; }
  }

  @media (max-width: 960px) {
    .app { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto auto minmax(0, 1fr); height: 100dvh; }
    .topbar { min-width: 0; padding: 10px 12px; }
    .search-wrap { min-width: 0; }
    .sidebar { flex-direction: row; overflow-x: auto; border-right: 0; border-bottom: 1px solid var(--border); padding: 8px; }
    .nav-group-label { display: none; }
    .nav-btn { width: auto; white-space: nowrap; }
    .md-layout { grid-template-columns: 1fr; }
    .md-toc { display: none; }
    .meta-stamp { display: none; }
  }
  @media (max-width: 740px) {
    .topbar { flex-wrap: wrap; gap: 8px; justify-content: space-between; }
    .brand { min-width: 0; gap: 6px; }
    .brand small, .search-kbd { display: none; }
    .game-pills { gap: 2px; }
    .pill { padding: 6px; }
    .search-wrap { flex: 1 0 100%; order: 1; max-width: none; }
    .search-input { padding-right: 10px; font-size: 16px; }
    .main { padding: 14px 12px 36px; overflow-wrap: anywhere; }
    .main > *, .section-head > * { min-width: 0; max-width: 100%; }
    .md-layout { grid-template-columns: minmax(0, 1fr); }
  }
</style>
</head>
<body>
<div class="app">
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark">PoE</div>
      <div>
        <div>工作区资料库</div>
        <small>离线统一检索与预览门户</small>
      </div>
    </div>
    <div class="search-wrap">
      <span class="search-icon">⌕</span>
      <input id="globalSearch" class="search-input" type="search" placeholder="全局搜索：术语、图标中英文、机制/工艺 Wiki、BGM、样片、工作流..." />
      <span class="search-kbd">/</span>
    </div>
    <div class="game-pills" id="gameFilter">
      <button class="pill active" data-game="all">全部</button>
      <button class="pill" data-game="poe1">PoE1</button>
      <button class="pill" data-game="poe2">PoE2</button>
      <button class="pill" data-game="common">通用</button>
    </div>
    <div class="meta-stamp" id="metaStamp"></div>
  </header>

  <nav class="sidebar" id="sidebar"></nav>
  <main class="main" id="main"></main>
</div>

<div class="drawer-backdrop" id="drawerBackdrop">
  <div class="drawer">
    <div class="drawer-head">
      <div>
        <div id="drawerTitle" style="font-weight:700;font-size:15px;"></div>
        <div id="drawerSub" style="font-size:12px;color:var(--text-muted);"></div>
      </div>
      <button class="btn btn-sm" id="drawerClose">关闭 (Esc)</button>
    </div>
    <div class="drawer-body" id="drawerBody"></div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script src="poe-knowledge/portal-data.js"></script>
<script>
(() => {
  const DATA = window.PORTAL_DATA;
  if (!DATA) {
    document.getElementById('main').innerHTML = '<div class="empty">未找到 portal-data.js，请先运行 build_portal.py 生成数据。</div>';
    return;
  }
  DATA.icons = Array.isArray(window.PORTAL_ICONS_DATA) ? window.PORTAL_ICONS_DATA : (Array.isArray(DATA.icons) ? DATA.icons : []);
  let WIKI_BODIES = window.PORTAL_WIKI_DATA || {};
  const lazyState = {
    icons: DATA.icons.length > 0 ? 'ready' : 'idle',
    wiki: Object.keys(WIKI_BODIES).length > 0 ? 'ready' : 'idle',
  };
  const lazyWaiters = { icons: [], wiki: [] };

  function loadLazyBundle(kind, src, onExtract, cb) {
    if (lazyState[kind] === 'ready') { if (cb) cb(); return; }
    if (cb) lazyWaiters[kind].push(cb);
    if (lazyState[kind] === 'loading') return;
    lazyState[kind] = 'loading';
    const s = document.createElement('script');
    s.src = src;
    s.async = true;
    s.onload = () => {
      onExtract();
      lazyState[kind] = 'ready';
      const q = lazyWaiters[kind].splice(0);
      q.forEach(fn => { try { fn(); } catch {} });
    };
    s.onerror = () => {
      lazyState[kind] = 'error';
      const q = lazyWaiters[kind].splice(0);
      q.forEach(fn => { try { fn(); } catch {} });
    };
    document.body.appendChild(s);
  }
  function ensureIconsLoaded(cb) {
    loadLazyBundle('icons', 'poe-knowledge/portal-icons-data.js', () => {
      DATA.icons = Array.isArray(window.PORTAL_ICONS_DATA) ? window.PORTAL_ICONS_DATA : [];
    }, cb);
  }
  function ensureWikiLoaded(cb) {
    loadLazyBundle('wiki', 'poe-knowledge/portal-wiki-data.js', () => {
      WIKI_BODIES = window.PORTAL_WIKI_DATA || {};
    }, cb);
  }
  function getIconStats() {
    if (DATA.icon_stats) return DATA.icon_stats;
    return {
      total: DATA.icons.length,
      poe1: DATA.icons.filter(i => i.game === 'poe1').length,
      poe2: DATA.icons.filter(i => i.game === 'poe2').length,
      archived: DATA.icons.filter(i => i.status === 'archived' || (i.archived_versions && i.archived_versions.length)).length,
    };
  }

  const state = {
    view: 'overview',
    game: 'all',
    query: '',
    iconCat: 'all',
    iconGroup: 'all',
    iconOverrideOnly: false,
    iconPage: 1,
    mechTab: 'poe2-ref',
    craftTab: 'poe2-ref',
    wfDocId: (DATA.docs.find(d => d.section === 'workflow') || {}).id || '',
    archiveTab: 'notes',
    modGroup: 'all',
    modAvail: 'all',
    modGame: 'poe2',
    modSelected: null,
    modBaseProfile: 'generic',
    modMutexFam: '',
    modPool: 'normal',
    modIlvl: 100,
    modSearch: '',
    modTags: [],
    modTagMode: 'or',
    modObtainableOnly: true,
    modShowUnreleased: false,
    modExpanded: {},
    modExpandAll: false,
    modCatOpen: {},
    modSrcCollapsed: {},
    modLoading: false,
    modLoadError: '',
    wikiCat: 'all',
    sampleCat: 'all',
    sampleType: 'all',
    sampleFolder: null,
    samplePage: 1,
    outputCat: 'all',
    outputType: 'all',
    outputFolder: null,
    outputPage: 1,
    trashServerUrl: '',
    trashServerToken: '',
    trashServerChecked: false,
    trashBusy: false,
    mediaVer: 'all',
    mediaCat: 'all',
    mediaKind: 'all',
    mediaLimit: 36,
  };

  // Trash Bin State (persisted in localStorage, synced with optional local portal_server.py)
  const TRASH_STORAGE_KEY = 'poe_portal_trash_v1';
  function loadTrashMap() {
    try {
      const raw = localStorage.getItem(TRASH_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return (parsed && typeof parsed === 'object') ? parsed : {};
    } catch { return {}; }
  }
  let trashMap = loadTrashMap();
  function saveTrashMap() {
    try { localStorage.setItem(TRASH_STORAGE_KEY, JSON.stringify(trashMap)); } catch {}
  }
  function normWsPath(p) {
    return String(p || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
  }
  function collectExistingTrashablePaths() {
    const existing = new Set();
    const addPath = (p) => {
      const np = normWsPath(p);
      if (np) existing.add(np);
    };
    for (const m of (DATA.official_media || [])) {
      if (m && m.exists !== false) addPath(m.workspace_path);
    }
    for (const t of (DATA.music || [])) {
      if (t) addPath(t.workspace_path);
    }
    for (const grp of [...(DATA.samples || []), ...(DATA.outputs || [])]) {
      for (const proj of (grp.entries || [])) {
        // Project directories may contain unlisted drafts or live Git worktrees.
        for (const f of (proj.top_files || [])) {
          addPath(f.workspace_path);
        }
      }
    }
    for (const d of (DATA.docs || [])) {
      if (d && d.section === 'workflow') addPath(d.rel_workspace);
    }
    return existing;
  }
  function pruneStaleTrash() {
    const keys = Object.keys(trashMap);
    if (!keys.length) return 0;
    const existing = collectExistingTrashablePaths();
    let removed = 0;
    for (const k of keys) {
      const item = trashMap[k];
      const np = normWsPath((item && item.path) || k);
      const stillExists = np && !(item?.isDir && /^(templates|Project output)\//i.test(np)) && (
        existing.has(np) ||
        (item && item.isDir && Array.from(existing).some(p => p.startsWith(np + '/')))
      );
      if (!stillExists) {
        delete trashMap[k];
        removed++;
      }
    }
    if (removed > 0) saveTrashMap();
    return removed;
  }
  pruneStaleTrash();
  function isTrashedPath(wsPath) {
    const np = normWsPath(wsPath);
    if (!np) return false;
    if (trashMap[np]) return true;
    for (const k of Object.keys(trashMap)) {
      if (trashMap[k] && trashMap[k].isDir && np.startsWith(k + '/')) return true;
    }
    return false;
  }
  function getTrashList() {
    return Object.values(trashMap).sort((a, b) => (b.addedAt || 0) - (a.addedAt || 0));
  }
  function encodeTrashPayload(obj) {
    return encodeURIComponent(JSON.stringify(obj)).replaceAll("'", "%27");
  }
  function addToTrash(item) {
    // Expand a gallery action into listed files only, never a recursive directory removal.
    if (item.isDir && ['sample', 'output'].includes(item.kind)) {
      const groups = item.kind === 'sample' ? DATA.samples : DATA.outputs;
      const project = groups.flatMap(g => g.entries).find(p => p.workspace_path === item.path);
      if (!project) return;
      for (const file of project.top_files) {
        const path = normWsPath(file.workspace_path);
        if (!trashMap[path]) trashMap[path] = {path, name: file.name, kind: item.kind, category: item.category, isDir: false, bytes: file.bytes, addedAt: Date.now()};
      }
      saveTrashMap();
      showToast(`已将 ${project.name} 的清单文件移入垃圾桶`);
      render();
      return;
    }
    const np = normWsPath(item.path);
    if (!np) return;
    // If trashing a folder, remove individual child entries already in trash so we don't duplicate
    if (item.isDir) {
      for (const k of Object.keys(trashMap)) {
        if (k.startsWith(np + '/')) delete trashMap[k];
      }
    }
    trashMap[np] = {
      path: np,
      name: item.name || np.split('/').pop(),
      kind: item.kind || 'output',
      category: item.category || '',
      isDir: !!item.isDir,
      bytes: item.bytes || 0,
      addedAt: Date.now(),
    };
    saveTrashMap();
    showToast(`已移入垃圾桶：${trashMap[np].name}`);
    render();
  }
  function restoreFromTrash(wsPath) {
    const np = normWsPath(wsPath);
    if (!trashMap[np]) return;
    const name = trashMap[np].name;
    delete trashMap[np];
    saveTrashMap();
    showToast(`已还原：${name}`);
    render();
  }
  function restoreAllTrash() {
    const cnt = Object.keys(trashMap).length;
    if (!cnt) return;
    trashMap = {};
    saveTrashMap();
    showToast(`已全部还原 ${cnt} 项`);
    render();
  }
  async function probeTrashServer() {
    if (location.protocol !== 'http:' && location.protocol !== 'https:') {
      state.trashServerUrl = '';
      state.trashServerToken = '';
      state.trashServerChecked = true;
      if (state.view === 'trash') render();
      return '';
    }
    const base = location.origin;
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 1100);
      const res = await fetch(`${base}/api/health`, { signal: ctrl.signal, credentials: 'same-origin' });
      clearTimeout(t);
      if (res.ok) {
        const j = await res.json();
        if (j && j.ok && j.service === 'poe-portal-server' && j.token) {
          state.trashServerUrl = base;
          state.trashServerToken = String(j.token);
          state.trashServerChecked = true;
          if (state.view === 'trash') render();
          return base;
        }
      }
    } catch {}
    state.trashServerUrl = '';
    state.trashServerToken = '';
    state.trashServerChecked = true;
    if (state.view === 'trash') render();
    return '';
  }
  function buildCleanupPs1(items) {
    const quotePs = value => "'" + value.replace(/'/g, "''") + "'";
    const local = location.protocol === 'file:' && !location.host && /^\/[a-z]:\//i.test(location.pathname);
    const dir = local ? decodeURIComponent(new URL('.', location.href).pathname.slice(1)) : '';
    const lines = [
      '# PoE 资料库垃圾桶清理脚本（移入 Windows 回收站并刷新门户）',
      '$ErrorActionPreference = "Stop"',
      'Add-Type -AssemblyName Microsoft.VisualBasic',
      dir ? '$root = ' + quotePs(dir) : '$root = (Get-Location).ProviderPath',
      'if (!(Test-Path -LiteralPath (Join-Path $root "资料总览.html") -PathType Leaf) -or !(Test-Path -LiteralPath (Join-Path $root "poe-knowledge/build_portal.py") -PathType Leaf)) { throw "请在当前门户所在目录执行" }',
      '$targets = @(',
      ...items.map(it => '  ' + quotePs(String(it.path))),
      ')',
      'foreach ($rel in $targets) {',
      '  $parts = $rel.Replace([char]92,[char]47).Split([char]47)',
      '  if ($parts.Count -lt 2 -or $parts[0] -notin @("music-library","templates","Project output","workflows","poe-knowledge")) { throw "禁止清理此路径" }',
      '  if ($parts[0] -eq "poe-knowledge" -and ($parts.Count -lt 4 -or $parts[1] -ne "media" -or $parts[-1] -in @("index.json","README.md"))) { throw "禁止清理此资料" }',
      '  $full = $root',
      '  foreach ($part in $parts) {',
      '    if (!$part -or $part -match "[:. ]$|[:\\x00-\\x1f]" -or $part -eq ".git") { throw "非法路径" }',
      '    $full = Join-Path $full $part',
      '    if ((Test-Path -LiteralPath $full) -and ((Get-Item -LiteralPath $full -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "禁止清理链接" }',
      '  }',
      '  if ($parts[0] -eq "poe-knowledge" -and (Test-Path -LiteralPath $full -PathType Container)) { throw "禁止清理素材目录" }',
      '  if (Test-Path -LiteralPath $full -PathType Container) {',
      '    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($full, "OnlyErrorDialogs", "SendToRecycleBin")',
      '    Write-Host "已移入回收站(目录): $rel"',
      '  } elseif (Test-Path -LiteralPath $full -PathType Leaf) {',
      '    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($full, "OnlyErrorDialogs", "SendToRecycleBin")',
      '    Write-Host "已移入回收站(文件): $rel"',
      '  } else {',
      '    Write-Host "已跳过(不存在): $rel"',
      '  }',
      '}',
      'Set-Location -LiteralPath $root',
      '& "./tools/poe-kit/servers/Scripts/python.exe" poe-knowledge/build_portal.py',
      'Write-Host "清理完成并已重建 资料总览.html"',
    ];
    return lines.join('\r\n');
  }
  async function emptyTrashNow() {
    const items = getTrashList();
    if (!items.length) { showToast('垃圾桶已经是空的'); return; }
    const totalBytes = items.reduce((s, x) => s + (x.bytes || 0), 0);
    if (!confirm(`确认一键清理垃圾桶中的 ${items.length} 项内容（约 ${fmtBytes(totalBytes)}）？\n\n所有文件/文件夹将安全移入 Windows 回收站（可从系统回收站找回），并自动刷新工作台数据。`)) {
      return;
    }
    const base = (state.trashServerUrl && state.trashServerToken) ? state.trashServerUrl : await probeTrashServer();
    if (base && state.trashServerToken) {
      state.trashBusy = true;
      render();
      try {
        const res = await fetch(`${base}/api/trash/empty`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-Portal-Token': state.trashServerToken,
          },
          body: JSON.stringify({ paths: items.map(x => x.path) }),
        });
        const data = await res.json();
        state.trashBusy = false;
        if (!res.ok || !data.ok) {
          showToast('清理失败：' + (data.error || res.statusText));
          render();
          return;
        }
        trashMap = {};
        saveTrashMap();
        showToast(`已移入 Windows 回收站 ${data.deleted_count} 项，正在刷新...`);
        setTimeout(() => location.reload(), 650);
      } catch (err) {
        state.trashBusy = false;
        showToast('调用本地清理服务失败：' + String(err));
        render();
      }
      return;
    }
    // Offline fallback: provide one-click copy PowerShell command & downloadable .ps1
    const ps1 = buildCleanupPs1(items);
    const oneLiner = ps1;
    const html = `
      <div class="panel" style="margin-bottom:12px;border-color:rgba(217,172,86,0.45);">
        <div style="font-weight:700;color:var(--gold);margin-bottom:6px;">当前为纯离线 file:/// 模式（浏览器禁止网页直接删本地文件）</div>
        <div style="font-size:12.5px;color:var(--text-dim);line-height:1.6;">
          要让网页内<strong>真正一键直接清理</strong>，请先双击运行工作区内的 <code>poe-knowledge/启动工作台.cmd</code>（启动本地安全服务 <code>127.0.0.1:8765</code>）；或者直接用下方一键复制/下载清理脚本执行。
        </div>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
        <button class="btn btn-primary" onclick="window.__copyEnc('${encodeURIComponent(oneLiner).replace(/'/g, "%27")}','已复制 PowerShell 一键清理命令')">一键复制 PowerShell 清理命令</button>
        <button class="btn" onclick="window.__downloadTrashPs1()">下载 .ps1 清理脚本</button>
        <button class="btn btn-danger" onclick="window.__clearTrashRecordsOnly()">我已执行，清空垃圾桶清单</button>
      </div>
      <div class="wiki-pre" style="max-height:360px;overflow:auto;">${esc(ps1)}</div>
    `;
    window.__lastTrashPs1 = ps1;
    openDrawer('一键清理垃圾桶（离线脚本）', `${items.length} 项待清理 · 安全移入 Windows 回收站`, html);
  }
  window.__trashEnc = (enc) => {
    try { addToTrash(JSON.parse(decodeURIComponent(enc))); } catch {}
  };
  window.__restoreTrash = (enc) => restoreFromTrash(decodeURIComponent(enc));
  window.__restoreAllTrash = restoreAllTrash;
  window.__emptyTrash = emptyTrashNow;
  window.__recheckTrashServer = async () => {
    const b = await probeTrashServer();
    showToast(b ? `已连接本地清理服务 (${b})` : '未检测到本地清理服务，请先运行 poe-knowledge/启动工作台.cmd');
  };
  window.__downloadTrashPs1 = () => {
    const blob = new Blob([window.__lastTrashPs1 || ''], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'clean_portal_trash.ps1';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  window.__clearTrashRecordsOnly = () => {
    trashMap = {};
    saveTrashMap();
    closeDrawer();
    showToast('已清空垃圾桶清单，刷新页面以同步最新文件');
    render();
  };
  probeTrashServer();

  const $ = (sel) => document.querySelector(sel);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));

  function fmtBytes(n) {
    if (!n) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB'];
    let i = 0; let v = n;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (i === 0 ? v : v.toFixed(1)) + ' ' + units[i];
  }

  function fmtDur(sec) {
    const s = Math.round(sec || 0);
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${String(r).padStart(2, '0')}`;
  }

  function gameTag(g) {
    if (g === 'poe1') return '<span class="tag tag-poe1">PoE1</span>';
    if (g === 'poe2') return '<span class="tag tag-poe2">PoE2</span>';
    if (g === 'both') return '<span class="tag tag-gold">PoE1 / PoE2</span>';
    return '<span class="tag">通用</span>';
  }

  function matchGame(g) {
    if (state.game === 'all') return true;
    if (state.game === 'common') return g === 'common' || g === 'both' || !g;
    return g === state.game || g === 'both';
  }

  function matchQuery(text) {
    const q = state.query.trim().toLowerCase();
    if (!q) return true;
    const parts = q.split(/\s+/).filter(Boolean);
    const hay = String(text || '').toLowerCase();
    return parts.every(p => hay.includes(p));
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 2000);
  }

  async function copyText(text, label = '已复制') {
    try {
      await navigator.clipboard.writeText(text);
      showToast(`${label}：${text.length > 48 ? text.slice(0, 48) + '…' : text}`);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text; document.body.appendChild(ta); ta.select();
      document.execCommand('copy'); ta.remove();
      showToast(label);
    }
  }
  window.__copy = copyText;

  function openDrawer(title, sub, html) {
    $('#drawerTitle').textContent = title;
    $('#drawerSub').textContent = sub || '';
    $('#drawerBody').innerHTML = html;
    $('#drawerBackdrop').classList.add('open');
  }
  function closeDrawer() {
    $('#drawerBackdrop').classList.remove('open');
    $('#drawerBody').innerHTML = '';
  }
  $('#drawerClose').onclick = closeDrawer;
  $('#drawerBackdrop').onclick = (e) => { if (e.target === $('#drawerBackdrop')) closeDrawer(); };

  // Lightweight safe Markdown renderer
  function renderMarkdown(md) {
    const lines = String(md || '').replace(/\r\n/g, '\n').split('\n');
    let out = [];
    let toc = [];
    let inCode = false, codeBuf = [];
    let inList = false, listTag = 'ul';
    let inTable = false, tableRows = [];

    const inline = (s) => {
      let t = esc(s);
      t = t.replace(/`([^`]+)`/g, '<code>$1</code>');
      t = t.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
        const safe = /^(https?:|file:|mailto:|#|\.\.?\/|[a-zA-Z0-9_\-\/])/.test(url.trim()) ? url.trim() : '#';
        const target = /^https?:/.test(safe) ? ' target="_blank" rel="noopener"' : '';
        return `<a href="${safe}"${target}>${label}</a>`;
      });
      t = t.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      return t;
    };

    const flushList = () => { if (inList) { out.push(`</${listTag}>`); inList = false; } };
    const flushTable = () => {
      if (!inTable) return;
      if (tableRows.length >= 2) {
        const head = tableRows[0];
        const body = tableRows.slice(2);
        let html = '<table><thead><tr>' + head.map(c => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>';
        for (const r of body) {
          html += '<tr>' + r.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>';
        }
        html += '</tbody></table>';
        out.push(html);
      }
      inTable = false; tableRows = [];
    };

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (line.trim().startsWith('```')) {
        flushList(); flushTable();
        if (!inCode) { inCode = true; codeBuf = []; }
        else { out.push(`<pre><code>${esc(codeBuf.join('\n'))}</code></pre>`); inCode = false; }
        continue;
      }
      if (inCode) { codeBuf.push(line); continue; }

      if (/^\|.+\|$/.test(line.trim())) {
        flushList();
        inTable = true;
        tableRows.push(line.trim().slice(1, -1).split('|').map(c => c.trim()));
        continue;
      } else if (inTable) {
        flushTable();
      }

      const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        flushList();
        const lvl = hMatch[1].length;
        const txt = hMatch[2].trim();
        const id = 'h-' + toc.length;
        if (lvl <= 3) toc.push({ lvl, txt, id });
        out.push(`<h${lvl} id="${id}">${inline(txt)}</h${lvl}>`);
        continue;
      }

      if (/^---+$/.test(line.trim())) { flushList(); out.push('<hr style="border:0;border-top:1px solid var(--border);margin:14px 0;">'); continue; }
      if (line.startsWith('>')) { flushList(); out.push(`<blockquote>${inline(line.replace(/^>\s?/, ''))}</blockquote>`); continue; }

      const ulMatch = line.match(/^\s*[-*]\s+(.+)$/);
      const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
      if (ulMatch || olMatch) {
        const tag = ulMatch ? 'ul' : 'ol';
        if (!inList || listTag !== tag) { flushList(); listTag = tag; inList = true; out.push(`<${tag}>`); }
        out.push(`<li>${inline((ulMatch || olMatch)[1])}</li>`);
        continue;
      } else {
        flushList();
      }

      if (line.trim() === '') continue;
      out.push(`<p>${inline(line)}</p>`);
    }
    flushList(); flushTable();
    return { html: out.join('\n'), toc };
  }

  function renderDocPanel(doc) {
    if (!doc) return '<div class="empty">未找到对应文档</div>';
    const { html, toc } = renderMarkdown(doc.content);
    const tocHtml = toc.length
      ? `<aside class="md-toc"><div class="md-toc-title">目录导航</div>${toc.map(t => `<a href="#${t.id}" style="padding-left:${(t.lvl-1)*10}px">${esc(t.txt)}</a>`).join('')}</aside>`
      : '';
    return `
      <div class="toolbar" style="justify-content:space-between;">
        <div style="display:flex;align-items:center;gap:8px;">
          ${gameTag(doc.game)}
          <span style="color:var(--text-muted);font-size:12px;">${esc(doc.rel_workspace)} · 更新于 ${esc(doc.mtime)} · ${fmtBytes(doc.bytes)}</span>
        </div>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-sm" onclick="window.__copy('${esc(doc.rel_workspace)}','已复制路径')">复制路径</button>
          <a class="btn btn-sm" href="${esc(doc.href)}" target="_blank">打开原文件</a>
        </div>
      </div>
      <div class="md-layout">
        <article class="md-body">${html}</article>
        ${tocHtml}
      </div>
    `;
  }

  function openWikiDrawer(key) {
    const art = [...DATA.mechanics_wiki, ...DATA.crafting_wiki].find(a => a.key === key);
    if (!art) return;
    if (lazyState.wiki !== 'ready') {
      openDrawer(art.title, art.path, '<div class="empty">正在按需加载离线 Wiki 正文包（4.9 MB）…</div>');
      ensureWikiLoaded(() => openWikiDrawer(key));
      return;
    }
    const body = WIKI_BODIES[key] || '(无正文)';
    const html = `
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
        ${gameTag(art.game)}
        <span class="tag">${esc(art.category)}</span>
        <span class="tag">同步日期：${esc(art.retrieved || '-')}</span>
        ${art.stale ? '<span class="tag tag-poe1">旧快照</span>' : ''}
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
        <button class="btn btn-sm" onclick="window.__copy('${esc(art.path)}','已复制路径')">复制本地路径</button>
        ${art.source ? `<a class="btn btn-sm btn-primary" href="${esc(art.source)}" target="_blank">打开 Wiki 修订页</a>` : ''}
      </div>
      <div class="wiki-pre">${esc(body)}</div>
    `;
    openDrawer(art.title, art.path, html);
  }
  window.__openWiki = openWikiDrawer;

  function openIconDrawer(idx) {
    const ic = DATA.icons[idx];
    if (!ic) return;
    const wsPath = ic.path.startsWith('poe-knowledge/') ? ic.path : 'poe-knowledge/' + ic.path;
    const mdRef = `![${ic.zh_CN || ic.en || ic.id}](${wsPath})`;
    const archHtml = (ic.archived_versions && ic.archived_versions.length)
      ? `<div class="panel" style="margin:12px 0 0;font-size:12.5px;">
          <div style="font-weight:600;margin-bottom:8px;">历史版本存档（${ic.archived_versions.length}）</div>
          ${ic.archived_versions.map(av => {
            const avPath = av.path.startsWith('poe-knowledge/') ? av.path : 'poe-knowledge/' + av.path;
            return `<div style="display:flex;align-items:center;gap:10px;padding:6px 0;border-top:1px solid var(--border);">
              <img src="${esc(avPath)}" style="width:36px;height:36px;object-fit:contain;background:#111622;border-radius:6px;padding:3px;" />
              <div style="flex:1;min-width:0;">
                <div><span class="tag tag-gold">${esc(av.version)}</span> <span class="tag">${esc(av.reason || 'archived')}</span></div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:2px;word-break:break-all;">${esc(avPath)}</div>
              </div>
              <button class="btn btn-sm" onclick="window.__copy('${esc(avPath)}','已复制存档路径')">复制</button>
            </div>`;
          }).join('')}
        </div>`
      : '';
    const html = `
      <div style="display:flex;gap:16px;align-items:center;margin-bottom:16px;">
        <div style="width:96px;height:96px;border-radius:10px;background:repeating-conic-gradient(#1b2130 0% 25%, #121622 0% 50%) 50% / 16px 16px;display:grid;place-items:center;border:1px solid var(--border);flex-shrink:0;">
          <img src="${esc(ic.path)}" style="max-width:82px;max-height:82px;object-fit:contain;" />
        </div>
        <div style="display:flex;flex-direction:column;gap:5px;">
          <div style="font-size:17px;font-weight:700;">${esc(ic.zh_CN || ic.zh_TW || ic.en || ic.id)}</div>
          <div style="color:var(--text-dim);font-size:13px;">${esc([ic.en, ic.zh_TW && ic.zh_TW !== ic.zh_CN ? ic.zh_TW : ''].filter(Boolean).join(' · '))}</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${gameTag(ic.game)}
            <span class="tag">${esc(ic.category)}</span>
            ${ic.group ? `<span class="tag">${esc(ic.group)}</span>` : ''}
            ${ic.version ? `<span class="tag tag-gold">v${esc(ic.version)}</span>` : ''}
            ${ic.status === 'archived' ? `<span class="tag tag-poe1">已归档 (${esc(ic.removed_in || '旧版')})</span>` : ''}
            ${ic.section ? `<span class="tag tag-gold">${esc(ic.section)}</span>` : ''}
            ${ic.override ? '<span class="tag tag-green">手工覆盖</span>' : ''}
          </div>
        </div>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;">
        <button class="btn btn-primary" onclick="window.__copy('${esc(wsPath)}','已复制工作区路径')">复制工作区路径</button>
        <button class="btn" onclick="window.__copy('${esc(ic.path)}','已复制库内路径')">复制库内路径</button>
        <button class="btn" onclick="window.__copy('${esc(mdRef)}','已复制 Markdown')">复制 Markdown</button>
        ${ic.entry ? `<a class="btn" href="${esc(ic.entry)}" target="_blank">打开数据库页</a>` : ''}
      </div>
      <div class="panel" style="margin:0;font-size:12.5px;">
        <div><strong>ID：</strong><code>${esc(ic.id)}</code></div>
        <div style="margin-top:6px;"><strong>本地路径：</strong><code>${esc(wsPath)}</code></div>
        <div style="margin-top:6px;"><strong>文件大小：</strong>${fmtBytes(ic.bytes)}</div>
        ${ic.url ? `<div style="margin-top:6px;word-break:break-all;"><strong>原图 URL：</strong><a href="${esc(ic.url)}" target="_blank">${esc(ic.url)}</a></div>` : ''}
        ${ic.sha256 ? `<div style="margin-top:6px;word-break:break-all;"><strong>SHA-256：</strong><code>${esc(ic.sha256)}</code></div>` : ''}
      </div>
      ${archHtml}
    `;
    openDrawer(ic.zh_CN || ic.en || ic.id, wsPath, html);
  }
  window.__openIcon = openIconDrawer;

  // Navigation items
  const NAV_ITEMS = [
    { group: '总览', id: 'overview', label: '资料库总览', count: () => '' },
    { group: '核心知识库', id: 'icons', label: '图标与多语言索引', count: () => getIconStats().total },
    { group: '核心知识库', id: 'mechanics', label: '机制资料与 Wiki', count: () => DATA.mechanics_wiki.length },
    { group: '核心知识库', id: 'crafting', label: '装备工艺规则', count: () => DATA.crafting_wiki.length },
    { group: '核心知识库', id: 'mods', label: '装备词条库', count: () => {
      const g = (DATA.mods_index || {}).games || {};
      return ((g.poe1 || {}).class_count || 0) + ((g.poe2 || {}).class_count || 0);
    }},
    { group: '核心知识库', id: 'archive', label: '过期知识与存档', count: () => {
      const archIcons = getIconStats().archived;
      const staleWikis = [...DATA.mechanics_wiki, ...DATA.crafting_wiki].filter(w => w.stale).length;
      const notes = ((DATA.archive || {}).outdated_notes || []).length;
      const samples = ((DATA.archive || {}).archived_samples || []).length;
      return archIcons + staleWikis + notes + samples;
    }},
    { group: '创作与资产', id: 'media', label: '官方原图与 B-Roll', count: () => (DATA.official_media || []).filter(m => !isTrashedPath(m.workspace_path)).length },
    { group: '创作与资产', id: 'music', label: 'BGM 音乐试听库', count: () => DATA.music.filter(t => !isTrashedPath(t.workspace_path)).length },
    { group: '创作与资产', id: 'samples', label: '可复用模板库', count: () => DATA.samples.reduce((a,g)=>a+g.entries.filter(e => e.top_files.some(f => !isTrashedPath(f.workspace_path))).length,0) },
    { group: '创作与资产', id: 'outputs', label: '交付成品库', count: () => DATA.outputs.reduce((a,g)=>a+g.entries.filter(e => e.top_files.some(f => !isTrashedPath(f.workspace_path))).length,0) },
    { group: '创作与资产', id: 'workflows', label: '工作流与规范', count: () => DATA.docs.filter(d => d.section === 'workflow' && !isTrashedPath(d.rel_workspace)).length },
    { group: '创作与资产', id: 'trash', label: '🗑 垃圾桶', count: () => getTrashList().length },
  ];

  function renderSidebar() {
    let lastGroup = '';
    $('#sidebar').innerHTML = NAV_ITEMS.map(item => {
      let grp = '';
      if (item.group !== lastGroup) {
        lastGroup = item.group;
        grp = `<div class="nav-group-label">${item.group}</div>`;
      }
      const c = item.count();
      const badgeCls = (item.id === 'trash' && c > 0) ? 'nav-badge trash-has-items' : 'nav-badge';
      return `${grp}<button class="nav-btn ${state.view === item.id ? 'active' : ''}" data-view="${item.id}">
        <span>${item.label}</span>
        ${c !== '' ? `<span class="${badgeCls}">${c}</span>` : ''}
      </button>`;
    }).join('');
    document.querySelectorAll('.nav-btn').forEach(btn => {
      btn.onclick = () => {
        const nextView = btn.dataset.view;
        if (nextView === 'samples') state.sampleFolder = null;
        if (nextView === 'outputs') state.outputFolder = null;
        state.view = nextView;
        state.iconPage = 1;
        render();
      };
    });
  }

  function renderGlobalSearchResults() {
    const q = state.query.trim();
    if (lazyState.icons !== 'ready') {
      ensureIconsLoaded(() => render());
    }
    const icons = DATA.icons.map((x, idx) => ({ ...x, _idx: idx }))
      .filter(x => matchGame(x.game) && matchQuery(`${x.zh_CN} ${x.zh_TW} ${x.en} ${x.id} ${x.aliases || ''} ${x.category} ${x.group} ${x.section}`));
    const wikis = [...DATA.mechanics_wiki, ...DATA.crafting_wiki].filter(x => matchGame(x.game) && matchQuery(`${x.title} ${x.topic} ${x.id} ${x.category}`));
    const docs = DATA.docs.filter(x => matchGame(x.game) && matchQuery(`${x.title} ${x.rel_workspace} ${x.content.slice(0, 6000)}`));
    const tracks = DATA.music.filter(x => matchGame('common') && matchQuery(`${x.filename} ${x.id} ${x.codec}`));

    const total = icons.length + wikis.length + docs.length + tracks.length;
    const iconLoadingHint = lazyState.icons !== 'ready' ? '（图标索引正在后台加载，稍候自动补全）' : '';
    return `
      <div class="section-head">
        <div>
          <h1>全局搜索：“${esc(q)}”</h1>
          <p>共找到 ${total} 条匹配结果（图标/译名 ${icons.length} · 离线 Wiki ${wikis.length} · 文档 ${docs.length} · 音乐 ${tracks.length}）${iconLoadingHint}</p>
        </div>
        <button class="btn" onclick="document.getElementById('globalSearch').value='';window.__clearSearch();">清除搜索</button>
      </div>
      ${total === 0 ? '<div class="empty">没有匹配的结果，试试换个中英文关键词或切换顶部游戏筛选。</div>' : ''}
      ${icons.length ? `<div class="panel">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <h2 style="margin:0;">图标素材 (${icons.length}${icons.length > 24 ? '，显示前 24 张' : ''})</h2>
          <button class="btn btn-sm" onclick="window.__goView('icons')">在画廊查看全部</button>
        </div>
        <div class="icon-grid">${icons.slice(0, 24).map(renderIconCard).join('')}</div>
      </div>` : ''}
      ${wikis.length ? `<div class="panel"><h2>离线 Wiki 条目 (${wikis.length})</h2><div class="wiki-grid">${wikis.slice(0, 24).map(renderWikiCard).join('')}</div></div>` : ''}
      ${docs.length ? `<div class="panel"><h2>指南与规范文档 (${docs.length})</h2><div class="card-grid">${docs.map(d => `
        <div class="item-card">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <span class="item-title">${esc(d.title)}</span>${gameTag(d.game)}
          </div>
          <div class="item-meta">${esc(d.rel_workspace)}</div>
          <div><button class="btn btn-sm btn-primary" onclick="window.__openDoc('${d.id}','${d.section}')">打开阅读</button></div>
        </div>`).join('')}</div></div>` : ''}
      ${tracks.length ? `<div class="panel"><h2>BGM 音乐 (${tracks.length})</h2>${tracks.map(renderTrackCard).join('')}</div>` : ''}
    `;
  }

  function renderOverview() {
    const icStats = getIconStats();
    const poe1Icons = icStats.poe1;
    const poe2Icons = icStats.poe2;
    const sampleCount = NAV_ITEMS.find(item => item.id === "samples").count();
    const outCount = NAV_ITEMS.find(item => item.id === "outputs").count();

    return `
      <div class="section-head">
        <div>
          <h1>资料库总览</h1>
          <p>一站式聚合 PoE1 / PoE2 术语、图标、官方 UI 纹理、机制、工艺、BGM、模板与工作流规范（100% 离线可用）</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <a class="btn btn-primary" href="poe-knowledge/workbench.html" target="_blank" style="text-decoration:none;">三语联动工作台 ↗</a>
          <a class="btn" href="templates/registry.json" target="_blank" style="text-decoration:none;">模板索引 JSON ↗</a>
          <button class="btn" onclick="window.__goView('workflows')">打开工作流中心</button>
          <button class="btn" onclick="window.__copy('${esc(DATA.commands[0].cmd)}','已复制刷新命令')">复制刷新命令</button>
        </div>
      </div>

      <div class="stat-grid">
        <div class="stat-card" onclick="window.__goView('icons')">
          <div class="stat-num">${icStats.total}</div>
          <div class="stat-label">图标与多语言译名</div>
          <div class="stat-sub">PoE1 ${poe1Icons} · PoE2 ${poe2Icons}</div>
        </div>
        <div class="stat-card" onclick="window.__goView('mechanics')">
          <div class="stat-num">${DATA.mechanics_wiki.length}</div>
          <div class="stat-label">机制离线 Wiki</div>
          <div class="stat-sub">含两代中文摘要与 PoB 快照</div>
        </div>
        <div class="stat-card" onclick="window.__goView('crafting')">
          <div class="stat-num">${DATA.crafting_wiki.length}</div>
          <div class="stat-label">工艺离线 Wiki</div>
          <div class="stat-sub">含工艺流程与实战路线手册</div>
        </div>
        <div class="stat-card" onclick="window.__goView('music')">
          <div class="stat-num">${DATA.music.length}</div>
          <div class="stat-label">BGM 音乐库</div>
          <div class="stat-sub">支持页内试听与 ID 复制</div>
        </div>
        <div class="stat-card" onclick="window.__goView('samples')">
          <div class="stat-num">${sampleCount}</div>
          <div class="stat-label">可复用模板库</div>
          <div class="stat-sub">templates/ 按分类浏览</div>
        </div>
        <div class="stat-card" onclick="window.__goView('outputs')">
          <div class="stat-num">${outCount}</div>
          <div class="stat-label">交付成品项目</div>
          <div class="stat-sub">仅展示清单中的交付文件</div>
        </div>
      </div>

      <div class="panel">
        <h2>常用本地命令（一键复制）</h2>
        <div class="cmd-grid">
          ${DATA.commands.map(c => `
            <div class="cmd-card">
              <div class="cmd-card-top">
                <span class="cmd-title">${esc(c.title)}</span>
                <button class="btn btn-sm" onclick="window.__copy('${esc(c.cmd)}','已复制命令')">复制</button>
              </div>
              <div class="cmd-desc">${esc(c.desc)}</div>
              <div class="cmd-code">${esc(c.cmd)}</div>
            </div>
          `).join('')}
        </div>
      </div>

      <div class="panel">
        <h2>PoB 计算与源码快照</h2>
        <div class="card-grid">
          ${DATA.pob_snapshots.map(p => `
            <div class="item-card">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span class="item-title">${esc(p.title)}</span>${gameTag(p.game)}
              </div>
              <div class="item-meta">版本：${esc(p.version)} · 天赋树：${esc(p.tree_version)}</div>
              <div class="cmd-code">${esc(p.cli)}</div>
              <div><button class="btn btn-sm" onclick="window.__copy('${esc(p.cli)}','已复制命令')">复制计算命令</button></div>
            </div>
          `).join('')}
        </div>
      </div>
    `;
  }

  function renderIconCard(ic) {
    const label = ic.zh_CN || ic.zh_TW || ic.en || ic.id;
    const sub = ic.en && ic.en !== label ? ic.en : (ic.section || ic.group || ic.category);
    return `
      <div class="icon-card" onclick="window.__openIcon(${ic._idx})">
        <span class="tag ${ic.game === 'poe1' ? 'tag-poe1' : 'tag-poe2'} icon-corner">${ic.game === 'poe1' ? '1' : '2'}</span>
        <div class="icon-thumb-box"><img src="${esc(ic.path)}" loading="lazy" alt="" /></div>
        <div class="icon-name" title="${esc(label)}">${esc(label)}</div>
        <div class="icon-sub" title="${esc(sub)}">${esc(sub)}</div>
      </div>
    `;
  }

  function renderIcons() {
    if (lazyState.icons !== 'ready') {
      ensureIconsLoaded(() => render());
      return `<div class="section-head"><div><h1>图标与多语言索引</h1><p>正在按需加载 ${getIconStats().total} 条图标索引数据，请稍候…</p></div></div><div class="empty">加载中…</div>`;
    }
    const all = DATA.icons.map((x, idx) => ({ ...x, _idx: idx }));
    const cats = [...new Set(all.map(i => i.category).filter(Boolean))].sort();
    const groups = [...new Set(all.filter(i => state.iconCat === 'all' || i.category === state.iconCat).map(i => i.section || i.group).filter(Boolean))].sort();

    const filtered = all.filter(i => {
      if (!matchGame(i.game)) return false;
      if (state.iconCat !== 'all' && i.category !== state.iconCat) return false;
      if (state.iconGroup !== 'all' && (i.section || i.group) !== state.iconGroup) return false;
      if (state.iconOverrideOnly && !i.override) return false;
      return matchQuery(`${i.zh_CN} ${i.zh_TW} ${i.en} ${i.id} ${i.aliases || ''} ${i.category} ${i.group} ${i.section}`);
    });

    const perPage = 96;
    const totalPages = Math.max(1, Math.ceil(filtered.length / perPage));
    if (state.iconPage > totalPages) state.iconPage = 1;
    const slice = filtered.slice((state.iconPage - 1) * perPage, state.iconPage * perPage);

    return `
      <div class="section-head">
        <div>
          <h1>图标素材画廊</h1>
          <p>共匹配 ${filtered.length} / ${all.length} 张图标，点击任意图标可放大预览并一键复制路径或 Markdown</p>
        </div>
      </div>
      <div class="toolbar">
        <select class="select" id="selIconCat">
          <option value="all">全部类别</option>
          ${cats.map(c => `<option value="${esc(c)}" ${state.iconCat === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
        </select>
        <select class="select" id="selIconGroup">
          <option value="all">全部分组 / 交易品类</option>
          ${groups.map(g => `<option value="${esc(g)}" ${state.iconGroup === g ? 'selected' : ''}>${esc(g)}</option>`).join('')}
        </select>
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--text-dim);cursor:pointer;">
          <input type="checkbox" id="chkIconOverride" ${state.iconOverrideOnly ? 'checked' : ''} /> 仅显示手工覆盖素材
        </label>
      </div>
      ${slice.length ? `<div class="icon-grid">${slice.map(renderIconCard).join('')}</div>` : '<div class="empty">当前筛选条件下无图标</div>'}
      <div class="pager">
        <button class="btn btn-sm" ${state.iconPage <= 1 ? 'disabled' : ''} onclick="window.__iconPage(${state.iconPage - 1})">上一页</button>
        <span style="font-size:12.5px;color:var(--text-dim);">第 ${state.iconPage} / ${totalPages} 页</span>
        <button class="btn btn-sm" ${state.iconPage >= totalPages ? 'disabled' : ''} onclick="window.__iconPage(${state.iconPage + 1})">下一页</button>
      </div>
    `;
  }

  function renderWikiCard(w) {
    return `
      <div class="wiki-card" onclick="window.__openWiki('${esc(w.key)}')">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <strong style="font-size:13.5px;">${esc(w.title)}</strong>
          ${gameTag(w.game)}
        </div>
        <div style="font-size:12px;color:var(--text-muted);margin-top:4px;">${esc(w.category)} · ${fmtBytes(w.bytes)} · ${esc(w.retrieved || '')}</div>
      </div>
    `;
  }

  function renderMechanics() {
    const tabs = [
      { id: 'poe2-ref', label: 'PoE2 机制摘要' },
      { id: 'poe1-ref', label: 'PoE1 机制摘要' },
      { id: 'cross-diff', label: 'PoE1/2 跨代差异对照' },
      { id: 'readme', label: '跨代对照与计算入口' },
      { id: 'wiki', label: `离线 Wiki 库 (${DATA.mechanics_wiki.length})` },
    ];
    let body = '';
    if (state.mechTab === 'poe2-ref') body = renderDocPanel(DATA.docs.find(d => d.id === 'mech-poe2'));
    else if (state.mechTab === 'poe1-ref') body = renderDocPanel(DATA.docs.find(d => d.id === 'mech-poe1'));
    else if (state.mechTab === 'cross-diff') body = renderDocPanel(DATA.docs.find(d => d.id === 'cross-diff'));
    else if (state.mechTab === 'readme') body = renderDocPanel(DATA.docs.find(d => d.id === 'mech-readme'));
    else {
      const cats = [...new Set(DATA.mechanics_wiki.map(w => w.category).filter(Boolean))].sort();
      const list = DATA.mechanics_wiki.filter(w => matchGame(w.game) && (state.wikiCat === 'all' || w.category === state.wikiCat) && matchQuery(`${w.title} ${w.topic} ${w.id} ${w.category}`));
      body = `
        <div class="toolbar">
          <select class="select" id="selWikiCat">
            <option value="all">全部机制分类</option>
            ${cats.map(c => `<option value="${esc(c)}" ${state.wikiCat === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
          </select>
          <span style="font-size:12.5px;color:var(--text-muted);">共 ${list.length} 篇离线 Wiki，点击卡片即可在右侧抽屉阅读原文</span>
        </div>
        ${list.length ? `<div class="wiki-grid">${list.map(renderWikiCard).join('')}</div>` : '<div class="empty">无匹配 Wiki 条目</div>'}
      `;
    }

    return `
      <div class="section-head">
        <div><h1>机制资料与离线 Wiki</h1><p>PoE1 / PoE2 核心机制中文摘要、跨代对照与离线 Wiki 原文</p></div>
      </div>
      <div class="tabs">
        ${tabs.map(t => `<button class="tab ${state.mechTab === t.id ? 'active' : ''}" onclick="window.__setMechTab('${t.id}')">${t.label}</button>`).join('')}
      </div>
      ${body}
    `;
  }

  function renderCrafting() {
    const tabs = [
      { id: 'poe2-ref', label: 'PoE2 工艺参考' },
      { id: 'poe1-ref', label: 'PoE1 工艺参考' },
      { id: 'wiki', label: `工艺离线 Wiki (${DATA.crafting_wiki.length})` },
      { id: 'doc-wf', label: '工艺文档流程' },
      { id: 'craft-wf', label: '工艺建模流程' },
    ];
    let body = '';
    if (state.craftTab === 'poe2-ref') body = renderDocPanel(DATA.docs.find(d => d.id === 'craft-poe2'));
    else if (state.craftTab === 'poe1-ref') body = renderDocPanel(DATA.docs.find(d => d.id === 'craft-poe1'));
    else if (state.craftTab === 'doc-wf') body = renderDocPanel(DATA.docs.find(d => d.id === 'wf-craft-doc'));
    else if (state.craftTab === 'craft-wf') body = renderDocPanel(DATA.docs.find(d => d.id === 'wf-craft'));
    else {
      const list = DATA.crafting_wiki.filter(w => matchGame(w.game) && matchQuery(`${w.title} ${w.topic} ${w.id} ${w.category}`));
      body = list.length ? `<div class="wiki-grid">${list.map(renderWikiCard).join('')}</div>` : '<div class="empty">无匹配工艺 Wiki</div>';
    }

    return `
      <div class="section-head">
        <div><h1>装备工艺规则库</h1><p>PoE1 / PoE2 工艺规则参考、离线 Wiki 与工艺流程快捷入口</p></div>
      </div>
      <div class="tabs">
        ${tabs.map(t => `<button class="tab ${state.craftTab === t.id ? 'active' : ''}" onclick="window.__setCraftTab('${t.id}')">${t.label}</button>`).join('')}
      </div>
      ${body}
    `;
  }

  function renderTrackCard(t) {
    const kbps = t.bit_rate_bps ? Math.round(t.bit_rate_bps / 1000) + ' kbps' : '';
    const tEnc = encodeTrashPayload({
      path: t.workspace_path,
      name: t.filename,
      kind: 'music',
      category: 'BGM 音乐',
      isDir: false,
      bytes: t.bytes || 0,
    });
    return `
      <div class="track-card">
        <div class="track-top">
          <div>
            <div style="font-weight:700;font-size:14px;">${esc(t.filename)}</div>
            <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">
              ID: <code>${esc(t.id)}</code> · 时长 ${fmtDur(t.duration_seconds)} · ${esc(t.codec)} · ${t.sample_rate_hz} Hz · ${kbps} · ${fmtBytes(t.bytes)}
            </div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn btn-sm btn-primary" onclick="window.__copy('${esc(t.id)}','已复制曲目 ID')">复制 ID</button>
            <button class="btn btn-sm" onclick="window.__copy('${esc(t.workspace_path)}','已复制音频路径')">复制路径</button>
            <button class="btn btn-sm btn-danger" onclick="window.__trashEnc('${tEnc}')">🗑 垃圾桶</button>
          </div>
        </div>
        <audio controls preload="metadata" src="${esc(t.href)}"></audio>
      </div>
    `;
  }

  function renderMusic() {
    const list = DATA.music.filter(t => !isTrashedPath(t.workspace_path) && matchQuery(`${t.filename} ${t.id} ${t.codec}`));
    return `
      <div class="section-head">
        <div><h1>BGM 音乐试听库</h1><p>共 ${list.length} 首本地曲目（源自 music-library/index.json），支持直接在线试听、复制剪辑引用 ID 或移入垃圾桶</p></div>
      </div>
      ${list.length ? list.map(renderTrackCard).join('') : '<div class="empty">无匹配曲目</div>'}
    `;
  }

  // Flatten all sample & output files into gallery assets (matching Icon Gallery UX)
  const ALL_SAMPLE_ASSETS = (() => {
    const imgExts = new Set(['.png', '.webp', '.jpg', '.jpeg', '.gif']);
    const vidExts = new Set(['.mp4', '.mov', '.mkv', '.webm']);
    const txtExts = new Set(['.md', '.txt', '.csv', '.srt', '.json']);
    const list = [];
    for (const grp of [...DATA.samples, ...DATA.outputs]) {
      for (const proj of grp.entries) {
        for (const f of proj.top_files) {
          let mediaType = 'other';
          if (vidExts.has(f.ext)) mediaType = 'video';
          else if (imgExts.has(f.ext)) mediaType = 'image';
          else if (f.ext === '.html') mediaType = 'html';
          else if (txtExts.has(f.ext)) mediaType = 'doc';
          const baseName = f.name.split('/').pop();
          list.push({
            kind: proj.kind,
            category: proj.category,
            project: proj.name,
            project_path: proj.workspace_path,
            mtime: proj.mtime,
            mediaType,
            name: baseName,
            relName: f.name,
            href: f.href,
            workspace_path: f.workspace_path,
            ext: f.ext,
            bytes: f.bytes,
            text_key: f.text_key || '',
          });
        }
      }
    }
    const order = { video: 0, html: 1, image: 2, doc: 3, other: 4 };
    list.sort((a, b) => (order[a.mediaType] - order[b.mediaType]) || a.project.localeCompare(b.project) || a.relName.localeCompare(b.relName));
    return list;
  })();

  let currentFilteredAssets = [];

  function openAssetDrawer(filteredPos) {
    const a = currentFilteredAssets[filteredPos];
    if (!a) return;
    const prevBtn = filteredPos > 0 ? `<button class="btn btn-sm" onclick="window.__openAsset(${filteredPos - 1})">← 上一项</button>` : '';
    const nextBtn = filteredPos < currentFilteredAssets.length - 1 ? `<button class="btn btn-sm" onclick="window.__openAsset(${filteredPos + 1})">下一项 →</button>` : '';
    const mdRef = a.mediaType === 'image' ? `![${a.name}](${a.workspace_path})` : `[${a.name}](${a.workspace_path})`;

    let previewHtml = '';
    if (a.mediaType === 'video') {
      previewHtml = `<div style="background:#080a0f;border:1px solid var(--border);border-radius:10px;overflow:hidden;margin-bottom:14px;">
        <video src="${esc(a.href)}" controls autoplay style="width:100%;max-height:380px;display:block;"></video>
      </div>`;
    } else if (a.mediaType === 'image') {
      previewHtml = `<div style="background:repeating-conic-gradient(#1b2130 0% 25%, #121622 0% 50%) 50% / 16px 16px;border:1px solid var(--border);border-radius:10px;padding:12px;display:grid;place-items:center;margin-bottom:14px;">
        <img src="${esc(a.href)}" style="max-width:100%;max-height:380px;object-fit:contain;" />
      </div>`;
    } else if (a.mediaType === 'html') {
      previewHtml = `<div class="panel" style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px;">
        <div><strong>交互网页 / 审片页面</strong><div style="font-size:12px;color:var(--text-muted);">${esc(a.relName)}</div></div>
        <a class="btn btn-primary" href="${esc(a.href)}" target="_blank">在新窗口打开</a>
      </div>`;
    } else if (a.text_key) {
      if (lazyState.wiki !== 'ready') {
        previewHtml = '<div class="panel" style="color:var(--text-dim);margin-bottom:14px;">正在按需加载文本预览…</div>';
        ensureWikiLoaded(() => {
          if (currentFilteredAssets[filteredPos] === a && $('#drawerBackdrop').classList.contains('open')) openAssetDrawer(filteredPos);
        });
      } else if (WIKI_BODIES[a.text_key]) {
        const body = WIKI_BODIES[a.text_key];
        previewHtml = a.ext === '.md'
          ? `<article class="md-body" style="padding:14px 16px;max-height:420px;overflow:auto;margin-bottom:14px;">${renderMarkdown(body).html}</article>`
          : `<div class="wiki-pre" style="max-height:420px;overflow:auto;margin-bottom:14px;">${esc(body)}</div>`;
      }
    }

    const typeLabel = { video: '视频', image: '图片', html: '审片/HTML', doc: '文档', other: '其他文件' }[a.mediaType] || a.mediaType;
    const html = `
      ${previewHtml}
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px;">
        <span class="tag ${a.kind === 'sample' ? 'tag-gold' : 'tag-green'}">${a.kind === 'sample' ? '可复用模板' : '交付成品'}</span>
        <span class="tag">${esc(a.category)}</span>
        <span class="tag">${esc(typeLabel)}</span>
        <span class="tag">${esc(a.project)}</span>
        <span style="margin-left:auto;display:flex;gap:6px;">${prevBtn}${nextBtn}</span>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;">
        <button class="btn btn-primary" onclick="window.__copy('${esc(a.workspace_path)}','已复制工作区路径')">复制文件路径</button>
        <button class="btn" onclick="window.__copy('${esc(a.project_path)}','已复制项目目录')">复制项目目录</button>
        <button class="btn" onclick="window.__copy('${esc(mdRef)}','已复制 Markdown')">复制 Markdown</button>
        <a class="btn" href="${esc(a.href)}" target="_blank">新窗口打开</a>
        <button class="btn btn-danger" onclick="window.__trashEnc('${encodeTrashPayload({ path: a.workspace_path, name: a.name, kind: a.kind, category: a.category, isDir: false, bytes: a.bytes || 0 })}');closeDrawer();">🗑 移入垃圾桶</button>
      </div>
      <div class="panel" style="margin:0;font-size:12.5px;">
        <div><strong>文件名：</strong><code>${esc(a.relName)}</code></div>
        <div style="margin-top:6px;"><strong>所属项目：</strong>${esc(a.project)}</div>
        <div style="margin-top:6px;"><strong>本地路径：</strong><code>${esc(a.workspace_path)}</code></div>
        <div style="margin-top:6px;"><strong>文件大小：</strong>${fmtBytes(a.bytes)} · 更新于 ${esc(a.mtime)}</div>
      </div>
    `;
    openDrawer(a.name, a.workspace_path, html);
  }
  window.__openAsset = openAssetDrawer;

  function renderAssetCard(a, filteredPos) {
    let thumb = '';
    let badge = '';
    if (a.mediaType === 'image') {
      thumb = `<img src="${esc(a.href)}" loading="lazy" alt="" />`;
      badge = '<span class="asset-corner asset-corner-img">图</span>';
    } else if (a.mediaType === 'video') {
      thumb = `<video src="${esc(a.href)}" preload="metadata" muted></video><div class="asset-play-dot">▶</div>`;
      badge = '<span class="asset-corner asset-corner-vid">视频</span>';
    } else if (a.mediaType === 'html') {
      thumb = `<span style="font-size:24px;color:var(--green);">🌐</span>`;
      badge = '<span class="asset-corner asset-corner-html">HTML</span>';
    } else {
      thumb = `<span style="font-size:22px;color:var(--text-dim);">📄</span>`;
      badge = `<span class="asset-corner">${esc(a.ext.replace('.','').toUpperCase())}</span>`;
    }
    const aEnc = encodeTrashPayload({
      path: a.workspace_path,
      name: a.name,
      kind: a.kind,
      category: a.category,
      isDir: false,
      bytes: a.bytes || 0,
    });
    return `
      <div class="asset-card" onclick="window.__openAsset(${filteredPos})">
        <div class="asset-thumb">
          ${thumb}
          ${badge}
          <button class="trash-card-btn" title="移入垃圾桶" onclick="event.stopPropagation();window.__trashEnc('${aEnc}')">🗑</button>
        </div>
        <div class="asset-name" title="${esc(a.relName)}">${esc(a.name)}</div>
        <div class="asset-sub" title="${esc(a.project)}">${esc(a.project)} · ${fmtBytes(a.bytes)}</div>
      </div>
    `;
  }

  function renderLibraryView(kind) {
    const isSample = kind === 'sample';
    const groups = isSample ? DATA.samples : DATA.outputs;
    const title = isSample ? '可复用模板库' : '交付成品库';
    const dirLabel = isSample ? '已登记的现行模板' : '交付清单';
    const folderKey = isSample ? 'sampleFolder' : 'outputFolder';
    const catKey = isSample ? 'sampleCat' : 'outputCat';
    const typeKey = isSample ? 'sampleType' : 'outputType';
    const pageKey = isSample ? 'samplePage' : 'outputPage';

    const projects = groups.flatMap(g => g.entries).filter(p => p.top_files.some(f => !isTrashedPath(f.workspace_path)));
    const activeProj = projects.find(p => p.workspace_path === state[folderKey]);

    // Level 2: Inside a selected project folder -> Icon Gallery UX
    if (activeProj) {
      currentFilteredAssets = ALL_SAMPLE_ASSETS.filter(a => {
        if (a.kind !== kind || a.project_path !== activeProj.workspace_path) return false;
        if (isTrashedPath(a.workspace_path)) return false;
        if (state[typeKey] !== 'all' && a.mediaType !== state[typeKey]) return false;
        return matchQuery(`${a.name} ${a.relName} ${a.mediaType}`);
      });

      const perPage = 48;
      const totalPages = Math.max(1, Math.ceil(currentFilteredAssets.length / perPage));
      if (state[pageKey] > totalPages) state[pageKey] = 1;
      const start = (state[pageKey] - 1) * perPage;
      const slice = currentFilteredAssets.slice(start, start + perPage);
      const projTrashEnc = encodeTrashPayload({
        path: activeProj.workspace_path,
        name: activeProj.name,
        kind,
        category: activeProj.category,
        isDir: true,
        bytes: activeProj.bytes || 0,
      });

      return `
        <div class="section-head">
          <div>
            <h1>${esc(activeProj.name)}</h1>
            <p>${esc(activeProj.workspace_path)} · 共 ${currentFilteredAssets.length} 个素材文件，点击任意卡片在右侧抽屉播放或预览</p>
          </div>
        </div>
        <div class="breadcrumb-bar">
          <button class="btn btn-sm btn-primary" onclick="window.__exitFolder('${kind}')">← 返回${title}</button>
          <span style="color:var(--text-muted);">/</span>
          <span class="tag">${esc(activeProj.category)}</span>
          <strong>${esc(activeProj.name)}</strong>
          <div style="margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            <select class="select" id="selLibType" data-kind="${kind}">
              <option value="all" ${state[typeKey] === 'all' ? 'selected' : ''}>全部媒体类型</option>
              <option value="video" ${state[typeKey] === 'video' ? 'selected' : ''}>视频 (MP4/MOV)</option>
              <option value="image" ${state[typeKey] === 'image' ? 'selected' : ''}>图片截图</option>
              <option value="html" ${state[typeKey] === 'html' ? 'selected' : ''}>审片 / HTML</option>
              <option value="doc" ${state[typeKey] === 'doc' ? 'selected' : ''}>文档 / 字幕 / JSON</option>
              <option value="other" ${state[typeKey] === 'other' ? 'selected' : ''}>其他文件</option>
            </select>
            <button class="btn btn-sm" onclick="window.__copy('${esc(activeProj.workspace_path)}','已复制目录路径')">复制目录路径</button>
            <button class="btn btn-sm btn-danger" onclick="window.__trashEnc('${projTrashEnc}');window.__exitFolder('${kind}');">🗑 清单文件移入垃圾桶</button>
          </div>
        </div>
        ${slice.length ? `<div class="asset-grid">${slice.map((a, i) => renderAssetCard(a, start + i)).join('')}</div>` : '<div class="empty">当前筛选条件下无素材</div>'}
        ${totalPages > 1 ? `
          <div class="pager">
            <button class="btn btn-sm" ${state[pageKey] <= 1 ? 'disabled' : ''} onclick="window.__libPage('${kind}',${state[pageKey] - 1})">上一页</button>
            <span style="font-size:12.5px;color:var(--text-dim);">第 ${state[pageKey]} / ${totalPages} 页</span>
            <button class="btn btn-sm" ${state[pageKey] >= totalPages ? 'disabled' : ''} onclick="window.__libPage('${kind}',${state[pageKey] + 1})">下一页</button>
          </div>
        ` : ''}
      `;
    }

    // Level 1: Project folders grouped by category
    const cats = [...new Set(groups.map(g => g.category))].sort();
    const filteredProjects = projects.filter(p => {
      if (state[catKey] !== 'all' && p.category !== state[catKey]) return false;
      return matchQuery(`${p.name} ${p.category} ${p.workspace_path} ${p.top_files.map(f => f.name).join(' ')}`);
    });

    const folderCards = filteredProjects.map(p => {
      const hasVid = p.videos && p.videos.length > 0;
      const hasImg = p.images && p.images.length > 0;
      const hasHtml = p.htmls && p.htmls.length > 0;
      let thumb = `<span style="font-size:28px;color:var(--text-muted);">📁</span>`;
      if (p.preview_img) {
        thumb = `<img src="${esc(p.preview_img)}" loading="lazy" alt="" />${hasVid ? '<div class="asset-play-dot">▶</div>' : ''}`;
      } else if (p.preview_vid) {
        thumb = `<video src="${esc(p.preview_vid)}" preload="metadata" muted></video><div class="asset-play-dot">▶</div>`;
      }
      const badges = [
        hasVid ? `<span class="folder-pill">🎬 ${p.videos.length}</span>` : '',
        hasImg ? `<span class="folder-pill">🖼 ${p.images.length}</span>` : '',
        hasHtml ? `<span class="folder-pill">🌐 ${p.htmls.length}</span>` : '',
      ].filter(Boolean).join('');

      const pEnc = encodeTrashPayload({
        path: p.workspace_path,
        name: p.name,
        kind,
        category: p.category,
        isDir: true,
        bytes: p.bytes || 0,
      });
      return `
        <div class="folder-card" onclick="window.__enterFolder('${kind}',this.dataset.path)" data-path="${esc(p.workspace_path)}">
          <div class="folder-thumb">
            ${thumb}
            <div class="folder-badges">${badges}</div>
            <button class="trash-card-btn" title="将清单中的文件移入垃圾桶" onclick="event.stopPropagation();window.__trashEnc('${pEnc}')">🗑</button>
          </div>
          <div class="folder-title-row">
            <span class="folder-name" title="${esc(p.name)}">📁 ${esc(p.name)}</span>
            <span class="tag">${esc(p.category)}</span>
          </div>
          <div class="folder-meta">${p.file_count} 个文件 · ${fmtBytes(p.bytes)}</div>
        </div>
      `;
    }).join('');

    const emptyHint = isSample
      ? '暂无匹配的现行模板'
      : '没有匹配的成品。可调整筛选条件，或在 Project output/deliveries.json 登记交付文件后重建工作台。';

    return `
      <div class="section-head">
        <div>
          <h1>${title}</h1>
          <p>${dirLabel} 按项目文件夹分类展示（共 ${filteredProjects.length} 个项目），点击任意文件夹进入素材画廊</p>
        </div>
      </div>
      <div class="toolbar">
        <select class="select" id="selLibCat" data-kind="${kind}">
          <option value="all">全部目录分类</option>
          ${cats.map(c => `<option value="${esc(c)}" ${state[catKey] === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
        </select>
      </div>
      ${filteredProjects.length ? `<div class="folder-grid">${folderCards}</div>` : `<div class="empty">${emptyHint}</div>`}
    `;
  }

  function renderWorkflows() {
    const wfDocs = DATA.docs.filter(d => d.section === 'workflow' && !isTrashedPath(d.rel_workspace));
    const cur = wfDocs.find(d => d.id === state.wfDocId) || wfDocs[0];
    const wfTrashBtn = cur ? `<button class="btn btn-sm btn-danger" onclick="window.__trashEnc('${encodeTrashPayload({
      path: cur.rel_workspace,
      name: cur.title,
      kind: 'workflow',
      category: '工作流与规范',
      isDir: false,
      bytes: (cur.content || '').length,
    })}')">🗑 移入垃圾桶</button>` : '';
    return `
      <div class="section-head">
        <div><h1>工作流与规范中心</h1><p>攻略协作、视频制作、自检机制与问题台账统一查阅</p></div>
        <div style="display:flex;gap:8px;align-items:center;">${wfTrashBtn}</div>
      </div>
      <div class="tabs">
        ${wfDocs.map(d => `<button class="tab ${cur && cur.id === d.id ? 'active' : ''}" onclick="window.__setWfDoc('${d.id}')">${esc(d.title)}</button>`).join('')}
      </div>
      ${cur ? renderDocPanel(cur) : '<div class="empty">当前工作流文档已全部移入垃圾桶，可在垃圾桶中还原。</div>'}
    `;
  }

  function renderTrash() {
    const items = getTrashList();
    const totalBytes = items.reduce((s, x) => s + (x.bytes || 0), 0);
    const kindLabels = {
      media: ['官方原图/B-Roll', 'tag-poe2'],
      music: ['BGM 音乐', 'tag-gold'],
      sample: ['可复用模板', 'tag-gold'],
      output: ['交付成品', 'tag-green'],
      workflow: ['工作流与规范', 'tag-poe2'],
    };
    const statusPill = state.trashServerUrl
      ? `<span class="trash-status-pill online">● 本地清理服务已连接（支持网页直接一键清理）</span>`
      : `<span class="trash-status-pill offline">○ 纯离线模式（点击清理可复制/下载脚本，或运行 启动工作台.cmd）</span>`;

    const rowsHtml = items.length ? `<div class="trash-list">${items.map(it => {
      const [kLbl, kCls] = kindLabels[it.kind] || [it.kind, ''];
      const pEnc = encodeURIComponent(it.path);
      return `
        <div class="trash-row">
          <div class="trash-row-main">
            <div class="trash-row-title">
              <span>${it.isDir ? '📁' : '📄'} ${esc(it.name)}</span>
              <span class="tag ${kCls}">${esc(kLbl)}</span>
              ${it.category ? `<span class="tag">${esc(it.category)}</span>` : ''}
              <span class="tag">${it.isDir ? '整个文件夹' : '单文件'}</span>
              ${it.bytes ? `<span style="font-size:12px;color:var(--text-muted);font-weight:400;">${fmtBytes(it.bytes)}</span>` : ''}
            </div>
            <div class="trash-row-path">${esc(it.path)}</div>
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0;">
            <button class="btn btn-sm" onclick="window.__copyEnc('${pEnc}','已复制路径')">复制路径</button>
            <button class="btn btn-sm btn-primary" onclick="window.__restoreTrash('${pEnc}')">↩ 放回原处</button>
          </div>
        </div>`;
    }).join('')}</div>` : '<div class="empty">垃圾桶是空的。在「创作与资产」的任意音乐、模板、成品文件或工作流页面点击「🗑」按钮即可归类到此。</div>';

    return `
      <div class="section-head">
        <div>
          <h1>🗑 创作与资产垃圾桶</h1>
          <p>已归类待清理的资产会暂时从工作台列表隐藏；点击「一键清理垃圾桶」会将文件安全移入 Windows 回收站并刷新门户。</p>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
          <button class="btn btn-sm" onclick="window.__recheckTrashServer()">检测本地服务</button>
          <button class="btn btn-sm" ${items.length ? '' : 'disabled'} onclick="window.__restoreAllTrash()">↩ 全部还原</button>
          <button class="btn btn-danger" ${(items.length && !state.trashBusy) ? '' : 'disabled'} onclick="window.__emptyTrash()">${state.trashBusy ? '正在清理并重建...' : `🗑 一键清理垃圾桶 (${items.length})`}</button>
        </div>
      </div>
      <div class="trash-banner">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          ${statusPill}
          <span style="font-size:12.5px;color:var(--text-dim);">待清理：<strong>${items.length}</strong> 项 · 约 <strong>${fmtBytes(totalBytes)}</strong></span>
        </div>
        <span style="font-size:12px;color:var(--text-muted);">仅允许清理 music-library / templates / Project output / workflows 目录内文件</span>
      </div>
      ${rowsHtml}
    `;
  }

  function bindDynamicEvents() {
    const selCat = $('#selIconCat');
    if (selCat) selCat.onchange = () => { state.iconCat = selCat.value; state.iconGroup = 'all'; state.iconPage = 1; render(); };
    const selGrp = $('#selIconGroup');
    if (selGrp) selGrp.onchange = () => { state.iconGroup = selGrp.value; state.iconPage = 1; render(); };
    const chkOvr = $('#chkIconOverride');
    if (chkOvr) chkOvr.onchange = () => { state.iconOverrideOnly = chkOvr.checked; state.iconPage = 1; render(); };
    const selWiki = $('#selWikiCat');
    if (selWiki) selWiki.onchange = () => { state.wikiCat = selWiki.value; render(); };
    const selLibCat = $('#selLibCat');
    if (selLibCat) selLibCat.onchange = () => {
      const k = selLibCat.dataset.kind;
      if (k === 'sample') { state.sampleCat = selLibCat.value; } else { state.outputCat = selLibCat.value; }
      render();
    };
    const selLibType = $('#selLibType');
    if (selLibType) selLibType.onchange = () => {
      const k = selLibType.dataset.kind;
      if (k === 'sample') { state.sampleType = selLibType.value; state.samplePage = 1; }
      else { state.outputType = selLibType.value; state.outputPage = 1; }
      render();
    };

    const inpModSearch = $('#inpModSearch');
    if (inpModSearch) {
      inpModSearch.oninput = () => {
        const pos = inpModSearch.selectionStart;
        state.modSearch = inpModSearch.value;
        render();
        const el = $('#inpModSearch');
        if (el) { el.focus(); try { el.setSelectionRange(pos, pos); } catch {} }
      };
    }
    const inpModIlvl = $('#inpModIlvl');
    if (inpModIlvl) {
      inpModIlvl.onchange = () => {
        const v = Math.max(1, Math.min(100, parseInt(inpModIlvl.value, 10) || 100));
        state.modIlvl = v;
        render();
      };
    }
    const selModSwitch = $('#selModSwitch');
    if (selModSwitch) {
      selModSwitch.onchange = () => {
        const [g, ic] = selModSwitch.value.split('|');
        if (g && ic) window.__openModClass(g, ic);
      };
    }
    const chkModObt = $('#chkModObt');
    if (chkModObt) chkModObt.onchange = () => { state.modObtainableOnly = chkModObt.checked; render(); };
    const chkModUnrel = $('#chkModUnrel');
    if (chkModUnrel) chkModUnrel.onchange = () => { state.modShowUnreleased = chkModUnrel.checked; render(); };

    // Exclusive audio playback
    const audios = [...document.querySelectorAll('audio')];
    audios.forEach(a => {
      a.onplay = () => audios.forEach(other => { if (other !== a) other.pause(); });
    });
  }

  const MOD_TAG_META = {
    fire: ['火焰', 'fire'], fire_resistance: ['火抗', 'fire'],
    cold: ['冰冷', 'cold'], cold_resistance: ['冰抗', 'cold'],
    lightning: ['闪电', 'lightning'], lightning_resistance: ['电抗', 'lightning'],
    chaos: ['混沌', 'chaos'], chaos_damage: ['混沌伤', 'chaos'], chaos_resistance: ['混抗', 'chaos'], chaos_warband: ['混沌战团', 'chaos'],
    elemental: ['元素', 'elemental'], elemental_damage: ['元素伤', 'elemental'], elemental_resistance: ['元素抗', 'elemental'], resistance: ['抗性', 'elemental'],
    life: ['生命', 'life'], flat_life_regen: ['生命回复', 'life'], life_flask: ['生命药剂', 'life'], resource: ['资源', 'life'],
    mana: ['魔力', 'mana'],
    defences: ['防御', 'defences'], armour: ['护甲', 'defences'], evasion: ['闪避', 'defences'], energy_shield: ['护盾', 'defences'], block: ['格挡', 'defences'], runic_ward: ['结界', 'defences'],
    physical: ['物理', 'physical'], physical_damage: ['物理伤', 'physical'], bleed: ['流血', 'physical'],
    damage: ['伤害', 'attack'], attack: ['攻击', 'attack'], has_attack_mod: ['攻击词缀', 'attack'],
    caster: ['施法', 'caster'], caster_damage: ['法术伤', 'caster'], caster_speed: ['施法速度', 'caster'], caster_critical: ['法术暴击', 'caster'], curse: ['诅咒', 'caster'], aura: ['光环', 'caster'],
    critical: ['暴击', 'critical'],
    speed: ['速度', 'speed'],
    attribute: ['属性', 'attribute'],
    minion: ['召唤物', 'minion'], minion_damage: ['召唤伤', 'minion'], minion_speed: ['召唤速度', 'minion'], minion_resistance: ['召唤抗性', 'minion'],
    gem: ['宝石', 'gem'], skill: ['技能', 'gem'], support: ['辅助', 'gem'],
    ailment: ['异常', 'chaos'], poison: ['中毒', 'chaos'], dot_multi: ['持续伤加成', 'chaos'],
    frenzy_charge: ['狂怒球', 'speed'], power_charge: ['暴击球', 'caster'], endurance_charge: ['耐力球', 'fire'],
    flask: ['药剂', 'defences'], charm: ['护符', 'defences'], drop: ['掉落/稀有度', 'critical'],
    influence_mod: ['势力', 'influence'], unveiled_mod: ['揭露/褻瀆', 'influence'], upgraded_corruption_mod: ['腐化升级', 'influence'],
    vaal: ['瓦尔', 'influence'], necropolis_exclusive_mod: ['墓园限定', 'influence'],
    amanamu_mod: ['阿姆那姆', 'influence'], ulaman_mod: ['乌拉曼', 'influence'], kurgal_mod: ['库加尔', 'influence'],
    blue_herring: ['杂项(蓝)', 'default'], red_herring: ['杂项(红)', 'default'],
    __untagged__: ['无标签', 'default'],
  };

  function modTagInfo(t) {
    const m = MOD_TAG_META[t];
    return m ? { label: m[0], cls: 'mtag-' + m[1] } : { label: t, cls: 'mtag-default' };
  }

  function classifyModItem(c) {
    const ic = c.item_class || '';
    if (ic.startsWith('Gloves_') || ic === 'Runic_Gauntlets') return { cat: 'armour', sub: '手套' };
    if (ic.startsWith('Helmets_') || ic === 'Runic_Crown') return { cat: 'armour', sub: '头盔' };
    if (ic.startsWith('Body_Armours_')) return { cat: 'armour', sub: '胸甲' };
    if (ic.startsWith('Boots_') || ic === 'Runic_Sabatons') return { cat: 'armour', sub: '鞋子' };
    if (ic.startsWith('Shields_') || ic === 'Bone_Spirit_Shield') return { cat: 'offhand', sub: '盾牌' };
    if (ic === 'Bucklers') return { cat: 'offhand', sub: '轻盾' };
    if (ic === 'Foci') return { cat: 'offhand', sub: '法器' };
    if (ic === 'Quivers') return { cat: 'offhand', sub: '箭袋' };
    if (c.item_group === 'accessory') return { cat: 'accessory', sub: '饰品' };
    if (c.item_group === 'jewel') return { cat: 'jewel', sub: ic.includes('Eye_Jewel') ? '深渊珠宝' : '常规珠宝' };
    if (c.item_group === 'flask_charm') return { cat: 'flask_charm', sub: ic.includes('Charm') ? '护符 / 咒符' : '药剂 / 酊剂' };
    const twoHand = new Set(['Bows', 'Crossbows', 'Staves', 'Quarterstaves', 'Warstaves', 'Two_Hand_Maces', 'Two_Hand_Swords', 'Two_Hand_Axes', 'Talismans', 'Traps', 'Fishing_Rods']);
    if (twoHand.has(ic)) return { cat: 'weapon_2h', sub: '双手武器' };
    return { cat: 'weapon_1h', sub: '单手武器' };
  }

  const ATTR_RANK = { str: 0, dex: 1, int: 2, str_dex: 3, str_int: 4, dex_int: 5, str_dex_int: 6 };
  function attrSortKey(ic) {
    const m = (ic || '').match(/_(str_dex_int|str_dex|str_int|dex_int|str|dex|int)$/);
    return m ? ATTR_RANK[m[1]] : 99;
  }

  function shortItemLabel(c) {
    const ic = c.item_class || '';
    const m = ic.match(/^(?:Gloves|Helmets|Body_Armours|Boots|Shields)_(str_dex_int|str_dex|str_int|dex_int|str|dex|int)$/);
    if (m) {
      const map = { str: '力', dex: '敏', int: '智', str_dex: '力敏', str_int: '力智', dex_int: '敏智', str_dex_int: '力敏智' };
      return map[m[1]] || c.label;
    }
    return c.label || ic;
  }

  const MOD_POOL_ORDER = [
    'normal', 'desecrated', 'essence', 'perfect_essence', 'master', 'veiled', 'delve',
    'incursion', 'bestiary', 'infamous', 'elder', 'shaper', 'crusader', 'redeemer', 'hunter', 'warlord',
    'searing', 'eater', 'synthesis', 'synthesis_corrupted', 'corrupted', 'corruption_upgrade',
    'socketable', 'bonded', 'marksman', 'decay', 'berserking', 'chronomancy', 'destruction',
    'breach_caster', 'breach_minion', 'breach_otherworldly', 'liquid', 'soul', 'enchant'
  ];

  function sortPoolKeys(keys) {
    return [...keys].sort((a, b) => {
      const ia = MOD_POOL_ORDER.indexOf(a);
      const ib = MOD_POOL_ORDER.indexOf(b);
      if (ia !== -1 || ib !== -1) return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib);
      return a.localeCompare(b);
    });
  }

  function tierNum(t) {
    const m = String(t || '').match(/(\d+)/);
    return m ? parseInt(m[1], 10) : 999;
  }

  const modLoadCache = {};
  function loadModPayload(game, itemClass) {
    const key = `${game}/${itemClass}`;
    window.__MOD_PAYLOADS = window.__MOD_PAYLOADS || {};
    if (window.__MOD_PAYLOADS[key]) {
      state.modLoading = false;
      state.modLoadError = '';
      return;
    }
    if (modLoadCache[key] === 'loading') return;
    modLoadCache[key] = 'loading';
    state.modLoading = true;
    state.modLoadError = '';
    const s = document.createElement('script');
    s.src = `poe-knowledge/mods/js/${encodeURIComponent(game)}/${encodeURIComponent(itemClass)}.js`;
    s.onload = () => {
      modLoadCache[key] = 'loaded';
      state.modLoading = false;
      state.modLoadError = window.__MOD_PAYLOADS[key] ? '' : `词条脚本已加载但未注册数据：${key}`;
      render();
    };
    s.onerror = () => {
      modLoadCache[key] = 'error';
      state.modLoading = false;
      state.modLoadError = `无法加载词条文件 poe-knowledge/mods/js/${game}/${itemClass}.js，请重新运行 build_portal.py。`;
      render();
    };
    document.head.appendChild(s);
  }

  window.__setModGame = (g) => {
    state.modGame = g;
    state.modSelected = null;
    render();
  };
  window.__openModClass = (game, itemClass) => {
    state.modGame = game;
    state.modSelected = { game, item_class: itemClass };
    state.modBaseProfile = 'generic';
    state.modMutexFam = '';
    state.modPool = 'normal';
    state.modIlvl = 100;
    state.modSearch = '';
    state.modTags = [];
    state.modTagMode = 'or';
    state.modExpanded = {};
    state.modExpandAll = false;
    state.modSrcCollapsed = {};
    loadModPayload(game, itemClass);
    render();
    $('#main').scrollTop = 0;
  };
  window.__setModBaseProfile = (bp) => {
    state.modBaseProfile = bp || 'generic';
    state.modMutexFam = '';
    state.modExpanded = {};
    render();
  };
  window.__toggleModMutex = (famEnc) => {
    const fam = decodeURIComponent(famEnc || '');
    state.modMutexFam = (state.modMutexFam === fam) ? '' : fam;
    render();
  };
  window.__clearModMutex = () => {
    state.modMutexFam = '';
    render();
  };
  window.__closeModClass = () => {
    state.modSelected = null;
    render();
    $('#main').scrollTop = 0;
  };
  window.__setModPool = (p) => {
    state.modPool = p;
    state.modTags = [];
    state.modMutexFam = '';
    state.modExpanded = {};
    state.modSrcCollapsed = {};
    render();
  };
  window.__setModIlvl = (v) => {
    state.modIlvl = v;
    render();
  };
  window.__toggleModTag = (t) => {
    const idx = state.modTags.indexOf(t);
    if (idx >= 0) state.modTags.splice(idx, 1);
    else state.modTags.push(t);
    render();
  };
  window.__setModTagMode = (m) => {
    state.modTagMode = m;
    render();
  };
  window.__clearModTags = () => {
    state.modTags = [];
    render();
  };
  window.__toggleModGroup = (gkEnc) => {
    const gk = decodeURIComponent(gkEnc);
    state.modExpanded[gk] = !state.modExpanded[gk];
    render();
  };
  window.__copyEnc = (textEnc, msgEnc) => {
    window.__copy(decodeURIComponent(textEnc), decodeURIComponent(msgEnc));
  };
  window.__toggleModExpandAll = () => {
    state.modExpandAll = !state.modExpandAll;
    state.modExpanded = {};
    render();
  };
  window.__toggleModCat = (catId) => {
    state.modCatOpen[catId] = !state.modCatOpen[catId];
    render();
  };
  window.__toggleAllModCats = (openAll) => {
    const ids = ['armour', 'offhand', 'weapon_1h', 'weapon_2h', 'accessory', 'jewel', 'flask_charm'];
    state.modCatOpen = {};
    if (openAll) ids.forEach(id => { state.modCatOpen[id] = true; });
    render();
  };
  window.__toggleModSrc = (srcKeyEnc) => {
    const sk = decodeURIComponent(srcKeyEnc);
    state.modSrcCollapsed[sk] = !state.modSrcCollapsed[sk];
    render();
  };

  function modPoolTheme(pk) {
    if (pk === 'normal') return 'src-normal';
    if (pk === 'desecrated') return 'src-desecrated';
    if (pk === 'essence' || pk === 'perfect_essence') return 'src-essence';
    if (pk === 'corrupted' || pk === 'corruption_upgrade' || pk === 'synthesis_corrupted' || pk === 'scourgeup' || pk === 'scourgedown') return 'src-corrupted';
    if (pk === 'master' || pk === 'veiled' || pk === 'delve' || pk === 'incursion' || pk === 'bestiary' || pk === 'infamous') return 'src-crafting';
    if (['elder', 'shaper', 'crusader', 'redeemer', 'hunter', 'warlord', 'searing', 'eater', 'synthesis'].includes(pk)) return 'src-influence';
    if (['socketable', 'bonded', 'marksman', 'decay', 'berserking', 'chronomancy', 'destruction', 'liquid', 'soul', 'enchant'].includes(pk)) return 'src-socket';
    return 'src-other';
  }

  function renderMods() {
    if (state.modSelected) {
      return renderModExplorer(state.modSelected.game, state.modSelected.item_class);
    }
    return renderModDirectory();
  }

  function renderModDirectory() {
    const games = (DATA.mods_index || {}).games || {};
    const activeGame = (state.game === 'poe1' || state.game === 'poe2') ? state.game : state.modGame;
    const gd = games[activeGame] || { classes: [] };
    const allClasses = (gd.classes || []).map(c => ({ ...c, game: activeGame, version: c.version || gd.version || '' }));
    const unreleasedCount = allClasses.filter(c => c.class_availability !== 'active').length;

    const filtered = allClasses.filter(c => {
      if (!state.modShowUnreleased && c.class_availability !== 'active') return false;
      const poolText = Object.entries(c.pools || {}).map(([k, v]) => `${k} ${v.label || ''}`).join(' ');
      return matchQuery(`${c.item_class} ${c.label} ${c.item_group} ${poolText}`);
    });

    const CAT_DEFS = [
      { id: 'armour', title: '防具 (Armour)', sub: '手套 · 头盔 · 胸甲 · 鞋子（按属性底材细分）', full: true, subs: ['手套', '头盔', '胸甲', '鞋子'] },
      { id: 'offhand', title: '副手 (Off-hand)', sub: '盾牌 · 轻盾 · 法器 · 箭袋', subs: ['盾牌', '轻盾', '法器', '箭袋'] },
      { id: 'weapon_1h', title: '单手武器 (One-Hand)', sub: '法杖 · 权杖 · 单手锤 · 长矛 等', subs: ['单手武器'] },
      { id: 'weapon_2h', title: '双手武器 (Two-Hand)', sub: '弓 · 十字弓 · 长杖 · 细杖 · 双手锤 等', subs: ['双手武器'] },
      { id: 'accessory', title: '饰品 (Accessories)', sub: '项链 · 戒指 · 腰带', subs: ['饰品'] },
      { id: 'jewel', title: '珠宝 (Jewels)', sub: '红/绿/蓝宝石 · 钻石 · 深渊珠宝', subs: ['常规珠宝', '深渊珠宝'] },
      { id: 'flask_charm', title: '药剂与护符 (Flasks & Charms)', sub: '生命/魔力/功能药剂 · 护符 · 酊剂', subs: ['药剂 / 酊剂', '护符 / 咒符'] },
    ];

    const grouped = {};
    for (const c of filtered) {
      const info = classifyModItem(c);
      grouped[info.cat] = grouped[info.cat] || {};
      grouped[info.cat][info.sub] = grouped[info.cat][info.sub] || [];
      grouped[info.cat][info.sub].push(c);
    }

    const hasSearch = !!state.query.trim();
    const visibleCatIds = CAT_DEFS.filter(cat => grouped[cat.id]).map(cat => cat.id);
    const anyOpen = visibleCatIds.some(id => !!state.modCatOpen[id]);

    const catCards = CAT_DEFS.map(cat => {
      const subMap = grouped[cat.id];
      if (!subMap) return '';
      const isOpen = hasSearch || !!state.modCatOpen[cat.id];
      const totalInCat = Object.values(subMap).reduce((s, arr) => s + arr.length, 0);

      let bodyHtml = '';
      if (isOpen) {
        const subRows = cat.subs.map(subName => {
          const items = subMap[subName];
          if (!items || !items.length) return '';
          items.sort((a, b) => {
            const av = (a.class_availability === 'active' ? 0 : 1) - (b.class_availability === 'active' ? 0 : 1);
            if (av !== 0) return av;
            const ak = attrSortKey(a.item_class) - attrSortKey(b.item_class);
            if (ak !== 0) return ak;
            return (a.label || a.item_class).localeCompare(b.label || b.item_class, 'zh-Hans-CN');
          });
          const chips = items.map(c => {
            const isUnrel = c.class_availability !== 'active';
            const lbl = cat.id === 'armour' || (cat.id === 'offhand' && subName === '盾牌' && c.item_class.startsWith('Shields_'))
              ? shortItemLabel(c)
              : (c.label || c.item_class);
            const cntText = isUnrel ? '未实装' : `${c.normal_obtainable || c.obtainable_mods}`;
            const baseBadge = c.has_base_profiles ? `<span class="chip-base-tag">分底子</span>` : '';
            return `<button class="mod-item-chip ${isUnrel ? 'unreleased' : ''}" onclick="window.__openModClass('${c.game}','${esc(c.item_class)}')" title="${esc(c.label)} (${esc(c.item_class)}) · 自然池 ${c.normal_obtainable} / 总可用 ${c.obtainable_mods}${c.has_base_profiles ? ' · 支持按基底筛选词池' : ''}">
              <span>${esc(lbl)}</span>
              ${baseBadge}
              <span class="chip-cnt">${cntText}</span>
            </button>`;
          }).join('');
          if (cat.subs.length === 1) {
            return `<div class="mod-item-chips">${chips}</div>`;
          }
          return `<div class="mod-subrow">
            <div class="mod-subrow-label">${esc(subName)}</div>
            <div class="mod-item-chips">${chips}</div>
          </div>`;
        }).filter(Boolean).join('');
        bodyHtml = `<div class="mod-cat-body">${subRows}</div>`;
      }

      return `<div class="mod-cat-card ${cat.full ? 'full-span' : ''} ${isOpen ? 'open' : ''}">
        <div class="mod-cat-head" onclick="window.__toggleModCat('${cat.id}')">
          <div class="mod-cat-title">
            <span class="mod-cat-chev">${isOpen ? '▾' : '▸'}</span>
            <span>${esc(cat.title)}</span>
            <span class="tag">${totalInCat} 类</span>
          </div>
          <div class="mod-cat-sub">${esc(cat.sub)}</div>
        </div>
        ${bodyHtml}
      </div>`;
    }).filter(Boolean).join('');

    const g1 = games.poe1 || {};
    const g2 = games.poe2 || {};

    return `
      <div class="page-head">
        <div>
          <h1 class="page-title">装备词条库（分类目录 · 左右前后缀与标签筛选）</h1>
          <p class="page-sub">点击下方装备大类展开子部位，进入后直观展示左前缀 / 右后缀、分来源词池、物等（iLvl）权重占比与多标签筛选。</p>
        </div>
      </div>

      <div class="mod-game-bar">
        <div class="mod-game-tabs">
          <button class="mod-game-tab poe2 ${activeGame === 'poe2' ? 'active' : ''}" onclick="window.__setModGame('poe2')">
            <span>PoE2 v${esc(g2.version || '-')}</span>
            <span style="font-size:11px;opacity:0.8;">${g2.active_class_count || 0} 部位 · ${(g2.obtainable_mods || 0).toLocaleString()} 词条</span>
          </button>
          <button class="mod-game-tab poe1 ${activeGame === 'poe1' ? 'active' : ''}" onclick="window.__setModGame('poe1')">
            <span>PoE1 v${esc(g1.version || '-')}</span>
            <span style="font-size:11px;opacity:0.8;">${g1.active_class_count || 0} 部位 · ${(g1.obtainable_mods || 0).toLocaleString()} 词条</span>
          </button>
        </div>
        <div style="display:flex;align-items:center;gap:10px;font-size:12.5px;color:var(--text-dim);flex-wrap:wrap;">
          <button class="btn btn-sm" onclick="window.__toggleAllModCats(${anyOpen ? 'false' : 'true'})">${anyOpen ? '全部收起' : '全部展开'}</button>
          ${unreleasedCount > 0 ? `<label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
            <input type="checkbox" id="chkModUnrel" ${state.modShowUnreleased ? 'checked' : ''} />
            显示当前版本未实装武器 (${unreleasedCount})
          </label>` : ''}
          <span>更新于 ${esc(gd.updated || '-')}</span>
        </div>
      </div>

      ${catCards ? `<div class="mod-cat-grid">${catCards}</div>` : '<div class="empty">当前搜索条件下无匹配的装备部位。</div>'}
    `;
  }

  function renderModExplorer(game, itemClass) {
    const games = (DATA.mods_index || {}).games || {};
    const gd = games[game] || { classes: [] };
    const meta = (gd.classes || []).find(c => c.item_class === itemClass) || { item_class: itemClass, label: itemClass, version: gd.version || '' };
    const key = `${game}/${itemClass}`;
    const payload = (window.__MOD_PAYLOADS || {})[key];

    // Quick switcher options grouped by category
    const switchGroups = {};
    for (const c of (gd.classes || [])) {
      if (c.class_availability !== 'active' && c.item_class !== itemClass) continue;
      const sub = classifyModItem(c).sub;
      switchGroups[sub] = switchGroups[sub] || [];
      switchGroups[sub].push(c);
    }
    const switchOpts = Object.entries(switchGroups).map(([sub, list]) =>
      `<optgroup label="${esc(sub)}">${list.map(c =>
        `<option value="${game}|${esc(c.item_class)}" ${c.item_class === itemClass ? 'selected' : ''}>${esc(c.label)} (${esc(c.item_class)})</option>`
      ).join('')}</optgroup>`
    ).join('');

    const wsPath = 'poe-knowledge/' + (meta.path || `mods/${game}/${itemClass}.json`);
    const headerHtml = `
      <div class="mod-exp-header">
        <div class="mod-exp-left">
          <button class="btn btn-sm" onclick="window.__closeModClass()">← 返回装备分类</button>
          <div class="mod-exp-title">
            ${gameTag(game)}
            <span>${esc(meta.label)}</span>
            <span style="font-size:12.5px;font-weight:400;color:var(--text-muted);">${esc(itemClass)}</span>
            <span class="tag tag-gold">v${esc(meta.version || gd.version || '')}</span>
          </div>
        </div>
        <div class="mod-exp-actions">
          <select class="select" id="selModSwitch" style="max-width:210px;">${switchOpts}</select>
          <button class="btn btn-sm" onclick="window.__copy('${esc(wsPath)}','已复制词条 JSON 路径')">复制 JSON</button>
          ${meta.source ? `<a class="btn btn-sm btn-primary" href="${esc(meta.source)}" target="_blank" rel="noopener">数据库原页 ↗</a>` : ''}
        </div>
      </div>
    `;

    if (state.modLoadError) {
      return headerHtml + `<div class="empty">${esc(state.modLoadError)}</div>`;
    }
    if (!payload) {
      loadModPayload(game, itemClass);
      return headerHtml + `<div class="empty">正在离线加载 ${esc(meta.label)}（${esc(itemClass)}）词条数据...</div>`;
    }

    const poolsObj = payload.pools || {};
    const poolSummary = payload.pool_summary || {};
    const availablePoolKeys = sortPoolKeys(Object.keys(poolsObj).filter(k => (poolsObj[k] || []).length > 0));
    if (availablePoolKeys.length === 0) {
      return headerHtml + `<div class="empty">该装备部位在当前版本暂无实装词条数据。</div>`;
    }
    if (state.modPool !== 'all' && !poolsObj[state.modPool]) {
      state.modPool = availablePoolKeys[0];
    }

    const baseProfiles = Array.isArray(payload.base_profiles) ? payload.base_profiles : [];
    const activeBaseProfile = baseProfiles.find(p => p.id === state.modBaseProfile) || baseProfiles[0] || null;
    if (activeBaseProfile && state.modBaseProfile !== activeBaseProfile.id) {
      state.modBaseProfile = activeBaseProfile.id;
    }
    const excludedTagSet = new Set(activeBaseProfile ? (activeBaseProfile.exclude_tags || []) : []);
    function modAllowedByBase(m) {
      if (!excludedTagSet.size) return true;
      const ex = m.exclude_tags || [];
      for (const t of ex) {
        if (excludedTagSet.has(t)) return false;
      }
      return true;
    }

    const baseProfileHtml = baseProfiles.length ? `
      <div class="mod-base-panel">
        <div class="mod-base-head">
          <div>
            <strong>基底词池切换（区分不同底子）</strong>
            <span style="margin-left:8px;color:var(--text-muted);">选择具体底子后自动屏蔽不可出词缀并重算权重占比</span>
          </div>
          ${activeBaseProfile && activeBaseProfile.exclude_tags && activeBaseProfile.exclude_tags.length
            ? `<span style="color:#7cc4f0;font-size:11.5px;">已屏蔽 ${activeBaseProfile.exclude_tags.length} 类元素/物理排除标签</span>`
            : `<span style="color:var(--text-muted);font-size:11.5px;">当前展示完整词池</span>`}
        </div>
        <div class="mod-base-bar">
          ${baseProfiles.map(bp => `
            <button class="mod-base-pill ${activeBaseProfile && activeBaseProfile.id === bp.id ? 'active' : ''}"
                    onclick="window.__setModBaseProfile('${esc(bp.id)}')"
                    title="${esc(bp.bases || '')}">
              ${esc(bp.label)}
            </button>
          `).join('')}
        </div>
        ${activeBaseProfile ? `<div class="mod-base-note"><strong>对应基底：</strong>${esc(activeBaseProfile.bases || '-')} · ${esc(activeBaseProfile.note || '')}</div>` : ''}
      </div>
    ` : '';

    const specialBases = payload.special_bases && Array.isArray(payload.special_bases.items) ? payload.special_bases : null;
    const specialBasesHtml = specialBases ? `
      <div class="mod-special-panel">
        <div class="mod-base-head" style="margin-bottom:0;">
          <div>
            <strong style="color:var(--gold);">${esc(specialBases.title || '特殊基底速查')}</strong>
          </div>
          <span style="color:var(--text-muted);font-size:11.5px;">共 ${specialBases.items.length} 类特殊基底</span>
        </div>
        <div class="mod-special-grid">
          ${specialBases.items.map(it => `
            <div class="mod-special-item">
              <span class="mod-special-slots">${esc(it.slots)}</span>
              <div>
                <div style="color:var(--text);font-weight:500;">${esc(it.bases)}</div>
                <div style="color:var(--text-muted);font-size:11px;">${esc(it.note || '')}</div>
              </div>
            </div>
          `).join('')}
        </div>
      </div>
    ` : '';

    // Build pool tabs (respecting active base profile)
    const allCount = availablePoolKeys.reduce((s, k) => s + (poolsObj[k] || []).filter(m => (!state.modObtainableOnly || m.obtainable !== false) && modAllowedByBase(m)).length, 0);
    const poolPills = [
      `<button class="mod-pool-pill ${state.modPool === 'all' ? 'active' : ''}" onclick="window.__setModPool('all')">全部词池 <span class="cnt">${allCount}</span></button>`,
      ...availablePoolKeys.map(pk => {
        const ps = poolSummary[pk] || {};
        const cnt = (poolsObj[pk] || []).filter(m => (!state.modObtainableOnly || m.obtainable !== false) && modAllowedByBase(m)).length;
        return `<button class="mod-pool-pill ${state.modPool === pk ? 'active' : ''}" onclick="window.__setModPool('${esc(pk)}')" title="${esc(ps.availability || pk)}">${esc(ps.label || pk)} <span class="cnt">${cnt}</span></button>`;
      })
    ].join('');

    // Collect mods in selected pool(s), filtered by base profile, obtainable & iLvl
    const activePools = state.modPool === 'all' ? availablePoolKeys : [state.modPool];
    const baseMods = [];
    for (const pk of activePools) {
      const pLabel = (poolSummary[pk] || {}).label || pk;
      for (const m of (poolsObj[pk] || [])) {
        if (state.modObtainableOnly && m.obtainable === false) continue;
        if (!modAllowedByBase(m)) continue;
        if ((m.ilvl || 0) > state.modIlvl) continue;
        baseMods.push({ ...m, _pool: pk, _poolLabel: pLabel });
      }
    }

    // Compute available tags from baseMods (before tag filter, so user can toggle freely)
    const tagCounts = {};
    let untaggedCount = 0;
    for (const m of baseMods) {
      const ts = m.tags || [];
      if (!ts.length) untaggedCount++;
      else {
        for (const t of ts) tagCounts[t] = (tagCounts[t] || 0) + 1;
      }
    }
    const sortedTags = Object.entries(tagCounts).sort((a, b) => b[1] - a[1]);
    if (untaggedCount > 0) sortedTags.push(['__untagged__', untaggedCount]);

    // Apply tag filter & search filter
    const q = state.modSearch.trim().toLowerCase();
    const selTags = state.modTags;
    const tagMode = state.modTagMode;

    function modMatchesFilters(m) {
      if (selTags.length > 0) {
        const mtags = (m.tags && m.tags.length) ? m.tags : ['__untagged__'];
        if (tagMode === 'or') {
          if (!selTags.some(t => mtags.includes(t))) return false;
        } else if (tagMode === 'and') {
          if (!selTags.every(t => mtags.includes(t))) return false;
        } else if (tagMode === 'not') {
          if (selTags.some(t => mtags.includes(t))) return false;
        }
      }
      if (q) {
        const hay = `${m.text || ''} ${m.name || ''} ${(m.families || []).join(' ')} ${(m.tags || []).join(' ')} ${m._poolLabel || ''}`.toLowerCase();
        if (!q.split(/\s+/).every(tok => hay.includes(tok))) return false;
      }
      return true;
    }

    // Total slot weights: both overall and per-pool (so All-Pools view shows exact per-source roll %)
    const totalWeightBySlot = { prefix: 0, suffix: 0, other: 0 };
    const poolWeightBySlot = { prefix: {}, suffix: {}, other: {} };
    for (const m of baseMods) {
      const sk = m.slot === 'prefix' ? 'prefix' : (m.slot === 'suffix' ? 'suffix' : 'other');
      const w = m.weight || 0;
      totalWeightBySlot[sk] += w;
      poolWeightBySlot[sk][m._pool] = (poolWeightBySlot[sk][m._pool] || 0) + w;
    }

    function modTextTemplate(text) {
      return String(text || '')
        .replace(/\(\s*[+-]?\d+(?:\.\d+)?\s*[—–-]\s*[+-]?\d+(?:\.\d+)?\s*\)/g, '#')
        .replace(/\d+(?:\.\d+)?/g, '#')
        .replace(/\s+/g, ' ')
        .trim();
    }

    // Group filtered mods by (slot, pool, distinct affix group_key) while tracking shared mutex families
    function buildGroups(slotKind) {
      const map = new Map();
      const familyPeers = new Map();
      for (const m of baseMods) {
        const sk = m.slot === 'prefix' ? 'prefix' : (m.slot === 'suffix' ? 'suffix' : 'other');
        if (sk !== slotKind) continue;
        if (!modMatchesFilters(m)) continue;
        const famKey = (m.families && m.families.length) ? m.families.join('+') : '';
        const affixKey = m.group_key || (famKey ? `${famKey}::${modTextTemplate(m.text || m.name)}` : modTextTemplate(m.text || m.name));
        const gk = `${sk}|${m._pool}|${affixKey}`;
        if (!map.has(gk)) {
          map.set(gk, {
            key: gk,
            pool: m._pool,
            poolLabel: m._poolLabel,
            famKey,
            families: m.families || [],
            tags: new Set(),
            tiers: [],
            weightSum: 0,
            minIlvl: 999,
            maxIlvl: 0,
          });
          if (famKey) {
            const fpk = `${sk}|${m._pool}|${famKey}`;
            if (!familyPeers.has(fpk)) familyPeers.set(fpk, new Set());
            familyPeers.get(fpk).add(gk);
          }
        }
        const g = map.get(gk);
        g.tiers.push(m);
        g.weightSum += (m.weight || 0);
        if ((m.ilvl || 0) < g.minIlvl) g.minIlvl = m.ilvl || 0;
        if ((m.ilvl || 0) > g.maxIlvl) g.maxIlvl = m.ilvl || 0;
        for (const t of (m.tags || [])) g.tags.add(t);
      }
      const arr = [...map.values()];
      for (const g of arr) {
        g.tiers.sort((a, b) => {
          const td = tierNum(a.tier) - tierNum(b.tier);
          if (td !== 0) return td;
          return (b.ilvl || 0) - (a.ilvl || 0);
        });
        g.topMod = g.tiers[0];
        g.tagList = [...g.tags];
        const fpk = g.famKey ? `${slotKind}|${g.pool}|${g.famKey}` : '';
        g.mutexCount = (fpk && familyPeers.has(fpk)) ? familyPeers.get(fpk).size : 1;
      }
      // Sort groups: higher weight first, then alphabetical
      arr.sort((a, b) => (b.weightSum - a.weightSum) || (a.topMod.text || '').localeCompare(b.topMod.text || '', 'zh-Hans-CN'));
      return arr;
    }

    const prefixGroups = buildGroups('prefix');
    const suffixGroups = buildGroups('suffix');
    const otherGroups = buildGroups('other');

    function renderGroupRow(g, slotKind, denomW) {
      const isOpen = state.modExpandAll ? !state.modExpanded[g.key] : !!state.modExpanded[g.key];
      const pct = denomW > 0 && g.weightSum > 0 ? ((g.weightSum / denomW) * 100).toFixed(2) + '%' : '—';
      const tierLabel = g.tiers.length > 1 ? `${g.tiers[0].tier}–${g.tiers[g.tiers.length - 1].tier} (${g.tiers.length}档)` : (g.tiers[0].tier || '1档');
      const tagsHtml = g.tagList.map(t => {
        const ti = modTagInfo(t);
        const isAct = selTags.includes(t);
        return `<span class="mtag mini ${ti.cls} ${isAct ? (tagMode === 'not' ? 'active-not' : 'active') : ''}" onclick="event.stopPropagation();window.__toggleModTag('${esc(t)}')" title="点击筛选标签：${esc(t)}">${esc(ti.label)}</span>`;
      }).join('');

      const tiersHtml = isOpen ? `<div class="mod-tiers-wrap">
        <table class="mod-tiers-tbl">
          <thead>
            <tr>
              <th style="width:42px;">档位</th>
              <th style="width:96px;">词缀名</th>
              <th>词条数值（点击复制）</th>
              <th style="width:48px;text-align:right;">物等</th>
              <th style="width:54px;text-align:right;">权重</th>
              <th style="width:58px;text-align:right;">概率</th>
            </tr>
          </thead>
          <tbody>
            ${g.tiers.map(t => {
              const tp = denomW > 0 && (t.weight || 0) > 0 ? (((t.weight || 0) / denomW) * 100).toFixed(2) + '%' : '—';
              const tCls = t.tier === 'T1' ? 't1' : (t.tier === 'T2' ? 't2' : '');
              return `<tr>
                <td><span class="mod-tier-badge ${tCls}">${esc(t.tier)}</span></td>
                <td class="mod-affix-name">${esc(t.name)}</td>
                <td class="mod-affix-val" onclick="window.__copyEnc('${encodeURIComponent(t.text || '')}','${encodeURIComponent('已复制词条：' + (t.text || ''))}')">${esc(t.text)}</td>
                <td class="mod-num">${t.ilvl ?? '-'}</td>
                <td class="mod-num">${(t.weight || 0).toLocaleString()}</td>
                <td class="mod-num">${tp}</td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>` : '';

      const isMutexActive = !!(state.modMutexFam && g.famKey && state.modMutexFam === g.famKey);
      const mutexCls = state.modMutexFam ? (isMutexActive ? 'mutex-highlight' : 'mutex-dim') : '';
      const mutexHtml = g.mutexCount > 1
        ? `<button type="button" class="mod-mutex-badge ${isMutexActive ? 'active' : ''}" onclick="event.stopPropagation();window.__toggleModMutex('${encodeURIComponent(g.famKey)}')" title="点击高亮同互斥家族 ${esc(g.famKey)}（同池共 ${g.mutexCount} 种互斥词条，同一件装备仅能出现其一）">互斥族·${g.mutexCount}</button>`
        : '';

      return `<div class="mod-group ${isOpen ? 'expanded' : ''} ${mutexCls}">
        <div class="mod-group-head" onclick="window.__toggleModGroup('${encodeURIComponent(g.key)}')">
          <div class="mod-chevron">${isOpen ? '▾' : '▸'}</div>
          <div class="mod-group-main">
            <div class="mod-group-text">${esc(g.topMod.text)}</div>
            <div class="mod-group-sub">
              <span class="mod-tier-cnt">${esc(tierLabel)}</span>
              ${mutexHtml}
              ${tagsHtml}
            </div>
          </div>
          <div class="mod-group-right">
            <span class="mod-pct-pill" title="占当前物等下同来源${slotKind === 'prefix' ? '前缀' : (slotKind === 'suffix' ? '后缀' : '同位')}总权重的比例">${pct}</span>
            <span class="mod-weight-meta">权重 ${g.weightSum.toLocaleString()} · iLvl ${g.minIlvl}${g.maxIlvl > g.minIlvl ? '–' + g.maxIlvl : ''}</span>
          </div>
        </div>
        ${tiersHtml}
      </div>`;
    }

    function renderGroupColumn(title, slotKind, groups) {
      const totalW = totalWeightBySlot[slotKind] || 0;
      const tierTotal = groups.reduce((s, g) => s + g.tiers.length, 0);
      const filteredW = groups.reduce((s, g) => s + g.weightSum, 0);
      const colPct = totalW > 0 ? ((filteredW / totalW) * 100).toFixed(1) + '%' : '';

      let body = '';
      if (!groups.length) {
        body = '<div class="empty" style="padding:26px 12px;">当前筛选条件下无词条。</div>';
      } else if (state.modPool === 'all') {
        // Group by source pool in canonical MOD_POOL_ORDER with colored source dividers
        const byPool = new Map();
        for (const g of groups) {
          if (!byPool.has(g.pool)) byPool.set(g.pool, []);
          byPool.get(g.pool).push(g);
        }
        const orderedPools = sortPoolKeys([...byPool.keys()]);
        body = orderedPools.map(pk => {
          const pGroups = byPool.get(pk);
          const pLabel = (poolSummary[pk] || {}).label || pk;
          const pTiers = pGroups.reduce((s, g) => s + g.tiers.length, 0);
          const pDenomW = (poolWeightBySlot[slotKind] || {})[pk] || 0;
          const srcKey = `${slotKind}|${pk}`;
          const isCollapsed = !!state.modSrcCollapsed[srcKey];
          const themeCls = modPoolTheme(pk);
          const rowsHtml = isCollapsed ? '' : pGroups.map(g => renderGroupRow(g, slotKind, pDenomW)).join('');
          return `<div class="mod-src-section">
            <div class="mod-src-head ${themeCls}" onclick="window.__toggleModSrc('${encodeURIComponent(srcKey)}')">
              <span class="mod-src-title">
                <span>${isCollapsed ? '▸' : '▾'}</span>
                <span>${esc(pLabel)}</span>
              </span>
              <span class="mod-src-stats">${pGroups.length} 组 / ${pTiers} 档${pDenomW > 0 ? ` · 权重 ${pDenomW.toLocaleString()}` : ''}</span>
            </div>
            ${rowsHtml}
          </div>`;
        }).join('');
      } else {
        body = groups.map(g => renderGroupRow(g, slotKind, totalW)).join('');
      }

      const headerStats = state.modPool === 'all'
        ? `${groups.length} 组 / ${tierTotal} 档 · 按来源分组`
        : `${groups.length} 组 / ${tierTotal} 档${totalW > 0 ? ` · 权重 ${filteredW.toLocaleString()}/${totalW.toLocaleString()} (${colPct})` : ''}`;

      return `<div class="mod-col">
        <div class="mod-col-head ${slotKind}">
          <span>${esc(title)}</span>
          <span class="mod-col-stats">${headerStats}</span>
        </div>
        ${body}
      </div>`;
    }

    const ilvlPresets = [100, 82, 81, 75, 65, 50];
    const tagPillsHtml = sortedTags.map(([t, cnt]) => {
      const ti = modTagInfo(t);
      const isAct = selTags.includes(t);
      const actCls = isAct ? (tagMode === 'not' ? 'active-not' : 'active') : '';
      return `<button class="mtag ${ti.cls} ${actCls}" onclick="window.__toggleModTag('${esc(t)}')" title="${esc(t)}">
        <span>${esc(ti.label)}</span>
        <span class="tcnt">${cnt}</span>
      </button>`;
    }).join('');

    const hasAffixCols = prefixGroups.length > 0 || suffixGroups.length > 0 || otherGroups.length === 0;

    return `
      ${headerHtml}

      <div class="mod-controls">
        <input class="mod-search-input" id="inpModSearch" type="search" value="${esc(state.modSearch)}" placeholder="筛选词条文本、词缀名、词缀族或英文标签..." />
        <div class="mod-ilvl-wrap">
          <span>物品等级 iLvl ≤</span>
          <input class="mod-ilvl-input" id="inpModIlvl" type="number" min="1" max="100" value="${state.modIlvl}" />
          <div class="mod-ilvl-presets">
            ${ilvlPresets.map(v => `<button class="mod-ilvl-btn ${state.modIlvl === v ? 'active' : ''}" onclick="window.__setModIlvl(${v})">${v}</button>`).join('')}
          </div>
        </div>
        <label style="display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--text-dim);cursor:pointer;">
          <input type="checkbox" id="chkModObt" ${state.modObtainableOnly ? 'checked' : ''} /> 仅看可用
        </label>
        <button class="btn btn-sm" onclick="window.__toggleModExpandAll()">${state.modExpandAll ? '全部折叠' : '全部展开'}</button>
      </div>

      ${baseProfileHtml}
      ${specialBasesHtml}
      ${state.modMutexFam ? `<div class="mod-mutex-banner">
        <span>正在高亮互斥家族 <strong>${esc(state.modMutexFam)}</strong>（高亮词条在同一件装备上互相排斥，仅可存在其一）</span>
        <button class="btn btn-sm" onclick="window.__clearModMutex()">取消高亮</button>
      </div>` : ''}

      <div class="mod-pool-bar">${poolPills}</div>

      <div class="mod-tag-panel">
        <div class="mod-tag-head">
          <div>
            <strong>Tag Filter 标签筛选（联动左右前后缀）</strong>
            ${selTags.length ? `<span style="margin-left:8px;color:var(--gold);">已选 ${selTags.length} 个标签</span>` : '<span style="margin-left:8px;color:var(--text-muted);">点击标签即可筛选前缀与后缀词条</span>'}
          </div>
          <div class="mod-tag-mode">
            <button class="mod-mode-btn ${tagMode === 'or' ? 'active' : ''}" onclick="window.__setModTagMode('or')">包含任一 (OR)</button>
            <button class="mod-mode-btn ${tagMode === 'and' ? 'active' : ''}" onclick="window.__setModTagMode('and')">同时满足 (AND)</button>
            <button class="mod-mode-btn mode-not ${tagMode === 'not' ? 'active' : ''}" onclick="window.__setModTagMode('not')">排除选中 (NOT)</button>
            ${selTags.length ? `<button class="btn btn-sm" style="padding:2px 8px;font-size:11.5px;margin-left:4px;" onclick="window.__clearModTags()">清空标签</button>` : ''}
          </div>
        </div>
        <div class="mod-tag-list">${tagPillsHtml || '<span style="font-size:12px;color:var(--text-muted);">当前词池无标签。</span>'}</div>
      </div>

      ${hasAffixCols ? `<div class="mod-columns">
        ${renderGroupColumn('前缀 Prefixes', 'prefix', prefixGroups)}
        ${renderGroupColumn('后缀 Suffixes', 'suffix', suffixGroups)}
      </div>` : ''}

      ${otherGroups.length ? `<div style="margin-top:${hasAffixCols ? '14px' : '0'};">
        ${renderGroupColumn('隐式 / 腐化 / 符文 / 其他词条', 'other', otherGroups)}
      </div>` : ''}
    `;
  }

  function renderArchive() {
    if (lazyState.icons !== 'ready' && state.archiveTab === 'icons') {
      ensureIconsLoaded(() => render());
    }
    const arch = DATA.archive || { versions: {}, archives: [], outdated_notes: [] };
    const vers = arch.versions || {};
    const notes = (arch.outdated_notes || []).filter(n =>
      matchGame(n.game) && matchQuery(`${n.title} ${n.affected_version} ${n.old_behavior} ${n.current_behavior} ${n.category}`)
    );
    const archivedIcons = DATA.icons.map((x, idx) => ({ ...x, _idx: idx })).filter(ic =>
      (ic.status === 'archived' || (ic.archived_versions && ic.archived_versions.length > 0))
      && matchGame(ic.game)
      && matchQuery(`${ic.zh_CN} ${ic.zh_TW} ${ic.en} ${ic.id} ${ic.aliases || ''} ${ic.category} ${ic.group} ${ic.removed_in}`)
    );
    const staleWikis = [...DATA.mechanics_wiki, ...DATA.crafting_wiki].filter(w =>
      w.stale && matchGame(w.game) && matchQuery(`${w.title} ${w.topic} ${w.id} ${w.category}`)
    );
    const archivedSamples = (arch.archived_samples || []).filter(s =>
      matchQuery(`${s.name} ${s.category} ${s.archive_reason} ${s.workspace_path}`)
    );
    const diffs = (arch.archives || []).filter(a => matchGame(a.game));

    const statusBadge = (s) => {
      if (s === 'removed') return '<span class="tag tag-poe1">已移除</span>';
      if (s === 'reworked') return '<span class="tag tag-gold">已重做</span>';
      if (s === 'cross_game') return '<span class="tag tag-poe2">跨代异义</span>';
      return '<span class="tag tag-green">待大版本归档</span>';
    };

    const verCards = ['poe1', 'poe2'].map(g => {
      const v = vers[g] || {};
      const cmd = `./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/sync_icons.py --${g}-version ${g === 'poe2' ? '1.0.0' : '3.31'}`;
      return `<div class="panel" style="margin:0;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <div>${gameTag(g)} <strong style="font-size:15px;">当前基线 v${esc(v.version || '-')}</strong></div>
          <span style="font-size:12px;color:var(--text-muted);">更新于 ${esc(v.updated || '-')}</span>
        </div>
        <div style="font-size:12.5px;color:var(--text-dim);margin-bottom:8px;">${esc(v.league || '')}${v.notes ? ' · ' + esc(v.notes) : ''}</div>
        <button class="btn btn-sm" onclick="window.__copy('${esc(cmd)}','已复制版本升级归档命令')">复制升级归档命令</button>
      </div>`;
    }).join('');

    let bodyHtml = '';
    if (state.archiveTab === 'notes') {
      bodyHtml = notes.length
        ? notes.map(n => {
            const act = n.latest_action || {};
            let jumpBtn = `<button class="btn btn-sm btn-primary" onclick="window.__openDoc('cross-diff','mechanics')">查看最新跨代对照 →</button>`;
            if (act.type === 'icons') {
              jumpBtn = `<button class="btn btn-sm btn-primary" onclick="window.__jumpLatestIcons('${esc(act.game || n.game || 'all')}','${esc(act.category || 'all')}','${esc(act.query || '')}')">${esc(act.label || '查看最新版图标')} →</button>`;
            } else if (act.type === 'doc') {
              jumpBtn = `<button class="btn btn-sm btn-primary" onclick="window.__openDoc('${esc(act.doc_id || 'cross-diff')}','${esc(act.section || 'mechanics')}')">${esc(act.label || '查看最新版文档')} →</button>`;
            }
            return `
            <div class="panel" style="margin-bottom:12px;">
              <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px;">
                ${gameTag(n.game)} ${statusBadge(n.status)}
                <span class="tag">${esc(n.category)}</span>
                <span style="font-size:12px;color:var(--text-muted);">${esc(n.affected_version)} · 核对 ${esc(n.checked || '')}</span>
              </div>
              <div style="font-size:15px;font-weight:700;margin-bottom:8px;">${esc(n.title)}</div>
              <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;font-size:13px;">
                <div style="background:rgba(210,80,80,0.08);border:1px solid rgba(210,80,80,0.28);border-radius:8px;padding:10px;">
                  <div style="font-weight:600;color:#f39c9c;margin-bottom:4px;">旧版本 / 易错认知</div>
                  <div style="color:var(--text-dim);line-height:1.6;">${esc(n.old_behavior)}</div>
                </div>
                <div style="background:rgba(70,180,120,0.08);border:1px solid rgba(70,180,120,0.28);border-radius:8px;padding:10px;">
                  <div style="font-weight:600;color:#7ee0a8;margin-bottom:4px;">现行版本事实</div>
                  <div style="color:var(--text-dim);line-height:1.6;">${esc(n.current_behavior)}</div>
                </div>
              </div>
              <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px;">
                ${jumpBtn}
                ${n.source ? `<a class="btn btn-sm" href="${esc(n.source)}" target="_blank" rel="noopener">核对数据库原文</a>` : ''}
              </div>
            </div>
          `;
          }).join('')
        : '<div class="empty">当前筛选条件下暂无已改版/失效机制条目。</div>';
    } else if (state.archiveTab === 'icons') {
      bodyHtml = archivedIcons.length
        ? `<div class="icon-grid">${archivedIcons.map(ic => `
            <div class="icon-card" style="cursor:default;">
              <div class="icon-thumb" style="cursor:pointer;" onclick="window.__openIcon(${ic._idx})"><img src="${esc(ic.path)}" loading="lazy" /></div>
              <div class="icon-name">${esc(ic.zh_CN || ic.zh_TW || ic.en || ic.id)}</div>
              <div class="icon-sub">${esc(ic.status === 'archived' ? '已下线 ' + (ic.removed_in || '') : '含 ' + ic.archived_versions.length + ' 个历史图')}</div>
              <div style="margin-top:6px;">
                ${ic.status === 'archived'
                  ? `<button class="btn btn-sm btn-primary" style="width:100%;" onclick="window.__jumpLatestIcons('${esc(ic.game)}','${esc(ic.category)}','')">查看同类最新版 →</button>`
                  : `<button class="btn btn-sm btn-primary" style="width:100%;" onclick="window.__openIcon(${ic._idx})">查看最新版图标 →</button>`}
              </div>
            </div>
          `).join('')}</div>`
        : '<div class="empty">目前尚无被移除或重绘替换的历史图标。当 PoE2 1.0 或 PoE1 新版本上线并运行 <code>sync_icons.py --poe2-version 1.0.0</code> 时，所有老图标会自动保留并展示于此。</div>';
    } else if (state.archiveTab === 'diffs') {
      bodyHtml = diffs.length
        ? diffs.map(a => {
            const c = a.counts || {};
            return `<div class="panel" style="margin-bottom:12px;">
              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;margin-bottom:8px;">
                <div style="display:flex;gap:8px;align-items:center;">
                  ${gameTag(a.game)}
                  <strong>${esc(a.from_version)} → ${esc(a.to_version)}</strong>
                  <span style="font-size:12px;color:var(--text-muted);">${esc(a.date)}</span>
                </div>
                <div style="display:flex;gap:6px;flex-wrap:wrap;">
                  <span class="tag tag-green">新增 +${c.added || 0}</span>
                  <span class="tag tag-gold">改图 ${c.icon_changed || 0}</span>
                  <span class="tag">改名 ${c.metadata_changed || 0}</span>
                  <span class="tag tag-poe1">归档移除 ${c.archived_removed || 0}</span>
                </div>
              </div>
              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;">
                <div style="font-size:12px;color:var(--text-muted);">
                  总量：${c.previous_total || 0} → ${c.current_total || 0} · 报告：<code>poe-knowledge/${esc(a.diff || '')}</code>
                </div>
                <button class="btn btn-sm btn-primary" onclick="window.__jumpLatestIcons('${esc(a.game)}','all','')">跳转到 ${esc(a.game.toUpperCase())} 最新图标库 →</button>
              </div>
            </div>`;
          }).join('')
        : '<div class="empty">暂无版本变更记录。</div>';
    } else if (state.archiveTab === 'samples') {
      bodyHtml = archivedSamples.length
        ? `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;">${archivedSamples.map(s => {
            const thumb = s.preview_img
              ? `<img src="${esc(s.preview_img)}" style="width:100%;height:150px;object-fit:contain;background:#0f1420;border-radius:8px;padding:6px;" loading="lazy" />`
              : s.preview_vid
                ? `<video src="${esc(s.preview_vid)}" controls preload="metadata" style="width:100%;height:150px;background:#0f1420;border-radius:8px;"></video>`
                : `<div style="height:150px;display:grid;place-items:center;color:var(--text-muted);background:#0f1420;border-radius:8px;">无媒体预览</div>`;
            const rep = s.replaced_by;
            const latestBtn = rep
              ? `<button class="btn btn-sm btn-primary" onclick="window.__jumpLatestSample('${esc(rep.category)}','${esc(rep.name)}')">跳转到最新版（${esc(rep.name)}）→</button>`
              : '';
            return `<div class="panel" style="margin:0;display:flex;flex-direction:column;gap:8px;">
              ${thumb}
              <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
                <span class="tag tag-poe1">旧版 / 未用</span>
                <span class="tag">${esc(s.category)}</span>
                <span style="font-size:11.5px;color:var(--text-muted);">${esc(s.mtime)} · ${s.file_count} 文件 · ${fmtBytes(s.bytes)}</span>
              </div>
              <div style="font-weight:700;font-size:14px;">${esc(s.name)}</div>
              <div style="font-size:12.5px;color:var(--text-dim);line-height:1.5;">${esc(s.archive_reason || '')}</div>
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:auto;">
                ${latestBtn}
                <button class="btn btn-sm" onclick="window.__copy('${esc(s.workspace_path)}','已复制目录路径')">复制路径</button>
                ${s.html_href ? `<a class="btn btn-sm" href="${esc(s.html_href)}" target="_blank">打开 HTML</a>` : ''}
                ${s.video_href ? `<a class="btn btn-sm" href="${esc(s.video_href)}" target="_blank">打开视频</a>` : ''}
              </div>
            </div>`;
          }).join('')}</div>`
        : '<div class="empty">当前没有归档的未用样板。</div>';
    } else if (state.archiveTab === 'wiki') {
      bodyHtml = staleWikis.length
        ? `<div class="wiki-list">${staleWikis.map(w => `
            <div class="wiki-row">
              <div style="cursor:pointer;flex:1;" onclick="window.__openWiki('${esc(w.key)}')">
                <div style="font-weight:600;">${esc(w.title)}</div>
                <div style="font-size:12px;color:var(--text-muted);">${esc(w.path)} · 同步于 ${esc(w.retrieved || '-')}</div>
              </div>
              <div style="display:flex;gap:6px;align-items:center;">
                ${gameTag(w.game)}<span class="tag tag-poe1">旧快照</span>
                ${w.source ? `<a class="btn btn-sm btn-primary" href="${esc(w.source)}" target="_blank" rel="noopener">查看在线最新版 →</a>` : ''}
              </div>
            </div>
          `).join('')}</div>`
        : '<div class="empty">未发现过期快照。请在资料页核对已同步的 Wiki 数量。</div>';
    }

    return `
      <div class="page-head">
        <div>
          <h1 class="page-title">过期知识与历史版本存档</h1>
          <p class="page-sub">集中管理已移除/已重做机制、跨代易混差异、未用旧样板、历史版本归档图标、版本变更日志与旧快照 Wiki；版本升级时老内容不删除，自动归档追溯。</p>
        </div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;margin-bottom:16px;">${verCards}</div>
      <div class="tabs">
        <button class="tab ${state.archiveTab === 'notes' ? 'active' : ''}" onclick="window.__setArchiveTab('notes')">已改版 / 失效机制 (${notes.length})</button>
        <button class="tab ${state.archiveTab === 'samples' ? 'active' : ''}" onclick="window.__setArchiveTab('samples')">未用 / 旧版样板 (${archivedSamples.length})</button>
        <button class="tab ${state.archiveTab === 'icons' ? 'active' : ''}" onclick="window.__setArchiveTab('icons')">历史归档图标 (${archivedIcons.length})</button>
        <button class="tab ${state.archiveTab === 'diffs' ? 'active' : ''}" onclick="window.__setArchiveTab('diffs')">版本变更记录 (${diffs.length})</button>
        <button class="tab ${state.archiveTab === 'wiki' ? 'active' : ''}" onclick="window.__setArchiveTab('wiki')">旧快照 Wiki (${staleWikis.length})</button>
      </div>
      ${bodyHtml}
    `;
  }

  function openMediaDrawer(idx) {
    const m = (DATA.official_media || [])[idx];
    if (!m) return;
    const mdRef = `![${m.source || m.id}](${m.workspace_path})`;
    const mEnc = encodeTrashPayload({
      path: m.workspace_path,
      name: m.source || m.filename || m.id,
      kind: 'media',
      category: `${m.game_label}${m.version ? ' · ' + m.version : ''}`,
      isDir: false,
      bytes: m.bytes || 0,
    });
    const isVideo = m.media_type === 'video';
    const drawerSrc = (m.bytes >= 1500000 && m.thumb_href) ? m.thumb_href : m.href;
    const isThumbPreview = !isVideo && drawerSrc !== m.href;
    const previewBlock = !m.exists
      ? `<div style="padding:32px;text-align:center;color:var(--text-dim);">本地素材文件缺失（${esc(m.workspace_path)}）</div>`
      : isVideo
        ? `<video controls preload="metadata" ${m.thumb_href ? `poster="${esc(m.thumb_href)}"` : ''} src="${esc(m.href)}" style="width:100%;max-height:380px;display:block;background:#000;"></video>`
        : `<img id="mediaDrawerImg" src="${esc(drawerSrc)}" decoding="async" alt="${esc(m.filename)}" style="width:100%;max-height:360px;object-fit:contain;display:block;" />`;
    const html = `
      <div style="margin-bottom:14px;background:#090b0f;border:1px solid var(--border);border-radius:10px;overflow:hidden;position:relative;">
        ${previewBlock}
        ${isThumbPreview ? `<div style="position:absolute;bottom:8px;left:8px;display:flex;gap:6px;align-items:center;"><span class="tag" style="background:rgba(10,12,16,0.85);">缩略图快览（原图 ${fmtBytes(m.bytes)}）</span><button class="btn btn-sm" onclick="const im=document.getElementById('mediaDrawerImg');if(im){im.src='${esc(m.href)}';this.remove();}">加载原图</button></div>` : ''}
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px;">
        <span class="tag ${m.game === 'poe1' ? 'tag-poe1' : 'tag-poe2'}">${esc(m.game_label)}</span>
        ${m.version ? `<span class="tag">版本 ${esc(m.version)}</span>` : ''}
        ${m.category ? `<span class="tag">${esc(m.category)}${m.subcategory ? ' / ' + esc(m.subcategory) : ''}</span>` : ''}
        ${m.width && m.height ? `<span class="tag">${m.width}×${m.height}${m.format ? ' ' + esc(m.format) : ''}</span>` : ''}
        <span class="tag">${fmtBytes(m.bytes)}</span>
        ${m.verified_clean ? `<span class="tag" style="color:var(--green);border-color:rgba(93,190,126,0.4);">已核验干净原图</span>` : ''}
      </div>
      <div class="panel" style="margin-bottom:12px;font-size:12.5px;line-height:1.7;">
        <div><strong>素材 ID：</strong><code>${esc(m.id)}</code></div>
        <div><strong>来源说明：</strong>${esc(m.source || '-')}</div>
        ${m.category ? `<div><strong>归档分类：</strong>${esc(m.category)}${m.subcategory ? ' / ' + esc(m.subcategory) : ''}</div>` : ''}
        ${m.url ? `<div><strong>官方链接：</strong><a href="${esc(m.url)}" target="_blank" rel="noreferrer" style="color:var(--gold);word-break:break-all;">${esc(m.url)}</a></div>` : ''}
        <div><strong>工作区路径：</strong><code>${esc(m.workspace_path)}</code></div>
        ${m.sha256 ? `<div><strong>SHA256：</strong><code style="font-size:11px;word-break:break-all;">${esc(m.sha256)}</code></div>` : ''}
        ${m.notes ? `<div><strong>备注：</strong>${esc(m.notes)}</div>` : ''}
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;">
        <button class="btn btn-primary" onclick="window.__copyEnc('${encodeURIComponent(m.workspace_path)}','已复制素材相对路径')">复制相对路径</button>
        <button class="btn" onclick="window.__copyEnc('${encodeURIComponent(mdRef)}','已复制 Markdown 图片引用')">复制 Markdown 引用</button>
        ${m.exists ? `<a class="btn" href="${esc(m.href)}" target="_blank" rel="noreferrer">新窗口看原图</a>` : ''}
        <button class="btn btn-danger" onclick="window.__trashEnc('${mEnc}');closeDrawer();">🗑 移入垃圾桶</button>
      </div>
    `;
    openDrawer(m.source || m.filename || m.id, m.workspace_path, html);
  }
  window.__openMedia = openMediaDrawer;

  function renderOfficialMedia() {
    const all = (DATA.official_media || [])
      .map((m, idx) => ({ ...m, _idx: idx }))
      .filter(m => !isTrashedPath(m.workspace_path));
    const versions = Array.from(new Set(all.map(m => m.version).filter(Boolean)));
    const kindFiltered = all.filter(m => {
      if (state.game !== 'all' && m.game !== state.game) return false;
      if (state.mediaKind !== 'all' && (m.media_type || 'image') !== state.mediaKind) return false;
      return true;
    });
    const categories = Array.from(new Set(kindFiltered.map(m => m.category || '未分类')));
    const filtered = kindFiltered.filter(m => {
      if (state.mediaVer !== 'all' && m.version !== state.mediaVer) return false;
      const catVal = m.category || '未分类';
      if (state.mediaCat !== 'all' && catVal !== state.mediaCat) return false;
      const tagStr = Array.isArray(m.tags) ? m.tags.join(' ') : '';
      return matchQuery(`${m.id} ${m.title || ''} ${m.category || ''} ${m.subcategory || ''} ${m.filename} ${m.source} ${m.version} ${m.notes} ${m.game_label} ${tagStr}`);
    });
    const imgCount = all.filter(m => (m.media_type || 'image') === 'image').length;
    const vidCount = all.filter(m => m.media_type === 'video').length;
    const totalBytes = filtered.reduce((s, m) => s + (m.bytes || 0), 0);
    const kindPills = vidCount > 0 ? [
      `<button class="pill ${state.mediaKind === 'all' ? 'active' : ''}" onclick="window.__setMediaKind('all')">全部素材 (${all.length})</button>`,
      `<button class="pill ${state.mediaKind === 'image' ? 'active' : ''}" onclick="window.__setMediaKind('image')">🖼 平面图片 (${imgCount})</button>`,
      `<button class="pill ${state.mediaKind === 'video' ? 'active' : ''}" onclick="window.__setMediaKind('video')">🎬 视频素材 (${vidCount})</button>`,
    ].join('') : '';
    const pills = [
      `<button class="pill ${state.mediaVer === 'all' ? 'active' : ''}" onclick="window.__setMediaVer('all')">全部来源 (${all.length})</button>`,
      ...versions.map(v => {
        const cnt = all.filter(m => m.version === v).length;
        return `<button class="pill ${state.mediaVer === v ? 'active' : ''}" onclick="window.__setMediaVer('${esc(v)}')">${esc(v)} (${cnt})</button>`;
      }),
    ].join('');
    const catPills = categories.length > 1 ? [
      `<button class="pill ${state.mediaCat === 'all' ? 'active' : ''}" onclick="window.__setMediaCat('all')">全部分类 (${kindFiltered.length})</button>`,
      ...categories.map(c => {
        const cnt = kindFiltered.filter(m => (m.category || '未分类') === c).length;
        return `<button class="pill ${state.mediaCat === c ? 'active' : ''}" onclick="window.__setMediaCat('${esc(c)}')">${esc(c)} (${cnt})</button>`;
      }),
    ].join('') : '';
    const visible = filtered.slice(0, state.mediaLimit || 36);
    const cards = visible.map(m => {
      const mEnc = encodeTrashPayload({
        path: m.workspace_path,
        name: m.source || m.filename || m.id,
        kind: 'media',
        category: `${m.game_label}${m.category ? ' · ' + m.category : (m.version ? ' · ' + m.version : '')}`,
        isDir: false,
        bytes: m.bytes || 0,
      });
      const isVid = m.media_type === 'video';
      const durText = isVid && m.duration_seconds ? fmtDur(m.duration_seconds) : '';
      const subMeta = [
        m.category ? (m.subcategory ? `${m.category} / ${m.subcategory}` : m.category) : '',
        m.width && m.height ? `${m.width}×${m.height}` : '',
        durText ? `时长 ${durText}` : '',
      ].filter(Boolean).join(' · ');
      const cardImg = m.thumb_href || (isVid ? '' : m.href);
      return `
      <div class="panel" style="padding:0;overflow:hidden;cursor:pointer;display:flex;flex-direction:column;content-visibility:auto;contain-intrinsic-size:260px 210px;" onclick="window.__openMedia(${m._idx})">
        <div style="aspect-ratio:16/9;background:#090b0f;position:relative;overflow:hidden;border-bottom:1px solid var(--border);">
          ${m.exists && cardImg
            ? `<img src="${esc(cardImg)}" loading="lazy" decoding="async" alt="${esc(m.filename)}" style="width:100%;height:100%;object-fit:cover;display:block;" />`
            : `<div style="height:100%;display:flex;align-items:center;justify-content:center;color:var(--text-dim);font-size:12px;">${m.exists ? '🎬 视频素材' : '本地文件缺失'}</div>`}
          <span class="tag ${m.game === 'poe1' ? 'tag-poe1' : 'tag-poe2'}" style="position:absolute;top:8px;left:8px;background:rgba(10,12,16,0.85);">${isVid ? '🎬 ' : ''}${esc(m.game_label)}${m.category ? ' · ' + esc(m.category) : (m.version ? ' · ' + esc(m.version) : '')}</span>
          <button class="trash-card-btn" title="移入垃圾桶" onclick="event.stopPropagation();window.__trashEnc('${mEnc}')">🗑</button>
          <span class="tag" style="position:absolute;bottom:8px;right:8px;background:rgba(10,12,16,0.85);">${durText ? durText + ' · ' : ''}${fmtBytes(m.bytes)}</span>
        </div>
        <div style="padding:10px 12px;display:flex;flex-direction:column;gap:4px;flex:1;">
          <div style="font-weight:700;font-size:13px;line-height:1.35;">${esc(m.title || m.source || m.filename)}</div>
          <div style="font-size:11.5px;color:var(--text-dim);word-break:break-all;">${esc(subMeta || m.filename)}</div>
        </div>
      </div>`;
    }).join('');
    const loadMoreHtml = filtered.length > visible.length
      ? `<div style="display:flex;justify-content:center;gap:10px;margin-top:16px;">
           <button class="btn btn-primary" onclick="window.__moreMedia(36)">加载更多（已显示 ${visible.length} / ${filtered.length}）</button>
           <button class="btn" onclick="window.__moreMedia(9999)">显示全部 (${filtered.length})</button>
         </div>`
      : '';
    return `
      <div class="page-head">
        <div>
          <h1 class="page-title">官方原图与 B-Roll 素材库</h1>
          <p class="page-sub">来自 <code>poe-knowledge/media/*/index.json</code> 的已登记官方原画、平面素材包与视频 B-Roll，支持按类型、分类与关键词筛选并一键复制复用路径（当前命中 ${filtered.length} 项，约 ${fmtBytes(totalBytes)}）。</p>
        </div>
      </div>
      ${kindPills ? `<div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px;">${kindPills}</div>` : ''}
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px;">${pills}</div>
      ${catPills ? `<div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;">${catPills}</div>` : ''}
      ${filtered.length
        ? `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;">${cards}</div>${loadMoreHtml}`
        : `<div class="panel" style="color:var(--text-dim);">当前筛选条件下没有匹配的官方素材。</div>`}
    `;
  }

  function render() {
    renderSidebar();
    const main = $('#main');
    if (state.query.trim() && state.view === 'overview') {
      main.innerHTML = renderGlobalSearchResults();
    } else if (state.view === 'overview') {
      main.innerHTML = renderOverview();
    } else if (state.view === 'icons') {
      main.innerHTML = renderIcons();
    } else if (state.view === 'mechanics') {
      main.innerHTML = renderMechanics();
    } else if (state.view === 'crafting') {
      main.innerHTML = renderCrafting();
    } else if (state.view === 'mods') {
      main.innerHTML = renderMods();
    } else if (state.view === 'archive') {
      main.innerHTML = renderArchive();
    } else if (state.view === 'media') {
      main.innerHTML = renderOfficialMedia();
    } else if (state.view === 'music') {
      main.innerHTML = renderMusic();
    } else if (state.view === 'samples') {
      main.innerHTML = renderLibraryView('sample');
    } else if (state.view === 'outputs') {
      main.innerHTML = renderLibraryView('output');
    } else if (state.view === 'workflows') {
      main.innerHTML = renderWorkflows();
    } else if (state.view === 'trash') {
      main.innerHTML = renderTrash();
    }
    bindDynamicEvents();
  }

  // Global handlers
  window.__goView = (v) => { state.view = v; state.iconPage = 1; state.samplePage = 1; state.outputPage = 1; render(); };
  window.__iconPage = (p) => { state.iconPage = p; render(); $('#main').scrollTop = 0; };
  window.__libPage = (kind, p) => {
    if (kind === 'sample') state.samplePage = p; else state.outputPage = p;
    render(); $('#main').scrollTop = 0;
  };
  window.__enterFolder = (kind, name) => {
    if (kind === 'sample') { state.sampleFolder = name; state.sampleType = 'all'; state.samplePage = 1; }
    else { state.outputFolder = name; state.outputType = 'all'; state.outputPage = 1; }
    render(); $('#main').scrollTop = 0;
  };
  window.__exitFolder = (kind) => {
    if (kind === 'sample') state.sampleFolder = null; else state.outputFolder = null;
    render(); $('#main').scrollTop = 0;
  };
  window.__setMechTab = (t) => { state.mechTab = t; render(); };
  window.__setCraftTab = (t) => { state.craftTab = t; render(); };
  window.__setArchiveTab = (t) => { state.archiveTab = t; render(); };
  window.__setMediaKind = (k) => { state.mediaKind = k; state.mediaCat = 'all'; state.mediaLimit = 36; render(); };
  window.__setMediaVer = (v) => { state.mediaVer = v; state.mediaLimit = 36; render(); };
  window.__setMediaCat = (c) => { state.mediaCat = c; state.mediaLimit = 36; render(); };
  window.__moreMedia = (step) => { state.mediaLimit = (state.mediaLimit || 36) + (step || 36); render(); };
  window.__setWfDoc = (id) => { state.wfDocId = id; render(); };
  window.__clearSearch = () => { state.query = ''; render(); };
  window.__jumpLatestSample = (cat, name) => {
    state.view = 'samples';
    state.sampleCat = cat || 'all';
    state.sampleFolder = DATA.samples.find(g => g.category === cat)?.entries.find(p => p.name === name)?.workspace_path || null;
    state.sampleType = 'all';
    state.samplePage = 1;
    render();
    $('#main').scrollTop = 0;
  };
  window.__jumpLatestIcons = (game, cat, query) => {
    state.view = 'icons';
    state.game = game || 'all';
    document.querySelectorAll('#gameFilter .pill').forEach(b => b.classList.toggle('active', b.dataset.game === state.game));
    state.iconCat = cat || 'all';
    state.iconGroup = 'all';
    state.iconPage = 1;
    state.query = query || '';
    $('#globalSearch').value = state.query;
    render();
    $('#main').scrollTop = 0;
  };
  window.__openDoc = (id, section) => {
    state.query = '';
    $('#globalSearch').value = '';
    if (section === 'workflow') { state.view = 'workflows'; state.wfDocId = id; }
    else if (section === 'mechanics') {
      state.view = 'mechanics';
      state.mechTab = id === 'mech-poe1' ? 'poe1-ref' : id === 'mech-poe2' ? 'poe2-ref' : id === 'cross-diff' ? 'cross-diff' : 'readme';
    } else if (section === 'crafting') {
      state.view = 'crafting';
      state.craftTab = id === 'craft-poe1' ? 'poe1-ref' : 'poe2-ref';
    }
    render();
  };

  let searchTimer = null;
  $('#globalSearch').addEventListener('input', (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = e.target.value;
      state.iconPage = 1;
      render();
    }, 120);
  });

  document.querySelectorAll('#gameFilter .pill').forEach(btn => {
    btn.onclick = () => {
      document.querySelectorAll('#gameFilter .pill').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      state.game = btn.dataset.game;
      state.iconPage = 1;
      render();
    };
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === '/' && document.activeElement !== $('#globalSearch')) {
      e.preventDefault();
      $('#globalSearch').focus();
    } else if (e.key === 'Escape') {
      if ($('#drawerBackdrop').classList.contains('open')) closeDrawer();
      else if (document.activeElement === $('#globalSearch')) {
        $('#globalSearch').blur();
      }
    }
  });

  $('#metaStamp').textContent = `构建于 ${DATA.generated_at}`;
  render();
})();
</script>
</body>
</html>
"""


def main() -> None:
    mech_wiki, mech_bodies = collect_wiki_section("mechanics")
    craft_wiki, craft_bodies = collect_wiki_section("crafting")
    all_wiki_bodies = {**mech_bodies, **craft_bodies}
    samples = scan_library_folder(WORKSPACE_ROOT / "templates", "sample", all_wiki_bodies)
    archived_samples = [
        {**entry, "archive_reason": "未定稿、备用或已归档，仅供查阅。", "replaced_by": None}
        for group in scan_library_folder(WORKSPACE_ROOT / "templates", "sample", archived=True)
        for entry in group["entries"]
    ]
    outputs = scan_library_folder(WORKSPACE_ROOT / "Project output", "output", all_wiki_bodies)

    all_icons = collect_icons()
    icon_stats = {
        "total": len(all_icons),
        "poe1": sum(1 for i in all_icons if i.get("game") == "poe1"),
        "poe2": sum(1 for i in all_icons if i.get("game") == "poe2"),
        "archived": sum(1 for i in all_icons if i.get("status") == "archived" or i.get("archived_versions")),
    }
    portal_data = {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "icon_stats": icon_stats,
        "mechanics_wiki": mech_wiki,
        "crafting_wiki": craft_wiki,
        "docs": collect_docs(),
        "pob_snapshots": collect_pob_snapshots(),
        "music": collect_music(),
        "official_media": collect_official_media(),
        "samples": samples,
        "outputs": outputs,
        "mods_index": collect_mods_index(),
        "archive": collect_archive_data(archived_samples),
        "commands": build_commands(),
    }

    mod_js_written = build_mod_js_bundles()
    write_atomically(PORTAL_DATA_JS, to_js_assignment("PORTAL_DATA", portal_data).encode("utf-8"))
    write_atomically(PORTAL_ICONS_JS, to_js_assignment("PORTAL_ICONS_DATA", all_icons).encode("utf-8"))
    write_atomically(PORTAL_WIKI_JS, to_js_assignment("PORTAL_WIKI_DATA", all_wiki_bodies).encode("utf-8"))
    write_atomically(PORTAL_HTML, build_html().encode("utf-8"))

    thumbs_count = sum(1 for m in portal_data["official_media"] if m.get("thumb_href"))
    print(f"Built portal successfully:")
    print(f"  HTML:  {PORTAL_HTML} ({PORTAL_HTML.stat().st_size:,} bytes)")
    print(f"  Core:  {PORTAL_DATA_JS} ({PORTAL_DATA_JS.stat().st_size:,} bytes)")
    print(f"  Icons: {PORTAL_ICONS_JS} ({PORTAL_ICONS_JS.stat().st_size:,} bytes, lazy)")
    print(f"  Wiki:  {PORTAL_WIKI_JS} ({PORTAL_WIKI_JS.stat().st_size:,} bytes, lazy)")
    print(f"  Mod JS bundles updated: {mod_js_written}")
    print(
        f"  Counts: icons={len(all_icons)}, "
        f"mech_wiki={len(mech_wiki)}, craft_wiki={len(craft_wiki)}, docs={len(portal_data['docs'])}, "
        f"music={len(portal_data['music'])}, media={len(portal_data['official_media'])} (thumbs={thumbs_count})"
    )


if __name__ == "__main__":
    main()
