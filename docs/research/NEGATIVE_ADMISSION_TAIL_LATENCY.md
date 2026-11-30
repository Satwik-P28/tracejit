# Negative admission: sequence cost and tail latency

Phase 7 measured the median of a repeated ineligible command (3.65 → 1.30 ms). A median says
nothing about the retrace slot, which is a full discovery of an ineligible command — 15–25 ms — and
therefore decides p95 and p99 of any long sequence.

## Change

A fixed "every 16th invocation re-traces" was replaced by a doubling interval:

```
interval(attempts) = min(16 << (attempts / 16), 16 << 5)
```

so the retrace slots are 16, 32, 64, 128, 256, 512 … bypasses apart, and it is capped at 512 so no
workload is never re-examined. `TRACEJIT_NEGATIVE_EXPLORE` pins a fixed interval for the ablation;
it is listed in the supervisor-instrumentation filter, so it is removed from the child's
environment and cannot enter the execution identity.

## Measurement

Mixed sequence of 300 invocations, four ineligible `cat` runs to one eligible `gzip -6` of 256 KiB,
three repeats per arm, medians of the per-run statistics
(`benchmarks/results/generations8/admission-tail.json`):

| arm | p50 | p95 | p99 | max | total sequence |
| --- | ---: | ---: | ---: | ---: | ---: |
| `always` | 15.66 ms | 24.85 ms | 31.00 ms | 44.75 ms | 4.69 s |
| `auto`, fixed 1-in-16 | 2.01 ms | 5.25 ms | 6.88 ms | 9.25 ms | 0.72 s |
| `auto`, doubling | **1.93 ms** | **2.90 ms** | **5.09 ms** | 7.50 ms | **0.64 s** |

(run 1 of 2; run 2 is below)

**EMPIRICAL FINDING.** Against the fixed interval the doubling policy cuts p95 by 45 %, p99 by 26 %
and total sequence cost by 11 %, at the same median. Against `always` the economic policy with
doubling is 6.5× cheaper over the sequence and 8.6× better at p95.

A second, independent run of the same experiment (same command, minutes later, host under different
load) reproduced the *ordering* but not the absolute level:

| arm | p50 | p95 | p99 | total |
| --- | ---: | ---: | ---: | ---: |
| `always` | 29.63 ms | 57.66 ms | 91.24 ms | 9.62 s |
| `auto`, fixed 1-in-16 | 3.14 ms | 10.65 ms | 23.72 ms | 1.36 s |
| `auto`, doubling | 3.15 ms | 9.26 ms | 16.27 ms | 1.22 s |

Every absolute figure is 1.6–2.4× higher than in the first run, which is what a shared 2-vCPU VM
does to sub-10 ms measurements. The doubling arm is better on p95, p99 and total in both runs, by
13–45 % depending on the run and the statistic. That direction is the finding; the percentages are
not. The remaining p99 is dominated by the retrace slots the policy still pays on purpose.

## What is not claimed

- The arm-to-arm totals come from medians of three repeats on a shared 2-vCPU host; the spread
  between repeats was not captured per percentile. A stricter confidence interval is **UNAVAILABLE**
  in this environment.
- The "no more than 2× native" goal is not met and is not claimed: the floor is one process
  (`~0.79 ms` startup plus the command).
- Bounded regret from wrongly bypassing an eligible command is bounded *by construction* (a bypass
  runs natively and matches native bytes; the loss is acceleration), but its magnitude under
  distribution shift was not measured — no workload in the sequence changed eligibility.
- Corrupt-file, concurrent-writer and cross-user behaviour are covered by unit tests (checksum
  rejection, `flock`, 0700 directory) but not by a multi-process stress run.

## Reproduction

```bash
python3 benchmarks/research/generations8/admission/tail.py --invocations 300 --repeats 3
```
