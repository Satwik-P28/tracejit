#!/usr/bin/env python3
"""Acquires and verifies the pinned upstream inputs for the Phase AA corpus.

Exactly one archive is needed: zlib 1.3.1, whose SHA-256 is pinned in ``corpus.py``.
Everything else the corpus needs is generated deterministically, so a machine with
no network can still run every non-zlib workload with ``--offline`` as long as a
previously verified archive is on disk.

Acquisition rules, in order:

1. The pinned digest is authoritative. No other archive is ever accepted, and the
   digest is never relaxed to fit whatever a server returned.
2. A cached archive is verified before use. A cached archive that does not match is
   removed (with any tree extracted from it) so the next run can repair the vendor
   directory instead of failing forever against the same bytes.
3. Each source is tried in order. A GitHub Actions run once received a response
   whose SHA-256 was ``c471805f…`` rather than the pinned ``9a93b2b7…``: it was not
   the archive, and the old code promoted those bytes straight to the final path
   and then failed every later run. Downloads now go to a temporary file, are
   checked (HTTP status, content type, size, gzip+tar structure, pinned digest) and
   only then renamed onto the final path. Every rejected source reports what it
   actually returned.
4. Retries are bounded and so is each attempt, so a stalled connection cannot hang
   a CI job.

The canonical source is the zlib fossils page. The GitHub release asset for the
``v1.3.1`` tag is byte-identical to it (both digest to the pinned value) and exists
so a blocked, proxied or rewritten mirror cannot stall a qualification run.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import shutil
import sys
import tarfile
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

from corpus import ZLIB_SHA256, ZLIB_URL  # noqa: E402

ARCHIVE_NAME = "zlib-1.3.1.tar.gz"
EXTRACTED_NAME = "zlib-1.3.1"
MEMBER_PREFIX = "zlib-1.3.1/"

#: ``(url, label)`` in preference order. The first entry is the pinned source; the
#: second is a separately hosted, byte-identical copy of the same release.
SOURCES: tuple[tuple[str, str], ...] = (
    (ZLIB_URL, "zlib.net fossils (pinned)"),
    (
        "https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz",
        "GitHub release asset v1.3.1",
    ),
)

CHUNK = 1 << 16
DEFAULT_ATTEMPTS = 3
DEFAULT_TIMEOUT = 30.0
RETRY_BACKOFF = 1.5


class FetchFailure(RuntimeError):
    """One source attempt failed; the attached report is the diagnostic."""

    def __init__(self, report: "SourceReport") -> None:
        super().__init__(report.error or report.outcome)
        self.report = report


@dataclass
class SourceReport:
    label: str
    url: str
    attempts: int = 0
    http_status: Optional[int] = None
    content_type: Optional[str] = None
    content_length: Optional[int] = None
    final_url: Optional[str] = None
    redirects: list[str] = None  # type: ignore[assignment]
    bytes_read: int = 0
    sha256: Optional[str] = None
    outcome: str = "not attempted"
    error: Optional[str] = None

    def __post_init__(self) -> None:
        if self.redirects is None:
            self.redirects = []

    def as_dict(self) -> dict:
        return asdict(self)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_stream(url: str, timeout: float):
    """Opens ``url`` for reading. Replaced in tests; the only network entry point."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "tracejit-fetch-inputs/1.0 (+https://github.com/Satwik-P28/tracejit)",
            "Accept": "application/gzip, application/octet-stream, */*",
        },
    )
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - both URLs are pinned https


def _header(response, name: str) -> Optional[str]:
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    try:
        return headers.get(name)
    except AttributeError:
        return None


def archive_problem(path: Path, require_prefix: Optional[str] = MEMBER_PREFIX) -> Optional[str]:
    """Returns why ``path`` is not a complete zlib tar.gz, or ``None`` if it is.

    This is a diagnostic, not the acceptance gate: the pinned digest decides
    acceptance. A response that is HTML, empty, truncated or double-encoded gets a
    precise message here instead of a bare digest mismatch.
    """
    try:
        with path.open("rb") as handle:
            magic = handle.read(2)
    except OSError as error:
        return f"unreadable: {error}"
    if magic != b"\x1f\x8b":
        return f"not gzip (first bytes {magic!r}); this is not an archive response"
    try:
        with gzip.open(path, "rb") as stream:
            while stream.read(1 << 20):
                pass
    except (OSError, EOFError) as error:
        return f"gzip stream is truncated or corrupt: {error}"
    try:
        with tarfile.open(path, "r:gz") as archive:
            names = archive.getnames()
    except (OSError, EOFError, tarfile.TarError) as error:
        return f"tar structure is unreadable: {error}"
    if not names:
        return "tar archive is empty"
    if require_prefix is not None and not any(
        name == require_prefix.rstrip("/") or name.startswith(require_prefix) for name in names
    ):
        return f"tar archive does not contain {require_prefix}"
    return None


