"""Unit tests for deploy/import_assets.py (positive and negative cases)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from PIL import Image

_DEPLOY_DIR = str(Path(__file__).resolve().parent)
if _DEPLOY_DIR not in sys.path:
    sys.path.insert(0, _DEPLOY_DIR)

import import_assets


FRAMEWORK_ROOT = Path(__file__).resolve().parents[1]
REAL_REGISTRY_PATH = FRAMEWORK_ROOT / "templates" / "registry.json"

MINIMAL_MP4_HEADER = b"\x00\x00\x00\x14ftypisom\x00\x00\x02\x00isom" + (b"\x00" * 64)


def make_valid_image(path: Path, fmt: str = "PNG", size: tuple[int, int] = (16, 16)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "RGBA" if fmt in {"PNG", "WEBP"} else "RGB"
    color = (180, 120, 40, 255) if mode == "RGBA" else (180, 120, 40)
    img = Image.new(mode, size, color)
    img.save(path, format=fmt)


def make_fake_ffprobe_run(
    *,
    format_name: str = "mov,mp4,m4a,3gp,3g2,mj2",
    streams: list[dict] | None = None,
    packets: list[dict] | None = None,
    duration: str = "2.500",
    returncode: int = 0,
    stderr: str = "",
):
    if streams is None:
        streams = [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "h264",
                "width": 1920,
                "height": 1080,
                "duration": duration,
                "nb_frames": "60",
                "disposition": {"attached_pic": 0},
            }
        ]
    if packets is None:
        packets = [{"codec_type": "video", "stream_index": 0, "size": "4096"}]

    def _fake_run(cmd, **_kwargs):
        if returncode != 0:
            return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr or "Invalid data")
        if "-show_packets" in cmd:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps({"packets": packets}),
                stderr="",
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {
                    "format": {
                        "format_name": format_name,
                        "duration": duration,
                    },
                    "streams": streams,
                }
            ),
            stderr="",
        )

    return _fake_run


def write_registry(root: Path, data: dict) -> Path:
    reg_path = root / "templates" / "registry.json"
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    reg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return reg_path


def run_cli(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = import_assets.main(argv)
    return rc, buf.getvalue()


class RealRegistryAuditTests(unittest.TestCase):
    """Verify exact 47-path analysis against the real framework templates/registry.json."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "framework"
        reg_dest = self.root / "templates" / "registry.json"
        reg_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REAL_REGISTRY_PATH, reg_dest)
        self.fake_ffprobe = Path(self.tmp.name) / "ffprobe.exe"
        self.fake_ffprobe.write_bytes(b"stub")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_no_args_lists_exact_47_missing_paths_by_role(self) -> None:
        rc, out = run_cli(["--root", str(self.root), "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)

        self.assertTrue(data["ok"])
        self.assertEqual(data["mode"], "list")
        counts = data["counts"]
        self.assertEqual(counts["total_tracked"], 47)
        self.assertEqual(counts["missing_total"], 47)
        self.assertEqual(counts["required_source_total"], 12)
        self.assertEqual(counts["missing_required_source"], 12)
        self.assertEqual(counts["preview_total"], 29)
        self.assertEqual(counts["missing_preview"], 29)
        self.assertEqual(counts["archive_total"], 6)
        self.assertEqual(counts["missing_archive"], 6)
        self.assertEqual(counts["invalid_registry_entries"], 0)
        self.assertFalse(data["resolve_template_all_ready"])

        archive_items = {item["path"]: item for item in data["missing"]["archive"]}
        self.assertEqual(len(archive_items), 6)
        html_items = [item for item in archive_items.values() if item["kind"] == "non_media_file"]
        png_items = [item for item in archive_items.values() if item["kind"] == "image"]
        self.assertEqual(len(html_items), 2)
        self.assertEqual(len(png_items), 4)
        self.assertTrue(all(not item["importable"] for item in html_items))
        self.assertTrue(all(item["importable"] for item in png_items))

        # No-arg mode must not create any missing media directories
        self.assertFalse((self.root / "templates" / "card").exists())
        self.assertFalse((self.root / "templates" / "video").exists())
        self.assertFalse((self.root / "templates" / "archive").exists())

    def test_require_assets_fails_when_required_missing_and_passes_when_12_ready(self) -> None:
        rc_before, out_before = run_cli(["--root", str(self.root), "--require-assets", "--json"])
        self.assertEqual(rc_before, 1)
        before_data = json.loads(out_before)
        self.assertFalse(before_data["ok"])
        self.assertEqual(before_data["status"], "MISSING_REQUIRED")

        # Prepare only the 12 required sources in a source dir and import via positional arg
        src_dir = Path(self.tmp.name) / "src"
        for item in before_data["missing"]["required_source"]:
            target = src_dir / item["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            if item["kind"] == "image":
                make_valid_image(target, "PNG")
            else:
                target.write_bytes(MINIMAL_MP4_HEADER)

        with mock.patch("import_assets.subprocess.run", side_effect=make_fake_ffprobe_run()):
            rc_import, out_import = run_cli(
                [
                    str(src_dir),
                    "--root",
                    str(self.root),
                    "--ffprobe",
                    str(self.fake_ffprobe),
                    "--require-assets",
                    "--json",
                ]
            )

        self.assertEqual(rc_import, 0)
        after_data = json.loads(out_import)
        self.assertTrue(after_data["ok"])
        self.assertEqual(after_data["status"], "MISSING_OPTIONAL_ONLY")
        self.assertEqual(after_data["counts"]["imported"], 12)
        self.assertEqual(after_data["counts"]["missing_required_source"], 0)
        self.assertEqual(after_data["counts"]["missing_preview"], 29)
        self.assertEqual(after_data["counts"]["missing_archive"], 6)
        self.assertFalse(after_data["resolve_template_all_ready"])


class ImportBehaviorAndSafetyTests(unittest.TestCase):
    """Positive and negative tests for import compatibility, overwrites, archives, security, and media."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "framework"
        self.src = self.base / "source"
        self.root.mkdir()
        self.src.mkdir()
        self.fake_ffprobe = self.base / "ffprobe.exe"
        self.fake_ffprobe.write_bytes(b"stub")

        self.sample_registry = {
            "schema_version": 2,
            "templates": [
                {
                    "id": "subtitle-plate/01",
                    "name": "Plate 01",
                    "reusable": True,
                    "status": "active",
                    "source_path": "templates/card/plates/01.png",
                    "preview_path": "templates/card/previews/01_preview.webp",
                    "spec_path": "templates/card/plates-spec.json",
                },
                {
                    "id": "video/bumper-standard",
                    "name": "Standard Bumper",
                    "reusable": True,
                    "status": "active",
                    "source_path": "templates/video/standard-bumper/intro.mp4",
                    "outro_path": "templates/video/standard-bumper/outro.mov",
                    "preview_path": "templates/video/standard-bumper/intro-preview.jpg",
                },
                {
                    "id": "card/gear-large",
                    "name": "Gear Large",
                    "reusable": True,
                    "status": "active",
                    "source_path": "tools/card-renderer/templates/index.mjs",
                    "preview_path": "templates/card/previews/gear.gif",
                },
            ],
            "reference_samples": [
                {
                    "id": "archive/card-v3",
                    "name": "Old Card",
                    "reusable": False,
                    "source_path": "templates/archive/card/v3/old.html",
                    "preview_path": "templates/archive/card/v3/old.png",
                },
                {
                    "id": "archive/dir-pack",
                    "name": "Old Dir Archive",
                    "reusable": False,
                    "source_path": "templates/archive/old-pack/",
                    "preview_path": "templates/archive/old-pack/thumb.png",
                },
                {
                    "id": "archive/dir-no-slash",
                    "name": "Old Dir Archive Without Trailing Slash",
                    "reusable": False,
                    "source_path": "templates/archive/no-slash-pack",
                },
            ],
        }
        write_registry(self.root, self.sample_registry)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_positional_import_supports_all_valid_media_and_never_overwrites(self) -> None:
        make_valid_image(self.src / "templates/card/plates/01.png", "PNG")
        make_valid_image(self.src / "templates/card/previews/01_preview.webp", "WEBP")
        make_valid_image(self.src / "templates/video/standard-bumper/intro-preview.jpg", "JPEG")
        make_valid_image(self.src / "templates/card/previews/gear.gif", "GIF")
        (self.src / "templates/video/standard-bumper/intro.mp4").write_bytes(MINIMAL_MP4_HEADER)
        (self.src / "templates/video/standard-bumper/outro.mov").write_bytes(MINIMAL_MP4_HEADER)
        make_valid_image(self.src / "templates/archive/card/v3/old.png", "PNG")
        # Unregistered extra file next to archive PNG must never be copied
        (self.src / "templates/archive/card/v3/unlisted.txt").write_text("do not copy", encoding="utf-8")

        # Pre-create one destination file with sentinel content to prove no overwrite
        existing_dest = self.root / "templates/card/plates/01.png"
        make_valid_image(existing_dest, "PNG", size=(8, 8))
        original_bytes = existing_dest.read_bytes()

        with mock.patch("import_assets.subprocess.run", side_effect=make_fake_ffprobe_run()):
            rc, out = run_cli(
                [
                    str(self.src),
                    "--root",
                    str(self.root),
                    "--ffprobe",
                    str(self.fake_ffprobe),
                    "--json",
                ]
            )

        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["counts"]["imported"], 6)
        self.assertEqual(existing_dest.read_bytes(), original_bytes)
        skipped_reasons = {item["path"]: item["reason"] for item in data["skipped"]}
        self.assertEqual(skipped_reasons["templates/card/plates/01.png"], "already_exists")
        self.assertTrue((self.root / "templates/video/standard-bumper/intro.mp4").is_file())
        self.assertTrue((self.root / "templates/video/standard-bumper/outro.mov").is_file())
        self.assertTrue((self.root / "templates/archive/card/v3/old.png").is_file())
        self.assertFalse((self.root / "templates/archive/card/v3/unlisted.txt").exists())

    def test_text_output_mode_works_without_json_flag(self) -> None:
        rc, out = run_cli(["--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("required_source", out)
        self.assertIn("preview", out)
        self.assertIn("archive", out)
        self.assertIn("deploy/ASSETS.md", out)

    def test_directory_archive_and_non_media_archive_never_copy_arbitrary_files(self) -> None:
        # Populate directory-type archive with arbitrary files + one registered thumb.png
        pack_dir = self.src / "templates/archive/old-pack"
        pack_dir.mkdir(parents=True)
        (pack_dir / "secret.txt").write_text("private", encoding="utf-8")
        (pack_dir / "evil.ps1").write_text("Write-Host evil", encoding="utf-8")
        make_valid_image(pack_dir / "random_unregistered.png", "PNG")
        make_valid_image(pack_dir / "thumb.png", "PNG")

        # Populate non-media HTML archive
        html_src = self.src / "templates/archive/card/v3/old.html"
        html_src.parent.mkdir(parents=True, exist_ok=True)
        html_src.write_text("<html><script>alert(1)</script></html>", encoding="utf-8")

        rc, out = run_cli([str(self.src), "--root", str(self.root), "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)

        # Only the explicitly registered media file thumb.png is copied
        imported_paths = [item["path"] for item in data["imported"]]
        self.assertEqual(imported_paths, ["templates/archive/old-pack/thumb.png"])
        self.assertFalse((self.root / "templates/archive/old-pack/secret.txt").exists())
        self.assertFalse((self.root / "templates/archive/old-pack/evil.ps1").exists())
        self.assertFalse((self.root / "templates/archive/old-pack/random_unregistered.png").exists())
        self.assertFalse((self.root / "templates/archive/card/v3/old.html").exists())

        skipped = {item["path"]: item["reason"] for item in data["skipped"]}
        self.assertEqual(skipped["templates/archive/old-pack/"], "directory_archive_disallowed")
        self.assertEqual(skipped["templates/archive/card/v3/old.html"], "non_media_archive")

    def test_directory_archive_without_registered_child_does_not_create_placeholder_dir(self) -> None:
        # Only arbitrary files in directory archives (with & without trailing slash)
        pack_dir = self.src / "templates/archive/old-pack"
        pack_dir.mkdir(parents=True)
        (pack_dir / "arbitrary.bin").write_bytes(b"1234")

        no_slash_dir = self.src / "templates/archive/no-slash-pack"
        no_slash_dir.mkdir(parents=True)
        (no_slash_dir / "leaked.png").write_bytes(b"not copied")
        (no_slash_dir / "notes.txt").write_text("not copied", encoding="utf-8")

        rc, out = run_cli([str(self.src), "--root", str(self.root), "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["counts"]["imported"], 0)
        self.assertFalse((self.root / "templates/archive/old-pack").exists())
        self.assertFalse((self.root / "templates/archive/no-slash-pack").exists())
        skipped = {item["path"]: item["reason"] for item in data["skipped"]}
        self.assertEqual(skipped["templates/archive/old-pack/"], "directory_archive_disallowed")
        self.assertEqual(skipped["templates/archive/no-slash-pack"], "directory_archive_disallowed")

    def test_require_assets_rejects_corrupt_preexisting_required_file_without_overwriting(self) -> None:
        bad_existing = self.root / "templates/card/plates/01.png"
        (self.src / "templates/video/standard-bumper").mkdir(parents=True, exist_ok=True)
        bad_existing.parent.mkdir(parents=True, exist_ok=True)
        bad_existing.write_bytes(b"not a png at all")

        make_valid_image(self.src / "templates/card/plates/01.png", "PNG")
        (self.src / "templates/video/standard-bumper/intro.mp4").write_bytes(MINIMAL_MP4_HEADER)
        (self.src / "templates/video/standard-bumper/outro.mov").write_bytes(MINIMAL_MP4_HEADER)

        with mock.patch("import_assets.subprocess.run", side_effect=make_fake_ffprobe_run()):
            rc, out = run_cli(
                [
                    str(self.src),
                    "--root",
                    str(self.root),
                    "--ffprobe",
                    str(self.fake_ffprobe),
                    "--require-assets",
                    "--json",
                ]
            )

        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        # Existing corrupt destination must NOT be overwritten
        self.assertEqual(bad_existing.read_bytes(), b"not a png at all")
        self.assertTrue(
            any(item["path"] == "templates/card/plates/01.png" and item["reason"] == "invalid_image" for item in data["rejected"])
        )

    def test_directory_at_media_file_path_is_rejected(self) -> None:
        bad_dir = self.src / "templates/card/plates/01.png"
        bad_dir.mkdir(parents=True)
        make_valid_image(bad_dir / "nested.png", "PNG")

        rc, out = run_cli([str(self.src), "--root", str(self.root), "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertEqual(data["counts"]["imported"], 0)
        self.assertEqual(data["rejected"][0]["reason"], "source_is_directory")
        self.assertFalse((self.root / "templates/card/plates").exists())

    def test_corrupt_truncated_empty_and_mismatched_images_are_rejected(self) -> None:
        # 1. Corrupt PNG (valid magic, garbage body)
        corrupt = self.src / "templates/card/plates/01.png"
        corrupt.parent.mkdir(parents=True, exist_ok=True)
        corrupt.write_bytes(b"\x89PNG\r\n\x1a\n" + b"corrupt-payload-bytes")

        # 2. Extension mismatch: valid PNG bytes renamed to .jpg
        mismatch = self.src / "templates/video/standard-bumper/intro-preview.jpg"
        make_valid_image(mismatch, "PNG")

        # 3. Empty 0-byte image
        empty_gif = self.src / "templates/card/previews/gear.gif"
        empty_gif.parent.mkdir(parents=True, exist_ok=True)
        empty_gif.write_bytes(b"")

        # 4. Truncated valid PNG
        valid_tmp = self.base / "good.png"
        make_valid_image(valid_tmp, "PNG", size=(64, 64))
        raw_png = valid_tmp.read_bytes()
        truncated = self.src / "templates/archive/card/v3/old.png"
        truncated.parent.mkdir(parents=True, exist_ok=True)
        truncated.write_bytes(raw_png[: len(raw_png) // 2])

        rc, out = run_cli([str(self.src), "--root", str(self.root), "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertEqual(data["counts"]["imported"], 0)
        rejected = {item["path"]: item["reason"] for item in data["rejected"]}
        self.assertEqual(rejected["templates/card/plates/01.png"], "invalid_image")
        self.assertEqual(rejected["templates/video/standard-bumper/intro-preview.jpg"], "image_format_mismatch")
        self.assertEqual(rejected["templates/card/previews/gear.gif"], "empty_file")
        self.assertEqual(rejected["templates/archive/card/v3/old.png"], "invalid_image")
        # Rejected files must not create empty destination directories
        self.assertFalse((self.root / "templates/card").exists())

    def test_fake_videos_are_rejected(self) -> None:
        # 1. Plain text renamed to .mp4 -> rejected by container check
        txt_mp4 = self.src / "templates/video/standard-bumper/intro.mp4"
        txt_mp4.parent.mkdir(parents=True, exist_ok=True)
        txt_mp4.write_text("not a real video", encoding="utf-8")

        # 2. Valid PNG renamed to .mov -> rejected by container check
        png_mov = self.src / "templates/video/standard-bumper/outro.mov"
        make_valid_image(png_mov, "PNG")

        rc, out = run_cli(
            [str(self.src), "--root", str(self.root), "--ffprobe", str(self.fake_ffprobe), "--json"]
        )
        self.assertEqual(rc, 1)
        data = json.loads(out)
        rejected = {item["path"]: item["reason"] for item in data["rejected"]}
        self.assertEqual(rejected["templates/video/standard-bumper/intro.mp4"], "invalid_video_container")
        self.assertEqual(rejected["templates/video/standard-bumper/outro.mov"], "invalid_video_container")
        self.assertFalse((self.root / "templates/video").exists())

    def test_video_ffprobe_negative_cases(self) -> None:
        mp4 = self.src / "templates/video/standard-bumper/intro.mp4"
        mp4.parent.mkdir(parents=True, exist_ok=True)
        mp4.write_bytes(MINIMAL_MP4_HEADER)

        # Audio-only MP4
        with mock.patch(
            "import_assets.subprocess.run",
            side_effect=make_fake_ffprobe_run(
                streams=[{"index": 0, "codec_type": "audio", "codec_name": "aac"}]
            ),
        ):
            with self.assertRaises(import_assets.AssetValidationError) as ctx:
                import_assets.validate_video_file(mp4, ".mp4", self.fake_ffprobe)
            self.assertEqual(ctx.exception.reason, "video_no_stream")

        # Attached album cover only (attached_pic == 1)
        with mock.patch(
            "import_assets.subprocess.run",
            side_effect=make_fake_ffprobe_run(
                streams=[
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "mjpeg",
                        "width": 500,
                        "height": 500,
                        "duration": "1.0",
                        "disposition": {"attached_pic": 1},
                    }
                ]
            ),
        ):
            with self.assertRaises(import_assets.AssetValidationError) as ctx:
                import_assets.validate_video_file(mp4, ".mp4", self.fake_ffprobe)
            self.assertEqual(ctx.exception.reason, "video_no_stream")

        # Wrong container format reported by ffprobe (e.g. matroska,webm)
        with mock.patch(
            "import_assets.subprocess.run",
            side_effect=make_fake_ffprobe_run(format_name="matroska,webm"),
        ):
            with self.assertRaises(import_assets.AssetValidationError) as ctx:
                import_assets.validate_video_file(mp4, ".mp4", self.fake_ffprobe)
            self.assertEqual(ctx.exception.reason, "video_format_mismatch")

        # Truncated video with 0 readable packets
        with mock.patch(
            "import_assets.subprocess.run",
            side_effect=make_fake_ffprobe_run(packets=[]),
        ):
            with self.assertRaises(import_assets.AssetValidationError) as ctx:
                import_assets.validate_video_file(mp4, ".mp4", self.fake_ffprobe)
            self.assertEqual(ctx.exception.reason, "video_no_packets")

        # ffprobe exits non-zero
        with mock.patch(
            "import_assets.subprocess.run",
            side_effect=make_fake_ffprobe_run(returncode=1, stderr="moov atom not found"),
        ):
            with self.assertRaises(import_assets.AssetValidationError) as ctx:
                import_assets.validate_video_file(mp4, ".mp4", self.fake_ffprobe)
            self.assertEqual(ctx.exception.reason, "invalid_video")

        # ffprobe missing -> must reject, never bypass
        with self.assertRaises(import_assets.AssetValidationError) as ctx:
            import_assets.validate_video_file(mp4, ".mp4", None)
        self.assertEqual(ctx.exception.reason, "ffprobe_unavailable")

    def test_tampered_registry_paths_are_rejected(self) -> None:
        bad_reg = {
            "schema_version": 2,
            "templates": [
                {
                    "id": "bad/traversal",
                    "name": "Traversal",
                    "reusable": True,
                    "status": "active",
                    "source_path": "templates/../../evil.png",
                },
                {
                    "id": "bad/drive",
                    "name": "Drive",
                    "reusable": True,
                    "status": "active",
                    "source_path": "C:/evil.png",
                },
                {
                    "id": "bad/ads",
                    "name": "NTFS ADS",
                    "reusable": True,
                    "status": "active",
                    "source_path": "templates/card/a.png:stream",
                },
                {
                    "id": "bad/reserved",
                    "name": "Reserved Name",
                    "reusable": True,
                    "status": "active",
                    "source_path": "templates/card/CON.png",
                },
                {
                    "id": "bad/outside",
                    "name": "Outside Templates",
                    "reusable": True,
                    "status": "active",
                    "source_path": "Project output/leaked.png",
                },
            ],
            "reference_samples": [],
        }
        write_registry(self.root, bad_reg)

        rc, out = run_cli(["--root", str(self.root), "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(data["counts"]["invalid_registry_entries"], 5)
        self.assertEqual(data["counts"]["total_tracked"], 0)

    def test_reparse_point_detection_rejects_source_and_dest(self) -> None:
        img_src = self.src / "templates/card/plates/01.png"
        make_valid_image(img_src, "PNG")

        # Simulate reparse point on source file via FILE_ATTRIBUTE_REPARSE_POINT
        real_lstat = os.lstat

        def _make_reparse_stat(st):
            return types.SimpleNamespace(
                st_mode=st.st_mode,
                st_size=st.st_size,
                st_ino=st.st_ino,
                st_dev=st.st_dev,
                st_file_attributes=getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400),
                st_reparse_tag=0,
            )

        def _fake_lstat_source_root(path):
            st = real_lstat(path)
            if Path(path) == self.src:
                return _make_reparse_stat(st)
            return st

        with mock.patch("import_assets.os.lstat", side_effect=_fake_lstat_source_root):
            rc0, out0 = run_cli([str(self.src), "--root", str(self.root), "--json"])

        self.assertEqual(rc0, 2)
        self.assertEqual(json.loads(out0)["status"], "ERROR")

        def _fake_lstat_source(path):
            st = real_lstat(path)
            if Path(path) == img_src:
                return _make_reparse_stat(st)
            return st

        with mock.patch("import_assets.os.lstat", side_effect=_fake_lstat_source):
            rc, out = run_cli([str(self.src), "--root", str(self.root), "--json"])

        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertEqual(data["counts"]["imported"], 0)
        self.assertEqual(data["rejected"][0]["reason"], "source_reparse_point")
        self.assertFalse((self.root / "templates/card/plates/01.png").exists())

        # Simulate reparse point on destination parent directory
        dest_parent = self.root / "templates/card"
        dest_parent.mkdir(parents=True, exist_ok=True)

        def _fake_lstat_dest(path):
            st = real_lstat(path)
            if Path(path) == dest_parent:
                return _make_reparse_stat(st)
            return st

        with mock.patch("import_assets.os.lstat", side_effect=_fake_lstat_dest):
            rc2, out2 = run_cli([str(self.src), "--root", str(self.root), "--json"])

        self.assertEqual(rc2, 1)
        data2 = json.loads(out2)
        self.assertEqual(data2["counts"]["imported"], 0)
        self.assertTrue(any(item["reason"] == "dest_reparse_point" for item in data2["rejected"]))

    def test_real_windows_junction_is_rejected(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows NTFS junction test only applies on Windows")
        try:
            import _winapi
        except ImportError:
            self.skipTest("_winapi unavailable")

        outside_dir = self.base / "outside_plates"
        make_valid_image(outside_dir / "01.png", "PNG")
        junction_path = self.src / "templates/card/plates"
        junction_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            _winapi.CreateJunction(str(outside_dir), str(junction_path))
        except OSError as exc:
            self.skipTest(f"Cannot create junction in temp dir: {exc}")
        self.addCleanup(lambda: os.rmdir(junction_path) if os.path.lexists(junction_path) else None)

        rc, out = run_cli([str(self.src), "--root", str(self.root), "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertEqual(data["counts"]["imported"], 0)
        self.assertEqual(data["rejected"][0]["reason"], "source_reparse_point")
        self.assertFalse((self.root / "templates/card/plates/01.png").exists())

    def test_missing_or_file_source_argument_exits_2(self) -> None:
        rc_missing, out_missing = run_cli(
            [str(self.base / "does-not-exist"), "--root", str(self.root), "--json"]
        )
        self.assertEqual(rc_missing, 2)
        self.assertEqual(json.loads(out_missing)["status"], "ERROR")

        not_a_dir = self.base / "plain.txt"
        not_a_dir.write_text("hi", encoding="utf-8")
        rc_file, out_file = run_cli([str(not_a_dir), "--root", str(self.root), "--json"])
        self.assertEqual(rc_file, 2)
        self.assertEqual(json.loads(out_file)["status"], "ERROR")

    def test_real_ffprobe_integration_when_available(self) -> None:
        ffprobe = import_assets.find_ffprobe(FRAMEWORK_ROOT)
        if ffprobe is None:
            self.skipTest("Project or PATH ffprobe not available in this environment")
        ffmpeg_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        ffmpeg = ffprobe.with_name(ffmpeg_name)
        if not ffmpeg.is_file():
            found = shutil.which("ffmpeg")
            ffmpeg = Path(found) if found else None  # type: ignore[assignment]
        if not ffmpeg or not ffmpeg.is_file():
            self.skipTest("ffmpeg not available to synthesize real MP4 test fixture")

        real_mp4 = self.src / "templates/video/standard-bumper/intro.mp4"
        real_mp4.parent.mkdir(parents=True, exist_ok=True)
        gen = subprocess.run(
            [
                str(ffmpeg),
                "-y",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=32x32:d=0.2:r=10",
                "-c:v",
                "mpeg4",
                str(real_mp4),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if gen.returncode != 0 or not real_mp4.is_file():
            self.skipTest(f"Could not synthesize MP4 with ffmpeg: {gen.stderr}")

        details = import_assets.validate_video_file(real_mp4, ".mp4", ffprobe)
        self.assertEqual(details["width"], 32)
        self.assertEqual(details["height"], 32)
        self.assertGreater(details["duration"], 0)

        # Truncate to break moov/mdat -> real ffprobe must reject
        truncated_mp4 = self.base / "truncated.mp4"
        raw = real_mp4.read_bytes()
        truncated_mp4.write_bytes(raw[: min(64, len(raw) // 3)])
        with self.assertRaises(import_assets.AssetValidationError):
            import_assets.validate_video_file(truncated_mp4, ".mp4", ffprobe)


if __name__ == "__main__":
    unittest.main()
