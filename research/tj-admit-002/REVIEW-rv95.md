# Review rv95 — TJ-ADMIT-002 (PR #95)

Independent review. I did not build this work. Every number below was recomputed from the committed
evidence, the frozen analyser and the raw per-invocation samples, not taken from the report.

| item | value |
| --- | --- |
| Head reviewed | `fbf71209eb3a01e15619e72af4e297d97ef6c308` |
| Base | `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3` |
| PR | #95, draft, open, not merged |
| Commits | 5 |
| Files | 10 added, 0 changed, 0 deleted |
| Product code | none (no file under `crates/`, `scripts/` or `docs/`) |

## 0. Read-back of the head through the GitHub API

`GET /repos/Satwik-P28/tracejit/pulls/95` returns `head.sha =
fbf71209eb3a01e15619e72af4e297d97ef6c308`, `base.sha =
c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3`, `draft: true`, `state: open`, `commits: 5`,
`changed_files: 10`, `additions: 19830`, `deletions: 0`. The commit list, in order:

1. `623f4e4172b18b4b2b7d0582c3509737ccd9478e` 2026-12-14T07:15:29Z — Freeze the TJ-ADMIT-002
   cross-host protocol and its measurement harness
2. `8c2dc9bf25c31c0a2b7af4abc802fc6aec3354b2` 2026-12-14T07:15:34Z — Add the TJ-ADMIT-002
   measurement workflow for two CI hosts
3. `deacbb16a6e8105141f09f743a9960f2ad34ab88` 2026-12-14T07:22:46Z — Record the TJ-ADMIT-002
   three-host result
4. `da5dce0227f4081e78d0cfaae315f3eb665a5070` 2026-12-14T07:22:52Z — Add the product-unit mode to
   the TJ-ADMIT-002 analyzer
5. `fbf71209eb3a01e15619e72af4e297d97ef6c308` 2026-12-14T07:23:08Z — Run the TJ-ADMIT-002
   measurement on dispatch only

The file list is `.github/workflows/tj-admit-002.yml`, `research/tj-admit-002/PROTOCOL.md`,
`REPORT.md`, `analyze.py`, `measure_host.py`, and `evidence/{analysis-runtime.json, analysis.json,
host-a.json, host-b.json, host-c.json}`. The request named `research/tj-admit-002/analysis.json`;
there is no file at that path. The artefact is `research/tj-admit-002/evidence/analysis.json`, and
that is the file hashed below.

sha256 of the blob contents at the head (`git cat-file blob <head>:<path> | sha256sum`):

| file | blob | bytes | sha256 |
| --- | --- | --- | --- |
| `research/tj-admit-002/REPORT.md` | `b8a55377df68c13a2b72d9e0f156828004261024` | 16045 | `a5423b69e9be214722be85832b440ed6d21ff7a1d54d99ee7be4dabb113e6005` |
| `research/tj-admit-002/PROTOCOL.md` | `cb2541ede79a037d7a3da73f3187235e040b050b` | 11357 | `341dddf3131bf4dd4da9fc207bd7cde3b1e2301f5693e951757d436d3e0fcead` |
| `research/tj-admit-002/evidence/analysis.json` | `247f9a2d58fa9dcc516738d7e5fe017fbb581a3a` | 35376 | `4c414ff12fd4001add007c07a54d3d7b8d8485e89a10dd191080756223b6da5e` |

---

## Findings

### 1. NOTE — the head, the file list and the three blob hashes are as stated; one path is wrong

The head, commit count and file list above match the API response and `git ls-tree`. Every sha256 in
`REPORT.md` §8 for the five evidence files matches the blobs at the head
(`205dea6d…`, `79c5f4e6…`, `16d17c03…`, `4c414ff1…`, `e611251a…`). No action beyond fixing the path
in the request: the artefact lives under `evidence/`.

### 2. NOTE — protocol precedence holds; A1 is additive and is not used to rescue the verdict

`623f4e4172b18b4b2b7d0582c3509737ccd9478e` is an ancestor of `8c2dc9b`, which is an ancestor of the
head (`git rev-list --ancestry-path 623f4e41..fbf71209` = 4 commits, a straight line). The protocol
blob at `623f4e4` is `660b17d1f5f3b5de5e87b0e822e98ebc2789d720` and hashes to
`2ffd3781f0b3677a0e44bfc6fb60ac2e53be7741a4cdd02008571a82c88bed0c`, exactly as claimed. The blob is
unchanged at `8c2dc9b`, the commit the measurements record as their source.

The freeze-to-head diff is confined to `@@ -186,8 +186,14 @@` (§11). Named differences, exhaustively:

