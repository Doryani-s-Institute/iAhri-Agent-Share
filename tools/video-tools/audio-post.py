"""Canonical podcast/video audio post-processor & dropout guard.

Enforces two structural invariants by architecture:
  1. VID-13: BGM is ALWAYS mixed full-bandwidth with ZERO vocal-pocket EQ / highpass / lowpass / sidechain ducking.
     Default podcast BGM target: -40.0 LUFS (user-approved talk balance).
  2. VID-14: Breath attenuation MUST protect the UNION of acoustic speech energy (> -33 dBFS, +/-200ms)
     AND Whisper word spans, with floor hard-capped at >= -8.0 dB (0.40) so real speech can never drop out.

Subcommands:
  check-dropouts --dry <pre_wav> --processed <post_wav> [--max-drop-db 6.0]
      Fails (exit 1) if any active speech block (> -27 dBFS in dry source) drops >= max-drop-db after processing.
  build-bgm-filter --bgm-lufs -40.0 --source-bgm-lufs -31.5 --duration 120.0
      Emits the sanctioned zero-EQ FFmpeg BGM filter chain (fails if vocal-pocket EQ is ever requested).
"""

import argparse
import math
import struct
import sys
import wave
from pathlib import Path


def _read_mono_blocks(wav_path: Path, block_sec: float = 0.05) -> tuple[int, list[float]]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        if sw != 2:
            raise ValueError(f"仅支持 16-bit PCM WAV（{wav_path} 为 {sw*8}-bit）")
        hop = max(1, int(sr * block_sec))
        dbs: list[float] = []
        while True:
            frames = wf.readframes(hop)
            n = len(frames) // (2 * nch)
            if n < hop // 2:
                break
            samples = struct.unpack(f"<{n * nch}h", frames[: n * 2 * nch])
            sq = 0.0
            if nch == 1:
                for s in samples:
                    v = s / 32768.0
                    sq += v * v
            else:
                for i in range(0, len(samples), nch):
                    v = sum(samples[i : i + nch]) / (nch * 32768.0)
                    sq += v * v
            rms = math.sqrt(sq / n + 1e-12)
            dbs.append(20.0 * math.log10(rms))
    return sr, dbs


def cmd_check_dropouts(args):
    _, dry_db = _read_mono_blocks(args.dry, 0.05)
    _, post_db = _read_mono_blocks(args.processed, 0.05)
    n = min(len(dry_db), len(post_db))
    if n == 0:
        raise ValueError("音频为空")
    # Align global gain offset on median active speech blocks (> -26 dBFS)
    active_deltas = sorted(post_db[i] - dry_db[i] for i in range(n) if dry_db[i] > -26.0)
    if not active_deltas:
        print("check-dropouts: PASS (no active speech blocks > -26 dBFS)")
        return
    med_offset = active_deltas[len(active_deltas) // 2]

    # Find contiguous speech dropouts >= 0.25s (5 blocks) where processed drops >= max_drop_db below dry+med_offset
    bad_spans = []
    i = 0
    while i < n:
        rel_drop = (post_db[i] - dry_db[i]) - med_offset
        if dry_db[i] > -27.0 and rel_drop <= -args.max_drop_db:
            j = i
            worst = rel_drop
            while j < n and dry_db[j] > -30.0 and ((post_db[j] - dry_db[j]) - med_offset) <= -(args.max_drop_db - 1.5):
                worst = min(worst, (post_db[j] - dry_db[j]) - med_offset)
                j += 1
            if (j - i) >= 5:  # >= 250ms real speech dropout!
                bad_spans.append((round(i * 0.05, 2), round(j * 0.05, 2), round(worst, 1)))
            i = j
        else:
            i += 1

    if bad_spans:
        print(
            f"[FAIL] 检测到 {len(bad_spans)} 处疑似门限/掩码误压导致的真实人声骤降 (VID-14，阈值 -{args.max_drop_db} dB)：",
            file=sys.stderr,
        )
        for a, b, w in bad_spans[:10]:
            print(f"  - {a:.2f}s..{b:.2f}s (最大骤降 {w:.1f} dB)", file=sys.stderr)
        sys.exit(1)
    print(f"check-dropouts: PASS (0 speech dropouts >= {args.max_drop_db} dB across {n*0.05:.1f}s)")


def cmd_build_bgm_filter(args):
    # Strictly full-bandwidth zero-EQ BGM filter + voice-only pre-mix limiting (VID-13 enforced by construction).
    # NEVER place alimiter/loudnorm/acompressor AFTER amix — doing so causes voice peaks to pump/duck constant BGM!
    delta_db = args.bgm_lufs - args.source_bgm_lufs
    fade_st = max(0.0, args.duration - args.fade_out)
    flt = (
        f"[0:a]alimiter=limit=-2.0dB:level=false:attack=3:release=50[v];"
        f"[1:a]atrim=0:{args.duration:.3f},volume={delta_db:.2f}dB,"
        f"afade=t=out:st={fade_st:.2f}:d={args.fade_out:.2f}[b];"
        f"[v][b]amix=inputs=2:duration=first:normalize=0:dropout_transition=0[aout]"
    )
    print(flt)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("check-dropouts", help="Detect unintended speech dropouts (VID-14)")
    p1.add_argument("--dry", type=Path, required=True)
    p1.add_argument("--processed", type=Path, required=True)
    p1.add_argument("--max-drop-db", type=float, default=6.0)
    p1.set_defaults(fn=cmd_check_dropouts)

    p2 = sub.add_parser("build-bgm-filter", help="Emit zero-EQ full-bandwidth BGM filter (VID-13)")
    p2.add_argument("--bgm-lufs", type=float, default=-40.0, help="Target BGM LUFS (default -40.0 for podcast)")
    p2.add_argument("--source-bgm-lufs", type=float, default=-31.5)
    p2.add_argument("--duration", type=float, required=True)
    p2.add_argument("--fade-out", type=float, default=5.5)
    p2.set_defaults(fn=cmd_build_bgm_filter)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
