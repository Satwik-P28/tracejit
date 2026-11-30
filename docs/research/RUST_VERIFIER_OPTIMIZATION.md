# Warm-hit verification: profile, two optimizations, and what they actually bought

## Profile

`perf` and `strace` do not exist on this host, so the engine instruments itself:
`TRACEJIT_PHASE_TIMING=1` writes per-phase nanoseconds, `TRACEJIT_GUARD_PROFILE=1` counts
obligations and syscalls. `benchmarks/research/generations8/hotpath/profile.py` runs a population of
warm hits and aggregates medians.

`gzip -6 -c` over a 1 MiB input, hit population, one validation pass:

| phase | median |
| --- | ---: |
| guard validation | 0.854 ms |
| SQLite query + decode | 0.363 ms |
| SQLite open + schema | 0.255 ms |
| identity prepare (executable hash, runtime identity) | 0.152 ms |
| stdio replay | 0.022 ms |
| CLI parse | 0.090 ms |

| obligation | count |
| --- | ---: |
| guards interpreted | 41 (20 env values, 9 file metadata, 5 unique paths) |
| stat / open / content / read | 11 / 5 / 5 / 59 |
| bytes hashed | 3 375 796 for a 1 MiB input |

The interesting number is the last one: a hit hashes **3.2× the input size**, because the shared
libraries it depends on (`libc` alone is ~2 MiB) are verified by content every time. That is not
waste to be removed — it is the exact obligation, and skipping it would make the hit a metadata
guess. It does say where the verification budget goes.

## Two optimizations

**V7 — content read buffer sized to the file.** `hash_reader` used a fixed 64 KiB stack buffer, so
`libc` cost 32 `read` calls and 32 copies per hit. `hash_file` now `fstat`s the open descriptor it
already holds and sizes the buffer to the file, capped at 1 MiB, keeping the stack buffer for small
files. The digest is identical by construction; only syscalls and copies change.

**Startup — no `/proc/self/stat` parse unless timings are on.** `process_startup_ns()` reads and
parses `/proc/self/stat` on every invocation to report a startup estimate that is only used when
phase timings are written. It now runs only when `TRACEJIT_PHASE_TIMING` is set.

## Ablation

Paired A/B on the same machine, alternating arms within one loop, 25 observations per workload,
separate cache populations, identical stdout asserted on every pair
(`benchmarks/research/generations8/ab-*.json`):

| ablation | 1 MiB paired median ratio (old/new) | 4 MiB ratio |
| --- | ---: | ---: |
| startup only | 1.007 | 0.975 |
| buffer only | 1.044 | 0.982 |

**Verdict: both changes are below this host's noise floor.** The ratios straddle 1.0 and disagree in
sign between the two workloads, which is what a shared 2-vCPU VM produces for effects of a few tens
of microseconds. The buffer change has a plausible mechanism (fewer syscalls on 2 MiB libraries) and
a 4.4 % median improvement on 1 MiB, but it is not reproducible at 4 MiB, so it is reported as
**INCONCLUSIVE**, not as a speedup.

Both changes are kept because they are strictly less work with identical results, and because the
instrumented profile still attributes 0.85 ms to guard validation. They are not claimed as
deliverable wins.

## What the absolute numbers are

End-to-end warm hit, uninstrumented, piped output, medians over 25–41 observations on a shared VM:

| workload | Phase 6 | Phase 7 | Phase 8 |
| --- | ---: | ---: | ---: |
| gzip 1 MiB | 5.71 ms | not measured | **2.5–2.7 ms** |
| gzip 4 MiB | 10.5 ms | not measured | **3.4 ms** |

The Phase 6 figures came from a different population and a different invocation path, and Phase 7
did not re-measure gzip hits at all, so the Phase 8 numbers are not a like-for-like "engine
improvement" claim and the report does not present the difference as one. They do meet the Phase 8 targets (< 3 ms at 1 MiB, < 6 ms at 4 MiB) on this
host, which is stated as a CONDITIONAL RESULT for this corpus and machine.

## What was not attempted

Discarded-descriptor-relative verification paths (V4), path interning (V5), manifest compaction
(V6), mmap-based hashing (needs a dependency that is not vendored here), duplicate-obligation
elimination across passes, and any cross-invocation content cache — the last because it would
replace exact verification with a metadata guess, which the project's invariants forbid.
