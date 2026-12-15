# REVIEW-rv105 — independent review of TJ-E001 (PR #83) at `d289a447`

Reviewer: independent review, not the author. I did not edit the author's branch. This review
branch is `review/rv105-tj-e001` off `main` `52af4a2`; this file is the only change. I reviewed
the existing head `research/tj-e001-eligibility-weighted-economics` at
`d289a447ada2d668a3f8ff5b109f3684f96676da` in a detached worktree. No workload, benchmark,
competitor or host-dependent check was executed. Only synthetic Python unit tests were run.

| | |
| --- | --- |
| PR | #83, draft, `Satwik-P28/tracejit` |
| Head | `d289a447ada2d668a3f8ff5b109f3684f96676da` |
| Parent reviewed | `170b6aafedd20f1d367e7c69965ac1d8c3d288b0` |
| Diff inspected | 24 files under `research/tj-e001/` only |
| Seal | All 33 entries in `protocol.json` `hashes` were recomputed and match at this head; `tests_sha256` matches the `tests/` tree digest. |

## Verdict

**ACCEPT WITH REQUIRED CHANGES.**

The guard-ceiling defect is fixed in the decision path, the new regression genuinely fails on
`170b6aa` and passes here, A-17 is not adopted, the registration is unchanged, and the
preparation records are genuine preparation only. Three blocking record/reporting defects remain
(B1–B3).

### Blocking items

| Id | Point | File and line | Required change |
| --- | --- | --- | --- |
| B1 | 1 | `research/tj-e001/PROTOCOL.md:864-878`; `research/tj-e001/protocol.json:930-941` | A-18 records reviewer-key preparation, the guard-ceiling review and code change, A-17 preparation and input/competitor records, not only the revision-identifier reconciliation. Narrow A-18 to the identifier reconciliation and its no-scientific-parameter-change statement; move the other closure records out of the amendment text. |
| B2 | 2 | `research/tj-e001/harness/reporting.py:81`, `:125-126`; `research/tj-e001/harness/verifier.py:1911` | An all-unmeasured guard still reports numeric `guard_cost` / `guard_cost_ns` of `0.0`. `trial_row` always emits `guard_total`, `aggregate` computes `guard_cost` even when `guard_complete` is false, and the verifier totals sum the zero defaults. Return `None`/unavailable for the guard-cost aggregate when the guard is not complete, and add a test for the all-unmeasured case. |
| B3 | 5 | `research/tj-e001/protocol.json:409-414` (`inputs_materialised: true`, `inputs_verified_against_manifest: true`, `derived_fixtures_materialised: true`) | These are host-dependent claims that contradict the failed host preflight (`INPUT-PREPARATION-RECORD.json:76-88`, 2,767 discrepancies; `READINESS.md:37` says host-materialised inputs are open). Mark them false/scoped to preparation only or replace them with a preparation-only record. Also reconcile `PROTOCOL.md:970-971` ("materialised inputs are absent") with the recorded 74 prepared and 2 pinned-absent configurations. |

## Point-by-point findings

### 1. Revision reconciliation — **FAIL (A-18 scope); identifier values pass**

The listed current revision fields all name `1.3.27`:

- `research/tj-e001/protocol.json:4` (`revision`), `:344` (`implementation.revision`),
  `:407` (`mandatory_regression_revision`), `:978-979` (`pins.revision`,
  `pins.record_revision`), and the authorisation sequence at `:619`.
- `research/tj-e001/harness/model.py:34` (`REVISION = "1.3.27"`). The grant check compares the
  grant revision with this imported constant (`harness/grant.py:42`, `:302-303`); the verifier
  does the same for raw records (`harness/verifier.py:69`, `:1563-1565`).
- `research/tj-e001/PROTOCOL.md:4`, `research/tj-e001/README.md:12`, `:37`,
  `research/tj-e001/STATE.md:3`, `:5`, `:8`.
- Both pin artifacts: `research/tj-e001/corpus/approved-environment.json:3` and
  `research/tj-e001/corpus/reviewer-key.json:3`.

The diff from `170b6aa` moves no registered scientific parameter: population, contracts, counts,
demand weight, seed, trials, repetitions, thresholds, estimator, interval rule and decision
states are unchanged. That claim in A-18 is true.

