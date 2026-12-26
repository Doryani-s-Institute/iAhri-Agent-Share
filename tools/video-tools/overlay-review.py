"""Canonical Stage 5 Overlay & Motion Review Workbench Generator.

Generates an offline dark-gold 100vh Stage 5 review HTML from the single shared
template `tools/video-tools/overlay-review.html`, guaranteeing by construction:
  - 60fps requestAnimationFrame loop while playing (zero idle polling when paused)
  - Single-Canvas adaptive subtitle plate matching `plate-engine.py`
  - Synced transparent VP9+Alpha motion_webm `<video>` overlays + static PNG overlays
  - Per-caption inline `<textarea>` annotations + time/range notes + `locateCurrentCaption`
  - Unified JSON export (`approvals` + `caption_notes` + `time_notes`)

Usage:
  python tools/video-tools/overlay-review.py \
      --manifest overlays/V5/overlay-manifest.json \
      --captions 完整版-V5.captions.json \
      --plate overlays/V5/plate-timeline-v5.json \
      --bgm overlays/V5/v5_bgm_plan.json \
      --out 审片/V5/index.html
"""

import argparse
import json
import os
import urllib.parse
from pathlib import Path

TEMPLATE_PATH = Path(__file__).with_name("overlay-review.html")


def _rel_url(from_dir: Path, target: Path) -> str:
    rel = os.path.relpath(target.resolve(), from_dir.resolve()).replace("\\", "/")
    return "/".join(urllib.parse.quote(seg) for seg in rel.split("/"))


def build_overlay_review(
    manifest_path: Path,
    captions_path: Path,
    out_path: Path,
    plate_path: Path | None = None,
    bgm_path: Path | None = None,
    video_path: Path | None = None,
) -> Path:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    caps_doc = json.loads(captions_path.read_text(encoding="utf-8-sig"))
    caps = caps_doc["captions"] if isinstance(caps_doc, dict) else caps_doc
    plate = json.loads(plate_path.read_text(encoding="utf-8-sig")) if plate_path else None
    bgm = json.loads(bgm_path.read_text(encoding="utf-8-sig")) if bgm_path else None

    out_dir = out_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    # Resolve video source
    if video_path is None:
        bf = manifest.get("bound_files", {}).get("clean_master_video", {})
        if bf.get("path"):
            video_path = (manifest_path.parent / bf["path"]).resolve()
    if video_path is None:
        raise ValueError("必须提供 --video 或在 manifest.bound_files.clean_master_video.path 中绑定母版路径")

    video_src = _rel_url(out_dir, video_path)
    asset_base = _rel_url(out_dir, manifest_path.parent).rstrip("/") + "/"

    ver = manifest.get("manifest_version", "V1")
    ep = manifest.get("episode", out_path.parent.name)
    dur_s = bgm.get("total_duration_seconds") if bgm else manifest.get("bound_files", {}).get("clean_master_video", {}).get("duration_seconds")
    dur_str = f" · {int(dur_s//60):02d}:{int(dur_s%60):02d}" if dur_s else ""

    html = TEMPLATE_PATH.read_text(encoding="utf-8")
    replacements = {
        "__TITLE__": f"{ep} | {ver} 外挂动效预览与审片工作台（零烧录）",
        "__HEADER_BADGE__": f"{ver} 外挂预览与审批（零烧录）",
        "__HEADER_SUBTITLE__": f"{ep}{dur_str}",
        "__STORAGE_KEY__": f"poe2_overlay_review_{ver.lower()}_v1",
        "__EXPORT_FILENAME__": f"{ver}-review-approval-export.json",
        "__VIDEO_SRC__": video_src,
        "__ASSET_BASE__": asset_base,
        "__MANIFEST_JSON__": json.dumps(manifest, ensure_ascii=False),
        "__BGM_PLAN_JSON__": json.dumps(bgm, ensure_ascii=False),
        "__PLATE_JSON__": json.dumps(plate, ensure_ascii=False),
        "__CAPTIONS_JSON__": json.dumps(caps, ensure_ascii=False),
    }
    for k, v in replacements.items():
        if k not in html:
            raise RuntimeError(f"Template {TEMPLATE_PATH.name} missing placeholder {k}")
        html = html.replace(k, v)

    out_path.write_text(html, encoding="utf-8")
    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--captions", type=Path, required=True)
    ap.add_argument("--plate", type=Path, default=None)
    ap.add_argument("--bgm", type=Path, default=None)
    ap.add_argument("--video", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    out = build_overlay_review(args.manifest, args.captions, args.out, args.plate, args.bgm, args.video)
    print(f"overlay-review: WROTE {out}")


if __name__ == "__main__":
    main()
