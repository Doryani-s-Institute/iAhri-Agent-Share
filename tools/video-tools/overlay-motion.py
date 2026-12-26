"""Unified overlay motion engine: keyframe easing, progressive step-reveal, FFmpeg filter builder, and UI occlusion audit sheets."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import tempfile

from roughcut_rms import ffmpeg_exe, fmt_tc, run_capture

VALID_EASES = ("linear", "easeOutCubic", "easeInOutCubic")


def _resolve_windows_font() -> str:
    for p in (
        Path("C:/Windows/Fonts/consola.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/msyh.ttc"),
    ):
        if p.is_file():
            return str(p).replace("\\", "/").replace(":", r"\:")
    return ""


def ease_value(u: float, ease: str = "easeOutCubic") -> float:
    u = max(0.0, min(1.0, float(u)))
    if ease == "linear":
        return u
    if ease == "easeInOutCubic":
        return 4.0 * u * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 3) / 2.0
    # Default: easeOutCubic
    return 1.0 - ((1.0 - u) ** 3)


def eval_overlay_rect(overlay: dict, t: float) -> dict:
    """Evaluate exact (x, y, w, h) at timestamp t using keyframes if present, else static rect_1080p."""
    rect = overlay.get("rect_1080p") or {}
    x = float(rect.get("x", 0))
    y = float(rect.get("y", 0))
    w = rect.get("w", 0)
    h = rect.get("h", 0)
    w_num = float(w) if isinstance(w, (int, float)) else 0.0
    h_num = float(h) if isinstance(h, (int, float)) else 0.0

    kfs = overlay.get("keyframes")
    if isinstance(kfs, list) and len(kfs) >= 1:
        if t <= float(kfs[0]["t"]):
            x, y = float(kfs[0]["x"]), float(kfs[0]["y"])
        elif t >= float(kfs[-1]["t"]):
            x, y = float(kfs[-1]["x"]), float(kfs[-1]["y"])
        else:
            for i in range(len(kfs) - 1):
                a, b = kfs[i], kfs[i + 1]
                ta, tb = float(a["t"]), float(b["t"])
                if ta <= t <= tb:
                    if tb <= ta:
                        x, y = float(b["x"]), float(b["y"])
                    else:
                        u = (t - ta) / (tb - ta)
                        e = ease_value(u, b.get("ease", "easeOutCubic"))
                        x = float(a["x"]) + (float(b["x"]) - float(a["x"])) * e
                        y = float(a["y"]) + (float(b["y"]) - float(a["y"])) * e
                    break
    return {"x": round(x, 2), "y": round(y, 2), "w": round(w_num, 2), "h": round(h_num, 2)}


def eval_overlay_asset(overlay: dict, t: float) -> tuple[str | None, int | None, str]:
    """Return active (asset_rel, step_index, step_label) at timestamp t."""
    steps = overlay.get("steps")
    if isinstance(steps, list) and steps:
        for idx, st in enumerate(steps):
            if float(st["t0"]) <= t <= float(st["t1"]):
                return st.get("asset") or overlay.get("asset"), idx + 1, st.get("label", f"Step {idx + 1}")
        # Fallback to nearest step within [overlay.t0, overlay.t1]
        if t < float(steps[0]["t0"]):
            return steps[0].get("asset") or overlay.get("asset"), 1, steps[0].get("label", "Step 1")
        return steps[-1].get("asset") or overlay.get("asset"), len(steps), steps[-1].get("label", f"Step {len(steps)}")
    return overlay.get("asset") or overlay.get("asset_rel"), None, ""


def _ffmpeg_axis_expr(kfs: list[dict], axis: str, static_val: float) -> str:
    """Build exact FFmpeg expression for x(t) or y(t) matching ease_value()."""
    if not kfs:
        return f"{static_val:.2f}".rstrip("0").rstrip(".") or "0"
    if len(kfs) == 1:
        v = float(kfs[0][axis])
        return f"{v:.2f}".rstrip("0").rstrip(".") or "0"

    # Build nested if(lt(t, t0), v0, if(lte(t, t1), seg0, ...))
    def _num(v: float) -> str:
        s = f"{v:.4f}".rstrip("0").rstrip(".")
        return s if s else "0"

    expr = _num(float(kfs[-1][axis]))
    for i in range(len(kfs) - 2, -1, -1):
        a, b = kfs[i], kfs[i + 1]
        ta, tb = float(a["t"]), float(b["t"])
        va, vb = float(a[axis]), float(b[axis])
        if abs(vb - va) < 1e-6 or tb <= ta:
            seg = _num(va)
        else:
            dt = tb - ta
            u = f"((t-{_num(ta)})/{_num(dt)})"
            ease = b.get("ease", "easeOutCubic")
            if ease == "linear":
                e_expr = u
            elif ease == "easeInOutCubic":
                e_expr = f"if(lt({u},0.5),4*pow({u},3),1-pow(-2*{u}+2,3)/2)"
            else:
                e_expr = f"(1-pow(1-{u},3))"
            seg = f"({_num(va)}+({_num(vb - va)})*{e_expr})"
        expr = f"if(lte(t,{_num(tb)}),{seg},{expr})"

    expr = f"if(lt(t,{_num(float(kfs[0]['t']))}),{_num(float(kfs[0][axis]))},{expr})"
    return expr


def build_overlay_ffmpeg_filters(
    overlay: dict,
    base_label: str = "v0",
    in_index: int = 1,
    out_label: str = "v1",
    fade_s: float = 0.18,
) -> dict:
    """Build FFmpeg overlay filter chain for a static, keyframed, or progressive-step overlay."""
    rect = overlay.get("rect_1080p") or {}
    kfs = overlay.get("keyframes") or []
    x_expr = _ffmpeg_axis_expr(kfs, "x", float(rect.get("x", 0)))
    y_expr = _ffmpeg_axis_expr(kfs, "y", float(rect.get("y", 0)))

    steps = overlay.get("steps")
    t0 = float(overlay["t0"])
    t1 = float(overlay["t1"])

    if isinstance(steps, list) and steps:
        filters = []
        inputs = []
        cur_base = base_label
        for idx, st in enumerate(steps):
            st_t0 = float(st["t0"])
            st_t1 = float(st["t1"])
            inp_idx = in_index + idx
            ov_lbl = f"ov_{overlay['id'].lower().replace('-', '_')}_s{idx + 1}"
            next_base = out_label if idx == len(steps) - 1 else f"{base_label}_s{idx + 1}"
            inputs.append({"input_index": inp_idx, "asset": st.get("asset"), "t0": st_t0, "t1": st_t1})
            # Fade-in only on first step and fade-out only on last step so inter-step swap has ZERO opacity dip!
            prep_parts = ["format=rgba"]
            if idx == 0 and fade_s > 0:
                prep_parts.append(f"fade=t=in:st={st_t0:.3f}:d={fade_s:.3f}:alpha=1")
            if idx == len(steps) - 1 and fade_s > 0:
                prep_parts.append(f"fade=t=out:st={max(st_t0, st_t1 - fade_s):.3f}:d={fade_s:.3f}:alpha=1")
            filters.append(f"[{inp_idx}:v]{','.join(prep_parts)}[{ov_lbl}]")
            # Avoid exact boundary overlap by using gte/lt on interior steps
            en = f"between(t,{st_t0:.3f},{st_t1:.3f})" if idx == len(steps) - 1 else f"gte(t,{st_t0:.3f})*lt(t,{st_t1:.3f})"
            filters.append(
                f"[{cur_base}][{ov_lbl}]overlay=x='{x_expr}':y='{y_expr}':format=rgb:enable='{en}'[{next_base}]"
            )
            cur_base = next_base
        return {
            "id": overlay["id"],
            "mode": "progressive_steps",
            "x_expr": x_expr,
            "y_expr": y_expr,
            "inputs": inputs,
            "filter_graph": ";\n".join(filters),
        }

    ov_lbl = f"ov_{overlay['id'].lower().replace('-', '_')}"
    prep_parts = ["format=rgba"]
    if fade_s > 0:
        prep_parts.append(f"fade=t=in:st={t0:.3f}:d={fade_s:.3f}:alpha=1")
        prep_parts.append(f"fade=t=out:st={max(t0, t1 - fade_s):.3f}:d={fade_s:.3f}:alpha=1")
    flt = (
        f"[{in_index}:v]{','.join(prep_parts)}[{ov_lbl}];\n"
        f"[{base_label}][{ov_lbl}]overlay=x='{x_expr}':y='{y_expr}':format=rgb:enable='between(t,{t0:.3f},{t1:.3f})'[{out_label}]"
    )
    return {
        "id": overlay["id"],
        "mode": "keyframed" if kfs else "static",
        "x_expr": x_expr,
        "y_expr": y_expr,
        "inputs": [{"input_index": in_index, "asset": overlay.get("asset"), "t0": t0, "t1": t1}],
        "filter_graph": flt,
    }


def _collect_audit_samples(overlays: list[dict], target_ids: set[str] | None = None, step_sec: float = 4.0) -> list[dict]:
    """Select key entry, mid-interval, keyframe-transition, step-reveal, and exit audit timestamps."""
    samples: list[dict] = []
    for o in overlays:
        if not o.get("enabled", True):
            continue
        otype = o.get("type") or o.get("asset_type") or ""
        if otype not in ("fx_card", "chapter", "motion_webm", "image"):
            continue
        if target_ids and o["id"] not in target_ids:
            continue
        t0, t1 = float(o["t0"]), float(o["t1"])
        dur = t1 - t0
        if dur <= 0:
            continue

        pts: list[tuple[float, str]] = [
            (min(t1, t0 + min(0.5, dur * 0.25)), "ENTRY"),
            (max(t0, t1 - min(0.5, dur * 0.25)), "EXIT"),
        ]
        # Add keyframe transition checkpoints
        for idx, kf in enumerate(o.get("keyframes") or []):
            kt = float(kf["t"])
            if t0 <= kt <= t1:
                pts.append((kt, f"KF{idx + 1}"))
        # Add progressive step reveal checkpoints
        for idx, st in enumerate(o.get("steps") or []):
            st_t = min(float(st["t1"]), float(st["t0"]) + 0.35)
            pts.append((st_t, f"S{idx + 1}"))
        # Add interior checkpoints so long overlays never hide mid-interval popups
        if dur > 3.0:
            if dur <= step_sec * 1.5:
                pts.append(((t0 + t1) / 2.0, "MID"))
            else:
                cur = t0 + step_sec
                k = 1
                while cur < t1 - 1.0:
                    pts.append((cur, f"MID{k}"))
                    cur += step_sec
                    k += 1

        pts.sort(key=lambda item: item[0])
        deduped: list[tuple[float, str]] = []
        for ts, tag in pts:
            if not deduped or abs(ts - deduped[-1][0]) >= 0.85:
                deduped.append((round(ts, 2), tag))
        for ts, tag in deduped:
            rect = eval_overlay_rect(o, ts)
            _, step_idx, _ = eval_overlay_asset(o, ts)
            samples.append({
                "id": o["id"],
                "tag": tag + (f"/S{step_idx}" if step_idx and not tag.startswith("S") else ""),
                "t": ts,
                "rect": rect,
            })
    return samples


def generate_occlusion_sheet(
    video_path: Path,
    manifest_path: Path,
    out_path: Path,
    target_ids: set[str] | None = None,
    step_sec: float = 4.0,
    cols: int = 4,
    tile_w: int = 480,
    tile_h: int = 270,
) -> dict:
    """Render 1 compact contact sheet overlaying evaluated card bounding boxes onto clean master frames."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    samples = _collect_audit_samples(manifest.get("overlays", []), target_ids=target_ids, step_sec=step_sec)
    if not samples:
        raise ValueError("No eligible overlays found in manifest for occlusion audit")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fontfile = _resolve_windows_font()
    font_opt = f"fontfile='{fontfile}':" if fontfile else ""

    with tempfile.TemporaryDirectory(prefix="occ-audit-") as tmp:
        tmp_dir = Path(tmp)
        tile_paths: list[Path] = []
        for idx, s in enumerate(samples):
            r = s["rect"]
            x = int(round(r["x"]))
            y = int(round(r["y"]))
            w = max(16, int(round(r["w"])))
            h = max(16, int(round(r["h"])))
            label = f"{s['id']} [{s['tag']}] {fmt_tc(s['t'])} ({x},{y})"
            safe_label = label.replace("\\", r"\\").replace(":", r"\:").replace("'", "")
            vf = (
                f"drawbox=x={x}:y={y}:w={w}:h={h}:color=red@0.28:t=fill,"
                f"drawbox=x={x}:y={y}:w={w}:h={h}:color=yellow@0.95:t=5,"
                f"scale={tile_w}:{tile_h}:flags=fast_bilinear,"
                f"drawtext={font_opt}text='{safe_label}':x=8:y=8:fontsize=18:fontcolor=yellow:box=1:boxcolor=black@0.72:boxborderw=4"
            )
            tile_file = tmp_dir / f"tile_{idx:03d}.jpg"
            run_capture([
                ffmpeg_exe(),
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-ss", f"{s['t']:.3f}",
                "-i", str(video_path),
                "-frames:v", "1",
                "-vf", vf,
                "-q:v", "3",
                str(tile_file),
            ])
            tile_paths.append(tile_file)

        rows = math.ceil(len(tile_paths) / float(cols))
        pattern = str(tmp_dir / "tile_%03d.jpg")
        run_capture([
            ffmpeg_exe(),
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-framerate", "1",
            "-i", pattern,
            "-vf", f"tile={cols}x{rows}:margin=4:padding=4:color=0x111318",
            "-frames:v", "1",
            "-q:v", "3",
            str(out_path),
        ])

    return {
        "ok": True,
        "sheet_path": str(out_path),
        "samples_count": len(samples),
        "grid": f"{cols}x{math.ceil(len(samples) / float(cols))}",
        "samples": samples,
    }