def _download_once(
    url: str,
    label: str,
    destination: Path,
    *,
    expected_digest: str,
    timeout: float,
    opener: Callable[[str, float], object],
    require_prefix: Optional[str],
) -> SourceReport:
    report = SourceReport(label=label, url=url, attempts=1)
    report.redirects = []
    digest = hashlib.sha256()
    deadline = time.monotonic() + timeout
    try:
        with opener(url, timeout) as response:
            status = getattr(response, "status", None) or 200
            report.http_status = int(status)
            report.content_type = (_header(response, "Content-Type") or "").split(";")[0].strip().lower() or None
            raw_length = _header(response, "Content-Length")
            if raw_length is not None and str(raw_length).strip().isdigit():
                report.content_length = int(str(raw_length).strip())
            final_url = getattr(response, "url", None) or url
            report.final_url = final_url if final_url != url else None
            if report.http_status != 200:
                raise ValueError(f"HTTP {report.http_status}")
            if report.content_type in {"text/html", "application/xhtml+xml"}:
                raise ValueError(f"server returned {report.content_type}, not an archive")
            with destination.open("wb") as handle:
                while True:
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"download exceeded {timeout:.0f}s")
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    handle.write(chunk)
                    digest.update(chunk)
                    report.bytes_read += len(chunk)
                handle.flush()
                os.fsync(handle.fileno())
    except FetchFailure:
        raise
    except urllib.error.HTTPError as error:
        report.http_status = error.code
        report.content_type = (error.headers.get("Content-Type") or "").split(";")[0].strip() or None
        report.outcome = "rejected"
        report.error = f"HTTP {error.code} {error.reason}"
        raise FetchFailure(report) from error
    except urllib.error.URLError as error:
        report.outcome = "failed"
        report.error = f"connection failed: {error.reason}"
        raise FetchFailure(report) from error
    except (OSError, ValueError, TimeoutError) as error:
        report.outcome = "rejected"
        report.error = str(error) or error.__class__.__name__
        raise FetchFailure(report) from error

    report.sha256 = digest.hexdigest()
    if report.content_length is not None and report.bytes_read != report.content_length:
        report.outcome = "rejected"
        report.error = (
            f"truncated: read {report.bytes_read} of {report.content_length} announced bytes"
        )
        raise FetchFailure(report)
    if report.bytes_read == 0:
        report.outcome = "rejected"
        report.error = "empty response"
        raise FetchFailure(report)
    problem = archive_problem(destination, require_prefix)
    if problem is not None:
        report.outcome = "rejected"
        report.error = problem
        raise FetchFailure(report)
    if report.sha256 != expected_digest:
        report.outcome = "rejected"
        report.error = (
            f"digest mismatch: received {report.sha256}, pinned {expected_digest}"
        )
        raise FetchFailure(report)
    report.outcome = "verified"
    return report


def fetch_source(
    url: str,
    label: str,
    archive: Path,
    *,
    expected_digest: str,
    attempts: int,
    timeout: float,
    opener: Callable[[str, float], object],
    require_prefix: Optional[str],
    sleep: Callable[[float], None],
) -> tuple[bool, SourceReport]:
    """Tries one source up to ``attempts`` times and atomically promotes on success."""
    temporary = archive.with_name(f".{archive.name}.part")
    last: Optional[SourceReport] = None
    for attempt in range(1, attempts + 1):
        try:
            report = _download_once(
                url,
                label,
                temporary,
                expected_digest=expected_digest,
                timeout=timeout,
                opener=opener,
                require_prefix=require_prefix,
            )
        except FetchFailure as failure:
            last = failure.report
            last.attempts = attempt
            _discard(temporary)
            if attempt < attempts:
                sleep(RETRY_BACKOFF * attempt)
            continue
        report.attempts = attempt
        os.replace(temporary, archive)
        _fsync_directory(archive.parent)
        return True, report
    assert last is not None
    return False, last


