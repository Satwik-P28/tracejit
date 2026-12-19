# TJ-E001 proposed amendment A-17: pilot repetitions `(5, 10)`

Status: **PREPARED FOR REVIEW. NOT ADOPTED. NOT APPLIED.** This document is a complete proposed
amendment for independent review. It changes nothing by itself. Adoption needs separate approval,
a new registered revision and a reseal. Until then the registered pilot scope is `N = 5` only:
`harness/grant.py::PILOT_REPETITIONS` is `(5,)`, `protocol.json` -> `pilot.repetitions` is `5`,
and `protocol.json` -> `trials.clearance_scopes.pilot.repetitions` is `[5]`.

No workload was executed, no measurement exists and no threshold is changed by this proposal.

## 1. Reason

The registered applied conclusion is a 1.10× net speedup at `N = 10`, with the lower bound of the
95 % interval at least 1.10× (inclusive). The registered pilot scope is `N = 5` only and the
`PILOT STOP` / `PILOT PASS` gate has no economic threshold. Asking the same 20 frozen pilot
workloads for `N = 10` in the same pilot run lets the gate check both the registered `N = 5`
measurement-integrity gate and the `N = 10` practical bar before spending on the 180 extension
specifications. It is one additional registered repetition count on the same frozen pilot
workloads, trials, contracts and arms.

## 2. Exact change proposed

1. `PROTOCOL.md` §8 `Clearance` row: the pilot grant admits the 20 pilot workloads at
   `N = 5` and `N = 10` instead of `N = 5` only.
2. `PROTOCOL.md` §11: the pilot runs at `N = 5` and `N = 10`; the existing `N = 5` gate is
   unchanged and is evaluated first; a separate `N = 10` pilot criterion is added:
   * `S_net(10) >= 1.10` with the lower bound of the 95 % interval at least 1.10× (inclusive),
     over the same 20 pilot workloads, 10 paired trials, median over trials and paired bootstrap
     (10 000 resamples, seed `20261209`), interval never widened towards the point estimate;
   * `p_eligible(10) >= 9.09 %` is an arithmetic stop, reported with `S_cond(10)` (diagnostic
     only, never deciding);
   * any verified correctness failure stops execution immediately;
   * a missing required observation, unmeasured guard cost or other missing evidence is
     `INCOMPLETE`, never zero and never a pass;
   * probe drift above 10 % invalidates the trial and stops the run;
   * all four controls, full verification under each contract and both direct repeats for
     controlled contracts apply at both repetition counts.
3. `protocol.json` proposed fields (only on adoption):
   * `pilot.repetitions`: `5` -> `[5, 10]` (or keep `5` as the gate count and add
     `pilot.repetition_set: [5, 10]`; the registered choice must be one explicit field);
   * `pilot.repetitions_note`: the `N = 5` gate is unchanged and the `N = 10` practical bar is
     an additional pilot criterion;
   * `trials.clearance_scopes.pilot.repetitions`: `[5]` -> `[5, 10]`;
   * `trials.clearance_scopes.pilot.denies_other_repetition_counts`: stays `true`;
   * `thresholds`: unchanged (`primary_speedup: 1.1`, `primary_at_n: 10`, `interval: 0.95`,
     `guard_ceiling: 1.1`, `guard_ceiling_zero_cost: 1.0`, `pilot_requires_guard_ceiling: false`);
   * `decision_states`: unchanged, all seven states in the same priority order;
   * a new amendment record with `supersedes_measurements: false`,
     `population_changed: false`, `thresholds_changed: false`, `execution_authorised: false`.
4. `harness/grant.py`: `PILOT_REPETITIONS` becomes `(5, 10)` and a pilot grant must name both
   repetition counts in the registered order. The stronger inspection must keep refusing any
   other count and any extension workload.
5. `harness/decision.py` and `harness/verifier.py`: the pilot evidence type and the pilot gate
   remain separate from full-study evidence. Either both repetition counts are reconstructed and
   returned together with a clear `N = 5` gate result and `N = 10` practical-bar result, or the
   amendment is rejected as not implementable without changing the full-study decision. No
   change to the full-study decision rule is proposed.
6. `tests/`: synthetic harness regressions for the grant, schedule, verifier and decision at both
   repetition counts; no workload execution.

## 3. What is unchanged

* The primary registered threshold: **1.10× on `S_net` at `N = 10`** with the 95 % interval
  lower bound at least 1.10× (inclusive). No threshold is lowered or raised.
* The registered `N = 5` pilot gate: `S_net(5) >= 1.00×`, all 20 pilot workloads accounted for,
  zero incorrect hits, zero unresolved oracle disagreements, all four controls, 100 % verified
  claims, host drift at most 10 %, independent reconstruction and zero spend.
* `p_eligible` below **9.09 %** is an arithmetic stop.
* Any verified correctness failure stops execution immediately.
* A missing observation or an unmeasured guard cost gives **INCOMPLETE**, never zero.
* Probe drift above **10 %** invalidates the trial and stops the run.
* The interval rule and the **seven decision states** in their priority order.
* The population (200 specifications, 20 pilot, 10 families, 140 native / 40
  compiler-runtime-v1 / 20 allocator-entropy-v1), the contracts, the three arms, the trial count
  (10 per workload and repetition count), the seed (`20261209`), the paired estimator, the
  oracle, the controls, the pre-state rule and every prohibition.
* Zero spend, local host only, no paid compute.

## 4. Volume and cost if adopted

20 pilot workloads × 10 paired trials × 3 arms × (5 + 10) repetitions = 9,000 arm invocations:
3,000 at `N = 5` and 6,000 at `N = 10`, plus the four controls and the host probes. All are on the
same qualified host, with zero spend. No competitor or external service is needed.

## 5. Conditions before adoption

1. Independent review of this document and of the exact `PROTOCOL.md` and `protocol.json` edits.
2. Implementation of the grant, schedule, verifier and pilot-evidence changes with synthetic
   tests only, and confirmation that the full-study decision and every threshold are unchanged.
3. A new revision that records A-17 as adopted, reseals the artifacts, and states that A-17 was
   issued before any grant or invocation.
4. A separate clearance grant that names `(5, 10)`. Without that grant the pilot remains refused.

## 6. Current status

**NOT ADOPTED.** The registered pilot scope is `N = 5` only. `protocol.json` ->
`proposed_amendments` records A-17 as `PREPARED FOR REVIEW`, `adopted: false`, `applied: false`.
No code, registration or threshold was changed. No workload ran.