* `None.` is replaced by a paragraph headed **Pre-freeze mechanics**. The text is the same sentence
  the frozen file already carried under it, reflowed. No value changes.
* A new paragraph **A1, 2026-12-14, added after the primary wall-clock analysis was seen** is added.

No line in §1–§10 differs. A1 states it cannot upgrade the verdict and that the frozen §7 wall-clock
analysis stays primary; `REPORT.md` §6 labels the check "Post-hoc secondary check" and repeats that
the verdict stands. That is the correct handling.

Two limits on this evidence, not faults: the evidence JSON carries no timestamp, so "the protocol
predates the first measured run" rests on the recorded `git_commit` field (`8c2dc9b` on all three
files) and the commit graph, not on a clock; and A1 was committed in the **same commit** as the
result (`deacbb1`), so nothing independently dates the amendment before its own publication.

### 3. BLOCKER — `analysis.json` was not produced by the frozen analyser, and the change that produces it is not disclosed

The analyser was frozen at `623f4e4` (blob `802b638953f848bec13264fc06e7b17193929900`) and is
unchanged at `8c2dc9b` and at `deacbb1`, the commit that adds `evidence/analysis.json`. Running that
frozen analyser on the three committed evidence files does **not** reproduce the committed
`analysis.json`: 217 diff lines. It also disagrees with the report's headline count:

* frozen analyser: `same_sign_workloads: 1` — `ho-copy-2m` is `same_sign: true`
  (`host-a +32.13 %`, `host-b +0.59 %`, `host-c +5.75 %`);
* frozen analyser host-b `ho-copy-2m`: native 8.075 ms, always 103.830 ms, recalibrated 8.027 ms —
  reported as a **measurement**, because rows whose `always` arm never reused were not excluded;
* frozen analyser host-b `ho-writer-32m`: recalibrated 466.778 ms against native 142.971 ms,
  **−226.48 %**, a loss; host-b summary `local_wins: 1, local_losses: 1`;
* committed file: both rows are `not_measured`, host-b has 3 measured rows, `same_sign_workloads: 0`.

The committed file is produced only by the analyser committed at `da5dce0`, which adds the
`not_measured()` gate (and the `holdout_not_measured == 0` condition) and drops those rows. I
confirmed this: the head analyser regenerates `analysis.json` and `analysis-runtime.json`
byte-identically (0 diff lines each).

So at `deacbb1` the committed analysis was not the output of the analysis code committed beside it,
and the primary analysis was changed afterwards. `PROTOCOL.md` §11 A1 describes only the added
runtime unit; it does not say the primary analysis changed, and `REPORT.md` still describes the
results as coming from "one frozen protocol", "the same frozen script at the same frozen source".
The gate itself is *more* faithful to `PROTOCOL.md` §9 than the frozen code, but an undisclosed
post-run change to the primary analysis is not allowed by this protocol, and the frozen analyser's
output (`same_sign_workloads: 1`) is nowhere recorded.

Required: state in A1 that `analyze.py` also gained the not-measured exclusion after the run, record
the frozen analyser's own output, and say that the committed `analysis.json` is not reproducible
from the frozen analyser.

### 4. BLOCKER — the two simulated arms and the two measured arms are aggregated differently, so four reported "wins" are artefacts

`analyze.py` computes `native` and `always` with `real_totals()`, the **sum of the five raw
invocations** of each round, but builds the two simulated arms from medians (`D` = median of the five
direct samples, `C` = the cold sample, `H` = median of the four hit samples). The two are then
compared as percentages. A row where the rule refuses every trace performs **exactly the same five
direct runs** as native, so it must read 0.0 %. It does not:

| host | workload | decisions (recalibrated) | native | recalibrated | reported |
| --- | --- | --- | --- | --- | --- |
| host-a | `ho-copy-2m` | MEASURE, SKIPG2 ×4 | 10.076 ms (round sums 10.076 / 23.605 / 9.912) | 6.839 ms | **+32.13 %, "win"** |
| host-a | `ho-writer-32m` | MEASURE, SKIPG5 ×4 | 95.914 ms (round sums 95.914 / 171.322 / 85.061) | 82.915 ms | **+13.55 %, "win"** |
| host-a | `ho-digest-3m` | MEASURE, SKIPG5 ×4 | 19.886 ms | 18.185 ms | **+8.55 %, "win"** |
| host-c | `ho-copy-2m` | MEASURE, SKIPG2 ×4 | 5.256 ms | 4.954 ms | **+5.75 %, "win"** |

