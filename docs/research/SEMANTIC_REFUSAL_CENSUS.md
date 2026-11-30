> **Partly superseded (Phase 5).** The two dominant classes counted here — failed `openat` EACCES on
> unwritable `__pycache__` directories and `fcntl` queries about the standard descriptors — are
> implemented and resolved. CPython still refuses, for genuine runtime nondeterminism, so this
> document's *conclusions* about eligibility stand while its reason tables do not. Current numbers:
> `docs/research/SEMANTIC_RECOVERY.md`; contracts: `FAILED_EFFECT_CONTRACT.md`,
> `DESCRIPTOR_STATE_SPEC.md`.

# Semantic refusal census (Research 04, Phase C)

Evidence: `benchmarks/results/generations4/census.json`, produced by
`benchmarks/research/generations2/census.py`. One real traced execution per workload and variant;
reasons come from the published engine's `classification_reasons`, not from a re-implementation.

## Method note (a preserved error)

The first attempt varied `PYTHONDONTWRITEBYTECODE=1` in the environment and observed *identical*
classification, reasons, guard counts and output hash. That was not evidence: the workloads run
under `python3 -I`, and `-I` implies `-E`, which makes CPython ignore `PYTHON*` variables. The
variant was a no-op. It is preserved in `NEGATIVE_RESULTS.md` and the corrected experiment varies
**argv**, which `-E` cannot neutralise.

## Frequency distribution

Python workloads, `classification_reasons` per variant. `unique` collapses CPython's
per-process temporary suffixes (`.140569524750464`), so duplicated write attempts are visible.

| workload | variant | class | reasons | unique | guards | EACCES failed write | fcntl inherited | clone fd | close_range | fstat | pipe | other |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| IR (24 docs) | baseline | `Unknown` | 88 | 86 | 341 | 76 | 3 | 3 | 2 | 2 | 1 | 1 |
| IR | `-B` | `Unknown` | 49 | 47 | 335 | 37 | 3 | 3 | 2 | 2 | 1 | 1 |
| IR | `-X pycache_prefix` | `Unknown` | 23 | 21 | 418 | 0 | 3 | 3 | 2 | 2 | 1 | 12 |
| CPython subset | baseline | `Unknown` | 69 | 69 | 507 | 65 | 3 | 0 | 0 | 0 | 0 | 1 |
| CPython subset | `-B` | `Unknown` | 34 | 34 | 500 | 30 | 3 | 0 | 0 | 0 | 0 | 1 |
| CPython subset | `-X pycache_prefix` | `Unknown` | 15 | 15 | 567 | 0 | 3 | 0 | 0 | 0 | 0 | 12 |
| Genomics | all three | **`Guarded`** | 2 | 2 | 23 / 19 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |

Every failed-write reason names a path under a root-owned `/usr/lib/python3.12/.../__pycache__`
with `errno 13` (EACCES). The processes run as uid 206223326 with `CapEff=0`; the directory is not
writable, so CPython's optimistic cache write fails.

## What this changes

1. **Bytecode-cache writes are the dominant refusal class** — 86% of IR reasons and 94% of CPython
   reasons. The earlier report's emphasis on inherited-descriptor `fcntl` was directionally wrong
   for these workloads: fcntl contributes 3 reasons in both.
2. **Removing them does not restore eligibility.** With `-B` the reasons fall to 49/34 and with a
   writable `pycache_prefix` to 23/15, yet both remain `Unknown`. The binding constraints are then
   the small tail: inherited-descriptor `fcntl` (3), `clone` descriptor sharing (3 in IR),
   `close_range` (2), `fstat` on a pipe (2), pipe scheduling (1) — and, with a redirected cache, 12
   further reasons grouped as `other` in the evidence (see raw `other_reasons`).
3. **Guard counts move in both directions**, so the variants are not free: `-B` shrinks the closure
   (341 → 335 guards: fewer `__pycache__` metadata probes), while `pycache_prefix` grows it
   (341 → 418: the newly written `.pyc` files become real inputs). A variant that shrank the closure
   could not be compared as an eligibility win; neither of these is one.
4. **`pycache_prefix` is not a semantics change to the program's result** — the index output hash is
   unchanged in every variant — but it does add new files to the dependency closure. It is reported
   as a workload configuration experiment, not as a classifier change.

## Priority

Priority is `frequency × lost reuse × feasibility of sound modelling`:

| class | frequency (IR/CPython) | lost reuse | sound model | priority |
|---|---|---|---|---|
| EACCES failed write to read-only dir | 76 / 65 | total (both `Unknown`) | guard = directory mode + uid/euid + absence of target; write must remain impossible | **1** |
| inherited-fd `fcntl` (F_GETFL/F_GETFD) | 3 / 3 | total | typed descriptor state in the certificate (see `REPLAY_CERTIFICATE_SPEC.md`) | **2** |
| `clone` descriptor sharing | 3 / 0 | total | refuse unless fd table is proven disjoint or explicitly admitted | 3 |
| `close_range` | 2 / 0 | total | local fd-table effect; safe only if subsequent EBADF results are guarded | 4 |
| `fstat` on a pipe | 2 / 0 | total | pipe identity/scheduling is not guardable; preserve refusal | 5 |
| pipe scheduling | 1 / 0 | total | preserve refusal | — |

## Why no refusal was removed in this round

Removing a refusal requires implementing semantics in the product, not in this harness, plus
positive and counterexample tests. The harness cannot certify a change to the published classifier.
What this round establishes is the ordering: implement the failed-write guard first (largest
frequency), then the descriptor-state guard. Both are specified in
`REPLAY_CERTIFICATE_SPEC.md`; neither is claimed as implemented.

**UNVERIFIED:** whether a sound failed-write guard plus descriptor-state guard would actually make
these two workloads `Guarded`. The tail above suggests it might, but `pipe`/`fstat` and the 12
`other` reasons could still block, and no experiment has been run with those semantics in place.
