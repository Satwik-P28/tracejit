# Realistic execution and session amortisation (deliverable D)

Supersedes `/bin/true` as the primary acceleration workload. `/bin/true` is retained only as the
startup floor, as instructed.

Evidence: `benchmarks/results/generations11/execution/`, `execution/eligibility-census.json`.
Binaries: TraceJIT `f6b8462` = `7c013978…`, declared baseline = `171a8c89…`.

## 1. The workload had to be found, not chosen

The eligibility census (see `DECLARED_ACTION_BASELINE.md` §2) shows that on this image
(glibc 2.39) almost every realistic utility refuses: `gzip -k`, `bzip2`, `cat`, `wc`, `sed`,
`sha256sum`, `/bin/echo` are all `Nondeterministic` ("process read randomness via getrandom"), `sort`
additionally reads `sched_getaffinity`/`prlimit64`/`sysinfo`, and `xz` is `Unknown` on inherited
`fcntl` queries. **`gzip -c` (stdout streaming) is the one eligible realistic command.** Compilation
and scientific families (B and C in the brief) are therefore **not attempted**: no compiler or
pipeline component was shown to be eligible on this host, and substituting a synthetic workload
while keeping the claim is exactly what the brief forbids.

## 2. Three numbers that must not be conflated

For `gzip -c`, per request, ms:

| workload | native | TraceJIT CLI (process per request) | TraceJIT batch, **engine wall** | TraceJIT batch, **harness end-to-end** | declared session (end-to-end) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 64 KiB | 2.36 | 3.49 | **1.19** | 4.04 | 0.24 |
| 1 MiB | 27.31 | 4.93 | **1.92** | 9.35 | 1.36 |
| 16 MiB | 459.47 | 34.90 | **14.51** | 73.17 | 27.71 |

Read them in this order:

- **Native speedup (16 MiB, CLI):** 459.47 → 34.90 ms = **13.2×**. Real, reproducible, and the only
  figure that should be used in a headline.
- **Tool-overhead reduction (session vs process-per-request):** at 1 MiB, 4.93 → **1.92 ms** engine
  wall = **2.6×**; at 16 MiB, 34.90 → **14.51 ms** = **2.4×**. Session amortisation works. This is
  the measurement the Phase 10 report implied with "1.08 ms vs 4.81 ms" and it reproduces here at
  the same order of magnitude, on a real workload rather than `/bin/true`.
- **Harness end-to-end for batch (9.35 ms at 1 MiB) is slower than the CLI (4.93 ms)** — and the
  reason is not the engine. `tracejit batch --out-dir` materialises each request's stdout and stderr
  into separate files (plus a per-request JSON record with BLAKE3 digests), while the CLI arm streams
  to one pipe. At 1 MiB that is ~7.4 ms of file materialisation per request against 1.9 ms of
  engine work. The correct conclusion is **"batch's output materialisation, not its reuse path, is
  the bottleneck"**, and it is actionable: an out-dir-free batch mode (stream results, or write only
  digests) would close the gap. It is not a claim that sessions do not amortise.
- **The declared-input session (1.36 ms at 1 MiB) delivers the payload to one drained stream**, so
  it is the closest like-for-like end-to-end comparator to the CLI arms, and TraceJIT's engine
  (1.92 ms) is within 1.4× of it on the same workload.

## 3. Break-even

Warm-hit advantage is worthless if the population cost is not repaid. Cold cost at 16 MiB, median:
native 460.5 ms, TraceJIT CLI 524.5 ms (`+64 ms` tracing), TraceJIT batch 73.2 ms per request over
11 requests (`+0` beyond native, because the manifest is one process).

Break-even (`ceil((C − H) / (D − H))`, floor 2) at 16 MiB with CLI: `C = 524.5`, `H = 34.9`,
`D = 459.5` → `ceil(489.6 / 424.6) = 2` invocations. At 1 MiB: `ceil(49.96 / 22.38) = 3`. At
64 KiB: `H > D` (3.49 > 2.36) → **never breaks even**; reuse is a net loss for this size, which is
precisely the job `--admission auto` exists for.

## 4. Sequential and mixed behaviour

Not measured in this phase: alternating eligible/ineligible sequences, mutating inputs, cache
updates from another process, and the admission-policy comparison (native only / always trace /
fixed negative retry / adaptive / session+adaptive / cost-aware / oracle). The Phase 10 adaptive
negative cache exists and was **not** re-exercised here, so no sequence-level economic claim is made.
What is available: the per-invocation cold and warm costs above, and the refusal costs in the census.

## 5. Where the 1.08 ms actually goes

Not instrumented in this phase. The Phase 10 report's per-phase breakdown
(`docs/research/SESSION_PERFORMANCE.md`) was not re-derived, and this phase does not add an internal
profile. What is established from the outside: 1.9 ms of engine wall at 1 MiB for a hit that
re-verifies 36 guards, decodes a record, validates ~1 MiB of captured stdout and writes it. Split
between those costs is **UNMEASURED**, and reporting a decomposition without instrumentation would be
invention.

## 6. Hypothesis classification

| id | hypothesis | classification | basis |
| --- | --- | --- | --- |
| H5 | persistent sessions produce meaningful acceleration on realistic eligible workloads | **SUPPORTED at engine level, CONDITIONAL end-to-end** | engine wall 4.93 → 1.92 ms (1 MiB) and 34.90 → 14.51 ms (16 MiB); end-to-end batch is slower than CLI because of per-request output-file materialisation |
| — | session improves the startup floor (`/bin/true`) | **NOT RE-TESTED** | retained as the floor benchmark only |

## 7. Reproduce

```bash
bash benchmarks/results/generations11/scripts/build_variants.sh        # three binaries
python3 benchmarks/results/generations11/scripts/eligibility_census.py \
  --binary /tmp/tj/bin/fix/tracejit --out out/eligibility-census.json
python3 benchmarks/results/generations11/scripts/run_execution_campaign.py \
  --tracejit /tmp/tj/bin/research/tracejit \
  --declared benchmarks/declared_input/target/release/declared-cache \
  --out benchmarks/results/generations11/execution \
  --sizes gzip-c-64KiB,gzip-c-1MiB,gzip-c-16MiB --reps 10 --populations 3
```