The differences are the outlier-inflated round sums on the native side. Under one aggregation —
`PROTOCOL.md` §5's own arm definitions, native = 5 D and always = C + 4 H — all four rows are 0.00 %
ties, and the traced rows become: host-a `ho-spin-250` **−7.42 % (loss)**, host-b `ho-spin-250`
+54.43 %, host-c `ho-spin-250` +55.52 %, host-c `ho-gzip-1m5` **−26.49 %**, host-c `ho-writer-32m`
**−115.87 %**. (A paired reading, where each refusal pays that invocation's own native sample, gives
host-a `ho-spin-250` **−8.85 %**.) The direction of the central verdict does not change, but:

* `REPORT.md` §3 "host-a … Verdicts: 3 wins, 0 losses" is wrong. host-a has **0 wins and 1 loss**
  under a like-for-like comparison, not 3 wins.
* `REPORT.md` §3 host-c "2 wins" reduces to 1 win and 2 losses.
* `REPORT.md` §4 and the PR body "host-a meets all three" (`PROTOCOL.md` §8 criterion 1) is wrong:
  host-a takes a **loss** on `ho-spin-250` under either consistent reading.
* `REPORT.md` §4's framing that the `ho-spin-250` loss is "0.7 %" is an artefact of the same mixing;
  the consistent figure is −7.4 % (§5 arms) or −8.9 % (paired).

Required: use one aggregation for all four arms in the wall-clock unit, restate §3/§4, and stop
describing no-trace rows as wins.

### 5. BLOCKER — criterion 3 was not evaluated with the frozen definition, and "0 of 5" is not the frozen count

`PROTOCOL.md` §8 defines the direction as "win" against "not win", with win ≤ 0.95 × native and loss
≥ 1.05 × native. `analyze.py::cross_host()` does not use that definition: it sets `same_sign` from
the sign of `saving_vs_native_pct`. The report repeats the code's count: "0 of 5 workloads keep the
same direction on all hosts. The requirement was 4 of 5."

Under the frozen definition and the §5 arms, the correct counts are:

* all three hosts: **2 of 5** — `ho-digest-3m` (tie, tie, tie) and `ho-gzip-1m5` (tie, tie, loss)
  agree;
* the two valid hosts (host-a, host-c, since §9 invalidates host-b): **4 of 5** — `ho-spin-250` is
  the only disagreement (`loss` vs `win`) — which **meets** criterion 3.

The verdict is still "does not reproduce", but only through criteria 1 and 2: host-a and host-c both
take a loss, and host-b measured 3 of 5 rows so it cannot satisfy "4 of 5". The report's stated
reason — 0 of 5 same direction, "the requirement was 4 of 5" — is not the frozen test and is not the
reason the criteria fail. The PR body repeats "0 of 5".

Required: report the frozen count (2 of 5 on all hosts, 4 of 5 on the two valid hosts), state that
criterion 3 is met on the valid hosts, and make the negative verdict rest on criterion 1.

### 6. BLOCKER — host-b's local ceilings are computed from a calibration row that never reused

`PROTOCOL.md` §1 and the report §1 say each host computes its ceilings from its own calibration rows.
The rows are present in the evidence, and `ceilings_from()` reproduces all three hosts' stated
ceilings exactly (host-a 27.535 / 127.211 / 3.188 ms; host-b 35.542 / 176.083 / 3.073 ms; host-c
9.453 / 24.970 / 2.686 ms). On host-b, however, the calibration row `cal-writer-8m` was
`Ineligible` in **all 15 invocations of all three rounds** (`permission completeness: output paths
{…/out.bin} but recorded filesystem obligations {}`). Its `H` of 35.542 ms is therefore the pooled
median of twelve *direct* executions, not a hit cost, and it is what sets host-b's hit ceiling. The
same host's failures list contains the six `cal-writer-8m` entries that prove it.

Without that row host-b's ceilings are **hit 6.663 ms, premium 21.747 ms, hit minimum 3.073 ms** —
the hit ceiling falls by 81 %. The report says only that "the C and H columns of the two output-file
rows" are non-reuse values, meaning the two holdout rows; it does not disclose that a calibration
row is broken or that host-b's ceiling is not a hit ceiling.

Required: disclose it, and either recompute host-b's ceilings without `cal-writer-8m` or extend
host-b's invalidity to its calibration.

### 7. BLOCKER — a frozen value is misstated: the borrowed hit minimum

