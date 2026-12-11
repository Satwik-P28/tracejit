"""Actual production identity model, transcribed from the pinned Rust source.

This module is the only place where the harness defines what a production
identity is. It exists because revision 1.3.14 named two different objects with
one digest: a Python host fingerprint was compared with the Rust runtime
identity, and a SHA-256 digest was compared with a BLAKE3 executable hash.

Sources in the pinned production tree (research base
``ed18578deda93217b4bb9794b97a0a903f4eb31a``):

* ``crates/tracejit-effects/src/lib.rs`` lines 1330-1370: ``RuntimeIdentity``.
  Fields, in declaration order: ``os``, ``architecture``, ``kernel_release``,
  ``kernel_version``, ``hostname``, ``domain_name``, ``uid``, ``euid``, ``gid``,
  ``egid``, ``stack_limit_soft``, ``stack_limit_hard``, ``nofile_limit_soft``,
  ``nofile_limit_hard``, ``as_limit_soft``, ``as_limit_hard``,
  ``rss_limit_soft``, ``rss_limit_hard``, ``stdin``. ``stdin`` is an
  internally tagged enum (``kind`` = ``content`` with ``length`` and ``digest``,
  ``empty``, or ``unfingerprintable`` with ``reason``).
* ``crates/tracejit-effects/src/lib.rs`` lines 1372-1381:
  ``ExecutionIdentity`` (``executable_hash``, ``argv``, ``cwd``,
  ``environment``, ``input_dependencies``, ``runtime_identity``).
* ``crates/tracejit-guards/src/lib.rs`` lines 227-242: ``hash_reader`` uses
  ``blake3::Hasher``. The target executable digest is therefore BLAKE3.
* ``crates/tracejit-guards/src/lib.rs`` lines 611-674:
  ``current_runtime_identity`` fills those fields from ``uname``, the real and
  effective credential ids, ``getrlimit`` and the standard-input identity.
* ``crates/tracejit-guards/src/lib.rs`` lines 490-516: a standard-input content
  digest is BLAKE3 over the delivered bytes, with the byte length beside it.
* ``crates/tracejit-core/src/lib.rs`` lines 1634 and 1651-1673: the executable
  hash is ``hash_file`` (BLAKE3) and the lookup key hashes the compact
  ``serde_json`` bytes of the runtime identity.
* ``crates/tracejit-effects/src/lib.rs`` lines 34-51 and 74-77: ``Hash`` holds
  32 bytes and is serialized as 64 lowercase hexadecimal characters.

Serialization. ``serde_json::to_vec`` writes compact JSON in declaration order,
so the runtime identity digest below hashes exactly those bytes: the registered
fields in declaration order, no spaces, lowercase hex hashes, and the tagged
``stdin`` object with ``kind`` first.

The engine executable digest stays a SHA-256 of the approved binary, because
the approval pin and the run header record it that way. It is not a production
explanation field. The host environment fingerprint (CPU, filesystem, toolchain,
PATH) is separate again: it is authenticated approval material, and it is not a
runtime identity.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

RUNTIME_IDENTITY_FIELDS = (
    "os",
    "architecture",
    "kernel_release",
    "kernel_version",
    "hostname",
    "domain_name",
    "uid",
    "euid",
    "gid",
    "egid",
    "stack_limit_soft",
    "stack_limit_hard",
    "nofile_limit_soft",
    "nofile_limit_hard",
    "as_limit_soft",
    "as_limit_hard",
    "rss_limit_soft",
    "rss_limit_hard",
    "stdin",
)
RUNTIME_IDENTITY_STRING_FIELDS = (
    "os", "architecture", "kernel_release", "kernel_version", "hostname",
    "domain_name",
)
# The Rust struct declares the credential fields as ``u32`` and the limit
# fields as ``u64``. A value outside those widths is not the production value.
RUNTIME_IDENTITY_U32_FIELDS = ("uid", "euid", "gid", "egid")
RUNTIME_IDENTITY_U64_FIELDS = (
    "stack_limit_soft", "stack_limit_hard", "nofile_limit_soft",
    "nofile_limit_hard", "as_limit_soft", "as_limit_hard", "rss_limit_soft",
    "rss_limit_hard",
)
RUNTIME_IDENTITY_INT_FIELDS = (RUNTIME_IDENTITY_U32_FIELDS
                               + RUNTIME_IDENTITY_U64_FIELDS)
STDIN_KINDS = ("content", "empty", "unfingerprintable")
_U32_MAX = (1 << 32) - 1
_U64_MAX = (1 << 64) - 1
STDIN_UNFINGERPRINTABLE_PREFIX = (
    "standard input is not a regular file, so its bytes cannot be read without "
    "consuming them (")


class IdentityError(ValueError):
    """A retained identity cannot be the production representation."""


# ---------------------------------------------------------------------------
# BLAKE3, the production hash algorithm. Pure Python so the research harness
# has no dependency the pinned production tree does not use.
# ---------------------------------------------------------------------------

_IV = (
    0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
    0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19,
)
_MSG_PERMUTATION = (2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8)
_CHUNK_START = 1
_CHUNK_END = 2
_PARENT = 4
_ROOT = 8
_BLOCK_LEN = 64
_CHUNK_LEN = 1024
_MASK = 0xFFFFFFFF


def _rotr(value: int, shift: int) -> int:
    return ((value >> shift) | (value << (32 - shift))) & _MASK


def _g(state, a, b, c, d, mx, my) -> None:
    state[a] = (state[a] + state[b] + mx) & _MASK
    state[d] = _rotr(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & _MASK
    state[b] = _rotr(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b] + my) & _MASK
    state[d] = _rotr(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & _MASK
    state[b] = _rotr(state[b] ^ state[c], 7)


def _round(state, message) -> None:
    _g(state, 0, 4, 8, 12, message[0], message[1])
    _g(state, 1, 5, 9, 13, message[2], message[3])
    _g(state, 2, 6, 10, 14, message[4], message[5])
    _g(state, 3, 7, 11, 15, message[6], message[7])
    _g(state, 0, 5, 10, 15, message[8], message[9])
    _g(state, 1, 6, 11, 12, message[10], message[11])
    _g(state, 2, 7, 8, 13, message[12], message[13])
    _g(state, 3, 4, 9, 14, message[14], message[15])


def _compress(cv, block_words, counter: int, block_len: int, flags: int):
    state = list(cv) + list(_IV[:4]) + [
        counter & _MASK, (counter >> 32) & _MASK, block_len & _MASK, flags]
    message = list(block_words)
    for _ in range(7):
        _round(state, message)
        message = [message[index] for index in _MSG_PERMUTATION]
    for index in range(8):
        state[index] ^= state[index + 8]
        state[index + 8] ^= cv[index]
    return state


def _words(block: bytes):
    return [int.from_bytes(block[index:index + 4], "little")
            for index in range(0, 64, 4)]


def _blocks(chunk: bytes):
    blocks = [chunk[index:index + _BLOCK_LEN]
              for index in range(0, len(chunk), _BLOCK_LEN)]
    return blocks or [b""]


def _chunk_state(chunk: bytes, counter: int):
    """The state before the chunk's final block, plus that block.

    BLAKE3 applies the root flag to the compression of the final block itself,
    so the digest of a one-chunk input must not follow a non-root compression
    of the same block. The chaining value carried into the last block is kept.
    """
    cv = list(_IV)
    blocks = _blocks(chunk)
    for position, block in enumerate(blocks[:-1]):
        padded = block + b"\x00" * (_BLOCK_LEN - len(block))
        flags = _CHUNK_START if position == 0 else 0
        cv = _compress(cv, _words(padded), counter, len(block), flags)[:8]
    last = blocks[-1]
    flags = _CHUNK_END
    if len(blocks) == 1:
        flags |= _CHUNK_START
    return cv, last, flags


def _chunk_cv(chunk: bytes, counter: int):
    cv, last, flags = _chunk_state(chunk, counter)
    padded = last + b"\x00" * (_BLOCK_LEN - len(last))
    return _compress(cv, _words(padded), counter, len(last), flags)[:8]


def _chunk_root(chunk: bytes, counter: int) -> bytes:
    cv, last, flags = _chunk_state(chunk, counter)
    padded = last + b"\x00" * (_BLOCK_LEN - len(last))
    output = _compress(cv, _words(padded), counter, len(last), flags | _ROOT)
    return b"".join(word.to_bytes(4, "little") for word in output[:8])


def _parent_cv(left, right):
    block = b"".join(word.to_bytes(4, "little") for word in left + right)
    return _compress(_IV, _words(block), 0, _BLOCK_LEN, _PARENT)[:8]


def _parent_root(left, right) -> bytes:
    block = b"".join(word.to_bytes(4, "little") for word in left + right)
    output = _compress(_IV, _words(block), 0, _BLOCK_LEN, _PARENT | _ROOT)
    return b"".join(word.to_bytes(4, "little") for word in output[:8])


def blake3(data: bytes) -> bytes:
    """The production digest: BLAKE3 over the delivered bytes."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("blake3 input must be bytes")
    data = bytes(data)
    chunks = [data[index:index + _CHUNK_LEN]
              for index in range(0, len(data), _CHUNK_LEN)] or [b""]
    if len(chunks) == 1:
        return _chunk_root(chunks[0], 0)
    stack = []
    for index, chunk in enumerate(chunks[:-1]):
        cv = _chunk_cv(chunk, index)
        level = index + 1
        while level % 2 == 0:
            left, _size = stack.pop()
            cv = _parent_cv(left, cv)
            level //= 2
        stack.append((cv, index + 1))
    last = chunks[-1]
    counter = len(chunks) - 1
    right = _chunk_cv(last, counter)
    node = ("chunk", last, counter, right)
    while stack:
        left, _size = stack.pop()
        node = ("parent", left, right)
        right = _parent_cv(left, right)
    if node[0] == "chunk":
        return _chunk_root(node[1], node[2])
    return _parent_root(node[1], node[2])


