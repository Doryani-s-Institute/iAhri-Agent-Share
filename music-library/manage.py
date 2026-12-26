#!/usr/bin/env python3
"""
Local BGM music library manager (two-stage ingestion: pending/ -> user approval -> tracks/).

Commands:
  scan       Scan music-library/pending/, extract audio metadata/LUFS/tags, update pending-index.json & audition.html.
  set-style  Update style metadata (category/style_zh/recommended_for/license) for a pending (or official) track.
  approve    Move user-confirmed track(s) from pending/ to tracks/, update index.json, audition.html & portal.
  reject     Delete rejected track(s) from pending/ and update pending-index.json & audition.html.
  sync       Verify index.json/tracks/ and pending-index.json/pending/ integrity and regenerate audition.html.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

AUDIO_EXTS = {".mp3", ".ogg", ".wav", ".flac", ".m4a", ".aac", ".opus"}

LIB_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = LIB_DIR.parent
TRACKS_DIR = LIB_DIR / "tracks"
PENDING_DIR = LIB_DIR / "pending"
INDEX_PATH = LIB_DIR / "index.json"
PENDING_INDEX_PATH = LIB_DIR / "pending-index.json"
AUDITION_PATH = LIB_DIR / "audition.html"
PORTAL_SCRIPT = WORKSPACE_ROOT / "poe-knowledge" / "build_portal.py"

FFMPEG_BIN_DIR = WORKSPACE_ROOT / "tools" / "video-tools" / "ffmpeg" / "bin"
FFPROBE_EXE = FFMPEG_BIN_DIR / "ffprobe.exe"
FFMPEG_EXE = FFMPEG_BIN_DIR / "ffmpeg.exe"

CATEGORY_LABELS = {
    "poe_dark": "PoE 暗黑低频氛围",
    "upbeat_guide": "轻快攻略解说",
    "existing": "原有个人曲库",
    "other": "其他风格",
    "pending": "待定风格",
}


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = Path(f.name)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp_path), str(path))
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def write_json(path: Path, data: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def slugify_id(stem: str, existing_ids: set[str]) -> str:
    cleaned = re.sub(r"\([^)]*CC-BY[^)]*\)", "", stem, flags=re.IGNORECASE).strip()
    slug = re.sub(r"[^a-z0-9_-]+", "-", cleaned.lower()).strip("-")
    if not slug:
        slug = "track-" + hashlib.sha1(stem.encode("utf-8")).hexdigest()[:8]
    candidate = slug
    n = 2
    while candidate in existing_ids:
        candidate = f"{slug}-{n}"
        n += 1
    return candidate


def find_tool(preferred: Path, fallback_name: str) -> str | None:
    if preferred.exists():
        return str(preferred)
    return shutil.which(fallback_name)


def probe_audio(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "duration_seconds": 0.0,
        "codec": "",
        "sample_rate_hz": 0,
        "channels": 0,
        "bit_rate_bps": 0,
        "tags": {},
    }
    ffprobe = find_tool(FFPROBE_EXE, "ffprobe")
    if not ffprobe:
        return info
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if proc.returncode != 0:
            return info
        payload = json.loads(proc.stdout)
        fmt = payload.get("format", {})
        streams = [s for s in payload.get("streams", []) if s.get("codec_type") == "audio"]
        st = streams[0] if streams else {}
        info["duration_seconds"] = round(float(fmt.get("duration") or st.get("duration") or 0.0), 2)
        info["codec"] = str(st.get("codec_name") or "")
        info["sample_rate_hz"] = int(st.get("sample_rate") or 0)
        info["channels"] = int(st.get("channels") or 0)
        info["bit_rate_bps"] = int(fmt.get("bit_rate") or st.get("bit_rate") or 0)
        raw_tags = {}
        for src_tags in (fmt.get("tags") or {}, st.get("tags") or {}):
            for k, v in src_tags.items():
                if v and str(v).strip():
                    raw_tags[k.lower()] = str(v).strip()
        info["tags"] = raw_tags
    except Exception:
        pass
    return info


def measure_lufs(path: Path) -> float | None:
    ffmpeg = find_tool(FFMPEG_EXE, "ffmpeg")
    if not ffmpeg:
        return None
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-nostats",
                "-t",
                "90",
                "-i",
                str(path),
                "-af",
                "ebur128=framelog=quiet",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
        if matches:
            return round(float(matches[-1]), 1)
    except Exception:
        pass
    return None


def parse_title_artist(filename: str, tags: dict[str, str]) -> tuple[str, str]:
    stem = Path(filename).stem
    title = tags.get("title") or ""
    artist = tags.get("artist") or ""
    if not title or not artist:
        clean_stem = re.sub(r"\s*\([^)]*CC-BY[^)]*\)\s*$", "", stem, flags=re.IGNORECASE).strip()
        if " - " in clean_stem:
            left, right = clean_stem.split(" - ", 1)
            artist = artist or left.strip()
            title = title or right.strip()
        else:
            title = title or clean_stem
    return title or stem, artist or "未知作者"


def normalize_for_audition(t: dict[str, Any], is_pending: bool) -> dict[str, Any]:
    rel_path = t.get("path", "")
    cat = "pending" if is_pending else (t.get("category") or "existing")
    cat_zh = (
        f"待入库 · {t.get('category_zh') or CATEGORY_LABELS.get(t.get('category') or '', '待分类')}"
        if is_pending
        else (t.get("category_zh") or CATEGORY_LABELS.get(cat, "原有个人曲库"))
    )
    title = t.get("title") or Path(t.get("filename", "")).stem
    artist = t.get("artist") or ("待审核曲目" if is_pending else "原有曲库")
    desc = t.get("style_zh") or (
        "尚未填写风格评价，请听审并补充风格定位后再确认入库" if is_pending else "原有音乐库收录曲目"
    )
    best_for = t.get("recommended_for") or ("待确认适用场景" if is_pending else "个人收藏曲库")
    lic = t.get("license") or ("待核实版权" if is_pending else "本地导入")
    return {
        "id": t.get("id", ""),
        "title": title,
        "artist": artist,
        "cat": cat,
        "cat_zh": cat_zh,
        "proposed_cat": t.get("category") or "",
        "proposed_cat_zh": t.get("category_zh") or "",
        "src": quote(rel_path, safe="/"),
        "filename": t.get("filename", ""),
        "dur": round(float(t.get("duration_seconds", 0.0)), 2),
        "lufs": t.get("sample_lufs", None),
        "desc": desc,
        "best_for": best_for,
        "license": lic,
        "pending": is_pending,
        "duplicate_of": t.get("duplicate_of") or "",
    }


def rebuild_audition_html(index_data: dict[str, Any], pending_data: dict[str, Any]) -> None:
    official_tracks = index_data.get("tracks", [])
    pending_tracks = pending_data.get("tracks", [])

    # Sort official tracks in display order: poe_dark -> upbeat_guide -> existing -> other
    cat_order = {"poe_dark": 0, "upbeat_guide": 1, "existing": 2, "other": 3}
    ordered_official = sorted(
        official_tracks,
        key=lambda x: cat_order.get(x.get("category") or "existing", 2),
    )

    items = [normalize_for_audition(t, False) for t in ordered_official]
    pending_items = [normalize_for_audition(t, True) for t in pending_tracks]
    all_items = items + pending_items

    cnt_all = len(items)
    cnt_dark = sum(1 for x in items if x["cat"] == "poe_dark")
    cnt_upbeat = sum(1 for x in items if x["cat"] == "upbeat_guide")
    cnt_existing = sum(1 for x in items if x["cat"] == "existing")
    cnt_other = sum(1 for x in items if x["cat"] == "other")
    cnt_pending = len(pending_items)

    other_tab = (
        f'  <button class="tab" data-cat="other">其他风格 ({cnt_other})</button>\n'
        if cnt_other
        else ""
    )
    subtitle = (
        f"正式曲库共 {cnt_all} 首：PoE 暗黑奇幻氛围 {cnt_dark} 首 + 轻快攻略解说 {cnt_upbeat} 首"
        f" + 原有个人曲库 {cnt_existing} 首"
        + (f" + 其他 {cnt_other} 首" if cnt_other else "")
        + f" ｜ 待入库审核：{cnt_pending} 首（music-library/pending/）"
    )

    tracks_json = (
        json.dumps(all_items, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>BGM 音乐库试听与入库审核台 | PoE2 暗黑氛围 &amp; 轻快解说</title>
<style>
:root {{
  --bg: #0c0f15; --card: #141924; --card2: #1a2130; --border: #2a3345;
  --gold: #e4bc62; --blue: #79b8ff; --green: #4ec98a; --amber: #f59e0b;
  --text: #eef2f8; --muted: #9aa6ba;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ background: var(--bg); color: var(--text); font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif; padding: 20px 24px 120px; max-width: 1280px; margin: 0 auto; }}
header {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding-bottom: 16px; border-bottom: 1px solid var(--border); margin-bottom: 16px; }}
h1 {{ font-size: 20px; color: var(--gold); }}
.sub {{ font-size: 13px; color: var(--muted); margin-top: 4px; }}
.voice-box {{
  background: linear-gradient(135deg, rgba(228,188,98,0.12), rgba(121,184,255,0.08));
  border: 1px solid rgba(228,188,98,0.45); border-radius: 10px; padding: 12px 16px;
  display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-bottom: 16px;
}}
.voice-box strong {{ color: #ffe096; font-size: 13.5px; }}
.voice-box label {{ display: inline-flex; align-items: center; gap: 6px; font-size: 13px; cursor: pointer; }}
.voice-box input[type="range"] {{ width: 140px; accent-color: var(--gold); }}
.tabs {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }}
.tab {{ background: var(--card); border: 1px solid var(--border); color: var(--muted); padding: 7px 14px; border-radius: 6px; font-size: 13px; font-weight: 700; cursor: pointer; }}
.tab.active {{ background: rgba(228,188,98,0.16); border-color: var(--gold); color: var(--gold); }}
.tab.pending-tab {{ border-color: rgba(245,158,11,0.45); color: #fbbf24; }}
.tab.pending-tab.active {{ background: rgba(245,158,11,0.18); border-color: var(--amber); color: #fcd34d; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 12px; }}
.card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; transition: border-color .15s; }}
.card.pending-card {{ border-color: rgba(245,158,11,0.45); background: linear-gradient(180deg, rgba(245,158,11,0.06), var(--card)); }}
.card.playing {{ border-color: var(--gold); box-shadow: 0 0 0 1px rgba(228,188,98,0.35), 0 8px 24px rgba(0,0,0,0.45); }}
.top {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
.tag {{ font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 4px; }}
.tag.poe_dark {{ background: rgba(228,188,98,0.15); color: var(--gold); border: 1px solid rgba(228,188,98,0.4); }}
.tag.upbeat_guide {{ background: rgba(78,201,138,0.14); color: var(--green); border: 1px solid rgba(78,201,138,0.4); }}
.tag.existing {{ background: rgba(121,184,255,0.14); color: var(--blue); border: 1px solid rgba(121,184,255,0.4); }}
.tag.other {{ background: rgba(168,85,247,0.14); color: #c084fc; border: 1px solid rgba(168,85,247,0.4); }}
.tag.pending {{ background: rgba(245,158,11,0.16); color: #fbbf24; border: 1px solid rgba(245,158,11,0.5); }}
.meta {{ font-size: 11.5px; color: var(--muted); font-family: Consolas, monospace; }}
.title {{ font-size: 15.5px; font-weight: 800; color: #fff; }}
.desc {{ font-size: 12.8px; color: #d5dce9; line-height: 1.48; }}
.best {{ font-size: 12px; color: var(--muted); }}
.id-line {{ font-size: 11.5px; color: #7f8ca3; font-family: Consolas, monospace; }}
.warn-dup {{ font-size: 11.5px; color: #fca5a5; }}
.actions {{ display: flex; align-items: center; gap: 8px; margin-top: 4px; flex-wrap: wrap; }}
.btn {{ background: var(--card2); border: 1px solid var(--border); color: #eef2f8; padding: 6px 12px; border-radius: 6px; font-size: 12.5px; font-weight: 700; cursor: pointer; }}
.btn:hover {{ border-color: var(--gold); }}
.btn.play-btn.on {{ background: rgba(228,188,98,0.22); border-color: var(--gold); color: #ffe299; }}
.empty-box {{ grid-column: 1 / -1; background: var(--card); border: 1px dashed var(--border); border-radius: 10px; padding: 28px 20px; text-align: center; color: var(--muted); line-height: 1.7; font-size: 13.5px; }}
.player-bar {{
  position: fixed; left: 0; right: 0; bottom: 0; background: rgba(16, 20, 29, 0.96);
  border-top: 1px solid var(--gold); padding: 10px 24px; display: flex; flex-wrap: wrap; align-items: center; gap: 14px;
  backdrop-filter: blur(8px); z-index: 50;
}}
#now-title {{ font-size: 14px; font-weight: 800; color: var(--gold); min-width: 240px; }}
#bgm-audio {{ flex: 1 1 320px; height: 34px; }}
.footer-sign {{ text-align: right; font-size: 12px; color: var(--muted); margin-top: 22px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>BGM 音乐库试听与入库审核台</h1>
    <div class="sub">{subtitle}</div>
  </div>
</header>

<div class="voice-box">
  <strong>🎙️ 实战口播叠听模拟器：</strong>
  <label><input type="checkbox" id="chk-voice" /> 试听 BGM 时同步循环播放本期 25 秒纯人声口播（直接听是否抢台词）</label>
  <label>BGM 铺底音量：<input type="range" id="bgm-vol" min="0.05" max="1.0" step="0.05" value="0.22" /><span id="bgm-vol-txt">22%（轻铺推荐）</span></label>
  <audio id="voice-audio" loop preload="metadata" src="voice-preview/preview-voice-poe2-knight.mp3"></audio>
</div>

<div class="tabs">
  <button class="tab active" data-cat="all">全部正式曲库 ({cnt_all})</button>
  <button class="tab" data-cat="poe_dark">PoE 暗黑奇幻氛围 ({cnt_dark})</button>
  <button class="tab" data-cat="upbeat_guide">轻快攻略讲解 ({cnt_upbeat})</button>
  <button class="tab" data-cat="existing">原有个人曲库 ({cnt_existing})</button>
{other_tab}  <button class="tab pending-tab" data-cat="pending">⏳ 待入库审核 ({cnt_pending})</button>
</div>

<div class="grid" id="grid"></div>
<div class="footer-sign">iAhri-Agent-Share</div>

<div class="player-bar">
  <div id="now-title">点击任意曲目「试听」开始播放</div>
  <audio id="bgm-audio" controls></audio>
  <button class="btn" id="btn-stop">全部停止</button>
</div>

<script>
const TRACKS = {tracks_json};
const grid = document.getElementById("grid");
const bgmAudio = document.getElementById("bgm-audio");
const voiceAudio = document.getElementById("voice-audio");
const chkVoice = document.getElementById("chk-voice");
const volSlider = document.getElementById("bgm-vol");
const volTxt = document.getElementById("bgm-vol-txt");
const nowTitle = document.getElementById("now-title");

let activeCat = "all";
let currentId = null;

function fmtDur(s) {{ const m = Math.floor(s / 60), r = Math.floor(s % 60); return `${{m}}:${{String(r).padStart(2, "0")}}`; }}
function applyVol() {{
  const v = parseFloat(volSlider.value);
  bgmAudio.volume = v;
  volTxt.textContent = Math.round(v * 100) + "%" + (v <= 0.30 ? "（轻铺推荐）" : v <= 0.60 ? "（中等）" : "（纯听曲）");
}}
volSlider.addEventListener("input", applyVol);
applyVol();

chkVoice.addEventListener("change", () => {{
  if (chkVoice.checked && !bgmAudio.paused) {{ voiceAudio.currentTime = 0; voiceAudio.play().catch(() => {{}}); }}
  else {{ voiceAudio.pause(); }}
}});
bgmAudio.addEventListener("play", () => {{ if (chkVoice.checked) voiceAudio.play().catch(() => {{}}); }});
bgmAudio.addEventListener("pause", () => {{ voiceAudio.pause(); }});
document.getElementById("btn-stop").addEventListener("click", () => {{ bgmAudio.pause(); voiceAudio.pause(); currentId = null; render(); }});

function escHtml(s) {{
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}}

function playTrack(t, {{ forcePlay = false }} = {{}}) {{
  if (currentId === t.id && !bgmAudio.paused && !forcePlay) {{ bgmAudio.pause(); render(); return; }}
  const isSame = currentId === t.id && bgmAudio.getAttribute("data-track-id") === t.id;
  currentId = t.id;
  if (!isSame) {{
    bgmAudio.src = t.src;
    bgmAudio.setAttribute("data-track-id", t.id);
  }}
  applyVol();
  bgmAudio.play().catch(() => {{}});
  nowTitle.textContent = `正在试听：[${{t.cat_zh}}] ${{t.title}}`;
  render();
}}

function render() {{
  const list = activeCat === "all"
    ? TRACKS.filter(t => !t.pending)
    : activeCat === "pending"
      ? TRACKS.filter(t => t.pending)
      : TRACKS.filter(t => !t.pending && t.cat === activeCat);
  grid.innerHTML = "";
  if (!list.length) {{
    grid.innerHTML = activeCat === "pending"
      ? `<div class="empty-box">当前待入库队列为空。<br>将候选音乐放入 <code>music-library/pending/</code> 并运行 <code>manage.py scan</code> 后，可在此处试听并查看风格定位，待你确认后再正式入库。</div>`
      : `<div class="empty-box">该分类下暂无曲目。</div>`;
    return;
  }}
  list.forEach((t, i) => {{
    const isPlaying = currentId === t.id && !bgmAudio.paused;
    const card = document.createElement("div");
    card.className = "card" + (t.pending ? " pending-card" : "") + (currentId === t.id ? " playing" : "");
    const lufsTxt = t.lufs !== null && t.lufs !== undefined ? ` · 原始 ${{Number(t.lufs).toFixed(1)}} LUFS` : "";
    const dupHtml = t.duplicate_of ? `<div class="warn-dup">⚠ 文件哈希与正式库曲目重复：${{escHtml(t.duplicate_of)}}</div>` : "";
    card.innerHTML = `
      <div class="top"><span class="tag ${{escHtml(t.cat)}}">${{escHtml(t.cat_zh)}}</span><span class="meta">${{fmtDur(t.dur)}}${{lufsTxt}}</span></div>
      <div class="title">${{i + 1}}. ${{escHtml(t.title)}}</div>
      <div class="desc">${{escHtml(t.desc)}}</div>
      <div class="best">适用场景：${{escHtml(t.best_for)}}</div>
      <div class="id-line">ID: ${{escHtml(t.id)}}</div>
      ${{dupHtml}}
      <div class="actions">
        <button class="btn play-btn ${{isPlaying ? "on" : ""}}">${{isPlaying ? "⏸ 暂停" : "▶ 试听"}}</button>
        <button class="btn skip-btn">⏭ 从中段试听</button>
      </div>`;
    card.querySelector(".play-btn").addEventListener("click", () => playTrack(t));
    card.querySelector(".skip-btn").addEventListener("click", () => {{
      const targetSec = Math.min(35, (Number(t.dur) || 0) * 0.35);
      const wasSame = currentId === t.id && bgmAudio.getAttribute("data-track-id") === t.id;
      playTrack(t, {{ forcePlay: true }});
      if (wasSame && bgmAudio.readyState >= 1) {{
        bgmAudio.currentTime = targetSec;
      }} else {{
        bgmAudio.addEventListener("loadedmetadata", () => {{ bgmAudio.currentTime = targetSec; }}, {{ once: true }});
      }}
    }});
    grid.appendChild(card);
  }});
}}

document.querySelectorAll(".tab").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    activeCat = btn.dataset.cat;
    render();
  }});
}});
render();
</script>
</body>
</html>
"""
    atomic_write_text(AUDITION_PATH, html)


