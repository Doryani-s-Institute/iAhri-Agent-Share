"""Pre-burn hard gate validator for subtitles (.ass/.srt/.json), overlays, and loudness.

Fails with exit code 1 on any blocking defect before final FFmpeg burn-in:
  1. ASS Dialogue style name missing from [V4+ Styles] (prevents libass silent fallback).
  2. Bilingual completeness & count/timing consistency across captions.json / .srt / .ass.
  3. Overlay manifest missing files or frozen static images exceeding --max-static-seconds.
  4. Audio loudness JSON outside [-15.0, -13.0] LUFS or True Peak > -1.0 dBTP.
"""

import argparse
import json
import re
import sys
from pathlib import Path


def check_ass(ass_path: Path, expected_zh_count: int | None = None) -> list[str]:
    errs = []
    text = ass_path.read_text(encoding="utf-8-sig")
    defined_styles = set()
    used_styles = set()
    dialogue_count = 0
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Style:"):
            parts = s[6:].split(",")
            if parts:
                defined_styles.add(parts[0].strip())
        elif s.startswith("Dialogue:"):
            parts = s[9:].split(",", 9)
            if len(parts) >= 4:
                used_styles.add(parts[3].strip())
                dialogue_count += 1
    if not defined_styles:
        errs.append(f"ASS {ass_path.name}: 未找到任何 [V4+ Styles] 样式定义")
    missing = sorted(used_styles - defined_styles)
    if missing:
        errs.append(
            f"ASS {ass_path.name}: Dialogue 引用了未定义样式 {missing}（已定义：{sorted(defined_styles)}），"
            "烧录时会被 libass 静默回退为默认小字！"
        )
    if expected_zh_count is not None and dialogue_count < expected_zh_count:
        errs.append(
            f"ASS {ass_path.name}: Dialogue 行数 ({dialogue_count}) 少于字幕条数 ({expected_zh_count})"
        )
    return errs


def check_captions(cap_path: Path, allow_monolingual: bool = False) -> tuple[list[str], int]:
    errs = []
    data = json.loads(cap_path.read_text(encoding="utf-8-sig"))
    caps = data.get("captions", [])
    if not isinstance(caps, list) or not caps:
        return [f"字幕 JSON {cap_path.name}: captions 为空或格式错误"], 0
    prev_end = -1e-6
    missing_en = []
    for i, c in enumerate(caps, 1):
        t0, t1 = c.get("t0"), c.get("t1")
        if t0 is None or t1 is None or t1 <= t0 or t0 < prev_end - 0.05:
            errs.append(f"字幕 {c.get('id', i)}: 时间轴乱序或非法 ({t0} -> {t1}, prev_end={prev_end:.3f})")
            if len(errs) >= 10:
                break
        prev_end = max(prev_end, float(t1 or 0))
        if not allow_monolingual and not str(c.get("en", "")).strip():
            missing_en.append(str(c.get("id", i)))
    if missing_en:
        errs.append(
            f"字幕 JSON {cap_path.name}: 缺少英文翻译 ({len(missing_en)}/{len(caps)} 条，如 {missing_en[:5]})"
        )
    return errs, len(caps)


VALID_EASES = {"linear", "easeOutCubic", "easeInOutCubic"}


