"""Shared FFmpeg, ffprobe, EBU R128 loudness, and 10 ms RMS envelope utilities for rough-cut tools."""

from __future__ import annotations

import array
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import wave

TOOLS_DIR = Path(__file__).resolve().parent
BUNDLED_FFMPEG_DIR = TOOLS_DIR / "ffmpeg" / "bin"


def resolve_tool(name: str) -> str:
    """Resolve bundled ffmpeg/ffprobe first, then fall back to PATH."""
    ext = ".exe" if sys.platform == "win32" else ""
    bundled = BUNDLED_FFMPEG_DIR / f"{name}{ext}"
    if bundled.is_file():
        return str(bundled)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"Cannot locate {name} in {BUNDLED_FFMPEG_DIR} or PATH")


def ffmpeg_exe() -> str:
    return resolve_tool("ffmpeg")


def ffprobe_exe() -> str:
    return resolve_tool("ffprobe")


def run_capture(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").splitlines()[-12:])
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd[:4])}\n{tail}")
    return proc


def parse_rational(value: str | None) -> float | None:
    if not value or value in ("0/0", "N/A"):
        return None
    if "/" in value:
        num, den = value.split("/", 1)
        try:
            d = float(den)
            return float(num) / d if d != 0 else None
        except ValueError:
            return None
    try:
        return float(value)
    except ValueError:
        return None


def probe_media(media_path: Path) -> dict:
    """Return structured video/audio stream metadata from ffprobe."""
    proc = run_capture([
        ffprobe_exe(),
        "-v", "error",
        "-show_format",
        "-show_streams",
        "-of", "json",
        str(media_path),
    ])
    raw = json.loads(proc.stdout)
    fmt = raw.get("format", {})
    streams = raw.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def _f(val):
        try:
            return float(val) if val is not None else None
        except (TypeError, ValueError):
            return None

    def _i(val):
        try:
            return int(val) if val is not None else None
        except (TypeError, ValueError):
            return None

    info = {
        "path": str(media_path),
        "size_bytes": media_path.stat().st_size if media_path.is_file() else _i(fmt.get("size")),
        "duration": _f(fmt.get("duration")),
        "bit_rate": _i(fmt.get("bit_rate")),
        "video": None,
        "audio": None,
    }
    if v_stream:
        r_fps = parse_rational(v_stream.get("r_frame_rate"))
        avg_fps = parse_rational(v_stream.get("avg_frame_rate"))
        info["video"] = {
            "codec": v_stream.get("codec_name"),
            "pix_fmt": v_stream.get("pix_fmt"),
            "width": _i(v_stream.get("width")),
            "height": _i(v_stream.get("height")),
            "r_fps": round(r_fps, 4) if r_fps is not None else None,
            "avg_fps": round(avg_fps, 4) if avg_fps is not None else None,
            "start_time": _f(v_stream.get("start_time")),
            "duration": _f(v_stream.get("duration")) or info["duration"],
            "bit_rate": _i(v_stream.get("bit_rate")),
            "nb_frames": _i(v_stream.get("nb_frames")),
        }
    if a_stream:
        info["audio"] = {
            "codec": a_stream.get("codec_name"),
            "sample_rate": _i(a_stream.get("sample_rate")),
            "channels": _i(a_stream.get("channels")),
            "channel_layout": a_stream.get("channel_layout"),
            "start_time": _f(a_stream.get("start_time")),
            "duration": _f(a_stream.get("duration")) or info["duration"],
            "bit_rate": _i(a_stream.get("bit_rate")),
        }
    return info


def measure_loudness(media_path: Path) -> dict:
    """Measure integrated LUFS, LRA, and True Peak via ffmpeg ebur128=peak=true."""
    proc = run_capture([
        ffmpeg_exe(),
        "-hide_banner",
        "-nostats",
        "-i", str(media_path),
        "-vn",
        "-filter_complex", "ebur128=peak=true",
        "-f", "null",
        "-",
    ])
    stderr = proc.stderr
    # Grab the Summary block at the end of ebur128 output
    idx = stderr.rfind("Summary:")
    summary = stderr[idx:] if idx != -1 else stderr

    def _match_float(pattern: str) -> float | None:
        m = re.search(pattern, summary)
        return float(m.group(1)) if m else None

    return {
        "input_i": _match_float(r"I:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS"),
        "input_lra": _match_float(r"LRA:\s*([-+]?\d+(?:\.\d+)?)\s*LU"),
        "input_tp": _match_float(r"Peak:\s*([-+]?\d+(?:\.\d+)?)\s*dBFS"),
    }


def extract_mono_wav(media_path: Path, wav_path: Path, sample_rate: int = 16000) -> Path:
    """Extract mono 16-bit PCM WAV for fast 10 ms RMS analysis."""
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    run_capture([
        ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-i", str(media_path),
        "-vn",
        "-ac", "1",
        "-ar", str(sample_rate),
        "-c:a", "pcm_s16le",
        str(wav_path),
    ])
    return wav_path