def generate_ui_scan(
    video_path: Path,
    start: float,
    end: float,
    step: float,
    out_path: Path,
    cols: int = 4,
    tile_w: int = 480,
    tile_h: int = 270,
) -> dict:
    """Pre-planning helper: extract an interval contact sheet every `step` seconds to map dynamic game UI popups."""
    if end <= start or step <= 0:
        raise ValueError("Invalid start/end/step for ui-scan")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    dur = end - start
    fps = 1.0 / step
    n_frames = max(1, int(math.ceil(dur * fps)))
    rows = math.ceil(n_frames / float(cols))
    fontfile = _resolve_windows_font()
    font_opt = f"fontfile='{fontfile}':" if fontfile else ""
    vf = (
        f"fps={fps:.6f},scale={tile_w}:{tile_h}:flags=fast_bilinear,"
        f"drawtext={font_opt}text='%{{pts\\:hms\\:{start:.3f}}}':x=8:y=8:fontsize=20:fontcolor=yellow:box=1:boxcolor=black@0.7:boxborderw=4,"
        f"tile={cols}x{rows}:margin=4:padding=4:color=0x111318"
    )
    run_capture([
        ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-ss", f"{start:.3f}",
        "-t", f"{dur:.3f}",
        "-i", str(video_path),
        "-vf", vf,
        "-frames:v", "1",
        "-q:v", "3",
        str(out_path),
    ])
    return {
        "ok": True,
        "sheet_path": str(out_path),
        "start": start,
        "end": end,
        "step": step,
        "grid": f"{cols}x{rows}",
    }


