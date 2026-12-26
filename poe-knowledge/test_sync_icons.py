import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

try:
    from PIL import Image
except ImportError:
    Image = None

import sync_icons


# Minimal valid 1x1 VP8 WebP payload (with RIFF size and 0x9d 0x01 0x2a keyframe start code).
SAMPLE_WEBP_A = (
    b"RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00"
    b"\x30\x01\x00\x9d\x01\x2a\x01\x00\x01\x00\x02\x00\x34\x25\xa4\x00"
    b"\x03\x70\x00\xfe\xfb\xfd\x50\x00"
)
SAMPLE_WEBP_B = (
    b"RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00"
    b"\x30\x01\x00\x9d\x01\x2a\x02\x00\x02\x00\x02\x00\x34\x25\xa4\x00"
    b"\x03\x70\x00\xfe\xfb\xfd\x50\x00"
)
# Minimal valid 1x1 baseline JPEG payload (SOI + APP0 + DQT + SOF0 + DHT + SOS + EOI).
SAMPLE_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010101006000600000"
    "ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432"
    "ffc0000b080001000101011100"
    "ffc4001f0000010501010101010100000000000000000102030405060708090a0b"
    "ffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa"
    "ffda0008010100003f00fb50ffd9"
)


def make_valid_webp(path: Path, alt: bool = False) -> bytes:
    if Image is not None:
        color = (200, 50, 50) if alt else (10, 20, 30)
        Image.new("RGB", (5, 5), color).save(path)
        return path.read_bytes()
    data = SAMPLE_WEBP_B if alt else SAMPLE_WEBP_A
    path.write_bytes(data)
    return data


