"""Offline unit tests for deploy/fetch.py.

Can be executed in isolated mode from the deploy directory:
    python -I -B test_fetch.py
"""

from __future__ import annotations

import email.message
import hashlib
import stat
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

_DEPLOY_DIR = str(Path(__file__).resolve().parent)
if _DEPLOY_DIR not in sys.path:
    sys.path.insert(0, _DEPLOY_DIR)

import fetch  # noqa: E402


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_headers(mapping: dict[str, str] | None = None) -> email.message.Message:
    msg = email.message.Message()
    if mapping:
        for key, value in mapping.items():
            msg[key] = value
    return msg


class _FakeResponse:
    """In-memory fake HTTP response implementing streaming read and context manager."""

    def __init__(
        self,
        status: int = 200,
        chunks: list[bytes] | None = None,
        headers: dict[str, str] | None = None,
        fail_after_chunks: int | None = None,
    ) -> None:
        self.status = status
        self.headers = _make_headers(headers)
        self._chunks = list(chunks or [])
        self._index = 0
        self._fail_after_chunks = fail_after_chunks
        self.read_sizes: list[int] = []
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        if self._fail_after_chunks is not None and self._index >= self._fail_after_chunks:
            raise OSError("Simulated network interruption")
        if self._index >= len(self._chunks):
            return b""
        chunk = self._chunks[self._index]
        self._index += 1
        return chunk

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


def _build_zip(
    zip_path: Path,
    entries: list[tuple[str, bytes, int | None, int | None]],
) -> Path:
    """Create a ZIP file with raw names (preserving backslashes), payloads, and metadata."""
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, external_attr, flag_bits in entries:
            info = zipfile.ZipInfo()
            info.filename = name
            if external_attr is not None:
                info.external_attr = external_attr
            if flag_bits is not None:
                info.flag_bits = flag_bits
            zf.writestr(info, data)
    return zip_path


class TestValidateUrlAndSha256(unittest.TestCase):
    def test_all_allowed_hosts_accepted(self) -> None:
        expected_hosts = {
            "github.com",
            "codeload.github.com",
            "objects.githubusercontent.com",
            "release-assets.githubusercontent.com",
            "raw.githubusercontent.com",
            "nodejs.org",
            "www.python.org",
            "python.org",
            "go.dev",
            "dl.google.com",
            "www.gyan.dev",
            "gyan.dev",
        }
        self.assertEqual(fetch.ALLOWED_HOSTS, expected_hosts)
        for host in expected_hosts:
            url = f"https://{host}/path/to/archive.zip"
            self.assertEqual(fetch.validate_url(url), url)
        self.assertEqual(
            fetch.validate_url("https://GITHUB.COM:443/org/repo.zip"),
            "https://GITHUB.COM:443/org/repo.zip",
        )

    def test_untrusted_urls_rejected(self) -> None:
        bad_urls = [
            "",
            "http://github.com/org/repo.zip",
            "file:///Windows/System32/cmd.exe",
            "ftp://github.com/file.zip",
            "https://evil.example/file.zip",
            "https://github.com.evil.example/file.zip",
            "https://notgithub.com/file.zip",
            "https://api.github.com/repos/org/repo",
            "https://github.com./org/repo.zip",
            "https://127.0.0.1/file.zip",
            "https://[::1]/file.zip",
            "https://github.com@evil.example/file.zip",
            "https://user:pass@github.com/file.zip",
            "https://github.com:8443/file.zip",
            "https://github.com:invalid/file.zip",
            "https://github.com\\@evil.example/file.zip",
            "https://github.com/file.zip\r\nX-Test: 1",
            " https://github.com/file.zip",
        ]
        for bad_url in bad_urls:
            with self.subTest(url=bad_url):
                with self.assertRaises(fetch.UntrustedURLError):
                    fetch.validate_url(bad_url)

    def test_sha256_validation(self) -> None:
        digest = _sha256_bytes(b"hello")
        self.assertEqual(fetch.normalize_sha256(digest.upper()), digest)
        for bad in ("", "abc", "g" * 64, "a" * 63, "a" * 65, "../" + "a" * 61):
            with self.subTest(sha256=bad):
                with self.assertRaises(ValueError):
                    fetch.normalize_sha256(bad)

    def test_https_opener_rejects_non_https_schemes(self) -> None:
        opener = fetch._build_https_opener()
        for scheme_url in ("http://github.com/a", "file:///temp/a", "ftp://github.com/a"):
            with self.subTest(url=scheme_url):
                req = urllib.request.Request(scheme_url)
                with self.assertRaises(urllib.error.URLError):
                    opener.open(req)