However, the change text of A-18 is not confined to identifier reconciliation.
`PROTOCOL.md:864-878` records (a) the identifier reconciliation, (b) reviewer-key preparation,
(c) the guard-ceiling review and `trial_row`/verifier change, (d) preparation of A-17, and
(e) input-preparation and competitor-availability records. `protocol.json:930-941` records the
same scope. This does not meet "A-18 must record only the identifier reconciliation". B1.

Non-blocking: several module docstrings still carry older revision labels, for example
`harness/grant.py:1` and `harness/verifier.py:1` (1.3.3), `harness/model.py:1` (1.3.1), and
`harness/contract_reference.py:1` (1.3.26). They are not the registered revision fields, but
they are stale current-file labels.

### 2. Guard instrumentation — **FAIL (partial); ceiling and decision pass, numeric zero remains**

`research/tj-e001/harness/reporting.py:55-66` makes `guard_measured` a required keyword with no
default and raises `TypeError` for a non-boolean. `research/tj-e001/harness/verifier.py:1844-1846`
now requires `item.get("guard_measured") is True` for every controlled invocation in every path;
the old non-production `item.get("guard_measured", True)` fallback is gone.
`research/tj-e001/harness/model.py:286-287` rejects a non-boolean, non-null flag.

Proven behavior, not the review document:

- **Measured zero gives 1.00×.** `harness/reporting.py:69-70` sets `smax_guard = 1.0` when
  `guard_measured` is true and `guard_total == 0`. `tests/test_accounting.py:92-94` asserts the
  exact 1.0 ceiling. `tests/test_decision.py:72-83` drives a zero-guard verified report to
  `smax_guard == 1.0` and `VIABLE, GUARD HEADROOM INSUFFICIENT`. I ran that decision test and
  the accounting test; both passed.
- **Unmeasured guard gives INCOMPLETE.** `harness/verifier.py:1861-1863` appends
  `guard-specific ceiling is not measured` when `smax_guard` is `None`, and
  `harness/decision.py:250` returns `INCOMPLETE`. `tests/test_regression_140.py:75-87` removes one
  `guard_measured` flag and asserts `report.ok`, `smax_guard is None`, `decision.state ==
  INCOMPLETE`, the reason, and `evidence.smax_guard is None`; it passes at this head. My own run
  with the same mutation printed `decision = INCOMPLETE | guard-specific ceiling is not
  measured`, `reporting.guard_complete = False`, and both `totals["smax_guard"]` and
  `evidence.smax_guard` as `None`. At `170b6aa` the same test failed with
  `smax_guard = 1.1063829787234043`, which is the defect.
- **"Never counted as zero cost" is not fully met.** When every controlled invocation has
  `guard_measured = False` and `guard_cost_ns = 0`, the verifier still returns
  `totals["guard_cost_ns"] = 0.0` and `reporting["guard_cost"] = 0.0` (I ran this case). The
  cause is `harness/reporting.py:81` always emitting `guard_total`, `:125-126` computing
  `guard_cost_by_trial`/`guard_cost` regardless of `guard_complete`, and
  `harness/verifier.py:1911` emitting `guard_cost_ns = float(guard_total)`. The decision is
  correctly `INCOMPLETE`, but the reported guard-cost summary still presents the unmeasured guard
  as zero cost, and `tests/test_regression_140.py:75-87` does not assert otherwise. B2.

### 3. Amendment A-17 prepared, not adopted — **PASS**

`research/tj-e001/AMENDMENT-A-17.md:3` says `PREPARED FOR REVIEW. NOT ADOPTED. NOT APPLIED.`,
and `:96` repeats `NOT ADOPTED`. The registered code stays at `N = 5`:

- `harness/grant.py:84`: `PILOT_REPETITIONS: Tuple[int, ...] = (5,)`.
- `harness/decision.py:51`: `PILOT_REPETITIONS = 5`; `harness/verifier.py:1509-1511` rejects a
  pilot at any other `N`.
- `protocol.json:51`: `pilot.repetitions` is `5`; `:89-91`: pilot clearance repetitions are
  `[5]`; `:944-952`: A-17 is only under `proposed_amendments`, with `adopted: false`,
  `applied: false`, `execution_authorised: false`; A-17 is not in the `amendments` array.
