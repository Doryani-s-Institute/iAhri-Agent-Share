"""Audit and safely import known template media assets for the public framework.

Usage:
    python deploy/import_assets.py [--json] [--require-assets]
    python deploy/import_assets.py <source_dir> [--json] [--require-assets]

Safety guarantees:
- Only paths explicitly declared under ``templates/`` in ``templates/registry.json``
  are tracked.
- Never overwrites existing destination files (exclusive create ``O_EXCL``).
- Rejects path traversal, drive letters, NTFS ADS, Windows reserved names,
  symlinks, and Windows reparse points (junctions / mount points) across both
  source and destination paths.
- Strictly validates image files via Pillow (header + ``verify()`` + full
  ``load()`` + extension/format match) and video files via ISO BMFF header
  checks + ``ffprobe`` (container format + real non-attached-pic video stream
  + readable video packet).
- Precisely separates ``required_source`` (active template sources), ``preview``,
  and ``archive`` (historical non-reusable samples).
- Safely handles directory-type archive paths and non-media archive files:
  never copies arbitrary files inside directories and never creates placeholder
  files or directories.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import struct
import subprocess
import sys
from typing import Any

try:
    from PIL import Image, ImageFile
except ImportError:  # pragma: no cover - Pillow is expected in the project env
    Image = None  # type: ignore[assignment]
    ImageFile = None  # type: ignore[assignment]


TEMPLATE_PATH_FIELDS: tuple[str, ...] = (
    "source_path",
    "preview_path",
    "spec_path",
    "html_template_path",
    "outro_path",
)
REFERENCE_PATH_FIELDS: tuple[str, ...] = (
    "source_path",
    "preview_path",
)

IMAGE_EXT_TO_PIL_FORMATS: dict[str, set[str]] = {
    ".png": {"PNG"},
    ".jpg": {"JPEG"},
    ".jpeg": {"JPEG"},
    ".webp": {"WEBP"},
    ".gif": {"GIF"},
}

VIDEO_EXT_TO_FFPROBE_FORMATS: dict[str, set[str]] = {
    ".mp4": {"mp4"},
    ".mov": {"mov"},
}

STILL_IMAGE_CODECS: set[str] = {
    "png",
    "webp",
    "bmp",
    "tiff",
    "gif",
}

SHIPPED_NON_MEDIA_EXTS: set[str] = {
    ".json",
    ".html",
    ".htm",
    ".mjs",
    ".js",
    ".ps1",
    ".cmd",
    ".py",
    ".css",
    ".md",
    ".txt",
}

ISO_BMFF_TOP_BOXES: set[bytes] = {
    b"ftyp",
    b"moov",
    b"mdat",
    b"free",
    b"skip",
    b"wide",
    b"pnot",
    b"uuid",
    b"pdin",
    b"styp",
    b"meta",
}

WINDOWS_RESERVED_NAMES: set[str] = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

ROLE_ORDER: tuple[str, ...] = ("required_source", "preview", "archive")
ROLE_PRIORITY: dict[str, int] = {
    "required_source": 3,
    "preview": 2,
    "archive": 1,
}

MAX_IMAGE_BYTES: int = 64 * 1024 * 1024
MAX_VIDEO_BYTES: int = 512 * 1024 * 1024
MAX_IMAGE_PIXELS: int = 89_478_485
FFPROBE_TIMEOUT_SECONDS: int = 30


class AssetValidationError(Exception):
    """Structured rejection reason for an unsafe or invalid asset."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass
class AssetReference:
    """Single reference to a path inside templates/registry.json."""

    entry_id: str
    entry_name: str
    section: str
    field: str
    status: str
    reusable: bool
    default_for_category: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.entry_id,
            "name": self.entry_name,
            "section": self.section,
            "field": self.field,
            "status": self.status,
            "reusable": self.reusable,
            "default_for_category": self.default_for_category,
        }


@dataclass
class TrackedAsset:
    """Deduplicated template asset entry derived from registry.json."""

    rel_path: str
    role: str
    kind: str  # "image" | "video" | "non_media_file" | "directory" | "unsupported_file"
    importable: bool
    declared_directory: bool = False
    references: list[AssetReference] = field(default_factory=list)

    @property
    def suffix(self) -> str:
        return PurePosixPath(self.rel_path).suffix.lower()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": f"{self.rel_path}/" if self.declared_directory else self.rel_path,
            "role": self.role,
            "kind": self.kind,
            "importable": self.importable,
            "references": [ref.to_dict() for ref in self.references],
        }


