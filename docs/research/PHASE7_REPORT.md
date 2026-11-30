# Phase 7 — enforceable contracts, adaptive admission, packed storage, adversarial validation

Branch `research/immutable-generations`, baseline `b866c64` (parent `9fe572e`). `main` is
`abc3198` and the published tag `v0.3.0-beta.1` was not moved, rebuilt or republished. This round's
commit is the child of `b866c64` on the research branch.

Everything below is labelled. **VERIFIED FACT** means it was reproduced here from the committed
tree; **EMPIRICAL FINDING** means a measurement with a stated population; **CONDITIONAL RESULT**
means it holds only under the stated corpus or configuration; **UNTESTED HYPOTHESIS** means it was
not attempted; **UNAVAILABLE EVIDENCE** means the environment could not produce it.

## 1. Baseline reproduced

- The Phase 6 source at `b866c64` was exported and rebuilt: the resulting binary is
  `0b79344444b3a52f920759b7ab4d7ce080531c627f60b132af89558c54555936`, byte-identical to the
  Phase 6 artifact. **VERIFIED FACT.**
- `cargo fmt --check`, `cargo clippy --workspace --all-targets --all-features -D warnings`,
  `cargo test --workspace` (313 tests) and `cargo test -p tracejit-cli --test linux_integration`
  (93/93) passed before any change and again after every change in this round. **VERIFIED FACT.**
- The Phase 6 numbers reproduced within noise on the same host. The only correction needed was the
  storage denominator: Phase 6 reported packed delta "37 % larger than Git"; against the same
  corpus measured this round, packed delta is 1.081 MB and Git 0.589 MB, i.e. packed delta was
  **84 % larger than Git, or Git 46 % smaller** — neither figure is 37 %. **VERIFIED FACT**
  (`benchmarks/results/generations7/storage-arms.json`).

Host: kernel 7.0.0-38-generic, glibc 2.39-0ubuntu8.12, rustc 1.100.1, 2 vCPU, `/tmp` overlayfs,
`CapEff=0`, `NoNewPrivs=1`, no `strace`, `perf`, `hyperfine`, Firebuild, `ccache` or `sccache`
(`benchmarks/results/generations7/environment.json`).

## 2. The contract change (deliverable A)

A stored record now has to name what it establishes. `StoredExecution` gained three **required**
fields — `contract_version`, `contract_tier`, `observation_model` — and all three are part of the
reuse identity alongside the contract id. The tiers are

| Tier | Meaning |
| --- | --- |
| `T1` conditional | reuse under a declared restricted observation model; the model is **not** verified |
| `T2` audited | reproducible inside the named controlled contract only |
| `T3` enforced | seccomp and Landlock were installed and observed for that execution |

The default is `T1`, and every run prints it:

```
tier           T1 (conditional: assumes syscall-mediated observations (not verified))
observation    syscall-mediated
```

The record's tier is checked twice on the hit path: the lookup key carries the *tier ceiling* the
invocation can establish (T3 with `--enforce`, T2 with `--contract`, else T1), and the candidate is
rejected if its own version, tier or observation model is not the one this invocation can honour.
Because the fields are required, a record written before them fails to deserialize and is skipped;
the schema migration (v2 → v3) also deletes the old rows. Drafting a stronger claim than the
implementation supports is now impossible by construction, not by review. **VERIFIED FACT**
(`crates/tracejit-cache/src/lib.rs`, `crates/tracejit-core/src/lib.rs`,
`crates/tracejit-cli/tests/phase7_contract.rs`).

`--observation-model strict` demands a property the engine cannot establish, so it **never reuses**;
the command still runs, natively and untraversed. That is the honest answer, and it is the only
usability cost of the change: a caller who wants today's behaviour gets it by leaving the default
alone (T1), and a caller who wants a stronger guarantee gets a refusal rather than a guess.
`docs/research/EXECUTION_CONTRACT_HIERARCHY.md` states the hierarchy and the trusted computing
base.

## 3. Status of the three known incorrect hits

**They are not fixed, and the report does not claim they are.** Under the default T1 contract the
`RDTSC`, `AT_RANDOM` and observed-address fixtures are still classified `Guarded` and still return
the first run's bytes:

| fixture | native outputs distinct | T1 decision | hit differs from native | strict |
| --- | --- | --- | --- | --- |
| `rdtsc` | 3/3 | Reused | yes | Skipped ×3 |
| `auxv` | 3/3 | Reused | yes | Skipped ×3 |
| `addr` | 3/3 | Reused | yes | Skipped ×3 |
| `getcpu` (control) | 1/3 | Reused | no | Skipped ×3 |

