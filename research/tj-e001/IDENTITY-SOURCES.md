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
(`resolve_executable`, lines 1709-1732) joins a name with more than one path
component to the working directory, searches `PATH` from the child environment
for a bare name, and canonicalizes the result.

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

Limits are unsigned; an infinite limit is `u64::MAX` (18446744073709551615),
not `-1`.

Serialization: `serde_json::to_vec(&runtime_identity)`
(`crates/tracejit-core/src/lib.rs`, line 1636), compact, declaration order, no
spaces. The lookup key hashes those exact bytes, length-prefixed
(`hash_component`, lines 1704-1707). The harness digest is BLAKE3 over the same
bytes.

The registered field name `runtime_identity_sha256` is kept because the
protocol, the run header and the grant use it. The algorithm is BLAKE3 and the
retained evidence names it in `runtime_identity_algorithm`.

## 4. Host environment fingerprint

The CPU, filesystem, Python version, compiler, tool versions and `PATH` of the
approved pin form the **host environment fingerprint** (SHA-256 over that
mapping). It is approval material. It is never compared with a runtime
identity, and the runtime identity is never derived from it.

## 5. What the verifier requires

- Engine: a retained SHA-256 equal to the approved pin.
- Target: retained evidence whose argv[0] is the registered command, whose path
  is absolute, whose algorithm is `blake3`, whose digest the verifier
  recomputes, and whose path the verifier resolves again from the explanation's
  environment. The explanation's `executable_hash` must equal that digest.
- Runtime: the production object above, exact fields in declaration order,
  BLAKE3 digest of its serialization equal to the retained digest and to the
  approved digest. Missing evidence is a rejection, not an omission.
- Host: the run header fingerprint, which must reconstruct from the recorded
  pin and match the approved pin.

`harness/production_identity.py` implements all of this, including a
pure-Python BLAKE3 checked against fixed reference vectors in
`tests/test_production_identity.py`.
