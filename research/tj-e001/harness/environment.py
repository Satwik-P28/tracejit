"""Frozen host and toolchain pin for TJ-E001 revision 1.3.0 (E001-B8).

The pin is collected at run start and hashed. Every raw record carries the pin
digest, so records from different hosts or binaries cannot be mixed silently.
A pin with a missing required field is rejected.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

REQUIRED_FIELDS = (
    "kernel",
    "machine",
    "cpu_model",
    "cpu_count",
    "filesystem",
    "tmpdir_filesystem",
    "python_version",
    "compiler",
    "tool_versions",
    "binary_sha256",
    "path",
)


class EnvironmentError(ValueError):
    """The host pin is incomplete or inconsistent."""


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _filesystem(path: Path) -> str:
    """Filesystem of the containing mount, not only an exact mount point."""
    target = os.path.realpath(str(path))
    best = None
    try:
        for line in Path("/proc/mounts").read_text().splitlines():
            fields = line.split()
            if len(fields) < 3:
                continue
            mount = fields[1].replace("\\040", " ")
            if target == mount or target.startswith(mount.rstrip("/") + "/"):
                if best is None or len(mount) > len(best[0]):
                    best = (mount, fields[2], fields[3])
    except OSError:
        pass
    if best is None:
        return "unknown"
    return "%s (%s)" % (best[1], best[2])


def _tool_version(name: str) -> str:
    if not shutil.which(name):
        return "absent"
    result = subprocess.run([name, "--version"], capture_output=True, text=True)
    first = (result.stdout or result.stderr).strip().splitlines()
    return first[0].strip() if first else "unknown"


@dataclass(frozen=True)
class EnvironmentPin:
    kernel: str
    machine: str
    cpu_model: str
    cpu_count: int
    filesystem: str
    tmpdir_filesystem: str
    python_version: str
    compiler: str
    tool_versions: Dict[str, str]
    binary_sha256: str
    path: str
    binary_path: Optional[str] = None

    def __post_init__(self) -> None:
        for name in REQUIRED_FIELDS:
            value = getattr(self, name)
            if value in (None, "", 0, {}):
                raise EnvironmentError("environment pin is missing %s" % name)
        if not isinstance(self.cpu_count, int) or self.cpu_count <= 0:
            raise EnvironmentError("cpu_count must be a positive integer")
        if len(self.binary_sha256) != 64:
            raise EnvironmentError("binary_sha256 must be a SHA-256 hex digest")

    def to_dict(self) -> dict:
        return {
            "kernel": self.kernel,
            "machine": self.machine,
            "cpu_model": self.cpu_model,
            "cpu_count": self.cpu_count,
            "filesystem": self.filesystem,
            "tmpdir_filesystem": self.tmpdir_filesystem,
            "python_version": self.python_version,
            "compiler": self.compiler,
            "tool_versions": dict(self.tool_versions),
            "binary_sha256": self.binary_sha256,
            "path": self.path,
            "binary_path": self.binary_path,
            "runtime_identity_sha256": self.runtime_identity_sha256(),
        }

    def runtime_identity(self) -> dict:
        """The host facts a retained production explanation names as its runtime."""
        return {
            "kernel": self.kernel,
            "machine": self.machine,
            "cpu_model": self.cpu_model,
            "cpu_count": self.cpu_count,
            "python_version": self.python_version,
            "filesystem": self.filesystem,
            "tmpdir_filesystem": self.tmpdir_filesystem,
        }

    def runtime_identity_sha256(self) -> str:
        payload = json.dumps(self.runtime_identity(), sort_keys=True,
                             separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()


def collect(binary_path) -> EnvironmentPin:
    binary = Path(binary_path)
    if not binary.is_file():
        raise EnvironmentError("tested binary does not exist: %s" % binary)
    tmpdir = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    return EnvironmentPin(
        kernel=platform.release(),
        machine=platform.machine(),
        cpu_model=_cpu_model(),
        cpu_count=os.cpu_count() or 0,
        filesystem=_filesystem(binary.resolve().parent),
        tmpdir_filesystem=_filesystem(tmpdir),
        python_version=platform.python_version(),
        compiler=shutil.which("gcc") or "absent",
        tool_versions={name: _tool_version(name) for name in
                       ("gcc", "ar", "ld", "make", "python3", "tar", "gzip", "xz", "jq", "node")},
        binary_sha256=sha256_file(binary),
        path=os.environ.get("PATH", ""),
        binary_path=str(binary.resolve()),
    )