`PROTOCOL.md` §4 (frozen text, unchanged by A1) gives the borrowed constants as "hit ceiling
35,606,000 ns, premium ceiling 29,560,000 ns, hit minimum 1,100,000 ns". The rule in
`research/tj-admit-001/admission_rule.py` has `HOST_HIT_MIN_NS = 919000.0`, and `analysis.json`
records `hit_min_ns: 919000.0`; `REPORT.md` §3 says "minimum 0.919 ms". The study used 919,000 ns,
which matches the shipped rule but not the frozen protocol.

This is not cosmetic. Re-running the simulation with the frozen 1,100,000 ns changes two host-a
decisions: `ho-copy-2m` moves from `SKIPG2` to `SKIPG5`, and `ho-writer-32m` moves from `SKIPG5` to
`BOOTSTRAP, HIT-ABANDON, SKIP-ABANDONED, SKIP-ABANDONED` — the writer row would then be a loss, not
a tie.

Required: correct §4 to 919,000 ns (an erratum in §11, since the freeze is immutable), or state
which constant was frozen and why the other was used.

### 8. BLOCKER — the documented reproduction does not reproduce the committed artefacts

`REPORT.md` §8 says `git checkout 8c2dc9b`, then run `analyze.py … --unit runtime`. The analyser at
`8c2dc9b` has no `--unit` option (argparse error) and no not-measured exclusion, so it cannot produce
`evidence/analysis-runtime.json` at all and produces different numbers for `analysis.json` (§3).
Only the analyser at `da5dce0` or later does: I ran the head `analyze.py` on the three evidence files
and got byte-identical `analysis.json` and `analysis-runtime.json`. `PROTOCOL.md` §10 and the report
also say the CI workflow "only measures" and builds "the frozen commit"; the workflow is
`on: workflow_dispatch` only, which is true, but it takes whatever ref is dispatched and does not pin
`8c2dc9b`, so the claim rests on the `git_commit` field in each evidence file.

Required: give reproduction commands at the analyser commit that actually produces the artefacts,
and note that the workflow does not pin the measured commit.

### 9. NOTE — the `ho-spin-250` explanation is supported in the simulation, overstated as written

Both numbers are in the evidence and are correct. host-a cold values are
215.639 / 115.912 / 441.258 ms, median **215.639 ms**; host-b cold values are
108.737 / 105.150 / 103.151 ms, median **105.150 ms**; the premiums are **123.45 ms**
(215.639 − 92.189) and **15.72 ms** (105.150 − 89.43). The branch is real: `simulate_local()` emits
`MEASURE, BOOTSTRAP, HIT-ABANDON, SKIP-ABANDONED, SKIP-ABANDONED`, and the abandonment comes from
`abandonment()` → `decide()` failing G5, reason "one reuse does not repay the measured premium with
the 25 % margin".

Two qualifications. It happens in **2 of 3 rounds**, not always: round 1 has a premium of 10.6 ms,
admits, and serves three hits. And it is a property of the **simulated** arm only: the measured
`--admission adaptive` binary on host-a shows `Skipped, Executed, Reused, Reused, Reused` in every
round and takes **+40.17 %** on that row. So "the record is abandoned after one hit" is true of the
recalibrated simulation in two rounds and false of the product and of the third round.

### 10. NOTE — host-b's invalidity is reported honestly, but the report still counts host-b rows in criterion 3

`REPORT.md` §5 quotes `PROTOCOL.md` §9, declares host-b's measurement invalid, says it was not
re-run and that the rows are not replaced or estimated. §3 says "3 holdout rows measured, 2 not
measured. 1 win, 0 losses" and does not claim two wins out of three. The raw evidence agrees: both
output rows are `Ineligible` in all 15 `always` invocations per row, with the empty recorded-obligation
set quoted in the report. The 18 failures are all reuse failures, none is a byte, status or file
mismatch, as §9 states. The only defect is that the invalid host is still counted in criterion 3
(finding 5).

### 11. NOTE — the holdout is fresh at program and input level, but the report names no repeats and the protocol's claim is false as written

No `ho-*` workload name, program or input appears in `research/tj-admit-001/`, and the calibration and
holdout sets are disjoint. But `PROTOCOL.md` §2 says "None of these binaries or command lines appears
in any earlier TJ-ADMIT-001 round", immediately after listing `small-gzip`, `mid-gzip` and
`gzip-stdout-4m` among the earlier rows. `/bin/gzip` appears in both studies, and:

* `ho-gzip-1m5` is `/bin/gzip -6 -n -c` — the same command line as TJ-ADMIT-001's `mid-gzip`
  (`/bin/gzip -6 -n -c big.txt`), different input;
