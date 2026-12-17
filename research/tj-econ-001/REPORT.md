# TJ-ECON-001 — measured cost decomposition of benign local workloads and synthetic instances

Status: **measured, one host, one session.** The protocol **text** was frozen at `90d69c0` before
the first study run, and amendment A1 was written before that run. The harness that produced
`evidence/raw.json` is the version committed in `9afbf98`, not the version in the freeze commit, and
its amended form has no commit of its own before the measurement; `evidence/pilot-raw.json` is the
only committed support for A1's chronology (§8). No product code, admission rule, threshold, guard
or default changed.

**Retrospective correction (2026-12-15).** The blocker audit found that the tick-quantised
`process_startup_ns` field is not a valid measurement of startup. Every fixed total, fixed share,
accounted total and `U/H` value that includes it is withdrawn from every scientific conclusion.
True process startup time remains unknown, and the corrected residual still includes startup. The
original raw data, original analyzer and historical `evidence/analysis.json` are unchanged; the
separately versioned corrected analyzer and derived result are `analyze_correction.py` and
`evidence/analysis-correction.json`. Full record: `CORRECTION.md`; summary in §9.

| item | value |
| --- | --- |
| Question | Where does the per-invocation cost of a benign local workload go, and does that split explain the measured break-even? |
| Answer | The hit path has a large unattributed residual on small workloads and a **delivery cost** on large outputs. The post-hoc residual — the part of the hit the phase record cannot attribute, which includes true startup but does not measure it — is 45.3 / 41.0 / 33.8 / 18.7 % of the hit. True process startup time remains unknown, and the corrected residual still includes startup. The startup field is tick-quantised, is excluded from all sums and cannot close the record: it exceeds the whole hit wall on three of four admitted workloads. On the one 16 MiB workload admitted, delivery is 52.9 % of the hit; across the three smaller admitted workloads it is 26.4–36.0 % (27.9 % at 64 KiB, 36.0 % at 1 MiB, 26.4 % for `/bin/true`). The non-startup fixed sum is 0.527 / 0.535 / 0.553 / 0.606 ms (a lower bound). |
| Base | branch point `main` `082cc980f2c5b3e8840a7f6a1176cb06ec8552ff`; `origin/main` is `b8ea79c236f48a5f280fdb55429f22ee3e86b259`, four merges ahead (PRs #94, #95, #96 and `327c548`), 19 files across `research/tj-admit-001`, `research/tj-admit-002`, `research/tj-cost-001` and one workflow, no product code |
| Branch | `research/tj-econ-001-cost-decomposition` |
| Freeze commit | `90d69c0b3e220582be9fb217f7c8960b7353ad56` — `PROTOCOL.md` blob sha256 `148fdee9…e58e18` |
| Protocol | frozen blob sha256 `148fdee9…e58e18` at `90d69c0`; A1 blob `495cd997…` at `9afbf98`; this revision adds the B1–B5 corrections |
| Harness | `measure.py` sha256 `48da251a…7041b9`, `analyze.py` sha256 `edbb3c48…eed55` (original, unchanged) |
| Corrected analysis | `analyze_correction.py` (version `correction-1`), derived result `evidence/analysis-correction.json`; historical `evidence/analysis.json` unchanged |
| Correction | branch `research/tj-econ-001-correction`; `CORRECTION.md`; see §9 |
| Binary | `target/release/tracejit` sha256 `81e060ec…7baa19`, built from the worktree at `082cc98`; `crates/` is identical at `082cc98` and `b8ea79c`, so the build commit is unambiguous for product code. `evidence/raw.json` records the binary path and sha256 but no build commit |
| Host | Linux 7.0.0-38-generic, glibc 2.39, 2 CPUs, one operator |
| Measured | 2026-12-14T20:30:40Z, 168 timing rows and 8 census rows |
| Spend | zero. No paid API, no network target, no external service |

## 1. What was measured

Eight benign local workloads on synthetic instances (a fixed LCG stream at 64 KiB, 1 MiB and
16 MiB). Per workload: a census arm (`--json`, one cold and one warm run) and a timing arm (default
presentation, 10 native runs, one cold and 10 warm traced runs). Four workloads were admitted and
four were refused by the engine. No row was repaired, imputed or replaced.

| workload | `D` native | `C` cold traced | `H` hit | `H/D` | break-even | delivery share | non-startup fixed sum (lower bound) | residual excluding startup |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `true` | 0.401 ms | 47.560 ms | 2.922 ms | 7.28× | never | 26.4 % | 0.527 ms (18.0 %) | 1.323 ms (45.3 %) |
| `gzip-c-64k` | 2.205 ms | 34.148 ms | 3.115 ms | 1.41× | never | 27.9 % | 0.535 ms (17.2 %) | 1.278 ms (41.0 %) |
| `gzip-c-1m` | 30.942 ms | 54.312 ms | 4.693 ms | 0.15× | 1 | 36.0 % | 0.553 ms (11.8 %) | 1.585 ms (33.8 %) |
| `gzip-c-16m` | 519.009 ms | 536.160 ms | 29.484 ms | 0.06× | 1 | 52.9 % | 0.606 ms (2.1 %) | 5.524 ms (18.7 %) |

`D`, `C` and `H` are medians of wall clock. Break-even is the repository's harness definition,
`max(1, ceil((C − D) / (D − H)))`, and "never" means `D ≤ H`. Delivery is
`guard_validation + guard_recheck + cas_restore + stdio_replay`. The non-startup fixed sum is
`cli_parse + cache_prepare + sqlite_open + sqlite_schema + lookup_key + sqlite_query`; it is a lower
bound on a full fixed block because it excludes true startup. The residual is `H` minus the sum of
all non-startup phase medians; it still includes startup and is one block that also includes
loader, exit and phase-boundary gaps. **Withdrawn from every scientific conclusion:** the
`process_startup` phase as a startup measurement, the fixed total and share that include it
(4.817 / 6.459 / 6.653 / 6.900 ms, 164.8 / 207.4 / 141.8 / 23.4 %), the accounted total that
includes it and every `U/H` value (−101.5 / −149.2 / −96.2 / −2.6 %). **True process startup time
remains unknown.** Exact values: non-startup fixed sum 527 301 / 534 776 / 553 355 / 606 060 ns;
residual 1 323 185 / 1 277 854 / 1 584 629 / 5 524 085 ns (all in
`evidence/analysis-correction.json`).

## 2. Phase medians, in milliseconds

| phase | `true` | `gzip-c-64k` | `gzip-c-1m` | `gzip-c-16m` |
| --- | --- | --- | --- | --- |
| `process_startup` (invalid, withdrawn from sums) | 4.289 | 5.924 | 6.100 | 6.294 |
| `guard_validation` | 0.759 | 0.834 | 1.107 | 5.579 |
| `stdio_replay` | 0.011 | 0.033 | 0.585 | 10.005 |
| `present` | 0.016 | 0.089 | 0.514 | 7.402 |
| `sqlite_query` | 0.192 | 0.213 | 0.214 | 0.218 |
| `record_decode` | 0.176 | 0.207 | 0.207 | 0.211 |
| `sqlite_schema` | 0.133 | 0.130 | 0.141 | 0.165 |
| `identity_prepare` | 0.109 | 0.139 | 0.143 | 0.156 |
| `sqlite_open` | 0.105 | 0.090 | 0.091 | 0.106 |
| `cli_parse` | 0.082 | 0.086 | 0.091 | 0.099 |
| `cache_prepare` | 0.012 | 0.011 | 0.011 | 0.013 |
| `lookup_key` | 0.004 | 0.004 | 0.004 | 0.005 |
| `cas_restore` | 0.000 | 0.000 | 0.000 | 0.000 |
| `guard_recheck` | 0.000 | 0.000 | 0.000 | 0.000 |
| `decision_persist` | 0.000 | 0.000 | 0.000 | 0.000 |

`cas_restore` is zero for every admitted workload because all four write stdout only; the one
file-output workload was refused (§3). `decision_persist` is zero because the admission policy is
`always`, which writes no decision.

`process_startup` is retained only as a raw diagnostic. It is tick-quantised to `_SC_CLK_TCK`
(10 ms here), is biased up by up to one tick, exceeds the hit wall on `true`, `gzip-c-64k` and
`gzip-c-1m`, and is **not** a measurement of startup cost. It is excluded from every corrected sum.
True process startup time remains unknown; the residual still includes startup.

## 3. Refusals

| workload | decision | class | reason |
| --- | --- | --- | --- |
| `gzip-k-1m` | Ineligible | Nondeterministic | `process read randomness via getrandom` |
| `wc-1m` | Ineligible | Unknown | `unmodeled successful syscall 5: descriptor metadata on fd 1 has no private named object` |
| `cat-1m` | Ineligible | Unknown | same |
| `sed-1m` | Ineligible | Unknown | same |

The `fd 1` refusal is not caused by the caller's redirection: the supervisor captures the child's
stdout through its own pipe, so redirecting the CLI's stdout to a file leaves the child's `fd 1` a
pipe. Probed directly (`wc -c in-1m.bin` and `cat in-1m.bin` with the CLI's stdout to a regular
file): both still refuse with the same reason. This is a probe outside the frozen table, not a
measured row.

## 4. The startup field invalidates the closure calculation

`process_startup_ns` is computed from `/proc/self/stat` field 22 (start time in clock ticks) against
`CLOCK_BOOTTIME` (`crates/tracejit-core/src/lib.rs`, `process_startup_ns`). The kernel reports that
start time in `_SC_CLK_TCK` ticks, which is 10 ms here, so the field is quantised to one tick and
biased up by up to one tick. It exceeds the externally measured hit wall on `true` (4.289 >
2.922 ms), `gzip-c-64k` (5.924 > 3.115 ms) and `gzip-c-1m` (6.100 > 4.693 ms). It is not a
measurement of startup cost and is excluded from every sum.

**Withdrawn from every scientific conclusion:** the `process_startup` phase as a startup
measurement; the fixed total and fixed share that include it (4.817, 6.459, 6.653 and 6.900 ms;
164.8, 207.4, 141.8 and 23.4 %); the accounted total that includes it; every `U/H` value (−101.5,
−149.2, −96.2 and −2.6 %); the earlier H2 evidence number 4.817 ms; and the earlier H3 closure row
"only `gzip-c-16m` closes (2.6 %)".

**True process startup time remains unknown.** Excluding `process_startup_ns` from the sum gives a
retrospective residual of 1.323 ms (45.3 %), 1.278 ms (41.0 %), 1.585 ms (33.8 %) and 5.524 ms
(18.7 %) of the hit wall. That residual still includes startup, and it is one combined block that
also includes loader, exit and phase-boundary gaps; the record cannot assign it to a supervisor
phase. This recomputation is post-hoc and not a frozen test.

**What survives.** `D`, `C`, `H`, `H/D`, every break-even number, the delivery shares and
milliseconds, every other phase median, the admission decisions and refusal reasons, the H1
rejection and the H4 consistency check. The non-startup fixed sum is 0.527 / 0.535 / 0.553 /
0.606 ms (18.0 / 17.2 / 11.8 / 2.1 %), a lower bound on a full fixed block because it excludes true
startup. For `true`, the non-startup fixed sum is 0.527 ms next to the 0.401 ms native latency; the
difference is not attributed to any supervisor phase. This supports H2 only as a post-hoc lower
bound, not under the frozen definition that included the startup field.

## 5. Hypothesis dispositions

Retrospective dispositions (recorded in `CORRECTION.md` and `evidence/analysis-correction.json`):

| id | disposition | evidence |
| --- | --- | --- |
| H1 delivery dominates a hit | `REJECTED_UNCHANGED` | delivery/H > 0.5 on 1 of 3 output workloads (`gzip-c-16m` 52.9 %); 27.9 % and 36.0 % on the other two |
| H2 fixed cost exceeds the tiny native run | `SUPPORTED_BY_POSTHOC_LOWER_BOUND` | `true`: non-startup fixed sum 0.527 ms next to the 0.401 ms native latency; a lower bound, post-hoc, not a test of the frozen definition that included startup; the difference is not attributed to any supervisor phase |
| H3 the phase record accounts for the hit wall | `UNGRADABLE_MEASUREMENT_DEFECT` | UNGRADABLE_MEASUREMENT_DEFECT. The original phase-closure calculation includes an invalid tick-quantised startup measurement. The reported 2.6% closure for gzip-c-16m is withdrawn. Excluding startup yields a retrospective unattributed residual of 18.7%, exceeding 10%. This demonstrates incomplete non-startup accounting, but does not constitute a valid test of the original frozen H3. |
| H4 (frozen) the decomposition explains the break-even | `CONSISTENCY_CHECK_ONLY` | the sign of `D − H` and the break-even computed from `D`, `C`, `H` are the same numbers the table prints; the frozen wording calls this a consistency check, not evidence |

The non-frozen break-even stability across the ten warm samples is separate and rejected: `gzip-c-1m`
gives 2 on the first warm sample and 1 on the other nine. `analyze.py` computed this variant under
the key `H4_break_even_consistent_across_samples`; that key is the variant, not the frozen H4. No
frozen threshold changed.

## 6. What this establishes, and what it does not

Established on this host, in this session:

- A hit on a command whose native run is cheaper than the hit is a net loss: `true` and `gzip -c`
  at 64 KiB never break even, because `H > D`.
- In every admitted workload the input and the output grow together, so these rows cannot say
  whether input or output size drives the crossover. At 1 MiB and 16 MiB the break-even is 1 on the
  median (one of ten 1 MiB hits gives 2), and on the one 16 MiB workload admitted the frozen
  delivery definition (`guard_validation + guard_recheck + cas_restore + stdio_replay`) is 52.9 %
  of the hit: stdio replay 10.005 ms and guard validation 5.579 ms, with guard recheck and CAS
  restore 0 ms, total delivery 15.585 ms. Presentation (`present`, 7.402 ms) is measured separately
  and is **not** part of the frozen delivery definition.
- The startup field is invalid and its fixed total is withdrawn. The non-startup fixed sum is
  0.53–0.61 ms (18.0 / 17.2 / 11.8 / 2.1 %), a lower bound on a full fixed block because it excludes
  true startup. The residual the phase record cannot attribute is 1.3–1.6 ms on the small workloads
  and 5.5 ms at 16 MiB; it still includes startup, whose true time remains unknown, and it is
  several times the native cost of a trivial command.
- Eligibility is narrower than "benign local workload": only `/bin/true` and `gzip -c` were
  admitted. `gzip -kf` refuses for `getrandom`; `wc`, `cat` and `sed` refuse because they `fstat`
  the stdout pipe the supervisor gives them.

Not established:

- Nothing about another host, kernel, libc or CPU. One host, one operator, one session.
- Nothing about workloads that allocate, read clocks, use sockets or start children.
- Nothing about the product's admission rule; the decomposition is descriptive.
- The phase boundaries are the engine's own. A cost charged to the wrong bucket is invisible here,
  and the startup field is demonstrably one such bucket.
- No claim that any phase can be optimised. The record measures where time goes, not what is
  removable.

## 7. Reproduction

```bash
cargo build --workspace --release
python3 research/tj-econ-001/measure.py --binary target/release/tracejit \
  --out research/tj-econ-001/evidence/raw.json
python3 research/tj-econ-001/analyze.py --raw research/tj-econ-001/evidence/raw.json \
  --out research/tj-econ-001/evidence/analysis.json
python3 research/tj-econ-001/analyze_correction.py \
  --raw research/tj-econ-001/evidence/raw.json \
  --out research/tj-econ-001/evidence/analysis-correction.json
```

The harness writes its scratch directories under `.scratch-econ/` on the workspace filesystem and
removes them at the end. `/tmp` is overlayfs here and the engine refuses file outputs there. The
original `analyze.py` and `evidence/analysis.json` are unchanged. The last command reproduces the
corrected derived result `evidence/analysis-correction.json` from the committed raw rows only; it
is a retrospective reanalysis, not a new measurement.

## 8. Harness provenance

The freeze commit `90d69c0` holds `PROTOCOL.md` (blob `f2150fe2…`), `measure.py` (blob
`0f957bf1…`) and `analyze.py` (blob `a6329600…`). The evidence was produced by the versions
committed in `9afbf98`: `measure.py` blob `ad7096df…` (sha256 `48da251a…7041b9`) and `analyze.py`
blob `7436d595…` (sha256 `edbb3c48…eed55`). Between the freeze and the result, `measure.py` changed
by 131 lines and `analyze.py` by 33; the frozen `measure.py` runs the timed arm with `--json` and
records `decision`, so it cannot produce the committed rows' `hit` field or the `census` array, and
the frozen `analyze.py` reads `row["decision"]` for gate 1.

Both scripts and the evidence land in the same commit, `9afbf98`. The amended harness has no commit
of its own before the measurement: at 20:30:40Z it existed only in the working tree. The commit
metadata is consistent with A1's chronology (freeze 20:28:06Z, measurement 20:30:40Z, result
20:32:00Z) but cannot prove it. The only committed support for the chronology is the pilot in
`evidence/pilot-raw.json`: 168 rows, 0 of 8 workloads admitted, and a `pilot-analysis.json` with no
`amendment` key, which shows the frozen scripts produced it.

