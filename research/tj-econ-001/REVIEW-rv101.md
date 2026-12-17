# RV101 — independent review of TJ-ECON-001 (PR #101)

| item | value |
| --- | --- |
| Review head | `9afbf989b183aa26e7d83874cd7f09c5c78c0379` |
| Base (branch point) | `082cc980f2c5b3e8840a7f6a1176cb06ec8552ff` |
| Base (`origin/main` at review) | `b8ea79c236f48a5f280fdb55429f22ee3e86b259` (four merges ahead) |
| Reviewer | independent review; did not run TJ-ECON-001 |
| Work done | re-ran `analyze.py` on the committed `evidence/raw.json`; recomputed every median, share and break-even from the raw rows; diffed protocol and harness between `90d69c0` and `9afbf98`; read `crates/tracejit-core/src/lib.rs` |
| Spend | zero. No paid API, no network target, no experiment re-run |

**Verdict for `9afbf98`: ACCEPT WITH CHANGES.** The measurements reproduce exactly, the admission
refusals are rule-based, and the defect in the startup field is disclosed honestly. Seven claims or
labels are not supported as written; all seven are text or label fixes and none needs a new run.
They are listed as B1–B7 in §8.

Correction to the review brief: `origin/main` is `b8ea79c`, four merges ahead of the branch point
(PRs #94, #95, #96 and the internal merge `327c548`), not one merge ahead. The delta is 19 files:
`research/tj-admit-001/REPORT.md`, `research/tj-admit-002/*`, `research/tj-cost-001/*` and
`.github/workflows/tj-admit-002.yml` — wider than "only `research/tj-cost-001/`". None of those
files is touched by this branch, so the merge is conflict-free, but the branch should merge `main`
before its record is treated as current: `main` now carries two other cost records
(`research/tj-cost-001/`, `research/tj-admit-002/`) and TJ-ECON-001 does not refer to either.

---

## 1. Determinism — HOLDS

`python3 research/tj-econ-001/analyze.py --raw research/tj-econ-001/evidence/raw.json --out …`
at head (script sha256 `edbb3c48…eed55`, matching `REPORT.md`) wrote a record that is
**byte-identical** to the committed `evidence/analysis.json`. The committed record is the output of
the committed script on the committed rows.

I then recomputed independently from `evidence/raw.json`, without the script:

- `D`, `C`, `H`, `H/D`, break-even, delivery share and fixed share: all match `REPORT.md` §1 at the
  printed precision for all four admitted workloads.
- All 15 phase medians × 4 workloads: all 60 cells match `REPORT.md` §2.
- `U/H` = −101.5 %, −149.2 %, −96.2 %, −2.6 % and the residual 1.323 / 1.278 / 1.585 / 5.524 ms
  (45.3 / 41.0 / 33.8 / 18.7 %): all match §4.
- Per-sample break-even `gzip-c-1m` = `[2, 1, 1, 1, 1, 1, 1, 1, 1, 1]`: matches §5 H4.
- Row counts: 168 timing rows, 8 census rows, 10 native and 10 warm per workload: match.
- `A1`'s pilot figures: `present` 579.714 ms of a 633.151 ms hit, `runtime_ns` 16.131 ms, decision
  `Reused`. All match the amendment's 579.7 / 633.2 / 16.1 ms.

**One number does not hold as worded.** `REPORT.md` §1 says the delivery share is "26–36 %" "at
64 KiB and 1 MiB". The 26.4 % is `/bin/true`. At 64 KiB it is 27.9 % and at 1 MiB it is 36.0 %, so
the sentence attributes a `/bin/true` row to the 64 KiB workload. See B6.

## 2. The admission rule — HOLDS

The rule frozen in `PROTOCOL.md` §4 is three conditions: every warm run reports
`cache_decision = Reused`; every warm run's stdout bytes, exit status and output-file bytes equal
the native arm's; every warm run writes a phase file.

Refusals, checked from the rows and not from the analysis:

| workload | census warm decision | any `cache HIT` in 11 traced runs | any phase file | recorded reason |
| --- | --- | --- | --- | --- |
| `gzip-k-1m` | Ineligible | no | no | `process read randomness via getrandom` |
| `wc-1m` | Ineligible | no | no | `unmodeled successful syscall 5: descriptor metadata on fd 1 has no private named object` |
| `cat-1m` | Ineligible | no | no | same |
| `sed-1m` | Ineligible | no | no | same |

Each refusal fails conditions 1 and 3, and the reasons are the engine's own strings, recorded in
`raw.json`. The refusal of three workloads for one shared reason is a finding about the engine, not a
study defect, and §3 of the report states it as such.

Admitted workloads: checked directly from the rows, `true`, `gzip-c-64k`, `gzip-c-1m` and
`gzip-c-16m` each report `hit` on 10 of 10 warm runs, carry a phase record on 10 of 10, have an
identical native stdout digest set and exit set over 10 native runs, and match the native digests.
No admitted workload breaks the rule.

Two scope limits on the rule as applied, both disclosed in the report and both worth keeping in
view:

- Condition 1 is evaluated on the **census** run, which is a different run from the ten timed warm
  runs. The timed runs are gated on the `cache HIT` stderr line instead. `A1` says "the gates … are
  the frozen ones", which is not accurate: the observable for condition 1 changed. See B5.
- Condition 2's output-file clause is never exercised by an admitted row, because all four admitted
  workloads write stdout only. Hence `cas_restore` is 0 by construction and the delivery bucket is
  guard validation + stdio replay only. §2 of the report states this.

## 3. The protocol freeze — DOES NOT HOLD AS STATED

Protocol text: **holds.** `git diff 90d69c0 9afbf98 -- research/tj-econ-001/PROTOCOL.md` shows only
the addition of §9 A1. §§1–8 are unchanged. Blob sha256 frozen `148fdee9…e58e18`, at head
`c8270db0…c40fed`, both as `REPORT.md` states.

Harness: **the harness that produced the evidence was never committed before the run.**

- `measure.py` changed by 131 lines and `analyze.py` by 33 lines between `90d69c0` and `9afbf98`.
- The frozen `measure.py` runs the timed arm with `--json` and records `decision`; it cannot produce
  the committed rows' `hit` field or the `census` array. The frozen `analyze.py` reads
  `row["decision"]` for condition 1. So the committed evidence **cannot** have been produced by the
  frozen harness.
- Both scripts and the evidence land in the **same commit**, `9afbf98`. The amended harness has no
  commit of its own before the measurement.
- Commit metadata is consistent with A1's chronology but cannot prove it: freeze `90d69c0` at
  20:28:06Z, measurement at 20:30:40Z, result commit `9afbf98` at 20:32:00Z. The amended harness
  existed only in an uncommitted working tree at measurement time.
- The pilot evidence supports the amendment: `evidence/pilot-raw.json` has 168 rows, 0 of 8
  workloads admitted, `warm stdout differs from native stdout` on every output workload, and
  `pilot-analysis.json` has no `amendment` key, so it was produced by the frozen script.

So "the protocol was frozen at `90d69c0` before the study run" is true of the **protocol text**, and
that is what the report's status line says. The stronger reading — that the frozen commit plus its
harness is what ran — is false, and no committed boundary shows the amended harness predating the
numbers. `A1`'s closing sentence "No rule in §1–§8 changes: the unit, the workloads, the gates, the
quantities and the hypotheses are the frozen ones" overstates in one place: the gate observable
changed (B5). See B4.

## 4. The hit-cost split — NUMBERS HOLD, TWO STATEMENTS DO NOT

Reproduced from the raw rows:

| workload | hit | delivery | delivery/hit | fixed (as defined) | fixed/hit | fixed minus `process_startup` | /hit | residual | /hit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `true` | 2.922 ms | 0.770 ms | 26.4 % | 4.817 ms | 164.8 % | 0.527 ms | 18.0 % | 1.323 ms | 45.3 % |
| `gzip-c-64k` | 3.115 ms | 0.868 ms | 27.9 % | 6.459 ms | 207.4 % | 0.535 ms | 17.2 % | 1.278 ms | 41.0 % |
| `gzip-c-1m` | 4.693 ms | 1.692 ms | 36.0 % | 6.653 ms | 141.8 % | 0.553 ms | 11.8 % | 1.585 ms | 33.8 % |
| `gzip-c-16m` | 29.484 ms | 15.585 ms | 52.9 % | 6.900 ms | 23.4 % | 0.606 ms | 2.1 % | 5.524 ms | 18.7 % |

The split follows from the rows as computed. The delivery numbers are sound and do not depend on the
defective startup field. The fixed block as reported does, and it is an **upper** bound, not a lower
bound (B1). The residual column is the post-hoc recomputation the report labels as such.

Stated as a general law rather than as a measurement on these workloads:

- `REPORT.md` §1: "Delivery dominates only at 16 MiB (52.9 % of the hit)". One workload per size, so
  "only at 16 MiB" is a law inferred from a single 16 MiB row. It should be "on the one 16 MiB
  workload admitted".
- `REPORT.md` §6: "The crossover is the output size, not the input size". **Not supported by these
  rows.** Every admitted workload's output grows with its input (`gzip -c` at 64 KiB, 1 MiB and
  16 MiB), and the one workload with no output (`/bin/true`) is also the one with no input. No row
  holds input size fixed while varying output size, or the reverse. The rows support "the crossover
  follows the work size" and nothing about which of input or output drives it. See B3.

