# Published-release correctness audit

Scope: does a user of the published `v0.3.0-beta.1` (tag `9f07f7b`) get an incorrect replay from an
ordinary invocation? **Yes.** This document states exactly which binaries, which fixtures, what the
defect is, and what the corrective change is. Nothing here was published: the corrective branch
exists locally and is pushed as a branch for review only.

## Binaries and digests

| build | commit | binary SHA-256 |
| --- | --- | --- |
| published `v0.3.0-beta.1` | `9f07f7b` | `5af3330cc48f78c3651564ff540a2128639d3ffc0c5f4e2911b4fb6fe67f4064` |
| Phase 8 research head | `ad52284` | `aad8716ea1adac9fb8663867f7010f442ff00c58f5c8c1f04a31bc6e16516fad` |

Both were built with `cargo build --release -p tracejit-cli` on this host (Ubuntu 24.04, glibc
2.39). The Phase 8 digest equals the digest of a fresh build of the same commit: the research
branch is reproducible here.

## The defect, reproduced on the published binary

`benchmarks/research/generations7/hidden/reproduce.py`, with `TRACEJIT_BINARY` pointed at the
published binary and no flags beyond `--json`:

| channel | native outputs | second run | incorrect |
| --- | --- | --- | --- |
| `rdtsc` | 3 distinct | `Reused` | **yes** |
| `auxv` (`AT_RANDOM`) | 3 distinct | `Reused` | **yes** |
| `addr` (observed code address) | 3 distinct | `Reused` | **yes** |
| `getcpu` | 1 | `Reused` | no (output happens to be stable) |

Raw evidence: `benchmarks/results/generations9/published-audit/hidden-channels.json`.

The same script against the Phase 8 binary with no flags: first and second runs are both `Skipped`
(the safe default), so no record is ever served. With an explicit opt-in the known-unsound records
are served again — that is the documented condition, not a fix.

## Why it happens

The published CLI defaults `--admission` to `always` (`crates/tracejit-cli/src/main.rs`, the
`AdmissionArg` default). Three nondeterministic inputs — the timestamp counter, the auxv random
bytes, and an address observed through a computation that never passes it to an intercepted syscall
— are invisible to the syscall tracer, so the classifier returns `GUARDED` and the default T1
contract serves the recorded stdout. The dependency set, the guards and the certificate are all
internally consistent; they simply do not cover a channel the tracer cannot see. This is a contract
gap, not a bug in the guard checker.

## Affected versions

`v0.3.0-beta.1` and every earlier tag with the same admission default. The Phase 8 research branch
is not affected by default but is affected when the caller explicitly selects conditional reuse.

## Corrective patch (branch `fix/public-hidden-channels`, not merged)

Minimal, reviewable, and separated from all research work:

1. `--admission` defaults to `never`: an ordinary invocation runs the command and records nothing,
   so no record can be served. Reuse is an explicit opt-in (`--admission auto|always`).
2. `TRACEJIT_ADMISSION` supplies the same value when the flag is absent, so harnesses state the
   policy they exercise instead of inheriting a default (`clap`'s `env` feature added).
3. Regression test `crates/tracejit-cli/tests/phase9_default_admission.rs`: default policy is
   `Skipped` twice, and `--admission always` still reaches `Reused` (the fix must not disable reuse).
4. Existing tests and the Phase K4 restore harness opt in explicitly, because they exercise the
   reuse path.

Cache-schema implications: none. The change is a policy default; records written by the published
release are still readable, and the key does not change. A user who wants the old behaviour can set
it explicitly, and the limitations note should say so.

## Verdicts

- **VERIFIED FACT:** the published tag serves incorrect output for `rdtsc`, `auxv` and `addr` under
  an ordinary invocation.
- **VERIFIED FACT:** the corrective default removes that path, and reuse remains reachable.
- **CONDITIONAL RESULT:** the underlying observation gap is unchanged; hidden channels are still
  unobservable, so any opted-in conditional reuse inherits it. Only an enforced tier or a
  determinising sandbox can close it, and neither was available here.

## User-facing note (proposed)

> v0.3.0-beta.1 could serve a recorded output for a command whose result depends on inputs the
> tracer cannot observe (the CPU timestamp counter, `AT_RANDOM`, or an address). If you ran
> `tracejit run` without `--admission`, results could be wrong. The corrective release makes reuse
> opt-in: without `--admission auto` or `--admission always`, TraceJIT executes the command and
> reuses nothing. Caches need not be deleted. Only enable reuse for commands you have reviewed as
> deterministic.