def blake3_hex(data: bytes) -> str:
    return blake3(data).hex()


def blake3_file(path) -> Tuple[str, int]:
    """BLAKE3 of a file, with its length, in bounded reads."""
    digest = _Hasher()
    length = 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
            length += len(chunk)
    return digest.hexdigest(), length


class _Hasher:
    """A streaming BLAKE3 that accepts data in pieces.

    The production guards hash a file with one pass. The harness keeps the
    same one-pass property without buffering a whole binary.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._stack: list = []
        self._chunks = 0

    def update(self, data: bytes) -> "_Hasher":
        self._buffer.extend(data)
        while len(self._buffer) > _CHUNK_LEN:
            chunk = bytes(self._buffer[:_CHUNK_LEN])
            del self._buffer[:_CHUNK_LEN]
            cv = _chunk_cv(chunk, self._chunks)
            self._chunks += 1
            level = self._chunks
            while level % 2 == 0:
                left, _size = self._stack.pop()
                cv = _parent_cv(left, cv)
                level //= 2
            self._stack.append((cv, self._chunks))
        return self

    def hexdigest(self) -> str:
        return self.digest().hex()

    def digest(self) -> bytes:
        """Finalize without consuming the hasher, like the reference BLAKE3."""
        chunk = bytes(self._buffer)
        right = _chunk_cv(chunk, self._chunks)
        node = ("chunk", chunk, self._chunks, right)
        stack = list(self._stack)
        while stack:
            left, _size = stack.pop()
            node = ("parent", left, right)
            right = _parent_cv(left, right)
        if node[0] == "chunk":
            return _chunk_root(node[1], node[2])
        return _parent_root(node[1], node[2])


# ---------------------------------------------------------------------------
# Runtime identity
# ---------------------------------------------------------------------------

def _domain_name() -> str:
    """Read ``utsname.domainname``, which Python's uname result omits."""
    import ctypes

    class Utsname(ctypes.Structure):
        _fields_ = [(name, ctypes.c_char * 65) for name in
                    ("sysname", "nodename", "release", "version", "machine",
                     "domainname")]

    info = Utsname()
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return ""
    if libc.uname(ctypes.byref(info)) != 0:
        return ""
    return info.domainname.decode(errors="replace")


