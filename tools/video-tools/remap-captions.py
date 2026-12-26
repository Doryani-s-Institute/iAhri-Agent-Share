"""Map source captions through the measured edit timeline and export ASS and SRT."""

import argparse
import json
import math
from pathlib import Path
import re


TOOLS = Path(__file__).resolve().parent
STYLE_PATH = TOOLS / "subtitle-style.json"


def load_subtitle_style():
    return json.loads(STYLE_PATH.read_text(encoding="utf-8-sig"))


def build_ass_header(style):
    res = style["reference_resolution"]
    zh = style["zh"]
    bold_flag = -1 if zh["bold"] else 0
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {res['width']}
PlayResY: {res['height']}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: {style['style_name']},{style['font_family']},{zh['font_size']},{zh['color_ass']},{zh['color_ass']},{style['outline_color_ass']},{style['back_color_ass']},{bold_flag},0,0,0,100,100,0,0,1,{zh['outline']},{zh['shadow']},{style['alignment']},{style['margin_l']},{style['margin_r']},{style['margin_v']},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def en_override_tag(style):
    en = style["en"]
    bold_flag = 1 if en["bold"] else 0
    return (
        f"\\N{{\\fs{en['font_size']}\\b{bold_flag}\\c{en['color_ass']}&"
        f"\\bord{en['outline']}\\shad{en['shadow']}}}"
    )


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def source_rows(document):
    if "segments" in document:
        return [
            {"id": f"W{row['id'] + 1:03d}", "t0": row["start"], "t1": row["end"],
             "zh": row["text"].strip(), "words": row.get("words", [])}
            for row in document["segments"] if row["text"].strip()
        ]
    return [
        {"id": f"C{index:03d}", **row}
        for index, row in enumerate(document["captions"], 1)
    ]


def intersection(start, end, piece):
    return max(0, min(end, piece[1]) - max(start, piece[0]))


def split_words(words):
    start = 0
    while start < len(words):
        stop = start + 1
        line = words[start]["word"]
        while stop < len(words) and len((line + words[stop]["word"]).strip()) <= 18:
            line += words[stop]["word"]
            stop += 1
        if stop < len(words):
            for boundary in range(stop - 1, start, -1):
                if words[boundary - 1]["word"].rstrip().endswith(tuple("。？！；，,.?!;")):
                    stop = boundary
                    break
        yield words[start:stop]
        start = stop


def remap(rows, pieces, offset):
    captions = []
    review = []
    previous_end = 0
    seen_ids = set()
    for row in rows:
        start, end = row["t0"] + offset, row["t1"] + offset
        row_id = row["id"]
        if row_id in seen_ids or not (math.isfinite(start) and math.isfinite(end) and start < end):
            raise ValueError(f"Invalid source caption ID or times: {row_id}")
        seen_ids.add(row_id)
        spans = [piece for piece in pieces if intersection(start, end, piece)]
        if not spans:
            continue
        zh = row["zh"].strip()
        en = row.get("en", "").strip()
        words = row.get("words", [])
        words_match = words and re.sub(r"\s+", "", "".join(word["word"] for word in words)) == re.sub(r"\s+", "", zh)
        was_clipped = len(spans) != 1 or start < spans[0][0] or end > spans[0][1]
        groups = []
        reasons = []
        if was_clipped:
            reasons.append("crosses_cut")
        if was_clipped and words_match and not en:
            words_by_piece = {piece: [] for piece in spans}
            for word in words:
                word_start, word_end = word["start"] + offset, word["end"] + offset
                piece = max(spans, key=lambda span: intersection(word_start, word_end, span))
                if intersection(word_start, word_end, piece):
                    words_by_piece[piece].append(word)
            for piece, kept_words in words_by_piece.items():
                for group in split_words(kept_words):
                    groups.append((group[0]["start"] + offset, group[-1]["end"] + offset,
                                   "".join(word["word"] for word in group).strip(), "", piece))
        elif not was_clipped and len(zh) > 18 and words_match and not en:
            for group in split_words(words):
                groups.append((group[0]["start"] + offset, group[-1]["end"] + offset,
                               "".join(word["word"] for word in group).strip(), "", spans[0]))
        else:
            piece = max(spans, key=lambda span: intersection(start, end, span))
            groups.append((start, end, zh, en, piece))
            if was_clipped:
                reasons.append("text_needs_cut_review")

        mapped_ids = []
        for index, (line_start, line_end, line_zh, line_en, piece) in enumerate(groups, 1):
            if len(line_zh) > 18 or len(line_en) > 60:
                reasons.append("line_needs_split")
            left, right, output_start = piece
            # ASS uses hundredths. Keep all formats inside the same kept frame interval.
            earliest = math.ceil(100 * output_start - 1e-7)
            latest = math.floor(100 * (output_start + right - left) + 1e-7)
            out_start = max(previous_end, earliest, round(100 * (max(left, line_start) - left + output_start)))
            out_end = min(latest, round(100 * (min(right, line_end) - left + output_start)))
            if not line_zh or out_end <= out_start:
                reasons.append("no_displayable_caption_interval")
                continue
            caption_id = row_id if len(groups) == 1 else f"{row_id}-{index:02d}"
            mapped_ids.append(caption_id)
            captions.append({"id": caption_id, "source_id": row_id, "t0": out_start / 100,
                             "t1": out_end / 100, "zh": line_zh, "en": line_en})
            previous_end = out_end
        if reasons:
            review.append({"source_id": row_id, "source_start": row["t0"], "source_end": row["t1"],
                           "caption_ids": mapped_ids, "reasons": list(dict.fromkeys(reasons))})
    return captions, review


