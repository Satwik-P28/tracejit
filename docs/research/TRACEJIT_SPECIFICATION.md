# TraceJIT — consolidated specification (Phase 10)

This describes what the code does **now**. Mechanisms that are experimental or unimplemented are
marked and are not part of the supported architecture.

## 1. Purpose

Reuse the observable result of an unmodified Linux process when every dependency the engine
recorded still matches, and fail closed otherwise. The product's value is the contract and the
verification, not the lookup: a lookup that costs 1 ms cannot make a 0.6 ms command faster.

## 2. Supported platforms

Linux x86_64 only. Rust 1.85 minimum (declared; not re-verified this phase). SQLite via `rusqlite`
bundled. No network service, no daemon.

## 3. Execution modes (implemented)

| mode | behaviour |
|---|---|
| `native` (default) | run the command; no trace, no lookup, no cache directory |
| `discover` | trace and record; never replay |
| `conditional` | replay under the caller's unverified syscall-mediated assumption |
| `audited` | replay only with a named contract (`--contract`) |
| `enforced` | replay only with the sandbox installed (`--enforce`); unreachable on hosts without Landlock/seccomp |
| `empirical` | research-only replay with a distinct identity |

Policy precedence: explicit flag → project `.tracejit.json` → built-in default. The published
corrective line additionally accepts `TRACEJIT_ADMISSION`; a flag always beats it, and an unknown
value fails closed.

## 4. Contract hierarchy

`Conditional < Audited < Enforced`, plus the observation model (`SyscallMediated` only; `Strict`
never replays because the engine cannot establish it). A record's tier and observation model are
part of its identity and are checked again independently of the lookup key.

## 5. Verification obligations (implemented)

Executable content, file content, file metadata, directory opens, output pre-state, directory entry
streams, filesystem statistics, inherited stream ranges and offsets, symlink targets, access checks,
failed opens, descriptor flags, controlled entropy and runtime identity. Every guard must pass before
any cached byte is exposed. Outputs are staged and every object verified before the first destination
is mutated.

## 6. Cache identity

argv, working directory, executable hash, runtime identity, all inherited environment entries,
contract id and version, tier ceiling, observation model, and the policy-configuration digest.

## 7. Replay and restoration (implemented)

Streams are loaded and verified before restoration; one guard pass runs immediately before mutation;
restoration is staged, intent-recorded, hard-link backed up and rolled back on failure. This is **not**
multi-file atomic across a hard kill, and **not** power-loss durable; an interrupted restore forces
the next invocation to refuse a hit.

## 8. Negative admission (implemented)

A small negative cache may only recommend native execution. It cannot authorize replay.

## 9. Frozen contracts (implemented, caller-declared)

`tracejit contract freeze|verify` and `run --frozen <file>`. The file records argv, executable and
declared input identities (SHA-256, size, mode), declared outputs, assumptions and unsupported
conditions, plus a digest of its own body. `run --frozen` refuses when any declared identity differs.
It establishes **encoding integrity and caller declaration only**. It does not establish dependency
completeness, runtime equivalence, or determinism. Per-invocation cost is re-hashing every declared
input (measured: 4.4–8.5 ms versus 3.9–5.4 ms without a contract).

## 10. Persistent session (implemented, experimental API)

`tracejit_core::Session` + `tracejit batch`. One open cache, sequential requests, per-request
policy/cwd/env/argv, bounded versioned manifest, no code and no environment overrides. Native-only
batches do not create a cache. Cannot widen a record's authority.

## 11. Historical generations (experimental)

`tracejit generation save|verify|restore|list|stats`, backed by the adaptive packed store. Exact for
the recorded metadata contract; see `COMPLETE_GENERATION_RECOVERY.md`. Not wired into execution.

## 12. Storage formats (implemented)

SQLite metadata + filesystem CAS for execution records; append-only pack with a text index for
generations. Cache schema version 3; generation manifest version 1; batch manifest version 1; frozen
contract version 1. Unknown versions are refused.

## 13. Certificate semantics (implemented, structural)

A certificate is internally consistent evidence. It does not prove that dependencies were completely
discovered, and `verify-certificate --strict` still only checks internal structure and object
presence.

## 14. Trusted computing base

The kernel, the tracer (ptrace), the Rust/serde/rusqlite/zstd dependencies, and the cache directory's
access control. The engine does not defend against an adversary who can write the cache or the
inputs between verification and use.

## 15. Unsupported (do not rely on)

- Detecting hidden nondeterminism in general (TSC, `AT_RANDOM`, address observations are handled by
  refusing in the safe default, not by detecting them at replay time).
- Sound reuse of inherited descriptors beyond stdin.
- `CLONE_FILES`, concurrent descriptor aliases, capture-pipe replacement.
- Multi-file atomic restore; power-loss durability.
- Enforced execution without Landlock/seccomp.
- Immutable runtime generations (no fs-verity on this host).
- Author/committer/message metadata in generations.
- Any hosted-CI or non-x86_64 platform claim.

## 16. Concurrency and durability boundaries

One process per cache is not required; SQLite WAL plus a 10 s busy timeout serializes writers, and
restore takes an exclusive per-cache flock. A session executes requests sequentially. Durability is
process-level, not power-loss-level.
