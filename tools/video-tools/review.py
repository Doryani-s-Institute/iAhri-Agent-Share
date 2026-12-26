"""Prepare a local video review and collect an exported annotation snapshot."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote


TOOLS = Path(__file__).resolve().parent


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    with path.open("x", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")


def is_time(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def prepare(args):
    video = args.video.resolve(strict=True)
    source = args.captions.resolve(strict=True)
    target = args.out.resolve()
    edl_segments = None
    timeline_file = None
    if args.timeline:
        timeline_file = args.timeline.resolve(strict=True)
        tl_doc = read_json(timeline_file)
        tl_fps = float(tl_doc.get("fps", 30) or 30)
        body_clips = [c for c in tl_doc.get("clips", []) if c.get("role") == "body"] or tl_doc.get("clips", [])
        if not body_clips or not body_clips[0].get("keep"):
            raise ValueError("timeline.json 缺少有效的 keep 保留区间")
        edl_segments = [
            {
                "src0": round(k["start_frame"] / tl_fps, 6),
                "src1": round(k["end_frame"] / tl_fps, 6),
                "out0": round(k["output_start_frame"] / tl_fps, 6),
                "out1": round(k["output_end_frame"] / tl_fps, 6),
            }
            for k in body_clips[0]["keep"]
        ]
        duration = float(tl_doc["output_duration_seconds"])
    else:
        duration = float(subprocess.check_output([
            str(args.ffprobe), "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(video),
        ], text=True).strip())
    if not is_time(duration) or not duration:
        raise ValueError("视频时长无效")

    caption_snapshot = source.read_bytes()
    captions = json.loads(caption_snapshot.decode("utf-8-sig"))["captions"]
    if not isinstance(captions, list):
        raise ValueError("字幕列表格式无效")
    style = read_json(TOOLS / "subtitle-style.json")
    max_zh = style["zh"]["max_chars"]
    max_en = style["en"]["max_chars"]
    ids = set()
    previous_end = 0
    missing_en = []
    for index, row in enumerate(captions, 1):
        start, end = row["t0"], row["t1"]
        caption_id = row.get("id", f"C{index:03d}")
        if not isinstance(caption_id, str) or not caption_id.strip() or caption_id in ids:
            raise ValueError(f"第 {index} 条字幕的 ID 无效或重复")
        if not (is_time(start) and is_time(end) and previous_end <= start < end <= duration):
            raise ValueError(f"字幕 {caption_id} 的时间越界、重叠或乱序")
        if not isinstance(row["zh"], str) or not row["zh"].strip():
            raise ValueError(f"字幕 {caption_id} 缺少中文文本")
        en_text = row.get("en", "")
        if not isinstance(en_text, str):
            raise ValueError(f"字幕 {caption_id} 的英文文本无效")
        if not en_text.strip():
            missing_en.append(caption_id)
        if not args.allow_monolingual:
            if len(row["zh"].strip()) > max_zh:
                raise ValueError(f"字幕 {caption_id} 中文超过 {max_zh} 字上限（当前 {len(row['zh'].strip())} 字）")
            if len(en_text.strip()) > max_en:
                raise ValueError(f"字幕 {caption_id} 英文超过 {max_en} 字符上限（当前 {len(en_text.strip())} 字符）")
        row["id"] = caption_id
        ids.add(caption_id)
        previous_end = end
    if captions and missing_en and not args.allow_monolingual:
        sample = ", ".join(missing_en[:5])
        raise ValueError(
            f"缺少英文字幕（{len(missing_en)}/{len(captions)} 条为空，如 {sample}）；"
            "请补齐双语字幕后再生成审片页（纯单语调试需显式传 --allow-monolingual）"
        )

    if target.exists():
        raise ValueError("审片目录已存在，请为这次交审使用新目录")
    media = Path(os.path.relpath(video, target)).as_posix()
    project = {
        "title": args.title,
        "version": args.version,
        "video_sha256": sha(video),
        "captions_sha256": hashlib.sha256(caption_snapshot).hexdigest(),
        "duration": duration,
        "captions": captions,
    }
    if edl_segments:
        project["edl_mode"] = True
        project["edl_segments"] = edl_segments
        project["timeline_sha256"] = sha(timeline_file)
    identity = json.dumps(project, ensure_ascii=False, sort_keys=True).encode("utf-8")
    project["project_id"] = hashlib.sha256(identity).hexdigest()
    replacements = {
        "__REVIEW_PROJECT__": project,
        "__REVIEW_MEDIA__": quote(media),
        "__REVIEW_SUBTITLE_STYLE__": style,
    }
    template = (TOOLS / "review.html").read_text(encoding="utf-8")
    if any(template.count(marker) != 1 for marker in replacements):
        raise ValueError("审片页面模板缺少唯一的数据占位符")
    html = re.sub(r"__REVIEW_PROJECT__|__REVIEW_MEDIA__|__REVIEW_SUBTITLE_STYLE__", lambda match:
                  json.dumps(replacements[match[0]], ensure_ascii=True).replace("<", r"\u003c"),
                  template)
    target.mkdir(parents=True)
    extra_meta = {
        "video_path": media,
        "captions_path": Path(os.path.relpath(source, target)).as_posix(),
    }
    if timeline_file:
        extra_meta["timeline_path"] = Path(os.path.relpath(timeline_file, target)).as_posix()
    write_json(target / "project.json", project | extra_meta)
    (target / "index.html").write_text(html, encoding="utf-8")
    print(target / "index.html")


def collect(args):
    project_path = args.project.resolve(strict=True)
    project = read_json(project_path)
    snapshot = args.notes.read_bytes()
    exported = json.loads(snapshot.decode("utf-8-sig"))
    for field in ("project_id", "video_sha256", "captions_sha256"):
        if exported[field] != project[field]:
            raise ValueError("批注和项目版本不符")
    for kind in ("video", "captions"):
        if sha(project_path.parent / project[f"{kind}_path"]) != project[f"{kind}_sha256"]:
            raise ValueError(f"{kind} 文件已改动，请找回批注对应的版本")

    captions = {row["id"]: row for row in project["captions"]}
    duration = project["duration"]
    changes = []
    ids = set()
    notes = exported["notes"]
    if not isinstance(notes, list):
        raise ValueError("导出的批注列表格式无效")
    for note in notes:
        note_id, caption_id, message = note["id"], note["caption_id"], note["text"]
        start, end = note["start"], note["end"]
        if not isinstance(note_id, str) or not note_id or note_id in ids:
            raise ValueError("批注 ID 无效或重复")
        if not isinstance(message, str) or not message.strip():
            raise ValueError(f"批注 {note_id} 缺少文字")
        if caption_id is not None:
            if not isinstance(caption_id, str) or caption_id not in captions:
                raise ValueError(f"批注 {note_id} 的字幕 ID 不属于当前版本")
            caption = captions[caption_id]
            change = note | {"start": caption["t0"], "end": caption["t1"],
                             "zh": caption["zh"], "en": caption.get("en", "")}
        else:
            if not is_time(start) or start > duration:
                raise ValueError(f"批注 {note_id} 的起点无效")
            if end is not None and not (
                is_time(end) and start < end <= duration
            ):
                raise ValueError(f"批注 {note_id} 的区间无效")
            change = note
        changes.append(change)
        ids.add(note_id)
    changes.sort(key=lambda note: note["start"])
    args.out.mkdir(parents=True)
    (args.out / "annotations.json").write_bytes(snapshot)
    write_json(args.out / "changes.json", {
        "project_id": project["project_id"],
        "version": project["version"],
        "video": project["video_path"],
        "captions": project["captions_path"],
        "changes": changes,
    })
    print(args.out / "changes.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    new = commands.add_parser("prepare")
    new.add_argument("--video", type=Path, required=True)
    new.add_argument("--captions", type=Path, required=True)
    new.add_argument("--title", required=True)
    new.add_argument("--version", required=True)
    new.add_argument("--out", type=Path, required=True)
    new.add_argument("--ffprobe", type=Path, default=TOOLS / "ffmpeg/bin/ffprobe.exe")
    new.add_argument("--timeline", type=Path, default=None, help="可选：粗剪 timeline.json，启用零重编码 EDL 虚拟跳过预览模式")
    new.add_argument("--allow-monolingual", action="store_true", help="允许缺少英文字幕（仅用于早期纯单语草稿调试）")
    new.set_defaults(run=prepare)
    take = commands.add_parser("collect")
    take.add_argument("--project", type=Path, required=True)
    take.add_argument("--notes", type=Path, required=True)
    take.add_argument("--out", type=Path, required=True)
    take.set_defaults(run=collect)
    args = parser.parse_args()
    try:
        args.run(args)
    except (ValueError, TypeError, OSError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"审片工具：{error}\n")


if __name__ == "__main__":
    main()
