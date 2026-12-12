"""Content-addressed observation evidence for TJ-E001 revision 1.3.3.

Review item E001-B10.2. A digest set alone cannot be recomputed by an
independent verifier. Every observation is therefore also stored as a
structured manifest:

* the SHA-256 of the delivered stdout and stderr bytes;
* the exit status;
* one record per filesystem entry with its path, kind, content digest or
  symlink target, mode, uid, gid and modification time.

``observation_from_manifest`` rebuilds the seven registered observation digests
with code local to this module. The verifier calls it before it compares
anything, so it reconstructs the digests instead of trusting them.

The original bytes are kept in a content-addressed blob store. A blob is stored
once per digest. The manifest names the content digests, so duplicated output is
not stored twice.

This module imports nothing from the harness. Independence from ``oracle`` is
intentional: the verifier must not reuse the code that produced the record.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, Iterable, Mapping, Optional, Tuple

UNRESOLVED_SHA = "0" * 64
RESOLVED_SHA_KEYS = ("stdout_sha256", "stderr_sha256", "tree_sha256",
                     "mode_sha256", "mtime_sha256")
MANIFEST_KEYS = ("stdout_sha256", "stderr_sha256", "exit_status", "entries")
ENTRY_KEYS = ("path", "kind", "content_sha256", "target", "mode", "uid", "gid",
              "mtime_ns")
ENTRY_KINDS = ("file", "dir", "symlink")


class EvidenceError(ValueError):
    """A manifest or blob store is not usable as evidence."""


def content_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha(value) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) != 64 or any(
            character not in "0123456789abcdef" for character in value):
        raise EvidenceError("content digest is not a SHA-256 value: %r" % (value,))
    return value


def prestate_manifest_for(observation) -> dict:
    """Manifest for an observation that has entries but no process streams."""
    if observation.entries is None:
        return {}
    placeholder = type(observation)(stdout=b"", stderr=b"", exit_status=-1,
                                    entries=observation.entries)
    return manifest_for(placeholder)


def manifest_for(observation) -> dict:
    """Convert one ``oracle.Observation`` into its structured manifest.

    An unresolved observation has no manifest. A manifest with null required
    fields would not be evidence, so it is not written.
    """
    if (observation.stdout is None or observation.stderr is None
            or observation.exit_status is None or observation.entries is None):
        return {}
    entries = []
    if observation.entries is not None:
        for path in sorted(observation.entries):
            entry = observation.entries[path]
            entries.append({
                "path": path,
                "kind": entry.kind,
                "content_sha256": (content_sha256(entry.content)
                                   if entry.content is not None else None),
                "target": entry.target,
                "mode": entry.mode,
                "uid": entry.uid,
                "gid": entry.gid,
                "mtime_ns": entry.mtime_ns,
            })
    return {
        "stdout_sha256": (content_sha256(observation.stdout)
                          if observation.stdout is not None else None),
        "stderr_sha256": (content_sha256(observation.stderr)
                          if observation.stderr is not None else None),
        "exit_status": observation.exit_status,
        "entries": entries,
    }


def validate_manifest(manifest) -> list:
    """Return every structural problem in one manifest."""
    problems = []
    if not isinstance(manifest, Mapping):
        return ["observation manifest is not a mapping"]
    if set(manifest) != set(MANIFEST_KEYS):
        return ["observation manifest does not name exactly %s" % (MANIFEST_KEYS,)]
    for key in ("stdout_sha256", "stderr_sha256"):
        if manifest[key] is None:
            problems.append("manifest %s is missing" % key)
            continue
        try:
            _sha(manifest[key])
        except EvidenceError as error:
            problems.append(str(error))
    status = manifest["exit_status"]
    if isinstance(status, bool) or not isinstance(status, int):
        problems.append("manifest exit status is not an integer")
    entries = manifest["entries"]
    if not isinstance(entries, list):
        return problems + ["manifest entries are not a list"]
    paths = set()
    for entry in entries:
        if not isinstance(entry, Mapping) or set(entry) != set(ENTRY_KEYS):
            problems.append("manifest entry does not name exactly %s" % (ENTRY_KEYS,))
            continue
        path = entry["path"]
        if not isinstance(path, str) or not path or path in paths:
            problems.append("manifest entry path is empty or duplicated: %r" % (path,))
            continue
        paths.add(path)
        if entry["kind"] not in ENTRY_KINDS:
            problems.append("manifest entry has an unknown kind: %r" % (entry["kind"],))
        try:
            _sha(entry["content_sha256"])
        except EvidenceError as error:
            problems.append(str(error))
        if entry["kind"] == "file" and entry["content_sha256"] is None:
            problems.append("file entry %s has no content digest" % path)
        if entry["kind"] == "symlink" and not isinstance(entry["target"], str):
            problems.append("symlink entry %s has no target" % path)
        if entry["kind"] == "dir" and entry["content_sha256"] is not None:
            problems.append("directory entry %s has a content digest" % path)
        for name in ("mode", "uid", "gid", "mtime_ns"):
            value = entry[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                problems.append("manifest entry %s has a missing or bad %s"
                                % (path, name))
    return problems


def _structure_digest(entries: Sequence[Mapping]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(entry["path"].encode())
        digest.update(b"\0")
        digest.update(entry["kind"].encode())
        if entry["content_sha256"] is not None:
            digest.update(entry["content_sha256"].encode())
        if entry["target"] is not None:
            digest.update(entry["target"].encode())
        digest.update(b"\n")
    return digest.hexdigest()


def _mode_digest(entries: Sequence[Mapping]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        record = [entry["path"], entry["kind"]]
        if entry["target"] is not None:
            record.append(entry["target"])
        record.extend("" if entry[name] is None else str(entry[name])
                      for name in ("mode", "uid", "gid"))
        digest.update("\0".join(record).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def _mtime_digest(entries: Sequence[Mapping]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(entry["path"].encode())
        digest.update(b"\0")
        digest.update(b"" if entry["mtime_ns"] is None
                      else str(entry["mtime_ns"]).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def observation_from_manifest(manifest: Mapping) -> dict:
    """Recompute the registered seven-field observation from a manifest."""
    problems = validate_manifest(manifest)
    if problems:
        raise EvidenceError("; ".join(problems))
    entries = sorted(manifest["entries"], key=lambda entry: entry["path"])
    return {
        "stdout_sha256": manifest["stdout_sha256"] or UNRESOLVED_SHA,
        "stderr_sha256": manifest["stderr_sha256"] or UNRESOLVED_SHA,
        "exit_status": (manifest["exit_status"]
                        if manifest["exit_status"] is not None else -999),
        "tree_sha256": _structure_digest(entries) if entries else UNRESOLVED_SHA,
        "mode_sha256": _mode_digest(entries) if entries else UNRESOLVED_SHA,
        "mtime_sha256": _mtime_digest(entries) if entries else UNRESOLVED_SHA,
        "entry_count": len(entries),
    }


def manifest_paths(manifest: Mapping) -> Tuple[str, ...]:
    return tuple(sorted(entry["path"] for entry in manifest.get("entries", ())))


def entry_content_sha256(manifest: Mapping, path: str) -> Optional[str]:
    """The content digest of one named entry, or None when it is absent."""
    for entry in manifest.get("entries", ()):
        if entry.get("path") == path:
            return entry.get("content_sha256")
    return None


def prestate_digest_from_manifest(manifest: Mapping) -> str:
    """Recompute the pre-state digest from a retained pre-state manifest.

    This is the independent reconstruction of ``oracle.prestate_digest``. It
    covers path, kind, content, symlink target and every metadata field.
    """
    problems = validate_manifest(manifest)
    if problems:
        raise EvidenceError("; ".join(problems))
    digest = hashlib.sha256()
    for entry in sorted(manifest["entries"], key=lambda item: item["path"]):
        digest.update(entry["path"].encode())
        digest.update(b"\0")
        digest.update(entry["kind"].encode())
        digest.update(b"\0")
        if entry["content_sha256"] is not None:
            digest.update(entry["content_sha256"].encode())
        if entry["target"] is not None:
            digest.update(entry["target"].encode())
        for name in ("mode", "uid", "gid", "mtime_ns"):
            digest.update(b"\0")
            digest.update(str(entry[name]).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def is_resolved(observation: Mapping) -> bool:
    return all(observation.get(key) and observation.get(key) != UNRESOLVED_SHA
               for key in RESOLVED_SHA_KEYS)


def manifest_sha256(manifest: Mapping) -> str:
    payload = json.dumps(dict(manifest), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


class BlobStore:
    """Content-addressed original bytes. One file per digest."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, digest: str) -> Path:
        _sha(digest)
        return self.root / digest[:2] / digest

    def put(self, data: bytes) -> str:
        digest = content_sha256(data)
        target = self._path(digest)
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, target)
        return digest

    def get(self, digest: str) -> bytes:
        target = self._path(digest)
        if not target.is_file():
            raise EvidenceError("blob is missing for digest %s" % digest)
        return target.read_bytes()

    def has(self, digest: str) -> bool:
        return self._path(digest).is_file()


