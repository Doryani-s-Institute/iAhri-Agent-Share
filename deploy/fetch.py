"""HTTPS download, SHA-256 content-addressed caching, and safe Windows ZIP extraction.

Uses only the Python 3.12 standard library. Designed for a public Windows local
Agent project with strict host allowlisting, redirect verification, streaming
transfers (>1 GiB), atomic cache writes, and defensive archive validation.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import ssl
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Any, BinaryIO

ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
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
)

CHUNK_SIZE: int = 1024 * 1024  # 1 MiB streaming buffer for >1 GiB files
DEFAULT_TIMEOUT: float = 30.0  # Single socket connect / read stall timeout (seconds)
TOTAL_TIMEOUT: float = 1800.0  # Overall transfer deadline across redirects and retries (seconds)
LOW_SPEED_LIMIT: int = 8 * 1024  # Minimum sustained transfer rate (8 KiB/s)
LOW_SPEED_TIME: float = 30.0  # Sustained low-speed window before aborting (seconds)
MAX_RETRIES: int = 2  # Bounded retries for transient network, timeout, and 5xx failures
RETRY_BACKOFF: float = 2.0  # Base exponential backoff between retries (seconds)
MAX_REDIRECTS: int = 10
REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
RETRYABLE_STATUSES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})
USER_AGENT: str = "local-agent-deploy-fetch/1.0"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PATH_SPLIT_RE = re.compile(r"[/\\]")
_WIN_FORBIDDEN_CHARS: frozenset[str] = frozenset('<>:"|?*')
_WIN_FILE_ATTRIBUTE_REPARSE_POINT: int = 0x0400
_WIN_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(10)),
        *(f"LPT{i}" for i in range(10)),
        "COM鹿",
        "COM虏",
        "COM鲁",
        "LPT鹿",
        "LPT虏",
        "LPT鲁",
    }
)


class FetchError(Exception):
    """Base error for download, cache verification, and extraction failures."""


class UntrustedURLError(FetchError):
    """Raised when a URL or redirect target violates HTTPS or host policy."""


class ChecksumMismatchError(FetchError):
    """Raised when a cached or downloaded file does not match its SHA-256."""


class OfflineCacheMissError(FetchError):
    """Raised in offline mode when no matching cached file is available."""


class DownloadError(FetchError, OSError):
    """Raised when a network transfer fails due to I/O, truncation, or protocol error."""


class DownloadTimeoutError(DownloadError, TimeoutError):
    """Raised when a download exceeds socket stall or total transfer time limits."""


class SlowDownloadError(DownloadTimeoutError):
    """Raised when sustained download speed stays below the minimum threshold."""


class _RetryableStatusError(FetchError):
    """Internal marker for transient HTTP status codes eligible for retry."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class UnsafeArchiveError(FetchError):
    """Raised when a ZIP archive violates Windows path or entry safety rules."""


class DestinationExistsError(FetchError, FileExistsError):
    """Raised when the extraction destination already exists."""


def normalize_sha256(sha256: str) -> str:
    """Validate and normalize a 64-character lowercase hex SHA-256 digest."""
    if not isinstance(sha256, str):
        raise ValueError("SHA-256 digest must be a string")
    digest = sha256.strip().lower()
    if not _SHA256_RE.fullmatch(digest):
        raise ValueError(f"Invalid SHA-256 digest: {sha256!r}")
    return digest


