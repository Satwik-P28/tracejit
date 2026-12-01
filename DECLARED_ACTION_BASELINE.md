# Declared-input action-cache baseline (mandatory deliverable C)

A minimal, strong local declared-input cache, built as benchmark equipment, so TraceJIT's execution
numbers have a serious comparator instead of only `/bin/true`.

Source: `benchmarks/declared_input/` (standalone crate, outside the tracejit workspace, so it cannot
change the release tree). Binary SHA-256 `171a8c899a5b32a99cdc955a248479a22d1ea1e9e6ceca2ecd42950566250831`.

## 1. What it implements, against the Remote Execution API

| Remote Execution concept | implementation | where |
| --- | --- | --- |
| `Action` / action key | BLAKE3 over a length-prefixed encoding of: domain tag, absolute cwd, argv, resolved-executable digest, declared env names + values, declared input names + content digests, declared output names | `compute_key` |
| `Command` | the argv actually executed | `run_command` |
| `Input root` digest | per-file BLAKE3 over **full content**, 1 MiB buffer, no metadata shortcut | `hash_file` |
| `ActionResult` | exit code, signal, both streams and every declared output, stored as content-addressed objects | `ActionResult` |
| CAS | `cache/cas/<2>/<digest>`, verified against its digest on **every** read | `Store::get_object` |
| Output restoration | write-then-rename per output; a corrupt CAS entry is a miss, never stale output | `restore_outputs` |
| Persistent session | one process, JSON line per request, store opened once | `session` |
| Exact output verification | re-hash on read; a mismatch is treated as a miss | `get_object` |

Deliberate non-features, because they are the comparison: no discovery, no observing what the
process touched, no guard synthesis, no refusal classification. The contract is the caller's
declaration, and §5 measures what that costs.

Fairness measures taken, each one of which was a real bug in an earlier revision of this harness:

- Command streams are stored **in the CAS by digest**. Storing captured gzip bytes as a UTF-8
  `String` silently corrupts them (`from_utf8_lossy`) — it produced correct-looking timings and
  wrong bytes.
- The session channel is stdout, so payload never goes there; the timing arm replays to a
  **drained file**, not a pipe (a 64 KiB pipe with no reader deadlocks).
- B2's timing includes delivering the payload. An arm that reports a hit without writing the bytes a
  consumer asked for is not comparable to one that writes them.

## 2. Eligibility is measured, never assumed

`scripts/eligibility_census.py`, evidence `execution/eligibility-census.json`. On this host
(glibc 2.39, gzip 1.12), with `GLIBC_TUNABLES=glibc.malloc.tcache_count=0`:

| workload | classification | second-run decision | refusal reason |
| --- | --- | --- | --- |
| `gzip -k` (file out) | Nondeterministic | Ineligible | process read randomness via getrandom |
| `bzip2 -k`, `bzip2 -c`, `cat`, `wc`, `sed`, `sha256sum`, `/bin/echo` | Nondeterministic | Ineligible | process read randomness via getrandom |
| `sort` | Nondeterministic | Ineligible | getrandom + `sched_getaffinity` + `prlimit64` + `sysinfo` |
| `xz -k` | Unknown | Ineligible | unmodelled `fcntl` queries on inherited fds; unguardable failed create |
| **`gzip -c` (stdout)** | **Guarded** | **Reused** | — |
| `/bin/true` | Guarded | Reused | — |

This contradicts an expectation worth stating plainly: on this image, nearly every real utility
refuses, including `cat` and `sha256sum`. The eligible realistic workload is `gzip -c`. The campaign
therefore measures **that**, and records the refusals as a result rather than substituting a
synthetic workload.

## 3. Frozen experiment definition

- Workload family A: `gzip -c <input>` streaming to stdout, inputs 64 KiB / 1 MiB / 16 MiB of a
  deterministic 64-bit LCG stream (incompressible, so the 16 MiB case is real I/O, not a no-op).
- Arms: B0 native · B1 declared CLI · B2 declared session · B3 TraceJIT CLI
  (`--reuse conditional`, `f6b8462`) · B4 TraceJIT batch (`batch`, one process, 11 requests).
- 3 independently populated caches per (workload, arm) × 10 paired observations, interleaved by arm.
- Correctness: SHA-256 of the produced bytes must equal an independent native run. Every one of the
  75 observations passed. A hit is only counted when the engine's own report says `Reused`/`HIT`.

## 4. Results (ms, warm-hit median of within-population medians)

Evidence: `benchmarks/results/generations11/execution/{execution.json,summary.json}`.