class TestFetch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache_dir = Path(self._tmp.name) / "cache"

    def test_offline_cache_hit_returns_verified_file_without_network(self) -> None:
        payload = b"offline cached release payload"
        digest = _sha256_bytes(payload)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cached_file = self.cache_dir / digest
        cached_file.write_bytes(payload)

        with mock.patch.object(
            fetch, "_open_no_redirect", side_effect=AssertionError("Network must not be called")
        ):
            result = fetch.fetch(
                "https://github.com/org/repo/releases/download/v1/app.zip",
                digest,
                self.cache_dir,
                offline=True,
            )

        self.assertEqual(result, cached_file)
        self.assertEqual(result.read_bytes(), payload)

    def test_offline_cache_miss_raises_without_network_or_side_effects(self) -> None:
        digest = _sha256_bytes(b"missing")
        with mock.patch.object(
            fetch, "_open_no_redirect", side_effect=AssertionError("Network must not be called")
        ):
            with self.assertRaises(fetch.OfflineCacheMissError):
                fetch.fetch(
                    "https://nodejs.org/dist/v22.0.0/node.zip",
                    digest,
                    self.cache_dir,
                    offline=True,
                )
        self.assertFalse(self.cache_dir.exists())

    def test_offline_corrupted_cache_rejected_and_preserved(self) -> None:
        expected = _sha256_bytes(b"expected content")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cached_file = self.cache_dir / expected
        cached_file.write_bytes(b"corrupted content")

        with mock.patch.object(
            fetch, "_open_no_redirect", side_effect=AssertionError("Network must not be called")
        ):
            with self.assertRaises(fetch.ChecksumMismatchError):
                fetch.fetch(
                    "https://go.dev/dl/go1.23.0.windows-amd64.zip",
                    expected,
                    self.cache_dir,
                    offline=True,
                )
        self.assertEqual(cached_file.read_bytes(), b"corrupted content")

    def test_offline_still_rejects_untrusted_url(self) -> None:
        payload = b"data"
        digest = _sha256_bytes(payload)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / digest).write_bytes(payload)

        with self.assertRaises(fetch.UntrustedURLError):
            fetch.fetch("https://evil.example/app.zip", digest, self.cache_dir, offline=True)

    def test_online_streaming_download_and_atomic_cache_write(self) -> None:
        chunks = [b"A" * 4096, b"B" * 4096, b"C" * 1234]
        payload = b"".join(chunks)
        digest = _sha256_bytes(payload)
        fake_resp = _FakeResponse(status=200, chunks=chunks)

        with mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp) as open_mock:
            result = fetch.fetch(
                "https://www.python.org/ftp/python/3.12.0/python-3.12.0-embed-amd64.zip",
                digest,
                self.cache_dir,
                offline=False,
            )

        open_mock.assert_called_once()
        self.assertTrue(fake_resp.closed)
        self.assertTrue(fake_resp.read_sizes)
        self.assertTrue(all(size == fetch.CHUNK_SIZE for size in fake_resp.read_sizes))
        self.assertEqual(result, self.cache_dir / digest)
        self.assertEqual(result.read_bytes(), payload)
        # No leftover temporary files after atomic rename.
        self.assertEqual([p.name for p in self.cache_dir.iterdir()], [digest])

    def test_online_reuses_valid_cache_without_network(self) -> None:
        payload = b"already cached"
        digest = _sha256_bytes(payload)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / digest).write_bytes(payload)

        with mock.patch.object(
            fetch, "_open_no_redirect", side_effect=AssertionError("Should reuse valid cache")
        ):
            result = fetch.fetch(
                "https://dl.google.com/dl/tool.zip",
                digest,
                self.cache_dir,
                offline=False,
            )
        self.assertEqual(result, self.cache_dir / digest)

    def test_online_trusted_redirect_chain_succeeds(self) -> None:
        payload = b"redirected binary payload"
        digest = _sha256_bytes(payload)
        seen_urls: list[str] = []

        responses = [
            _FakeResponse(
                status=302,
                headers={"Location": "https://objects.githubusercontent.com/step1"},
            ),
            _FakeResponse(
                status=307,
                headers={"Location": "/step2/final.zip"},
            ),
            _FakeResponse(status=200, chunks=[payload]),
        ]

        def fake_open(req: urllib.request.Request, timeout: float = 60.0) -> _FakeResponse:
            seen_urls.append(req.full_url)
            return responses.pop(0)

        with mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open):
            result = fetch.fetch(
                "https://github.com/org/repo/releases/download/v1/tool.zip",
                digest,
                self.cache_dir,
            )

        self.assertEqual(
            seen_urls,
            [
                "https://github.com/org/repo/releases/download/v1/tool.zip",
                "https://objects.githubusercontent.com/step1",
                "https://objects.githubusercontent.com/step2/final.zip",
            ],
        )
        self.assertEqual(result.read_bytes(), payload)

    def test_online_untrusted_redirect_targets_rejected(self) -> None:
        digest = _sha256_bytes(b"unused")
        bad_locations = [
            "https://evil.example/payload.zip",
            "http://objects.githubusercontent.com/downgrade.zip",
            "//evil.example/protocol-relative.zip",
            "https://user:pass@github.com/creds.zip",
        ]
        for location in bad_locations:
            with self.subTest(location=location):
                calls = 0

                def fake_open(
                    req: urllib.request.Request,
                    timeout: float = 60.0,
                    loc: str = location,
                ) -> _FakeResponse:
                    nonlocal calls
                    calls += 1
                    return _FakeResponse(status=302, headers={"Location": loc})

                with mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open):
                    with self.assertRaises(fetch.UntrustedURLError):
                        fetch.fetch("https://github.com/org/repo/a.zip", digest, self.cache_dir)
                self.assertEqual(calls, 1)

    def test_online_too_many_redirects_rejected(self) -> None:
        digest = _sha256_bytes(b"unused")

        def fake_open(req: urllib.request.Request, timeout: float = 60.0) -> _FakeResponse:
            return _FakeResponse(
                status=302,
                headers={"Location": "https://github.com/loop"},
            )

        with mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open):
            with self.assertRaises(fetch.FetchError):
                fetch.fetch("https://github.com/start", digest, self.cache_dir)

    def test_online_checksum_mismatch_cleans_temp_and_preserves_old_file(self) -> None:
        expected = _sha256_bytes(b"good payload")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        existing = self.cache_dir / expected
        existing.write_bytes(b"old corrupted bytes")

        fake_resp = _FakeResponse(status=200, chunks=[b"wrong payload"])
        with mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp):
            with self.assertRaises(fetch.ChecksumMismatchError):
                fetch.fetch("https://www.gyan.dev/ffmpeg/builds/a.zip", expected, self.cache_dir)

        self.assertEqual(existing.read_bytes(), b"old corrupted bytes")
        self.assertEqual([p.name for p in self.cache_dir.iterdir()], [expected])

    def test_online_corrupted_cache_atomically_replaced_on_valid_download(self) -> None:
        good_payload = b"fresh verified payload"
        expected = _sha256_bytes(good_payload)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        existing = self.cache_dir / expected
        existing.write_bytes(b"stale corrupted bytes")

        fake_resp = _FakeResponse(status=200, chunks=[good_payload])
        with mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp):
            result = fetch.fetch(
                "https://release-assets.githubusercontent.com/asset.zip",
                expected,
                self.cache_dir,
            )

        self.assertEqual(result, existing)
        self.assertEqual(existing.read_bytes(), good_payload)
        self.assertEqual([p.name for p in self.cache_dir.iterdir()], [expected])

    def test_online_stream_error_cleans_temp_file(self) -> None:
        expected = _sha256_bytes(b"complete payload")
        fake_resp = _FakeResponse(
            status=200,
            chunks=[b"partial", b"rest"],
            fail_after_chunks=1,
        )
        with mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp):
            with self.assertRaises(OSError):
                fetch.fetch("https://raw.githubusercontent.com/a/b/c", expected, self.cache_dir)

        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_online_non_200_status_raises(self) -> None:
        digest = _sha256_bytes(b"x")
        fake_resp = _FakeResponse(status=404)
        with mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp):
            with self.assertRaises(fetch.FetchError):
                fetch.fetch("https://gyan.dev/missing.zip", digest, self.cache_dir)


