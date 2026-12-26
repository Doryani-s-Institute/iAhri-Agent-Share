"""Offline unit tests for deploy/fetch.py.

Can be executed in isolated mode from the deploy directory:
    python -I -B test_fetch.py
"""

from __future__ import annotations

import email.message
import hashlib
import ssl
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


class _FakeClock:
    """Deterministic simulated monotonic clock and sleep recorder."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _FakeResponse:
    """In-memory fake HTTP response implementing streaming read and context manager."""

    def __init__(
        self,
        status: int = 200,
        chunks: list[bytes] | None = None,
        headers: dict[str, str] | None = None,
        fail_after_chunks: int | None = None,
        *,
        clock: _FakeClock | None = None,
        chunk_delay: float = 0.0,
        chunk_delays: list[float] | None = None,
        fail_exc: BaseException | None = None,
        fail_delay: float = 0.0,
    ) -> None:
        self.status = status
        self.headers = _make_headers(headers)
        self._chunks = list(chunks or [])
        self._index = 0
        self._fail_after_chunks = fail_after_chunks
        self._clock = clock
        self._chunk_delay = chunk_delay
        self._chunk_delays = list(chunk_delays) if chunk_delays is not None else None
        self._fail_exc = fail_exc
        self._fail_delay = fail_delay
        self.read_sizes: list[int] = []
        self.closed = False

    def _next_chunk(self, size: int) -> bytes:
        self.read_sizes.append(size)
        if self._fail_after_chunks is not None and self._index >= self._fail_after_chunks:
            if self._clock is not None and self._fail_delay:
                self._clock.advance(self._fail_delay)
            raise self._fail_exc or OSError("Simulated network interruption")
        if self._index >= len(self._chunks):
            return b""
        if self._clock is not None:
            delay = (
                self._chunk_delays[self._index]
                if self._chunk_delays is not None and self._index < len(self._chunk_delays)
                else self._chunk_delay
            )
            if delay:
                self._clock.advance(delay)
        chunk = self._chunks[self._index]
        self._index += 1
        return chunk

    def read(self, size: int = -1) -> bytes:
        return self._next_chunk(size)

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


class _FakeRead1Response(_FakeResponse):
    """Fake response exposing read1() like http.client.HTTPResponse."""

    def read1(self, size: int = -1) -> bytes:
        return self._next_chunk(size)

    def read(self, size: int = -1) -> bytes:
        raise AssertionError("read1() should be preferred over read() when available")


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

    def test_https_opener_enforces_tls12_and_cert_verification(self) -> None:
        opener = fetch._build_https_opener()
        https_handlers = [
            h for h in opener.handlers if isinstance(h, urllib.request.HTTPSHandler)
        ]
        self.assertEqual(len(https_handlers), 1)
        context = https_handlers[0]._context
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)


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
        clock = _FakeClock()

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            return _FakeResponse(
                status=200,
                chunks=[b"partial", b"rest"],
                fail_after_chunks=1,
            )

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(OSError) as ctx:
                fetch.fetch("https://raw.githubusercontent.com/a/b/c", expected, self.cache_dir)

        self.assertIsInstance(ctx.exception, fetch.DownloadError)
        self.assertEqual(list(self.cache_dir.iterdir()), [])
        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF, fetch.RETRY_BACKOFF * 2])

    def test_online_non_200_status_raises(self) -> None:
        digest = _sha256_bytes(b"x")
        fake_resp = _FakeResponse(status=404)
        with (
            mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp) as open_mock,
            mock.patch.object(fetch.time, "sleep") as sleep_mock,
        ):
            with self.assertRaises(fetch.FetchError):
                fetch.fetch("https://gyan.dev/missing.zip", digest, self.cache_dir)
        open_mock.assert_called_once()
        sleep_mock.assert_not_called()


class TestFetchLimitsAndRetries(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache_dir = Path(self._tmp.name) / "cache"

    def test_slow_trickle_aborts_with_diagnostic_and_cleans_temp(self) -> None:
        clock = _FakeClock()
        expected = _sha256_bytes(b"never completes")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        existing = self.cache_dir / expected
        existing.write_bytes(b"stale cache")
        calls = 0

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(
                status=200,
                chunks=[b"x" * 100] * 40,
                headers={"Content-Length": str(10 * 1024 * 1024)},
                clock=clock,
                chunk_delay=1.0,
            )

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.SlowDownloadError) as ctx:
                fetch.fetch(
                    "https://objects.githubusercontent.com/assets/big.zip",
                    expected,
                    self.cache_dir,
                )

        self.assertIsInstance(ctx.exception, fetch.DownloadTimeoutError)
        self.assertIsInstance(ctx.exception, fetch.FetchError)
        msg = str(ctx.exception)
        self.assertIn("too slow", msg)
        self.assertIn("https://objects.githubusercontent.com/assets/big.zip", msg)
        self.assertIn("attempt 3/3", msg)
        self.assertEqual(calls, 3)
        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF, fetch.RETRY_BACKOFF * 2])
        # Stale cache preserved and no leftover .tmp files.
        self.assertEqual(existing.read_bytes(), b"stale cache")
        self.assertEqual([p.name for p in self.cache_dir.iterdir()], [expected])

    def test_fast_start_then_trickle_still_aborts(self) -> None:
        clock = _FakeClock()
        expected = _sha256_bytes(b"never completes")
        chunks = [b"F" * (1024 * 1024)] + [b"t" * 64] * 35
        delays = [0.5] + [1.0] * 35

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            return _FakeResponse(
                status=200,
                chunks=chunks,
                clock=clock,
                chunk_delays=delays,
            )

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.SlowDownloadError):
                fetch.fetch(
                    "https://github.com/org/repo/releases/download/v1/big.zip",
                    expected,
                    self.cache_dir,
                    max_retries=0,
                )

        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_read1_preferred_over_read_for_trickle_detection(self) -> None:
        clock = _FakeClock()
        expected = _sha256_bytes(b"unused")
        fake_resp = _FakeRead1Response(
            status=200,
            chunks=[b"a" * 32] * 35,
            clock=clock,
            chunk_delay=1.0,
        )

        with (
            mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.SlowDownloadError):
                fetch.fetch(
                    "https://nodejs.org/dist/v22.0.0/node.zip",
                    expected,
                    self.cache_dir,
                    max_retries=0,
                )

        self.assertTrue(fake_resp.closed)
        self.assertEqual(len(fake_resp.read_sizes), 30)

    def test_slow_but_valid_network_succeeds(self) -> None:
        clock = _FakeClock()
        # 16 KiB/s (2x LOW_SPEED_LIMIT) sustained over 120 simulated seconds.
        chunks = [b"S" * (16 * 1024)] * 120
        payload = b"".join(chunks)
        digest = _sha256_bytes(payload)
        fake_resp = _FakeRead1Response(
            status=200,
            chunks=chunks,
            headers={"Content-Length": str(len(payload))},
            clock=clock,
            chunk_delay=1.0,
        )

        with (
            mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp) as open_mock,
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            result = fetch.fetch(
                "https://go.dev/dl/go1.23.0.windows-amd64.zip",
                digest,
                self.cache_dir,
            )

        open_mock.assert_called_once()
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(result.read_bytes(), payload)

    def test_slow_bursty_network_succeeds(self) -> None:
        clock = _FakeClock()
        # Slow network pausing 15s between 256 KiB bursts (~17 KiB/s average).
        chunks = [b"B" * (256 * 1024)] * 4
        payload = b"".join(chunks)
        digest = _sha256_bytes(payload)
        fake_resp = _FakeResponse(
            status=200,
            chunks=chunks,
            clock=clock,
            chunk_delay=15.0,
        )

        with (
            mock.patch.object(fetch, "_open_no_redirect", return_value=fake_resp) as open_mock,
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            result = fetch.fetch(
                "https://www.gyan.dev/ffmpeg/builds/ffmpeg.zip",
                digest,
                self.cache_dir,
            )

        open_mock.assert_called_once()
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(result.read_bytes(), payload)

    def test_total_timeout_aborts_steady_download_without_retry(self) -> None:
        clock = _FakeClock()
        # Steady 16 KiB/s (above LOW_SPEED_LIMIT) so only total_timeout stops it.
        chunks = [b"T" * (16 * 1024)] * 80
        digest = _sha256_bytes(b"full")
        calls = 0

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(
                status=200,
                chunks=chunks,
                headers={"Content-Length": str(len(chunks) * 16 * 1024)},
                clock=clock,
                chunk_delay=1.0,
            )

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.DownloadTimeoutError) as ctx:
                fetch.fetch(
                    "https://dl.google.com/dl/large.zip",
                    digest,
                    self.cache_dir,
                    total_timeout=60.0,
                )

        self.assertNotIsInstance(ctx.exception, fetch.SlowDownloadError)
        self.assertIn("total time limit (60.0s)", str(ctx.exception))
        self.assertEqual(calls, 1)
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_socket_timeout_clamped_to_remaining_total_timeout(self) -> None:
        clock = _FakeClock()
        payload = b"ok after slow redirect"
        digest = _sha256_bytes(payload)
        observed_timeouts: list[float] = []

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            observed_timeouts.append(timeout)
            if len(observed_timeouts) == 1:
                clock.advance(25.0)
                return _FakeResponse(
                    status=302,
                    headers={"Location": "https://objects.githubusercontent.com/final.zip"},
                )
            return _FakeResponse(status=200, chunks=[payload])

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            result = fetch.fetch(
                "https://github.com/org/repo/releases/download/v1/app.zip",
                digest,
                self.cache_dir,
                timeout=30.0,
                total_timeout=30.0,
            )

        self.assertEqual(observed_timeouts, [30.0, 5.0])
        self.assertEqual(result.read_bytes(), payload)

    def test_retry_skipped_when_backoff_exceeds_remaining_deadline(self) -> None:
        clock = _FakeClock()
        digest = _sha256_bytes(b"x")
        calls = 0

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            nonlocal calls
            calls += 1
            clock.advance(30.0)
            raise TimeoutError("timed out")

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.DownloadTimeoutError):
                fetch.fetch(
                    "https://github.com/org/repo/app.zip",
                    digest,
                    self.cache_dir,
                    timeout=30.0,
                    total_timeout=31.0,
                    max_retries=2,
                )

        self.assertEqual(calls, 1)
        self.assertEqual(clock.sleeps, [])

    def test_socket_timeout_retries_and_recovers(self) -> None:
        clock = _FakeClock()
        payload = b"recovered after timeout"
        digest = _sha256_bytes(payload)
        calls = 0

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            nonlocal calls
            calls += 1
            if calls == 1:
                clock.advance(30.0)
                raise urllib.error.URLError(TimeoutError("connect timed out"))
            return _FakeResponse(status=200, chunks=[payload])

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            result = fetch.fetch(
                "https://github.com/org/repo/app.zip",
                digest,
                self.cache_dir,
            )

        self.assertEqual(calls, 2)
        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF])
        self.assertEqual(result.read_bytes(), payload)

    def test_slow_download_retries_from_initial_url_and_recovers(self) -> None:
        clock = _FakeClock()
        payload = b"P" * (64 * 1024)
        digest = _sha256_bytes(payload)
        seen_urls: list[str] = []
        attempt = 0

        def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
            nonlocal attempt
            seen_urls.append(req.full_url)
            if req.full_url == "https://github.com/org/repo/releases/download/v1/app.zip":
                attempt += 1
                edge = "slow-edge" if attempt == 1 else "fast-edge"
                return _FakeResponse(
                    status=302,
                    headers={"Location": f"https://release-assets.githubusercontent.com/{edge}"},
                )
            if req.full_url.endswith("/slow-edge"):
                return _FakeResponse(
                    status=200,
                    chunks=[b"x" * 64] * 35,
                    clock=clock,
                    chunk_delay=1.0,
                )
            return _FakeResponse(status=200, chunks=[payload], clock=clock, chunk_delay=0.5)

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=fake_open),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            result = fetch.fetch(
                "https://github.com/org/repo/releases/download/v1/app.zip",
                digest,
                self.cache_dir,
            )

        self.assertEqual(
            seen_urls,
            [
                "https://github.com/org/repo/releases/download/v1/app.zip",
                "https://release-assets.githubusercontent.com/slow-edge",
                "https://github.com/org/repo/releases/download/v1/app.zip",
                "https://release-assets.githubusercontent.com/fast-edge",
            ],
        )
        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF])
        self.assertEqual(result.read_bytes(), payload)

    def test_retryable_http_status_retries_with_backoff_and_recovers(self) -> None:
        clock = _FakeClock()
        payload = b"recovered from 503 and 429"
        digest = _sha256_bytes(payload)
        responses = [
            _FakeResponse(status=503),
            _FakeResponse(status=429),
            _FakeResponse(status=200, chunks=[payload]),
        ]

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=responses),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            result = fetch.fetch(
                "https://codeload.github.com/org/repo/zip/main",
                digest,
                self.cache_dir,
            )

        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF, fetch.RETRY_BACKOFF * 2])
        self.assertTrue(all(resp.closed for resp in responses))
        self.assertEqual(result.read_bytes(), payload)

    def test_retryable_http_status_exhausted_reports_diagnostic(self) -> None:
        clock = _FakeClock()
        digest = _sha256_bytes(b"unused")
        responses = [_FakeResponse(status=503) for _ in range(3)]

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=responses),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.FetchError) as ctx:
                fetch.fetch(
                    "https://github.com/org/repo/app.zip",
                    digest,
                    self.cache_dir,
                )

        self.assertIs(type(ctx.exception), fetch.FetchError)
        self.assertIn("503", str(ctx.exception))
        self.assertIn("attempt 3/3", str(ctx.exception))
        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF, fetch.RETRY_BACKOFF * 2])

    def test_incomplete_content_length_retries_and_recovers(self) -> None:
        clock = _FakeClock()
        payload = b"0123456789abcdefghij"
        digest = _sha256_bytes(payload)
        responses = [
            _FakeResponse(
                status=200,
                chunks=[payload[:10]],
                headers={"Content-Length": str(len(payload))},
            ),
            _FakeResponse(
                status=200,
                chunks=[payload],
                headers={"Content-Length": str(len(payload))},
            ),
        ]

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=responses),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            result = fetch.fetch(
                "https://www.python.org/ftp/python/3.12.0/python.zip",
                digest,
                self.cache_dir,
            )

        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF])
        self.assertEqual(result.read_bytes(), payload)

    def test_tls_cert_verification_error_not_retried(self) -> None:
        clock = _FakeClock()
        digest = _sha256_bytes(b"unused")
        tls_err = urllib.error.URLError(
            ssl.SSLCertVerificationError(1, "certificate verify failed")
        )

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=tls_err) as open_mock,
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.FetchError) as ctx:
                fetch.fetch(
                    "https://github.com/org/repo/app.zip",
                    digest,
                    self.cache_dir,
                )

        self.assertNotIsInstance(ctx.exception, fetch.DownloadError)
        self.assertIn("TLS verification failed", str(ctx.exception))
        open_mock.assert_called_once()
        self.assertEqual(clock.sleeps, [])

    def test_retry_still_enforces_redirect_allowlist(self) -> None:
        clock = _FakeClock()
        digest = _sha256_bytes(b"unused")
        responses = [
            _FakeResponse(status=503),
            _FakeResponse(status=302, headers={"Location": "https://evil.example/hijack.zip"}),
        ]

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=responses) as open_mock,
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.UntrustedURLError):
                fetch.fetch(
                    "https://github.com/org/repo/app.zip",
                    digest,
                    self.cache_dir,
                )

        self.assertEqual(open_mock.call_count, 2)
        self.assertEqual(clock.sleeps, [fetch.RETRY_BACKOFF])

    def test_diagnostic_redacts_query_string(self) -> None:
        clock = _FakeClock()
        digest = _sha256_bytes(b"unused")
        responses = [
            _FakeResponse(
                status=302,
                headers={
                    "Location": "https://objects.githubusercontent.com/file.zip?X-Amz-Signature=top-secret-token"
                },
            ),
            _FakeResponse(
                status=200,
                chunks=[b"x" * 16] * 35,
                clock=clock,
                chunk_delay=1.0,
            ),
        ]

        with (
            mock.patch.object(fetch, "_open_no_redirect", side_effect=responses),
            mock.patch.object(fetch.time, "monotonic", side_effect=clock.monotonic),
            mock.patch.object(fetch.time, "sleep", side_effect=clock.sleep),
        ):
            with self.assertRaises(fetch.SlowDownloadError) as ctx:
                fetch.fetch(
                    "https://github.com/org/repo/app.zip",
                    digest,
                    self.cache_dir,
                    max_retries=0,
                )

        msg = str(ctx.exception)
        self.assertIn("https://objects.githubusercontent.com/file.zip", msg)
        self.assertNotIn("top-secret-token", msg)

    def test_invalid_timeout_and_retry_parameters_rejected(self) -> None:
        digest = _sha256_bytes(b"x")
        bad_kwargs = [
            {"timeout": 0},
            {"timeout": -1},
            {"total_timeout": 0},
            {"low_speed_limit": -1},
            {"low_speed_limit": 1024, "low_speed_time": 0},
            {"max_retries": -1},
        ]
        for kwargs in bad_kwargs:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    fetch.fetch(
                        "https://github.com/org/repo/app.zip",
                        digest,
                        self.cache_dir,
                        offline=True,
                        **kwargs,
                    )

    def test_offline_cache_hit_skips_network_and_sleep(self) -> None:
        payload = b"offline verified content"
        digest = _sha256_bytes(payload)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cached = self.cache_dir / digest
        cached.write_bytes(payload)

        with (
            mock.patch.object(
                fetch, "_open_no_redirect", side_effect=AssertionError("Network must not be called")
            ),
            mock.patch.object(
                fetch.time, "sleep", side_effect=AssertionError("Sleep must not be called")
            ),
        ):
            result = fetch.fetch(
                "https://github.com/org/repo/app.zip",
                digest,
                self.cache_dir,
                offline=True,
                timeout=5.0,
                total_timeout=10.0,
            )

        self.assertEqual(result, cached)
        self.assertEqual(result.read_bytes(), payload)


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
