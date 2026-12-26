"""Pre-render cut-point valley snapping / residual-syllable guard, and post-render one-shot rough-cut audit + single seam reel."""

from __future__ import annotations

import argparse
import array
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import wave

from roughcut_rms import (
    TOOLS_DIR,
    compute_rms_from_wav,
    db_at,
    extract_mono_wav,
    ffmpeg_exe,
    fmt_tc,
    load_or_compute_rms,
    measure_loudness,
    probe_media,
    run_capture,
)

STYLE_PATH = TOOLS_DIR / "subtitle-style.json"


def _local_max_db(rms_data: dict, t: float, half_window_s: float = 0.015) -> float:
    db = rms_data["db"]
    if not db:
        return -90.0
    hop_s = rms_data["hop_ms"] / 1000.0
    lo = max(0, int(math.floor((t - half_window_s) / hop_s)))
    hi = min(len(db) - 1, int(math.ceil((t + half_window_s) / hop_s)))
    return max(db[lo:hi + 1])


def _snap_single_boundary(
    rms_data: dict,
    requested_t: float,
    min_t: float,
    max_t: float,
    fps: float,
    search_ms: float,
    shift_penalty_db_per_ms: float = 0.025,
) -> tuple[float, float, int]:
    """Snap a single cut boundary to the quietest nearby frame boundary."""
    lo_t = max(min_t, requested_t - search_ms / 1000.0)
    hi_t = min(max_t, requested_t + search_ms / 1000.0)
    req_frame = round(requested_t * fps)
    lo_frame = max(0, int(math.ceil(lo_t * fps - 1e-9)))
    hi_frame = max(lo_frame, int(math.floor(hi_t * fps + 1e-9)))

    best_frame = max(lo_frame, min(hi_frame, req_frame))
    best_t = best_frame / fps
    best_db = _local_max_db(rms_data, best_t)
    best_score = best_db + shift_penalty_db_per_ms * abs(best_t - requested_t) * 1000.0

    for frame in range(lo_frame, hi_frame + 1):
        cand_t = frame / fps
        cand_db = _local_max_db(rms_data, cand_t)
        shift_ms = abs(cand_t - requested_t) * 1000.0
        score = cand_db + shift_penalty_db_per_ms * shift_ms
        if score < best_score - 1e-9:
            best_score = score
            best_frame = frame
            best_t = cand_t
            best_db = cand_db

    return round(best_t, 3), round(best_db, 1), best_frame - req_frame


def _detect_isolated_spike(
    rms_data: dict,
    boundary_t: float,
    side: str,
    valley_db: float,
    guard_ms: float,
) -> dict | None:
    """Detect an isolated short syllable spike right on the kept side of a cut boundary.

    side == 'before': inspect kept audio [boundary_t - guard_ms, boundary_t]
    side == 'after':  inspect kept audio [boundary_t, boundary_t + guard_ms]
    """
    db = rms_data["db"]
    if not db:
        return None
    hop_s = rms_data["hop_ms"] / 1000.0
    guard_s = guard_ms / 1000.0
    lookback_s = max(guard_s + 0.20, 0.35)
    spike_thresh = valley_db + 10.0

    if side == "before":
        win_lo = max(0, int(round((boundary_t - guard_s) / hop_s)))
        win_hi = min(len(db) - 1, int(round(boundary_t / hop_s)))
        if win_hi <= win_lo:
            return None
        peak_idx = max(range(win_lo, win_hi + 1), key=lambda k: db[k])
        peak_db = db[peak_idx]
        if peak_db < spike_thresh:
            return None
        # Check if there is a clear dip earlier (between boundary - lookback_s and peak_idx)
        dip_lo = max(0, int(round((boundary_t - lookback_s) / hop_s)))
        if dip_lo >= peak_idx:
            return None
        dip_idx = min(range(dip_lo, peak_idx), key=lambda k: db[k])
        dip_db = db[dip_idx]
        if dip_db <= peak_db - 8.0 and dip_db <= valley_db + 3.0:
            return {
                "side": "kept_before_cut",
                "peak_t": round(peak_idx * hop_s, 3),
                "peak_db": peak_db,
                "dip_t": round(dip_idx * hop_s, 3),
                "dip_db": dip_db,
                "hint": f"切口前 {int(round((boundary_t - peak_idx * hop_s) * 1000))}ms 存在孤立能量峰({peak_db} dB)，建议前移至谷底 {dip_idx * hop_s:.3f}s",
            }
    else:
        win_lo = max(0, int(round(boundary_t / hop_s)))
        win_hi = min(len(db) - 1, int(round((boundary_t + guard_s) / hop_s)))
        if win_hi <= win_lo:
            return None
        peak_idx = max(range(win_lo, win_hi + 1), key=lambda k: db[k])
        peak_db = db[peak_idx]
        if peak_db < spike_thresh:
            return None
        dip_hi = min(len(db) - 1, int(round((boundary_t + lookback_s) / hop_s)))
        if dip_hi <= peak_idx:
            return None
        dip_idx = min(range(peak_idx + 1, dip_hi + 1), key=lambda k: db[k])
        dip_db = db[dip_idx]
        if dip_db <= peak_db - 8.0 and dip_db <= valley_db + 3.0:
            return {
                "side": "kept_after_cut",
                "peak_t": round(peak_idx * hop_s, 3),
                "peak_db": peak_db,
                "dip_t": round(dip_idx * hop_s, 3),
                "dip_db": dip_db,
                "hint": f"切口后 {int(round((peak_idx * hop_s - boundary_t) * 1000))}ms 存在孤立能量峰({peak_db} dB)，建议后移至谷底 {dip_idx * hop_s:.3f}s",
            }
    return None


