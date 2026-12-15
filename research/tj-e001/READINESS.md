# TJ-E001 readiness record (revision 1.3.26, 2026-12-15)

This record covers preparation only. **No workload ran.** Clearance is **0 of 200** workloads,
no pilot run exists, no grant exists, and no measurement of any kind exists. Nothing in this file
authorises execution.

Head of this work: branch `tj-e001-prep`, based on
`origin/research/tj-e001-eligibility-weighted-economics` at `3d86fc7` (PR #83). Production Rust
source is untouched: every change is inside `research/tj-e001/`.

## 1. Closed in this revision

| Requirement from the review | State now | Where it lives | Pinned by |
| --- | --- | --- | --- |
| The bundle verifier must establish that a **registered experiment ran**: attempt records, final status and the fault log must not be skipped | Already enforced, and now bound to the reviewed implementation. `verify_run_bundle` loads `trials.jsonl`, `raw-attempts.jsonl`, `faults.jsonl` and `run.json` and refuses when any is missing; `_reconcile_attempts` checks the final status, an abort record, the trial count, the exact schedule order, attempt multiplicity per accepted retry, diagnostic bytes and each fault record's own attempt | `harness/verifier.py:3409` (`verify_run_bundle`), `harness/verifier.py:2104` (`_reconcile_attempts`) | `tests/test_stage_d_adversarial.py::test_attempt_completeness`, the R18–R21 retry and fault controls, `::test_incomplete_original_attempt_collection` |
| The seal must cover the harness **evidence** and **reporting** modules | The seal already did (`corpus/seal.py:30-45`, `protocol.json` -> `hashes`); the artifact set a grant must name and the verifier enforces did **not**. It does now, for every sealed harness and corpus module | `harness/grant.py:49` (`ARTIFACT_FILES`), `harness/grant.py:76-77` (`evidence`, `reporting`) | `tests/test_regression_139.py:36` (seal matches disk), `tests/test_regression_139.py:47` (binding covers every sealed module) |
| The controlled-contract reference procedure must be reachable **as described** | It was not: `protocol.json` registers `audited-direct-repeat-v1` with `repeats: 2` and the producer ran one direct execution. The producer now runs two independent direct executions per transition, each from the restored pre-state, retains both (`reference_repeats`, `reference_repeat`), refuses a registered count that differs from the implemented one, and requires the repeats to agree with each other and with the controlled delivery. The protocol text is unchanged: the code now does what it says | `harness/contract_reference.py:49`, `:52`, `:65`, `:121`; `harness/verifier.py:2539`, `:2549` | `tests/test_regression_139.py:61`, `:98`, `tests/test_regression_138.py` (real producer) |
| Host pin and reviewer key pin must be named | Named in the protocol with the check for each. Neither value can be set here at zero cost, and §16.3 says so plainly | `PROTOCOL.md:875` (§16), `PROTOCOL.md:932` (§16.3), `protocol.json:930` (`pins`) | `tests/test_regression_139.py` (seal and registration consistency) |

No threshold, count, weight, seed, trial count, repetition count or decision rule changed.
`S_net` remains the whole-population ratio at `N = 10`, the positive bar remains **1.10×**, the
guard ceiling remains **1.10×**, and the 95 % interval rule is unchanged. Nothing was weakened to
make a check pass; the fixtures in `tests/test_regression_135.py` and
`tests/test_regression_137.py` were extended to satisfy the stronger contract.

## 2. Still open

1. **Host pin is `UNPINNED`.** `corpus/approved-environment.json:5`. It needs a tested binary built
   from pinned base `ed18578` and two complete `contract_builds` entries naming audited allocator
   and compiler runtime files. No audited build exists on this host, the host has no Landlock, and
   the pinned zlib artifact and materialised inputs are absent. It cannot be set at zero cost.
2. **Reviewer key is `UNPINNED`.** `corpus/reviewer-key.json:4`. Only the independent reviewer can
   record it (`PROTOCOL.md` §16.2). An operator-written key is self-approval.
3. **Guard instrumentation is unapproved**, so the nine protocol components cannot be measured and
   `S_max,guard` cannot be computed. `INSTRUMENTATION-AMENDMENT.md` is still `REGISTERED FOR REVIEW`
   and no procedure is applied (`protocol.json` -> `implementation.instrumentation`). The decision
   stays INCOMPLETE rather than treating a missing guard cost as zero.
4. **No independent executable implementation review of this revision exists.** `PROTOCOL.md` §13
   step 1 requires one before any clearance.
5. **No clearance grant exists.** Clearance is 0 of 200.
6. **Input materialisation is unverified on any host.** `corpus/prepare.py author`,
   `build-derived --out` and `preflight` have not run against a materialised root in this
   environment.
7. **Revision identifiers are inconsistent and not fixed here.** `harness/model.py:34` sets the
   record revision `1.3.4`, which a grant must name and every trial record must carry
   (`harness/verifier.py:1563`); the document and seal revision is `1.3.26`; `README.md:11` and the
   body of `STATE.md` still say 1.3.11. A single reviewed sweep should reconcile them. It changes
   no scientific parameter, so it was recorded, not changed.
8. **`STATE.md:3` and `README.md:11` still say "bounded implementation repair incomplete".** The
   repair is complete for the three reviewer items; the state line needs the same sweep as item 7.
9. **The synthetic pilot bundle is not a pilot run.** It executes no workload and proves the
   producer and verifier path, nothing about economics.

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

Repetitions: **`N = 5` and `N = 10`**. The registered pilot scope is `N = 5` only
(`harness/grant.py::PILOT_REPETITIONS = (5,)`). Asking for `N = 10` in the same pilot needs one
preregistered amendment, **A-17**, extending the pilot repetition set to `(5, 10)`, reviewed and
issued **before** the grant. Nothing about that amendment is a threshold: `N = 5` keeps the
registered §11 gate, and `N = 10` is where the registered 1.10× bar is applied.

Volume: 20 workloads × 10 trials × 3 arms = 600 independently initialised sequences per
repetition count; 3,000 invocations at `N = 5` and 6,000 at `N = 10`; 9,000 paid invocations in
total, plus the four controls and the host probes. Zero spend, local host only.

### 3.2 Acceptance criteria

All of these must hold. Any failure is reported as **PILOT STOP**, and the 180 extension
specifications do not start.

1. All 20 pilot workloads are accounted for. No workload is dropped after outcomes are seen.
2. All required paired timing observations are present at both repetition counts.
3. **Positive bar: `S_net(10) >= 1.10` with the lower bound of the 95 % interval at least 1.10×
   (inclusive).** `S_net(N) = sum q_i B_i(N) / sum q_i T_i(N)` over the whole pilot population with
   `q_i = 1`, median over the ten paired trials, paired bootstrap of the median (10 000 resamples,
   seed `20261209`). The interval is never widened towards the point estimate.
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

1. Reviewer pins the Ed25519 public key (`corpus/reviewer-key.json`, `PROTOCOL.md` §16.2).
2. Reviewer records the host pin and both `contract_builds` entries
   (`corpus/approved-environment.json`, §16.1).
3. Independent executable implementation review of this revision, with complete artifact hashes.
4. Amendment A-17 (pilot repetitions `(5, 10)`) reviewed and applied.
5. Input materialisation and preflight on the pinned host: `corpus/prepare.py author`,
   `build-derived --out`, `preflight --root <dir> --derived-build <dir>`, then
   `corpus/validate.py preflight`. Stop on any discrepancy; never regenerate an expected hash.
6. Competitor: check whether Firebuild can be built and run under the same output contract on that
   host. If not, record **COMPETITOR UNAVAILABLE** and score nothing for it.
7. An independently issued clearance grant for exactly these 20 workloads, trials 10 and
   repetitions `(5, 10)`, bound to the reviewed commit, tree, artifact digests, environment
   fingerprint and binary digest.

Until all seven hold, the correct state is refusal. That is also the state of this revision.
