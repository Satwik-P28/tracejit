# Phase 8 — safe-by-default execution, verifier profile, holdout storage

Branch `research/immutable-generations`. Baseline `58431a3` (Phase 7); this round's commit is its
child. `main` remains `abc3198` and the published tag `v0.3.0-beta.1` was not moved. Nothing was
merged or released.

Labels: **VERIFIED FACT** (reproduced from the committed tree here), **EMPIRICAL FINDING** (a
measurement with a stated population), **CONDITIONAL RESULT** (holds only under the stated corpus or
host), **UNTESTED HYPOTHESIS**, **UNAVAILABLE EVIDENCE**.

## 1. The default contract no longer assumes anything

Phase 7 labelled the hidden-channel hits as a T1 condition but still served them by default. Phase 8
makes replay opt-in:

| mode | traces | records | replays | claim rests on |
| --- | --- | --- | --- | --- |
| `native` (default) | no | no | no | nothing |
| `discover` | yes | yes | never | nothing; evidence for review |
| `conditional` | yes | yes | yes | the caller's declared assumption |
| `audited` | yes | yes | inside `--contract` | a reviewed workload contract |
| `enforced` | yes | yes | with `--enforce` | the sandbox was installed |
| `empirical` | yes | yes | yes, separate identity | nothing; never certified |

`run()` returns a direct execution for `native` before computing an identity or opening the cache.
The mode id and the digest of a project `.tracejit.json` join the reuse key, so `empirical` and
`conditional` records never authorize each other and editing the configuration cannot reach records
written under the old one. `audited` without a contract, `enforced` without `--enforce`, and
`conditional` with a strict observation model are refused before the command runs. Details:
[SAFE_DEFAULT_CONTRACT.md](SAFE_DEFAULT_CONTRACT.md).

**VERIFIED FACT.** Six acceptance tests (`crates/tracejit-cli/tests/phase8_safe_default.rs`) cover
the three fixtures, the mode separation, the configuration identity, and the fail-closed errors.

## 2. Status of the three known incorrect hits

Unchanged as fixtures, unreachable by default. Each of `rdtsc`, `auxv` and `addr` was run three
times with **no flags**: decision never `Reused`, mode `native`, bytes produced by that execution,
and no cache directory created. Under `--reuse conditional` they are still served with stale bytes —
that is the mode's stated meaning, and the report does not call it fixed. Under
`--reuse discover`/`--observation-model strict` nothing replays.

**VERIFIED FACT.** The counterexample tests were not deleted or weakened; a regression that made
the default reuse would fail the suite.

## 3. Warm-hit verification profile and two optimizations

Profiled with the engine's own instrumentation (no `perf`/`strace` on this host). For a 1 MiB
`gzip -6 -c` hit: guard validation 0.854 ms of a ~2.7 ms invocation, SQLite 0.62 ms in total,
identity prepare 0.152 ms; 41 guards, 11 stats, 5 opens, **3.3 MB hashed for a 1 MiB input** (the
dependency set includes `libc`).

Implemented: a content read buffer sized to the file (capped at 1 MiB) instead of a fixed 64 KiB,
and no `/proc/self/stat` parse unless phase timings are requested.

**Both are INCONCLUSIVE at end-to-end scale on this host**: paired ablations gave ratios of 1.007
and 0.975 (startup) and 1.044 and 0.982 (buffer) across 1 MiB and 4 MiB, i.e. effects inside the
noise of a shared 2-vCPU VM. They are kept because they do strictly less work with identical
digests, and they are *not* reported as speedups. End-to-end medians are 2.5–2.7 ms (1 MiB) and
3.4 ms (4 MiB), meeting the phase targets as a CONDITIONAL RESULT for this machine and corpus.
Details: [RUST_VERIFIER_OPTIMIZATION.md](RUST_VERIFIER_OPTIMIZATION.md).

## 4. Admission: tail latency, not the median

The fixed 1-in-16 retrace was replaced by a doubling interval (16, 32, 64 … capped at 512). Mixed
sequence of 300 invocations (4 ineligible `cat` : 1 eligible `gzip`), 3 repeats:

| arm | p50 | p95 | p99 | total |
| --- | ---: | ---: | ---: | ---: |
| `always` | 15.66 ms | 24.85 ms | 31.00 ms | 4.69 s |
| `auto` fixed 1-in-16 | 2.01 ms | 5.25 ms | 6.88 ms | 0.72 s |
| `auto` doubling | 1.93 ms | 2.90 ms | 5.09 ms | 0.64 s |

**EMPIRICAL FINDING:** −45 % p95, −26 % p99, −11 % total versus the fixed interval, at the same
median. A second run minutes later reproduced the ordering with all absolutes 1.6–2.4× higher
(doubling still better: p95 9.26 vs 10.65 ms, p99 16.27 vs 23.72 ms, total 1.22 vs 1.36 s), so the
direction is the result and the percentages are not. Run-to-run variance on this host is large and
is reported rather than averaged away. [NEGATIVE_ADMISSION_TAIL_LATENCY.md](NEGATIVE_ADMISSION_TAIL_LATENCY.md).

## 5. Storage on an independent corpus (holdout)

The Phase 7 codec, unchanged, on 20 chronological revisions of the Bitcoin BIPs repository
(398 MB logical, 605 files), a project that played no part in its design:

| arm | physical |
| --- | ---: |
| zstd CAS | 20.095 MB |
| packed + zstd fulls | 17.064 MB |
| `git gc --aggressive` | 13.634 MB |
| `git gc` | 13.659 MB |
| **packed adaptive** | **12.435 MB** |

