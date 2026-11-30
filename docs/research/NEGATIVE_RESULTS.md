# Negative results (Research 04)

Preserved deliberately. Each entry states what was tried, what was observed, and why the negative
matters.

## N1. The environment-variable eligibility variant was a no-op

Attempt: set `PYTHONDONTWRITEBYTECODE=1` to remove CPython bytecode-cache writes and measure the
change in refusal reasons.

Observation: byte-identical classification, reason count, guard count and output hash across
variants.

Cause: the workloads run under `python3 -I`, and `-I` implies `-E`, so CPython ignores `PYTHON*`
variables. `genlib.env_for` was not the only problem; the flag alone neutralises the approach.

Why it matters: it looked exactly like a null result about bytecode caching. It was a null result
about the experiment. The corrected experiment varies argv (`-B`, `-X pycache_prefix=...`) and is in
`SEMANTIC_REFUSAL_CENSUS.md`.

## N2. Parallel hashing is slower at this closure size

Attempt: hash files and executables with 2, 4 and 8 threads to overlap read latency.

Observation (IR, 9 reps, medians): serial 29.53 ms; 2 workers 35.68 ms; 4 workers 38.35 ms; 8
workers 33.12 ms. Speedup 0.77–0.89×, i.e. a 12–30% regression. Verdicts agreed with the serial
verifier on every trial.

Cause: the closure is 79 files / ~3 MB plus a 3 MB executable; thread creation and GIL contention
cost more than the overlapped I/O saves. The executable hash alone is 9.5 ms of the 29.5 ms.

Why it matters: parallel verification is not a free win; it needs a much larger closure (or a
different language runtime) before it pays.

## N3. Removing bytecode-cache refusals does not restore eligibility

Attempt: `-B` and `-X pycache_prefix=<writable>`.

Observation: reasons fall 88 → 49 → 23 (IR) and 69 → 34 → 15 (CPython), EACCES failed-write
reasons fall 76 → 37 → 0 and 65 → 30 → 0, but classification stays `Unknown` in all six cases.
`pycache_prefix` adds 12 `other` reasons, including `non-file output cannot be restored:
.../pycache/usr` — the redirected cache creates a directory output the engine cannot restore.

Why it matters: the largest refusal class was not the binding constraint. The small tail
(inherited-fd `fcntl`, `clone` fd sharing, `close_range`, `fstat` on a pipe, pipe scheduling) is.
Any plan that only fixes bytecode caching will not expand certified coverage.

## N4. Whole-file CAS is worse than plain compression, not better

See `ADAPTIVE_STORAGE_REPORT.md`: 0.24–0.32× with per-file zstd, 0.15–0.24× with git, versus 1.54×
for our CAS after removing a double-charged tree snapshot. Chunk dedup matched whole-file CAS in the
previous round. The storage hypothesis is rejected on this corpus.

## N5. The mathematically inspired tracks are not executable on this evidence base

The IR corpus has two revisions per document; CPython has two releases. A dependency-by-revision
matrix therefore has rank ≤ 1, so low-rank mutation modelling (R1), spectral partitioning (R2) and
covariance cost models (R4) cannot be estimated, let alone held out. They are recorded as
`UNAVAILABLE EVIDENCE`, not as positive or negative findings. See
`RIEMANN_TRANSFER_EXPERIMENTS.md`.

## N6. The product cannot be changed in this environment

`rustc`/`cargo` are absent, so the Rust classifier cannot be modified, built or tested here under
`AGENTS.md`'s validation gate. Every Phase C semantic proposal is therefore harness-level
specification plus measurement, not a product change. Installing a toolchain was not attempted
within budget; that is a limitation, not a result.

## N7. The collector's stale-temporary accounting was wrong (fixed)

The first concurrency run reported `stale_temp_collected: false`. The collector had deleted the
planted temporary as an unreachable content object and counted it there. The safety property held;
the accounting did not. Both the counter and the fixture were repaired; the scenario now passes.