def clock(seconds, srt=False):
    ticks = round(seconds * (1000 if srt else 100))
    whole, fraction = divmod(ticks, 1000 if srt else 100)
    minutes, sec = divmod(whole, 60)
    hours, minutes = divmod(minutes, 60)
    if srt:
        return f"{hours:02d}:{minutes:02d}:{sec:02d},{fraction:03d}"
    return f"{hours}:{minutes:02d}:{sec:02d}.{fraction:02d}"


def ass_text(text):
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def align_captions_to_rms(
    captions: list,
    rms_data: dict,
    speech_db: float = -36.0,
    lead_pad: float = 0.04,
    tail_pad: float = 0.12,
    max_shift: float = 0.60,
) -> dict:
    """Tighten caption t0/t1 to actual speech energy onset/offset using 10 ms RMS envelope."""
    db = rms_data.get("db") or []
    if not db or not captions:
        return {"aligned_count": 0, "avg_shift_ms": 0.0, "max_shift_ms": 0.0}
    hop_s = float(rms_data.get("hop_ms", 10)) / 1000.0
    total_dur = float(rms_data.get("duration", len(db) * hop_s))
    n = len(db)

    def idx_of(t: float) -> int:
        return max(0, min(n - 1, int(round(t / hop_s))))

    def is_speech(k: int) -> bool:
        return db[k] > speech_db

    aligned_count = 0
    shifts_ms = []

    for i, row in enumerate(captions):
        orig_t0 = float(row["t0"])
        orig_t1 = float(row["t1"])
        min_bound = float(captions[i - 1]["t1"]) if i > 0 else 0.0
        max_bound = float(captions[i + 1]["t0"]) if i + 1 < len(captions) else total_dur
        if max_bound < orig_t1:
            max_bound = orig_t1

        new_t0 = orig_t0
        new_t1 = orig_t1

        # 1. Start alignment
        i0 = idx_of(orig_t0)
        if not is_speech(i0):
            # Trim leading silence dead-air
            scan_end = idx_of(min(orig_t0 + max_shift, orig_t1 - 0.25))
            for k in range(i0, scan_end):
                if is_speech(k) and (k + 1 >= n or is_speech(k + 1)):
                    cand = max(orig_t0, k * hop_s - lead_pad)
                    if cand < orig_t1 - 0.20:
                        new_t0 = cand
                    break
        else:
            # Speech already active at t0: pull slightly earlier to true onset (bounded)
            scan_start = idx_of(max(min_bound, orig_t0 - min(0.18, max_shift)))
            onset_k = i0
            for k in range(i0, scan_start - 1, -1):
                if not is_speech(k):
                    onset_k = k + 1
                    break
                onset_k = k
            cand = max(min_bound, onset_k * hop_s - lead_pad)
            if cand < orig_t0:
                new_t0 = cand

        # 2. End alignment
        i1 = idx_of(orig_t1)
        if not is_speech(i1):
            # Trim excessive trailing silence
            scan_start = idx_of(max(new_t0 + 0.25, orig_t1 - max_shift))
            last_speech_k = None
            for k in range(i1, scan_start - 1, -1):
                if is_speech(k) and (k == 0 or is_speech(k - 1)):
                    last_speech_k = k
                    break
            if last_speech_k is not None:
                speech_end_t = (last_speech_k + 1) * hop_s
                if orig_t1 - speech_end_t > tail_pad + 0.08:
                    new_t1 = min(orig_t1, speech_end_t + tail_pad)
        else:
            # Speech still active at t1: extend slightly so caption does not vanish mid-word
            scan_end = idx_of(min(max_bound, orig_t1 + min(0.22, max_shift)))
            offset_k = i1
            for k in range(i1, scan_end + 1):
                if not is_speech(k):
                    offset_k = k
                    break
                offset_k = k
            cand = min(max_bound, offset_k * hop_s + 0.06)
            if cand > orig_t1:
                new_t1 = cand

        new_t0 = round(max(min_bound, new_t0), 2)
        new_t1 = round(min(max_bound, new_t1), 2)
        if new_t1 - new_t0 < 0.20:
            new_t0, new_t1 = orig_t0, orig_t1

        shift = max(abs(new_t0 - orig_t0), abs(new_t1 - orig_t1)) * 1000.0
        if shift >= 5.0:
            aligned_count += 1
            shifts_ms.append(shift)
            row["t0"] = new_t0
            row["t1"] = new_t1

    return {
        "aligned_count": aligned_count,
        "total_captions": len(captions),
        "speech_db": speech_db,
        "avg_shift_ms": round(sum(shifts_ms) / len(shifts_ms), 1) if shifts_ms else 0.0,
        "max_shift_ms": round(max(shifts_ms), 1) if shifts_ms else 0.0,
    }