- `tests/test_regression_140.py:121-134` pins all of the above and passed at this head. A search
  of `harness/` found no reader of `proposed_amendments` that could treat A-17 as adopted.

### 4. Registration unchanged — **PASS**

`git diff 170b6aa d289a44` shows no change to `protocol.json` `thresholds`, `decision_states`,
`pilot`, `trials`, `cost_model`, `counts`, `raw_records`, `acceptance_gate`,
`competitor_policy`, `mixed_contract_policy` or `prohibitions` (compared field by field), and no
change to `harness/decision.py` or the interval/drift code. Specifically:

- 1.10× at `N = 10`: `protocol.json:211-216`, `PROTOCOL.md:535`,
  `harness/decision.py:46-50`, unchanged.
- Verified correctness failure stops: seven-state priority and `CORRECTNESS_FAILURE` at
  `protocol.json:201-208`, `harness/decision.py:26-42`, `:227-229`, unchanged.
- Missing observation gives `INCOMPLETE`: `harness/decision.py:233-243`, unchanged; the
  `guard_measured` change reinforces it.
- `p_eligible` below 9.09 % is an arithmetic stop: `PROTOCOL.md:232-233`, unchanged; no diff
  hunk moves the text or adds another rule.
- Probe drift above 10 % invalidates: `harness/verifier.py:86` (`HOST_DRIFT_LIMIT = 0.10`),
  `:1346` (`stable = drift <= HOST_DRIFT_LIMIT`), unchanged.
- Interval rule and seven states: `harness/decision.py:26-50`, `protocol.json:201-223`,
  unchanged.

No registration parameter shifted anywhere in the diff.

### 5. Host-dependent state and claims — **FAIL (host-materialised inputs claim); state and pins pass**

The state is exactly `BLOCKED_ON_HOST_QUALIFICATION` at `protocol.json:5`, `README.md:12`,
`STATE.md:3`, `READINESS.md:3`, and `PINNED-HOST-PREPARATION.md:3`. The host pin stays
`UNPINNED` (`corpus/approved-environment.json:5`, `protocol.json:977`, `:983`), audited runtime
builds and Landlock support are listed as open (`READINESS.md:34-36`,
`PINNED-HOST-PREPARATION.md:3-17`), the reviewer key stays `UNPINNED` with `public_key: null`
(`corpus/reviewer-key.json:4`, `:9`), no clearance grant is registered
(`protocol.json:105`, `:615`, `:617`), and nothing presents a host as pinned or a grant as
issued.

The defect is that `protocol.json:409-414` still asserts `inputs_materialised: true`,
`inputs_verified_against_manifest: true` and `derived_fixtures_materialised: true`. That is a
host-dependent claim contradicted by the author's own record:
`INPUT-PREPARATION-RECORD.json:76-88` says preflight exited 1 with 2,767 discrepancies, 74 of
76 configurations were content-verified with host ownership mismatch, and the pinned zlib
artifact is absent (`:62-63`). `READINESS.md:37` itself marks "Pinned zlib 1.3.1 artifact and
host-materialised inputs absent; host preflight not passed" as open. `PROTOCOL.md:970-971` also
still says "the materialised inputs are absent", which is inconsistent with the recorded 74
prepared configurations. B3.

### 6. `tests/test_regression_140.py` is a genuine regression — **PASS**

At this head all eight tests pass (`python3 -m unittest tests.test_regression_140 -v`, 8 tests,
48.8 s). To test the previous head, I copied this test file into a detached `170b6aa` worktree
and removed it afterwards. There it produced **4 failures and 3 errors**, exactly as
`STATE.md:132-133`/`READINESS.md:21` state:

- guard test fails with `smax_guard = 1.1063829787234043` instead of `None`, proving a missing
  flag was treated as measured (`tests/test_regression_140.py:75-87`);
- `trial_row` fails to raise `TypeError` without `guard_measured` (`:89-93`);
- revision test fails at `model.REVISION` `1.3.4 != 1.3.27` (`:43`);
- reviewer-key test fails `1.3.3 != 1.3.4` (`:66`);
- amendment test errors on missing `proposed_amendments` (`:128`);
- guard-review document test errors on missing `GUARD-INSTRUMENTATION-REVIEW.md` (`:137`);
- preparation-record test errors on missing `INPUT-PREPARATION-RECORD.json` (`:144`).