## 5. The break-even claim — HOLDS, WITH TWO WORDING FIXES

Recomputed with the repository's definition:

| workload | `D` | `C` | `H` | `D − H` | `ceil((C−D)/(D−H))` | reported |
| --- | --- | --- | --- | --- | --- | --- |
| `true` | 0.401 ms | 47.560 ms | 2.922 ms | negative | never | never |
| `gzip-c-64k` | 2.205 ms | 34.148 ms | 3.115 ms | negative | never | never |
| `gzip-c-1m` | 30.942 ms | 54.312 ms | 4.693 ms | 26.249 | 1 | 1 |
| `gzip-c-16m` | 519.009 ms | 536.160 ms | 29.484 ms | 489.525 | 1 | 1 |

"Never at 64 KiB or `/bin/true`" and "1 at 1 MiB and 16 MiB" are exactly what the rows give. "One
run in ten flipping 1 to 2" is exactly `break_even_per_sample = [2, 1, …]` with the 2 on warm index
0 of `gzip-c-1m`.

The claim does not exceed the rows on the numbers. Two wording problems:

- The H4 row in §5 grades "break-even is consistent across hit samples". Frozen H4 in
  `PROTOCOL.md` §6 is "the decomposition explains the break-even: the sign of `D - H` and the
  predicted break-even agree with the same quantities computed from `D`, `C`, `H` alone". These are
  different questions, and `analyze.py` has computed the sample-stability version since the freeze
  (`git show 90d69c0:…/analyze.py`, lines 160–163). So the frozen H4 was never graded; a variant was
  graded and reported under the frozen identifier. See B2.
