# TJ-E001 guard-instrumentation and guard-ceiling review (revision 1.3.27)

Status: **REVIEWED. GUARD INSTRUMENTATION REMAINS UNAPPROVED. NOT APPLIED. NO EXECUTION.**

This review verifies how the guard-specific ceiling is measured and how a missing guard measurement
is treated. It found two places where a missing guard measurement could be read as a measured zero
and closed both. The registered threshold and the registered diagnostic amendment are unchanged.

## 1. Registered rule

* `Smax,guard = T_current / (T_current - G)`, with `G` the measured removable synchronous guard
  cost, never assumed (`PROTOCOL.md` §5.2).
* The guard-specific ceiling must independently support at least **1.10×** before guard-order
  research is justified; net benefit alone is not enough and guard headroom alone is not enough
  (`PROTOCOL.md` §12, `harness/decision.py::GUARD_CEILING_THRESHOLD = 1.10`,
  `protocol.json` -> `thresholds.guard_ceiling = 1.1`).
* A measured zero guard cost gives a ceiling of exactly **1.00×**, reported as 1.00×, never as an
  undefined value. It fails the 1.10× headroom threshold.
* An unmeasured guard cost is **INCOMPLETE**, never zero. It can never produce a ceiling of 1.00×
  and never lets the decision reach `SUPPORTS FURTHER RESEARCH`.

## 2. What the code does, verified in this review

1. **Production record source.** The runner calls the configured instrumentation provider for each
   controlled invocation (`harness/runner.py::_raw_for`). The default provider raises
   `InstrumentationUnavailable`; the adapter refuses to invent the nine components and refuses a
   guard cost the CLI does not expose (`harness/adapter.py::GuardInstrumentation`,
   `validate_components`). No procedure is approved in `protocol.json` ->
   `implementation.guard_instrumentation.approved_procedures`, which stays empty.
2. **Per-invocation flag.** The runner records `guard_measured = raw.components is not None`
   (`harness/runner.py::_records`). A failed or missing component measurement therefore has
   `guard_measured = False`, not a default true.
3. **Verifier.** `harness/verifier.py::verify` passes `guard_measured` to
   `harness/reporting.py::trial_row` as the conjunction over every controlled invocation in the
   trial. In revision 1.3.27 the check requires `guard_measured is True` in both the production and
   the independent-verification paths; the earlier non-production fallback
   `item.get("guard_measured", True)` treated a missing flag as measured and is removed.
4. **Reporting.** `harness/reporting.py::trial_row` returns `smax_guard = None` when
   `guard_measured` is false and `guard_measured: false` on the row. Its `guard_measured`
   parameter now has no default: a caller must state it explicitly, so a missing flag cannot be
   silently read as a measured zero. `aggregate` requires every trial row to have
   `guard_measured is True` before it computes a median ceiling; otherwise `smax_guard` is `None`.
5. **Decision.** When the report has no measured ceiling, the verifier adds
   `guard-specific ceiling is not measured` to `incomplete`, and `decide` returns `INCOMPLETE`
   before any positive state (`harness/decision.py::decide`). A measured zero gives
   `smax_guard = 1.0`, which is below 1.10, so a net-benefit case reaches
   `VIABLE, GUARD HEADROOM INSUFFICIENT`, not `SUPPORTS FURTHER RESEARCH`.
6. **Measured value.** `harness/accounting.py::guard_ceiling` and
   `harness/reporting.py::trial_row` implement `T / (T - G)` from measured values only. A guard
   cost at or above the measured controlled total makes the ceiling unavailable (`None`), not a
   negative or infinite ceiling.

## 3. Gaps closed in revision 1.3.27

| Gap found | Where | Fix |
| --- | --- | --- |
| A missing `guard_measured` flag on a raw record was read as measured in the independent verifier path | `harness/verifier.py` (`verify`, trial row construction) | Require `guard_measured is True` for every controlled invocation in every path |
| `trial_row` defaulted `guard_measured` to `True`, so a caller that omitted it counted a zero guard cost as a measured ceiling | `harness/reporting.py::trial_row` | Remove the default and require an explicit boolean; raise `TypeError` for a non-boolean |
| Raw-record fixtures did not always carry the flag | `tests/test_pilot_gate.py`, `tests/test_regression_133.py` | Set the explicit flag in the synthetic fixture; no verifier check weakened |

`harness/model.py` now also refuses a non-boolean, non-null `guard_measured` value.

## 4. Instrumentation amendment status

`INSTRUMENTATION-AMENDMENT.md` remains **REGISTERED FOR REVIEW. NOT APPLIED. PROVIDER NOT
APPROVED.** The review does not approve a provider, does not apply the diagnostic-narrowing schema
amendment and does not enable instrumentation. It only verifies the guard-ceiling rule and the
missing-measurement behaviour. Because no provider is approved, a controlled economic record
cannot yet be produced; the correct result today is refusal, and after a run it would be
`INCOMPLETE` if guard cost were unmeasured. The decision is never allowed to treat an unmeasured
guard cost as zero.

## 5. Tests that pin the rule (synthetic only, no workload)

* `tests/test_regression_140.py::test_unmeasured_guard_cost_is_incomplete_and_never_zero` (fails on
  the previous head `170b6aa`, passes here).
* `tests/test_regression_140.py::test_reporting_trial_row_requires_explicit_guard_measurement`
  (fails on `170b6aa`, passes here).
* `tests/test_regression_140.py::test_guard_ceiling_threshold_is_measured_and_inclusive` pins the
  measured 1.10× ceiling and the inclusive guard threshold.
* `tests/test_regression_135.py::test_b12_3_unmeasured_guard_bound_is_not_a_measured_zero`,
  `tests/test_decision.py::test_zero_guard_cost_gives_one_and_guard_headroom_insufficient`,
  `tests/test_accounting.py` (measured zero gives exactly 1.00×) and
  `tests/test_pilot_gate.py` remain the accepted baseline.

No workload, benchmark or production binary was executed.
