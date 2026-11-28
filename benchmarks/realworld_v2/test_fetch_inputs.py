#!/usr/bin/env python3
"""Self-tests for pinned-input acquisition.

The CI failure these cover was not a missing network: the download succeeded and the
*bytes were wrong*, so the fetcher must reject what it received, report exactly what
each source returned, leave no unverified archive behind, and recover from a vendor
directory that already holds bad bytes.

Everything here is offline. ``acquire`` takes the opener as an argument, so each
test supplies the exact response shape it needs (HTML, truncated, wrong digest,
valid archive) without touching the network.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fetch_inputs  # noqa: E402


def make_archive(name: str = "zlib-1.3.1/file.txt", content: bytes = b"payload\n") -> bytes:
    """A minimal real tar.gz, so the structural check is exercised for real."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo(name)
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class Response:
    """The subset of ``http.client.HTTPResponse`` the fetcher uses."""

    def __init__(
        self,
        body: bytes,
        *,
        status: int = 200,
        content_type: str = "application/x-gzip",
        url: str = "https://example.invalid/zlib-1.3.1.tar.gz",
        content_length: int | None = None,
        announce_full: bool = False,
    ) -> None:
        self._body = body
        self._offset = 0
        self.status = status
        self.url = url
        self.headers = {
            "Content-Type": content_type,
            "Content-Length": str(len(body) if content_length is None else content_length),
        }
        self.announce_full = announce_full

    def read(self, size: int) -> bytes:
        chunk = self._body[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *exc) -> None:
        return None


def opener_returning(*responses, repeat=None):
    """One opener that yields the given responses in order.

    ``repeat`` is a zero-argument factory used once the list is exhausted (for tests
    where every configured source must fail the same way); without it, an unexpected
    extra download is a test error.
    """

    class Opener:
        def __init__(self) -> None:
            self.calls: list[tuple[str, float]] = []
            self._responses = list(responses)

        def __call__(self, url: str, timeout: float):
            self.calls.append((url, timeout))
            if not self._responses:
                if repeat is None:
                    raise AssertionError(f"unexpected download attempt for {url}")
                item = repeat()
            else:
                item = self._responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    return Opener()


class AcquireTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="tracejit-fetch-test-")
        self.vendor = Path(self._temporary.name) / "vendor"
        self.vendor.mkdir()
        self.archive = self.vendor / fetch_inputs.ARCHIVE_NAME
        self.good = make_archive()
        self.good_digest = hashlib.sha256(self.good).hexdigest()
        self.sources = [("https://example.invalid/primary", "primary"), ("https://example.invalid/fallback", "fallback")]
        self.messages: list[str] = []

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def acquire(self, opener, **kwargs) -> int:
        return fetch_inputs.acquire(
            self.vendor,
            sources=self.sources,
            expected_digest=self.good_digest,
            opener=opener,
            sleep=lambda _: None,
            log=self.messages.append,
            **kwargs,
        )

    def assert_no_partials(self) -> None:
        leftovers = [path.name for path in self.vendor.iterdir() if ".part" in path.name]
        self.assertEqual(leftovers, [], "a rejected download must not be left behind")

    def test_valid_download_is_promoted(self) -> None:
        opener = opener_returning(Response(self.good))
        self.assertEqual(self.acquire(opener), 0)
        self.assertEqual(self.archive.read_bytes(), self.good)
        self.assert_no_partials()
        self.assertTrue(any("verified" in message for message in self.messages))

    def test_truncated_download_is_rejected_and_removed(self) -> None:
        truncated = self.good[: len(self.good) // 2]
        opener = opener_returning(
            repeat=lambda: Response(truncated, content_length=len(self.good))
        )
        self.assertEqual(self.acquire(opener, attempts=1), 1)
        self.assertFalse(self.archive.exists(), "a truncated download must never reach the final path")
        self.assert_no_partials()
        joined = "\n".join(self.messages)
        self.assertIn("truncated", joined)
        self.assertIn(f"read {len(truncated)} of {len(self.good)}", joined)

    def test_html_response_is_rejected_with_diagnostics(self) -> None:
        body = b"<!DOCTYPE html><html><body>proxy error</body></html>"
        opener = opener_returning(
            repeat=lambda: Response(body, content_type="text/html; charset=utf-8")
        )
        self.assertEqual(self.acquire(opener, attempts=1), 1)
        self.assertFalse(self.archive.exists())
        joined = "\n".join(self.messages)
        self.assertIn("content-type text/html", joined)
        self.assertIn("not an archive", joined)
        # Both configured sources are reported, not just the last one.
        self.assertIn("failed source: source primary", joined)
        self.assertIn("failed source: source fallback", joined)

    def test_corrupted_cached_archive_is_repaired(self) -> None:
        self.archive.write_bytes(b"<!DOCTYPE html>not an archive")
        opener = opener_returning(Response(self.good))
        self.assertEqual(self.acquire(opener), 0)
        self.assertEqual(self.archive.read_bytes(), self.good)
        joined = "\n".join(self.messages)
        self.assertIn("cached archive", joined)
        self.assertIn("repairing the vendor directory", joined)

    def test_corrupted_cached_archive_takes_its_extracted_tree_with_it(self) -> None:
        # corpus.py extracts only when the tree is missing, so an unverified tree would
        # outlive its archive and silently be built from.
        self.archive.write_bytes(b"garbage")
        extracted = self.vendor / fetch_inputs.EXTRACTED_NAME
        extracted.mkdir()
        (extracted / "zlib.h").write_text("stale\n")
        opener = opener_returning(Response(self.good))
        self.assertEqual(self.acquire(opener), 0)
        self.assertFalse(extracted.exists(), "the unverified extracted tree must be removed")
        self.assertEqual(self.archive.read_bytes(), self.good)

    def test_fallback_source_is_used_when_the_first_is_wrong(self) -> None:
        html = Response(b"<html>blocked</html>", content_type="text/html")
        opener = opener_returning(html, Response(self.good))
        self.assertEqual(self.acquire(opener, attempts=1), 0)
        self.assertEqual(self.archive.read_bytes(), self.good)
        self.assertEqual([call[0] for call in opener.calls], [url for url, _ in self.sources])
        fallback_lines = [m for m in self.messages if m.startswith("source fallback")]
        self.assertEqual(len(fallback_lines), 1, "\n".join(self.messages))
        self.assertIn("outcome verified", fallback_lines[0])
        self.assertIn("bytes-read", fallback_lines[0])

    def test_offline_verifies_an_existing_archive_without_network(self) -> None:
        self.archive.write_bytes(self.good)
        opener = opener_returning()  # any call would raise
        self.assertEqual(self.acquire(opener, offline=True), 0)
        self.assertEqual(opener.calls, [])
        self.assertTrue(any("existing archive" in message for message in self.messages))

    def test_offline_removes_a_corrupt_archive_and_refuses(self) -> None:
        self.archive.write_bytes(b"garbage bytes")
        opener = opener_returning()
        self.assertEqual(self.acquire(opener, offline=True), 1)
        self.assertEqual(opener.calls, [])
        self.assertFalse(self.archive.exists(), "the invalid archive must not be left in place")
        self.assertTrue(any("--offline" in message for message in self.messages))

    def test_offline_missing_archive_fails_without_network(self) -> None:
        opener = opener_returning()
        self.assertEqual(self.acquire(opener, offline=True), 1)
        self.assertEqual(opener.calls, [])
        self.assertFalse(self.archive.exists())

    def test_only_the_pinned_digest_is_accepted(self) -> None:
        # A structurally valid gzip of the wrong bytes must still be refused: structure is a
        # diagnostic, the pinned digest is the gate.
        other = make_archive(name="zlib-1.3.1/other.txt", content=b"different\n")
        opener = opener_returning(repeat=lambda: Response(other))
        self.assertEqual(self.acquire(opener, attempts=1), 1)
        self.assertFalse(self.archive.exists())
        joined = "\n".join(self.messages)
        self.assertIn("digest mismatch", joined)
        self.assertIn(hashlib.sha256(other).hexdigest(), joined)

    def test_retries_are_bounded(self) -> None:
        import urllib.error

        failing = urllib.error.URLError("connection refused")
        opener = opener_returning(repeat=lambda: failing)
        self.assertEqual(self.acquire(opener, attempts=2), 1)
        self.assertEqual(
            len(opener.calls), 4, "two sources, two attempts each, then stop"
        )
        joined = "\n".join(self.messages)
        self.assertIn("connection refused", joined)
        self.assertIn("attempts 2", joined)
        self.assertIn("no configured source", joined)

    def test_a_later_attempt_can_succeed(self) -> None:
        import urllib.error

        opener = opener_returning(
            urllib.error.URLError("temporary failure"), Response(self.good)
        )
        self.assertEqual(self.acquire(opener, attempts=2), 0)
        self.assertEqual(self.archive.read_bytes(), self.good)
        self.assertTrue(any("attempts 2" in message for message in self.messages))

    def test_gzip_that_is_not_a_tar_is_rejected(self) -> None:
        buffer = io.BytesIO()
        with gzip.GzipFile(fileobj=buffer, mode="wb") as stream:
            stream.write(b"just gzip, no tar\n")
        opener = opener_returning(repeat=lambda: Response(buffer.getvalue()))
        self.assertEqual(self.acquire(opener, attempts=1), 1)
        self.assertFalse(self.archive.exists())
        self.assertTrue(any("tar structure" in message for message in self.messages))

    def test_archive_without_the_expected_member_is_rejected(self) -> None:
        wrong_member = make_archive(name="something-else/file.txt")
        self.good_digest = hashlib.sha256(wrong_member).hexdigest()
        opener = opener_returning(repeat=lambda: Response(wrong_member))
        self.assertEqual(self.acquire(opener, attempts=1), 1)
        self.assertFalse(self.archive.exists())
        self.assertTrue(
            any("does not contain zlib-1.3.1/" in message for message in self.messages)
        )

    def test_pinned_constants_are_unchanged(self) -> None:
        # The fix must never be "accept what the server sent".
        self.assertEqual(
            fetch_inputs.ZLIB_SHA256,
            "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23",
        )
        self.assertEqual(fetch_inputs.ZLIB_URL, "https://zlib.net/fossils/zlib-1.3.1.tar.gz")
        self.assertIn(fetch_inputs.ZLIB_URL, [url for url, _ in fetch_inputs.SOURCES])


if __name__ == "__main__":
    unittest.main()