The one test that also passes on `170b6aa` (`test_guard_ceiling_threshold_is_measured_and_inclusive`,
`:95-119`) tests the unchanged 1.10× threshold and is not one of the defect assertions; the
4-failure/3-error count is correct. At this head the guard test passes for the right reason, as
shown in point 2: the missing flag makes the trial guard incomplete, `smax_guard` is `None`, and
the decision is `INCOMPLETE`.

### 7. Preparation records — **PASS**

- **Input materialisation, preparation only.** `INPUT-PREPARATION-RECORD.json:5-8` records
  `execution_performed: false`, `workload_execution: false`, `benchmark_execution: false` and
  `network_retrieval_performed: false`. It records six derived-fixture hashes at `:31-38`
  (`derived_fixtures_hash_matches: 6`, `:60`), 67 generated + 7 derived = 74 content-verified of
  76 configurations at `:45-50`, 0 content mismatches, 2 pinned configurations missing
  (`:62-63`), and preflight exit 1 with 2,767 discrepancies (`:76-88`). `INPUT-PREPARATION.md:3-8`,
  `:79-81` states preparation only, not host qualification. `INPUT-PREPARATION-RECORD.json:95`
  states no workload, benchmark or competitor execution and no artifact modification.
- **Reviewer key registration.** `corpus/reviewer-key.json:4` is `UNPINNED`, `:7` is
  `key_id: UNPINNED`, `:9` is `public_key: null`; `:5-6` records
  `registration_owner: independent-reviewer` and `operator_may_generate_key: false`.
  `REVIEWER-KEY-REGISTRATION.md:3`, `:67-70` says prepared for the reviewer only, no key was
  generated. `harness/grant.py::load_verification_key` refuses status other than `APPROVED`
  (`:209-212`), so every grant loader still refuses.
- **Competitor availability.** `COMPETITOR-AVAILABILITY.md:3-4`, `:15-19` records Firebuild not
  installed/present, no retrieval/download/install, and no competitor execution or benchmark;
  `:21-24` records `COMPETITOR UNAVAILABLE` and no superiority claim. The document is
  preparation only and implies no execution.

## Test runs performed (synthetic only)

| Command | Result |
| --- | --- |
| `python3 -m unittest tests.test_regression_140 -v` at `d289a44` | 8 passed, 48.8 s |
| Same test file copied into detached `170b6aa` | 4 failures, 3 errors, 35.2 s |
| `tests.test_accounting.TestMedianStatistic.test_zero_guard_cost_gives_ceiling_exactly_one`; `tests.test_regression_135.TestRegression135.test_b12_3_unmeasured_guard_bound_is_not_a_measured_zero`; `tests.test_decision.TestStates.test_zero_guard_cost_gives_one_and_guard_headroom_insufficient` | 3 passed, 18.8 s |
| Seal-hash recomputation against `protocol.json` `hashes` at `d289a44` | 33/33 match |
| Synthetic verifier calls for one-missing and all-unmeasured `guard_measured` cases | missing flag -> `INCOMPLETE`; all-unmeasured -> `INCOMPLETE` but `guard_cost_ns = 0.0` (B2) |

Nothing was executed: no workload, benchmark, competitor, host qualification check, or network
retrieval was run. Zero spend.

---

# Re-review at `2d35b527fb59693fc93bcbfcc31a55c80601cd5a`

Scope: re-check B1, B2 and B3 only, and confirm that other registered items did not move. The
diff from `d289a44` changes six files under `research/tj-e001/` only: `PROTOCOL.md`, `STATE.md`,
`protocol.json`, `harness/reporting.py`, `harness/verifier.py` and
`tests/test_regression_140.py`. No production Rust source changed.

## B1 — A-18 records only identifier reconciliation — **FAIL (remaining)**