def store_observation(store: BlobStore, observation) -> str:
    """Write the original bytes and return the manifest content digest."""
    if observation.stdout is None or observation.stderr is None:
        # A pre-state manifest uses empty stream placeholders. Keep that blob
        # so the verifier can check every digest it names.
        store.put(b"")
    for name in ("stdout", "stderr"):
        value = getattr(observation, name)
        if value is not None:
            store.put(value)
    for entry in (observation.entries or {}).values():
        if entry.content is not None:
            store.put(entry.content)
    return manifest_sha256(manifest_for(observation))


def verify_blobs(manifest: Mapping, store: BlobStore) -> list:
    """Check every named digest against the stored original bytes."""
    problems = []
    for key in ("stdout_sha256", "stderr_sha256"):
        digest = manifest.get(key)
        if digest and not store.has(digest):
            problems.append("stdout/stderr blob is missing: %s" % digest)
        elif digest and content_sha256(store.get(digest)) != digest:
            problems.append("stdout/stderr blob does not match its digest: %s" % digest)
    for entry in manifest.get("entries", ()):
        digest = entry.get("content_sha256")
        if not digest:
            continue
        if not store.has(digest):
            problems.append("content blob is missing for %s" % entry.get("path"))
        elif content_sha256(store.get(digest)) != digest:
            problems.append("content blob does not match its digest at %s"
                            % entry.get("path"))
    return problems