def _discard(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _fsync_directory(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def remove_invalid_vendor(vendor: Path, log: Callable[[str], None]) -> None:
    """Removes an archive that failed verification and anything extracted from it.

    ``corpus.materialize_shared`` only extracts the archive when the tree is
    missing, so an unverified tree would otherwise outlive its corrupt archive and
    every later run would build from bytes nobody checked.
    """
    archive = vendor / ARCHIVE_NAME
    if archive.exists():
        try:
            archive.unlink()
            log(f"removed invalid archive {archive}")
        except OSError as error:  # pragma: no cover - permissions
            log(f"could not remove invalid archive {archive}: {error}")
    extracted = vendor / EXTRACTED_NAME
    if extracted.is_dir():
        shutil.rmtree(extracted, ignore_errors=True)
        log(f"removed tree {extracted} that was extracted from an unverified archive")
    for leftover in vendor.glob(f".{ARCHIVE_NAME}.part*"):
        _discard(leftover)


def describe(report: SourceReport) -> str:
    fields = [
        f"source {report.label}",
        f"url {report.url}",
        f"attempts {report.attempts}",
        f"outcome {report.outcome}",
    ]
    if report.final_url:
        fields.append(f"final-url {report.final_url}")
    if report.http_status is not None:
        fields.append(f"http {report.http_status}")
    if report.content_type:
        fields.append(f"content-type {report.content_type}")
    if report.content_length is not None:
        fields.append(f"announced-bytes {report.content_length}")
    fields.append(f"bytes-read {report.bytes_read}")
    if report.sha256:
        fields.append(f"sha256 {report.sha256}")
    if report.error:
        fields.append(f"error {report.error}")
    return "; ".join(fields)


def acquire(
    vendor: Path,
    *,
    offline: bool = False,
    attempts: int = DEFAULT_ATTEMPTS,
    timeout: float = DEFAULT_TIMEOUT,
    opener: Optional[Callable[[str, float], object]] = None,
    expected_digest: str = ZLIB_SHA256,
    sources: Sequence[tuple[str, str]] = SOURCES,
    require_prefix: Optional[str] = MEMBER_PREFIX,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> int:
    opener = opener or open_stream
    vendor.mkdir(parents=True, exist_ok=True)
    archive = vendor / ARCHIVE_NAME

    if archive.is_file():
        digest = sha256_file(archive)
        if digest == expected_digest:
            log(f"verified {archive} sha256={digest[:16]}… (existing archive, no download)")
            return 0
        log(f"cached archive {archive} is invalid: sha256={digest} != pinned {expected_digest}")
        remove_invalid_vendor(vendor, log)
        if offline:
            log("--offline: not downloading; the invalid archive was removed so an online run can repair it")
            return 1
        log("repairing the vendor directory from a verified source")
    elif offline:
        log(f"missing {archive} and --offline was given")
        return 1

    failures: list[SourceReport] = []
    for url, label in sources:
        ok, report = fetch_source(
            url,
            label,
            archive,
            expected_digest=expected_digest,
            attempts=attempts,
            timeout=timeout,
            opener=opener,
            require_prefix=require_prefix,
            sleep=sleep,
        )
        log(describe(report))
        if ok:
            log(f"verified {archive} sha256={report.sha256}")
            return 0
        failures.append(report)
        remove_invalid_vendor(vendor, log)

    log(f"no configured source produced an archive with the pinned SHA-256 {expected_digest}")
    for report in failures:
        log("failed source: " + describe(report))
    log(
        "nothing was promoted to "
        f"{archive}; the vendor directory is left without an archive rather than with "
        "unverified bytes"
    )
    return 1


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--vendor", default="/tmp/tracejit-realworld-v2/vendor")
    parser.add_argument("--offline", action="store_true", help="verify an existing archive only")
    parser.add_argument(
        "--attempts", type=int, default=DEFAULT_ATTEMPTS, help="attempts per source"
    )
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds allowed per attempt"
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.attempts < 1:
        parser.error("--attempts must be at least 1")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    return acquire(
        Path(args.vendor),
        offline=args.offline,
        attempts=args.attempts,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