- §6's "at 1 MiB and 16 MiB the break-even is 1" should carry the §5 caveat inline: on the median,
  with one of ten 1 MiB hits giving 2. See B7.

## 6. The disclosed defect — MOSTLY DISCLOSED, AND IT INVALIDATES THREE DERIVED NUMBERS

The mechanism is as described and I confirmed it in the tree.
`crates/tracejit-core/src/lib.rs:317` `process_startup_ns()` reads `/proc/self/stat` field 22, scales
the start time by `sysconf(_SC_CLK_TCK)` and subtracts it from `CLOCK_BOOTTIME`. On a 10 ms tick the
start time is truncated, so the computed elapsed time is biased **upward** by a value in [0, one
tick). The report states the cause, the quantisation, the three workloads where the field exceeds the
whole hit wall (4.289 > 2.922, 5.924 > 3.115, 6.100 > 4.693) and the post-hoc residual. That
disclosure is honest and the residual recomputation is labelled "not a frozen test".

But one consequence is drawn in the wrong direction, and three derived numbers inherit it:

1. **`REPORT.md` §1: "read it as 'the fixed block is at least the whole hit'".** The bias is upward,
   so the reported fixed total is an **upper** bound. Excluding the field, the fixed block is
   0.527 / 0.535 / 0.553 / 0.606 ms, which is **18.0 / 17.2 / 11.8 / 2.1 %** of the hit — not
   "at least the whole hit". What the arithmetic supports is "the reported fixed total is an upper
   bound that can exceed the whole hit".
2. **§5 H2 evidence: "fixed 4.817 ms against native 0.401 ms".** The 4.817 ms is the inflated total.
   The verdict survives on the number that is not affected: the fixed block without the startup
   field is 0.527 ms, still 1.31× the 0.401 ms native run. The verdict is right; the cited number is
   invalid.
3. **§6: "The fixed block is 4.8–6.9 ms as the engine reports it".** Naming the reported total "the
   fixed block" repeats the same error. The hedge "as the engine reports it" needs to become "is an
   upper bound and is not a measurement of fixed cost".

What the defect does **not** invalidate, because these quantities come from the external wall clock
or from phases other than the startup field:

- `D`, `C`, `H`, `H/D`, and every break-even number, including the 1-to-2 flip.
- The delivery shares 26.4 / 27.9 / 36.0 / 52.9 %, the delivery millisecond values, and the H1
  rejection.
- The H3 rejection and the `U/H` values, which are reported as evidence **of** the defect.
- The claim `H > D` on `true` and `gzip-c-64k`.

One remaining tension: §1's answer sentence "The hit path is a **fixed supervisor cost** on small
workloads" is now supported only by the post-hoc residual (45.3 / 41.0 / 33.8 / 18.7 %), because the
`fixed share` column it rests on is the inflated one. The claim can stand, but it must cite the
residual. See B1 and B3.

## 7. Scope honesty — HOLDS, with one provenance caveat

- No cross-machine claim: unit is "one invocation, wall clock, nanoseconds, on this host"; §6's
  first "Not established" bullet rules out another host, kernel, libc or CPU. `PROJECT_STATE.md`
  repeats the one-host framing. Holds.