| workload | B0 native | B1 declared CLI | B2 declared session | B3 TraceJIT CLI | B4 TraceJIT batch |
| --- | ---: | ---: | ---: | ---: | ---: |
| gzip-c-64KiB | 2.36 | 0.99 (2.4×) | **0.24 (9.9×)** | 3.49 (**0.68× — slower**) | 4.04 (0.58×) |
| gzip-c-1MiB | 27.31 | 3.33 (8.2×) | **1.36 (20.0×)** | 4.93 (5.5×) | 9.35 (2.9×) |
| gzip-c-16MiB | 459.47 | 52.74 (8.7×) | **27.71 (16.6×)** | 34.90 (13.2×) | 73.17 (6.3×) |

Cold (population) cost, median ms: 16 MiB — native 460.5, B1 538.2, B2 476.2, B3 524.5,
B4 73.2. B4's figure is per request over 11 requests in one process, so it includes the population.

Retained storage, median bytes per population:

| workload | B1/B2 declared | B3/B4 TraceJIT | ratio |
| --- | ---: | ---: | ---: |
| 64 KiB | 65,790 | 164,789 | 2.50× |
| 1 MiB | 1,048,979 | 1,147,982 | 1.09× |
| 16 MiB | 16,780,020 | 16,879,041 | 1.006× |

## 5. The discovery advantage, measured as a counterexample

`scripts/undisclosed_dependency.py`, evidence `execution/undisclosed-dependency.json`.

A *realistic* declaration for `gzip -c input.bin` is: one input file, plus `PATH`, `LC_ALL`, `TZ`.
Then change `GZIP` — an environment variable gzip honours, which the caller did not declare — from
unset to `-1`. Native output changes (`4ad00adb…` → `8bdf59e9…`).

| arm | decision | bytes served | stale? |
| --- | --- | --- | --- |
| declared-input cache | **Hit** | `4ad00adb…` (old level) | **yes** |
| TraceJIT `--reuse conditional` | miss (identity changed) | `8bdf59e9…` (correct) | no |

That is the whole trade in one experiment. The baseline is faster because it does less: it never
learns that `GZIP` exists.

## 6. Configuration burden

| measure | declared-input baseline | TraceJIT |
| --- | --- | --- |
| declarations needed for this workload | 1 input + 3 env names = **4** | **0** |
| dependencies observed by the engine | n/a (none discovered) | 36 guards recorded on the gzip hit |
| missed dependency in a hand-built action | 1 (`GZIP`) — measured stale hit | not applicable |
| time to author the specification | ~1 minute by hand, per workload | one traced run |

## 7. Hypothesis classification

| id | hypothesis | classification | basis |
| --- | --- | --- | --- |
| H4 | discovery-generated contracts reduce manual dependency-configuration burden | **SUPPORTED (this workload)** | 4 declarations → 0, and the undetected `GZIP` dependency produced a measured stale hit |
| H5 | persistent sessions produce meaningful acceleration on realistic eligible workloads | **CONDITIONAL** | TraceJIT CLI is 13.2× native at 16 MiB and 5.5× at 1 MiB, but **slower than native at 64 KiB**; TraceJIT's own `batch` session is **slower than its CLI at every size** (0.6–0.9×) |
| H6 | TraceJIT has a measured advantage over declared-input memoisation in discovery, semantics or economics | **SPLIT: discovery SUPPORTED, latency FALSIFIED** | declared session is 1.8–5.7× faster than TraceJIT CLI on identical workloads; TraceJIT wins only against declared **CLI** at 16 MiB (34.9 vs 52.7 ms) |

## 8. Reproduce

```bash
cd benchmarks/declared_input && cargo build --release
python3 scripts/eligibility_census.py \
  --binary /path/to/tracejit --out out/eligibility-census.json
python3 scripts/run_execution_campaign.py \
  --tracejit /path/to/tracejit \
  --declared benchmarks/declared_input/target/release/declared-cache \
  --out benchmarks/results/generations11/execution \
  --sizes gzip-c-64KiB,gzip-c-1MiB,gzip-c-16MiB --reps 10 --populations 3
python3 scripts/undisclosed_dependency.py --tracejit ... --declared ... --out out/undisclosed.json
```

## 9. Limitations

- Three populations and ten paired observations, not the thirty the methodology prefers; 16 MiB runs
  at ~0.46 s per native observation and the session is bounded. Populations are reported separately
  and no confidence interval is computed, because these are three populations with ten correlated
  iterations each — treating them as 30 independent samples would be wrong.
- One host, one kernel, one glibc (2.39), one workload family, one eligible command.
- The baseline restores outputs by copying from the CAS; it has no reflink path, matching TraceJIT's
  situation on ext4.
- The declared cache has no negative cache and no admission policy, so its cold cost is not an
  economic model, only a population cost.