def is_reparse_point_or_symlink(path: Path) -> bool:
    """Return True if path exists as a symlink, Windows junction, or reparse point."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False

    if stat.S_ISLNK(st.st_mode):
        return True

    if hasattr(os.path, "isjunction"):
        try:
            if os.path.isjunction(path):
                return True
        except OSError:
            pass

    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    if getattr(st, "st_file_attributes", 0) & reparse_flag:
        return True

    return False


def assert_no_reparse_points(base: Path, rel_parts: tuple[str, ...], *, side: str) -> None:
    """Verify base and every existing component along rel_parts has no reparse point."""
    reason = f"{side}_reparse_point"
    if is_reparse_point_or_symlink(base):
        raise AssetValidationError(
            reason,
            f"{side} root is a symlink or reparse point: {base}",
        )
    cur = base
    for part in rel_parts:
        cur = cur / part
        if os.path.lexists(cur):
            if is_reparse_point_or_symlink(cur):
                raise AssetValidationError(
                    reason,
                    f"{side} path component is a symlink or reparse point: {cur}",
                )
        else:
            break


def _has_suspicious_path_syntax(raw_path: str) -> bool:
    if not isinstance(raw_path, str):
        return True
    if not raw_path or raw_path != raw_path.strip():
        return True
    if any(ord(ch) < 32 for ch in raw_path):
        return True
    if "\\" in raw_path or ":" in raw_path or raw_path.startswith("/") or "//" in raw_path:
        return True
    trimmed = raw_path[:-1] if raw_path.endswith("/") else raw_path
    if not trimmed:
        return True
    for part in trimmed.split("/"):
        if part in {"", ".", ".."}:
            return True
        if part.endswith(".") or part.endswith(" "):
            return True
        if part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
            return True
    return False


def validate_template_relpath(raw_path: str) -> tuple[str, bool]:
    """Validate and normalize a registry path strictly beneath ``templates/``.

    Returns ``(normalized_rel_path, declared_directory)`` where
    ``normalized_rel_path`` uses forward slashes and has no trailing slash.
    """
    if not isinstance(raw_path, str) or not raw_path or raw_path != raw_path.strip():
        raise AssetValidationError("invalid_registry_path", f"Empty or whitespace-padded path: {raw_path!r}")
    if any(ord(ch) < 32 for ch in raw_path):
        raise AssetValidationError("invalid_registry_path", f"Control character in path: {raw_path!r}")
    if "\\" in raw_path:
        raise AssetValidationError("invalid_registry_path", f"Backslash is not allowed in registry path: {raw_path!r}")
    if ":" in raw_path:
        raise AssetValidationError("invalid_registry_path", f"Drive letter or ADS colon is not allowed: {raw_path!r}")
    if raw_path.startswith("/"):
        raise AssetValidationError("path_traversal", f"Absolute path is not allowed: {raw_path!r}")
    if "//" in raw_path:
        raise AssetValidationError("invalid_registry_path", f"Empty path segment is not allowed: {raw_path!r}")

    declared_directory = raw_path.endswith("/")
    trimmed = raw_path[:-1] if declared_directory else raw_path
    if not trimmed:
        raise AssetValidationError("invalid_registry_path", f"Empty path after trimming slash: {raw_path!r}")

    parts = trimmed.split("/")
    for part in parts:
        if part in {"", ".", ".."}:
            raise AssetValidationError("path_traversal", f"Disallowed path segment {part!r} in {raw_path!r}")
        if part.endswith(".") or part.endswith(" "):
            raise AssetValidationError(
                "invalid_registry_path",
                f"Trailing dot/space in path segment {part!r}: {raw_path!r}",
            )
        if part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
            raise AssetValidationError(
                "reserved_windows_name",
                f"Windows reserved device name in path: {raw_path!r}",
            )

    if parts[0] != "templates" or len(parts) < 2:
        raise AssetValidationError(
            "path_outside_templates",
            f"Asset path must stay under templates/: {raw_path!r}",
        )

    return "/".join(parts), declared_directory


def _is_shipped_non_asset_path(raw_path: str, section: str) -> bool:
    """Return True if raw_path is a safe framework-shipped code/config file."""
    if section != "templates":
        return False
    if _has_suspicious_path_syntax(raw_path) or raw_path.endswith("/"):
        return False
    if raw_path.startswith("templates/archive/"):
        return False
    suffix = PurePosixPath(raw_path).suffix.lower()
    if suffix in IMAGE_EXT_TO_PIL_FORMATS or suffix in VIDEO_EXT_TO_FFPROBE_FORMATS:
        return False
    if suffix in SHIPPED_NON_MEDIA_EXTS and (
        raw_path.startswith("tools/") or raw_path.startswith("templates/")
    ):
        return True
    return False


def _classify_kind(norm_path: str, declared_directory: bool) -> tuple[str, bool]:
    suffix = PurePosixPath(norm_path).suffix.lower()
    is_archive_path = norm_path.startswith("templates/archive/")
    if declared_directory or (is_archive_path and suffix == ""):
        return "directory", False
    if suffix in IMAGE_EXT_TO_PIL_FORMATS:
        return "image", True
    if suffix in VIDEO_EXT_TO_FFPROBE_FORMATS:
        return "video", True
    if is_archive_path:
        return "non_media_file", False
    return "unsupported_file", False


def _classify_role(section: str, norm_path: str, field_name: str, row: dict[str, Any]) -> str:
    if section == "reference_samples" or norm_path.startswith("templates/archive/"):
        return "archive"
    reusable = bool(row.get("reusable", True))
    status = str(row.get("status", "active")).strip().lower()
    if field_name in {"source_path", "outro_path"} and reusable and status == "active":
        return "required_source"
    return "preview"


def load_registry(registry_path: Path) -> dict[str, Any]:
    """Load templates/registry.json using UTF-8 (with optional BOM)."""
    if not registry_path.is_file():
        raise FileNotFoundError(f"Registry file not found: {registry_path}")
    raw = registry_path.read_text(encoding="utf-8-sig")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Registry root must be a JSON object")
    return data


def collect_registry_assets(
    registry: dict[str, Any],
) -> tuple[list[TrackedAsset], list[dict[str, Any]]]:
    """Extract all tracked template assets and any invalid registry entries."""
    by_path: dict[str, TrackedAsset] = {}
    invalid_entries: list[dict[str, Any]] = []

    sections: list[tuple[str, tuple[str, ...]]] = [
        ("templates", TEMPLATE_PATH_FIELDS),
        ("reference_samples", REFERENCE_PATH_FIELDS),
    ]

    for section, fields in sections:
        rows = registry.get(section)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            entry_id = str(row.get("id", ""))
            entry_name = str(row.get("name", ""))
            status = str(row.get("status", "reference" if section == "reference_samples" else "active"))
            reusable = bool(row.get("reusable", section == "templates"))
            default_for_cat = bool(row.get("default_for_category", False))

            entries = [(field, row.get(field)) for field in fields]
            for field in ("additional_previews", "required_assets"):
                if field in row:
                    if not isinstance(row[field], list):
                        raise ValueError(f"{field} must be an array")
                    entries.extend((field, value) for value in row[field])
            for field_name, raw_val in entries:
                if raw_val is None or raw_val == "":
                    continue
                if not isinstance(raw_val, str):
                    invalid_entries.append(
                        {
                            "id": entry_id,
                            "section": section,
                            "field": field_name,
                            "raw_path": repr(raw_val),
                            "reason": "invalid_registry_path",
                            "message": "Registry path value must be a string.",
                        }
                    )
                    continue
                if _is_shipped_non_asset_path(raw_val, section):
                    continue
                try:
                    norm_path, declared_dir = validate_template_relpath(raw_val)
                except AssetValidationError as exc:
                    invalid_entries.append(
                        {
                            "id": entry_id,
                            "section": section,
                            "field": field_name,
                            "raw_path": raw_val,
                            "reason": exc.reason,
                            "message": exc.message,
                        }
                    )
                    continue

                role = _classify_role(section, norm_path, field_name, row)
                kind, importable = _classify_kind(norm_path, declared_dir)
                ref = AssetReference(
                    entry_id=entry_id,
                    entry_name=entry_name,
                    section=section,
                    field=field_name,
                    status=status,
                    reusable=reusable,
                    default_for_category=default_for_cat,
                )

                existing = by_path.get(norm_path)
                if existing is None:
                    by_path[norm_path] = TrackedAsset(
                        rel_path=norm_path,
                        role=role,
                        kind=kind,
                        importable=importable,
                        declared_directory=declared_dir,
                        references=[ref],
                    )
                else:
                    existing.references.append(ref)
                    if ROLE_PRIORITY[role] > ROLE_PRIORITY[existing.role]:
                        existing.role = role
                    if declared_dir:
                        existing.declared_directory = True
                        if existing.kind != "directory":
                            existing.kind = "directory"
                            existing.importable = False

    assets = sorted(by_path.values(), key=lambda item: (ROLE_ORDER.index(item.role), item.rel_path))
    return assets, invalid_entries


def _check_image_magic(header: bytes, expected_ext: str) -> bool:
    if expected_ext == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if expected_ext in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if expected_ext == ".webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if expected_ext == ".gif":
        return header.startswith(b"GIF87a") or header.startswith(b"GIF89a")
    return False


def validate_image_file(path: Path, expected_ext: str) -> dict[str, Any]:
    """Strictly validate an image file using magic bytes and Pillow."""
    ext = expected_ext.lower()
    expected_formats = IMAGE_EXT_TO_PIL_FORMATS.get(ext)
    if not expected_formats:
        raise AssetValidationError("unsupported_format", f"Unsupported image extension: {ext}")

    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise AssetValidationError("not_regular_file", f"Image path is not a regular file: {path}")
    if st.st_size == 0:
        raise AssetValidationError("empty_file", f"Image file is empty (0 bytes): {path}")
    if st.st_size > MAX_IMAGE_BYTES:
        raise AssetValidationError(
            "file_too_large",
            f"Image file exceeds {MAX_IMAGE_BYTES} bytes ({st.st_size} bytes): {path}",
        )

    with path.open("rb") as fh:
        header = fh.read(16)
    if not _check_image_magic(header, ext):
        # Differentiate format mismatch (e.g. JPEG renamed .png) vs corrupt/non-image
        for other_ext in IMAGE_EXT_TO_PIL_FORMATS:
            if other_ext != ext and _check_image_magic(header, other_ext):
                raise AssetValidationError(
                    "image_format_mismatch",
                    f"Image header matches {other_ext} instead of expected {ext}: {path.name}",
                )
        raise AssetValidationError(
            "invalid_image",
            f"Image file does not have a valid {ext} magic header: {path.name}",
        )

    if Image is None or ImageFile is None:
        raise AssetValidationError("pillow_unavailable", "Pillow (PIL) is required to validate image files.")

    bomb_err = getattr(Image, "DecompressionBombError", ValueError)
    unidentified_err = getattr(Image, "UnidentifiedImageError", OSError)

    prev_truncated = ImageFile.LOAD_TRUNCATED_IMAGES
    try:
        ImageFile.LOAD_TRUNCATED_IMAGES = False

        # Pass 1: header & structural verification
        with Image.open(path) as img:
            detected_format = (img.format or "").upper()
            if detected_format not in expected_formats:
                raise AssetValidationError(
                    "image_format_mismatch",
                    f"Image format {detected_format!r} does not match expected {sorted(expected_formats)} for {path.name}",
                )
            width, height = img.size
            if width <= 0 or height <= 0:
                raise AssetValidationError("invalid_image", f"Image has non-positive dimensions: {width}x{height}")
            if width * height > MAX_IMAGE_PIXELS:
                raise AssetValidationError(
                    "invalid_image",
                    f"Image pixel count {width * height} exceeds limit {MAX_IMAGE_PIXELS}",
                )
            img.verify()

        # Pass 2: full pixel decode (catches truncated payloads that survive verify())
        with Image.open(path) as img2:
            detected_format2 = (img2.format or "").upper()
            if detected_format2 not in expected_formats:
                raise AssetValidationError(
                    "image_format_mismatch",
                    f"Image format {detected_format2!r} does not match expected {sorted(expected_formats)}",
                )
            img2.load()
            width, height = img2.size
            mode = img2.mode
    except AssetValidationError:
        raise
    except (OSError, SyntaxError, ValueError, EOFError, bomb_err, unidentified_err) as exc:
        raise AssetValidationError("invalid_image", f"Corrupt or unreadable image ({type(exc).__name__}: {exc})") from exc
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = prev_truncated

    return {
        "format": detected_format2,
        "width": width,
        "height": height,
        "mode": mode,
        "bytes": st.st_size,
    }


def _check_iso_bmff_header(path: Path, file_size: int, expected_ext: str) -> None:
    if file_size < 16:
        raise AssetValidationError("invalid_video_container", f"Video file too small ({file_size} bytes): {path.name}")
    with path.open("rb") as fh:
        header = fh.read(16)
    if len(header) < 8:
        raise AssetValidationError("invalid_video_container", f"Unable to read video header: {path.name}")
    box_size, box_type = struct.unpack(">I4s", header[:8])
    if box_type not in ISO_BMFF_TOP_BOXES:
        raise AssetValidationError(
            "invalid_video_container",
            f"Not a valid ISO BMFF ({expected_ext}) container header: {path.name}",
        )
    if box_size == 1:
        if len(header) < 16:
            raise AssetValidationError("invalid_video_container", f"Truncated 64-bit box header: {path.name}")
        (ext_size,) = struct.unpack(">Q", header[8:16])
        if ext_size < 16 or ext_size > file_size:
            raise AssetValidationError("invalid_video_container", f"Invalid 64-bit box size {ext_size}: {path.name}")
    elif box_size == 0:
        pass
    else:
        if box_size < 8 or box_size > file_size:
            raise AssetValidationError(
                "invalid_video_container",
                f"Invalid container box size {box_size} for file size {file_size}: {path.name}",
            )
    if expected_ext == ".mp4" and box_type == b"ftyp":
        if box_size != 0 and box_size < 16:
            raise AssetValidationError("invalid_video_container", f"Truncated ftyp box in MP4: {path.name}")


def find_ffprobe(root: Path, explicit_ffprobe: Path | str | None = None) -> Path | None:
    """Locate ffprobe, using an explicit override or the project FFmpeg installation."""
    if explicit_ffprobe is not None:
        candidate = Path(explicit_ffprobe)
        return candidate if candidate.is_file() else None

    candidate = root / "tools/video-tools/ffmpeg/bin/ffprobe.exe"
    if candidate.is_file() and not is_reparse_point_or_symlink(candidate):
        return candidate
    return None


def _run_ffprobe_json(ffprobe_path: Path, args: list[str]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [str(ffprobe_path), "-protocol_whitelist", "file", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=FFPROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssetValidationError("invalid_video", f"ffprobe timed out after {FFPROBE_TIMEOUT_SECONDS}s") from exc
    except OSError as exc:
        raise AssetValidationError("ffprobe_unavailable", f"Failed to execute ffprobe: {exc}") from exc

    if proc.returncode != 0:
        err_text = (proc.stderr or "").strip().splitlines()
        detail = err_text[-1] if err_text else f"exit code {proc.returncode}"
        raise AssetValidationError("invalid_video", f"ffprobe rejected video: {detail}")

    try:
        payload = json.loads(proc.stdout or "")
    except json.JSONDecodeError as exc:
        raise AssetValidationError("invalid_video", f"ffprobe returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise AssetValidationError("invalid_video", "ffprobe returned non-object JSON payload")
    return payload


def _parse_positive_float(val: Any) -> float | None:
    if val is None or val == "" or str(val).upper() == "N/A":
        return None
    try:
        parsed = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0.0:
        return None
    return parsed


def validate_video_file(path: Path, expected_ext: str, ffprobe_path: Path | None) -> dict[str, Any]:
    """Strictly validate a video file using ISO BMFF container checks and ffprobe."""
    ext = expected_ext.lower()
    expected_formats = VIDEO_EXT_TO_FFPROBE_FORMATS.get(ext)
    if not expected_formats:
        raise AssetValidationError("unsupported_format", f"Unsupported video extension: {ext}")

    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise AssetValidationError("not_regular_file", f"Video path is not a regular file: {path}")
    if st.st_size == 0:
        raise AssetValidationError("empty_file", f"Video file is empty (0 bytes): {path}")
    if st.st_size > MAX_VIDEO_BYTES:
        raise AssetValidationError(
            "file_too_large",
            f"Video file exceeds {MAX_VIDEO_BYTES} bytes ({st.st_size} bytes): {path}",
        )

    _check_iso_bmff_header(path, st.st_size, ext)

    if ffprobe_path is None or not ffprobe_path.is_file():
        raise AssetValidationError(
            "ffprobe_unavailable",
            "ffprobe is not available; cannot verify video file integrity.",
        )

    probe = _run_ffprobe_json(
        ffprobe_path,
        [
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
    )

    fmt = probe.get("format")
    streams = probe.get("streams")
    if not isinstance(fmt, dict) or not isinstance(streams, list):
        raise AssetValidationError("invalid_video", "ffprobe output missing format or streams metadata")

    format_name = str(fmt.get("format_name", ""))
    format_tokens = {tok.strip().lower() for tok in format_name.split(",") if tok.strip()}
    if not (format_tokens & expected_formats):
        raise AssetValidationError(
            "video_format_mismatch",
            f"Container format {format_name!r} does not match expected {ext}",
        )

    format_duration = _parse_positive_float(fmt.get("duration"))
    valid_video_stream: dict[str, Any] | None = None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if str(stream.get("codec_type", "")).lower() != "video":
            continue
        disposition = stream.get("disposition")
        if isinstance(disposition, dict):
            try:
                if int(disposition.get("attached_pic", 0) or 0) == 1:
                    continue
            except (TypeError, ValueError):
                pass
        codec_name = str(stream.get("codec_name", "")).strip().lower()
        if not codec_name or codec_name in STILL_IMAGE_CODECS:
            continue
        try:
            width = int(stream.get("width", 0) or 0)
            height = int(stream.get("height", 0) or 0)
        except (TypeError, ValueError):
            continue
        if width <= 0 or height <= 0:
            continue
        nb_frames_raw = stream.get("nb_frames")
        if nb_frames_raw is not None and str(nb_frames_raw).upper() != "N/A":
            try:
                if int(nb_frames_raw) <= 0:
                    continue
            except (TypeError, ValueError):
                pass
        stream_duration = _parse_positive_float(stream.get("duration"))
        if (stream_duration or format_duration) is None:
            continue
        valid_video_stream = stream
        break

    if valid_video_stream is None:
        raise AssetValidationError(
            "video_no_stream",
            f"No valid non-attached-picture video stream with positive dimensions/duration found in {path.name}",
        )

    stream_index = valid_video_stream.get("index", "v:0")
    pkt_probe = _run_ffprobe_json(
        ffprobe_path,
        [
            "-v",
            "error",
            "-print_format",
            "json",
            "-select_streams",
            str(stream_index),
            "-show_packets",
            "-read_intervals",
            "%+#5",
            str(path),
        ],
    )
    packets = pkt_probe.get("packets")
    if not isinstance(packets, list) or not any(
        isinstance(pkt, dict) and int(pkt.get("size", 0) or 0) > 0 for pkt in packets
    ):
        raise AssetValidationError(
            "video_no_packets",
            f"Video stream contains no readable non-empty packets: {path.name}",
        )

    return {
        "format": format_name,
        "codec": str(valid_video_stream.get("codec_name", "")),
        "width": int(valid_video_stream["width"]),
        "height": int(valid_video_stream["height"]),
        "duration": _parse_positive_float(valid_video_stream.get("duration")) or format_duration,
        "bytes": st.st_size,
    }


def _safe_copy_exclusive(
    src_path: Path,
    dest_path: Path,
    templates_root: Path,
    expected_stat: os.stat_result,
) -> int:
    """Create parent dirs safely under templates_root and copy src_path exclusively (no overwrite)."""
    if not os.path.lexists(templates_root):
        if is_reparse_point_or_symlink(templates_root.parent):
            raise AssetValidationError("dest_reparse_point", f"Root directory is a reparse point: {templates_root.parent}")
        templates_root.mkdir(exist_ok=True)
    if is_reparse_point_or_symlink(templates_root):
        raise AssetValidationError("dest_reparse_point", f"Destination templates root is a reparse point: {templates_root}")
    if not templates_root.is_dir():
        raise AssetValidationError("dest_parent_not_directory", f"templates root is not a directory: {templates_root}")

    rel_parent = dest_path.parent.relative_to(templates_root)
    cur = templates_root
    for part in rel_parent.parts:
        cur = cur / part
        if os.path.lexists(cur):
            if is_reparse_point_or_symlink(cur):
                raise AssetValidationError("dest_reparse_point", f"Destination parent is a reparse point: {cur}")
            if not cur.is_dir():
                raise AssetValidationError("dest_parent_not_directory", f"Destination parent is not a directory: {cur}")
        else:
            cur.mkdir()
            if is_reparse_point_or_symlink(cur):
                raise AssetValidationError("dest_reparse_point", f"Destination parent became a reparse point: {cur}")

    resolved_templates = templates_root.resolve(strict=True)
    resolved_parent = dest_path.parent.resolve(strict=True)
    if not resolved_parent.is_relative_to(resolved_templates):
        raise AssetValidationError("path_outside_templates", f"Destination escapes templates/: {dest_path}")

    if os.path.lexists(dest_path):
        if is_reparse_point_or_symlink(dest_path):
            raise AssetValidationError("dest_reparse_point", f"Destination path is a reparse point: {dest_path}")
        raise FileExistsError(str(dest_path))

    src_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    dst_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)

    src_fd = os.open(src_path, src_flags)
    try:
        src_fstat = os.fstat(src_fd)
        if not stat.S_ISREG(src_fstat.st_mode):
            raise AssetValidationError("not_regular_file", f"Source is no longer a regular file: {src_path}")
        if src_fstat.st_size != expected_stat.st_size:
            raise AssetValidationError("source_modified", f"Source size changed during import: {src_path}")
        if expected_stat.st_ino and src_fstat.st_ino and (
            src_fstat.st_ino != expected_stat.st_ino or src_fstat.st_dev != expected_stat.st_dev
        ):
            raise AssetValidationError("source_modified", f"Source file identity changed during import: {src_path}")
        dst_fd = os.open(dest_path, dst_flags, 0o644)
    except BaseException:
        os.close(src_fd)
        raise

    try:
        with os.fdopen(src_fd, "rb") as src_f:
            src_fd = -1
            with os.fdopen(dst_fd, "wb") as dst_f:
                dst_fd = -1
                shutil.copyfileobj(src_f, dst_f, length=1024 * 1024)
    except BaseException:
        if src_fd >= 0:
            os.close(src_fd)
        if dst_fd >= 0:
            os.close(dst_fd)
        try:
            os.unlink(dest_path)
        except OSError:
            pass
        raise

    return src_fstat.st_size


def _inspect_dest_state(
    asset: TrackedAsset,
    root: Path,
    *,
    validate_media: bool,
    ffprobe_path: Path | None,
) -> tuple[bool, AssetValidationError | None]:
    """Return ``(is_validly_present, error)`` for a tracked asset in ``root``."""
    rel_parts = PurePosixPath(asset.rel_path).parts
    dest_path = root.joinpath(*rel_parts)
    try:
        assert_no_reparse_points(root, rel_parts, side="dest")
    except AssetValidationError as exc:
        return False, exc

    if not os.path.lexists(dest_path):
        return False, None

    try:
        st = os.lstat(dest_path)
    except OSError as exc:
        return False, AssetValidationError("dest_unreadable", f"Cannot stat destination {dest_path}: {exc}")

    if asset.kind == "directory":
        if not stat.S_ISDIR(st.st_mode):
            return False, AssetValidationError(
                "dest_type_mismatch",
                f"Expected directory archive at {asset.rel_path}, found non-directory",
            )
        return True, None

    if not stat.S_ISREG(st.st_mode):
        return False, AssetValidationError(
            "dest_type_mismatch",
            f"Expected regular file at {asset.rel_path}, found non-file",
        )

    templates_root = root / "templates"
    if templates_root.exists():
        resolved_templates = templates_root.resolve(strict=True)
        resolved_dest = dest_path.resolve(strict=True)
        if not resolved_dest.is_relative_to(resolved_templates):
            return False, AssetValidationError(
                "path_outside_templates",
                f"Destination escapes templates/: {asset.rel_path}",
            )

    if validate_media and asset.importable:
        try:
            if asset.kind == "image":
                validate_image_file(dest_path, asset.suffix)
            elif asset.kind == "video":
                validate_video_file(dest_path, asset.suffix, ffprobe_path)
        except AssetValidationError as exc:
            return False, exc

    return True, None


def run_asset_deploy(
    *,
    root: Path,
    registry_path: Path | None = None,
    source_dir: Path | None = None,
    require_assets: bool = False,
    ffprobe_path: Path | None = None,
) -> tuple[dict[str, Any], int]:
    """Audit or import template assets and return ``(report_dict, exit_code)``."""
    root = Path(root)
    reg_path = Path(registry_path) if registry_path is not None else (root / "templates" / "registry.json")
    mode = "import" if source_dir is not None else "list"

    try:
        registry = load_registry(reg_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        payload: dict[str, Any] = {
            "ok": False,
            "mode": mode,
            "status": "ERROR",
            "root": str(root),
            "registry": str(reg_path),
            "source": str(source_dir) if source_dir is not None else None,
            "require_assets": require_assets,
            "error": f"Failed to load registry: {exc}",
        }
        return payload, 2

    assets, invalid_registry_entries = collect_registry_assets(registry)
    resolved_ffprobe = find_ffprobe(root, explicit_ffprobe=ffprobe_path)

    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    if source_dir is not None:
        src_root = Path(source_dir)
        if not os.path.lexists(src_root):
            return (
                {
                    "ok": False,
                    "mode": mode,
                    "status": "ERROR",
                    "root": str(root),
                    "registry": str(reg_path),
                    "source": str(src_root),
                    "require_assets": require_assets,
                    "error": f"Source directory does not exist: {src_root}",
                },
                2,
            )
        if is_reparse_point_or_symlink(src_root):
            return (
                {
                    "ok": False,
                    "mode": mode,
                    "status": "ERROR",
                    "root": str(root),
                    "registry": str(reg_path),
                    "source": str(src_root),
                    "require_assets": require_assets,
                    "error": f"Source directory must not be a symlink or reparse point: {src_root}",
                },
                2,
            )
        if not src_root.is_dir():
            return (
                {
                    "ok": False,
                    "mode": mode,
                    "status": "ERROR",
                    "root": str(root),
                    "registry": str(reg_path),
                    "source": str(src_root),
                    "require_assets": require_assets,
                    "error": f"Source path is not a directory: {src_root}",
                },
                2,
            )

        src_resolved = src_root.resolve(strict=True)
        templates_root = root / "templates"

        for asset in assets:
            rel_parts = PurePosixPath(asset.rel_path).parts
            dest_path = root.joinpath(*rel_parts)
            candidate_path = src_root.joinpath(*rel_parts)
            display_path = f"{asset.rel_path}/" if asset.declared_directory else asset.rel_path

            # 1. Inspect destination safety and existence (never overwrite)
            try:
                assert_no_reparse_points(root, rel_parts, side="dest")
            except AssetValidationError as exc:
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": exc.reason,
                        "message": exc.message,
                    }
                )
                continue

            if os.path.lexists(dest_path):
                if is_reparse_point_or_symlink(dest_path):
                    rejected.append(
                        {
                            "path": display_path,
                            "role": asset.role,
                            "kind": asset.kind,
                            "reason": "dest_reparse_point",
                            "message": f"Destination is a symlink or reparse point: {dest_path}",
                        }
                    )
                    continue
                dest_st = os.lstat(dest_path)
                if asset.kind == "directory":
                    if stat.S_ISDIR(dest_st.st_mode):
                        skipped.append(
                            {
                                "path": display_path,
                                "role": asset.role,
                                "kind": asset.kind,
                                "reason": "already_exists",
                                "message": "Destination archive directory already exists; never overwritten.",
                            }
                        )
                    else:
                        rejected.append(
                            {
                                "path": display_path,
                                "role": asset.role,
                                "kind": asset.kind,
                                "reason": "dest_type_mismatch",
                                "message": f"Destination exists as non-directory for directory archive: {display_path}",
                            }
                        )
                    continue
                if stat.S_ISREG(dest_st.st_mode):
                    skipped.append(
                        {
                            "path": display_path,
                            "role": asset.role,
                            "kind": asset.kind,
                            "reason": "already_exists",
                            "message": "Destination file already exists; never overwritten.",
                        }
                    )
                    continue
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "dest_type_mismatch",
                        "message": f"Destination exists as non-regular file: {display_path}",
                    }
                )
                continue

            # 2. Inspect source path components for reparse points
            try:
                assert_no_reparse_points(src_root, rel_parts, side="source")
            except AssetValidationError as exc:
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": exc.reason,
                        "message": exc.message,
                    }
                )
                continue

            if not os.path.lexists(candidate_path):
                continue

            try:
                cand_resolved = candidate_path.resolve(strict=True)
            except OSError as exc:
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "source_unreadable",
                        "message": f"Cannot resolve source path: {exc}",
                    }
                )
                continue

            if not cand_resolved.is_relative_to(src_resolved):
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "path_traversal",
                        "message": f"Source path escapes source root: {display_path}",
                    }
                )
                continue

            cand_st = os.lstat(candidate_path)

            # 3. Safe handling of directory-type archive entries (never bulk-copy arbitrary files)
            if asset.kind == "directory":
                if stat.S_ISDIR(cand_st.st_mode):
                    skipped.append(
                        {
                            "path": display_path,
                            "role": asset.role,
                            "kind": asset.kind,
                            "reason": "directory_archive_disallowed",
                            "message": (
                                "Directory-type archive is not auto-imported; refusing to copy arbitrary "
                                "files inside directory or create placeholders."
                            ),
                        }
                    )
                else:
                    rejected.append(
                        {
                            "path": display_path,
                            "role": asset.role,
                            "kind": asset.kind,
                            "reason": "expected_directory_archive",
                            "message": f"Expected directory for archive path {display_path}, found non-directory.",
                        }
                    )
                continue

            # 4. Safe handling of non-media archive files (e.g., archived .html)
            if asset.kind == "non_media_file":
                if stat.S_ISDIR(cand_st.st_mode):
                    rejected.append(
                        {
                            "path": display_path,
                            "role": asset.role,
                            "kind": asset.kind,
                            "reason": "source_is_directory",
                            "message": f"Expected file for {display_path}, found directory.",
                        }
                    )
                else:
                    skipped.append(
                        {
                            "path": display_path,
                            "role": asset.role,
                            "kind": asset.kind,
                            "reason": "non_media_archive",
                            "message": (
                                "Non-media archive file is not auto-imported; only verified media "
                                "formats are imported automatically."
                            ),
                        }
                    )
                continue

            if asset.kind == "unsupported_file" or not asset.importable:
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "unsupported_format",
                        "message": f"Unsupported file format for {display_path}.",
                    }
                )
                continue

            # 5. Media file checks: must be a regular file, never a directory
            if stat.S_ISDIR(cand_st.st_mode):
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "source_is_directory",
                        "message": (
                            f"Source path {display_path} is a directory; refusing to copy directory "
                            "or arbitrary files inside it."
                        ),
                    }
                )
                continue

            if not stat.S_ISREG(cand_st.st_mode):
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "not_regular_file",
                        "message": f"Source path is not a regular file: {display_path}",
                    }
                )
                continue

            # 6. Strict media format validation before touching destination
            try:
                if asset.kind == "image":
                    details = validate_image_file(candidate_path, asset.suffix)
                elif asset.kind == "video":
                    details = validate_video_file(candidate_path, asset.suffix, resolved_ffprobe)
                else:
                    raise AssetValidationError("unsupported_format", f"Unsupported asset kind: {asset.kind}")
            except AssetValidationError as exc:
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": exc.reason,
                        "message": exc.message,
                    }
                )
                continue

            # 7. Exclusive copy (never overwrite)
            try:
                copied_bytes = _safe_copy_exclusive(candidate_path, dest_path, templates_root, cand_st)
            except FileExistsError:
                skipped.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "already_exists",
                        "message": "Destination file already exists; never overwritten.",
                    }
                )
                continue
            except AssetValidationError as exc:
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": exc.reason,
                        "message": exc.message,
                    }
                )
                continue
            except OSError as exc:
                rejected.append(
                    {
                        "path": display_path,
                        "role": asset.role,
                        "kind": asset.kind,
                        "reason": "copy_failed",
                        "message": f"Failed to copy file: {exc}",
                    }
                )
                continue

            imported.append(
                {
                    "path": display_path,
                    "role": asset.role,
                    "kind": asset.kind,
                    "bytes": copied_bytes,
                    "details": details,
                }
            )

    # Final audit of current state across all tracked assets
    missing_by_role: dict[str, list[dict[str, Any]]] = {role: [] for role in ROLE_ORDER}
    present_by_role: dict[str, list[str]] = {role: [] for role in ROLE_ORDER}
    already_rejected_paths = {item["path"] for item in rejected}

    for asset in assets:
        display_path = f"{asset.rel_path}/" if asset.declared_directory else asset.rel_path
        validate_existing = require_assets and asset.role == "required_source"
        is_present, dest_err = _inspect_dest_state(
            asset,
            root,
            validate_media=validate_existing,
            ffprobe_path=resolved_ffprobe,
        )
        if dest_err is not None and display_path not in already_rejected_paths:
            rejected.append(
                {
                    "path": display_path,
                    "role": asset.role,
                    "kind": asset.kind,
                    "reason": dest_err.reason,
                    "message": dest_err.message,
                }
            )
            already_rejected_paths.add(display_path)
        if is_present:
            present_by_role[asset.role].append(display_path)
        else:
            missing_by_role[asset.role].append(asset.to_dict())

    totals_by_role = {
        role: len(present_by_role[role]) + len(missing_by_role[role])
        for role in ROLE_ORDER
    }
    present_total = sum(len(present_by_role[role]) for role in ROLE_ORDER)
    missing_total = sum(len(missing_by_role[role]) for role in ROLE_ORDER)

    has_errors = bool(invalid_registry_entries) or bool(rejected)
    missing_required_count = len(missing_by_role["required_source"])

    if has_errors:
        ok = False
        status = "IMPORT_REJECTED" if mode == "import" else "VALIDATION_ERROR"
        exit_code = 1
    elif require_assets and missing_required_count > 0:
        ok = False
        status = "MISSING_REQUIRED"
        exit_code = 1
    elif missing_total == 0:
        ok = True
        status = "READY"
        exit_code = 0
    elif missing_required_count == 0:
        ok = True
        status = "MISSING_OPTIONAL_ONLY"
        exit_code = 0
    else:
        ok = True
        status = "MISSING_REQUIRED"
        exit_code = 0

    try:
        reg_display = reg_path.relative_to(root).as_posix()
    except ValueError:
        reg_display = str(reg_path)

    report: dict[str, Any] = {
        "ok": ok,
        "mode": mode,
        "status": status,
        "root": str(root),
        "registry": reg_display,
        "source": str(source_dir) if source_dir is not None else None,
        "require_assets": require_assets,
        "ffprobe": str(resolved_ffprobe) if resolved_ffprobe is not None else None,
        "counts": {
            "total_tracked": len(assets),
            "required_source_total": totals_by_role["required_source"],
            "preview_total": totals_by_role["preview"],
            "archive_total": totals_by_role["archive"],
            "present_total": present_total,
            "missing_total": missing_total,
            "missing_required_source": missing_required_count,
            "missing_preview": len(missing_by_role["preview"]),
            "missing_archive": len(missing_by_role["archive"]),
            "imported": len(imported),
            "skipped": len(skipped),
            "rejected": len(rejected),
            "invalid_registry_entries": len(invalid_registry_entries),
        },
        "missing": missing_by_role,
        "imported": imported,
        "skipped": skipped,
        "rejected": rejected,
        "invalid_registry_entries": invalid_registry_entries,
        "resolve_template_all_ready": missing_total == 0 and not has_errors,
    }
    return report, exit_code


def format_text_report(report: dict[str, Any]) -> str:
    """Format a concise human-readable report for terminal output."""
    if report.get("status") == "ERROR":
        return f"ERROR: {report.get('error', 'Unknown error')}"

    counts = report["counts"]
    lines: list[str] = [
        f"Mode   : {report['mode']}",
        f"Status : {report['status']} (ok={report['ok']}, require_assets={report['require_assets']})",
        (
            "Summary: "
            f"tracked={counts['total_tracked']} "
            f"(present={counts['present_total']}, missing={counts['missing_total']}) | "
            f"missing_required_source={counts['missing_required_source']}/{counts['required_source_total']}, "
            f"missing_preview={counts['missing_preview']}/{counts['preview_total']}, "
            f"missing_archive={counts['missing_archive']}/{counts['archive_total']}"
        ),
    ]

    if report["mode"] == "import":
        lines.append(
            f"Import : imported={counts['imported']}, skipped={counts['skipped']}, rejected={counts['rejected']}"
        )

    if report["imported"]:
        lines.append("Imported:")
        for item in report["imported"]:
            lines.append(f"  + [{item['role']}] {item['path']} ({item['bytes']} bytes)")

    if report["skipped"]:
        lines.append("Skipped:")
        for item in report["skipped"]:
            lines.append(f"  - [{item['reason']}] {item['path']}: {item['message']}")

    if report["rejected"]:
        lines.append("Rejected:")
        for item in report["rejected"]:
            lines.append(f"  x [{item['reason']}] {item['path']}: {item['message']}")

    if report["invalid_registry_entries"]:
        lines.append("Invalid registry entries:")
        for item in report["invalid_registry_entries"]:
            lines.append(f"  ! [{item['reason']}] {item['id']}.{item['field']}={item['raw_path']}: {item['message']}")

    role_labels = {
        "required_source": "必要源素材 (required_source)",
        "preview": "可选预览素材 (preview)",
        "archive": "历史归档参考 (archive, non-reusable)",
    }
    for role in ROLE_ORDER:
        items = report["missing"][role]
        lines.append(f"Missing {role_labels[role]}: {len(items)}")
        for item in items:
            tag = "" if item["importable"] else f" [manual/{item['kind']}]"
            lines.append(f"  - {item['path']}{tag}")

    if counts["missing_total"] > 0:
        lines.append("See deploy/ASSETS.md for self-preparation and import instructions.")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Audit missing template assets or safely import known media files from a "
            "user-specified directory without overwriting existing files."
        )
    )
    parser.add_argument(
        "source",
        nargs="?",
        default=None,
        help="Optional source directory containing relative templates/... paths to import. Omit to list missing assets.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit structured JSON output.",
    )
    parser.add_argument(
        "--require-assets",
        action="store_true",
        help="Exit non-zero if any required active template source asset is missing or invalid.",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Framework workspace root (defaults to parent of deploy/).",
    )
    parser.add_argument(
        "--registry",
        default=None,
        help="Path to templates/registry.json (defaults to <root>/templates/registry.json).",
    )
    parser.add_argument(
        "--ffprobe",
        default=None,
        help="Optional explicit path to ffprobe executable.",
    )
    return parser


def _ensure_utf8_stdout() -> None:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    encoding = getattr(sys.stdout, "encoding", None)
    if callable(reconfigure) and (not encoding or encoding.lower() != "utf-8"):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)

    root = Path(args.root) if args.root else Path(__file__).resolve().parents[1]
    registry_path = Path(args.registry) if args.registry else None
    source_dir = Path(args.source) if args.source is not None else None
    ffprobe_path = Path(args.ffprobe) if args.ffprobe else None

    report, exit_code = run_asset_deploy(
        root=root,
        registry_path=registry_path,
        source_dir=source_dir,
        require_assets=args.require_assets,
        ffprobe_path=ffprobe_path,
    )

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text_report(report))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
