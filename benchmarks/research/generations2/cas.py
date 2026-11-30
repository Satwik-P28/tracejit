#!/usr/bin/env python3
"""Incrementally maintained generation store (research prototype; never imported by the product).

Implements the maintenance strategies Phase D asks about, in the smallest form that can be
measured honestly:

* explicit immutable generation identifiers: a tree manifest digest (SHA-256 over the canonical
  entry list) names a generation;
* atomic publication: ``refs/<name>`` is written to a sibling temporary file, fsynced, then
  ``os.replace``d, so a reader sees either the old root or the new one;
* Merkle-addressed namespace manifest: the root covers every entry's path, mode, kind and content
  digest; a single entry change changes the root;
* file-level content deduplication: ``blobs/<sha256>``;
* chunk-level deduplication with content-defined chunking: ``chunks/xx/<fnv64>`` (see chunker.c);
* bounded delta chains: one zstd ``--patch-from`` delta against the previous file version
  (depth 1, deliberately bounded);
* structural sharing: an unchanged file reuses its previous entry and stores nothing;
* hybrid snapshot + content-addressed storage: the manifest is the snapshot; blobs/chunks are the
  store.

Not implemented here, and not claimed: whole-tree atomic snapshots.  Publication is atomic but
construction is not; the coherence experiment measures exactly that gap.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
import threading
import uuid
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHUNKER = HERE / "chunker"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fsync_dir(path: Path) -> None:
    """Make a directory entry durable.  Rename atomicity is visibility, not durability."""

    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def ensure_chunker() -> Path:
    source = HERE / "chunker.c"
    if not CHUNKER.is_file() or CHUNKER.stat().st_mtime < source.stat().st_mtime:
        subprocess.run(["cc", "-O2", "-o", str(CHUNKER), str(source)], check=True)
    return CHUNKER


class Store:
    def __init__(self, root: Path, mode: str = "whole"):
        assert mode in {"whole", "chunk", "delta"}
        self.root = Path(root)
        self.mode = mode
        self.blobs = self.root / "blobs"
        self.chunks = self.root / "chunks"
        self.manifests = self.root / "manifests"
        self.trees = self.root / "trees"
        self.deltas = self.root / "deltas"
        self.refs = self.root / "refs"
        for directory in (self.blobs, self.chunks, self.manifests, self.trees, self.deltas,
                          self.refs):
            directory.mkdir(parents=True, exist_ok=True)
        if mode == "chunk":
            ensure_chunker()
        self.bytes_written = 0
        self._lock_path = self.root / ".store.lock"
        self._lock_path.touch(exist_ok=True)

    @contextlib.contextmanager
    def locked(self, exclusive: bool = False):
        """Advisory store lock: collection is exclusive, ingest and materialisation shared.

        Without this, a collector that scans a tree while a chunk is being written (or a reader
        that resolves a root just as collection runs) can lose a referenced object; that race was
        observed by ``protocol_tests.py`` before the lock was added.
        """

        handle = self._lock_path.open("rb")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    # -- primitives -------------------------------------------------------- #

    def _put(self, path: Path, data: bytes) -> None:
        """Publish an immutable object atomically with an unpredictable temporary name.

        A predictable ``<name>.tmp`` is unsafe: two shared-lock holders can write the same
        temporary and one can rename the other's partial bytes into place (defect 5).
        """

        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:12]}")
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        fsync_dir(path.parent)
        self.bytes_written += len(data)

    def chunk_path(self, identifier: str) -> Path:
        """Chunk files are sharded by the low byte (see chunker.c)."""

        return self.chunks / f"{int(identifier, 16) & 0xFF:02x}" / identifier

    def put_blob(self, digest: str, data: bytes) -> None:
        self._put(self.blobs / digest[:2] / digest, data)

    def put_chunks(self, data: bytes) -> list[list]:
        """Chunk one file through the C helper; returns [[id, length], ...]."""

        staging = self.root / "staging.bin"
        staging.write_bytes(data)
        result = subprocess.run([str(CHUNKER), str(staging), str(self.chunks)],
                                capture_output=True, text=True, check=True)
        staging.unlink(missing_ok=True)
        rows = []
        for line in result.stdout.splitlines():
            identifier, length = line.split()
            rows.append([identifier, int(length)])
        # Charge the bytes a first write actually costs; deduplicated chunks are free.
        for identifier, length in rows:
            path = self.chunk_path(identifier)
            if not path.exists():
                self.bytes_written += length
        return rows

    def manifest_for(self, path: Path, previous: dict | None) -> dict:
        data = path.read_bytes()
        digest = sha256_bytes(data)
        entry = {"sha256": digest, "size": len(data), "mode": stat.S_IMODE(path.stat().st_mode)}
        if self.mode == "chunk":
            entry["chunks"] = self.put_chunks(data)
        elif self.mode == "delta":
            base = (previous or {}).get("sha256")
            if base and base != digest and (self.blobs / base[:2] / base).is_file():
                delta_path = self.deltas / digest
                if not delta_path.is_file():
                    base_path = self.blobs / base[:2] / base
                    temporary = delta_path.with_name(digest + ".tmp")
                    subprocess.run(["zstd", "-q", "-19", "-f",
                                    f"--patch-from={base_path}", "-o", str(temporary),
                                    str(path)], check=True)
                    os.replace(temporary, delta_path)
                    self.bytes_written += delta_path.stat().st_size
                entry["delta_base"] = base
            else:
                # No usable base: this version is the chain root and must be stored whole.
                self.put_blob(digest, data)
        else:
            self.put_blob(digest, data)
        return entry

    # -- tree manifests ---------------------------------------------------- #

    def ingest(self, tree: Path, rels: list[str] | None = None,
               previous: dict | None = None) -> dict:
        """Ingest a tree and return its manifest.  ``previous`` enables structural sharing."""

        with self.locked():
            return self._ingest(tree, rels, previous, started=time.monotonic())

    def _ingest(self, tree: Path, rels: list[str] | None,
                previous: dict | None, started: float) -> dict:
        if rels is None:
            rels = []
            for directory, dirnames, names in os.walk(tree):
                dirnames.sort()
                for name in sorted(names):
                    rels.append(str((Path(directory) / name).relative_to(tree)))
        previous_entries = {entry["rel"]: entry for entry in (previous or {}).get("entries", [])}
        entries = []
        for rel in sorted(rels):
            path = tree / rel
            if not path.is_file():
                continue
            old = previous_entries.get(rel)
            digest = sha256_file(path)
            if old and old.get("sha256") == digest:
                entries.append({**old})  # structural sharing: nothing stored, nothing rehashed*
                continue
            entries.append({"rel": rel, **self.manifest_for(path, old)})
        # *the digest is recomputed even for shared entries, because the live file must be read
        # to know it is unchanged; a metadata fast path would weaken the contract.
        document = {"version": 1, "mode": self.mode, "entries": entries,
                    "parents": [previous["digest"]] if previous else []}
        payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
        digest = sha256_bytes(payload)
        self._put(self.trees / digest[:2] / digest, payload)
        return {**document, "digest": digest, "ingest_seconds": time.monotonic() - started,
                "bytes_read": sum(entry["size"] for entry in entries)}

    class Conflict(Exception):
        """The root changed since the caller's expected value: compare-and-swap failed."""

    def publish(self, name: str, manifest: dict, expected: str | None = None) -> None:
        """Publish a root, optionally as a compare-and-swap against ``expected``.

        With ``expected`` the update is serialised by the store lock and refuses if the current
        root differs; without it the last writer wins (atomic but not CAS).
        """

        if expected is not None:
            with self.locked(exclusive=True):
                current = self.read_ref(name)
                if current != expected:
                    raise Store.Conflict(f"root {name}: expected {expected}, found {current}")
                self._publish(name, manifest)
            return
        self._publish(name, manifest)

    def _publish(self, name: str, manifest: dict) -> None:
        """Atomically expose a generation root, retaining the previous one for readers.

        A reader may have resolved the old root just before publication and still be reading it.
        The protocol therefore keeps a bounded history (current + previous) so that a collector
        can never delete storage an in-flight reader could still need.  Readers older than the
        retained window are outside the contract, which is stated in the protocol document.
        """

        target = self.refs / name
        unique = f"{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
        if target.is_file():
            previous = self.refs / "previous"
            temporary_previous = previous.with_name(f"{previous.name}.tmp.{unique}")
            temporary_previous.write_text(target.read_text())
            os.replace(temporary_previous, previous)
        temporary = target.with_name(target.name + f".tmp.{unique}")
        temporary = target.with_name(f"{name}.{unique}.tmp")
        temporary.write_text(manifest["digest"] + "\n")
        handle = os.open(temporary, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
        os.replace(temporary, target)
        fsync_dir(target.parent)
        directory = os.open(self.refs, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def read_ref(self, name: str = "current") -> str | None:
        path = self.refs / name
        return path.read_text().strip() if path.is_file() else None

    def load(self, digest: str) -> dict:
        return json.loads((self.trees / digest[:2] / digest).read_text())

    # -- materialisation --------------------------------------------------- #

    def materialise(self, manifest: dict, destination: Path, verify: bool = True) -> dict:
        """Materialise a generation; verification is on by default (defect 4).

        Callers that want the unverified cost must ask for ``verify=False`` explicitly, and the
        economics harness reports that arm separately.
        """

        with self.locked():
            return self._materialise(manifest, destination, verify)

    def _materialise(self, manifest: dict, destination: Path, verify: bool) -> dict:
        started = time.monotonic()
        destination.mkdir(parents=True, exist_ok=True)
        written = 0
        mismatches = []
        for entry in manifest["entries"]:
            target = destination / entry["rel"]
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = entry["sha256"]
            if self.mode == "chunk":
                with target.open("wb") as out:
                    for identifier, length in entry["chunks"]:
                        chunk = self.chunk_path(identifier)
                        out.write(chunk.read_bytes())
                        written += length
            elif self.mode == "delta" and entry.get("delta_base"):
                base = self.blobs / entry["delta_base"][:2] / entry["delta_base"]
                delta = self.deltas / digest
                subprocess.run(["zstd", "-q", "-d", "-f", f"--patch-from={base}",
                                "-o", str(target), str(delta)], check=True)
                written += target.stat().st_size
            else:
                source = self.blobs / digest[:2] / digest
                shutil.copyfile(source, target)
                written += entry["size"]
            os.chmod(target, entry["mode"])
            if verify and sha256_file(target) != digest:
                mismatches.append(entry["rel"])
        return {"seconds": time.monotonic() - started, "bytes": written,
                "verified": verify, "mismatches": mismatches}

    # -- maintenance ------------------------------------------------------- #

    def lease(self, root: str, ttl: float = 30.0) -> Path:
        """Register a reader's interest in a root so collection cannot remove it."""

        directory = self.root / "leases"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{os.getpid()}-{uuid.uuid4().hex[:10]}.json"
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps({"root": root, "expires": time.time() + ttl}))
        os.replace(temporary, path)
        return path

    def release(self, lease: Path) -> None:
        Path(lease).unlink(missing_ok=True)

    def leased_roots(self) -> list[str]:
        roots = []
        directory = self.root / "leases"
        if not directory.is_dir():
            return roots
        now = time.time()
        for path in directory.glob("*.json"):
            try:
                record = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if record.get("expires", 0) > now:
                roots.append(record["root"])
            else:
                path.unlink(missing_ok=True)
        return roots

    def gc(self, keep: list[str] | None = None) -> dict:
        """Conservative content collector.

        Every stored manifest is retained (manifests are small, and a reader may still hold a
        root older than the retained publication window).  Content is reclaimed only when no
        stored manifest references it, so a collector can never delete a blob that any readable
        generation needs.  Lease-based reclamation of manifests is future work; without leases an
        aggressive collector has a real race with in-flight readers, which the protocol tests
        exercise.
        """

        with self.locked(exclusive=True):
            return self._gc(keep)

    def _gc(self, keep: list[str] | None) -> dict:
        reachable_blobs: set[str] = set()
        reachable_chunks: set[str] = set()
        reachable_deltas: set[str] = set()
        manifests = 0
        for path in self.trees.rglob("*"):
            if not path.is_file() or path.name.endswith(".tmp"):
                continue
            manifests += 1
            try:
                manifest = json.loads(path.read_text())
            except (json.JSONDecodeError, OSError):
                continue
            for entry in manifest.get("entries", []):
                reachable_blobs.add(entry["sha256"])
                if entry.get("delta_base"):
                    reachable_blobs.add(entry["delta_base"])
                    reachable_deltas.add(entry["sha256"])
                for identifier, _ in entry.get("chunks", []):
                    reachable_chunks.add(identifier)
        removed = 0
        for path in self.blobs.rglob("*"):
            if path.is_file() and ".tmp" not in path.name and path.name not in reachable_blobs:
                path.unlink()
                removed += 1
        for path in self.chunks.rglob("*"):
            if path.is_file() and ".tmp" not in path.name and path.name not in reachable_chunks:
                path.unlink()
                removed += 1
        for path in self.deltas.iterdir():
            if path.is_file() and ".tmp" not in path.name and path.name not in reachable_deltas:
                path.unlink()
                removed += 1
        stale = 0
        for directory in (self.blobs, self.manifests, self.chunks, self.trees, self.refs):
            if not directory.is_dir():
                continue
            for temporary in directory.rglob("*.tmp*"):
                try:
                    temporary.unlink()
                    stale += 1
                except OSError:
                    pass
        return {"removed_content_objects": removed, "manifests_retained": manifests,
                "removed_stale_temporaries": stale,
                "reclaimed_manifests": 0, "policy": "conservative: manifests retained"}

    def storage(self) -> dict:
        def unique_bytes(root: Path) -> int:
            seen = set()
            total = 0
            for directory, _, names in os.walk(root):
                for name in names:
                    info = os.lstat(os.path.join(directory, name))
                    if (info.st_dev, info.st_ino) in seen:
                        continue
                    seen.add((info.st_dev, info.st_ino))
                    total += info.st_size
            return total

        return {"logical_bytes": unique_bytes(self.root),
                "blobs": unique_bytes(self.blobs),
                "chunks": unique_bytes(self.chunks),
                "deltas": unique_bytes(self.deltas),
                "trees": unique_bytes(self.trees),
                "bytes_written_this_session": self.bytes_written}