def rebuild_portal() -> None:
    if not PORTAL_SCRIPT.exists():
        return
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(PORTAL_SCRIPT)],
        cwd=str(WORKSPACE_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if proc.returncode != 0:
        print(f"[WARN] build_portal.py failed: {proc.stderr.strip()}", file=sys.stderr)
    else:
        print("Portal rebuilt successfully.")


def cmd_scan(_args: argparse.Namespace) -> int:
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    index_data = read_json(INDEX_PATH, {"schema_version": 1, "tracks": []})
    pending_data = read_json(
        PENDING_INDEX_PATH,
        {"schema_version": 1, "pending_dir": "music-library/pending", "tracks": []},
    )

    official_by_sha = {t.get("sha256"): t.get("id") for t in index_data.get("tracks", []) if t.get("sha256")}
    existing_ids = {t.get("id", "") for t in index_data.get("tracks", [])}
    prev_pending_by_name = {t.get("filename"): t for t in pending_data.get("tracks", [])}

    new_pending: list[dict[str, Any]] = []
    audio_files = sorted(
        p for p in PENDING_DIR.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS
    )

    for f in audio_files:
        sha = sha256_file(f)
        prev = prev_pending_by_name.get(f.name)
        if prev and prev.get("sha256") == sha:
            entry = dict(prev)
            entry["path"] = f"pending/{f.name}"
            if sha in official_by_sha:
                entry["duplicate_of"] = official_by_sha[sha]
            else:
                entry.pop("duplicate_of", None)
            existing_ids.add(entry["id"])
            new_pending.append(entry)
            continue

        probe = probe_audio(f)
        lufs = measure_lufs(f)
        title, artist = parse_title_artist(f.name, probe["tags"])
        tid = prev["id"] if (prev and prev.get("id")) else slugify_id(f.stem, existing_ids)
        existing_ids.add(tid)

        entry = {
            "id": tid,
            "title": (prev or {}).get("title") or title,
            "artist": (prev or {}).get("artist") or artist,
            "category": (prev or {}).get("category") or "",
            "category_zh": (prev or {}).get("category_zh") or "",
            "filename": f.name,
            "path": f"pending/{f.name}",
            "source_path": (prev or {}).get("source_path") or f"music-library/pending/{f.name}",
            "license": (prev or {}).get("license") or "",
            "style_zh": (prev or {}).get("style_zh") or "",
            "recommended_for": (prev or {}).get("recommended_for") or "",
            "extension": f.suffix.lower(),
            "bytes": f.stat().st_size,
            "sha256": sha,
            "duration_seconds": probe["duration_seconds"],
            "codec": probe["codec"],
            "sample_rate_hz": probe["sample_rate_hz"],
            "channels": probe["channels"],
            "bit_rate_bps": probe["bit_rate_bps"],
            "sample_lufs": lufs,
            "added_to_pending_utc": (prev or {}).get("added_to_pending_utc") or utc_now_iso(),
            "status": "pending",
        }
        if probe["tags"]:
            entry["embedded_tags"] = probe["tags"]
        if sha in official_by_sha:
            entry["duplicate_of"] = official_by_sha[sha]
        new_pending.append(entry)

    pending_data["updated_utc"] = utc_now_iso()
    pending_data["tracks"] = new_pending
    write_json(PENDING_INDEX_PATH, pending_data)
    rebuild_audition_html(index_data, pending_data)

    print(f"Pending tracks scanned: {len(new_pending)}")
    for t in new_pending:
        style_flag = t["style_zh"] if t.get("style_zh") else "[待补风格描述]"
        dup_flag = f" [DUP of {t['duplicate_of']}]" if t.get("duplicate_of") else ""
        print(f"  - {t['id']} | {t['title']} | {t['duration_seconds']}s | LUFS={t.get('sample_lufs')} | {style_flag}{dup_flag}")
    return 0


def cmd_set_style(args: argparse.Namespace) -> int:
    index_data = read_json(INDEX_PATH, {"schema_version": 1, "tracks": []})
    pending_data = read_json(
        PENDING_INDEX_PATH,
        {"schema_version": 1, "pending_dir": "music-library/pending", "tracks": []},
    )
    target_data = index_data if args.library else pending_data
    target_path = INDEX_PATH if args.library else PENDING_INDEX_PATH

    matched = [t for t in target_data.get("tracks", []) if t.get("id") == args.id]
    if not matched:
        print(f"Track ID not found: {args.id}", file=sys.stderr)
        return 1
    t = matched[0]
    if args.category:
        t["category"] = args.category
        if not args.category_zh and args.category in CATEGORY_LABELS:
            t["category_zh"] = CATEGORY_LABELS[args.category]
    if args.category_zh:
        t["category_zh"] = args.category_zh
    if args.style:
        t["style_zh"] = args.style
    if args.recommended_for:
        t["recommended_for"] = args.recommended_for
    if args.title:
        t["title"] = args.title
    if args.artist:
        t["artist"] = args.artist
    if args.license:
        t["license"] = args.license

    target_data["updated_utc"] = utc_now_iso()
    write_json(target_path, target_data)
    rebuild_audition_html(index_data, pending_data)
    print(f"Updated style metadata for [{args.id}] in {target_path.name}.")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    TRACKS_DIR.mkdir(parents=True, exist_ok=True)
    index_data = read_json(INDEX_PATH, {"schema_version": 1, "tracks": []})
    pending_data = read_json(
        PENDING_INDEX_PATH,
        {"schema_version": 1, "pending_dir": "music-library/pending", "tracks": []},
    )

    pending_tracks = pending_data.get("tracks", [])
    if args.all:
        target_ids = {t["id"] for t in pending_tracks}
    else:
        target_ids = set(args.ids)

    if not target_ids:
        print("No track IDs specified. Provide track IDs or --all.", file=sys.stderr)
        return 1

    # Phase 1: Full preflight validation before touching any files or indexes
    to_approve: list[dict[str, Any]] = []
    remaining_pending: list[dict[str, Any]] = []
    official_ids = {t.get("id") for t in index_data.get("tracks", [])}
    seen_batch_ids: set[str] = set()
    seen_dst_names: set[str] = set()
    preflight_errors: list[str] = []
    move_plan: list[tuple[dict[str, Any], Path, Path]] = []

    for t in pending_tracks:
        tid = t.get("id")
        if tid not in target_ids:
            remaining_pending.append(t)
            continue
        to_approve.append(t)
        src = LIB_DIR / t["path"]
        if not src.exists() or not src.is_file():
            preflight_errors.append(f"Missing pending file on disk: {src}")
            continue
        dst = TRACKS_DIR / src.name
        if dst.exists():
            preflight_errors.append(f"Target file already exists in tracks/: {dst.name}")
        if dst.name in seen_dst_names:
            preflight_errors.append(f"Duplicate target filename in batch: {dst.name}")
        if tid in official_ids:
            preflight_errors.append(f"Track ID already exists in index.json: {tid}")
        if tid in seen_batch_ids:
            preflight_errors.append(f"Duplicate track ID in pending-index.json: {tid}")
        seen_dst_names.add(dst.name)
        seen_batch_ids.add(tid)
        move_plan.append((t, src, dst))

    not_found = target_ids - {t.get("id") for t in to_approve}
    if not_found:
        print(f"Warning: IDs not found in pending-index.json: {sorted(not_found)}", file=sys.stderr)

    if not to_approve:
        print("No matching pending tracks found to approve.", file=sys.stderr)
        return 1

    if preflight_errors:
        for err in preflight_errors:
            print(f"[ERROR] {err}", file=sys.stderr)
        print("Preflight validation failed; no files were moved and no indexes were modified.", file=sys.stderr)
        return 1

    # Phase 2: Move files and atomically commit indexes with full rollback on failure
    now = utc_now_iso()
    new_index_data = dict(index_data)
    new_index_data["tracks"] = list(index_data.get("tracks", []))
    new_index_data["updated_utc"] = now

    new_pending_data = dict(pending_data)
    new_pending_data["tracks"] = remaining_pending
    new_pending_data["updated_utc"] = now

    approved: list[str] = []
    for t, _src, dst in move_plan:
        entry = dict(t)
        entry["path"] = f"tracks/{dst.name}"
        entry["filename"] = dst.name
        entry["category"] = entry.get("category") or "other"
        entry["category_zh"] = entry.get("category_zh") or CATEGORY_LABELS.get(entry["category"], "其他风格")
        entry["approved_utc"] = now
        entry.pop("status", None)
        entry.pop("duplicate_of", None)
        entry.pop("embedded_tags", None)
        new_index_data["tracks"].append(entry)
        approved.append(entry["id"])

    old_index_text = INDEX_PATH.read_text(encoding="utf-8") if INDEX_PATH.exists() else None
    moved: list[tuple[Path, Path]] = []
    index_written = False
    try:
        for _t, src, dst in move_plan:
            shutil.move(str(src), str(dst))
            moved.append((src, dst))
        write_json(INDEX_PATH, new_index_data)
        index_written = True
        write_json(PENDING_INDEX_PATH, new_pending_data)
    except Exception as exc:
        print(f"[ERROR] Approve failed during commit ({exc}); rolling back...", file=sys.stderr)
        if index_written:
            try:
                if old_index_text is not None:
                    atomic_write_text(INDEX_PATH, old_index_text)
                elif INDEX_PATH.exists():
                    INDEX_PATH.unlink()
            except Exception as rb_exc:
                print(f"[ROLLBACK ERROR] Failed to restore {INDEX_PATH.name}: {rb_exc}", file=sys.stderr)
        for src, dst in reversed(moved):
            try:
                if dst.exists() and not src.exists():
                    shutil.move(str(dst), str(src))
            except Exception as rb_exc:
                print(f"[ROLLBACK ERROR] Failed to move {dst} back to {src}: {rb_exc}", file=sys.stderr)
        return 1

    rebuild_audition_html(new_index_data, new_pending_data)

    print(f"Approved {len(approved)} track(s): {', '.join(approved)}")
    if not args.no_portal:
        rebuild_portal()
    return 0


def cmd_reject(args: argparse.Namespace) -> int:
    index_data = read_json(INDEX_PATH, {"schema_version": 1, "tracks": []})
    pending_data = read_json(
        PENDING_INDEX_PATH,
        {"schema_version": 1, "pending_dir": "music-library/pending", "tracks": []},
    )
    pending_tracks = pending_data.get("tracks", [])
    target_ids = {t["id"] for t in pending_tracks} if args.all else set(args.ids)
    if not target_ids:
        print("No track IDs specified. Provide track IDs or --all.", file=sys.stderr)
        return 1

    # Phase 1: Preflight check before staging/removing any files
    to_reject: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    preflight_errors: list[str] = []
    pending_root = PENDING_DIR.resolve()

    for t in pending_tracks:
        if t.get("id") in target_ids:
            p = (LIB_DIR / t["path"]).resolve()
            if p.exists():
                if not p.is_file():
                    preflight_errors.append(f"Refusing to reject non-file path: {p}")
                else:
                    try:
                        p.relative_to(pending_root)
                    except ValueError:
                        preflight_errors.append(f"Refusing to reject file outside pending/: {p}")
            to_reject.append(t)
        else:
            remaining.append(t)

    not_found = target_ids - {t.get("id") for t in to_reject}
    if not_found:
        print(f"Warning: IDs not found in pending-index.json: {sorted(not_found)}", file=sys.stderr)

    if not to_reject:
        print("No matching pending tracks found to reject.", file=sys.stderr)
        return 1

    if preflight_errors:
        for err in preflight_errors:
            print(f"[ERROR] {err}", file=sys.stderr)
        print("Preflight validation failed; no files were removed and no indexes were modified.", file=sys.stderr)
        return 1

    # Phase 2: Stage files in temp dir, atomically commit index, then permanently delete staging dir
    new_pending_data = dict(pending_data)
    new_pending_data["updated_utc"] = utc_now_iso()
    new_pending_data["tracks"] = remaining
    rejected = [t["id"] for t in to_reject]

    staging_dir = Path(tempfile.mkdtemp(prefix=".reject-staging-", dir=str(LIB_DIR)))
    staged: list[tuple[Path, Path]] = []
    try:
        for idx, t in enumerate(to_reject):
            p = LIB_DIR / t["path"]
            if p.exists():
                staged_path = staging_dir / f"{idx:04d}_{p.name}"
                shutil.move(str(p), str(staged_path))
                staged.append((p, staged_path))
        write_json(PENDING_INDEX_PATH, new_pending_data)
    except Exception as exc:
        print(f"[ERROR] Reject failed during commit ({exc}); rolling back...", file=sys.stderr)
        for orig_path, staged_path in reversed(staged):
            try:
                if staged_path.exists() and not orig_path.exists():
                    shutil.move(str(staged_path), str(orig_path))
            except Exception as rb_exc:
                print(f"[ROLLBACK ERROR] Failed to restore {orig_path} from {staged_path}: {rb_exc}", file=sys.stderr)
        try:
            if staging_dir.exists() and not any(staging_dir.iterdir()):
                staging_dir.rmdir()
        except OSError:
            pass
        return 1

    try:
        shutil.rmtree(staging_dir)
    except Exception as clean_exc:
        print(f"[WARN] Index updated, but failed to clean staging dir {staging_dir}: {clean_exc}", file=sys.stderr)

    rebuild_audition_html(index_data, new_pending_data)
    print(f"Rejected and removed {len(rejected)} pending track(s): {', '.join(rejected)}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    index_data = read_json(INDEX_PATH, {"schema_version": 1, "tracks": []})
    pending_data = read_json(
        PENDING_INDEX_PATH,
        {"schema_version": 1, "pending_dir": "music-library/pending", "tracks": []},
    )
    prune_missing = bool(getattr(args, "prune_missing", False))

    disk_files = {
        p.resolve().relative_to(LIB_DIR.resolve()).as_posix()
        for p in TRACKS_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in AUDIO_EXTS
    }
    existing_indexed_paths = {
        (LIB_DIR / str(t.get("path", "")).replace("\\", "/")).resolve().relative_to(LIB_DIR.resolve()).as_posix()
        for t in index_data.get("tracks", [])
        if (LIB_DIR / str(t.get("path", "")).replace("\\", "/")).is_file()
    }
    unindexed_by_sha: dict[str, str] = {}
    for rel_cand in sorted(disk_files - existing_indexed_paths):
        cand_file = LIB_DIR / rel_cand
        unindexed_by_sha.setdefault(sha256_file(cand_file), rel_cand)

    errors: list[str] = []
    indexed_files = set()
    kept_tracks = []
    pruned_official = 0
    healed_renames = 0
    for t in index_data.get("tracks", []):
        rel_norm = str(t.get("path", "")).replace("\\", "/")
        p = LIB_DIR / rel_norm
        if not p.exists():
            t_sha = str(t.get("sha256", "")).upper()
            if t_sha and t_sha in unindexed_by_sha:
                new_rel = unindexed_by_sha.pop(t_sha)
                t["path"] = new_rel
                t["filename"] = Path(new_rel).name
                indexed_files.add(new_rel)
                kept_tracks.append(t)
                healed_renames += 1
                continue
            if prune_missing:
                pruned_official += 1
                continue
            errors.append(f"Missing official file: {rel_norm}")
        else:
            indexed_files.add(p.resolve().relative_to(LIB_DIR.resolve()).as_posix())
            kept_tracks.append(t)
    if healed_renames or (prune_missing and pruned_official):
        index_data["tracks"] = kept_tracks
        index_data["updated_at"] = utc_now_iso()
        write_json(INDEX_PATH, index_data)

    orphans = disk_files - indexed_files
    if orphans:
        errors.append(f"Unindexed audio files in tracks/: {sorted(orphans)}")

    pending_indexed = set()
    kept_pending = []
    pruned_pending = 0
    for t in pending_data.get("tracks", []):
        rel_norm = str(t.get("path", "")).replace("\\", "/")
        p = LIB_DIR / rel_norm
        if not p.exists():
            if prune_missing:
                pruned_pending += 1
                continue
            errors.append(f"Missing pending file: {rel_norm}")
        else:
            pending_indexed.add(p.resolve().relative_to(LIB_DIR.resolve()).as_posix())
            kept_pending.append(t)
    if prune_missing and pruned_pending:
        pending_data["tracks"] = kept_pending
        pending_data["updated_at"] = utc_now_iso()
        write_json(PENDING_INDEX_PATH, pending_data)

    pending_disk = {
        p.resolve().relative_to(LIB_DIR.resolve()).as_posix()
        for p in PENDING_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in AUDIO_EXTS
    }
    pending_orphans = pending_disk - pending_indexed
    if pending_orphans:
        errors.append(f"Unscanned audio files in pending/ (run `manage.py scan`): {sorted(pending_orphans)}")

    rebuild_audition_html(index_data, pending_data)
    if errors:
        for e in errors:
            print(f"[ERROR] {e}", file=sys.stderr)
        return 1
    prune_note = f" (pruned {pruned_official} missing official, {pruned_pending} missing pending)" if (pruned_official or pruned_pending) else ""
    print(
        f"Sync OK: {len(indexed_files)} official tracks, {len(pending_indexed)} pending tracks{prune_note}; audition.html regenerated."
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage local BGM music library (pending -> approve -> tracks).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="Scan pending/ directory and update pending-index.json + audition.html")

    p_style = sub.add_parser("set-style", help="Set style tags for a track")
    p_style.add_argument("id", help="Track ID")
    p_style.add_argument("--category", choices=list(CATEGORY_LABELS.keys()))
    p_style.add_argument("--category-zh", dest="category_zh")
    p_style.add_argument("--style")
    p_style.add_argument("--recommended-for", dest="recommended_for")
    p_style.add_argument("--title")
    p_style.add_argument("--artist")
    p_style.add_argument("--license")
    p_style.add_argument("--library", action="store_true", help="Edit official index.json instead of pending-index.json")

    p_app = sub.add_parser("approve", help="Move confirmed track(s) from pending/ into official tracks/ and index.json")
    p_app.add_argument("ids", nargs="*", help="Track IDs to approve")
    p_app.add_argument("--all", action="store_true", help="Approve all pending tracks")
    p_app.add_argument("--no-portal", action="store_true", help="Skip rebuilding 资料总览.html")

    p_rej = sub.add_parser("reject", help="Delete rejected track(s) from pending/")
    p_rej.add_argument("ids", nargs="*", help="Track IDs to reject")
    p_rej.add_argument("--all", action="store_true", help="Reject all pending tracks")

    p_sync = sub.add_parser("sync", help="Verify library integrity and regenerate audition.html")
    p_sync.add_argument("--prune-missing", action="store_true", help="Remove index entries whose audio files were deleted/trashed from disk")

    args = parser.parse_args()
    handlers = {
        "scan": cmd_scan,
        "set-style": cmd_set_style,
        "approve": cmd_approve,
        "reject": cmd_reject,
        "sync": cmd_sync,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