def compute_rms_from_wav(wav_path: Path, hop_ms: int = 10, win_ms: int = 20) -> dict:
    """Compute sliding-window RMS dBFS envelope directly from mono 16-bit WAV (pure stdlib)."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        if sampwidth != 2:
            raise ValueError(f"Expected 16-bit PCM WAV, got {sampwidth * 8}-bit")
        raw = wf.readframes(nframes)

    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if channels > 1:
        # Downmix by taking channel 0 or averaging; prefer mono WAV from extract_mono_wav
        mono = array.array("h", (
            int(sum(samples[i:i + channels]) / channels)
            for i in range(0, len(samples), channels)
        ))
        samples = mono

    hop = max(1, int(round(sr * hop_ms / 1000.0)))
    win_hops = max(1, int(round(win_ms / hop_ms)))
    n_samples = len(samples)
    duration = n_samples / float(sr) if sr else 0.0

    # Compute mean-square per hop in a single pass
    hop_msq: list[float] = []
    for start in range(0, n_samples, hop):
        end = min(n_samples, start + hop)
        chunk = samples[start:end]
        if not chunk:
            break
        acc = 0.0
        for v in chunk:
            acc += v * v
        hop_msq.append(acc / len(chunk))

    norm = 32768.0 * 32768.0
    db_values: list[float] = []
    n_hops = len(hop_msq)
    for i in range(n_hops):
        j = min(n_hops, i + win_hops)
        mean_sq = sum(hop_msq[i:j]) / (j - i)
        if mean_sq <= 1e-12:
            db = -90.0
        else:
            db = max(-90.0, 10.0 * math.log10(mean_sq / norm))
        db_values.append(round(db, 1))

    return {
        "schema_version": 1,
        "sample_rate": sr,
        "hop_ms": hop_ms,
        "win_ms": win_ms,
        "duration": round(duration, 4),
        "db": db_values,
    }


def load_or_compute_rms(
    audio_path: Path | None = None,
    rms_json_path: Path | None = None,
    hop_ms: int = 10,
    win_ms: int = 20,
) -> dict:
    """Load cached rms-10ms.json or compute it from WAV/media file."""
    if rms_json_path is not None:
        return json.loads(rms_json_path.read_text(encoding="utf-8-sig"))
    if audio_path is None:
        raise ValueError("Either audio_path or rms_json_path must be provided")
    if audio_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio_path), "rb") as wf:
                if wf.getsampwidth() == 2 and wf.getnchannels() == 1:
                    return compute_rms_from_wav(audio_path, hop_ms=hop_ms, win_ms=win_ms)
        except wave.Error:
            pass
    with tempfile.TemporaryDirectory(prefix="roughcut-rms-") as tmp:
        wav_path = Path(tmp) / "mono16k.wav"
        extract_mono_wav(audio_path, wav_path, sample_rate=16000)
        return compute_rms_from_wav(wav_path, hop_ms=hop_ms, win_ms=win_ms)


def find_silences(
    rms_data: dict,
    silence_db: float = -38.0,
    min_duration: float = 0.45,
) -> list[dict]:
    """Detect contiguous silence intervals below silence_db and locate each interior valley."""
    db = rms_data["db"]
    hop_s = rms_data["hop_ms"] / 1000.0
    silences: list[dict] = []
    n = len(db)
    i = 0
    while i < n:
        if db[i] <= silence_db:
            j = i + 1
            while j < n and db[j] <= silence_db:
                j += 1
            dur = (j - i) * hop_s
            if dur >= min_duration:
                # Find lowest-dB point (tie-break closest to interval midpoint)
                mid = (i + j - 1) / 2.0
                best_k = min(range(i, j), key=lambda k: (db[k], abs(k - mid)))
                silences.append({
                    "start": round(i * hop_s, 3),
                    "end": round(j * hop_s, 3),
                    "duration": round(dur, 3),
                    "valley_t": round((best_k + 0.5) * hop_s, 3),
                    "valley_db": db[best_k],
                })
            i = j
        else:
            i += 1
    return silences


def db_at(rms_data: dict, t_seconds: float) -> float:
    db = rms_data["db"]
    if not db:
        return -90.0
    hop_s = rms_data["hop_ms"] / 1000.0
    idx = int(round(t_seconds / hop_s))
    idx = max(0, min(len(db) - 1, idx))
    return db[idx]


def fmt_tc(seconds: float) -> str:
    """Format seconds as MM:SS.mmm."""
    seconds = max(0.0, float(seconds))
    mins, sec = divmod(seconds, 60.0)
    return f"{int(mins):02d}:{sec:06.3f}"