class IconRefreshTests(unittest.TestCase):
    def test_partial_listing_keeps_existing_and_rebuilds_manual_icons(self):
        source = "https://poe2db.tw/tw/Irongrasp"
        old = {
            "game": "poe2", "group": "body-armours", "path": "icons/poe2/unique/irongrasp.webp",
            "url": "https://cdn.poe2db.tw/irongrasp.webp", "sources": [source],
            "names": {"zh_CN": "铁腕", "zh_TW": "鐵握"},
        }
        catalog = {
            "game": "poe2", "id": "irongrasp", "category": "unique",
            "icon": {"url": old["url"], "path": old["path"]},
            "sources": {"zh_TW": source}, "names": {"zh_TW": "鐵握", "en": "Irongrasp"},
        }
        sprite = {
            "game": "poe2", "group": "desecration", "path": "icons/poe2/affix/sprite.png",
            "url": "https://www.pathofexile.com/sprite.png", "sources": ["https://poe2db.tw/tw/Omen"],
        }
        rows = sync_icons.merge_catalog_icons([], [catalog], [old], [sprite])
        self.assertEqual(rows[0], sprite)
        self.assertEqual(rows[1]["group"], old["group"])
        self.assertEqual(rows[1]["names"], {**old["names"], **catalog["names"]})
        rebuilt = sync_icons.merge_catalog_icons([], [catalog], overrides=[sprite])
        self.assertEqual(rebuilt[1]["entry"], source)

    def test_decode_failure_leaves_file_intact(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "image.webp"
            data = make_valid_webp(path)
            # A RIFF container with intact lengths and a damaged VP8 payload.
            invalid = data[:20] + bytes(len(data) - 20)
            self.assertFalse(sync_icons.valid_image(path, invalid))
            path.write_bytes(invalid)
            row = {"path": path.name, "url": "https://cdn.poe2db.tw/image.webp",
                   "sources": ["https://poe2db.tw/us/Atlas"], "sha256": sha256(data).hexdigest()}
            with patch.object(sync_icons, "ROOT", root), patch.object(sync_icons, "fetch", return_value=invalid):
                self.assertIn("error", sync_icons.download(row))
            self.assertEqual(path.read_bytes(), invalid)
            self.assertNotIn("sha256", row)

    def test_refresh_keeps_previous_game_if_its_directory_fails(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "image.webp"
            make_valid_webp(path)
            old = {"game": "poe2", "group": "items", "path": path.name,
                   "url": "https://cdn.poe2db.tw/image.webp", "sources": ["https://poe2db.tw/us/Atlas"]}
            index = root / "icon-index.json"
            index.write_text(json.dumps([old]), encoding="utf-8")
            (root / "icon-overrides.json").write_text("[]", encoding="utf-8")

            def extract(game, host):
                if game == "poe2":
                    raise OSError("Timeout")
                return []

            with (patch.object(sync_icons, "ROOT", root), patch.object(sys, "argv", ["sync_icons.py"]),
                  patch.object(sync_icons, "extract", side_effect=extract),
                  patch.object(sync_icons, "fetch") as download):
                self.assertTrue(sync_icons.main())
                download.assert_not_called()
            self.assertEqual(json.loads(index.read_text(encoding="utf-8"))[0]["path"], path.name)

    def test_version_bump_archives_replaced_and_removed_icons(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "icons/poe2/skill").mkdir(parents=True)
            replaced_path = root / "icons/poe2/skill/fireball.webp"
            removed_path = root / "icons/poe2/skill/old_skill.webp"
            old_bytes = make_valid_webp(replaced_path, alt=False)
            rem_bytes = make_valid_webp(removed_path, alt=False)
            new_bytes = make_valid_webp(root / "new_tmp.webp", alt=True)

            previous = [
                {
                    "game": "poe2", "category": "skill", "group": "active",
                    "id": "Fireball", "path": "icons/poe2/skill/fireball.webp",
                    "url": "https://cdn.poe2db.tw/image/Art/2DArt/SkillIcons/Fireball.webp",
                    "sources": ["https://poe2db.tw/us/Skill_Gems"],
                    "bytes": len(old_bytes), "sha256": sha256(old_bytes).hexdigest(),
                },
                {
                    "game": "poe2", "category": "skill", "group": "active",
                    "id": "Old_Skill", "path": "icons/poe2/skill/old_skill.webp",
                    "url": "https://cdn.poe2db.tw/image/Art/2DArt/SkillIcons/OldSkill.webp",
                    "sources": ["https://poe2db.tw/us/Skill_Gems"],
                    "bytes": len(rem_bytes), "sha256": sha256(rem_bytes).hexdigest(),
                },
            ]
            current_listing = [
                {
                    "game": "poe2", "category": "skill", "group": "active",
                    "id": "Fireball", "path": "icons/poe2/skill/fireball.webp",
                    "url": "https://cdn.poe2db.tw/image/Art/2DArt/SkillIcons/Fireball.webp",
                    "sources": ["https://poe2db.tw/us/Skill_Gems"],
                    "version": "1.0.0",
                },
            ]
            with patch.object(sync_icons, "ROOT", root), patch.object(sync_icons, "fetch", return_value=new_bytes):
                merged = sync_icons.merge_catalog_icons(
                    current_listing, [], previous, [],
                    refreshed_games={"poe2"},
                    old_versions={"poe2": "0.5.5h"},
                    new_versions={"poe2": "1.0.0"},
                )
                by_path = {r["path"]: r for r in merged}
                self.assertEqual(by_path["icons/poe2/skill/old_skill.webp"]["status"], "archived")
                self.assertEqual(by_path["icons/poe2/skill/old_skill.webp"]["removed_in"], "1.0.0")
                self.assertTrue((root / "archive/poe2/0.5.5h/icons/poe2/skill/old_skill.webp").is_file())

                sync_icons.download(by_path["icons/poe2/skill/fireball.webp"], force_refresh=True, archive_version="0.5.5h")
                self.assertTrue((root / "archive/poe2/0.5.5h/icons/poe2/skill/fireball.webp").is_file())
                self.assertEqual(replaced_path.read_bytes(), new_bytes)
                self.assertEqual(
                    (root / "archive/poe2/0.5.5h/icons/poe2/skill/fireball.webp").read_bytes(),
                    old_bytes,
                )

    def test_jpeg_ui_assets_verified_and_corrupt_jpeg_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            jpg_path = root / "bg.jpg"
            if Image is not None:
                Image.new("RGB", (4, 4), (40, 30, 20)).save(jpg_path, format="JPEG")
                valid_jpg = jpg_path.read_bytes()
            else:
                valid_jpg = SAMPLE_JPEG
                jpg_path.write_bytes(valid_jpg)
            self.assertTrue(sync_icons.valid_image(jpg_path, valid_jpg))
            # HTML error page or truncated JPEG without EOI must fail verification.
            self.assertFalse(sync_icons.valid_image(jpg_path, b"<html>404 Not Found</html>"))
            self.assertFalse(sync_icons.valid_image(jpg_path, valid_jpg[:-4]))

    def test_gif_trailer_required_with_and_without_pillow(self):
        path = Path("ui.gif")
        data = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
        for backend in ([Image, None] if Image is not None else [None]):
            with self.subTest(pillow=backend is not None), patch.object(sync_icons, "Image", backend):
                self.assertTrue(sync_icons.valid_image(path, data))
                self.assertTrue(sync_icons.valid_image(path, data + b"\x00\r\n"))
                self.assertFalse(sync_icons.valid_image(path, data[:-1]))
                self.assertFalse(sync_icons.valid_image(path, data[:-2]))


if __name__ == "__main__":
    unittest.main()
