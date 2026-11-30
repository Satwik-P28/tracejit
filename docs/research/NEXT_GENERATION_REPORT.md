# Next-generation research report (Research 04)

Branch `research/immutable-generations`. Base commit `29c1a71`; `main` remains `abc3198`;
`v0.3.0-beta.1` untouched. This round's commit is recorded in the push receipt and
`benchmarks/results/generations4/environment.json`.

Claim labels: **VERIFIED FACT** (reproduced from executed commands), **EMPIRICAL FINDING**
(measured, bounded by the stated sample), **CONDITIONAL RESULT** (holds only under a contract that
is not certified), **UNTESTED HYPOTHESIS**, **UNAVAILABLE EVIDENCE**.

## 1. What was implemented

* `census.py` — refusal census with argv-level eligibility variants, class frequency, guard and
  closure accounting. **VERIFIED FACT** that it runs and produces
  `generations4/census.json`.
* `profile_verify.py` — phase-decomposed warm verification and a parallel-hashing comparison with an
  equivalence check against the contract verifier.
* `concurrency.py` — real-subprocess scenarios: concurrent publishers, CAS races, leases across GC,
  corruption, SIGKILL during publication, stale temporaries, readers during publication.
* `cas.py` repairs — directory `fsync` after object and root publication, stale-temporary
  collection, lease-aware retention, CAS publication, `.tmp` exclusion from content accounting.
* Documentation set in `docs/research/` (this file and eight companions).

No product (Rust) change: `rustc`/`cargo` are absent, so `AGENTS.md`'s validation gate cannot be
satisfied here. Every semantic proposal is therefore specification plus harness measurement.

## 2. What was tested

| suite | result |
|---|---|
| 7 contract regressions | 7/7 pass, including after the `fsync` change |
| concurrency scenarios | 8/8 checks pass |
| verification profile | serial verifier p50 **29.5 ms** over 9 reps; parallel variants agree on every verdict |
| census | 3 workloads × 3 variants, deterministic classifications |
| previous economics | **not re-run** this round; prior evidence retained unchanged |

Zero incorrect hits in every completed scenario. Safe refusals are the norm: 23–88 reasons on the
Python workloads, `Unknown` in all six variants.

## 3. Certified workload coverage: unchanged

**VERIFIED FACT.** Certified (`Guarded`) workloads: genomics only. Python workloads remain
`Unknown` before and after every variant. Coverage did **not** expand this round, and the census
explains why (§4). Any statement that Python reuse is now supported would be false.

## 4. Refusal census — the main new finding

**EMPIRICAL FINDING.** CPython bytecode-cache writes are the dominant refusal class: 76 of 88 IR
reasons and 65 of 69 CPython reasons are `EACCES` failed writes into `/usr/lib/python3.12/**/__pycache__`.
Removing them (`-B`) halves the reasons (49 / 34); redirecting them (`-X pycache_prefix`) cuts them
to 23 / 15 and eliminates the EACCES class entirely — yet **classification stays `Unknown`**.

The binding constraints are the small tail: inherited-descriptor `fcntl` (3 reasons each),
`clone` descriptor sharing (3), `close_range` (2), `fstat` on a pipe (2), pipe scheduling (1), plus
12 `other` reasons in the redirected-cache variant (the allocator-entropy contract note and
`non-file output cannot be restored: .../pycache/usr`).

This falsifies the implicit plan of "fix bytecode caching and Python becomes reusable". It also
corrects the previous round's emphasis: `fcntl` was described as the blocker, but it is 3 reasons
out of 88.

## 5. Verification hot path

**EMPIRICAL FINDING** (IR, 79 files, 341 guards, 9 reps, medians):

| phase | p50 |
|---|---|
| file content + stat | 14.5 ms |
| executable hashing | 9.5 ms |
| metadata / negative probes / directory opens | 2.0 ms |
| directory enumeration | 2.0 ms |
| symlink resolution | <0.01 ms |
| cached output digest | 0.15 ms |
| **total** | **29.5 ms** |

**NEGATIVE RESULT.** Parallel hashing is 12–30% slower at this size (2/4/8 workers → 35.7/38.3/33.1 ms).
The executable hash and file hashing dominate, and both are already sequential-friendly. The 2×
verification target is **not met**; the honest next lever is not more threads but avoiding re-hashing
unchanged large objects under a stronger trust contract (fs-verity/reflink), which is unavailable.

## 6. Storage — negative, with an external baseline