The A-18 narrative is now limited to revision identifiers in both records: `PROTOCOL.md:864-870`
and `protocol.json:949`. It names the same `1.3.27` artifacts, closes the A-16 mismatch, states
that no scientific parameter changed, and authorises no execution (`execution_authorised: false`,
`protocol.json:953`). The wording differs slightly (`now agrees across` versus `is used by`), but
the content matches in substance.

The A-18 object still records unrelated findings in `review_items` at `protocol.json:945-948`:
`E001-B7.4` and `E001-B8.2`. These are not revision-identifier items: `E001-B7.4` is the
instrumentation/phase-counter item (`harness/instrumentation.py:1`) and `E001-B8.2` is Ed25519
grant authentication (`harness/grant.py:3`). The JSON comparison with `d289a44` shows that only
the `change` field was edited; `review_items` was left unchanged. A-18 therefore still records
something other than identifier reconciliation. Remove these entries (or replace them with the
identifier-reconciliation item) and keep `PROTOCOL.md` aligned.

## B2 — Unmeasured guard never enters as zero — **PASS**

- **Reporting.** `harness/reporting.py:68-70` sets `smax_guard = None` and
  `measured_guard_total = None` when `guard_measured` is false; `:85` emits `measured_guard_total`
  as `guard_total`. `aggregate` at `:99-103` requires a non-empty row set where every row has
  `guard_measured is True` and `guard_total is not None`; otherwise `guard_complete` is false and
  `smax_guard` is `None`. At `:131-137`, an unmeasured trial cost is `None`, and aggregate
  `guard_cost` is `None` unless `guard_complete`.
- **Verifier.** `harness/verifier.py:1839-1846` computes `trial_guard_measured` with strict
  `is True` over every controlled invocation and passes it to `trial_row`; `:1849-1850` adds the
  trial guard cost to the total only when measured. `:1864-1866` adds
  `guard-specific ceiling is not measured` to `incomplete` when `smax_guard` is `None`, and
  `harness/decision.py:230-243` returns `INCOMPLETE` before any economic state. At
  `harness/verifier.py:1909-1916`, `totals["guard_cost_ns"]` is `None` unless `guard_complete`
  and rows exist.
- **No other path turns a missing guard into 1.00×.** `harness/accounting.py::smax_guard` and
  `guard_ceiling` are arithmetic helpers that require an explicit measured guard value; the
  verifier does not import `accounting`. A measured zero still gives exactly `1.0`
  (`harness/reporting.py:71-73`; `harness/decision.py:248-260`).
- **New test.** `tests/test_regression_140.py:89-129::test_all_unmeasured_guard_costs_are_unavailable_not_zero`
  fails on `d289a44` with the new test file copied into a detached worktree:
  `AssertionError: 0.0 is not None` at `tests/test_regression_140.py:100` on
  `report.reporting["guard_cost"]`, which is the stated defect. At `2d35b52` the same test passes
  (1 test, 16.862 s). It checks `guard_complete=False`, `guard_cost=None`, every
  `guard_cost_by_trial` entry `None`, `smax_guard=None` in reporting, totals and evidence,
  `totals["guard_cost_ns"]=None`, `decision.state=INCOMPLETE` with the guard reason, and that a
  measured zero still produces `1.0` with `guard_complete=True`.

## B3 — Host-dependent input claims — **PASS**

`protocol.json:409-426` now sets `inputs_materialised`, `inputs_verified_against_manifest` and
`derived_fixtures_materialised` to `false`, keeps `command_map_validated: true` and
`experimental_execution: false`, and adds `preparation_only` with 74 of 76 configurations prepared
outside the study tree, 2 pinned configurations absent, host materialisation/verification/
qualification false, failed host preflight with 2,767 discrepancies, and a preparation-only note.
`PROTOCOL.md:960-965` agrees: 74 of 76 were prepared for preparation only, 2 are absent, the
inputs are not host-materialised or host-verified, and the pin is refused. These statements match
`INPUT-PREPARATION-RECORD.json:62-63`, `:76-88` and `:95`. No host-materialised input claim
remains in either record.

## Other registered items unchanged — **PASS**

- **Only expected changes.** The JSON comparison with `d289a44` shows changes only to four hash
  values (`protocol_md_sha256`, `reporting_sha256`, `tests_sha256`, `verifier_sha256`),
  `implementation.static_verification`, and the A-18 `change` field. A-17 and all other amendments
  are unchanged.
