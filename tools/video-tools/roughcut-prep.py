"""One-shot rough-cut preparation: ffprobe, loudness, 10 ms RMS envelope, silences, Whisper candidates, and contact sheets."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from roughcut_rms import (
    TOOLS_DIR,
    compute_rms_from_wav,
    extract_mono_wav,
    ffmpeg_exe,
    find_silences,
    fmt_tc,
    measure_loudness,
    probe_media,
    run_capture,
)


def _normalize_zh(text: str) -> str:
    return re.sub(r"[\s，。？！、；：,.?!;:\-\"'（）()【】\[\]]+", "", text or "").lower()


def _detect_stumble_candidates(segments: list[dict]) -> list[dict]:
    """Flag likely false starts, stumbles, or repeated phrases across adjacent Whisper segments."""
    candidates: list[dict] = []
    for idx, seg in enumerate(segments):
        norm = _normalize_zh(seg["text"])
        dur = seg["end"] - seg["start"]
        # 1. Very short isolated fragment followed closely by next segment
        if idx + 1 < len(segments):
            nxt = segments[idx + 1]
            nxt_norm = _normalize_zh(nxt["text"])
            gap = nxt["start"] - seg["end"]
            if gap <= 4.0 and norm and nxt_norm:
                # Shared prefix >= 2 chars (e.g. "因为它" -> "因为它本身...")
                prefix_len = 0
                for a, b in zip(norm, nxt_norm):
                    if a == b:
                        prefix_len += 1
                    else:
                        break
                if len(norm) <= 6 and prefix_len >= 2:
                    candidates.append({
                        "type": "possible_false_start",
                        "segment_id": seg["id"],
                        "next_id": nxt["id"],
                        "start": seg["start"],
                        "end": seg["end"],
                        "text": seg["text"],
                        "next_text": nxt["text"],
                        "reason": f"短起句与下句共享前缀({prefix_len}字)，疑似口误/重录",
                    })
                    continue
                # High bigram overlap between nearby segments
                if len(norm) >= 4 and len(nxt_norm) >= 4:
                    bg1 = {norm[k:k + 2] for k in range(len(norm) - 1)}
                    bg2 = {nxt_norm[k:k + 2] for k in range(len(nxt_norm) - 1)}
                    overlap = len(bg1 & bg2) / max(1, min(len(bg1), len(bg2)))
                    if overlap >= 0.5:
                        candidates.append({
                            "type": "possible_repeat",
                            "segment_id": seg["id"],
                            "next_id": nxt["id"],
                            "start": seg["start"],
                            "end": nxt["end"],
                            "text": seg["text"],
                            "next_text": nxt["text"],
                            "reason": f"相邻两句二字重叠率 {overlap:.0%}，疑似重复表达/重录",
                        })
                        continue
        # 2. Long filler / drawn-out hesitation (very low chars/sec)
        if dur >= 2.2 and len(norm) <= 3:
            candidates.append({
                "type": "slow_filler_or_yawn",
                "segment_id": seg["id"],
                "start": seg["start"],
                "end": seg["end"],
                "text": seg["text"],
                "reason": f"时长 {dur:.2f}s 仅 {len(norm)} 字，疑似拖音/语气词/停顿",
            })
    return candidates


def _resolve_windows_font_for_drawtext() -> str:
    """Return an escaped fontfile path for ffmpeg drawtext on Windows."""
    candidates = [
        Path("C:/Windows/Fonts/consola.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/msyh.ttc"),
    ]
    for path in candidates:
        if path.is_file():
            # Escape drive colon for ffmpeg filtergraph syntax
            return str(path).replace("\\", "/").replace(":", r"\:")
    return ""


def generate_contact_sheets(
    source: Path,
    out_dir: Path,
    duration: float,
    fps: float = 1.0,
    cols: int = 6,
    rows: int = 8,
    tile_w: int = 320,
    tile_h: int = 180,
) -> list[dict]:
    """Generate compact timestamped JPEG contact sheets in a single FFmpeg pass."""
    sheets_dir = out_dir / "contact-sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale sheets in the target folder so counts stay accurate
    for old in sheets_dir.glob("sheet_*.jpg"):
        old.unlink()

    fontfile = _resolve_windows_font_for_drawtext()
    font_opt = f"fontfile='{fontfile}':" if fontfile else ""
    draw = (
        f"drawtext={font_opt}"
        "text='%{pts\\:hms}':"
        "x=6:y=6:fontsize=18:fontcolor=yellow:"
        "box=1:boxcolor=black@0.65:boxborderw=4"
    )
    vf = f"fps={fps},scale={tile_w}:{tile_h}:flags=fast_bilinear,{draw},tile={cols}x{rows}"
    pattern = sheets_dir / "sheet_%02d.jpg"
    run_capture([
        ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-i", str(source),
        "-vf", vf,
        "-q:v", "4",
        str(pattern),
    ])

    files = sorted(sheets_dir.glob("sheet_*.jpg"))
    span = (cols * rows) / fps
    results = []
    for idx, fpath in enumerate(files):
        t0 = round(idx * span, 2)
        t1 = round(min(duration, (idx + 1) * span), 2) if duration else round((idx + 1) * span, 2)
        results.append({
            "index": idx + 1,
            "path": str(fpath),
            "start": t0,
            "end": t1,
        })
    return results


def run_whisper(source: Path, out_dir: Path, language: str = "zh") -> Path:
    """Invoke bundled whisper.ps1 with word_timestamps enabled."""
    whisper_ps1 = TOOLS_DIR / "whisper.ps1"
    if not whisper_ps1.is_file():
        raise FileNotFoundError(f"Missing whisper.ps1 at {whisper_ps1}")
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", str(whisper_ps1),
        str(source),
        "--language", language,
        "--word_timestamps", "True",
        "--output_format", "json",
        "--output_dir", str(out_dir),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").splitlines()[-15:])
        raise RuntimeError(f"whisper.ps1 failed ({proc.returncode}):\n{tail}")
    expected = out_dir / f"{source.stem}.json"
    if not expected.is_file():
        raise FileNotFoundError(f"Whisper finished but expected JSON not found: {expected}")
    return expected


def load_whisper_segments(whisper_path: Path) -> list[dict]:
    doc = json.loads(whisper_path.read_text(encoding="utf-8-sig"))
    raw_segs = doc.get("segments", [])
    segments = []
    prev_end = 0.0
    for row in raw_segs:
        text = (row.get("text") or "").strip()
        if not text:
            continue
        start = round(float(row["start"]), 3)
        end = round(float(row["end"]), 3)
        words = row.get("words") or []
        seg = {
            "id": f"W{int(row['id']) + 1:03d}",
            "start": start,
            "end": end,
            "duration": round(end - start, 3),
            "gap_before": round(max(0.0, start - prev_end), 3),
            "text": text,
            "words_count": len(words),
        }
        segments.append(seg)
        prev_end = end
    for i in range(len(segments) - 1):
        segments[i]["gap_after"] = round(max(0.0, segments[i + 1]["start"] - segments[i]["end"]), 3)
    if segments:
        segments[-1]["gap_after"] = 0.0
    return segments


def write_summary_md(prep: dict, summary_path: Path) -> None:
    media = prep["media"]
    v = media.get("video") or {}
    a = media.get("audio") or {}
    loud = prep["loudness"]
    silences = prep["silences"]
    cands = prep["stumble_candidates"]
    sheets = prep["contact_sheets"]
    segs = prep["whisper_segments"]

    lines = [
        f"# 粗剪预检摘要：{Path(media['path']).name}",
        "",
        "## 1. 媒体规格与源响度",
        f"- **片长**：`{media['duration']:.3f}s`（{fmt_tc(media['duration'] or 0)}）",
        f"- **视频**：`{v.get('width')}×{v.get('height')}` · `{v.get('r_fps')} fps`（avg `{v.get('avg_fps')}`）· `{v.get('codec')}` `{v.get('pix_fmt')}` · `start={v.get('start_time')}`",
        f"- **音频**：`{a.get('codec')}` · `{a.get('sample_rate')} Hz` · `{a.get('channels')} ch` · `start={a.get('start_time')}`",
        f"- **源响度（EBU R128）**：`I = {loud['input_i']} LUFS` · `LRA = {loud['input_lra']} LU` · `True Peak = {loud['input_tp']} dBFS`",
        f"- **10ms RMS 包络**：`{prep['rms_10ms_path']}`（共 `{prep['rms_frame_count']}` 帧）",
        "",
    ]

    if sheets:
        lines.append(f"## 2. 逐秒缩略拼图（共 {len(sheets)} 张，一次读图即可看完全片）")
        for s in sheets:
            lines.append(f"- `sheet_{s['index']:02d}.jpg`：`{fmt_tc(s['start'])} – {fmt_tc(s['end'])}` → `{s['path']}`")
        lines.append("")

    lines.append(f"## 3. 候选静音区间（低于 {prep['params']['silence_db']} dBFS 且 ≥ {prep['params']['min_silence']}s，共 {len(silences)} 处）")
    if silences:
        lines.append("| # | 区间 (s) | 时码 | 时长 | 谷底时点 | 谷底 dB |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for idx, s in enumerate(silences, 1):
            lines.append(
                f"| S{idx:02d} | `{s['start']:.3f}–{s['end']:.3f}` | `{fmt_tc(s['start'])}–{fmt_tc(s['end'])}` "
                f"| `{s['duration']:.2f}s` | `{s['valley_t']:.3f}s` | `{s['valley_db']} dB` |"
            )
    else:
        lines.append("- 未检测到超过阈值的长静音段。")
    lines.append("")

    lines.append(f"## 4. 自动标记疑似口误/重复/拖音（共 {len(cands)} 处）")
    if cands:
        for c in cands:
            lines.append(
                f"- **{c['segment_id']}** `{c['start']:.2f}–{c['end']:.2f}s` [{c['type']}]：{c['reason']} | 原文：`{c['text']}`"
                + (f" → 下句：`{c['next_text']}`" if c.get("next_text") else "")
            )
    else:
        lines.append("- 未自动命中明显短起句或高重叠重复段（仍需通听核实隐藏重录）。")
    lines.append("")

    if segs:
        lines.append(f"## 5. Whisper 分段清单（共 {len(segs)} 段）")
        for seg in segs:
            gap_tag = f" *(前空 {seg['gap_before']:.2f}s)*" if seg["gap_before"] >= 0.45 else ""
            lines.append(
                f"- `{seg['id']}` `{seg['start']:06.2f}–{seg['end']:06.2f}` ({fmt_tc(seg['start'])}) {seg['text']}{gap_tag}"
            )
        lines.append("")

    summary_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Source video path (.mkv / .mp4)")
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory to write prep outputs")
    parser.add_argument("--whisper", type=Path, help="Existing Whisper JSON path (skips running Whisper)")
    parser.add_argument("--run-whisper", action="store_true", help="Run bundled whisper.ps1 if --whisper is not supplied")
    parser.add_argument("--language", default="zh", help="Whisper language when --run-whisper is set")
    parser.add_argument("--silence-db", type=float, default=-38.0, help="Silence threshold in dBFS (default: -38.0)")
    parser.add_argument("--min-silence", type=float, default=0.45, help="Minimum silence duration in seconds (default: 0.45)")
    parser.add_argument("--contact-fps", type=float, default=1.0, help="Contact sheet sampling FPS (0 to disable, default: 1.0)")
    parser.add_argument("--cols", type=int, default=6, help="Contact sheet columns (default: 6)")
    parser.add_argument("--rows", type=int, default=8, help="Contact sheet rows (default: 8)")
    args = parser.parse_args()

    source = args.source.resolve()
    if not source.is_file():
        parser.exit(1, f"Source file not found: {source}\n")

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    media = probe_media(source)
    loudness = measure_loudness(source)

    wav_path = out_dir / "source_16k_mono.wav"
    extract_mono_wav(source, wav_path, sample_rate=16000)
    rms_data = compute_rms_from_wav(wav_path, hop_ms=10, win_ms=20)
    rms_path = out_dir / "rms-10ms.json"
    rms_path.write_text(json.dumps(rms_data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    silences = find_silences(rms_data, silence_db=args.silence_db, min_duration=args.min_silence)

    whisper_path = args.whisper.resolve() if args.whisper else None
    if whisper_path is None and args.run_whisper:
        whisper_path = run_whisper(source, out_dir, language=args.language)
    segments = load_whisper_segments(whisper_path) if (whisper_path and whisper_path.is_file()) else []
    stumble_candidates = _detect_stumble_candidates(segments) if segments else []

    sheets = []
    if args.contact_fps > 0 and media.get("video"):
        sheets = generate_contact_sheets(
            source,
            out_dir,
            duration=media.get("duration") or rms_data["duration"],
            fps=args.contact_fps,
            cols=args.cols,
            rows=args.rows,
        )

    prep = {
        "schema_version": 1,
        "params": {
            "silence_db": args.silence_db,
            "min_silence": args.min_silence,
            "contact_fps": args.contact_fps,
            "cols": args.cols,
            "rows": args.rows,
        },
        "media": media,
        "loudness": loudness,
        "audio_wav": str(wav_path),
        "rms_10ms_path": str(rms_path),
        "rms_frame_count": len(rms_data["db"]),
        "whisper_path": str(whisper_path) if whisper_path else None,
        "silences": silences,
        "stumble_candidates": stumble_candidates,
        "contact_sheets": sheets,
        "whisper_segments": segments,
    }
    prep_json_path = out_dir / "prep.json"
    prep_json_path.write_text(json.dumps(prep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary_md_path = out_dir / "prep-summary.md"
    write_summary_md(prep, summary_md_path)

    print(json.dumps({
        "ok": True,
        "prep_json": str(prep_json_path),
        "prep_summary_md": str(summary_md_path),
        "rms_10ms_json": str(rms_path),
        "duration": media.get("duration"),
        "loudness": loudness,
        "silences_count": len(silences),
        "stumble_candidates_count": len(stumble_candidates),
        "contact_sheets_count": len(sheets),
        "whisper_segments_count": len(segments),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