**EMPIRICAL FINDING:** 9.0 % smaller than `git gc` and 38 % smaller than compressed CAS on a corpus
that did not shape the algorithm. Class A only (contents, not execution generations); Git's `gc`
CPU time was not measured, and the adaptive arm costs 4.59 s to insert these bytes against 1.61 s for
compressed fulls. [PACKED_STORAGE_HOLDOUT.md](PACKED_STORAGE_HOLDOUT.md).

## 6. Reproducibility

`benchmarks/reproduce.sh` validates the toolchain, builds the tree, runs each suite, and writes
`benchmarks/results/generations8/provenance.json` with commit, branch, dirty flag, binary digest and
version, contract version, host, seed, and a digest of every artifact. Every raw file in
`benchmarks/results/generations8/` is listed there. [REPRODUCIBILITY.md](REPRODUCIBILITY.md).

## 7. What was not done, and why

| task | state | reason |
| --- | --- | --- |
| descriptor re-audit (§5) | **NOT TESTED** | unchanged from Phase 6; the round spent its budget on the P0 contract |
| enforced observation mode (§3) | **BLOCKED** | `PR_SET_TSC` traps are available (Phase 7), but emulating a counter is not transparent and no DBI is installable |
| audited workload registry (§4) | **NOT TESTED** | needs per-workload counterexample campaigns; not startable within this budget |
| ENOSPC / power-loss restore (§7) | **UNAVAILABLE EVIDENCE** | no mountable small filesystem, no power control; the 7-case deterministic matrix from Phase 7 still passes |
| formal model (§8) | **NOT TESTED** | no TLA+ toolchain; would be a new modeling effort, not a fix |
| online economic model beyond backoff (§10) | **NOT TESTED** | the simple policy already dominates; no measurement justified a predictor |
| library/batch/daemon interface (§12) | **NOT TESTED** | smallest useful version is a redesign of the CLI surface, out of this round's scope |
| Class B generation storage (§15) | **NOT TESTED** | would require charging Git for certificates and metadata; not built |
| packed store integration (§16) | **NOT TESTED** | research crate still outside the engine; integration must not precede reader-lease design |
| mathematical experiment (§19) | **NOT TESTED** | no deep corpora beyond the holdout, and the simple heuristics were not beaten by anything measured |
| external execution competitor (§22) | **UNAVAILABLE EVIDENCE** | no Firebuild/ccache/sccache binaries and no sudo; source builds need dependencies that are not vendored |
| certificate checker expansion (§21) | partially | Phase 7's 13/13 suite still passes; no new mutation classes were added this round |

## 8. Hypothesis ledger

| # | hypothesis | verdict |
| --- | --- | --- |
| H1 | explicit admission eliminates silent default reuse of the known counterexamples | **SUPPORTED** |
| H2 | a narrow enforced observation mechanism improves coverage | **BLOCKED** (detection works; transparency does not) |
| H3 | a reviewed workload contract enables useful restricted reuse | **NOT TESTED** |
| H4 | improved negative admission reduces sequence cost and tail latency | **SUPPORTED** (−45 % p95) |
| H5 | two exact verification optimizations improve the warm path | **INCONCLUSIVE** (inside the noise floor) |
| H6 | a library/batch/resident interface lowers invocation overhead | **NOT TESTED** |
| H7 | adaptive packing beats compressed CAS on independent corpora | **SUPPORTED** (12.4 vs 20.1 MB) |
| H8 | adaptive packing is competitive with Git under matched budgets | **SUPPORTED for storage**, not for construction cost (unmeasured) |
| H9 | packed generations can be integrated without weakening guarantees | **NOT TESTED** |
| H10 | low-rank/multiscale models improve decisions after all costs | **NOT TESTED** |
| H11 | exact obligation factoring reduces verification work | **NOT TESTED** |
| H12 | the expanded certificate checker catches additional inconsistencies | **INCONCLUSIVE** (no new classes this round) |
| H13 | transactional modelling and fault injection establish restoration invariants | **PARTIAL** (Phase 7's 7/7 matrix unchanged; new boundaries not injected) |

## 9. Deliverables

| required | state |
| --- | --- |
| A. safe-by-default execution | done: `native` default, explicit modes, config identity, 6 acceptance tests |
| B. two measured Rust hot-path optimizations | implemented and ablated; **measured as inconclusive** on this host |
| C. negative-admission sequence and tail analysis | done: p50/p95/p99/max/total, three arms |
| D. independent historical storage evaluation | done: BIPs holdout, adaptive 9.0 % below Git |
| E. deterministic restoration fault tests | unchanged from Phase 7 (7 cases, all pass); no new boundaries |
| F. reproducible benchmark entrypoint | done: `benchmarks/reproduce.sh` + provenance manifest |

Gates on the final tree: `cargo fmt --check`, `cargo clippy --workspace --all-targets --all-features
-- -D warnings`, `cargo test --workspace` (24 suites), `cargo test -p tracejit-cli --test
linux_integration` (93/93), and the new `phase8_safe_default` suite (6/6). **VERIFIED FACT.**

## 10. Promotion eligibility

**Not eligible for `main`.** The default now does nothing, which is safe but is a product decision
that needs review; descriptor soundness and Class B storage remain untested; the enforced tier is
unreachable; and the warm-path optimizations were not shown to help. The strongest contribution of
this round is negative and structural: an ordinary invocation can no longer reach the three
known-unsound records, and the packed representation's advantage survived its first independent
corpus.
