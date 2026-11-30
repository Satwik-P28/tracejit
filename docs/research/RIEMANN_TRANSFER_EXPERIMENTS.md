# Riemann-inspired transfer experiments (Research 04, §8)

## Status: not executed. This document records why, not a result.

The brief asks for eight experiments (R1–R8) transferring mathematical structures into verification
and storage engineering. Executing them requires revision histories with enough depth to estimate
structure and to hold out. The available evidence base has depth **two**:

* IR: 24 Wikipedia documents, one old and one new revision each (`/tmp/wl/ir/revisions/{A,B}`).
* CPython: releases 3.12.7 and 3.12.8 over a predeclared four-package subset.
* Genomics: two assemblies, one file each.

Consequences, per experiment:

| # | experiment | status | reason |
|---|---|---|---|
| R1 | low-rank mutation model | `UNAVAILABLE EVIDENCE` | dependency×revision matrix has rank ≤ 1; no held-out revisions; SVD would fit noise |
| R2 | spectral dependency partitioning | `UNAVAILABLE EVIDENCE` | co-change graph needs ≥ several revisions per dependency; two points give one difference |
| R3 | multiscale historical decomposition | `PARTIAL` | dyadic checkpoints and change-point detection need ≥ 4–8 checkpoints; not available |
| R4 | PSD cost models | `UNAVAILABLE EVIDENCE` | covariance estimated from ≤ 2 observations is degenerate |
| R5 | iterated verification transformations | `UNTESTED HYPOTHESIS` | dedup/factoring of obligations is implementable; no equivalence checker written |
| R6 | arithmetic fingerprints | `NEGATIVE CONTROL, not run` | cryptographic identity (SHA-256 here) is mandatory for hits; non-cryptographic fingerprints could only order candidates |
| R7 | formal certificate decomposition | `SPECIFIED, NOT WRITTEN` | schema in `REPLAY_CERTIFICATE_SPEC.md`; no independent checker, no Lean/TLA+ model |
| R8 | abandonment gate | `APPLIED` | all above are dropped from the contribution until they beat simple baselines on real histories |

## Why this is the right outcome, not a shortcut

The falsifiable hypotheses behind R1/R2/R4 are of the form "dependency changes have stable
low-dimensional structure that predicts invalidation". With two revisions per document, any
low-rank fit has one degree of freedom and cannot be distinguished from a constant. Running it
anyway and reporting an impressive-looking `R²` would be manufacturing a result.

## What would make them executable

1. A revision corpus with ≥ 8–10 revisions per document (Wikipedia history is available but was
   rate-limited to 24 documents in the previous round; 100 documents × 10 revisions is feasible
   with paced API access).
2. A dependency extraction per revision (the engine's closure at each revision), which is the
   expensive part: each capture is a traced execution (~1.5–2 s here).
3. A declared holdout split before any model is fit.

Estimated cost: 100 documents × 10 revisions × 2 s ≈ 33 minutes of tracing plus fetch time, per
workload family. That is feasible in a dedicated round and was not feasible alongside the census,
concurrency and durability work in this one.

## One thing that is already clear without the experiments

Any model in R1/R2/R4 can only **order** checks or choose representations. It can never authorize a
hit: the certificate contract requires every obligation to be established (§5 of
`REPLAY_CERTIFICATE_SPEC.md`). That constraint is not a mathematical question, and it bounds the
upside of this entire track to scheduling and storage placement.