**The freeze covers `PROTOCOL.md` only.** Its §§1–§8 are unchanged from `90d69c0`. A1 was written
before the run and committed with the result, so the protocol at the run was the A1 version (blob
`495cd997…`), not the frozen blob, and the freeze does not cover the harness, which changed before
the run. The claim this record makes is: the protocol text was frozen before the run, A1 was
written before the run, and the harness that ran is the one committed with the evidence.

## 9. Retrospective correction

Date: 2026-12-15. Branch `research/tj-econ-001-correction`; full record `CORRECTION.md`. No new
measurement, no new benchmark, no host qualification check, no network retrieval, zero spend. No
raw data, analyzer, historical analysis output, protocol or evidence changed.

- Hypothesis dispositions: H1 `REJECTED_UNCHANGED`; H2 `SUPPORTED_BY_POSTHOC_LOWER_BOUND`; H3
  `UNGRADABLE_MEASUREMENT_DEFECT`; H4 `CONSISTENCY_CHECK_ONLY`.
- H3 wording: "UNGRADABLE_MEASUREMENT_DEFECT. The original phase-closure calculation includes an invalid tick-quantised startup measurement. The reported 2.6% closure for gzip-c-16m is withdrawn. Excluding startup yields a retrospective unattributed residual of 18.7%, exceeding 10%. This demonstrates incomplete non-startup accounting, but does not constitute a valid test of the original frozen H3."
- Withdrawn: startup-inflated fixed totals and shares, accounted totals and all U/H values. True
  startup time remains unknown; the corrected residual still includes startup.
- H2: 0.527 ms non-startup sum next to the 0.401 ms native latency; the difference is not
  attributed to any supervisor phase.
- §6 presentation is separate from the frozen delivery definition.
- Original stopped command and its cause: **UNVERIFIED**. No retained record gives the command, exit
  status or diagnostic output, and no cause is inferred.
- Original raw data, original analyzer (`analyze.py`) and historical result (`evidence/analysis.json`)
  are unchanged. New: `analyze_correction.py` (version `correction-1`) and
  `evidence/analysis-correction.json`.