**VERIFIED FACT** (`benchmarks/results/generations7/hidden-channels.json`,
`benchmarks/research/generations7/hidden/reproduce.py`).

What changed is that the defect is now a *named contract condition* rather than an undisclosed
boundary: the record says `T1`, the report prints what `T1` assumes, and a caller who cannot accept
the assumption has a mode that refuses. The engine still cannot prove the assumption, and this
report does not describe T1 as transparent correctness.

## 4. Hardware nondeterminism: detection is feasible, transparent handling is not

`PR_SET_TSC` with `PR_TSC_SIGSEGV` works **without privileges** on this host, and the setting is
inherited across `fork`, threads, shared libraries, static binaries and — critically — `execve`.
The probe (`benchmarks/research/generations7/fixtures/tsc_probe.c`) reports:

| mode | trap installed | counter faulted | restored afterwards |
| --- | --- | --- | --- |
| main executable | yes | yes | yes |
| `fork` child and parent | yes | yes | yes |
| thread | yes | yes | yes |
| shared library (`dlopen`) | yes | yes | yes |
| static binary | yes | yes | yes |
| after `execve` | yes | yes (process dies: `-11`) | n/a |

**VERIFIED FACT** (`benchmarks/results/generations7/environment.json` → `tsc_probe`).

The `execve` row is the important one: a launcher stub could arm the trap for the target without
ptrace register surgery. But a fault is not a result. To keep the program running the tracer would
have to *emulate* `RDTSC`/`RDTSCP`, inventing a value the application can observe — a semantic
change, not a transparent interception. Detection therefore justifies a conservative refusal or an
explicit restricted mode; it does not justify claiming the channel is handled. The engine still has
no such mode. `docs/research/HARDWARE_NONDETERMINISM_PHASE7.md` records the probe and the argument.

DPI (DynamoRIO, Valgrind/VEX, QEMU, Hermit) was not attempted: none is installable here, and the
round's budget went to the release-blocking contract work. **UNTESTED.**

## 5. Negative admission (deliverable B)

`tracejit-cache::negative` is a bounded advisory store (one 72-byte-to-32 KiB file, BLAKE3-checked
records, 7-day TTL, 512 entries, cross-process `flock`, every 16th invocation re-traces). It is
consulted **before** identity hashing and SQLite, and it can only recommend native execution: the
bypass path opens no record, runs no guard and exposes no cached byte. A collision costs an
acceleration opportunity or one extra trace; it cannot produce a wrong result.

It belongs to the economic policies (`--admission auto` / `auto-v1`). `always` keeps its documented
meaning of tracing every invocation, which also preserves the per-run diagnostic reasons a user sees
on an ineligible command.

Reason classes: `UnsupportedSemantics`, `KnownNondeterminism`, `ExcessiveDiscoveryOverhead`,
`PoorExpectedReuse`, `VerificationExceedsExecution`, `InsufficientEvidence`. Only a *measured*
conclusion writes an entry: the first `auto` run measures and writes nothing, so a slow command is
still traced once its cost is known.

## 6. Before/after (deliverable C)