def _find_overlay(manifest_path: Path, oid: str) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    for o in manifest.get("overlays", []):
        if o.get("id") == oid:
            return o
    raise ValueError(f"Overlay ID not found in {manifest_path}: {oid}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_eval = sub.add_parser("eval-pos", help="Evaluate overlay (x,y,w,h) and active step asset at timestamp t")
    p_eval.add_argument("--manifest", type=Path, required=True)
    p_eval.add_argument("--id", required=True)
    p_eval.add_argument("--t", type=float, required=True)

    p_flt = sub.add_parser("build-filter", help="Emit exact FFmpeg overlay filter graph for keyframed/progressive overlay")
    p_flt.add_argument("--manifest", type=Path, required=True)
    p_flt.add_argument("--id", required=True)
    p_flt.add_argument("--base-label", default="v0")
    p_flt.add_argument("--in-index", type=int, default=1)
    p_flt.add_argument("--out-label", default="v1")
    p_flt.add_argument("--fade", type=float, default=0.18)

    p_occ = sub.add_parser("occlusion-sheet", help="Generate 1-sheet UI occlusion audit contact sheet with evaluated bounding boxes")
    p_occ.add_argument("--video", type=Path, required=True)
    p_occ.add_argument("--manifest", type=Path, required=True)
    p_occ.add_argument("--out", type=Path, required=True)
    p_occ.add_argument("--ids", help="Optional comma-separated overlay IDs to inspect")
    p_occ.add_argument("--step", type=float, default=4.0, help="Interior sampling interval in seconds (default: 4.0)")
    p_occ.add_argument("--cols", type=int, default=4)

    p_scan = sub.add_parser("ui-scan", help="Pre-planning scan of dynamic game UI popups over [start, end]")
    p_scan.add_argument("--video", type=Path, required=True)
    p_scan.add_argument("--start", type=float, required=True)
    p_scan.add_argument("--end", type=float, required=True)
    p_scan.add_argument("--step", type=float, default=2.0)
    p_scan.add_argument("--out", type=Path, required=True)
    p_scan.add_argument("--cols", type=int, default=4)

    args = parser.parse_args()
    try:
        if args.cmd == "eval-pos":
            o = _find_overlay(args.manifest, args.id)
            rect = eval_overlay_rect(o, args.t)
            asset, step_idx, label = eval_overlay_asset(o, args.t)
            print(json.dumps({"id": args.id, "t": args.t, "rect": rect, "asset": asset, "step": step_idx, "step_label": label}, ensure_ascii=False))
        elif args.cmd == "build-filter":
            o = _find_overlay(args.manifest, args.id)
            res = build_overlay_ffmpeg_filters(o, base_label=args.base_label, in_index=args.in_index, out_label=args.out_label, fade_s=args.fade)
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.cmd == "occlusion-sheet":
            ids = {s.strip() for s in args.ids.split(",") if s.strip()} if args.ids else None
            res = generate_occlusion_sheet(args.video.resolve(), args.manifest.resolve(), args.out.resolve(), target_ids=ids, step_sec=args.step, cols=args.cols)
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.cmd == "ui-scan":
            res = generate_ui_scan(args.video.resolve(), args.start, args.end, args.step, args.out.resolve(), cols=args.cols)
            print(json.dumps(res, ensure_ascii=False, indent=2))
    except (ValueError, FileNotFoundError, KeyError, RuntimeError, OSError) as err:
        parser.exit(1, f"overlay-motion: {err}\n")


if __name__ == "__main__":
    main()
