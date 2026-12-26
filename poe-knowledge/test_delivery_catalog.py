"""Unit tests for delivery_catalog."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import delivery_catalog
from delivery_catalog import (
    ALLOWED_CATEGORIES,
    MANIFEST_FILENAME,
    format_delivery_title,
    iter_deliveries,
)


class _FakeStat:
    """Wrapper around os.stat_result allowing selective attribute overrides."""

    def __init__(self, base_stat: os.stat_result, **overrides: object) -> None:
        self._base = base_stat
        self._overrides = overrides

    def __getattr__(self, name: str) -> object:
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._base, name)


class _CatalogTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def _write_file(self, rel_path: str, content: str = "ok") -> Path:
        target = self.base / Path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def _write_manifest(self, entries: object, *, encoding: str = "utf-8") -> Path:
        manifest = self.base / MANIFEST_FILENAME
        manifest.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding=encoding)
        return manifest


class TestTitleFormatting(unittest.TestCase):
    def test_date_prefix_and_suffix_and_underscores(self) -> None:
        self.assertEqual(format_delivery_title("2026-12-19_攻略"), "攻略_2026-12-19")
        self.assertEqual(format_delivery_title("攻略_2026-12-19"), "攻略_2026-12-19")
        self.assertEqual(
            format_delivery_title("2026-12-19_PoE2_血法_攻略_v2"),
            "PoE2_血法_攻略_v2_2026-12-19",
        )
        self.assertEqual(
            format_delivery_title("PoE2_血法_攻略_v2_2026-12-19"),
            "PoE2_血法_攻略_v2_2026-12-19",
        )

    def test_custom_title_replaces_only_name_part(self) -> None:
        self.assertEqual(
            format_delivery_title("2026-12-19_poe2_raw_slug", "血法开荒攻略"),
            "血法开荒攻略_2026-12-19",
        )
        self.assertEqual(
            format_delivery_title("poe2_raw_slug_2026-12-19", "  血法_开荒攻略  "),
            "血法_开荒攻略_2026-12-19",
        )
        self.assertEqual(
            format_delivery_title("2026-12-19_原始名", "   "),
            "原始名_2026-12-19",
        )
        self.assertEqual(
            format_delivery_title("2026-12-19_原始名", None),
            "原始名_2026-12-19",
        )

    def test_no_date_and_invalid_date_and_date_only(self) -> None:
        self.assertEqual(format_delivery_title("plain_project"), "plain_project")
        self.assertEqual(format_delivery_title("plain_project", "中文名"), "中文名")
        self.assertEqual(format_delivery_title("2026-13-45_bad_date"), "2026-13-45_bad_date")
        self.assertEqual(format_delivery_title("2026-12-19", "纯日期目录"), "纯日期目录_2026-12-19")
        self.assertEqual(format_delivery_title("2026-12-19"), "2026-12-19")


class TestIterDeliveriesCore(_CatalogTestCase):
    def test_all_allowed_categories_and_explicit_manifest_only(self) -> None:
        entries = []
        for idx, category in enumerate(sorted(ALLOWED_CATEGORIES), start=1):
            project = f"2026-12-1{idx}_demo_{category}"
            self._write_file(f"{category}/{project}/main.txt")
            self._write_file(f"{category}/{project}/unlisted.txt")
            entries.append({"path": f"{category}/{project}", "files": ["main.txt"]})

        # Unregistered project in a valid category must never be scanned or yielded.
        self._write_file("doc/2026-12-25_unregistered/secret.html")
        self._write_manifest(entries, encoding="utf-8-sig")

        scanned_dirs: list[Path] = []
        real_listdir = os.listdir

        def spy_listdir(path: os.PathLike[str] | str) -> object:
            scanned_dirs.append(Path(path))
            return real_listdir(path)

        with mock.patch.object(delivery_catalog.os, "listdir", side_effect=spy_listdir):
            results = list(iter_deliveries(self.base))

        self.assertEqual(scanned_dirs, [])
        self.assertEqual(len(results), len(ALLOWED_CATEGORIES))
        for idx, (category, (item, title, files)) in enumerate(
            zip(sorted(ALLOWED_CATEGORIES), results),
            start=1,
        ):
            expected_dir = self.base / category / f"2026-12-1{idx}_demo_{category}"
            self.assertEqual(item, expected_dir)
            self.assertEqual(title, f"demo_{category}_2026-12-1{idx}")
            self.assertEqual(files, [expected_dir / "main.txt"])

    def test_globs_dedup_order_and_bracket_filenames(self) -> None:
        proj = "doc/2026-12-19_幻境_刷图"
        f_index = self._write_file(f"{proj}/index.html")
        f_other = self._write_file(f"{proj}/guide.html")
        f_sub1 = self._write_file(f"{proj}/assets/page_1.png")
        f_sub2 = self._write_file(f"{proj}/assets/page_2.png")
        self._write_file(f"{proj}/assets/page_9.png")
        f_bracket = self._write_file(f"{proj}/[PoE2]装备卡.png")
        self._write_file(f"{proj}/P装备卡.png")
        self._write_file(f"{proj}/nested/deep/skip.html")
        (self.base / proj / "subdir.html").mkdir(parents=True, exist_ok=True)

        self._write_manifest(
            [
                {
                    "path": proj,
                    "title": "幻境刷图攻略",
                    "files": [
                        "index.html",
                        "*.html",
                        "assets/page_[12].png",
                        "[PoE2]装备卡.png",
                    ],
                }
            ]
        )

        results = list(iter_deliveries(self.base))
        self.assertEqual(len(results), 1)
        item, title, files = results[0]
        self.assertEqual(item, self.base / proj)
        self.assertEqual(title, "幻境刷图攻略_2026-12-19")
        self.assertEqual(files, [f_index, f_other, f_sub1, f_sub2, f_bracket])

    def test_backslash_and_trailing_slash_in_manifest(self) -> None:
        f_doc = self._write_file("doc/2026-12-19_win/sub/report.html")
        self._write_manifest(
            [
                {
                    "path": "doc\\2026-12-19_win\\",
                    "files": ["sub\\*.html"],
                }
            ]
        )
        results = list(iter_deliveries(self.base))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][2], [f_doc])


class TestSecurityAndBoundaries(_CatalogTestCase):
    def test_rejects_disallowed_category_wrong_depth_and_traversal_paths(self) -> None:
        self._write_file("other/2026-12-19_bad/a.txt")
        self._write_file("doc/2026-12-19_good/sub/deep.txt")
        self._write_file("doc/2026-12-19_good/ok.txt")
        self._write_file("doc/root_file.txt")

        self._write_manifest(
            [
                {"path": "other/2026-12-19_bad", "files": ["a.txt"]},
                {"path": "DOC/2026-12-19_good", "files": ["ok.txt"]},
                {"path": "doc", "files": ["root_file.txt"]},
                {"path": "doc/2026-12-19_good/sub", "files": ["deep.txt"]},
                {"path": "doc/../doc/2026-12-19_good", "files": ["ok.txt"]},
                {"path": "../doc/2026-12-19_good", "files": ["ok.txt"]},
                {"path": "/doc/2026-12-19_good", "files": ["ok.txt"]},
                {"path": "C:/doc/2026-12-19_good", "files": ["ok.txt"]},
                {"path": "C:doc/2026-12-19_good", "files": ["ok.txt"]},
                {"path": "\\\\server\\share\\doc", "files": ["ok.txt"]},
                {"path": "doc/.", "files": ["ok.txt"]},
                {"path": "doc/..", "files": ["ok.txt"]},
                {"path": "doc/2026-12-19_good", "files": ["ok.txt"]},
            ]
        )

        results = list(iter_deliveries(self.base))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], self.base / "doc" / "2026-12-19_good")

    def test_forbids_recursive_double_star_glob(self) -> None:
        self._write_file("doc/2026-12-19_rec/a.html")
        self._write_file("doc/2026-12-19_rec/sub/b.html")
        self._write_file("doc/2026-12-19_rec/sub/deep/c.html")
        self._write_manifest(
            [
                {
                    "path": "doc/2026-12-19_rec",
                    "files": ["**/*.html", "**", "sub/**/*.html", "a**b.html"],
                }
            ]
        )
        self.assertEqual(list(iter_deliveries(self.base)), [])

    def test_filters_hidden_git_node_modules_and_cross_project_patterns(self) -> None:
        ok_file = self._write_file("doc/2026-12-19_proj/ok.html")
        self._write_file("doc/2026-12-19_proj/.secret.html")
        self._write_file("doc/2026-12-19_proj/.hidden_dir/leak.html")
        self._write_file("doc/2026-12-19_proj/.git/config")
        self._write_file("doc/2026-12-19_proj/node_modules/pkg/index.html")
        self._write_file("doc/2026-12-19_proj/sub/.git/HEAD")
        self._write_file("doc/2026-12-19_proj/sub/node_modules/a.html")
        self._write_file("doc/2026-12-20_other/other.html")
        self._write_file("doc/.hidden_proj/ok.html")
        self._write_file("doc/.git/ok.html")
        self._write_file("doc/node_modules/ok.html")

        self._write_manifest(
            [
                {"path": "doc/.hidden_proj", "files": ["ok.html"]},
                {"path": "doc/.git", "files": ["ok.html"]},
                {"path": "doc/node_modules", "files": ["ok.html"]},
                {
                    "path": "doc/2026-12-19_proj",
                    "files": [
                        "*.html",
                        ".secret.html",
                        ".*",
                        ".hidden_dir/leak.html",
                        "*/*.html",
                        "*/*/*.html",
                        ".git/config",
                        "node_modules/pkg/index.html",
                        "sub/.git/HEAD",
                        "sub/node_modules/a.html",
                        "../2026-12-20_other/other.html",
                        "sub/../../2026-12-20_other/other.html",
                        "./ok.html",
                        "/etc/passwd",
                        "C:/Windows/win.ini",
                    ],
                },
            ]
        )

        results = list(iter_deliveries(self.base))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][2], [ok_file])

    def test_simulated_symlink_junction_and_windows_hidden_filtering(self) -> None:
        ok_file = self._write_file("doc/2026-12-19_safe/ok.txt")
        fake_symlink_file = self._write_file("doc/2026-12-19_safe/sym_file.txt")
        fake_hidden_file = self._write_file("doc/2026-12-19_safe/win_hidden.txt")
        self._write_file("doc/2026-12-19_safe/junc_dir/inside.txt")
        self._write_file("doc/2026-12-19_junc_proj/a.txt")

        junc_dir = self.base / "doc" / "2026-12-19_safe" / "junc_dir"
        junc_proj = self.base / "doc" / "2026-12-19_junc_proj"

        self._write_manifest(
            [
                {"path": "doc/2026-12-19_junc_proj", "files": ["a.txt"]},
                {
                    "path": "doc/2026-12-19_safe",
                    "files": [
                        "*.txt",
                        "sym_file.txt",
                        "win_hidden.txt",
                        "junc_dir/inside.txt",
                        "*/inside.txt",
                    ],
                },
            ]
        )

        real_lstat = os.lstat

        def fake_lstat_safe(path: Path) -> object:
            try:
                st = real_lstat(path)
            except OSError:
                return None
            norm = os.path.normcase(str(path))
            if norm == os.path.normcase(str(fake_symlink_file)):
                return _FakeStat(st, st_mode=stat.S_IFLNK | 0o777)
            if norm == os.path.normcase(str(fake_hidden_file)):
                return _FakeStat(st, st_file_attributes=0x2)
            if norm in (
                os.path.normcase(str(junc_dir)),
                os.path.normcase(str(junc_proj)),
            ):
                return _FakeStat(st, st_reparse_tag=0xA0000003)
            return st

        with mock.patch.object(delivery_catalog, "_lstat_safe", side_effect=fake_lstat_safe):
            results = list(iter_deliveries(self.base))

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], self.base / "doc" / "2026-12-19_safe")
        self.assertEqual(results[0][2], [ok_file])

    @unittest.skipUnless(os.name == "nt", "Windows-only NTFS junction and hidden attribute test")
    def test_real_windows_junction_and_hidden_attribute(self) -> None:
        import _winapi

        target_proj = self.base / "doc" / "2026-12-20_other"
        self._write_file("doc/2026-12-20_other/secret.txt")
        ok_file = self._write_file("doc/2026-12-19_real/ok.txt")
        hidden_file = self._write_file("doc/2026-12-19_real/hidden.txt")

        kernel32 = ctypes.windll.kernel32
        self.assertTrue(kernel32.SetFileAttributesW(str(hidden_file), 0x2))
        self.addCleanup(lambda: kernel32.SetFileAttributesW(str(hidden_file), 0x80))

        cat_junction = self.base / "video"
        proj_junction = self.base / "doc" / "2026-12-19_proj_junc"
        sub_junction = self.base / "doc" / "2026-12-19_real" / "sub_junc"
        _winapi.CreateJunction(str(self.base / "doc"), str(cat_junction))
        self.addCleanup(lambda: os.rmdir(str(cat_junction)) if cat_junction.exists() else None)
        _winapi.CreateJunction(str(target_proj), str(proj_junction))
        self.addCleanup(lambda: os.rmdir(str(proj_junction)) if proj_junction.exists() else None)
        _winapi.CreateJunction(str(target_proj), str(sub_junction))
        self.addCleanup(lambda: os.rmdir(str(sub_junction)) if sub_junction.exists() else None)

        self._write_manifest(
            [
                {"path": "video/2026-12-19_real", "files": ["ok.txt"]},
                {"path": "doc/2026-12-19_proj_junc", "files": ["secret.txt"]},
                {
                    "path": "doc/2026-12-19_real",
                    "files": [
                        "*.txt",
                        "hidden.txt",
                        "sub_junc/secret.txt",
                        "*/secret.txt",
                    ],
                },
            ]
        )

        results = list(iter_deliveries(self.base))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], self.base / "doc" / "2026-12-19_real")
        self.assertEqual(results[0][2], [ok_file])

    def test_real_hardlink_cannot_publish_an_unlisted_file(self) -> None:
        private = self._write_file("doc/local/private.txt")
        allowed = self._write_file("doc/public/ok.txt")
        os.link(private, allowed.parent / "alias.txt")
        self._write_manifest([{"path":"doc/public","files":["*.txt"]}])
        items = list(iter_deliveries(self.base))
        self.assertEqual(len(items),1)
        self.assertEqual(items[0][2],[allowed])

    def test_real_symlinks_when_supported(self) -> None:
        other_file = self._write_file("doc/2026-12-20_other/secret.txt")
        ok_file = self._write_file("doc/2026-12-19_sym/ok.txt")
        file_link = self.base / "doc" / "2026-12-19_sym" / "link.txt"
        dir_link = self.base / "doc" / "2026-12-19_sym" / "dir_link"
        try:
            os.symlink(other_file, file_link)
            os.symlink(other_file.parent, dir_link, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", 0) != 1314:
                raise
            self.skipTest("Windows privilege 1314: genuine symbolic links unavailable")

        self._write_manifest(
            [
                {
                    "path": "doc/2026-12-19_sym",
                    "files": ["*.txt", "link.txt", "dir_link/secret.txt", "*/secret.txt"],
                }
            ]
        )
        results = list(iter_deliveries(self.base))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][2], [ok_file])


class TestMissingEmptyAndManifestErrors(_CatalogTestCase):
    def test_missing_base_dir_or_missing_manifest_returns_empty(self) -> None:
        self.assertEqual(list(iter_deliveries(self.base / "does_not_exist")), [])
        self.assertEqual(list(iter_deliveries(self.base)), [])

    def test_empty_and_missing_projects_safely_skipped(self) -> None:
        ok_file = self._write_file("data/2026-12-19_valid/table.csv")
        (self.base / "data" / "2026-12-19_empty_dir").mkdir(parents=True, exist_ok=True)
        self._write_file("data/2026-12-19_file_not_dir", "not a dir")

        self._write_manifest(
            [
                "not_a_dict",
                {"path": "data/2026-12-19_missing", "files": ["a.csv"]},
                {"path": "data/2026-12-19_empty_dir", "files": ["*.csv"]},
                {"path": "data/2026-12-19_file_not_dir", "files": ["a.csv"]},
                {"path": "data/2026-12-19_valid", "files": []},
                {"path": "data/2026-12-19_valid"},
                {"path": "data/2026-12-19_valid", "files": ["missing.csv"]},
                {"path": "data/2026-12-19_valid", "files": [123, "table.csv"]},
            ]
        )

        results = list(iter_deliveries(self.base))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], self.base / "data" / "2026-12-19_valid")
        self.assertEqual(results[0][1], "valid_2026-12-19")
        self.assertEqual(results[0][2], [ok_file])

    def test_invalid_manifest_json_or_non_array_raises_value_error(self) -> None:
        (self.base / MANIFEST_FILENAME).write_text("{not valid json", encoding="utf-8")
        with self.assertRaises(ValueError):
            list(iter_deliveries(self.base))

        self._write_manifest({"path": "doc/2026-12-19_a", "files": ["a.txt"]})
        with self.assertRaises(ValueError):
            list(iter_deliveries(self.base))


if __name__ == "__main__":
    unittest.main()