def check_overlays(manifest_path: Path, max_static_sec: float = 35.0) -> list[str]:
    errs = []
    data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    overlays = data.get("overlays", [])
    base = manifest_path.parent
    for o in overlays:
        if not o.get("enabled", True):
            continue
        oid = o.get("id", "?")
        atype = o.get("asset_type") or o.get("type") or ""
        t0, t1 = float(o.get("t0", 0)), float(o.get("t1", 0))
        dur = t1 - t0
        if dur <= 0:
            errs.append(f"外挂 {oid}: 非法时长 ({t0} -> {t1})")
        if atype == "image" and dur > max_static_sec:
            errs.append(
                f"外挂 {oid}: 静态图片停留 {dur:.1f}s 超过上限 {max_static_sec:.0f}s "
                "（请拆短或替换为动态 30fps 视频/实机片段，避免画面长期定格）"
            )
        elif atype in ("fx_card", "chapter") and dur > max(max_static_sec, 60.0):
            errs.append(
                f"外挂 {oid}: 角标/对比卡停留 {dur:.1f}s 超过上限 {max(max_static_sec, 60.0):.0f}s "
                "（请拆短或升级为动态动效卡）"
            )

        # Validate progressive reveal steps (VID-18)
        steps = o.get("steps")
        if steps is not None:
            if not isinstance(steps, list) or not steps:
                errs.append(f"外挂 {oid}: steps 必须为非空数组")
            else:
                prev_st_t1 = None
                for idx, st in enumerate(steps, 1):
                    st_t0 = float(st.get("t0", -1))
                    st_t1 = float(st.get("t1", -1))
                    if st_t1 <= st_t0:
                        errs.append(f"外挂 {oid} step #{idx}: 非法区间 ({st_t0} -> {st_t1})")
                    if st_t0 < t0 - 0.05 or st_t1 > t1 + 0.05:
                        errs.append(f"外挂 {oid} step #{idx}: 超出主区间 [{t0}, {t1}]")
                    if prev_st_t1 is not None and st_t0 < prev_st_t1 - 0.02:
                        errs.append(f"外挂 {oid} step #{idx}: 与上一步骤时间重叠 ({st_t0} < {prev_st_t1})")
                    prev_st_t1 = st_t1
                    st_rel = st.get("asset") or o.get("asset")
                    if not st_rel:
                        errs.append(f"外挂 {oid} step #{idx}: 缺少 asset 路径")
                    else:
                        st_target = (base / st_rel).resolve()
                        if not st_target.exists():
                            errs.append(f"外挂 {oid} step #{idx}: 素材文件不存在 ({st_target})")
        else:
            rel = o.get("asset_rel") or o.get("asset")
            abs_p = o.get("abs_path")
            target = Path(abs_p) if abs_p else ((base / rel).resolve() if rel else None)
            if target and not target.exists():
                errs.append(f"外挂 {oid}: 素材文件不存在 ({target})")

        # Validate motion keyframes (VID-18)
        kfs = o.get("keyframes")
        if kfs is not None:
            if not isinstance(kfs, list) or not kfs:
                errs.append(f"外挂 {oid}: keyframes 必须为非空数组")
            else:
                prev_kt = None
                moves = []
                for idx, kf in enumerate(kfs):
                    if "t" not in kf or "x" not in kf or "y" not in kf:
                        errs.append(f"外挂 {oid} keyframe #{idx + 1}: 缺少 t/x/y 字段")
                        continue
                    kt = float(kf["t"])
                    ease = kf.get("ease", "easeOutCubic")
                    if ease not in VALID_EASES:
                        errs.append(f"外挂 {oid} keyframe #{idx + 1}: 不支持的缓动函数 {ease}（支持：{sorted(VALID_EASES)}）")
                    if kt < t0 - 0.05 or kt > t1 + 0.05:
                        errs.append(f"外挂 {oid} keyframe #{idx + 1}: 时间 {kt} 超出外挂区间 [{t0}, {t1}]")
                    if prev_kt is not None and kt <= prev_kt:
                        errs.append(f"外挂 {oid} keyframe #{idx + 1}: 时间戳未严格递增 ({kt} <= {prev_kt})")
                    if idx > 0 and "x" in kfs[idx - 1] and "y" in kfs[idx - 1]:
                        dist = abs(float(kf["x"]) - float(kfs[idx - 1]["x"])) + abs(float(kf["y"]) - float(kfs[idx - 1]["y"]))
                        if dist > 20.0:
                            moves.append((float(kfs[idx - 1]["t"]), kt, dist))
                    prev_kt = kt
                if moves:
                    first_move_t = moves[0][0]
                    if first_move_t - t0 < 2.0 and not o.get("allow_early_move", False):
                        errs.append(
                            f"外挂 {oid}: 首次位移发生在入场后仅 {first_move_t - t0:.2f}s（< 2.0s 稳定停留要求），"
                            "请延后入场或延长首段停留时间（确需特例可设 allow_early_move: true）"
                        )
                    if len(moves) >= 2 and dur < 15.0 and not o.get("allow_multi_move", False):
                        errs.append(
                            f"外挂 {oid}: 短区间 ({dur:.1f}s) 内发生 {len(moves)} 次大幅位移，易导致画面晃眼横跳（VID-18）"
                        )
    return errs