- **Thresholds, stops and interval.** `harness/decision.py:46-49` keeps
  `PRACTICAL_BENEFIT_THRESHOLD = 1.10`, `GUARD_CEILING_THRESHOLD = 1.10`,
  `INTERVAL_LEVEL = 0.95` and `DECISION_REPETITIONS = 10`. The 9.09 % arithmetic stop remains at
  `PROTOCOL.md:232-233`; the 10 % probe-drift stop remains at `PROTOCOL.md:393`; correctness
  precedence remains at `harness/decision.py:227-229`; the interval rule is unchanged at
  `PROTOCOL.md:535-540`.
- **Seven decision states.** `harness/decision.py:26-44` keeps the seven priority states and
  `PILOT_PASS`; `protocol.json:201` lists the same seven states.
- **State and pins.** `STATE.md:3`, `PROTOCOL.md:3-4` and `protocol.json:5` state
  `BLOCKED_ON_HOST_QUALIFICATION`. The host pin remains `UNPINNED`
  (`corpus/approved-environment.json:5`; `protocol.json:988`). The reviewer key remains `UNPINNED`
  with `public_key: null` (`corpus/reviewer-key.json:4`, `:9`; `protocol.json:1033`).
- **A-17.** `protocol.json:956-965` records `PREPARED FOR REVIEW`, `adopted: false` and
  `applied: false`; `harness/grant.py:84` keeps `PILOT_REPETITIONS = (5,)`; `protocol.json`
  `pilot.repetitions` remains `5`; `AMENDMENT-A-17.md:3` states not adopted.
- **Sealed hashes.** I recomputed all 33 digests in `corpus/seal.py::ARTIFACTS` against
  `protocol.json` `hashes` at `2d35b52`: 33/33 match, with no extra or missing keys.

## Re-review verdict

**ACCEPT WITH REQUIRED CHANGES**

Remaining blocker:
- **B1** — A-18 still lists unrelated `review_items` `E001-B7.4` and `E001-B8.2` at
  `research/tj-e001/protocol.json:945-948`. Remove or replace them so A-18 records only the
  revision-identifier reconciliation.

Nothing was executed: no workload, benchmark, competitor, host qualification check, or network
retrieval was run. Zero spend.

---

# Closing check at 152167e

Scope: commit `152167e408d82ddbf64af37e80ddf985ef558e6b`, parent `2d35b52`, on
`research/tj-e001-eligibility-weighted-economics`. One commit: "TJ-E001: remove unrelated A-18
review items". This check covers B1 only.

## B1 — A-18 records only revision-identifier reconciliation — **PASS**

- `protocol.json:945` now reads `"review_items": []`. A-18 records no `E001-B7.4`, no
  `E001-B8.2`, and no other item besides the revision-identifier reconciliation.
- A-18's `change` text (`protocol.json:946`) is unchanged from `2d35b52`. It records only the
  revision-identifier reconciliation: one identifier `1.3.27` across the listed artifacts, the
  A-16 mismatch closed, and no population, count, threshold, estimator, interval or decision rule
  changed. Its substance matches `PROTOCOL.md:864-870`.
- `PROTOCOL.md` is unchanged in this commit. It carries the A-18 narrative and no mirrored
  `review_items` list, so no document edit is needed.

## Diff scope — **PASS**

`git diff --stat 2d35b52..152167e` lists only `research/tj-e001/protocol.json`: 1 file, 1
insertion, 4 deletions. The single hunk replaces the two-item `review_items` list with `[]`. No
threshold, stop rule, interval rule, decision state, harness code, test, reviewer key, or other
record changed. `152167e` has parent `2d35b52`, which is the prior reviewed head.

## Sealed hashes — **PASS**

I recomputed all 33 digests in `corpus/seal.py::ARTIFACTS` against `protocol.json` `hashes` at
`152167e`: 33 declared, 33 expected, 33 match, with no extra or missing keys.

## Closing verdict

**ACCEPT**

No required changes remain. B1, B2 and B3 are closed at this head, and nothing else moved.

Nothing was executed: no workload, benchmark, competitor, host qualification check, or network
retrieval was run. Zero spend.