* `cal-gzip-2m` is `/bin/gzip -9 -n -c` — the same command line as `small-gzip`;
* `ho-writer-32m` is the same allocating writer program shape as `file-writer` (16 MiB, `out.bin`);
* `ho-spin-250` is the same spin program shape as `cpu-spin`.

The report names which rows are repeats nowhere; it asserts none are. At the level of "workload
class and tool", `ho-gzip-1m5`, `ho-writer-32m` and `ho-spin-250` repeat earlier rounds. The
held-out element of this study is the **host**, not the workload family, and that should be stated.

### 12. NOTE — verified positives

* `REPORT.md` §2 reproduces exactly from the raw samples for all 9 rows × 3 hosts, including every
  bracketed min–max. I recomputed all of them; no cell differs.
* Each host's three ceilings reproduce exactly from that host's own calibration rows and
  `analyze.py::ceilings_from`. `measure_host.py` contains no ceiling, threshold or constant
  (grep for `ceiling`, `35606000`, `29560000`, `919000` finds nothing), so nothing was carried from
  host-a into host-b or host-c. The held-out host runs recorded `git_commit: 8c2dc9b` and distinct
  binary sha256s. The calibration rows are in all three evidence files.
* `PROTOCOL.md` §5 defines the four arms, and the rule is applied through
  `admission_rule.decide` / `evaluate_rule.simulate_local` unchanged.
* The workflow is `on: workflow_dispatch` only. No product file changed. No claim of REVIEWED or
  ACCEPTED appears in either document. No interval stronger than the min–max of three rounds is
  claimed, and both documents say so.
* A1 is labelled post hoc, is reported in a different unit, and is not used to rescue the verdict;
  `analysis.json` and `analysis-runtime.json` both record `"reproduces": false`, and with the frozen
  win/not-win definition the runtime unit also fails criterion 1 (host-c `ho-writer-32m` −55.12 %).
* On the ceiling aggregation: `ceilings_from()` takes the pooled median of all samples of a
  calibration row where `REPORT.md` §2 tabulates the median of three round medians, so the stated
  host-a hit ceiling (27.535 ms) cannot be read off §2 (whose largest `H` is 53.372 ms). I re-ran the
  simulation with §2-style ceilings (host-a 53.372 / 127.065 / 3.378 ms); **no decision changes**, so
  this is a documentation defect only.

### 13. NOTE — the "Not verified" list is incomplete

`REPORT.md` §7 covers the two host-b rows, a quieter host-a, kernels below 6.8, the product with the
recalibrated constants compiled in, per-identity costs in a session, and statistical intervals. It
does not say: (a) the committed `analysis.json` is not the frozen analyser's output (finding 3);
(b) the CI run `49233704347` and its artefacts cannot be checked from the repository — the evidence
JSONs are the only record and they carry no timestamp; (c) host-a's binary sha256 `8cfcc910…`
cannot be rebuilt and checked here; (d) the wall-clock comparison mixes two aggregations (finding 4);
(e) host-b's calibration row is broken (finding 6); (f) the frozen borrowed hit minimum was not the
one used (finding 7).

---

## What the verdict rests on now

The claim under test — "TJ-ADMIT-002 is a cross-host confirmation, and the single-host result does
not reproduce" — is **half right**. The negative result stands under every corrected reading I tried:
host-a takes a loss on `ho-spin-250` (−7.42 % with §5 arms, −8.85 % paired) and host-c takes two
real losses (`ho-gzip-1m5` −26.49 %, `ho-writer-32m` −115.87 %), so criterion 1 fails on two of three
hosts; host-b is invalid and measured 3 of 5 rows, so criterion 2 cannot be met there. `"reproduces":
false` is correct and is not the product of a rule chosen after the run — the frozen analyser also
returned false.

What does not stand is the record's arithmetic around it: "0 of 5 same direction" (frozen rule: 2 of
5 on all hosts, 4 of 5 on the valid hosts), "host-a meets all three" (host-a has a loss), "host-a 3
wins, 0 losses" (0 wins, 1 loss), "host-c 2 wins" (1 win, 2 losses), and the causal story that
host-a "abandons after one hit" (true in 2 of 3 rounds, in the simulation, not in the measured
product, which wins that row by 40.17 %). Three of the record's own files also fail independent
reproduction as documented (findings 3, 7, 8), and one host's calibration is not a calibration of
what it claims (finding 6).

## Verdict

ACCEPT WITH CHANGES — at head `fbf71209eb3a01e15619e72af4e297d97ef6c308`. Blockers 3, 4, 5, 6, 7
and 8 must be closed before merge; the central negative verdict is unchanged and is to be kept.