def cmd_snap_cuts(args: argparse.Namespace) -> int:
    cuts = json.loads(args.cuts.read_text(encoding="utf-8-sig"))
    if not isinstance(cuts, list):
        raise ValueError("Cut list JSON must be an array")
    rms_data = load_or_compute_rms(audio_path=args.audio, rms_json_path=args.rms)
    duration = float(rms_data["duration"])
    fps = float(args.fps)

    snapped_cuts = []
    report_rows = []
    warnings_count = 0
    prev_end = 0.0

    for idx, cut in enumerate(cuts, 1):
        req_s = float(cut["start"])
        req_e = float(cut["end"])
        reason = cut.get("reason", "")
        next_req_s = float(cuts[idx]["start"]) if idx < len(cuts) else duration

        # Snap start first, bounded by prev_end and req_e - 1 frame
        s_min = prev_end + (1.0 / fps if idx > 1 else 0.0)
        s_max = max(s_min, req_e - 1.0 / fps)
        new_s, s_db, s_df = _snap_single_boundary(rms_data, req_s, s_min, s_max, fps, args.search_ms)

        # Snap end, bounded by new_s + 1 frame and min(duration, next_req_s - 1 frame)
        e_min = new_s + 1.0 / fps
        e_max = min(duration, next_req_s - (1.0 / fps if idx < len(cuts) else 0.0))
        if e_max < e_min:
            e_max = e_min
        new_e, e_db, e_df = _snap_single_boundary(rms_data, req_e, e_min, e_max, fps, args.search_ms)
        prev_end = new_e

        flags = []
        if s_db > args.valley_db:
            flags.append(f"WARN_START_NO_VALLEY({s_db}dB)")
        if e_db > args.valley_db:
            flags.append(f"WARN_END_NO_VALLEY({e_db}dB)")

        spike_before = _detect_isolated_spike(rms_data, new_s, "before", args.valley_db, args.spike_guard_ms)
        spike_after = _detect_isolated_spike(rms_data, new_e, "after", args.valley_db, args.spike_guard_ms)
        if spike_before:
            flags.append(f"WARN_RESIDUAL_SPIKE_BEFORE({spike_before['peak_t']:.3f}s/{spike_before['peak_db']}dB->dip {spike_before['dip_t']:.3f}s)")
        if spike_after:
            flags.append(f"WARN_RESIDUAL_SPIKE_AFTER({spike_after['peak_t']:.3f}s/{spike_after['peak_db']}dB->dip {spike_after['dip_t']:.3f}s)")
        if flags:
            warnings_count += len(flags)

        snapped_cuts.append({"start": new_s, "end": new_e, "reason": reason})
        report_rows.append({
            "index": idx,
            "requested": [req_s, req_e],
            "snapped": [new_s, new_e],
            "frame_shift": [s_df, e_df],
            "boundary_db": [s_db, e_db],
            "flags": flags,
            "spike_before": spike_before,
            "spike_after": spike_after,
            "reason": reason,
        })

    if args.out:
        if args.out.resolve() == args.cuts.resolve() and not args.in_place:
            raise ValueError("Refusing to overwrite input cuts file without --in-place; pass a new --out path")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(snapped_cuts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    result = {
        "ok": warnings_count == 0 or not args.strict,
        "cuts_count": len(snapped_cuts),
        "warnings_count": warnings_count,
        "out_path": str(args.out) if args.out else None,
        "cuts": report_rows,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Snapped {len(snapped_cuts)} cuts (warnings: {warnings_count}):")
        for r in report_rows:
            flag_str = " | " + "; ".join(r["flags"]) if r["flags"] else " | OK"
            print(
                f"  #{r['index']:02d} {r['requested'][0]:7.3f}->{r['snapped'][0]:7.3f} ({r['frame_shift'][0]:+d}f, {r['boundary_db'][0]:5.1f}dB)"
                f"  ..  {r['requested'][1]:7.3f}->{r['snapped'][1]:7.3f} ({r['frame_shift'][1]:+d}f, {r['boundary_db'][1]:5.1f}dB)"
                f"{flag_str}"
            )
    return 1 if (args.strict and warnings_count > 0) else 0


def _extract_seams_from_timeline(timeline: dict) -> list[dict]:
    fps = float(timeline["fps"])
    body_clips = [c for c in timeline.get("clips", []) if c.get("role") == "body"]
    seams: list[dict] = []
    seam_idx = 0
    for clip in body_clips:
        keeps = clip.get("keep", [])
        removed = clip.get("removed", [])
        removed_by_start = {int(r["start_frame"]): r for r in removed}
        for i in range(len(keeps) - 1):
            cur = keeps[i]
            nxt = keeps[i + 1]
            out_frame = int(nxt["output_start_frame"])
            out_t = round(out_frame / fps, 3)
            rem = removed_by_start.get(int(cur["end_frame"]))
            seam_idx += 1
            seams.append({
                "index": seam_idx,
                "output_frame": out_frame,
                "output_t": out_t,
                "source_cut_start": round(int(cur["end_frame"]) / fps, 3),
                "source_cut_end": round(int(nxt["start_frame"]) / fps, 3),
                "removed_seconds": round((int(nxt["start_frame"]) - int(cur["end_frame"])) / fps, 3),
                "reason": rem.get("reason", "") if rem else "",
            })
    return seams


def _build_seam_reel(
    video_path: Path,
    seams: list[dict],
    out_path: Path,
    pad_s: float = 1.5,
) -> dict:
    """Build ONE concatenated seam-audition audio file with 880 Hz separator beeps + text index."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    index_path = out_path.with_suffix(out_path.suffix + ".txt")
    sr = 24000

    with tempfile.TemporaryDirectory(prefix="seam-reel-") as tmp:
        src_wav = Path(tmp) / "video_24k.wav"
        extract_mono_wav(video_path, src_wav, sample_rate=sr)
        with wave.open(str(src_wav), "rb") as wf:
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
        samples = array.array("h")
        samples.frombytes(raw)
        if sys.byteorder != "little":
            samples.byteswap()

        # Separator: 120ms silence + 100ms 880Hz soft beep + 120ms silence
        sil_120 = array.array("h", [0] * int(sr * 0.12))
        beep_len = int(sr * 0.10)
        beep = array.array("h", [
            int(4500 * math.sin(2.0 * math.pi * 880.0 * k / sr) * math.sin(math.pi * k / beep_len))
            for k in range(beep_len)
        ])
        sep = array.array("h")
        sep.extend(sil_120)
        sep.extend(beep)
        sep.extend(sil_120)

        reel = array.array("h")
        entries = []
        for s in seams:
            t = s["output_t"]
            lo = max(0, int(round((t - pad_s) * sr)))
            hi = min(len(samples), int(round((t + pad_s) * sr)))
            if reel:
                reel.extend(sep)
            reel_start = len(reel) / float(sr)
            reel.extend(samples[lo:hi])
            reel_end = len(reel) / float(sr)
            seam_offset_in_clip = (t * sr - lo) / float(sr)
            entries.append({
                "seam_index": s["index"],
                "reel_start": round(reel_start, 2),
                "reel_seam_t": round(reel_start + seam_offset_in_clip, 2),
                "reel_end": round(reel_end, 2),
                "video_t": t,
                "source_cut": [s["source_cut_start"], s["source_cut_end"]],
                "reason": s["reason"],
            })

        reel_wav = Path(tmp) / "seam_reel.wav"
        with wave.open(str(reel_wav), "wb") as out_wf:
            out_wf.setnchannels(1)
            out_wf.setsampwidth(2)
            out_wf.setframerate(sr)
            if sys.byteorder != "little":
                reel.byteswap()
            out_wf.writeframes(reel.tobytes())

        if out_path.suffix.lower() == ".wav":
            out_path.write_bytes(reel_wav.read_bytes())
        else:
            run_capture([
                ffmpeg_exe(),
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-i", str(reel_wav),
                "-c:a", "libmp3lame",
                "-b:a", "128k",
                str(out_path),
            ])

    txt_lines = [
        f"# 接缝汇总试听带索引（共 {len(entries)} 处接缝，每处前后 ±{pad_s:.1f}s，滴滴声分隔）",
        "",
    ]
    for e in entries:
        txt_lines.append(
            f"- Seam #{e['seam_index']:02d} | 试听带 `{fmt_tc(e['reel_start'])}–{fmt_tc(e['reel_end'])}` (切点 `{fmt_tc(e['reel_seam_t'])}`)"
            f" → 成片 `{fmt_tc(e['video_t'])}` (删源 `{e['source_cut'][0]:.3f}–{e['source_cut'][1]:.3f}s`) {e['reason']}"
        )
    index_path.write_text("\n".join(txt_lines) + "\n", encoding="utf-8")
    return {
        "reel_path": str(out_path),
        "index_path": str(index_path),
        "duration": round(len(reel) / float(sr), 2) if seams else 0.0,
        "entries": entries,
    }


def _check_captions_four_way(
    prefix: Path,
    video_duration: float,
    review_project: Path | None,
    require_bilingual: bool,
) -> tuple[dict, list[str]]:
    errors: list[str] = []
    style = json.loads(STYLE_PATH.read_text(encoding="utf-8-sig"))
    max_zh = int(style["zh"]["max_chars"])
    max_en = int(style["en"]["max_chars"])

    cap_path = Path(str(prefix) + ".captions.json")
    srt_path = Path(str(prefix) + ".srt")
    ass_path = Path(str(prefix) + ".ass")
    for p in (cap_path, srt_path, ass_path):
        if not p.is_file():
            errors.append(f"Missing caption file: {p}")
    if errors:
        return {"ok": False}, errors

    cap_doc = json.loads(cap_path.read_text(encoding="utf-8-sig"))
    captions = cap_doc.get("captions", [])
    srt_blocks = [b for b in re.split(r"\r?\n\r?\n+", srt_path.read_text(encoding="utf-8-sig").strip()) if b.strip()]
    ass_text = ass_path.read_text(encoding="utf-8-sig")
    defined_styles = set(re.findall(r"^Style:\s*([^,\r\n]+)", ass_text, flags=re.MULTILINE))
    ass_dialogues = re.findall(r"^Dialogue:\s*\d+,[^,]+,[^,]+,([^,\r\n]+),", ass_text, flags=re.MULTILINE)
    bad_styles = sorted({s.strip() for s in ass_dialogues if s.strip() not in defined_styles})

    counts = {
        "captions_json": len(captions),
        "srt": len(srt_blocks),
        "ass": len(ass_dialogues),
    }
    if review_project:
        if not review_project.is_file():
            errors.append(f"Missing review project: {review_project}")
        else:
            proj = json.loads(review_project.read_text(encoding="utf-8-sig"))
            counts["review_project"] = len(proj.get("captions", []))

    if len(set(counts.values())) != 1:
        errors.append(f"Caption count mismatch across files: {counts}")
    if bad_styles:
        errors.append(f"ASS Dialogue references undefined styles: {bad_styles} (defined: {sorted(defined_styles)})")

    prev_t1 = 0.0
    missing_en = []
    over_zh = []
    over_en = []
    timing_issues = []
    max_zh_seen = 0
    max_en_seen = 0
    for row in captions:
        cid = row.get("id", "?")
        t0, t1 = float(row["t0"]), float(row["t1"])
        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()
        max_zh_seen = max(max_zh_seen, len(zh))
        max_en_seen = max(max_en_seen, len(en))
        if not zh:
            timing_issues.append(f"{cid}:empty_zh")
        if not en:
            missing_en.append(cid)
        if len(zh) > max_zh:
            over_zh.append(f"{cid}({len(zh)})")
        if len(en) > max_en:
            over_en.append(f"{cid}({len(en)})")
        if t1 <= t0 or t0 < prev_t1 - 1e-6 or t1 > video_duration + 0.05:
            timing_issues.append(f"{cid}({t0:.2f}-{t1:.2f})")
        prev_t1 = t1

    if timing_issues:
        errors.append(f"Caption timing/order issues: {timing_issues[:6]}")
    if require_bilingual and missing_en:
        errors.append(f"Missing English in {len(missing_en)} captions: {missing_en[:6]}")
    if over_zh:
        errors.append(f"Chinese captions exceed {max_zh} chars: {over_zh[:6]}")
    if over_en:
        errors.append(f"English captions exceed {max_en} chars: {over_en[:6]}")

    return {
        "counts": counts,
        "defined_ass_styles": sorted(defined_styles),
        "bad_ass_styles": bad_styles,
        "missing_en_count": len(missing_en),
        "max_zh_chars": max_zh_seen,
        "max_en_chars": max_en_seen,
        "over_zh": over_zh,
        "over_en": over_en,
        "timing_issues": timing_issues,
    }, errors


def cmd_audit(args: argparse.Namespace) -> int:
    video = args.video.resolve()
    if not video.is_file():
        raise FileNotFoundError(f"Video not found: {video}")
    timeline = json.loads(args.timeline.read_text(encoding="utf-8-sig"))

    media = probe_media(video)
    loudness = measure_loudness(video)
    v = media.get("video") or {}
    a = media.get("audio") or {}

    errors: list[str] = []
    warnings: list[str] = []

    expected_dur = float(timeline["output_frames"]) / float(timeline["fps"])
    actual_dur = float(media.get("duration") or 0.0)
    dur_diff = abs(actual_dur - expected_dur)
    if dur_diff > 0.06:
        errors.append(f"Duration mismatch: actual {actual_dur:.3f}s vs timeline {expected_dur:.3f}s (diff {dur_diff:.3f}s)")
    if v.get("width") != 1920 or v.get("height") != 1080:
        warnings.append(f"Non-1080p resolution: {v.get('width')}x{v.get('height')}")
    if v.get("pix_fmt") and v.get("pix_fmt") != "yuv420p":
        errors.append(f"Unexpected pixel format: {v.get('pix_fmt')} (expected yuv420p)")
    if v.get("r_fps") and abs(v["r_fps"] - float(timeline["fps"])) > 0.05:
        errors.append(f"FPS mismatch: video {v['r_fps']} vs timeline {timeline['fps']}")
    if a.get("sample_rate") and a["sample_rate"] != 48000:
        errors.append(f"Audio sample rate {a['sample_rate']} Hz != 48000 Hz")
    if a.get("channels") and a["channels"] != 2:
        warnings.append(f"Audio channels {a['channels']} != 2")

    # Check RMS energy right at every rendered cut seam
    seams = _extract_seams_from_timeline(timeline)
    rms_data = load_or_compute_rms(audio_path=video)
    seam_checks = []
    for s in seams:
        t = s["output_t"]
        at_db = _local_max_db(rms_data, t, half_window_s=0.025)
        pre_db = db_at(rms_data, max(0.0, t - 0.06))
        post_db = db_at(rms_data, min(actual_dur, t + 0.06))
        status = "OK"
        if at_db > args.seam_warn_db:
            status = "WARN_HIGH_ENERGY_SEAM"
            warnings.append(f"Seam #{s['index']:02d} @ {t:.2f}s has high energy ({at_db} dB)")
        seam_checks.append({
            **s,
            "seam_max_db": at_db,
            "pre_60ms_db": pre_db,
            "post_60ms_db": post_db,
            "status": status,
        })

    captions_report = None
    if args.captions_prefix:
        captions_report, cap_errors = _check_captions_four_way(
            args.captions_prefix,
            video_duration=actual_dur,
            review_project=args.review_project,
            require_bilingual=args.require_bilingual,
        )
        errors.extend(cap_errors)

    seam_reel = None
    if args.seam_reel and seams:
        seam_reel = _build_seam_reel(video, seams, args.seam_reel.resolve(), pad_s=args.seam_pad)

    report = {
        "ok": len(errors) == 0,
        "video": str(video),
        "expected_duration": round(expected_dur, 4),
        "actual_duration": round(actual_dur, 4),
        "media": media,
        "loudness": loudness,
        "seams_count": len(seams),
        "seams": seam_checks,
        "seam_reel": seam_reel,
        "captions": captions_report,
        "warnings": warnings,
        "errors": errors,
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_snap = sub.add_parser("snap-cuts", help="Snap cuts.json boundaries to 10 ms RMS silence valleys and warn on residual-syllable spikes")
    p_snap.add_argument("--cuts", type=Path, required=True, help="Input cuts.json path")
    p_snap.add_argument("--rms", type=Path, help="Precomputed rms-10ms.json from roughcut-prep.py")
    p_snap.add_argument("--audio", type=Path, help="Source audio/video path if --rms is not provided")
    p_snap.add_argument("--out", type=Path, help="Output snapped cuts JSON path")
    p_snap.add_argument("--in-place", action="store_true", help="Allow overwriting --cuts when --out equals --cuts")
    p_snap.add_argument("--fps", type=float, default=30.0, help="Timeline FPS (default: 30)")
    p_snap.add_argument("--search-ms", type=float, default=180.0, help="Max snap radius in milliseconds (default: 180)")
    p_snap.add_argument("--valley-db", type=float, default=-36.0, help="Target silence valley ceiling in dBFS (default: -36.0)")
    p_snap.add_argument("--spike-guard-ms", type=float, default=150.0, help="Residual-syllable spike lookahead/lookback in ms (default: 150)")
    p_snap.add_argument("--strict", action="store_true", help="Exit with code 1 if any boundary warning is raised")
    p_snap.add_argument("--json", action="store_true", help="Print JSON output")

    p_aud = sub.add_parser("audit", help="One-shot rough-cut audit: specs, loudness, 4-way captions, seam RMS, and single combined seam audition reel")
    p_aud.add_argument("--video", type=Path, required=True, help="Rendered rough-cut MP4 path")
    p_aud.add_argument("--timeline", type=Path, required=True, help="Corresponding *.timeline.json path")
    p_aud.add_argument("--captions-prefix", type=Path, help="Caption output prefix (checks .captions.json, .srt, .ass)")
    p_aud.add_argument("--review-project", type=Path, help="Optional review/V*/project.json for 4-way count check")
    p_aud.add_argument("--require-bilingual", action="store_true", help="Fail if any caption lacks English translation")
    p_aud.add_argument("--seam-reel", type=Path, help="Optional output path (.mp3 or .wav) for single combined seam audition reel")
    p_aud.add_argument("--seam-pad", type=float, default=1.5, help="Seconds before/after each seam in audition reel (default: 1.5)")
    p_aud.add_argument("--seam-warn-db", type=float, default=-30.0, help="Flag rendered seams louder than this dBFS (default: -30.0)")
    p_aud.add_argument("--report", type=Path, help="Optional JSON report path")

    args = parser.parse_args()
    try:
        if args.command == "snap-cuts":
            rc = cmd_snap_cuts(args)
        else:
            rc = cmd_audit(args)
        sys.exit(rc)
    except (ValueError, FileNotFoundError, KeyError, RuntimeError, OSError) as err:
        parser.exit(1, f"roughcut-check: {err}\n")


if __name__ == "__main__":
    main()
