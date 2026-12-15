# TJ-ECON-001 retrospective correction

Date: 2026-12-15. Branch: `research/tj-econ-001-correction`.

Scope: bounded retrospective correction of the TJ-ECON-001 record only. No new measurement, no new
benchmark, no host qualification check, no network retrieval, zero spend. The original raw data
(`evidence/raw.json`, `evidence/pilot-raw.json`), the original analyzer (`analyze.py`), the
historical analysis output (`evidence/analysis.json`, `evidence/pilot-analysis.json`), the frozen
protocol (`PROTOCOL.md`) and all frozen evidence are unchanged. No threshold changed. No product
code changed. No claim is made about another host. The original PR #101 record is not modified in
place; this branch adds the correction beside it.

## 1. What the blocker audit found

`process_startup_ns` is computed from `/proc/self/stat` field 22 (start time in `_SC_CLK_TCK`
ticks, 10 ms on the study host) against `CLOCK_BOOTTIME`. The field is tick-quantised and biased up
by up to one tick. It is not a valid measurement of process startup. The original analyzer put it
into the fixed total and into the accounted total, so the startup-inflated fixed total and share,
the accounted total and every `U/H` value are invalid and are withdrawn from every scientific
conclusion.

True process startup time remains **unknown**. The corrected residual `H` minus the sum of all
non-startup phase medians still includes true startup; it is one combined block that also includes
loader, exit and phase-boundary gaps. It does not assign the cost to a supervisor phase.

## 2. Hypothesis dispositions

Retrospective dispositions, recorded exactly as directed:

| id | disposition |
| --- | --- |
| H1 | `REJECTED_UNCHANGED` |
| H2 | `SUPPORTED_BY_POSTHOC_LOWER_BOUND` |
| H3 | `UNGRADABLE_MEASUREMENT_DEFECT` |
| H4 | `CONSISTENCY_CHECK_ONLY` |

H1 is unchanged: delivery/H > 0.5 on 1 of 3 output workloads (`gzip-c-16m` 52.9 %); 27.9 % and
36.0 % on the other two.

H2 is supported only as a post-hoc lower bound: for `true`, the non-startup fixed sum is 0.527 ms
next to the 0.401 ms native latency. The non-startup fixed sum is a lower bound because it excludes
true startup. The difference is not attributed to any supervisor phase. This is not a test of the
frozen H2 definition that included the startup field.

H3 wording, exactly as directed:

> UNGRADABLE_MEASUREMENT_DEFECT. The original phase-closure calculation includes an invalid tick-quantised startup measurement. The reported 2.6% closure for gzip-c-16m is withdrawn. Excluding startup yields a retrospective unattributed residual of 18.7%, exceeding 10%. This demonstrates incomplete non-startup accounting, but does not constitute a valid test of the original frozen H3.

H4 is a consistency check only: the sign of `D - H` and the break-even computed from `D`, `C`, `H`
agree by construction. The non-frozen sample-stability variant (rejected: `gzip-c-1m` gives 2 on the
first warm sample and 1 on the other nine) is reported separately and is not the frozen H4.

## 3. Withdrawn and surviving numbers

Withdrawn from every scientific conclusion:

- the `process_startup` phase median as a measurement of startup cost;
- the fixed total and fixed share that include startup: 4.817 ms (164.8 %), 6.459 ms (207.4 %),
  6.653 ms (141.8 %), 6.900 ms (23.4 %);
- the accounted total and every `U/H` value: −101.5 %, −149.2 %, −96.2 %, −2.6 %;
- the H2 evidence number 4.817 ms;
- the H3 closure row "only `gzip-c-16m` closes (2.6 %)".

Surviving and corrected values (recomputed from the committed raw rows only, no new measurement):

| workload | non-startup fixed sum (lower bound) | residual excluding startup | residual share |
| --- | ---: | ---: | ---: |
| `true` | 0.527 ms | 1.323 ms | 45.3 % |
| `gzip-c-64k` | 0.535 ms | 1.278 ms | 41.0 % |
| `gzip-c-1m` | 0.553 ms | 1.585 ms | 33.8 % |
| `gzip-c-16m` | 0.606 ms | 5.524 ms | 18.7 % |

`D`, `C`, `H`, `H/D`, every break-even number, delivery phases and shares, all other phase medians,
admission decisions and refusal reasons are unchanged and valid. Presentation (`present`) is
measured separately and is not part of the frozen delivery definition
(`guard_validation + guard_recheck + cas_restore + stdio_replay`).

## 4. Separately versioned artifacts

Added and unchanged originals:

| file | status |
| --- | --- |
| `research/tj-econ-001/analyze_correction.py` | new, version `correction-1`; reads committed `evidence/raw.json`, excludes `process_startup_ns` from every sum |
| `research/tj-econ-001/evidence/analysis-correction.json` | new derived result; old and new numbers can be compared with `evidence/analysis.json` |
| `research/tj-econ-001/analyze.py` | original analyzer, unchanged |
| `research/tj-econ-001/evidence/analysis.json` | historical analysis output, unchanged |
| `research/tj-econ-001/evidence/raw.json`, `pilot-raw.json` | original raw data, unchanged |
| `research/tj-econ-001/PROTOCOL.md` | frozen protocol, unchanged |

Reproduce the corrected derived result from the committed rows only (this is analysis, not a new
measurement):

```bash
python3 research/tj-econ-001/analyze_correction.py \
  --raw research/tj-econ-001/evidence/raw.json \
  --out research/tj-econ-001/evidence/analysis-correction.json
```

## 5. Stopped command

Original stopped command and its cause: **UNVERIFIED**. No retained record gives the command, its
exit status or any diagnostic output, and no cause is inferred.

## 6. Scope limits

- This is a retrospective reanalysis of the committed 2026-12-14 rows, not a new measurement.
- True process startup time remains unknown; the residual still includes startup.
- The frozen H3 is not tested or regraded; it is recorded as ungradable because of the measurement
  defect.
- No other host, kernel, libc or CPU is covered. No product change.
