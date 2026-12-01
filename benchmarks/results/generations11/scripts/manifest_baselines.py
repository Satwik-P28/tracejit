#!/usr/bin/env python3
"""Compressed-manifest baselines (M0/M1/M2/M4) over a real corpus, with Git as the reference.

The Phase 10 result this tests is a *representation* problem: the generation store's manifest was
29% (crates/) and 45% (docs/) of retained bytes. Before building any persistent Merkle directory DAG,
the mandatory question is how much of that is simply "the manifest is not compressed and is encoded
as verbose JSON".

Arms, each an encoding of the same tree at the same revision
  M0  flat manifest, canonical text (one line per entry: path, mode, blob digest, size)
  M1  M0 compressed independently with Zstandard (level 19, the same class of codec Git uses)
  M2  compact canonical binary: varint counts/lengths, raw 32-byte digests, one mode byte
  M4  bounded adjacent-manifest delta: M2 entries added/removed/changed against the previous
      revision, then Zstandard-compressed

Reference
  Git   tree + commit objects actually retained on disk for the same revisions
        (`%(objectsize:disk)`, i.e. compressed and packed), plus payload logical bytes.

What is measured per arm: total retained manifest bytes over the revision sequence, bytes for the
final revision, and construction time on this host. Payload bytes are reported as logical bytes for
every arm because the payload is identical; Git's on-disk payload is reported separately and the
codec difference (zlib vs zstd) is stated rather than glossed over.

What is NOT measured here: reconstruction latency, and execution-linked generation metadata
(certificates, runtime references, declared outputs). Those live in the Phase 10 store, not in a
Git tree, so calling any of these arms "equivalent" to a generation would be false.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path


def git(arguments: list[str], cwd: Path) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout


def revisions(cwd: Path, subtree: str, count: int) -> list[str]:
    listing = git(["rev-list", "--max-count", str(count), "HEAD", "--", subtree], cwd).split()
    return list(reversed(listing))


def entries(cwd: Path, revision: str, subtree: str) -> list[tuple[str, str, str, int]]:
    """(path, mode, blob digest, size) in canonical order."""
    output = git(["ls-tree", "-r", "-l", "-z", revision, "--", subtree], cwd)
    rows = []
    for record in output.split("\0"):
        if not record:
            continue
        header, path = record.split("\t", 1)
        mode, kind, digest, size = header.split()
        if kind != "blob":
            continue
        rows.append((path, mode, digest, int(size)))
    return sorted(rows)


def encode_text(rows: list[tuple[str, str, str, int]]) -> bytes:
    return "".join(f"{path}\t{mode}\t{digest}\t{size}\n" for path, mode, digest, size in rows).encode()


def varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def encode_binary(rows: list[tuple[str, str, str, int]]) -> bytes:
    out = bytearray()
    out += varint(len(rows))
    mode_codes = {"100644": 0, "100755": 1, "120000": 2, "160000": 3}
    for path, mode, digest, size in rows:
        encoded = path.encode()
        out += varint(len(encoded)) + encoded
        out.append(mode_codes.get(mode, 9))
        out += bytes.fromhex(digest)
        out += varint(size)
    return bytes(out)


def zstd(payload: bytes, level: int = 19) -> bytes:
    process = subprocess.run(
        ["zstd", "-q", f"-{level}", "--stdout"], input=payload, capture_output=True, check=True
    )
    return process.stdout


def delta(previous: list[tuple], current: list[tuple]) -> list[tuple]:
    """Added or changed entries; a removal is encoded as a tombstone (path, size 0 digest 0)."""
    old = {path: (mode, digest, size) for path, mode, digest, size in previous}
    changes = []
    for path, mode, digest, size in current:
        if old.get(path) != (mode, digest, size):
            changes.append((path, mode, digest, size))
    new_paths = {path for path, _, _, _ in current}
    for path in old:
        if path not in new_paths:
            changes.append((path, "000000", "0" * 64, 0))
    return changes


def object_bytes(cwd: Path, revision: str, subtree: str) -> dict:
    """Git's retained bytes for tree/commit objects, and payload, at one revision."""
    listing = git(["rev-list", "--objects", revision], cwd).splitlines()
    wanted = [line for line in listing if line.endswith(subtree) or f" {subtree}/" in line]
    if not wanted:
        return {"trees": 0, "commits": 0, "blobs": 0, "blob_disk": 0}
    names = [line.split(" ", 1)[0] for line in wanted]
    check = subprocess.run(
        ["git", "cat-file", "--batch-check=%(objecttype) %(objectsize) %(objectsize:disk)"],
        cwd=cwd,
        input="\n".join(names),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip().splitlines()
    totals = {"trees": 0, "commits": 0, "blobs": 0, "blob_disk": 0}
    for line in check:
        parts = line.split()
        if len(parts) != 3:
            continue
        kind, _size, disk = parts
        if kind == "tree":
            totals["trees"] += int(disk)
        elif kind == "commit":
            totals["commits"] += int(disk)
        elif kind == "blob":
            totals["blobs"] += int(disk)
            totals["blob_disk"] += int(disk)
    return totals


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--subtree", required=True)
    parser.add_argument("--revisions", type=int, default=40)
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args()

    revisions_list = revisions(arguments.repo, arguments.subtree, arguments.revisions)
    if not revisions_list:
        raise SystemExit("no revisions for that subtree")

    arms = {"M0": 0, "M1": 0, "M2": 0, "M4": 0}
    final_sizes = {}
    payload_logical_unique = {}
    previous_binary = b""
    previous_rows: list[tuple] = []
    construction = {"M0": 0.0, "M1": 0.0, "M2": 0.0, "M4": 0.0}
    git_totals = {"trees": 0, "commits": 0, "blobs": 0, "blob_disk": 0}
    seen_git_objects: set[str] = set()
    sequences = []

    for revision in revisions_list:
        rows = entries(arguments.repo, revision, arguments.subtree)

        start = time.perf_counter()
        text = encode_text(rows)
        construction["M0"] += (time.perf_counter() - start) * 1000

        start = time.perf_counter()
        text_zstd = zstd(text)
        construction["M1"] += (time.perf_counter() - start) * 1000

        start = time.perf_counter()
        binary = encode_binary(rows)
        construction["M2"] += (time.perf_counter() - start) * 1000

        start = time.perf_counter()
        changes = delta(previous_rows, rows) if previous_rows else rows
        delta_zstd = zstd(encode_binary(changes))
        construction["M4"] += (time.perf_counter() - start) * 1000

        arms["M0"] += len(text)
        arms["M1"] += len(text_zstd)
        arms["M2"] += len(binary)
        arms["M4"] += len(delta_zstd) if previous_rows else len(binary)
        final_sizes = {"M0": len(text), "M1": len(text_zstd), "M2": len(binary), "M4": len(delta_zstd)}
        previous_rows = rows
        previous_binary = binary

        for path, _mode, digest, size in rows:
            payload_logical_unique[digest] = size

        totals = object_bytes(arguments.repo, revision, arguments.subtree)
        # Count each distinct Git object once: the store de-duplicates across revisions, and the
        # comparison must charge exactly that, or Git looks worse than it is.
        unique = git(
            ["rev-list", "--objects", revision], arguments.repo
        ).splitlines()
        fresh = [line for line in unique if f" {arguments.subtree}" in line or line.endswith(arguments.subtree)]
        names = [line.split(" ", 1)[0] for line in fresh]
        check = subprocess.run(
            ["git", "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize:disk)"],
            cwd=arguments.repo,
            input="\n".join(names),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip().splitlines()
        for line in check:
            parts = line.split()
            if len(parts) != 3 or parts[0] in seen_git_objects:
                continue
            seen_git_objects.add(parts[0])
            kind, disk = parts[1], int(parts[2])
            if kind == "tree":
                git_totals["trees"] += disk
            elif kind == "commit":
                git_totals["commits"] += disk
            elif kind == "blob":
                git_totals["blobs"] += disk
                git_totals["blob_disk"] += disk

        sequences.append(
            {
                "revision": revision,
                "entries": len(rows),
                "M0": len(text),
                "M1": len(text_zstd),
                "M2": len(binary),
                "M4": len(delta_zstd),
            }
        )
        previous_binary = binary

    payload_logical = sum(payload_logical_unique.values())
    result = {
        "corpus": {
            "repository": str(arguments.repo),
            "subtree": arguments.subtree,
            "revisions": len(revisions_list),
            "first": revisions_list[0],
            "last": revisions_list[-1],
        },
        "manifest_bytes_total": arms,
        "manifest_bytes_final_revision": final_sizes,
        "construction_ms_total": construction,
        "payload": {
            "unique_blobs": len(payload_logical_unique),
            "logical_bytes": payload_logical,
            "git_blob_disk_bytes": git_totals["blob_disk"],
            "note": "logical bytes are codec-independent; git blob disk bytes use zlib in the repo's pack",
        },
        "git": {
            "tree_disk_bytes": git_totals["trees"],
            "commit_disk_bytes": git_totals["commits"],
            "manifest_equivalent_bytes": git_totals["trees"] + git_totals["commits"],
        },
        "ratios": {
            "M1_over_M0": arms["M1"] / arms["M0"] if arms["M0"] else None,
            "M2_over_M0": arms["M2"] / arms["M0"] if arms["M0"] else None,
            "M4_over_M1": arms["M4"] / arms["M1"] if arms["M1"] else None,
            "M1_over_git": arms["M1"] / (git_totals["trees"] + git_totals["commits"] or 1),
            "M2_over_git": arms["M2"] / (git_totals["trees"] + git_totals["commits"] or 1),
            "M4_over_git": arms["M4"] / (git_totals["trees"] + git_totals["commits"] or 1),
        },
        "per_revision": sequences,
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(result, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k != "per_revision"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