Workload `/usr/bin/cat` of a 46 KB file, which the classifier refuses (glibc reads entropy at
startup). Five independent cache populations, 12 observations each, interleaved, timed without
`--json` (serialising the child's bytes as an integer array measures serde, not the engine).

| arm | steady median | 95 % CI | × native |
| --- | ---: | --- | ---: |
| native | 0.490 ms | — | 1.00 |
| Phase 6 `always` | 14.314 ms | [13.792, 14.722] | 29.2 |
| Phase 6 `auto` | 3.650 ms | [3.568, 3.843] | 7.45 |
| Phase 7 `always` | 14.791 ms | [14.390, 15.333] | 30.2 |
| **Phase 7 `auto`** | **1.296 ms** | **[1.290, 1.311]** | **2.65** |

**EMPIRICAL FINDING** (`benchmarks/results/generations7/before-after.json`). Repeated discovery is
gone: `auto` is 2.8× faster than Phase 6 on the same workload and population design, and the
remaining 1.30 ms is almost exactly CLI startup (0.786 ms measured with `--version`, 200 samples)
plus the command (0.49 ms). The "no more than 2× native" target is **not met** and is unreachable
by this design: `1 + startup/native` is the floor, and startup alone is 1.6× native. Reaching 2×
needs a smaller startup or a resident process, which this round did not build.

`always` is unchanged within noise, as intended: the negative cache does not alter the policy whose
contract is "trace everything".

One startup cost was removed rather than measured away: the tracing subscriber was installed on
every invocation even with `RUST_LOG` unset; it is now installed only when the variable is set.

## 7. Packed storage and compression (deliverable D)

Class A only: every arm reconstructs identical file contents and revisions. No arm stores execution
records, metadata, directory structure or certificates, so this is a content-history comparison and
not a full execution-generation store. The 40-revision `docs/` corpus (24.49 MB logical) was
regenerated; Git's working tree is replaced exactly at each revision so it never commits a file the
other arms did not see.

| arm | physical | ratio | deltas | compressed |
| --- | ---: | ---: | ---: | ---: |
| snapshot | 24.719 MB | 1.0095 | 0 | 0 |
| zstd snapshot | 9.994 MB | 0.4082 | 0 | 0 |
| CAS | 1.982 MB | 0.0810 | 0 | 0 |
| zstd CAS | 1.245 MB | 0.0509 | 0 | 0 |
| packed | 1.556 MB | 0.0636 | 0 | 0 |
| packed + zstd full (P1) | 0.754 MB | 0.0308 | 0 | 219 |
| packed + delta (P2) | 1.081 MB | 0.0442 | 67 | 0 |
| packed + delta + zstd (P2c) | 1.024 MB | 0.0418 | 67 | 56 |
| **packed adaptive (P3)** | **0.553 MB** | **0.0226** | 64 | 208 |
| `git gc` | 0.589 MB | — | — | — |
| `git gc --aggressive` | 0.588 MB | — | — | — |

**EMPIRICAL FINDING.** In-pack compression is what closes the gap: compressed full objects alone
(0.754 MB) already beat Git on this corpus, and compression of deltas adds little (1.081 → 1.024 MB)
because the deltas are mostly already small. Adaptive selection is 6.1 % smaller than Git here while
also being the smallest TraceJIT arm. Phase 6's 1.08 MB prototype is improved by 49 %.

**CONDITIONAL RESULT:** one corpus, one repository, one codec level (zstd 9), Class A, and Git is
charged its object database plus refs/index but not the working tree. The advantage is not claimed
to generalise, and `git gc --aggressive` shows that offline Git computation near this corpus size
buys nothing (0.589 → 0.588 MB), which is itself a caution against reading the £ratio as an
algorithmic contest.

The decoder refuses decompression bombs by bounded read, validates the reconstructed digest, and
detects cycles and missing bases; the encoder keeps the Phase 6 8-byte/16-byte bounds regression.
**VERIFIED FACT** (`crates/tracejit-pack/src/lib.rs`, 17 tests).

## 8. Checkpoint placement (mathematical experiment)

Exact dynamic program over `best(i, d)` (object `i` at chain depth `d`), O(n·K), validated against
exhaustive enumeration on 40 seeds × lengths 0–10 × depths 1–4. A Lagrangian read penalty yields
Pareto points; each is exact for its own objective and no claim is made beyond that.

At K = 4/8/16 the DP beats periodic checkpointing by 0.92 %/0.59 %/1.07 % of stored bytes
(2 691 181 vs 2 716 031, 1 666 017 vs 1 675 818, 1 053 990 vs 1 065 400). The more useful result is
the read dimension: at K = 16, λ = 10 keeps the minimum-storage plan (1 053 990 B) while cutting
reconstruction steps from 30 430 to 27 652, a 9.1 % reduction at no storage cost. **EMPIRICAL FINDING**
(`benchmarks/results/generations7/checkpoints.json`). H9 is supported, but the size of the effect is
small and the report says so.

## 9. Restore fault injection (found a real defect)

Seven end-to-end cases through the public hooks and a native oracle. All pass **after** a repair:

| case | result |
| --- | --- |
| control hit | Reused, bytes equal the oracle |
| destination directory read-only | deoptimises, command runs, bytes equal the oracle |
| output replaced by an external hard link | refuses the restore, retraces, bytes correct |
| every CAS object truncated | digest failure, retrace, bytes correct |
| injected failure on output 1 | rollback, retrace, bytes correct |
| injected failure on output 2 | rollback of output 1, retrace, bytes correct |
| `SIGKILL` at `after-all-backups` | next run refuses the hit, retraces, later run reuses |

**VERIFIED FACT** (`benchmarks/results/generations7/restore-faults.json`).

The defect: replacing an **existing** output in a destination directory that had become read-only
aborted the whole command with `CacheError::Io` (exit 1, no output at all) instead of deoptimising
and letting the command run. The apply precondition passed because replacing a file does not need
write permission on the directory; the failure only appeared when staging created its temporary
entry. Staging now proves create permission for every output, and maps a staging failure to
`OutputPrecondition` so the caller retraces. Regression test:
`replacing_an_existing_output_in_a_read_only_directory_is_a_precondition`.

Not covered: real ENOSPC (no small filesystem available) and power-loss durability (no way to cut
power). Both are **UNTESTED**.

## 10. Certificate checker (deliverable F)

Certificates now carry the contract version, tier, observation model and an explicit assumptions
list, and the verifier refuses a version mismatch, a tier that disagrees with the classification or
contract id, a non-syscall-mediated observation model, and an empty assumptions list. A certificate
that cannot be decoded is reported as a rejection with a reason, not as a CLI failure.

13 mutation classes were generated from a real certificate; **all 13 are rejected**. Two were not
rejected by the first version of the checker, and both were real gaps: swapping the stdout content
identity for the stderr identity passed because the digest was merely *present* somewhere, and
deleting an output CAS reference passed because only stdout/stderr presence was checked. Both are
now checked by role and by output path. **VERIFIED FACT**
(`benchmarks/results/generations7/certificate-mutations.json`).

The limitation stands: a certificate is the tracer's testimony. The checker proves internal
consistency and contract binding; it cannot prove the tracer observed every dependency.

## 11. Hypothesis ledger

| # | Hypotheses | Verdict |
| --- | --- | --- |
| H1 | an explicit contract hierarchy prevents stronger claims than the implementation supports | **SUPPORTED** (required fields, identity binding, strict refusal, tests) |
| H2 | kernel-assisted TSC detection is feasible on this platform | **SUPPORTED** (unprivileged, survives exec) |
| H3 | instruction-level instrumentation identifies more channels at acceptable cost | **NOT TESTED** (no DBI installable) |
| H4 | negative admission reduces repeated ineligible-command overhead | **SUPPORTED** (3.65 → 1.30 ms) |
| H5 | adaptive admission improves sequence economics | **SUPPORTED for `auto`**; no new predictive model was added |
| H6 | an exact warm-hit optimisation materially reduces verification/startup | **PARTIAL** (startup subscriber removed; no verification micro-optimisation; no 2×) |
| H7 | in-pack compression closes a meaningful part of the Git gap | **SUPPORTED** (delta arm 1.081 → 0.754 MB with compressed fulls; the residual gap needs adaptive selection) |
| H8 | adaptive full/delta selection improves the frontier | **SUPPORTED** (0.553 MB, smallest arm) |
| H9 | bounded checkpoint optimisation beats fixed checkpointing | **SUPPORTED**, small effect (0.6–1.1 %) |
| H10 | low-rank or multiscale models improve engineering decisions | **NOT TESTED** |
| H11 | deterministic fault injection establishes restoration invariants or exposes counterexamples | **SUPPORTED**: 7/7 after one exposed defect |
| H12 | an independent checker detects meaningful malformed records | **SUPPORTED**: 13/13 after two exposed gaps |

## 12. Deliverables and gates

| required | state |
| --- | --- |
| A. concrete contract change | done: tier/version/observation model required and bound into identity |
| B. working negative admission | done: bounded advisory store, bypass measured |
| C. before/after comparison | done: five populations, paired medians, CIs |
| D. compressed full and compressed delta arms | done: P0–P3 measured separately |
| E. reproducible correctness tests | done: 5 new integration tests, 8 new pack/DP tests, 1 cache regression |

Gates: fmt, clippy `-D warnings`, workspace tests (24 suites), 93/93 Linux integration, and the new
`phase7_contract` suite all pass on the final tree. **VERIFIED FACT.** No `main` merge, no release,
no push to `main`.

## 13. What is still not done

Deterministic execution mode, DBI-based instrumentation, descriptor-table re-audit (unchanged from
Phase 6), deep corpora and chronological holdouts, Class B storage equivalence, external competitor
baselines, a formal model and crash/power-loss injection. The three hidden-channel hits remain
served under T1 by design. These are **UNTESTED HYPOTHESES**, not results.

The strongest defensible contribution of this round is not a speedup: it is that the engine can no
longer emit a record that does not say what it establishes, that the three known unsound hits are
reachable only through a labelled conditional contract with a refusal mode, and that the same
discipline — state the assumption, measure the failure, refuse rather than guess — carried through
the admission, storage, restore and certificate work.
