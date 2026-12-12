# Production identity sources for TJ-E001 revision 1.3.15

This note records what the pinned production implementation actually names and
how it names it. Revision 1.3.14 compared objects that are not the same object:
a SHA-256 file digest with a BLAKE3 executable hash, and a Python host
fingerprint with the Rust execution runtime identity. The harness now begins
from these production types.

Research base: `ed18578deda93217b4bb9794b97a0a903f4eb31a`.
No production file is modified.

## 1. Engine executable

The approved TraceJIT binary is approval material. The run header and the grant
record `binary_sha256`, a SHA-256 of that file. It is not a production report
field and it is not produced by `explain`.

## 2. Target command executable

`hash_file` in `crates/tracejit-guards/src/lib.rs` (lines 227-257) reads the
file through `hash_reader`, which uses `blake3::Hasher` (line 230). The digest
of the target command executable is therefore **BLAKE3**, printed as 64
lowercase hexadecimal characters (`Hash` in
`crates/tracejit-effects/src/lib.rs`, lines 34-51).

`PreparedExecution::new` (`crates/tracejit-core/src/lib.rs`, lines 1622-1648)
resolves the command, hashes the resolved file and stores it as
`ExecutionIdentity.executable_hash` (lines 1330-1337). Resolution
(`resolve_executable`, lines 1709-1732) counts `Path::components()`. A name with
more than one component (including a leading `./`, which is a `CurDir`
component) is joined to the execution working directory when relative. Only a
single-component name is searched over `PATH` from the child environment, in
order, and every candidate is canonicalized. `std::env::split_paths` keeps
empty entries, and a relative or empty entry is evaluated against the
execution process's working directory, because that is the process that calls
`is_file()` and `canonicalize()`.

The harness records target evidence (`argv0`, resolved absolute path, byte
length, `algorithm = "blake3"`, digest). The verifier resolves the registered
command again from the explanation's recorded environment and hashes the file
again. This is resolution-time artifact identity. It is not a claim about which
inode a running process executed.

## 3. Execution runtime identity

`RuntimeIdentity` in `crates/tracejit-effects/src/lib.rs` (lines 1330-1370),
filled by `current_runtime_identity`
(`crates/tracejit-guards/src/lib.rs`, lines 611-674), has these fields in this
declaration order:

```
os, architecture, kernel_release, kernel_version, hostname, domain_name,
uid, euid, gid, egid,
stack_limit_soft, stack_limit_hard, nofile_limit_soft, nofile_limit_hard,
as_limit_soft, as_limit_hard, rss_limit_soft, rss_limit_hard, stdin
```

`stdin` is an internally tagged enum (`kind` first):

- `{"kind":"content","length":N,"digest":"<BLAKE3>"}`
- `{"kind":"empty"}`
- `{"kind":"unfingerprintable","reason":"..."}`

The field widths are the Rust declarations: `uid`, `euid`, `gid` and `egid` are
`u32`; `stack_limit_*`, `nofile_limit_*`, `as_limit_*`, `rss_limit_*` and the
stdin `length` are `u64`. Limits are unsigned; an infinite limit is `u64::MAX`
(18446744073709551615), not `-1`. A value outside its width is not the
production value.

Standard input follows `stdin_identity_for` (`crates/tracejit-guards/src/lib.rs`,
lines 490-516). A regular file is read through a second open of
`/proc/self/fd/0` and carries its length and BLAKE3 digest. The `/dev/null`
character device (matched by device number) is `empty`. Any other source is
`unfingerprintable` with the production reason
`standard input is not a regular file, so its bytes cannot be read without
consuming them (<link target> mode <st_mode in octal>)`. If the source cannot
be inspected or read, production returns an error; it does not invent an
`unfingerprintable` marker. The identity is collected once per prepared
execution, not cached: credentials, limits and stdin can change.

Serialization: `serde_json::to_vec(&runtime_identity)`
(`crates/tracejit-core/src/lib.rs`, line 1636), compact, declaration order, no
spaces, and the nested `stdin` object in its own declaration order (`kind`
first for `content` and `unfingerprintable`). The lookup key hashes those exact
bytes, length-prefixed (`hash_component`, lines 1704-1707). The harness digest
is BLAKE3 over the same bytes, rebuilt in declaration order rather than copied
from the retained mapping's insertion order.

The registered field name `runtime_identity_sha256` is kept because the
protocol, the run header and the grant use it. The algorithm is BLAKE3 and the
retained evidence names it in `runtime_identity_algorithm`.

## 4. Host environment fingerprint

The CPU, filesystem, Python version, compiler, tool versions and `PATH` of the
approved pin form the **host environment fingerprint** (SHA-256 over that
mapping). It is approval material. It is never compared with a runtime
identity, and the runtime identity is never derived from it.

## 5. Explanation wire forms

`StoredExecution` (`crates/tracejit-cache/src/lib.rs`, lines 101-130) carries
`command: Vec<OsString>` and `identity: ExecutionIdentity`. `ExecutionIdentity`
(`crates/tracejit-effects/src/lib.rs`, lines 1372-1381) carries
`argv: Vec<OsString>` and `environment: BTreeMap<OsString, OsString>`, the
latter through the `os_map` module as a sequence of key-value pairs. On Unix,
serde 1.0.229 (the pinned `Cargo.lock` version) serializes `OsString` as the
externally tagged newtype variant `{"Unix": [bytes...]}`, an array of the
numeric bytes. A JSON string is therefore not the production argv environment
representation, and the verifier decodes only the tagged form.

## 6. What the verifier requires

- Engine: a retained SHA-256 equal to the approved pin.
- Target: retained evidence whose argv[0] is the registered command, whose path
  is absolute, whose algorithm is `blake3`, whose digest the verifier
  recomputes, and whose path the verifier resolves again from the registered
  command, the explanation's recorded environment and its execution working
  directory. The explanation's `executable_hash` must equal that digest. A
  controlled-contract transition is bound the same way, and every embedded and
  original attempt must carry the same validated record.
- Runtime: the production object above, exact fields in declaration order,
  BLAKE3 digest of its serialization equal to the retained digest and to the
  approved digest. Missing evidence is a rejection, not an omission.
- Host: the run header fingerprint, which must reconstruct from the recorded
  pin and match the approved pin.

`harness/production_identity.py` implements all of this, including a
pure-Python BLAKE3. The differential evidence is
`tests/data/blake3-differential.json`: 29 sizes, one-shot and streamed with the
recorded update pattern, produced by the official BLAKE3 Python bindings 1.0.12
(the file records the generation command). `tests/test_production_identity.py`
recomputes every case, checks a literal `serde_json` fixture byte for byte, and
covers the resolver, the integer widths and the stdin reason.