class TestExtractZip(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_extract_valid_archive_to_new_directory(self) -> None:
        archive = _build_zip(
            self.root / "good.zip",
            [
                ("app/", b"", None, None),
                ("app/bin/tool.txt", b"tool-data", None, None),
                ("app/config.json", b'{"ok": true}', None, None),
                ("app/.gitignore", b"*.log\n", None, None),
                ("app/empty_dir/", b"", None, None),
            ],
        )
        dest = self.root / "out" / "release"
        fetch.extract_zip(archive, dest)

        self.assertEqual((dest / "app" / "bin" / "tool.txt").read_bytes(), b"tool-data")
        self.assertEqual((dest / "app" / "config.json").read_bytes(), b'{"ok": true}')
        self.assertEqual((dest / "app" / ".gitignore").read_bytes(), b"*.log\n")
        self.assertTrue((dest / "app" / "empty_dir").is_dir())
        # No leftover staging directories next to dest.
        self.assertEqual([p.name for p in dest.parent.iterdir()], ["release"])

    def test_extract_refuses_existing_directory_and_preserves_old_files(self) -> None:
        archive = _build_zip(self.root / "good.zip", [("a.txt", b"new", None, None)])
        dest = self.root / "existing_dir"
        dest.mkdir()
        old_file = dest / "keep.txt"
        old_file.write_text("old-content", encoding="utf-8")

        with self.assertRaises(fetch.DestinationExistsError):
            fetch.extract_zip(archive, dest)

        self.assertEqual(old_file.read_text(encoding="utf-8"), "old-content")
        self.assertFalse((dest / "a.txt").exists())

    def test_extract_refuses_existing_file(self) -> None:
        archive = _build_zip(self.root / "good.zip", [("a.txt", b"new", None, None)])
        dest = self.root / "existing_file"
        dest.write_text("do-not-clobber", encoding="utf-8")

        with self.assertRaises(fetch.DestinationExistsError):
            fetch.extract_zip(archive, dest)

        self.assertEqual(dest.read_text(encoding="utf-8"), "do-not-clobber")

    def test_extract_rejects_zip_slip_and_absolute_paths(self) -> None:
        unsafe_names = [
            "../escape.txt",
            "sub/../../escape.txt",
            "..\\escape.txt",
            "sub\\..\\..\\escape.txt",
            "/etc/passwd",
            "\\Windows\\System32\\evil.dll",
            "C:\\evil.txt",
            "C:/evil.txt",
            "C:relative.txt",
            "./dot.txt",
            "a/./b.txt",
            "a//b.txt",
            "sub\\trailing\\\\",
        ]
        for index, bad_name in enumerate(unsafe_names):
            with self.subTest(name=bad_name):
                archive = _build_zip(
                    self.root / f"slip_{index}.zip",
                    [(bad_name, b"evil", None, None)],
                )
                dest = self.root / f"dest_slip_{index}"
                with self.assertRaises(fetch.UnsafeArchiveError):
                    fetch.extract_zip(archive, dest)
                self.assertFalse(dest.exists())

    def test_validate_zip_member_rejects_raw_windows_backslash_hazards(self) -> None:
        raw_names = [
            "..\\escape.txt",
            "sub\\..\\..\\escape.txt",
            "\\\\server\\share\\evil.txt",
            "\\\\?\\C:\\evil.txt",
            "C:\\evil.txt",
            "dir\\",
        ]
        for raw_name in raw_names:
            with self.subTest(name=raw_name):
                info = zipfile.ZipInfo()
                info.filename = raw_name
                with self.assertRaises(fetch.UnsafeArchiveError):
                    fetch._validate_zip_member(info)

    def test_extract_rejects_unc_and_device_paths(self) -> None:
        unc_names = [
            "\\\\server\\share\\evil.txt",
            "//server/share/evil.txt",
            "\\\\?\\C:\\evil.txt",
            "\\\\.\\pipe\\evil",
        ]
        for index, bad_name in enumerate(unc_names):
            with self.subTest(name=bad_name):
                archive = _build_zip(
                    self.root / f"unc_{index}.zip",
                    [(bad_name, b"evil", None, None)],
                )
                dest = self.root / f"dest_unc_{index}"
                with self.assertRaises(fetch.UnsafeArchiveError):
                    fetch.extract_zip(archive, dest)
                self.assertFalse(dest.exists())

    def test_extract_rejects_ads_and_illegal_windows_names(self) -> None:
        bad_names = [
            "readme.txt:hidden.exe",
            "readme.txt:Zone.Identifier:$DATA",
            "dir:stream/file.txt",
            ":stream",
            "bad<char>.txt",
            "bad|pipe.txt",
            "bad?mark.txt",
            "bad*star.txt",
            'bad"quote.txt',
            "trailing_dot.",
            "trailing_space ",
            "sub/trailing_dot./file.txt",
            "ctrl\x01char.txt",
        ]
        for index, bad_name in enumerate(bad_names):
            with self.subTest(name=bad_name):
                archive = _build_zip(
                    self.root / f"ads_{index}.zip",
                    [(bad_name, b"evil", None, None)],
                )
                dest = self.root / f"dest_ads_{index}"
                with self.assertRaises(fetch.UnsafeArchiveError):
                    fetch.extract_zip(archive, dest)
                self.assertFalse(dest.exists())

    def test_extract_rejects_windows_reserved_device_names(self) -> None:
        reserved_names = [
            "CON",
            "con.txt",
            "PRN",
            "Aux.json",
            "nul.tar.gz",
            "sub/COM1.log",
            "LPT9/file.txt",
            "COM0",
            "AUX .txt",
        ]
        for index, bad_name in enumerate(reserved_names):
            with self.subTest(name=bad_name):
                archive = _build_zip(
                    self.root / f"res_{index}.zip",
                    [(bad_name, b"evil", None, None)],
                )
                dest = self.root / f"dest_res_{index}"
                with self.assertRaises(fetch.UnsafeArchiveError):
                    fetch.extract_zip(archive, dest)
                self.assertFalse(dest.exists())

    def test_extract_rejects_case_and_file_dir_collisions(self) -> None:
        collision_sets = [
            [("README.md", b"1", None, None), ("readme.md", b"2", None, None)],
            [("Dir/a.txt", b"1", None, None), ("dir/b.txt", b"2", None, None)],
            [("dir/Foo.txt", b"1", None, None), ("DIR/foo.txt", b"2", None, None)],
            [("dup.txt", b"1", None, None), ("dup.txt", b"2", None, None)],
            [("item", b"1", None, None), ("ITEM/child.txt", b"2", None, None)],
            [("item/child.txt", b"1", None, None), ("ITEM", b"2", None, None)],
        ]
        for index, entries in enumerate(collision_sets):
            with self.subTest(index=index):
                archive = _build_zip(self.root / f"col_{index}.zip", entries)
                dest = self.root / f"dest_col_{index}"
                with self.assertRaises(fetch.UnsafeArchiveError):
                    fetch.extract_zip(archive, dest)
                self.assertFalse(dest.exists())

    def test_extract_rejects_symlinks_special_files_and_reparse_points(self) -> None:
        symlink_attr = (stat.S_IFLNK | 0o777) << 16
        fifo_attr = (stat.S_IFIFO | 0o644) << 16
        reparse_attr = 0x0400
        bad_entries = [
            ("link.txt", b"../target.txt", symlink_attr, None),
            ("pipe.fifo", b"", fifo_attr, None),
            ("junction", b"", reparse_attr, None),
            ("dir_with_data/", b"unexpected", None, None),

        ]
        for index, entry in enumerate(bad_entries):
            with self.subTest(name=entry[0]):
                archive = _build_zip(self.root / f"sym_{index}.zip", [entry])
                dest = self.root / f"dest_sym_{index}"
                with self.assertRaises(fetch.UnsafeArchiveError):
                    fetch.extract_zip(archive, dest)
                self.assertFalse(dest.exists())

    def test_encrypted_header(self):
        # writestr normalizes flag_bits, so set the input header on the read side.
        info = zipfile.ZipInfo("encrypted.txt")
        info.flag_bits |= 1
        with self.assertRaises(fetch.UnsafeArchiveError):
            fetch._validate_zip_member(info)

    def test_write_failure_cleans_only_staging_dir_and_keeps_sibling_files(self) -> None:
        work = self.root / "work"
        work.mkdir()
        sibling_file = work / "keep.txt"
        sibling_file.write_text("precious-old-file", encoding="utf-8")
        sibling_dir = work / "old_release"
        sibling_dir.mkdir()
        (sibling_dir / "old.bin").write_bytes(b"old-version")

        archive = _build_zip(
            self.root / "two_files.zip",
            [
                ("a.txt", b"first", None, None),
                ("b.txt", b"second", None, None),
            ],
        )
        dest = work / "new_release"

        real_copy = fetch._copy_stream
        call_count = 0

        def fail_on_second(src, dst, chunk_size=fetch.CHUNK_SIZE):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise OSError("Simulated disk full")
            return real_copy(src, dst, chunk_size)

        with mock.patch.object(fetch, "_copy_stream", side_effect=fail_on_second):
            with self.assertRaises(OSError):
                fetch.extract_zip(archive, dest)

        self.assertFalse(dest.exists())
        self.assertEqual(sibling_file.read_text(encoding="utf-8"), "precious-old-file")
        self.assertEqual((sibling_dir / "old.bin").read_bytes(), b"old-version")
        # Staging directory must be completely removed.
        self.assertEqual(sorted(p.name for p in work.iterdir()), ["keep.txt", "old_release"])


class PublishTests(unittest.TestCase):
    def test_busy_tree_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "stage"
            dest = Path(tmp) / "dest"
            stage.mkdir()
            rename = fetch.os.rename
            with mock.patch.object(fetch.os, "rename", side_effect=PermissionError()), mock.patch.object(fetch.time, "sleep") as pause:
                with self.assertRaises(PermissionError):
                    fetch.publish_directory(stage, dest)
                self.assertEqual(pause.call_count, 6)
            with mock.patch.object(fetch.os, "rename", side_effect=[PermissionError(), None]) as attempt:
                fetch.publish_directory(stage, dest)
                self.assertEqual(attempt.call_count, 2)
            rename(stage, dest)
            with self.assertRaises(fetch.DestinationExistsError):
                fetch.publish_directory(stage, dest)


if __name__ == "__main__":
    unittest.main()