def _uname_field() -> Dict[str, str]:
    info = os.uname()
    return {"os": info.sysname, "architecture": info.machine,
            "kernel_release": info.release, "kernel_version": info.version,
            "hostname": info.nodename, "domain_name": _domain_name()}


_RLIM_INFINITY = 18446744073709551615


def _limit(resource) -> Tuple[int, int]:
    """A ``getrlimit`` pair as the production ``u64`` fields carry it.

    Python reports an infinite limit as ``-1``. Rust's ``rlim_t`` is unsigned,
    so the production identity holds ``u64::MAX`` for the same value.
    """
    import resource as limits
    soft, hard = limits.getrlimit(resource)
    return (int(soft) if soft >= 0 else _RLIM_INFINITY,
            int(hard) if hard >= 0 else _RLIM_INFINITY)


def _stdin_identity(stdin_link: str = "/proc/self/fd/0") -> dict:
    """``stdin_identity_for`` from the pinned guards, including its refusals.

    Production inspects the link, reads a regular file through a second open and
    refuses when that inspection or read fails. It is not an
    ``unfingerprintable`` identity: the collection itself fails. A non-regular
    source carries the production reason, which names the link target and the
    full ``st_mode`` in octal. That string is part of the serialized identity, so
    a different reason is a different identity.
    """
    try:
        info = os.stat(stdin_link)
    except OSError as error:
        raise IdentityError("could not inspect stdin: %s" % error)
    if stat.S_ISREG(info.st_mode):
        digest = _Hasher()
        length = 0
        try:
            with open(stdin_link, "rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
                    length += len(chunk)
        except OSError as error:
            raise IdentityError("could not read stdin: %s" % error)
        return {"kind": "content", "length": length,
                "digest": digest.hexdigest()}
    if stat.S_ISCHR(info.st_mode):
        try:
            null = os.stat("/dev/null")
        except OSError:
            null = None
        if null is not None and null.st_rdev == info.st_rdev:
            return {"kind": "empty"}
    try:
        target = os.readlink(stdin_link)
    except OSError:
        target = "unknown target"
    return {"kind": "unfingerprintable",
            "reason": "%s%s mode %s)" % (
                STDIN_UNFINGERPRINTABLE_PREFIX, target, format(info.st_mode, "#o"))}


def collect_runtime_identity() -> dict:
    """The runtime identity the pinned production guards would record.

    There is no process-wide cache. Production collects the identity once per
    prepared execution, and two of its inputs are mutable: credentials and
    resource limits can change, and a standard-input source can be replaced.
    A caller that must use one identity for several fields collects it once and
    retains that object; a cache here would answer with a stale identity.
    """
    import resource as limits
    stack = _limit(limits.RLIMIT_STACK)
    nofile = _limit(limits.RLIMIT_NOFILE)
    address_space = _limit(limits.RLIMIT_AS)
    rss = _limit(limits.RLIMIT_RSS)
    identity = dict(_uname_field())
    identity.update({
        "uid": os.getuid(), "euid": os.geteuid(),
        "gid": os.getgid(), "egid": os.getegid(),
        "stack_limit_soft": stack[0], "stack_limit_hard": stack[1],
        "nofile_limit_soft": nofile[0], "nofile_limit_hard": nofile[1],
        "as_limit_soft": address_space[0], "as_limit_hard": address_space[1],
        "rss_limit_soft": rss[0], "rss_limit_hard": rss[1],
        "stdin": _stdin_identity(),
    })
    return {name: identity[name] if name != "stdin" else dict(identity["stdin"])
            for name in RUNTIME_IDENTITY_FIELDS}


def runtime_identity_problems(value, label: str = "runtime identity") -> list:
    """Every reason ``value`` is not the production runtime identity."""
    problems = []
    if not isinstance(value, Mapping):
        return ["%s is not an object" % label]
    # Field *order* is fixed by ``runtime_identity_bytes``; a retained mapping
    # may have been written with sorted keys and still carry the same fields.
    if set(value) != set(RUNTIME_IDENTITY_FIELDS):
        problems.append("%s does not have exactly the production fields" % label)
    for name in RUNTIME_IDENTITY_STRING_FIELDS:
        if not isinstance(value.get(name), str):
            problems.append("%s.%s is not a string" % (label, name))
    for name in RUNTIME_IDENTITY_U32_FIELDS:
        item = value.get(name)
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= _U32_MAX:
            problems.append("%s.%s is not a u32" % (label, name))
    for name in RUNTIME_IDENTITY_U64_FIELDS:
        item = value.get(name)
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= _U64_MAX:
            problems.append("%s.%s is not a u64" % (label, name))
    stdin = value.get("stdin")
    if not isinstance(stdin, Mapping):
        problems.append("%s.stdin is not an object" % label)
        return problems
    kind = stdin.get("kind")
    if kind not in STDIN_KINDS:
        problems.append("%s.stdin.kind is not registered" % label)
        return problems
    if kind == "content":
        if set(stdin) != {"kind", "length", "digest"}:
            problems.append("%s.stdin content does not have its production fields"
                            % label)
        length = stdin.get("length")
        if isinstance(length, bool) or not isinstance(length, int) \
                or not 0 <= length <= _U64_MAX:
            problems.append("%s.stdin.length is not a u64 byte count" % label)
        if not _is_hash(stdin.get("digest")):
            problems.append("%s.stdin.digest is not a BLAKE3 digest" % label)
    elif kind == "unfingerprintable":
        if set(stdin) != {"kind", "reason"} or not isinstance(
                stdin.get("reason"), str):
            problems.append("%s.stdin reason is not the production form" % label)
    elif set(stdin) != {"kind"}:
        problems.append("%s.stdin empty does not have its production fields" % label)
    return problems


def _is_hash(value) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(character in "0123456789abcdef" for character in value))


