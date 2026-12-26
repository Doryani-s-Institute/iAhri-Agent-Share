"""Canonical PoE2 subtitle plate slicer, full-gradient renderer, and BT.709 burn-in guard (VID-16).

Eliminates recurring per-episode ad-hoc plate scripts that caused:
  1. Opaque interior (forgetting translucency on dark charcoal fill).
  2. Dimmed gold inner lines (over-aggressive alpha threshold hitting anti-aliased gold borders).
  3. Two-tone cap-to-mid brightness seam (lazily tiling 1 center pixel column instead of resampling
     the full horizontal bronze->gold->bronze gradient of plate08_mid.png).
  4. Olive/grey color shift (forgetting explicit BT.709 color matrix on YUV<->RGBA roundtrip
     or compositing in YUV420 instead of overlay=format=rgb).

Subcommands:
  slice --template <plate.png> --out-dir <dir> [--height 116 --cap-w 184 --interior-opacity 0.66]
  verify-slices --plate-dir <dir> [--min-interior-alpha 125 --max-interior-alpha 205]
  build-burn-filter [--plate-x 560 --plate-y 881 --ass v5_subs.ass]
  verify-burned --video <mp4> --t <sec> --out-closeup <png>
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FF = ROOT / "tools" / "video-tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFP = ROOT / "tools" / "video-tools" / "ffmpeg" / "bin" / "ffprobe.exe"


def _probe_wh(img_path: Path) -> tuple[int, int]:
    r = subprocess.run(
        [str(FFP), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(img_path)],
        capture_output=True, text=True, check=True,
    )
    w, h = map(int, r.stdout.strip().split("x"))
    return w, h


def load_rgba(img_path: Path) -> tuple[int, int, bytes]:
    w, h = _probe_wh(img_path)
    r = subprocess.run(
        [str(FF), "-hide_banner", "-loglevel", "error", "-i", str(img_path), "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
        capture_output=True, check=True,
    )
    if len(r.stdout) != w * h * 4:
        raise RuntimeError(f"RGBA size mismatch for {img_path}: got {len(r.stdout)}, expected {w*h*4}")
    return w, h, r.stdout


def save_rgba_png(out_path: Path, w: int, h: int, buf: bytes) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [str(FF), "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-i", "pipe:0", str(out_path)],
        input=buf, capture_output=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Failed to encode PNG {out_path}: {r.stderr.decode('utf-8', errors='replace')}")


def render_plate_strip_frame(
    l_rows: list[bytes], m_rows: list[bytes], r_rows: list[bytes],
    lw: int, mw: int, rw: int, strip_w: int, strip_h: int, target_w: int,
) -> bytes:
    """Assemble a single strip_w x strip_h RGBA frame with FULL [4..mw-5] horizontal gradient resampling.

    Matches HTML5 Canvas drawImage(mid, 4, 0, mw-8, h, capW, 0, midW, h) pixel-for-pixel,
    eliminating the 63-level cap-to-mid brightness jump caused by single-column tiling (VID-16).
    """
    w_int = max(lw + rw + 16, min(strip_w, int(round(target_w))))
    mid_w = w_int - lw - rw
    pad_l = (strip_w - w_int) // 2
    pad_r = strip_w - w_int - pad_l
    z_l, z_r = bytes(pad_l * 4), bytes(pad_r * 4)
    src_span = max(1, mw - 8)
    xs = [4 + int((x + 0.5) * src_span / mid_w) for x in range(mid_w)]

    parts: list[bytes] = []
    for y in range(strip_h):
        mrow = m_rows[y]
        mid_row = bytearray(mid_w * 4)
        for dx, sx in enumerate(xs):
            si = sx * 4
            di = dx * 4
            mid_row[di : di + 4] = mrow[si : si + 4]
        parts.append(z_l)
        parts.append(l_rows[y])
        parts.append(bytes(mid_row))
        parts.append(r_rows[y])
        parts.append(z_r)
    return b"".join(parts)


def cmd_slice(args) -> None:
    src = Path(args.template)
    w0, h0 = _probe_wh(src)
    scale = args.height / float(h0)
    tw = round(w0 * scale)
    cap_w = round(args.cap_w * scale)

    r = subprocess.run(
        [str(FF), "-hide_banner", "-loglevel", "error", "-i", str(src), "-vf", f"scale={tw}:{args.height}:flags=lanczos", "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
        capture_output=True, check=True,
    )
    buf = bytearray(r.stdout)
    interior_px = 0
    gold_px = 0
    for i in range(0, len(buf), 4):
        rv, gv, bv, av = buf[i], buf[i + 1], buf[i + 2], buf[i + 3]
        if av == 0:
            continue
        # STRICT VID-16 rule: dim ONLY pure dark charcoal interior; keep 100% of gold lines & AA edges untouched!
        if max(rv, gv, bv) <= 34 and abs(rv - bv) <= 8:
            buf[i + 3] = round(av * args.interior_opacity)
            interior_px += 1
        else:
            gold_px += 1

    def crop(sx: int, sw: int) -> bytes:
        rows = [bytes(buf[(y * tw + sx) * 4 : (y * tw + sx + sw) * 4]) for y in range(args.height)]
        return b"".join(rows)

    out_dir = Path(args.out_dir)
    save_rgba_png(out_dir / f"{args.prefix}_left.png", cap_w, args.height, crop(0, cap_w))
    save_rgba_png(out_dir / f"{args.prefix}_mid.png", tw - cap_w * 2, args.height, crop(cap_w, tw - cap_w * 2))
    save_rgba_png(out_dir / f"{args.prefix}_right.png", cap_w, args.height, crop(tw - cap_w, cap_w))
    print(json.dumps({"target_w": tw, "height": args.height, "cap_w": cap_w, "interior_px": interior_px, "untouched_gold_px": gold_px}))


def verify_slices_dir(plate_dir: Path, min_alpha: int = 125, max_alpha: int = 205) -> list[str]:
    errs: list[str] = []
    left_p = next(plate_dir.glob("*_left.png"), None)
    mid_p = next(plate_dir.glob("*_mid.png"), None)
    right_p = next(plate_dir.glob("*_right.png"), None)
    if not (left_p and mid_p and right_p):
        return [f"挡板目录 {plate_dir} 缺少 *_left / *_mid / *_right 切片"]

    lw, lh, l_buf = load_rgba(left_p)
    mw, mh, m_buf = load_rgba(mid_p)
    rw, rh, r_buf = load_rgba(right_p)
    if not (lh == mh == rh):
        errs.append(f"挡板切片高度不一致: left={lh}, mid={mh}, right={rh}")
        return errs

    # 1. Check interior center alpha is genuinely translucent (not opaque 255!)
    cy = mh // 2
    mid_alphas = [m_buf[(cy * mw + x) * 4 + 3] for x in range(mw // 4, 3 * mw // 4)]
    avg_a = sum(mid_alphas) / max(1, len(mid_alphas))
    if not (min_alpha <= avg_a <= max_alpha):
        errs.append(
            f"挡板内底透明度异常: mid-row 平均 alpha={avg_a:.1f}/255（要求 {min_alpha}–{max_alpha} 半透明，禁止不透明 255 或过淡）"
        )

    # 2. Check brightest gold border row stays opaque AND matches left-cap right edge without jump
    best_y, best_lum = -1, -1
    for y in range(lh // 3):
        i = (y * mw + mw // 2) * 4
        lum = max(m_buf[i], m_buf[i + 1], m_buf[i + 2])
        if lum > best_lum:
            best_lum, best_y = lum, y
    if best_y >= 0:
        mi = (best_y * mw + mw // 2) * 4
        gold_a = m_buf[mi + 3]
        if gold_a < 245:
            errs.append(f"挡板金边主线被误降透明度: y={best_y} alpha={gold_a}/255（要求 >= 245）")

        li = (best_y * lw + (lw - 2)) * 4
        m_left_i = (best_y * mw + 4) * 4
        jump = max(abs(l_buf[li + c] - m_buf[m_left_i + c]) for c in range(3))
        if jump > 18:
            errs.append(
                f"挡板封帽与中段左端存在亮度/色差断层: y={best_y} 通道跳变 {jump} (> 18)，请检查切片或渐变重采样"
            )
    return errs


def cmd_verify_slices(args) -> None:
    errs = verify_slices_dir(Path(args.plate_dir), args.min_interior_alpha, args.max_interior_alpha)
    if errs:
        for e in errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        sys.exit(1)
    print(f"plate-engine verify-slices: PASS ({args.plate_dir})")


def cmd_build_burn_filter(args) -> None:
    # Canonical BT.709 <-> full-RGB overlay <-> BT.709 filter skeleton (VID-16)
    ass_esc = args.ass.replace("\\", "/").replace(":", "\\:")
    flt = (
        f"[0:v]scale=in_color_matrix=bt709:in_range=tv,format=rgba[vbase];"
        f"[vbase][1:v]overlay=x={args.plate_x}:y={args.plate_y}:format=rgb:eof_action=pass[vp];"
        f"[vp]ass='{ass_esc}',scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[vfinal]"
    )
    print(flt)


def cmd_verify_burned(args) -> None:
    vid = Path(args.video)
    r = subprocess.run(
        [str(FFP), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_space,color_range", "-of", "json", str(vid)],
        capture_output=True, text=True, check=True,
    )
    st = json.loads(r.stdout)["streams"][0]
    if st.get("color_space") != "bt709":
        print(f"[FAIL] 成片色彩矩阵非 bt709: {st}", file=sys.stderr)
        sys.exit(1)
    out_p = Path(args.out_closeup)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [str(FF), "-y", "-hide_banner", "-loglevel", "error", "-ss", str(args.t), "-i", str(vid), "-vf", "crop=820:170:550:855", "-frames:v", "1", str(out_p)],
        check=True,
    )
    print(f"plate-engine verify-burned: PASS (color_space={st.get('color_space')}, closeup={out_p})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("slice", help="Slice a PoE2 subtitle plate with color-faithful translucent interior")
    p1.add_argument("--template", required=True)
    p1.add_argument("--out-dir", required=True)
    p1.add_argument("--prefix", default="plate08")
    p1.add_argument("--height", type=int, default=116)
    p1.add_argument("--cap-w", type=int, default=184)
    p1.add_argument("--interior-opacity", type=float, default=0.66)
    p1.set_defaults(fn=cmd_slice)

    p2 = sub.add_parser("verify-slices", help="Verify translucent interior, opaque gold border, and zero seam jump")
    p2.add_argument("--plate-dir", required=True)
    p2.add_argument("--min-interior-alpha", type=int, default=125)
    p2.add_argument("--max-interior-alpha", type=int, default=205)
    p2.set_defaults(fn=cmd_verify_slices)

    p3 = sub.add_parser("build-burn-filter", help="Emit canonical BT.709 RGB-domain plate burn-in filter")
    p3.add_argument("--plate-x", type=int, default=560)
    p3.add_argument("--plate-y", type=int, default=881)
    p3.add_argument("--ass", required=True)
    p3.set_defaults(fn=cmd_build_burn_filter)

    p4 = sub.add_parser("verify-burned", help="Verify BT.709 metadata and extract 1:1 plate close-up")
    p4.add_argument("--video", required=True)
    p4.add_argument("--t", type=float, required=True)
    p4.add_argument("--out-closeup", required=True)
    p4.set_defaults(fn=cmd_verify_burned)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
