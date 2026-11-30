# Rust warm-hit profile

First measurement of the real Rust hit path. The Phase 4 figure (29.5 ms) came from a Python
research harness and does not describe this engine; nothing here inherits it.

## Method

`time.perf_counter_ns` around `subprocess.run`, randomized interleaving of native and warm runs in
the same process, 30 observations per arm, bootstrap CI on the ratio of medians (2 000 resamples).
Two vCPU share with other work, so absolute values are indicative and the *ratio* is the claim.
`strace` and `perf` are unavailable on this host: this is a black-box wall-clock profile, not a
per-syscall attribution.

## Results — EMPIRICAL FINDING

Confirmed `Reused` for both reuse arms before timing:

| workload | native median | warm median | ratio (CI 95 %) |
| --- | --- | --- | --- |
| denied-create (tiny C program) | 1.00 ms | 5.51 ms | **5.53×** (4.49–7.23) |
| `gzip -6` on 64 KiB | 1.03 ms | 3.24 ms | **3.14×** (2.57–3.55) |
| `cat` 64 KiB (**Ineligible**) | 0.89 ms | 21.74 ms | 24.5× (20.2–28.9) |

`tracejit --version` median: **1.60 ms** over 200 observations. That is the floor for any hit: the
engine pays it before looking at a record.

## Where a hit goes, by measurement

* **1.6 ms process startup** — unavoidable in the current CLI shape (this is why the brief's
  "sub-millisecond hits" objective is not reachable without a resident process or a library
  interface; neither exists).
* **~1.6–3.9 ms of engine work** for a tiny workload: record lookup, guard decoding, metadata
  validation, output verification/restoration.
* For `gzip` the work grows with the input/output size: hashing a 64 KiB input and restoring a
  ~64 KiB output costs the difference between 3.24 ms (64 KiB) and 10.5 ms (4 MiB), i.e. roughly
  **1.7 µs per KiB** through BLAKE3 plus I/O.

The denied-create arm is slower than `gzip` despite doing almost nothing. It re-runs the failing
`open` in the child (the guard proves the denial, then the child executes normally), so it pays
both the replay bookkeeping *and* the child.

## Break-even — EMPIRICAL FINDING

`gzip -6` on three input sizes, 12 interleaved observations each:

| input | native | warm | ratio |
| --- | --- | --- | --- |
| 256 KiB | 7.94 ms | 4.43 ms | 0.56 (1.8× faster) |
| 1 MiB | 39.14 ms | 5.71 ms | 0.15 (6.9× faster) |
| 4 MiB | 125.78 ms | 10.48 ms | 0.08 (12× faster) |

Break-even sits near a native runtime of ~4 ms. Below it, reuse loses. This is consistent with the
engine's own `--admission` design intent, and inconsistent with what the default path does for an
ineligible command (below).

## The ineligible penalty — EMPIRICAL FINDING

`cat` on 64 KiB is classified `Ineligible` (its effects are not certifiable). Every invocation pays
discovery:

| arm | median (12 obs) | vs native |
| --- | --- | --- |
| native | 0.49 ms | 1.0× |
| `tracejit run -- cat` (default) | 14.81 ms | **30.3×** |
| `tracejit run --admission auto -- cat` | 7.61 ms | **15.6×** |

`--admission auto` measures the command before tracing, yet still pays about half the penalty and
nowhere near native. So the mitigation does not currently protect the case it exists for. This is
the single largest economic finding of the round and it is a *defaults* problem, not a workload
problem.

## What was not measured

Per-obligation costs (guard kinds, hashing, restoration stages) — the engine has a `profile` module
that counts guard kinds, but no timing instrumentation was added, and without `perf` the split
between syscalls and CPU cannot be attributed. Bytes read per hit, allocation counts and memory
were not measured either. The 2× improvement target of the brief is therefore **not evaluated**:
nothing in this round attempted to optimize the hit path.

## Reproduce

```bash
python3 benchmarks/research/generations6/profile/warm_hit.py --obs 30
```

Raw: `benchmarks/results/generations6/warm-hit-latency.json` and `admission.json`.