def _canonical_stdin(stdin) -> dict:
    """The tagged enum in its declaration order, whatever the insertion order."""
    kind = stdin["kind"]
    if kind == "content":
        return {"kind": "content", "length": stdin["length"],
                "digest": stdin["digest"]}
    if kind == "empty":
        return {"kind": "empty"}
    return {"kind": "unfingerprintable", "reason": stdin["reason"]}


def runtime_identity_bytes(value) -> bytes:
    """The bytes ``serde_json::to_vec(RuntimeIdentity)`` writes.

    Both objects are rebuilt in declaration order: the outer struct and the
    nested ``stdin`` enum. A retained mapping may have been written with sorted
    keys, so its insertion order is not the production order and must not decide
    the digest.
    """
    problems = runtime_identity_problems(value)
    if problems:
        raise IdentityError("; ".join(problems))
    payload = {name: value[name] for name in RUNTIME_IDENTITY_FIELDS}
    payload["stdin"] = _canonical_stdin(value["stdin"])
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()


def runtime_identity_digest(value) -> Optional[str]:
    """BLAKE3 of the production serialization, or ``None`` if it is not one."""
    try:
        return blake3_hex(runtime_identity_bytes(value))
    except IdentityError:
        return None


# ---------------------------------------------------------------------------
# Production wire forms
#
# ``ExecutionIdentity.argv`` is ``Vec<OsString>`` and ``environment`` is a
# ``BTreeMap<OsString, OsString>`` serialized through ``os_map`` as a sequence
# of key-value pairs. On Unix, serde serializes an ``OsString`` as the
# externally tagged newtype variant ``{"Unix": [bytes...]}`` (serde 1.0.229,
# the version in the pinned ``Cargo.lock``). A retained explanation is decoded
# from exactly that form; a plain string is not the production representation of
# an argument.
# ---------------------------------------------------------------------------