- No claim about refused workloads: the four refusals are reported with their engine reasons and
  excluded; §6 limits the established list to what was admitted. The sentence "Eligibility is
  narrower than 'benign local workload': only `/bin/true` and `gzip -c` were admitted" is scoped by
  §1's "Eight benign local workloads" and by the table. Acceptable.
- No product code change: `git diff --name-only 082cc98 9afbf98` lists only
  `research/tj-econ-001/*` and `PROJECT_STATE.md`. No admission rule, threshold, guard, classifier
  or default is touched. Holds.
- Zero spend: `measure.py` starts no network client, every input is generated locally from the fixed
  LCG seed, no paid API appears anywhere in the study. Holds.
- Provenance caveat: `raw.json` records the binary as
  `/workspace/chats/99630da511be4748e3fa8f39/target/release/tracejit`, sha256
  `81e060ec…7baa19` (matching `REPORT.md`), i.e. a different checkout, and it records no build
  commit. "Built from this base" cannot be checked from the record. Suggest recording the build
  tree's `git rev-parse HEAD` and a `--version` line in `raw.json`. Not a blocker for the claims
  made, because the evidence does not depend on which commit built the binary — but it is the one
  link in the chain a reader cannot verify. See B7.

---

## 8. Required changes

Every item is a text or label change. None needs a new measurement. I did not edit the author's
files.

**B1 — blocker, `REPORT.md` §1 note and §6.** The reading of the >100 % figures has the wrong
direction. Remove "read it as 'the fixed block is at least the whole hit', not as a share" and
replace it with: "the reported fixed total is an upper bound on fixed cost, because the startup
field is biased up by up to one tick; excluding that field the fixed block is 18.0 / 17.2 / 11.8 /
2.1 % of the hit, and the largest small-workload block is the 45.3 % residual." In §6 change "The
fixed block is 4.8–6.9 ms as the engine reports it" to "The reported fixed total is 4.8–6.9 ms and
is an upper bound; excluding the startup field the fixed block is 0.53–0.61 ms".

**B2 — blocker, `REPORT.md` §5 H4 row.** The row grades a different test from frozen H4. Either
grade the frozen H4 (sign of `D−H` versus the predicted break-even, which is a consistency check by
its own wording) and report the sample-stability test as an extra observation, or keep the row and
say plainly that `analyze.py` has implemented a variant since the freeze and that frozen H4 was
therefore not exercised. Do not present the variant under the frozen identifier.

**B3 — blocker, `REPORT.md` §1 and §6, and `PROJECT_STATE.md`.** Delete "The crossover is the output
size, not the input size". Replace with: "In every admitted workload the input and the output grow
together, so these rows cannot say whether input or output size drives the crossover." Also soften
"Delivery dominates only at 16 MiB" to "on the one 16 MiB workload admitted, delivery dominates".

**B4 — blocker, `REPORT.md` status line, and `PROJECT_STATE.md`.** Add one sentence: the harness that
produced `evidence/raw.json` is the version committed in `9afbf98`, not the version in the freeze
commit, and its amended form has no commit of its own before the measurement; the pilot in
`evidence/pilot-raw.json` is the only committed support for A1's chronology. Keep "the protocol
[text] was frozen at `90d69c0`"; do not claim the frozen harness ran.

**B5 — blocker, `PROTOCOL.md` §9 A1.** "the gates … are the frozen ones" is not accurate. Add: gate 1
is now evaluated on the census run and on the `cache HIT` stderr line of each timed warm run, not on
`cache_decision` from the timed runs themselves.

**B6 — non-blocking, `REPORT.md` §1 and `PROJECT_STATE.md`.** "at 64 KiB and 1 MiB it is 26–36 %":
the 26.4 % is `/bin/true`. Use "26.4–36.0 % across the three smaller admitted workloads (27.9 % at
64 KiB, 36.0 % at 1 MiB)".

**B7 — non-blocking, `REPORT.md` §6 and `evidence/raw.json`.** Add the 1-to-2 caveat where the
break-even is first claimed, not only in §5. Record the build commit of the measured binary.

## 9. What this review did not do

- Did not re-run the experiment, the harness or the workloads. All numbers here are recomputed from
  the committed `evidence/raw.json`, `evidence/pilot-raw.json` and their analysis records.
- Did not rebuild the binary, so the binary's provenance from `082cc98` is unchecked (B7).
- Did not test the engine's admission behaviour, the `fd 1` refusal probe in §3, or whether
  `cache HIT` in stderr is equivalent to `cache_decision = Reused`. The report's §3 probe is
  labelled a probe and not a measured row, and is taken as reported.
- Did not review `PROJECT_STATE.md` beyond the added TJ-ECON-001 block.
- Did not compare TJ-ECON-001 with `research/tj-cost-001/` or `research/tj-admit-002/`, both of which
  are now on `main`. Worth one line from the author on whether the three records agree about the
  usability of the startup field, since TJ-ECON-001 calls it unusable at this scale.
