# TJ-ECON-001 — measured cost decomposition of benign local workloads and synthetic instances

Status: **measured, one host, one session.** The protocol **text** was frozen at `90d69c0` before
the first study run, and amendment A1 was written before that run. The harness that produced
`evidence/raw.json` is the version committed in `9afbf98`, not the version in the freeze commit, and
its amended form has no commit of its own before the measurement; `evidence/pilot-raw.json` is the
only committed support for A1's chronology (§8). No product code, admission rule, threshold, guard
or default changed.

| item | value |
| --- | --- |
| Question | Where does the per-invocation cost of a benign local workload go, and does that split explain the measured break-even? |
| Answer | The hit path is a **fixed supervisor block** on small workloads and a **delivery cost** on large outputs. The post-hoc residual — the part of the hit the phase record cannot attribute, which includes the unmeasurable startup — is 45.3 / 41.0 / 33.8 / 18.7 % of the hit. On the one 16 MiB workload admitted, delivery is 52.9 % of the hit; across the three smaller admitted workloads it is 26.4–36.0 % (27.9 % at 64 KiB, 36.0 % at 1 MiB, 26.4 % for `/bin/true`). The engine's own startup field cannot close the record: it is quantised to the kernel tick and exceeds the whole hit wall on three of four admitted workloads. |
| Base | branch point `main` `082cc980f2c5b3e8840a7f6a1176cb06ec8552ff`; `origin/main` is `b8ea79c236f48a5f280fdb55429f22ee3e86b259`, four merges ahead (PRs #94, #95, #96 and `327c548`), 19 files across `research/tj-admit-001`, `research/tj-admit-002`, `research/tj-cost-001` and one workflow, no product code |
| Branch | `research/tj-econ-001-cost-decomposition` |
| Freeze commit | `90d69c0b3e220582be9fb217f7c8960b7353ad56` — `PROTOCOL.md` blob sha256 `148fdee9…e58e18` |
| Protocol | frozen blob sha256 `148fdee9…e58e18` at `90d69c0`; A1 blob `495cd997…` at `9afbf98`; this revision adds the B1–B5 corrections |
| Harness | `measure.py` sha256 `48da251a…7041b9`, `analyze.py` sha256 `edbb3c48…eed55` |
| Binary | `target/release/tracejit` sha256 `81e060ec…7baa19`, built from the worktree at `082cc98`; `crates/` is identical at `082cc98` and `b8ea79c`, so the build commit is unambiguous for product code. `evidence/raw.json` records the binary path and sha256 but no build commit |
| Host | Linux 7.0.0-38-generic, glibc 2.39, 2 CPUs, one operator |
| Measured | 2026-12-14T20:30:40Z, 168 timing rows and 8 census rows |
| Spend | zero. No paid API, no network target, no external service |

## 1. What was measured

Eight benign local workloads on synthetic instances (a fixed LCG stream at 64 KiB, 1 MiB and
16 MiB). Per workload: a census arm (`--json`, one cold and one warm run) and a timing arm (default
presentation, 10 native runs, one cold and 10 warm traced runs). Four workloads were admitted and
four were refused by the engine. No row was repaired, imputed or replaced.

| workload | `D` native | `C` cold traced | `H` hit | `H/D` | break-even | delivery share | fixed total, upper bound | fixed minus startup |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `true` | 0.401 ms | 47.560 ms | 2.922 ms | 7.28× | never | 26.4 % | 4.817 ms (164.8 %) | 0.527 ms (18.0 %) |
| `gzip-c-64k` | 2.205 ms | 34.148 ms | 3.115 ms | 1.41× | never | 27.9 % | 6.459 ms (207.4 %) | 0.535 ms (17.2 %) |
| `gzip-c-1m` | 30.942 ms | 54.312 ms | 4.693 ms | 0.15× | 1 | 36.0 % | 6.653 ms (141.8 %) | 0.553 ms (11.8 %) |
| `gzip-c-16m` | 519.009 ms | 536.160 ms | 29.484 ms | 0.06× | 1 | 52.9 % | 6.900 ms (23.4 %) | 0.606 ms (2.1 %) |

`D`, `C` and `H` are medians of wall clock. Break-even is the repository's harness definition,
`max(1, ceil((C − D) / (D − H)))`, and "never" means `D ≤ H`. Delivery is
`guard_validation + guard_recheck + cas_restore + stdio_replay`; fixed is
`process_startup + cli_parse + cache_prepare + sqlite_open + sqlite_schema + lookup_key +
sqlite_query`. **The reported fixed total is an upper bound on fixed cost, because the startup
field is biased up by up to one tick; excluding that field the fixed block is 18.0 / 17.2 / 11.8 /
2.1 % of the hit, and the largest small-workload block is the 45.3 % residual.** The last column is
`fixed_ns` minus the `process_startup_ns` median, both in `evidence/analysis.json`; the exact values
are 527 301 / 534 776 / 553 355 / 606 060 ns.

## 2. Phase medians, in milliseconds

| phase | `true` | `gzip-c-64k` | `gzip-c-1m` | `gzip-c-16m` |
| --- | --- | --- | --- | --- |
| `process_startup` | 4.289 | 5.924 | 6.100 | 6.294 |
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

## 4. The startup field does not close

`process_startup_ns` is computed from `/proc/self/stat` field 22 (start time in clock ticks) against
`CLOCK_BOOTTIME` (`crates/tracejit-core/src/lib.rs`, `process_startup_ns`). The kernel reports that
start time in `_SC_CLK_TCK` ticks, which is 10 ms here, so the field carries up to one tick of
error. It exceeds the externally measured hit wall on `true` (4.289 > 2.922 ms), `gzip-c-64k`
(5.924 > 3.115 ms) and `gzip-c-1m` (6.100 > 4.693 ms). The phase record therefore cannot be summed
against an external wall at this scale, and the accounted total is larger than the wall
(`U/H` = −101.5 %, −149.2 %, −96.2 %, −2.6 %).

**Post-hoc, not a frozen test:** removing `process_startup_ns` leaves a residual of 1.323 ms
(45.3 %), 1.278 ms (41.0 %), 1.585 ms (33.8 %) and 5.524 ms (18.7 %) of the hit wall. That residual
is the process startup the field cannot measure — loader, CLI init and the supervisor's own setup —
and it is the largest single block of a small hit. This recomputation was not in the protocol; it is
reported because the frozen test failed for a measurement reason, not an engine reason.

**What depends on the field, and what does not.** The reported fixed total and its share, the H2
evidence number and the §6 sentence about the fixed block depend on the field and are upper bounds.
`D`, `C`, `H`, `H/D`, every break-even number, the delivery shares and milliseconds, the H1 and H3
verdicts and the `U/H` values do not depend on it. H2's verdict survives on the number that is not
affected: the fixed block without the startup field is 0.527 ms, still 1.31× the 0.401 ms native run.

## 5. Hypothesis verdicts

| id | verdict | evidence |
| --- | --- | --- |
| H1 delivery dominates a hit | **rejected** | delivery/H > 0.5 on 1 of 3 output workloads (`gzip-c-16m` 52.9 %); 27.9 % and 36.0 % on the other two |
| H2 fixed cost exceeds the tiny native run | **accepted** | `true`: fixed without the startup field 0.527 ms against native 0.401 ms (the reported total with the field is 4.817 ms, an upper bound); the hit is 7.28× the native run |
| H3 the phase record accounts for the hit wall | **rejected** | the startup field exceeds the wall on 3 of 4 workloads; only `gzip-c-16m` closes (2.6 %) |
| H4 (frozen) the decomposition explains the break-even | **holds by construction** | the sign of `D − H` and the break-even computed from `D`, `C`, `H` are the same numbers the table prints; the frozen wording calls this a consistency check, not evidence |
| Not a frozen hypothesis: break-even stability across the ten warm samples | **rejected** | `gzip-c-1m` gives 2 on the first warm sample and 1 on the other nine. `analyze.py` has computed this variant since the freeze, so the frozen H4 above was never exercised by the script; the `H4_break_even_consistent_across_samples` key in `evidence/analysis.json` is the variant, not the frozen H4 |

## 6. What this establishes, and what it does not

Established on this host, in this session:

- A hit on a command whose native run is cheaper than the hit is a net loss: `true` and `gzip -c`
  at 64 KiB never break even, because `H > D`.
- In every admitted workload the input and the output grow together, so these rows cannot say
  whether input or output size drives the crossover. At 1 MiB and 16 MiB the break-even is 1 on the
  median (one of ten 1 MiB hits gives 2), and on the one 16 MiB workload admitted delivery (stdio
  replay 10.0 ms, presentation 7.4 ms, guard validation 5.6 ms) is more than half of the hit.
- The reported fixed total is 4.8–6.9 ms and is an upper bound; excluding the startup field the
  fixed block is 0.53–0.61 ms (18.0 / 17.2 / 11.8 / 2.1 %). The residual the phase record cannot
  attribute is 1.3–1.6 ms on the small workloads and 5.5 ms at 16 MiB, and it is several times the
  native cost of a trivial command.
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
```

The harness writes its scratch directories under `.scratch-econ/` on the workspace filesystem and
removes them at the end. `/tmp` is overlayfs here and the engine refuses file outputs there.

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