def decode_os_string(value, *, allow_plain: bool = False) -> Optional[str]:
    """Decode one ``OsString`` wire value to text, or ``None``."""
    if allow_plain and isinstance(value, str):
        return value
    if not isinstance(value, Mapping) or set(value) != {"Unix"}:
        return None
    raw = value.get("Unix")
    if not isinstance(raw, list) or any(
            isinstance(item, bool) or not isinstance(item, int)
            or not 0 <= item <= 255 for item in raw):
        return None
    try:
        return bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        return None


def encode_os_string(text: str) -> dict:
    """The wire value a production explanation carries for ``text``."""
    return {"Unix": list(text.encode("utf-8"))}


def decode_os_string_list(value) -> Optional[list]:
    """Decode ``Vec<OsString>`` (argv), or ``None`` if it is not that form."""
    if not isinstance(value, list):
        return None
    decoded = []
    for item in value:
        text = decode_os_string(item)
        if text is None:
            return None
        decoded.append(text)
    return decoded


def decode_os_environment(value, *, allow_plain: bool = False):
    """Decode the environment wire form to a mapping, or ``None``."""
    if allow_plain and isinstance(value, Mapping):
        return dict(value)
    if not isinstance(value, list):
        return None
    pairs = {}
    for entry in value:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            return None
        key = decode_os_string(entry[0])
        item = decode_os_string(entry[1])
        if key is None or item is None:
            return None
        pairs[key] = item
    return pairs