def validate_url(url: str) -> str:
    """Ensure a URL uses HTTPS, has no credentials or bad port, and targets an allowed host."""
    if not isinstance(url, str) or not url:
        raise UntrustedURLError("URL must be a non-empty string")
    if url != url.strip() or any(ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in url):
        raise UntrustedURLError(f"URL contains disallowed whitespace or control characters: {url!r}")

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise UntrustedURLError(f"Only HTTPS URLs are allowed: {url!r}")
    if "\\" in parsed.netloc:
        raise UntrustedURLError(f"Backslash is not allowed in URL authority: {url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise UntrustedURLError(f"Credentials are not allowed in URL: {url!r}")

    try:
        port = parsed.port
    except ValueError as exc:
        raise UntrustedURLError(f"Invalid port in URL: {url!r}") from exc
    if port is not None and port != 443:
        raise UntrustedURLError(f"Only default HTTPS port 443 is allowed: {url!r}")

    host = parsed.hostname
    if host == "storage.googleapis.com" and re.fullmatch(
        r"/chrome-for-testing-public/[0-9]+(?:\.[0-9]+){3}/win64/chrome-headless-shell-win64\.zip", parsed.path
    ) and not parsed.query and not parsed.fragment:
        return url
    if not host or host not in ALLOWED_HOSTS:
        raise UntrustedURLError(f"Untrusted URL host: {host!r}")

    return url


def cache_path_for(cache: Path, sha256: str) -> Path:
    """Return the content-addressed cache path for a validated SHA-256 digest."""
    digest = normalize_sha256(sha256)
    return Path(cache) / digest


def _hash_file(path: Path, chunk_size: int = CHUNK_SIZE) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _copy_stream(src: BinaryIO, dst: BinaryIO, chunk_size: int = CHUNK_SIZE) -> int:
    total = 0
    while True:
        chunk = src.read(chunk_size)
        if not chunk:
            break
        dst.write(chunk)
        total += len(chunk)
    return total


def _build_https_opener() -> urllib.request.OpenerDirector:
    """Create a minimal HTTPS-only opener without automatic redirect following."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.ProxyHandler())
    opener.add_handler(urllib.request.HTTPSHandler(context=context))
    opener.add_handler(urllib.request.UnknownHandler())
    return opener


def _open_no_redirect(req: urllib.request.Request, timeout: float = DEFAULT_TIMEOUT) -> Any:
    opener = _build_https_opener()
    return opener.open(req, timeout=timeout)


def _format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024.0 or unit == "GiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def _format_rate(bytes_per_sec: float) -> str:
    if bytes_per_sec < 1024.0:
        return f"{bytes_per_sec:.0f} B/s"
    if bytes_per_sec < 1024.0 * 1024.0:
        return f"{bytes_per_sec / 1024.0:.1f} KiB/s"
    return f"{bytes_per_sec / (1024.0 * 1024.0):.1f} MiB/s"


def _describe_url(url: str) -> str:
    """Strip query/fragment tokens from URLs used in error diagnostics."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.query or parsed.fragment:
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    return url


def _parse_content_length(headers: Any) -> int | None:
    if headers is None:
        return None
    encoding = headers.get("Content-Encoding")
    if encoding and str(encoding).strip().lower() != "identity":
        return None
    raw = headers.get("Content-Length")
    if raw is None:
        return None
    try:
        value = int(str(raw).strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _is_non_retryable_tls_error(exc: BaseException | object) -> bool:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return True
    if isinstance(exc, ssl.SSLError):
        return not isinstance(
            exc,
            (ssl.SSLEOFError, ssl.SSLSyscallError, ssl.SSLZeroReturnError),
        )
    return False


def _stream_response_atomic(
    response: Any,
    expected_digest: str,
    target_path: Path,
    cache_dir: Path,
    *,
    url: str = "",
    socket_timeout: float = DEFAULT_TIMEOUT,
    start_time: float | None = None,
    deadline: float | None = None,
    total_timeout: float = TOTAL_TIMEOUT,
    low_speed_limit: int = LOW_SPEED_LIMIT,
    low_speed_time: float = LOW_SPEED_TIME,
    attempt: int = 1,
    total_attempts: int = 1,
) -> None:
    """Stream an HTTP response to a temp file in cache_dir, verify SHA-256, and rename atomically."""
    if not cache_dir.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{expected_digest}.", suffix=".tmp", dir=cache_dir)
    tmp_path = Path(tmp_name)
    fd_owned = True
    read_fn = getattr(response, "read1", None) or response.read
    expected_length = _parse_content_length(getattr(response, "headers", None))
    display_url = _describe_url(url) if url else "<stream>"
    now = time.monotonic()
    if start_time is None:
        start_time = now
    if deadline is None:
        deadline = start_time + total_timeout

    def _progress_text(received: int) -> str:
        if expected_length is not None:
            return f"{_format_bytes(received)} / {_format_bytes(expected_length)}"
        return _format_bytes(received)

    try:
        hasher = hashlib.sha256()
        bytes_received = 0
        window_start = now
        window_bytes = 0
        with os.fdopen(fd, "wb") as handle:
            fd_owned = False
            while True:
                if now > deadline:
                    elapsed = now - start_time
                    raise DownloadTimeoutError(
                        f"Download exceeded total time limit ({total_timeout:.1f}s) for "
                        f"{display_url} (received {_progress_text(bytes_received)}, "
                        f"elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts})"
                    )
                try:
                    chunk = read_fn(CHUNK_SIZE)
                except TimeoutError as exc:
                    now = time.monotonic()
                    elapsed = now - start_time
                    if now >= deadline:
                        raise DownloadTimeoutError(
                            f"Download exceeded total time limit ({total_timeout:.1f}s) for "
                            f"{display_url} (received {_progress_text(bytes_received)}, "
                            f"elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts})"
                        ) from exc
                    raise DownloadTimeoutError(
                        f"Download timed out after {socket_timeout:.1f}s socket stall for "
                        f"{display_url} (received {_progress_text(bytes_received)}, "
                        f"elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts})"
                    ) from exc
                except (OSError, http.client.HTTPException) as exc:
                    if _is_non_retryable_tls_error(exc):
                        raise FetchError(
                            f"TLS verification failed for {display_url}: {exc}"
                        ) from exc
                    elapsed = time.monotonic() - start_time
                    raise DownloadError(
                        f"Network error downloading {display_url} "
                        f"(received {_progress_text(bytes_received)}, "
                        f"elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts}): {exc}"
                    ) from exc

                now = time.monotonic()
                if now > deadline:
                    elapsed = now - start_time
                    raise DownloadTimeoutError(
                        f"Download exceeded total time limit ({total_timeout:.1f}s) for "
                        f"{display_url} (received {_progress_text(bytes_received)}, "
                        f"elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts})"
                    )
                if not chunk:
                    break
                handle.write(chunk)
                hasher.update(chunk)
                bytes_received += len(chunk)

                if low_speed_limit > 0:
                    window_bytes += len(chunk)
                    window_elapsed = now - window_start
                    if window_bytes >= low_speed_limit * max(window_elapsed, 1.0):
                        window_start = now
                        window_bytes = 0
                    elif window_elapsed >= low_speed_time:
                        avg_rate = window_bytes / window_elapsed
                        raise SlowDownloadError(
                            f"Download too slow for {display_url}: "
                            f"{_format_rate(avg_rate)} over {window_elapsed:.1f}s "
                            f"(minimum {_format_rate(low_speed_limit)}; "
                            f"received {_progress_text(bytes_received)}, "
                            f"attempt {attempt}/{total_attempts})"
                        )

            handle.flush()
            os.fsync(handle.fileno())

        if expected_length is not None and bytes_received < expected_length:
            elapsed = time.monotonic() - start_time
            raise DownloadError(
                f"Incomplete download for {display_url}: received "
                f"{_format_bytes(bytes_received)} of {_format_bytes(expected_length)} "
                f"(elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts})"
            )

        actual_digest = hasher.hexdigest()
        if actual_digest != expected_digest:
            raise ChecksumMismatchError(
                f"SHA-256 mismatch: expected {expected_digest}, got {actual_digest}"
            )

        os.replace(tmp_path, target_path)
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _download_once(
    initial_url: str,
    digest: str,
    target_path: Path,
    cache_dir: Path,
    *,
    socket_timeout: float,
    start_time: float,
    deadline: float,
    total_timeout: float,
    low_speed_limit: int,
    low_speed_time: float,
    attempt: int,
    total_attempts: int,
) -> None:
    """Execute one download attempt, re-validating every redirect hop."""
    current_url = initial_url
    for _ in range(MAX_REDIRECTS + 1):
        now = time.monotonic()
        remaining = deadline - now
        if remaining <= 0:
            elapsed = now - start_time
            raise DownloadTimeoutError(
                f"Download exceeded total time limit ({total_timeout:.1f}s) for "
                f"{_describe_url(current_url)} (elapsed {elapsed:.1f}s, "
                f"attempt {attempt}/{total_attempts})"
            )

        req_timeout = min(socket_timeout, remaining)
        req = urllib.request.Request(
            current_url,
            headers={"User-Agent": USER_AGENT},
            method="GET",
        )
        try:
            response = _open_no_redirect(req, timeout=req_timeout)
        except urllib.error.HTTPError as exc:
            try:
                exc.close()
            except OSError:
                pass
            elapsed = time.monotonic() - start_time
            if exc.code in RETRYABLE_STATUSES:
                raise _RetryableStatusError(
                    exc.code,
                    f"Retryable HTTP status {exc.code} for {_describe_url(current_url)} "
                    f"(elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts})",
                ) from exc
            raise FetchError(
                f"Unexpected HTTP status {exc.code} for {_describe_url(current_url)}"
            ) from exc
        except TimeoutError as exc:
            now = time.monotonic()
            elapsed = now - start_time
            if now >= deadline:
                raise DownloadTimeoutError(
                    f"Download exceeded total time limit ({total_timeout:.1f}s) for "
                    f"{_describe_url(current_url)} (elapsed {elapsed:.1f}s, "
                    f"attempt {attempt}/{total_attempts})"
                ) from exc
            raise DownloadTimeoutError(
                f"Download timed out waiting for response ({req_timeout:.1f}s timeout) for "
                f"{_describe_url(current_url)} (elapsed {elapsed:.1f}s, "
                f"attempt {attempt}/{total_attempts})"
            ) from exc
        except urllib.error.URLError as exc:
            reason = exc.reason
            now = time.monotonic()
            elapsed = now - start_time
            if isinstance(reason, TimeoutError):
                if now >= deadline:
                    raise DownloadTimeoutError(
                        f"Download exceeded total time limit ({total_timeout:.1f}s) for "
                        f"{_describe_url(current_url)} (elapsed {elapsed:.1f}s, "
                        f"attempt {attempt}/{total_attempts})"
                    ) from exc
                raise DownloadTimeoutError(
                    f"Download timed out connecting to {_describe_url(current_url)} "
                    f"({req_timeout:.1f}s timeout, elapsed {elapsed:.1f}s, "
                    f"attempt {attempt}/{total_attempts})"
                ) from exc
            if _is_non_retryable_tls_error(reason):
                raise FetchError(
                    f"TLS verification failed for {_describe_url(current_url)}: {reason}"
                ) from exc
            raise DownloadError(
                f"Network error connecting to {_describe_url(current_url)} "
                f"(elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts}): {reason}"
            ) from exc
        except (OSError, http.client.HTTPException) as exc:
            elapsed = time.monotonic() - start_time
            if _is_non_retryable_tls_error(exc):
                raise FetchError(
                    f"TLS verification failed for {_describe_url(current_url)}: {exc}"
                ) from exc
            raise DownloadError(
                f"Network error connecting to {_describe_url(current_url)} "
                f"(elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts}): {exc}"
            ) from exc

        with response:
            now = time.monotonic()
            if now > deadline:
                elapsed = now - start_time
                raise DownloadTimeoutError(
                    f"Download exceeded total time limit ({total_timeout:.1f}s) for "
                    f"{_describe_url(current_url)} (elapsed {elapsed:.1f}s, "
                    f"attempt {attempt}/{total_attempts})"
                )
            status = response.status
            if status in REDIRECT_STATUSES:
                location = response.headers.get("Location")
                if not location:
                    raise FetchError(f"Redirect response ({status}) missing Location header")
                next_url = urllib.parse.urljoin(current_url, location.strip(" \t"))
                current_url = validate_url(next_url)
                continue
            if status in RETRYABLE_STATUSES:
                elapsed = now - start_time
                raise _RetryableStatusError(
                    status,
                    f"Retryable HTTP status {status} for {_describe_url(current_url)} "
                    f"(elapsed {elapsed:.1f}s, attempt {attempt}/{total_attempts})",
                )
            if status != 200:
                raise FetchError(
                    f"Unexpected HTTP status {status} for {_describe_url(current_url)}"
                )
            _stream_response_atomic(
                response,
                digest,
                target_path,
                cache_dir,
                url=current_url,
                socket_timeout=req_timeout,
                start_time=start_time,
                deadline=deadline,
                total_timeout=total_timeout,
                low_speed_limit=low_speed_limit,
                low_speed_time=low_speed_time,
                attempt=attempt,
                total_attempts=total_attempts,
            )
            return

    raise FetchError(f"Too many redirects (>{MAX_REDIRECTS}) while fetching {initial_url!r}")


def fetch(
    url: str,
    sha256: str,
    cache: Path,
    offline: bool = False,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    total_timeout: float = TOTAL_TIMEOUT,
    low_speed_limit: int = LOW_SPEED_LIMIT,
    low_speed_time: float = LOW_SPEED_TIME,
    max_retries: int = MAX_RETRIES,
) -> Path:
    """Fetch a file over HTTPS into a SHA-256 content-addressed cache and return its path.

    - Enforces HTTPS (TLS 1.2+) and ALLOWED_HOSTS on both the initial URL and every redirect hop.
    - Streams downloads in fixed-size chunks to support files larger than 1 GiB.
    - Guarded by per-operation socket timeout, sustained low-speed detection, total time limit,
      and bounded retries for transient failures.
    - Writes to a temporary file in the cache directory and atomically renames on match.
    - When offline=True, never accesses the network and only returns a digest-verified cache hit.
    """
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if total_timeout <= 0:
        raise ValueError("total_timeout must be positive")
    if low_speed_limit < 0:
        raise ValueError("low_speed_limit must be non-negative")
    if low_speed_limit > 0 and low_speed_time <= 0:
        raise ValueError("low_speed_time must be positive when low_speed_limit is set")
    if max_retries < 0:
        raise ValueError("max_retries must be non-negative")

    initial_url = validate_url(url)
    digest = normalize_sha256(sha256)
    cache_dir = Path(cache)
    target_path = cache_dir / digest

    if target_path.is_symlink():
        raise FetchError(f"Cache target must not be a symbolic link: {target_path}")
    if target_path.exists():
        if not target_path.is_file():
            raise FetchError(f"Cache target is not a regular file: {target_path}")
        actual = _hash_file(target_path)
        if actual == digest:
            return target_path
        if offline:
            raise ChecksumMismatchError(
                f"Cached file SHA-256 mismatch in offline mode: expected {digest}, got {actual}"
            )
    elif offline:
        raise OfflineCacheMissError(f"Cache miss in offline mode for SHA-256 {digest}")

    start_time = time.monotonic()
    deadline = start_time + total_timeout
    total_attempts = max_retries + 1

    for attempt in range(1, total_attempts + 1):
        try:
            _download_once(
                initial_url,
                digest,
                target_path,
                cache_dir,
                socket_timeout=timeout,
                start_time=start_time,
                deadline=deadline,
                total_timeout=total_timeout,
                low_speed_limit=low_speed_limit,
                low_speed_time=low_speed_time,
                attempt=attempt,
                total_attempts=total_attempts,
            )
            return target_path
        except (DownloadError, _RetryableStatusError) as exc:
            is_last = attempt >= total_attempts
            remaining = deadline - time.monotonic()
            delay = RETRY_BACKOFF * (2 ** (attempt - 1))
            if is_last or remaining <= 0 or delay >= remaining:
                if isinstance(exc, _RetryableStatusError):
                    raise FetchError(str(exc)) from exc.__cause__
                raise
            time.sleep(delay)

    raise FetchError(f"Download failed for {_describe_url(initial_url)}")


def _validate_zip_member(info: zipfile.ZipInfo) -> tuple[tuple[str, ...], bool]:
    """Validate a single ZipInfo entry against Windows path and file-type hazards."""
    raw = info.filename
    if "\x00" in info.orig_filename or info.orig_filename.endswith("\\"):
        raise UnsafeArchiveError("Invalid original ZIP name")
    if "\x00" in raw or raw.endswith("\\"):
        raise UnsafeArchiveError("Invalid ZIP path")
    if not raw:
        raise UnsafeArchiveError("Archive contains an entry with an empty filename")
    if info.flag_bits & 0x1:
        raise UnsafeArchiveError(f"Encrypted archive entry is not allowed: {raw!r}")

    unix_mode = info.external_attr >> 16
    file_type = stat.S_IFMT(unix_mode)
    if file_type == stat.S_IFLNK:
        raise UnsafeArchiveError(f"Symbolic link entry is not allowed: {raw!r}")
    if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise UnsafeArchiveError(f"Special file entry is not allowed: {raw!r}")

    dos_attr = info.external_attr & 0xFFFF
    if dos_attr & _WIN_FILE_ATTRIBUTE_REPARSE_POINT:
        raise UnsafeArchiveError(f"Windows reparse point entry is not allowed: {raw!r}")

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise UnsafeArchiveError(f"Control character not allowed in archive path: {raw!r}")
    if raw[0] in ("/", "\\"):
        raise UnsafeArchiveError(f"Absolute or UNC archive path is not allowed: {raw!r}")

    win_path = PureWindowsPath(raw)
    if win_path.drive or win_path.root or win_path.is_absolute():
        raise UnsafeArchiveError(f"Drive-qualified, rooted, or UNC path is not allowed: {raw!r}")

    is_dir = info.is_dir() or file_type == stat.S_IFDIR
    if is_dir and file_type == stat.S_IFREG:
        raise UnsafeArchiveError(f"Conflicting directory/file metadata for entry: {raw!r}")
    if is_dir and info.file_size != 0:
        raise UnsafeArchiveError(f"Directory entry must not contain data: {raw!r}")

    trimmed = raw[:-1] if info.is_dir() else raw
    if not trimmed:
        raise UnsafeArchiveError(f"Invalid empty archive path: {raw!r}")

    parts = tuple(_PATH_SPLIT_RE.split(trimmed))
    for part in parts:
        if part in ("", ".", ".."):
            raise UnsafeArchiveError(f"Traversal or empty path component not allowed: {raw!r}")
        if part.endswith(".") or part.endswith(" "):
            raise UnsafeArchiveError(
                f"Trailing dot or space is not allowed in Windows path component: {raw!r}"
            )
        if any(ch in _WIN_FORBIDDEN_CHARS for ch in part):
            raise UnsafeArchiveError(
                f"Forbidden Windows character or ADS marker in archive path: {raw!r}"
            )
        stem = part.split(".", 1)[0].rstrip(" ").upper()
        if stem in _WIN_RESERVED_NAMES:
            raise UnsafeArchiveError(
                f"Windows reserved device name is not allowed in archive path: {raw!r}"
            )

    return parts, is_dir


def _plan_zip_extraction(
    zf: zipfile.ZipFile,
) -> list[tuple[zipfile.ZipInfo, tuple[str, ...], bool]]:
    """Validate all archive entries and detect case-insensitive and file/dir collisions."""
    seen_dirs: dict[tuple[str, ...], tuple[str, ...]] = {}
    seen_files: dict[tuple[str, ...], tuple[str, ...]] = {}
    plan: list[tuple[zipfile.ZipInfo, tuple[str, ...], bool]] = []

    for info in zf.infolist():
        parts, is_dir = _validate_zip_member(info)

        dir_prefixes = [parts[:i] for i in range(1, len(parts))]
        if is_dir:
            dir_prefixes.append(parts)

        for prefix in dir_prefixes:
            key = tuple(p.casefold() for p in prefix)
            if key in seen_files:
                raise UnsafeArchiveError(
                    f"Directory path conflicts with file entry: {info.filename!r}"
                )
            existing = seen_dirs.get(key)
            if existing is not None and existing != prefix:
                raise UnsafeArchiveError(
                    f"Case-insensitive directory path collision: {info.filename!r}"
                )
            seen_dirs[key] = prefix

        if not is_dir:
            key = tuple(p.casefold() for p in parts)
            if key in seen_files:
                raise UnsafeArchiveError(
                    f"Duplicate or case-insensitive colliding file path: {info.filename!r}"
                )
            if key in seen_dirs:
                raise UnsafeArchiveError(
                    f"File path conflicts with directory entry: {info.filename!r}"
                )
            seen_files[key] = parts

        plan.append((info, parts, is_dir))

    return plan


def publish_directory(staging: Path, dest: Path) -> None:
    # Windows file scanning may briefly hold newly extracted trees open.
    for delay in (0.1, 0.25, 0.5, 1, 2, 4, None):
        if dest.exists() or dest.is_symlink():
            raise DestinationExistsError(f"Destination already exists: {dest}")
        try:
            os.rename(staging, dest)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def extract_zip(archive: Path, dest: Path) -> None:
    """Safely extract a ZIP archive into a brand-new, non-existent directory.

    - Fails if dest already exists (preserving existing files).
    - Validates all entries upfront against Windows Zip Slip, UNC paths, ADS,
      reserved device names, case-insensitive path collisions, and symlinks.
    - Extracts into a temporary staging directory and renames to dest only on success.
    - On failure, removes only the newly created staging directory without altering
      parent permissions or existing files.
    """
    archive_path = Path(archive)
    dest_path = Path(dest)

    if not archive_path.is_file():
        raise FileNotFoundError(f"Archive file not found: {archive_path}")
    if dest_path.exists() or dest_path.is_symlink():
        raise DestinationExistsError(f"Destination already exists: {dest_path}")

    with zipfile.ZipFile(archive_path, "r") as zf:
        plan = _plan_zip_extraction(zf)

        parent = dest_path.parent
        if not parent.exists():
            parent.mkdir(parents=True, exist_ok=True)

        staging = Path(tempfile.mkdtemp(prefix=".extract-", suffix=".tmp", dir=parent))
        try:
            staging_root = staging.resolve()
            for info, parts, is_dir in plan:
                target = staging.joinpath(*parts)
                resolved = target.resolve()
                if resolved == staging_root or not resolved.is_relative_to(staging_root):
                    raise UnsafeArchiveError(
                        f"Resolved extraction target escapes staging root: {info.filename!r}"
                    )
                if is_dir:
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(target, "wb") as dst:
                        _copy_stream(src, dst)

            if dest_path.exists() or dest_path.is_symlink():
                raise DestinationExistsError(f"Destination already exists: {dest_path}")
            publish_directory(staging, dest_path)
        except BaseException:
            try:
                if staging.exists():
                    shutil.rmtree(staging)
            except OSError:
                pass
            raise
