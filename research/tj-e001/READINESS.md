# TJ-E001 readiness record (revision 1.3.27, 2026-12-15)

State: `BLOCKED_ON_HOST_QUALIFICATION`

This record covers preparation only. **No workload ran.** Clearance is **0 of 200** workloads,
no pilot run exists, no grant exists, and no measurement of any kind exists. Nothing in this file
authorises execution. The host pin is the only remaining open finding and it is host-dependent.

Branch `research/tj-e001-eligibility-weighted-economics`, based on
`origin/research/tj-e001-eligibility-weighted-economics` at `170b6aa` (PR #83). Production Rust
source is untouched: every change is inside `research/tj-e001/`.

## 1. Host-independent findings closed in revision 1.3.27

| Requirement | State now | Where it lives |
| --- | --- | --- |
| Reconcile protocol, record and documentation revisions; no silent edit to the registration | One revision identifier `1.3.27` is used by `protocol.json` (`revision`, `implementation.revision`, `pins.revision`, `pins.record_revision`, authorisation sequence), `harness/model.py::REVISION`, the grant and verifier checks, `corpus/approved-environment.json`, `corpus/reviewer-key.json`, `PROTOCOL.md`, `README.md`, `STATE.md`, `PINNED-HOST-PREPARATION.md` and the auxiliary documents. Recorded as amendment A-18 with a reseal. The fixture-format revision `1.3.2` in the three manifests is separate and unchanged | `harness/model.py:34`, `protocol.json:4`, `PROTOCOL.md:4`, `PROTOCOL.md:864`, `STATE.md:106`, `README.md:11` |
| Reviewer public-key registration, reviewer-owned only | Prepared as a reviewer-only procedure. `corpus/reviewer-key.json` stays `UNPINNED` with `public_key: null`, `registration_owner: independent-reviewer`, `operator_may_generate_key: false`. The operator did not generate, hold or write a key | `REVIEWER-KEY-REGISTRATION.md:1`, `corpus/reviewer-key.json:4-10`, `PROTOCOL.md:943` |
| Guard instrumentation review | Verified: the threshold is 1.10×; a measured zero guard cost gives exactly 1.00× and fails the headroom threshold; an unmeasured guard cost gives `INCOMPLETE` and is never zero. Closed two gaps: `reporting.trial_row` now requires an explicit `guard_measured` boolean, and the verifier no longer defaults a missing `guard_measured` flag to measured. No provider was approved and no instrumentation was enabled | `GUARD-INSTRUMENTATION-REVIEW.md:1`, `harness/decision.py:48`, `harness/reporting.py:55-66`, `harness/verifier.py:1844`, `harness/verifier.py:1863` |
| Amendment A-17 prepared in full for review, not adopted | `AMENDMENT-A-17.md` states the full proposed change of pilot repetitions from `(5,)` to `(5, 10)` with all unchanged thresholds, counts and conditions. `PILOT_REPETITIONS` stays `(5,)`, `pilot.repetitions` stays `5`, and `protocol.json` -> `proposed_amendments` records `status: PREPARED FOR REVIEW`, `adopted: false`, `applied: false` | `AMENDMENT-A-17.md:1`, `harness/grant.py:84`, `protocol.json:944`, `PROTOCOL.md:880` |
| Synthetic harness regressions only | `tests/test_regression_140.py` failed on the previous head `170b6aa` (4 failures, 3 errors) and passes here. It covers revision agreement, reviewer-owned key preparation, unmeasured guard cost giving `INCOMPLETE`, explicit `guard_measured`, the inclusive 1.10× ceiling, A-17 not adopted, the guard review record and the preparation records. No workload, benchmark or retrieval was used | `tests/test_regression_140.py:1` |
| Input materialisation and digest verification, preparation only | `build-derived` built 6 fixtures whose SHA-256 values equal the committed manifest. 67 generated and 7 derived configurations were materialised; all 74 content digests equal the committed manifest; the only metadata difference is host ownership. The pinned zlib artifact is absent (2 configurations, 290 entries) and preflight exited non-zero with 2,767 discrepancies. No manifest or hash was regenerated | `INPUT-PREPARATION.md:1`, `INPUT-PREPARATION-RECORD.json:1`, `INPUT-PREPARATION-RECORD.json:63` |
| Competitor availability documentation | Documented that Firebuild is not installed or present here, that no download, build or execution was made, and how a frozen matched comparison would be run on a qualified host. Any absent competitor is recorded as `COMPETITOR UNAVAILABLE` with no superiority claim | `COMPETITOR-AVAILABILITY.md:1`, `COMPETITOR-AVAILABILITY.md:3` |

No threshold, count, weight, seed, trial count, repetition count or decision rule changed.
`S_net` remains the whole-population ratio at `N = 10`, the positive bar remains **1.10×**, the
guard ceiling remains **1.10×**, and the 95 % interval rule is unchanged. The registered pilot
repetitions remain `(5,)`.

## 2. Open-finding table

| Finding | File and line | Status |
| --- | --- | --- |
| Host pin is `UNPINNED`; no execution host is qualified | `corpus/approved-environment.json:5`, `PROTOCOL.md:984`, `PINNED-HOST-PREPARATION.md:3` | **STILL HOST-DEPENDENT (open)** |
| Audited runtime builds missing; two complete `contract_builds` entries cannot be named | `corpus/approved-environment.json:6`, `PINNED-HOST-PREPARATION.md:3` | **STILL HOST-DEPENDENT (open)** |
| Landlock support unavailable on this host; a host identity alone would not fix it | `PROTOCOL.md:985`, `corpus/approved-environment.json:6` | **STILL HOST-DEPENDENT (open)** |
| Pinned zlib 1.3.1 artifact and host-materialised inputs absent; host preflight not passed | `INPUT-PREPARATION-RECORD.json:63`, `INPUT-PREPARATION.md:71` | **STILL HOST-DEPENDENT (open)** |
| Reviewer key is `UNPINNED`; registration prepared as reviewer-owned only | `corpus/reviewer-key.json:4-9`, `REVIEWER-KEY-REGISTRATION.md:1` | **CLOSED** (prepared; value stays `UNPINNED` until the independent reviewer acts by design) |
| Guard ceiling measurement and unmeasured guard cost | `harness/decision.py:48`, `harness/reporting.py:55-66`, `harness/verifier.py:1844`, `GUARD-INSTRUMENTATION-REVIEW.md:1` | **CLOSED** |
| Revision identifiers inconsistent (record 1.3.4, document 1.3.26, README/STATE 1.3.11) | `harness/model.py:34`, `protocol.json:4`, `PROTOCOL.md:4`, `STATE.md:3` | **CLOSED** |
| README/STATE said "repair incomplete" and old revision numbers | `README.md:11`, `STATE.md:3` | **CLOSED** |
| Input materialisation and digest verification preparation | `INPUT-PREPARATION.md:1`, `INPUT-PREPARATION-RECORD.json:1` | **CLOSED** for preparation; the host-dependent materialisation is listed above |
| Competitor availability not documented | `COMPETITOR-AVAILABILITY.md:1-65` | **CLOSED** (documented only; no execution) |
| Amendment A-17 not prepared for review | `AMENDMENT-A-17.md:1`, `protocol.json:944` | **CLOSED** (prepared for review; not adopted, adoption needs separate approval) |
| Synthetic pilot bundle is not a pilot run | `READINESS.md:1`, `STATE.md:24` | **CLOSED** as a documented clarification; no pilot run exists |

External authorisation gates remain open by design and are not host-independent preparation
findings: independent executable implementation review of revision 1.3.27, adoption of A-17,
approval of a guard-instrumentation provider, and a clearance grant (0 of 200). They are not
claimed as done.

## 3. The pilot I would ask to run

### 3.1 Scope

The 20 registered pilot specifications, frozen before execution, at ten independent paired trials
per workload and repetition count. These are exactly positions 1 and 11 of each family of 20
(`PROTOCOL.md` §7, `population.json`, `harness/registry.py::Population.scope_ids("pilot")`).

| Id | Family | Contract | Stratum |
| --- | --- | --- | --- |
| `E001-001` | text-coreutils | `native` | light |
| `E001-011` | text-coreutils | `native` | light |
| `E001-021` | filesystem-ops | `native` | medium |
| `E001-031` | filesystem-ops | `native` | light |
| `E001-041` | compression | `native` | medium |
| `E001-051` | compression | `native` | heavy |
| `E001-061` | packaging | `native` | light |
| `E001-071` | packaging | `native` | light |
| `E001-081` | data-json | `native` | light |
| `E001-091` | data-json | `native` | light |
| `E001-101` | c-compile | `compiler-runtime-v1` | light |
| `E001-111` | c-compile | `compiler-runtime-v1` | light |
| `E001-121` | link-binary | `compiler-runtime-v1` | light |
| `E001-131` | link-binary | `compiler-runtime-v1` | light |
| `E001-141` | build-driver | `native` | medium |
| `E001-151` | build-driver | `native` | medium |
| `E001-161` | python-tooling | `allocator-entropy-v1` | light |
| `E001-171` | python-tooling | `allocator-entropy-v1` | light |
| `E001-181` | hash-diff | `native` | light |
| `E001-191` | hash-diff | `native` | light |

Contract mix: 14 `native`, 4 `compiler-runtime-v1`, 2 `allocator-entropy-v1`. Three arms per
workload (strict native, contract-matched fresh, TraceJIT controlled); a claimed hit is verified
only against a fresh execution under the workload's own contract.

Repetitions: the registered pilot scope is **`N = 5` only** (`harness/grant.py::PILOT_REPETITIONS
= (5,)`). Amendment **A-17**, prepared in `AMENDMENT-A-17.md` for review and **not adopted**,
proposes extending the pilot repetition set to `(5, 10)`. If adopted, the same 20 workloads run
at `N = 5` and `N = 10`; `N = 5` keeps the registered §11 gate and `N = 10` is where the
registered 1.10× practical bar is applied.

Volume if A-17 is adopted: 20 workloads × 10 trials × 3 arms = 600 independently initialised
sequences per repetition count; 3,000 invocations at `N = 5` and 6,000 at `N = 10`; 9,000 paid
invocations in total, plus the four controls and host probes. Zero spend, local qualified host
only. Without A-17 the registered pilot is 3,000 invocations at `N = 5`.

### 3.2 Acceptance criteria (unchanged)

All of these must hold. Any failure is reported as **PILOT STOP**, and the 180 extension
specifications do not start.

1. All 20 pilot workloads are accounted for. No workload is dropped after outcomes are seen.
2. All required paired timing observations are present.
3. Positive bar: **`S_net(10) >= 1.10` with the lower bound of the 95 % interval at least 1.10×
   (inclusive)**. `S_net(N) = sum q_i B_i(N) / sum q_i T_i(N)` over the whole pilot population
   with `q_i = 1`, median over the ten paired trials, paired bootstrap of the median (10 000
   resamples, seed `20261209`). The interval is never widened towards the point estimate.
4. The registered `N = 5` gate also passes: `S_net(5) >= 1.00`.
5. `p_eligible` is reported together with `S_cond`, and it is at least 9.09 %. Below that share no
   reuse speed can reach 1.10× on this population (`PROTOCOL.md` §5.1), so a lower share is an
   arithmetic stop, not a disappointment. `S_cond` stays a labelled diagnostic and never decides.
6. **Any verified correctness failure stops execution immediately:** an `incorrect_hit`, a
   forced-hit control that does not reuse, a forced-miss control that reuses, or an unresolved
   oracle observation. Correctness precedes economics, and performance cannot compensate.
7. 100 % of claimed reuses are verified under their own contract against a fresh execution, and
   the controlled-contract reference transitions pass with both registered direct repeats in
   agreement.
8. Host stability passes: the 1 MiB non-economic probe drift stays within 10 % at every probe; a
   larger drift invalidates the trial and stops the run.
9. No production, admission, guard or contract change was made, and spend is zero.

### 3.3 Guard headroom and uncertainty, unchanged

* Guard ceiling `S_max,guard = T_current / (T_current - G)` must independently support at least
  **1.10×** before guard-order research is justified; net benefit alone is not enough and guard
  headroom alone is not enough. A measured zero guard cost is reported as exactly **1.00×**, never
  as undefined. A missing guard measurement is **INCOMPLETE**, never zero.
* The decision states and their priority order are unchanged (`PROTOCOL.md` §12).
* The interval quantifies measurement uncertainty on this fixed population only. It is not a claim
  about real-world workloads.

### 3.4 What must be true before the first invocation

1. The host is qualified and pinned: tested binary from pinned base `ed18578`, both complete
   `contract_builds` entries with audited executable and runtime files, Landlock support, and the
   host pin recorded in `corpus/approved-environment.json` with status `APPROVED`. A
   cloud-container class is not the registered host pin.
2. Reviewer pins the Ed25519 public key (`corpus/reviewer-key.json`, `PROTOCOL.md` §16.2,
   `REVIEWER-KEY-REGISTRATION.md`); the operator does not generate or hold a key.
3. Independent executable implementation review of revision 1.3.27, with complete artifact hashes.
4. Amendment A-17 (pilot repetitions `(5, 10)`) reviewed and separately adopted, if the pilot is
   to run at `N = 10`. Otherwise the registered pilot is `N = 5` only.
5. Input materialisation and preflight on the qualified host: pinned zlib 1.3.1 artifact, then
   `corpus/prepare.py author`, `build-derived --out`, `preflight --root <dir> --derived-build
   <dir>`, then `corpus/validate.py preflight`. Stop on any discrepancy; never regenerate an
   expected hash. Preparation in this environment does not satisfy this precondition.
6. Competitor: check whether Firebuild can be built and run under the same output contract on that
   host (`COMPETITOR-AVAILABILITY.md`). If not, record **COMPETITOR UNAVAILABLE** and score
   nothing for it.
7. An independently issued clearance grant for exactly these 20 workloads, trials 10 and the
   registered repetitions, bound to the reviewed commit, tree, artifact digests, environment
   fingerprint and binary digest.

Until all hold, the correct state is refusal. That is also the state of this revision.

`BLOCKED_ON_HOST_QUALIFICATION`

Nothing was executed: no workload, no benchmark, no competitor run and no retrieval.
