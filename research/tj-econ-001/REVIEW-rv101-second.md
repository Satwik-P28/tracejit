# RV101-b — second-round independent review of TJ-ECON-001 (PR #101)

| item | value |
| --- | --- |
| Review head | `311ec13d3c7422f6635bbc1e7f7e5375fa6865bf` (4 commits: `90d69c0`, `9afbf98`, `6dbfac5`, `311ec13`) |
| Base (branch point) | `082cc980f2c5b3e8840a7f6a1176cb06ec8552ff` |
| Base (`origin/main`) | `b8ea79c236f48a5f280fdb55429f22ee3e86b259`, four merges ahead (`c8785ff` PR #94, `8d90770` PR #95, `327c548`, `b8ea79c` PR #96), 19 files, no product code |
| Earlier review | `REVIEW-rv101.md` on `review/rv101-tj-econ-001` (PR #102), ACCEPT WITH CHANGES at `9afbf98`, blockers B1–B5 |
| Reviewer | second-round independent review; did not run TJ-ECON-001, did not read the author's conclusions as evidence |
| Work done | confirmed the evidence blobs are unchanged between `9afbf98` and `311ec13`; re-ran `analyze.py` on the committed `evidence/raw.json`; recomputed every median, share, break-even, fixed-minus-startup value and refusal gate from the raw rows without the script; ran the **frozen** `analyze.py` from `90d69c0` on `evidence/pilot-raw.json`; checked the diffs of the three text files, `PROTOCOL.md` §9 and the header, `PROJECT_STATE.md`, and the base delta |
| Spend | zero. No paid API, no network target, no re-run of the experiment |

**Verdict for `311ec13`: ACCEPT WITH CHANGES.** The evidence is byte-identical to `9afbf98`, the
analysis still reproduces byte for byte, and every number the repairs added is correct against the
committed rows. Four of the five blockers (B1, B2, B3, B5) are closed. **B4 is only partly closed:**
two of the four places it names still do not state two of its four facts, and one place states the
opposite of the freeze-scope fact. The remaining work is text only; no measurement is needed.

---

## 1. The evidence did not move — CONFIRMED

| path | blob at `9afbf98` | blob at `311ec13` |
| --- | --- | --- |
| `evidence/raw.json` | `bfa954cc…` | `bfa954cc…` (same) |
| `evidence/analysis.json` | `b92f9c7a…` | `b92f9c7a…` (same) |
| `evidence/pilot-raw.json` | `cd860ba2…` | `cd860ba2…` (same) |
| `evidence/pilot-analysis.json` | `d485d89e…` | `d485d89e…` (same) |
| `analyze.py` | `7436d595…` | `7436d595…` (same) |
| `measure.py` | `ad7096df…` | `ad7096df…` (same) |

`git diff --stat 9afbf98 311ec13` lists three files: `PROJECT_STATE.md`, `research/tj-econ-001/REPORT.md`,
`research/tj-econ-001/PROTOCOL.md`. 92 insertions, 40 deletions, no number and no evidence row among
them. **No measured value moved.**

## 2. The record still reproduces — CONFIRMED

`python3 research/tj-econ-001/analyze.py --raw research/tj-econ-001/evidence/raw.json --out …` at
`311ec13` (script sha256 `edbb3c48…eed55`, the value `REPORT.md` claims) writes a file with sha256
`c45c90ea…5435db8`, byte-identical to the committed `evidence/analysis.json`. The committed record is
the output of the committed script on the committed rows.

I also recomputed from `evidence/raw.json` without the script. All 60 phase medians × 4 workloads,
`D`, `C`, `H`, `H/D`, every break-even, both shares and every sample-level break-even list match
`REPORT.md` §1, §2 and §5 at the printed precision. Row accounting: 168 timing rows (8 workloads ×
21), 8 census rows, 10 native and 10 warm per workload, 40 warm rows carrying `hit`, 0 `decision`
field on any timed row. Refusal gates, checked from the rows and not from the analysis: the four
refused workloads have `Ineligible` on the census cold and warm run, 0 `hit`, 0 phase files, and the
engine's own reason strings (`getrandom`; `fd 1` descriptor metadata). No admitted workload
breaks a gate.

## 3. Blocker-by-blocker

### B1 — the direction of the fixed total: CLOSED

The record now says the reported fixed total is an **upper bound** (§1 note, §1 table column
"fixed total, upper bound", §5 H2, §6 bullet), gives the fixed-minus-startup column, and states in
§4 which conclusions depend on the startup field and which do not. Verified from
`evidence/analysis.json` (values in ns):

| workload | `fixed_ns` | `process_startup_ns` | difference | /hit | record |
| --- | --- | --- | --- | --- | --- |
| `true` | 4 816 672 | 4 289 371 | 527 301 | 18.04 % | 0.527 ms, 18.0 % |
| `gzip-c-64k` | 6 459 253 | 5 924 477 | 534 776 | 17.17 % | 0.535 ms, 17.2 % |
| `gzip-c-1m` | 6 653 243 | 6 099 888 | 553 355 | 11.79 % | 0.553 ms, 11.8 % |
| `gzip-c-16m` | 6 899 951 | 6 293 891 | 606 060 | 2.06 % | 0.606 ms, 2.1 % |

All four columns of the record match. `fixed/hit` 164.8 / 207.4 / 141.8 / 23.4 % also match, so the
>100 % figures are now correctly labelled as upper bounds. The dependency split in §4 is correct: the
fixed total and its share, the H2 evidence number and the §6 fixed-block sentence rest on the field;
`D`, `C`, `H`, `H/D`, the break-evens, the delivery shares and the `U/H` values do not. The H2
survival arithmetic is right: 527 301 / 401 446 = 1.31×. The phrase "at least the whole hit" is gone
from the record and from `PROJECT_STATE.md`.

### B2 — H4: CLOSED

§5 now has two rows. The frozen H4 is restored with its frozen wording ("the decomposition explains
the break-even") and graded as a consistency check ("holds by construction"), which is what
`PROTOCOL.md` §6 says it is. The sample-stability test is a separate row, labelled "Not a frozen
hypothesis", and that row names the variant key: `H4_break_even_consistent_across_samples` in
`evidence/analysis.json` (`"accepted": false`). Checked: the key exists under that name, the frozen
H4 has no key of its own, and `analyze.py` at `90d69c0` already computed the variant, so the record's
statement "the frozen H4 above was never exercised by the script" is true. No claim rests on the
variant: the only numbers that use it are the per-sample break-even list `[2, 1, …]`, which §6 now
states as a measured fact ("one of ten 1 MiB hits gives 2").

### B3 — the output-size claim: CLOSED

The causal sentence "The crossover is the output size, not the input size" is gone from
`REPORT.md` and `PROJECT_STATE.md`. §6 now says "In every admitted workload the input and the output
grow together, so these rows cannot say whether input or output size drives the crossover", and
`PROJECT_STATE.md` says the same. "Delivery dominates only at 16 MiB" is gone: §1 says "On the one
16 MiB workload admitted, delivery is 52.9 % of the hit", §6 says "on the one 16 MiB workload
admitted delivery … is more than half of the hit", and `PROJECT_STATE.md` says "52.9 % on the one
16 MiB workload admitted". A scan of both files for `only at 16`, `output size, not the input`,
`26–36` and `at least the whole hit` returns nothing.

### B4 — harness provenance: **NOT CLOSED (remaining blocker)**

What is closed. `REPORT.md` §8 states all four facts, and the status line states three of them: the
evidence came from the harness committed in `9afbf98`, its amended form has no commit of its own
before the measurement, and the pilot is the only committed support for A1's chronology. §8 also
says "**The freeze covers `PROTOCOL.md` only.**" I checked the supporting facts: `90d69c0` holds
`PROTOCOL.md` blob `f2150fe2…`, `measure.py` `0f957bf1…`, `analyze.py` `a6329600…`; the frozen
`measure.py` runs every traced run with `--json` and records `decision`, so it cannot write the
committed rows' `hit` field or the `census` array; the changed line counts are 87 + 44 = 131 and
24 + 9 = 33, as §8 says; commit times are 20:28:06Z (`90d69c0`), 20:30:40Z (measurement),
20:32:00Z (`9afbf98`). The pilot does support the chronology: `measured_at_utc`
`2026-12-14T20:28:49Z`, i.e. after the freeze commit and before the study run, 168 rows, 0 hits, no
`census` key, no `amendment` key. I ran the **frozen** `analyze.py` from `90d69c0` on the committed
`pilot-raw.json`: its output equals `evidence/pilot-analysis.json` in every field except the recorded
`raw` path label, which proves the frozen scripts produced the pilot analysis.

What is not closed. B4 asks four places to state four facts. Two places still do not:

1. `PROJECT_STATE.md` (TJ-ECON-001 block) states the `9afbf98` harness and the pilot-chronology fact,
   but does not state that no commit shows the harness existing before the measurement, and does not
   state that the freeze covers `PROTOCOL.md` only.
2. `PROTOCOL.md` header (added at `311ec13`) states that "The scripts in that commit are the pilot
   harness" and that "The harness that produced the study evidence is the amended version committed
   with the result". It does not name `9afbf98`, does not state that no commit shows the harness
   existing before the measurement, does not state the pilot-chronology fact, and does not state the
   freeze scope.

There is also a direct conflict in wording. `PROTOCOL.md` §9 (line 166) says "The freeze at `90d69c0`
covers `PROTOCOL.md` and the two scripts as they stood there", while `REPORT.md` §8 (line 177) says
"The freeze covers `PROTOCOL.md` only" and "the freeze does not cover the harness". Both sentences
can be made true only by saying what each one means: the commit holds the three files; the freeze
guarantee covers the protocol text only. As written, a reader who starts at the protocol header
(the first file a reader opens) learns a weaker story than §8 tells, and §9 contradicts it.

Required fix, text only:
`PROJECT_STATE.md`: add, in the TJ-ECON-001 block, "No commit shows that harness existing before the
measurement; the freeze covers `PROTOCOL.md` only."
`PROTOCOL.md` header: name `9afbf98`, add "its amended form has no commit before the measurement",
"the pilot in `evidence/pilot-raw.json` is the only committed support for A1's chronology", and "the
freeze covers `PROTOCOL.md` only".
`PROTOCOL.md` §9: change "The freeze at `90d69c0` covers `PROTOCOL.md` and the two scripts as they
stood there" to "The freeze at `90d69c0` holds `PROTOCOL.md` and the two pilot scripts; the freeze
guarantee covers `PROTOCOL.md` only, and those scripts cannot produce the committed evidence."

### B5 — A1's gate sentence: CLOSED

`PROTOCOL.md` §9 now says "**The gates are not unchanged:** gate 1 is now evaluated on the census run
and on the `cache HIT` stderr line of each timed warm run, not on `cache_decision` from the timed
runs themselves. Gate 2's output-file clause is unchanged but is never exercised, because every
admitted workload writes stdout only." Both required statements are present and both are true of the
committed rows: the study rows carry no `decision` field at all, and `hit` is the only gate-1
observable on the timed arm; all four admitted workloads declare no output file (`outputs` is
empty in `raw.json`), so the `output_sha256` clause of gate 2 has no subject.

## 4. The delivery percentages — CONFIRMED

`delivery_ns / hit_ns` from `evidence/analysis.json`: 770 186 / 2 922 127 = 26.36 % (`true`, 26.4 %);
867 506 / 3 114 697 = 27.85 % (64 KiB, 27.9 %); 1 691 714 / 4 693 086 = 36.05 % (1 MiB, 36.0 %);
15 584 955 / 29 483 642 = 52.86 % (16 MiB, 52.9 %). The record's `26.4–36.0 %` range and the three
stated values are correct, and the old `26–36 % at 64 KiB and 1 MiB` error is gone.

## 5. Non-blocking findings

These are correct as far as the verdict goes but should be fixed while the pen is out.

- **N1, A1 was rewritten in place.** `PROTOCOL.md` §9 A1 as committed at `9afbf98` (blob
  `495cd997…`, sha256 `c8270db0…c40fed`) said "the gates … are the frozen ones"; at `311ec13` the same
  amendment says the opposite. The header rule is "corrections go to §9 as dated amendments", so the
  correction to A1 should be a dated note under A1 (for example "R1, after the run: gate 1 moved to
  the census run …"), not an edit of the text that stood before the measurement. As written, the
  audit trail of what the author committed before the run is lost from the file.
- **N2, A1 quotes one invocation where the protocol mandates medians.** A1's "579.7 ms of a 633.2 ms
  hit … `runtime_ns` 16.1 ms" is pilot row index 1 of `gzip-c-16m` exactly (633.151 / 579.714 /
  16.131 ms, `Reused`). The ten warm medians are 694.499 / 625.778 / 18.470 ms, i.e. presentation is
  90.1 % of the hit, which supports A1's argument more strongly. `PROTOCOL.md` §1 says every reported
  quantity is a median, so label the figure as one invocation or use the medians.
- **N3, `cas_restore` is not zero.** §2 says "`cas_restore` is zero for every admitted workload". The
  committed medians are 210 / 230 / 320 / 485 ns. They round to 0.000 ms, so the table is right; the
  sentence should say "below 0.001 ms", not "zero".
- **N4, `pilot-analysis.json` carries a misleading path.** Its `raw` field says
  `research/tj-econ-001/evidence/raw.json`, although it analyses the pilot rows. That label is the
  only difference between the committed file and what the frozen `analyze.py` writes today; because
  §8 leans on this file for the chronology, add one sentence saying the pilot rows were in `raw.json`
  when the pilot was analysed.
- **N5, the protocol text under review has no hash in the record.** The record's Protocol row names
  the frozen blob (`148fdee9…`) and the `9afbf98` blob (`495cd997…`) but not the blob at this head.
  At `311ec13` `PROTOCOL.md` is sha256 `d3b9cbeb…206756` (git blob `9f7ff85d…`). A reader cannot
  check the text that the B1–B5 corrections changed.
- **N6, the binary still has no build commit.** `evidence/raw.json` records
  `/workspace/chats/99630da511be4748e3fa8f39/target/release/tracejit`, sha256 `81e060ec…7baa19`, and
  no build commit. The record now discloses this and states that `crates/` is identical at `082cc98`
  and `b8ea79c`, which I checked (`git diff --stat 082cc98 b8ea79c -- crates` is empty). RV101 B7
  asked for the commit to be recorded; it is still disclosed rather than recorded. Non-blocking, as
  before.

## 6. Scope checks

- No product code: `git diff --name-only 082cc98 311ec13` lists `PROJECT_STATE.md` and
  `research/tj-econ-001/*` only. No admission rule, threshold, guard, classifier or default changed.
- One host, one session: the record and `PROJECT_STATE.md` keep the single-host framing; §6's "Not
  established" list is unchanged in force.
- Zero spend: no network client in `measure.py`, every input generated locally from the fixed LCG
  seed.

## 7. What this review did not do

- Did not re-run the experiment, the workloads or `measure.py`. Every number here is recomputed from
  the committed `evidence/raw.json`, `evidence/pilot-raw.json` and both analysis records, or read from
  the git objects.
- Did not rebuild the binary, so its provenance from `082cc98` is still unchecked (N6).
- Did not test the engine's admission behaviour, the §3 `fd 1` probe, or whether the `cache HIT`
  stderr line is equivalent to `cache_decision = Reused`. I confirmed only that the committed rows
  contain no `decision` field, which is why the record's gate statement had to change.
- Did not compare TJ-ECON-001 with `research/tj-cost-001/` or `research/tj-admit-002/`, both on
  `main`. That comparison is still worth one line from the author, because TJ-ECON-001 calls the
  startup field unusable at this scale and the other two records use timing fields.