def encode_os_environment(pairs: Mapping) -> list:
    """The wire value a production explanation carries for ``pairs``."""
    return [[encode_os_string(key), encode_os_string(value)]
            for key, value in pairs.items()]


# ---------------------------------------------------------------------------
# Target command executable
# ---------------------------------------------------------------------------

def _component_count(program: str) -> int:
    """``Path::components().count()`` from the pinned Rust core.

    A root component counts once; every remaining non-empty component counts,
    including ``.`` and ``..``. A leading ``./`` is therefore two components,
    which is why production joins it to the working directory instead of
    searching ``PATH`` for it.
    """
    count = 1 if program.startswith("/") else 0
    return count + sum(1 for part in program.split("/") if part)


def resolve_executable(program: str, cwd, env: Mapping[str, str]) -> Optional[Path]:
    """Resolve a command the way ``resolve_executable`` in the pinned core does.

    A name with more than one path component is joined to the execution working
    directory when relative, then canonicalized and required to be a file. A
    bare name is searched over ``PATH`` from the recorded environment, in order,
    relative to that same working directory, and canonicalized. The verifier's
    own working directory never participates.
    """
    if not isinstance(program, str) or not program:
        return None
    base = Path(cwd) if cwd else Path(os.getcwd())
    if _component_count(program) > 1:
        path = Path(program) if program.startswith("/") else base / program
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            return None
        return resolved if resolved.is_file() else None
    search = (env or {}).get("PATH")
    if not isinstance(search, str):
        return None
    for directory in search.split(":"):
        candidate = Path(program) if directory == "" else Path(directory) / program
        if not candidate.is_absolute():
            candidate = base / candidate
        if candidate.is_file():
            try:
                return candidate.resolve(strict=True)
            except OSError:
                return None
    return None


_ARTIFACT_CACHE: Dict[tuple, Tuple[str, int]] = {}


