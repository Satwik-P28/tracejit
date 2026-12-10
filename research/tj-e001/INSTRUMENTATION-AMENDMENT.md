# TJ-E001 instrumentation amendment proposal (revision 1.3.3)

Status: **PROPOSAL ONLY. NOT REGISTERED AND NOT APPLIED.** This document is
prepared for independent review before any registration. No instrumentation was
enabled and no economic workload was executed.

Review item E001-B7.4. The unchanged production CLI does not expose the nine
registered cost components exactly. Four of them have no exact source:
`recording`, `fallback`, `contract_preparation` and `persistent_storage`. The
feasibility matrix in `INSTRUMENTATION-FEASIBILITY.md` records the evidence.

## Proposed narrowing

The amendment narrows the diagnostic component set. It does not change the
primary estimand, the population, the thresholds, the seed, the trials or the
repetition counts.

Mandatory, unchanged:

* end-to-end measured cost `t_k` for every invocation;
* whole-population net speedup `S_net` over the complete registered population;
* correctness and eligibility, reconstructed from original observations.

Secondary diagnostic, only from audited available counters:

* `guard_validation` from the measured guard-validation and guard-recheck spans;
* the other phase counters that the feasibility matrix marks as audited and
  disjoint, reported as phase measurements, never relabelled as a protocol
  component.

Explicitly unavailable:

* `recording`, `fallback`, `contract_preparation` and `persistent_storage` stay
  unavailable. No value is fabricated, copied from an aggregate or set to zero.
* the safely removable part of guard cost is not established. Only total
  measured validation cost is reported, as a clearly bounded diagnostic. The
  amendment does not claim that all measured validation cost is removable.

## Conditions before registration

1. Independent review of this proposal.
2. An audited mapping from each reported phase counter to its measured span,
   including every overlap and subtraction rule.
3. A registered implementation digest, checked from the actual source.
4. A statement in the report that unavailable subdivisions are unavailable.

Until every condition is met, `harness/adapter.py` refuses every controlled
economic record and `harness/experiment.py::_require_approved_instrumentation`
refuses every run. The pilot remains 0 of 200.
