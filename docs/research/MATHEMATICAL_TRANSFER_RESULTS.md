# Mathematical transfer: the M1 experiment, executed

The repeatedly deferred mathematical experiment, executed on genuine chronological histories. The
question was not "is there low-rank structure" in the abstract, but "does a model built from it
predict the next revision's changed files better than a one-line heuristic, after construction cost".

The answer on these corpora is **no**. The structure exists; the heuristic wins anyway.

## Data and method

`benchmarks/research/generations9/math/lowrank.py` builds `X` (files × transitions) where
`X[i][t] = 1` iff file `i`'s blob differs between revision `t` and `t+1`, over 30 consecutive
first-parent revisions of a path. Files that appear or disappear count as mutations.

Spectrum: singular values of `X` via power iteration with deflation on a small Gram matrix (no
dependencies available), reported as numerical rank, stable rank `‖X‖_F² / ‖X‖₂²`, and effective
rank `exp(H(σ²))`.

Prediction: for each step `t ≥ 3`, score every file and take the top `k` (the number actually
changed) and compute precision@k. **Every score at step `t` uses columns `< t` only**; the low-rank
model recomputes its SVD from the prefix, never from the full matrix.

## Spectra

| corpus | files | transitions | numerical rank | stable rank | effective rank |
| --- | ---: | ---: | ---: | ---: | ---: |
| flask `src/` | 26 | 29 | 10 at cutoff | 2.54 | 6.50 |
| sqlite `src/` | 154 | 29 | 10 at cutoff | 3.00 | 7.51 |
| django `docs/` | 734 | 29 | 10 at cutoff | 1.27 | 2.54 |

Mutation patterns are genuinely low-dimensional: a handful of components carry the energy, and
effective rank is 2.5–7.5 out of 29 transitions.

## Prediction (precision@k, forward only)

| arm | flask | sqlite | django |
| --- | ---: | ---: | ---: |
| frequency (changes so far) | 0.308 | **0.212** | 0.189 |
| recency (last 3 transitions) | 0.282 | 0.192 | **0.199** |
| directory grouping | 0.026 | 0.019 | 0.010 |
| low-rank r=1 | 0.295 | **0.212** | 0.100 |
| low-rank r=2 | 0.244 | 0.135 | 0.100 |
| low-rank r=4 | 0.250 | 0.115 | 0.087 |
| low-rank r=8 | **0.324** | 0.115 | 0.144 |

## Findings

- **EMPIRICAL FINDING:** the low-rank model never meaningfully beats the best heuristic. It ties
  frequency on sqlite (0.212), loses to it on django (0.144 vs 0.189), and its only "win" (flask,
  0.324 vs 0.308) is +0.016 on a 26-file corpus over 27 steps: one extra correct file in three
  steps, well inside sampling noise at this size.
- **EMPIRICAL FINDING:** directory grouping is a terrible predictor for these trees (0.010–0.026),
  which is worth stating because it is often assumed to be a good free heuristic.
- **NEGATIVE RESULT, preserved:** a spectral model is not worth its construction and maintenance cost
  for delta-base selection here. The task does not need a model; it needs "what changed recently".
- **CONDITIONAL RESULT:** 30 revisions is short. The stable rank for django (1.27) says the mutation
  process is almost rank-1, i.e. one dominant editing pattern plus noise; a longer history might
  expose structure a rank-1 model cannot express. This experiment does not establish the negative
  for long histories, only for 29 transitions.

## What this changes

Nothing in the storage or verification path. Prediction may reorder candidates; it may not authorize
replay, and here it was not wired into either, because it did not beat the heuristic that is already
implemented.

Evidence: `benchmarks/results/generations9/math-{sqlite,flask,django}.json`.

## Verdict for H10

**FALSIFIED** (for this prediction task, on these corpora, at this length): low-rank or spectral
prediction does not improve storage or verification economics after overhead.
