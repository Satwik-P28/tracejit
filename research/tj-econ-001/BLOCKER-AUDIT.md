# TJ-ECON-001 blocker audit

Date: 2026-12-15. Branch: `research/tj-econ-001-blocker-audit`.

Audit only. No experiment measurement, benchmark, host qualification check or paid API was run.
Spend is zero. No measurement code, threshold, protocol or evidence was changed. This file is the
only addition.

Records checked:

- `research/tj-econ-001/REPORT.md`, `PROTOCOL.md`, `analyze.py`, `measure.py` and `evidence/*` at
  `9afbf989b183aa26e7d83874cd7f09c5c78c0379` (the reviewed head) and at `58ed672` (current
  `research/tj-econ-001-cost-decomposition`).
- `research/tj-econ-001/DISK-RECOVERY.md` at `7eabb216fb4500903d6c3f6b485cca74b35eda95`
  (draft PR #110).
- `crates/tracejit-core/src/lib.rs` and `crates/tracejit-cli/src/main.rs`; git history and the
  TJ-E001 freeze branch `origin/research/tj-e001-eligibility-weighted-economics` at `6eaccdd`.

## Summary

| point | finding |
| --- | --- |
| 1. Stopped command | **UNVERIFIED.** No command, exit status or diagnostic output is retained. |
| 2. Container attribution | The current filesystem has 6.91 GiB free and matches the recovery measurement. The claim that the earlier 1.8 GB restriction was in a different container rests on the recovery record alone; the earlier container is not identified in retained material. |
| 3. Startup defect | It invalidates the `process_startup` phase, the fixed total that includes it, `U/H`, and the H2 evidence number. The wall-clock, delivery, admission, break-even, H1 and H4 results survive. The H2 and H3 verdicts survive on corrected numbers, but several sentences and the machine-readable `analysis.json` still carry the bad field. |
| 4. Reproducibility | The analysis is reproducible byte-for-byte from committed rows. Fresh engine runs, the failed stop, the measured binary and the true startup time are not reproducible from committed artifacts. |
| 5. Smallest correction | Exclude the tick-quantised startup field from all sums and report it separately, or measure the process boundary from outside with a monotonic clock. Re-measure any startup or fixed-including-startup claim; do not patch old rows. |

## 1. The exact command that stopped — UNVERIFIED

No retained file records the command that stopped, its exit status, or any diagnostic output. I
searched the repository and all local refs for a failed command, exit status, `ENOSPC`,
"No space left", disk-full text, or a stopped-run log. There is no such record.

The only retained statement is in `research/tj-econ-001/DISK-RECOVERY.md` §5:

> The earlier stop at about 1.8 GB free happened in a different environment. This environment has
> 6.91 GiB free and no build cache, so the condition is not present here.

That sentence is not a diagnostic. It gives no command, no exit status and no stderr or stdout.
The same record §2(c) says it kept `~/agent-output.log` (174,713 bytes), its own agent log, and
calls it "Not evidence". That file is outside the repository and was not examined.

**Result:** the exact command, exit status and retained diagnostic output do not exist in retained
material. The cause of the stop is **UNVERIFIED**. I do not infer a cause.

## 2. Did the original disk restriction belong to a different container?

**Confirmed:** the recovery measurement was taken on the filesystem that now holds the project. The
recovery record §1 reports `/dev/vdc` mounted at `/workspace` with size 8,350,298,112 bytes
(7.78 GiB), used 915,001,344 bytes (872 MiB) and available 7,418,519,552 bytes (6.91 GiB). A
read-only check in this container gives the same device, filesystem and size:
`/dev/vdc` ext4, size 8,350,298,112 bytes, used 914,817,024 bytes (872.4 MiB), available
7,418,703,872 bytes (6.91 GiB). The difference is 184,320 bytes. The 1.8 GB condition does not
exist on the filesystem that now holds the project.

**Not confirmed:** which container held the earlier stop. `evidence/raw.json` records the study
host node as `asprg6u3si` (measured 2026-12-14T20:30:40Z); the current node is `yd8t94ektc`. That
shows the study was not measured in the current container. It does not identify the container
where the stop happened. The recovery record records no hostname, container id or mount output
from the stopped run. Its statement "happened in a different environment" is the only attribution,
and no original artifact checks it.

**Result:** the current container does not have the 1.8 GB restriction. The attribution of the
earlier stop to a different container is consistent with the raw host node differing from the
current node, but it is **UNVERIFIED** as a fact about the stopped run.

## 3. Effect of the startup timing defect on the PR #101 conclusions

### The mechanism

`crates/tracejit-core/src/lib.rs:317` computes `process_startup_ns` from `/proc/self/stat` field
22 (start time in `_SC_CLK_TCK` ticks) and `CLOCK_BOOTTIME`. On this host `_SC_CLK_TCK` is 10 ms.
The integer tick start is floored, so the reported elapsed time is biased upward by 0 to one tick.
`crates/tracejit-cli/src/main.rs:241` samples it after logger setup. `analyze.py` then puts
`process_startup_ns` into `FIXED` and into `accounted = sum(all phases)`. So the field enters the
fixed total, the accounted total and `U/H`.

From the committed rows the median startup field is 4.289 / 5.924 / 6.100 / 6.294 ms against hit
walls 2.922 / 3.115 / 4.693 / 29.484 ms. It exceeds the wall on 3 of 4 workload medians and on
7/10, 7/10 and 6/10 individual warm runs (0/10 at 16 MiB).

### What does not survive

- The `process_startup` phase median as a measurement of startup cost. It is a tick-quantised
  upper bound, not an attribution. Its causes include loader, logger setup and tick error, and the
  record cannot separate them.
- The fixed total and fixed share that include startup: 4.817 ms (164.8 %), 6.459 ms (207.4 %),
  6.653 ms (141.8 %), 6.900 ms (23.4 %). They are upper bounds. At `9afbf98` the reading "the
  fixed block is at least the whole hit" has the sign wrong.
- The accounted total and the `U/H` values −101.5 %, −149.2 %, −96.2 %, −2.6 % as measurements of
  unaccounted cost. They include the bad field. **Correction to `58ed672`:** §4 there says the
  `U/H` values do not depend on the field. That is false: `unaccounted = hit - accounted` and
  `accounted` includes `process_startup_ns`.
- H2's cited evidence number 4.817 ms at `9afbf98`. It is the inflated total. The H2 verdict
  survives on the valid non-startup sum 0.527 ms, which is still 1.31× the 0.401 ms native run.
- At `9afbf98`, the §6 sentence "The fixed block is 4.8–6.9 ms as the engine reports it" as a
  measurement. The reported total is an upper bound; the non-startup fixed sum is 0.53–0.61 ms.
- The H3 evidence "only `gzip-c-16m` closes (2.6 %)". The −2.6 % is an overshoot caused by the
  inflated startup field, not closure. With the field excluded the residual is 18.7 % of the hit,
  above 10 %. The H3 verdict "rejected" survives, but that row does not.
- The attribution of the residual to "the process startup the field cannot measure — loader, CLI
  init and the supervisor's own setup". The residual is a valid remainder, but it is one block of
  true startup, loader, exit and phase-boundary gaps. The record cannot split it.
- The phrase "fixed supervisor block" as a measured phase attribution. The residual supports a
  large unattributed cost on small hits; it does not assign that cost to a supervisor phase.
- `evidence/analysis.json` as a clean machine-readable result. It still contains `fixed_ns`
  (4,816,672 ns for `true`), `fixed_fraction`, `accounted_ns`, `unaccounted_ns`,
  `unaccounted_fraction` and H2 `fixed_ns`, all computed with the bad field. `analyze.py` is
  unchanged at `58ed672`, so the script still emits those values even where the report text was
  corrected.

### What survives

- `D`, `C`, `H`, `H/D`, every break-even number including the per-sample 1-to-2 flip on
  `gzip-c-1m`. These come from the external wall clock and are independent of the field.
- The admission result: four workloads admitted with `Reused`, four refused with the recorded
  engine reasons. The rule and the census decisions do not use the startup field.
- All delivery phases and shares: 26.4 / 27.9 / 36.0 / 52.9 %; `guard_validation`, `guard_recheck`,
  `cas_restore`, `stdio_replay` and `present` values. They are measured by `Instant` deltas, not by
  the `/proc` start time. H1's rejection survives.
- Every other phase median except `process_startup`.
- The post-hoc residual 1.323 / 1.278 / 1.585 / 5.524 ms = 45.3 / 41.0 / 33.8 / 18.7 % is
  reproducible from `H` minus all non-startup phase medians. It does not use the bad field. It is
  a combined residual, not a startup measurement.
- The non-startup fixed sum 0.527 / 0.535 / 0.553 / 0.606 ms = 18.0 / 17.2 / 11.8 / 2.1 % is
  valid for those phases. It is a lower bound on a full fixed block because it excludes true
  startup.
- The H2 verdict "accepted" survives on 0.527 ms > 0.401 ms (1.31×), and the H3 verdict
  "rejected" survives because the corrected residual is 18.7–45.3 %, all above 10 %.
- Frozen H4 (sign of `D - H` equals the break-even from `D`, `C`, `H`) holds by construction.
  The sample-stability variant and its rejection are unaffected.
- Provenance scope, one-host/session scope, zero spend and the absence of product changes are
  unaffected by this defect. The binary build commit caveat remains.

At `58ed672` the report text already corrects the fixed-total direction, H2's number, the output-size
claim, H4 and the harness provenance. The defect itself, the startup phase row, `analysis.json`,
the `U/H` sentence and the H3 "closes" row remain as above.

## 4. What remains reproducible from committed artifacts

### Reproducible without new measurement (verified)

- `python3 research/tj-econ-001/analyze.py --raw research/tj-econ-001/evidence/raw.json --out
  <tmp>` produced a file byte-identical to the committed `evidence/analysis.json` (`cmp` exit 0).
  The hashes match `REPORT.md`: `analyze.py` sha256 `edbb3c48…eed55`, `measure.py`
  `48da251a…7041b9`. The evidence hashes are `raw.json` `c606e1de…6243` and `analysis.json`
  `c45c90ea…5db8`.
- Independent arithmetic from `evidence/raw.json` matches every headline: `D`, `C`, `H`, `H/D`,
  break-even, delivery ms and shares, fixed-including-startup and fixed-excluding-startup,
  residual, `U/H`, all phase medians and per-sample break-even. The startup-versus-wall defect is
  visible in the same rows (3 of 4 medians and 7/10, 7/10, 6/10 warm runs).
- The 60 phase-median cells, the admission/refusal table, and the census decisions and reasons
  are recomputable from `raw.json`.
- The pilot record is reproducible: `pilot-raw.json` has 168 rows, 0 of 8 admitted in
  `pilot-analysis.json`, and the `gzip-c-16m` warm sample index 1 gives wall 633.151 ms, present
  579.714 ms and `runtime_ns` 16.131 ms, matching A1's 579.7 / 633.2 / 16.1 ms.
- Frozen H4 consistency is computable from `D`, `C`, `H` in the table. The committed script grades
  the sample-stability variant, not frozen H4.
- Git history checks are local and repeatable: `PROTOCOL.md` §§1–8 are unchanged from `90d69c0`
  to `9afbf98` (only §9 A1 is added); `measure.py` changes by 131 lines and `analyze.py` by 33;
  the frozen scripts cannot produce the committed rows' `hit`/`census` fields; the result and the
  amended harness are in the same commit `9afbf98`.
- The defect mechanism is repeatable by reading `process_startup_ns()` and the committed rows.

### Not reproducible from committed artifacts

- Any fresh engine run, admission check or measurement. The measured binary is not committed.
  `raw.json` records only its path `/workspace/chats/99630da511be4748e3fa8f39/target/release/tracejit`
  and sha256 `81e060ec…7baa19`, and records no build commit. The current checkout has no `target/`,
  and `DISK-RECOVERY.md` §2(c) records no `target/` in that checkout. A rebuild and run would be a
  new measurement and is out of scope for this audit.
- Exact re-execution of the wall-clock samples. They belong to the recorded host node
  `asprg6u3si` and session; the current node is `yd8t94ektc`.
- The failed stop command, exit status and diagnostic. They are not retained.
- The true process startup time and a corrected fixed total from the old rows. The fractional tick
  of each run is lost in `/proc/self/stat`; old rows cannot be de-quantised.
- The frozen harness output. The scripts at `90d69c0` use `--json` and record `decision`; the
  committed rows have `hit` and `census` and were produced by the version committed with the
  evidence at `9afbf98`. No commit shows the amended harness before the measurement.
- The §3 `fd 1` refusal probe and fresh admission behaviour beyond the recorded strings.
- Frozen H4 as a script verdict. It can be computed by hand from `D`, `C`, `H`, but
  `analyze.py` emits only the sample-stability key `H4_break_even_consistent_across_samples`.
- Any claim about another host, kernel, libc or CPU.

## 5. Smallest correction for a future experiment

**Phase accounting (smallest change, no new capture code required):**

- Remove `process_startup_ns` from `FIXED` and from `accounted` in `analyze.py` and from the
  future protocol definition. Define `fixed` as
  `cli_parse + cache_prepare + sqlite_open + sqlite_schema + lookup_key + sqlite_query`.
- Report `process_startup_ns` separately, with its tick bound (up to one `_SC_CLK_TCK` tick, 10 ms
  here), and never add it to any sum.
- Define `residual = H - sum(non-startup phases)`. Label it as one block that includes true
  startup, loader, exit and gaps. Do not call it "startup" or "fixed" alone.
- Change the future H2/H3 definitions to use the non-startup sum and the residual, or mark them as
  ungradable with this field. The repository already uses this convention in
  `benchmarks/harness/break_even.py` (`process_startup_ns` is reported separately and "is not
  added into `accounted_ns`") and in `benchmarks/realworld_v2/runner.py`.

**Timing capture (if startup itself must be measured):**

- Do not use `/proc/self/stat` field 22 as a summable phase. It cannot resolve below one tick.
- To attribute the pre-entry interval, take a monotonic timestamp (`CLOCK_MONOTONIC`) in the
  harness before spawn and record an early in-process timestamp at the first instrumented entry
  (before logger setup). The difference measures launch/loader/entry up to first instruction; label
  that it includes harness spawn overhead and is not pure loader time.
- Alternatively remove the startup phase from the engine record and leave process startup inside
  the residual. Do not present a tick-quantised value as a measured phase.

**Re-measure rather than reuse:**

- Must be re-measured for any startup or fixed-including-startup claim: every value computed from
  `process_startup_ns`, including the fixed total, fixed share, `accounted_ns`, `unaccounted_ns`,
  `U/H`, H3's closure row and H2's 4.817 ms evidence. Old rows cannot be patched because each
  run's tick floor is lost.
- If the capture or instrumentation changes, re-run the hit phase samples in a new session. Do
  not mix new phase samples with the old session as one-session evidence.
- Can be reused as the existing one-session result, after accounting excludes the startup field:
  `D`, `C`, `H`, `H/D`, break-even and its per-sample flip, delivery phases and shares, admission
  decisions and refusal reasons, the residual `H` minus non-startup phases, H1's rejection, frozen
  H4 consistency, and the pilot record. H2's verdict can be restated from the existing non-startup
  sum (0.527 ms > 0.401 ms) as post-hoc evidence, but not under the frozen definition that
  included startup.

## 6. Scope limits of this audit

- No experiment, benchmark, host qualification check or paid API was run.
- No measurement code, threshold, protocol or evidence file was edited.
- The original failure and the stopped container's identity remain UNVERIFIED.
- The measured binary's build provenance remains unverifiable from committed artifacts.
