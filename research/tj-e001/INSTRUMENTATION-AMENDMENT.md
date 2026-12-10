# TJ-E001 instrumentation schema amendment (revision 1.3.4)

Status: **REGISTERED FOR REVIEW. NOT APPLIED. PROVIDER NOT APPROVED.** No
instrumentation was enabled and no economic workload was executed. This
document is the schema amendment submitted for independent review. It does not
authorise instrumented execution.

Review item E001-B7.4. The unchanged production CLI does not expose the nine
registered cost components exactly. Four have no exact source: `recording`,
`fallback`, `contract_preparation` and `persistent_storage`. The feasibility
matrix in `INSTRUMENTATION-FEASIBILITY.md` records the evidence.

## Scope of the amendment

The amendment narrows only the diagnostic component schema. It does not change
the primary estimand, the population, the thresholds, the seed, the trials, the
repetition counts or the correctness and eligibility rules.

Mandatory and unchanged:

* end-to-end measured cost `t_k` for every invocation, taken from the
  subprocess span;
* whole-population net speedup `S_net` over the complete registered population;
* correctness and eligibility, reconstructed from original observations;
* rejection of missing, malformed or contradictory evidence.

Secondary diagnostic, only from audited available counters:

* phase measurements that map to one measured span;
* `guard_validation` as the measured guard-validation plus guard-recheck total,
  but only under the disjointness rule below;
* total measured validation cost as a bounded diagnostic.

Explicitly unavailable:

* `recording`, `fallback`, `contract_preparation` and `persistent_storage`;
* the safely removable part of guard cost, unless a measured removable bound
  exists.

## Exact counter mapping

Each reported counter must name one measured span. No counter may be inferred
from a difference, copied from an aggregate or relabelled.

| Reported counter | Measured span | Rule |
| --- | --- | --- |
| `cache_creation` | `cache_prepare_ns` | Include `sqlite_open_ns` and `sqlite_schema_ns` only when they are disjoint from `cache_prepare_ns`; otherwise subtract the nested spans. |
| `lookup` | `lookup_key_ns` | Add `sqlite_query_ns` and `record_decode_ns` only when disjoint; decode belongs to lookup. |
| `guard_validation` | `guard_validation_ns` | Add `guard_recheck_ns` only when the recheck span is disjoint; if it is nested, subtract it. |
| `restoration` | `cas_restore_ns` | Report only restored-path work; delivery is excluded. |
| `delivery` | `stdio_replay_ns` | Add `present_ns` only when disjoint; `--json` presentation may be zero and must be measured, not assumed. |
| `cache_creation` sub-span | `process_startup_ns`, `cli_parse_ns` | Never charged to a component; they stay inside end-to-end cost only. |

Unavailable components are represented as `null` with a nonempty `reason`
string. They are never represented as zero.

## Overlap rules

1. No measured duration may be counted in two phases.
2. A nested span is subtracted from its containing span before reporting.
3. `guard_validation = guard_validation_ns + guard_recheck_ns` is valid only
   when the two spans are disjoint. Otherwise the nested part is subtracted and
   the subtraction is recorded.
4. `cache_prepare_ns` may contain the SQLite spans. The overlap audit must
   establish containment before any sum is reported.
5. `decision_persist_ns` covers decision persistence only. It is not a source
   for miss recording, trace recording or a separate persistent-storage
   component.
6. The sum of reported phases must not exceed the measured end-to-end
   `t_k`. A sum above `t_k` is an experiment defect.

## Instrumentation overhead

The amendment requires an A/B control:

* A: the controlled arm without phase instrumentation;
* B: the same controlled arm with the approved instrumentation settings;
* both arms use the same frozen inputs, pre-state, cache state and repetition
  count.

The measured overhead is `B - A` at the same coordinate. It is either subtracted
from each reported phase with the subtraction recorded, or reported separately
as `instrumentation_overhead_ns`. It is never silently included in a component.
The phase-timing environment variables must be constant for every repetition of
one arm and trial, because the inherited environment is part of the cache
identity.

## Guard ceiling

`Smax,guard` may use only a measured removable guard-cost bound. Total measured
validation cost is not a removable bound. If no measured removable bound
exists, `Smax,guard` is unavailable. The decision is then `INCOMPLETE`, never
`SUPPORTS FURTHER RESEARCH`.

## Conditions before application

1. Independent review of this amendment.
2. Approval of the exact provider entry point, implementation digest and
   effective configuration.
3. The overlap and overhead controls above implemented and tested.
4. A report statement that unavailable subdivisions are unavailable.

Until every condition is met, `harness/adapter.py` refuses every controlled
economic record and `harness/experiment.py::_require_approved_instrumentation`
refuses every run. The pilot remains 0 of 200.