def check_review_html(review_path: Path) -> list[str]:
    errs = []
    html = review_path.read_text(encoding="utf-8-sig")
    if "requestAnimationFrame" not in html:
        errs.append(f"审片页 {review_path.name}: 缺少 requestAnimationFrame 播放期驱动，挡板缩放会回退到 4Hz 卡顿跳变 (VID-16)")
    if not ("cap-note" in html or "inline-note" in html) or "<textarea" not in html and "createElement(\"textarea\")" not in html and "createElement('textarea')" not in html:
        errs.append(f"审片页 {review_path.name}: 缺少逐行字幕批注 textarea（严禁阶段 5 手写审片页丢失批注功能，VID-12）")
    if "locateCurrentCaption" not in html:
        errs.append(f"审片页 {review_path.name}: 缺少「定位当前字幕」(locateCurrentCaption) 跳转能力")
    return errs


def check_loudness(loud_path: Path) -> list[str]:
    errs = []
    d = json.loads(loud_path.read_text(encoding="utf-8-sig"))
    lufs = float(d["input_i"])
    tp = float(d["input_tp"])
    if not (-15.0 <= lufs <= -13.0):
        errs.append(f"响度超标: {lufs:.2f} LUFS（要求 -14.0 ± 1.0 LUFS）")
    if tp > -1.0:
        errs.append(f"真峰值超标: {tp:.2f} dBTP（要求 <= -1.0 dBTP）")
    return errs


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ass", type=Path, help="ASS subtitle file to validate")
    ap.add_argument("--captions", type=Path, help="captions.json file to validate")
    ap.add_argument("--overlays", type=Path, help="overlay-manifest.json to validate")
    ap.add_argument("--plate-dir", type=Path, help="Subtitle plate slice directory to validate (VID-16)")
    ap.add_argument("--review-html", type=Path, help="Stage 5 review workbench HTML to validate (VID-12/16)")
    ap.add_argument("--occlusion-sheet", type=Path, help="Optional UI occlusion audit contact sheet generated by overlay-motion.py (VID-18)")
    ap.add_argument("--loudness", type=Path, help="ffmpeg loudnorm JSON file to validate")
    ap.add_argument("--max-static-seconds", type=float, default=35.0)
    ap.add_argument("--allow-monolingual", action="store_true")
    args = ap.parse_args()

    errors: list[str] = []
    cap_count = None
    if args.captions:
        e, cap_count = check_captions(args.captions, args.allow_monolingual)
        errors.extend(e)
    if args.ass:
        errors.extend(check_ass(args.ass, cap_count))
    if args.overlays:
        errors.extend(check_overlays(args.overlays, args.max_static_seconds))
    if args.plate_dir:
        import importlib.util
        spec = importlib.util.spec_from_file_location("plate_engine", Path(__file__).with_name("plate-engine.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        errors.extend(mod.verify_slices_dir(args.plate_dir))
    if args.review_html:
        errors.extend(check_review_html(args.review_html))
    if args.occlusion_sheet:
        if not args.occlusion_sheet.is_file() or args.occlusion_sheet.stat().st_size < 1024:
            errors.append(f"外挂遮挡自检拼图缺失或为空: {args.occlusion_sheet}（请先运行 overlay-motion.py occlusion-sheet，VID-18）")
    if args.loudness:
        errors.extend(check_loudness(args.loudness))

    if errors:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        sys.exit(1)
    print("validate-burn-ready: PASS")


if __name__ == "__main__":
    main()