**EMPIRICAL FINDING** (logical bytes, two revisions):

| backend | IR | CPython subset |
|---|---|---|
| plain snapshots | 6.18 MB | 2.39 MB |
| per-file zstd `-19` | 1.99 MB (0.32×) | 0.58 MB (0.24×) |
| git pack (`gc --aggressive`) | 1.47 MB (0.24×) | 0.36 MB (0.15×) |
| our whole-file CAS | 15.5 MiB | 7.7 MiB |

Our CAS also **double-charges** a materialised tree snapshot (~6 MiB on IR); even after removing
that, it is 1.5× plain and ~6× git. Chunk dedup matched whole-file CAS in the prior round. The
storage hypothesis is rejected on this corpus: redundancy here is within-file similarity, which
zstd and git deltas exploit and chunking does not. See `ADAPTIVE_STORAGE_REPORT.md`.

## 7. Concurrency and durability

**VERIFIED FACT (process-level).** 8/8: concurrent publishers leave a loadable root with no missing
objects; CAS admits exactly one winner and one conflict; a leased root survives collection; a
corrupted blob is refused; SIGKILL during publication leaves the old or new root, never a torn one;
stale temporaries are collected; four readers verify during a publication.

**NOT ESTABLISHED.** Power-loss durability. No OS/disk crash, no block-level fault injection, no
filesystem crash-consistency characterisation. `fsync` is now issued on files and parent
directories, but that is a code change, not evidence of durability. The workspace is an overlay
filesystem, which was not characterised. See `CONCURRENCY_AND_DURABILITY.md`.

## 8. External baselines

One real external storage comparison (zstd, git). No Firebuild, Riker, ccache, Bazel or Nix
comparison was possible: none installed, no toolchain to build them, and they need different
workload classes. Unsupported arms are recorded, never counted as wins. See
`EXTERNAL_BASELINES.md`.

## 9. Mathematical track

**UNAVAILABLE EVIDENCE.** The corpora have revision depth 2, so a dependency×revision matrix has
rank ≤ 1; R1, R2 and R4 cannot be estimated or held out. R5/R7 are specified, not implemented. R6
is a negative control that was not run; non-cryptographic fingerprints may only order candidates
here. R8 (abandonment gate) is applied: none of these enters the contribution. See
`RIEMANN_TRANSFER_EXPERIMENTS.md`.

## 10. Gates and promotion

| gate | status |
|---|---|
| explicit correctness contract | **specified** (`REPLAY_CERTIFICATE_SPEC.md`), not implemented or checked |
| existing + new adversarial regressions | **met for the harness** (7/7, 8/8) |
| no unexplained incorrect hits | **met empirically** in executed scenarios |
| concurrency safe under declared contract | **met at process level**, durability open |
| durability claims match tests | **not met** (no crash testing) |
| reproducible performance improvement | verification target **not met**; storage **rejected** |
| external baselines | **partial** (storage only) |
| holdout support | **absent** (no holdout suite) |

**No component meets promotion gates.** Nothing was merged, released, or represented as a product
improvement.

## 11. Strongest defensible contribution

The refusal census plus its falsification result: on real Python workloads, the largest refusal
class is read-only bytecode-cache writes, but eliminating it does not restore eligibility, because
descriptor-state and pipe semantics dominate once it is gone. That is a concrete, reproducible
statement about where certification cost actually lives — more useful than another restatement that
guarding is expensive, and it directly orders the next implementation work.

## 12. Recommended next round

1. Install a Rust toolchain; implement the failed-write guard (directory mode + credential +
   target absence) and typed descriptor state in the classifier, with positive/counterexample
   tests; re-run the census to see whether Python reaches `Guarded`. This is the only path to
   certified coverage.
2. Replace the double-charged tree snapshot with compressed blobs and git-style delta selection;
   re-measure storage against S1/S13 with complete accounting.
3. Build an independent certificate checker and a TLA+ model of publication, then run crash
   injection on a real block device.
4. Only then: multi-revision corpora deep enough for R1/R2/R4, and an external Firebuild baseline.

## 13. Unresolved blockers

No Rust toolchain; no `perf`/`strace`; 2 logical CPUs; overlay filesystem without snapshot support;
no `CAP_SYS_ADMIN`, no reflink (`EOPNOTSUPP`), no fs-verity (`ENOTTY`); revision depth 2; no holdout
suite; no confidence intervals (1 series, 3–9 reps).