def export(args):
    style = load_subtitle_style()
    source = read_json(args.source)
    rows = source_rows(source)
    if args.direct_export:
        captions = []
        review = []
        previous_end = 0.0
        seen_ids = set()
        for row in rows:
            row_id = row["id"]
            start, end = float(row["t0"]), float(row["t1"])
            if row_id in seen_ids or not (math.isfinite(start) and math.isfinite(end) and previous_end - 1e-6 <= start < end):
                raise ValueError(f"Invalid caption ID or timeline order: {row_id}")
            seen_ids.add(row_id)
            previous_end = end
            captions.append({
                "id": row_id,
                "source_id": row.get("source_id", row_id),
                "t0": round(start, 2),
                "t1": round(end, 2),
                "zh": row["zh"].strip(),
                "en": row.get("en", "").strip(),
            })
    else:
        if not args.timeline:
            raise ValueError("--timeline is required unless --direct-export is set")
        timeline = read_json(args.timeline)
        if timeline["schema_version"] != 1:
            raise ValueError("Unsupported timeline map format")
        clips = [clip for clip in timeline["clips"] if clip["role"] == "body"]
        clip = clips[args.body_index]
        rate = timeline["fps"]
        pieces = [
            tuple(piece[key] / rate for key in ("start_frame", "end_frame", "output_start_frame"))
            for piece in clip["keep"]
        ]
        offset = 0
        if args.clock == "audio":
            if clip["audio_start_seconds"] is None:
                raise ValueError("The body clip has no known audio start time; use --clock video for video-clock captions")
            offset = clip["audio_start_seconds"] - clip["video_start_seconds"]
        captions, review = remap(rows, pieces, offset)

    align_stats = None
    if args.align_audio or args.align_rms:
        from roughcut_rms import load_or_compute_rms
        rms_data = load_or_compute_rms(audio_path=args.align_audio, rms_json_path=args.align_rms)
        align_stats = align_captions_to_rms(
            captions,
            rms_data,
            speech_db=args.speech_db,
            lead_pad=args.lead_pad,
            tail_pad=args.tail_pad,
            max_shift=args.max_shift,
        )

    missing_en = [row["id"] for row in captions if not row.get("en", "").strip()]
    max_zh = style["zh"]["max_chars"]
    max_en = style["en"]["max_chars"]
    over_zh = [row["id"] for row in captions if len(row["zh"]) > max_zh]
    over_en = [row["id"] for row in captions if len(row.get("en", "")) > max_en]
    if args.require_bilingual:
        if missing_en:
            raise ValueError(f"Missing English captions ({len(missing_en)}/{len(captions)}): {', '.join(missing_en[:5])}")
        if over_zh:
            raise ValueError(f"Chinese captions exceed {max_zh} chars: {', '.join(over_zh[:5])}")
        if over_en:
            raise ValueError(f"English captions exceed {max_en} chars: {', '.join(over_en[:5])}")
    elif missing_en:
        print(f"[WARN] {len(missing_en)}/{len(captions)} captions have empty English lines; translate and re-export with --require-bilingual before review.")

    style_name = style["style_name"]
    en_tag = en_override_tag(style)
    srt, ass = [], []
    for index, row in enumerate(captions, 1):
        srt.append("\n".join(filter(None, [
            str(index), f"{clock(row['t0'], True)} --> {clock(row['t1'], True)}", row["zh"], row["en"],
        ])))
        dialogue = ass_text(row["zh"])
        if row["en"]:
            dialogue += en_tag + ass_text(row["en"])
        ass.append(f"Dialogue: 0,{clock(row['t0'])},{clock(row['t1'])},{style_name},,0,0,0,,{dialogue}")

    caption_document = {"source_clock": args.clock, "body_index": args.body_index,
                        "style_template": STYLE_PATH.name,
                        "captions": captions, "cut_review": review}
    if align_stats is not None:
        caption_document["audio_alignment"] = align_stats
    files = {
        ".captions.json": json.dumps(caption_document, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        ".srt": "\n\n".join(srt) + ("\n" if srt else ""),
        ".ass": build_ass_header(style) + "\n".join(ass) + ("\n" if ass else ""),
    }
    if "segments" in source:
        heading = "# 原始口播自动转写底稿\n\n时间为录屏音轨时间，保留自动识别文字，待逐句核听。\n"
        transcript = [
            f"- {row['id']} `{clock(row['t0'], True)}–{clock(row['t1'], True)}` {row['zh']}"
            for row in rows
        ]
        files[".transcript.md"] = heading + "\n" + "\n".join(transcript) + "\n"

    for suffix in files:
        if Path(str(args.output_prefix) + suffix).exists():
            raise ValueError("Use a new caption output prefix")
    for suffix, content in files.items():
        with Path(str(args.output_prefix) + suffix).open("x", encoding="utf-8") as output:
            output.write(content)
    if align_stats is not None:
        print(
            f"{len(captions)} captions; {len(review)} source rows flagged for review; "
            f"aligned {align_stats['aligned_count']}/{align_stats['total_captions']} "
            f"(avg {align_stats['avg_shift_ms']} ms, max {align_stats['max_shift_ms']} ms)"
        )
    else:
        print(f"{len(captions)} captions; {len(review)} source rows flagged for review")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeline", type=Path)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    parser.add_argument("--clock", choices=("video", "audio"), default="video")
    parser.add_argument("--body-index", type=int, default=0)
    parser.add_argument("--direct-export", action="store_true", help="Export pre-aligned captions JSON directly using subtitle-style.json")
    parser.add_argument("--require-bilingual", action="store_true", help="Fail if any caption is missing English or exceeds char limits")
    parser.add_argument("--align-audio", type=Path, help="Rendered rough-cut audio/video path for 10 ms RMS speech-boundary alignment")
    parser.add_argument("--align-rms", type=Path, help="Precomputed rms-10ms.json for rendered rough-cut speech-boundary alignment")
    parser.add_argument("--speech-db", type=float, default=-36.0, help="Speech energy threshold in dBFS for --align-audio (default: -36.0)")
    parser.add_argument("--lead-pad", type=float, default=0.04, help="Seconds before speech onset for --align-audio (default: 0.04)")
    parser.add_argument("--tail-pad", type=float, default=0.12, help="Seconds after speech offset for --align-audio (default: 0.12)")
    parser.add_argument("--max-shift", type=float, default=0.60, help="Max inward silence trim shift in seconds for --align-audio (default: 0.60)")
    args = parser.parse_args()
    try:
        if args.body_index < 0:
            raise ValueError("Body index must be nonnegative")
        export(args)
    except (ValueError, TypeError, IndexError, KeyError, OSError) as error:
        parser.exit(1, f"Caption mapping: {error}\n")


if __name__ == "__main__":
    main()