def artifact_digest(path) -> Tuple[str, int]:
    """BLAKE3 and length of a file, re-read only when the artifact changes."""
    info = os.stat(path)
    key = (str(path), info.st_size, info.st_mtime_ns, info.st_ino)
    if key not in _ARTIFACT_CACHE:
        _ARTIFACT_CACHE[key] = blake3_file(path)
    return _ARTIFACT_CACHE[key]


def target_executable(tokens, env: Mapping[str, str], cwd=None) -> dict:
    """Independently established identity of the target command executable.

    The record names the registered argv[0], the path resolution produced, the
    file length and its BLAKE3 digest. It is resolution-time artifact identity,
    not an observation of which inode a running process executed.
    """
    if not tokens:
        raise IdentityError("the registered command is empty")
    program = str(tokens[0])
    path = resolve_executable(program, cwd, env)
    if path is None:
        raise IdentityError("the target command executable is not resolvable: %s"
                            % program)
    digest, length = artifact_digest(path)
    return {"argv0": program, "path": str(path), "length": length,
            "algorithm": "blake3", "digest": digest}


def target_executable_problems(record, command, issues: list, *,
                               label: str = "target executable",
                               rehash: bool = True) -> Optional[str]:
    """Validate target evidence and return its digest, or ``None``.

    The evidence must name the registered argv[0], an absolute resolved path, a
    BLAKE3 digest and a byte length. When the artifact is still readable the
    verifier re-hashes it, so the digest is an independent fact and not a copy
    of the explanation.
    """
    if not isinstance(record, Mapping):
        issues.append("%s evidence is not an object" % label)
        return None
    if list(command or ()) and record.get("argv0") != str(list(command)[0]):
        issues.append("%s evidence names another command" % label)
    path = record.get("path")
    if not isinstance(path, str) or not os.path.isabs(path):
        issues.append("%s evidence has no absolute resolved path" % label)
        return None
    if record.get("algorithm") != "blake3":
        issues.append("%s evidence does not name the production BLAKE3 algorithm"
                      % label)
        return None
    digest = record.get("digest")
    if not _is_hash(digest):
        issues.append("%s evidence is not a BLAKE3 digest" % label)
        return None
    length = record.get("length")
    if isinstance(length, bool) or not isinstance(length, int) or length < 0:
        issues.append("%s evidence has no byte length" % label)
        return None
    if rehash:
        try:
            actual, actual_length = blake3_file(path)
        except OSError as error:
            issues.append("%s artifact cannot be re-read: %s" % (label, error))
            return None
        if actual != digest:
            issues.append("%s evidence does not reconstruct the artifact" % label)
            return None
        if actual_length != length:
            issues.append("%s evidence byte length contradicts the artifact"
                          % label)
            return None
    return digest


def target_resolution_problems(record, identity, issues: list, *,
                               label: str = "target executable") -> Optional[str]:
    """Bind the retained target evidence to the retained environment identity.

    The explanation names the environment it resolved under, in the production
    ``OsString`` wire form, so the verifier resolves the registered command again
    from those bytes and the recorded working directory. A path the recorded
    ``PATH`` does not produce is not the target the engine executed.
    """
    if not isinstance(identity, Mapping):
        issues.append("%s: the explanation has no execution identity" % label)
        return None
    pairs = decode_os_environment(identity.get("environment"))
    if pairs is None:
        issues.append("%s: the explanation environment is not the production "
                      "key-value wire form" % label)
        return None
    argv = decode_os_string_list(identity.get("argv"))
    if not argv:
        issues.append("%s: the explanation command vector is not the production "
                      "OsString wire form" % label)
        return None
    resolved = resolve_executable(argv[0], identity.get("cwd"), pairs)
    if resolved is None:
        issues.append("%s: the recorded environment does not resolve the command"
                      % label)
        return None
    if str(resolved) != record.get("path"):
        issues.append("%s: the recorded environment resolves another file" % label)
        return None
    return str(resolved)
