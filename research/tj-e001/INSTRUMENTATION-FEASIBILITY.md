# TJ-E001 instrumentation feasibility matrix (revision 1.3.27)

Status: **REGISTERED FOR REVIEW. NOT APPLIED. PROVIDER NOT APPROVED.** No
instrumentation was enabled and no economic workload was executed. This matrix
answers review item B7.4. The schema amendment submitted for independent review
is `INSTRUMENTATION-AMENDMENT.md`; it is registered for review, not applied.

The unchanged production CLI exposes aggregate phase timings only when
`TRACEJIT_PHASE_TIMING=1` is set; the file path comes from
`TRACEJIT_PHASE_TIMING_PATH` (`crates/tracejit-core/src/lib.rs`,
`PhaseTimings`; `crates/tracejit-cli/src/main.rs::write_phase_file`). The
harness does not set either variable today.

The inherited environment is part of the pinned cache identity. Enabling phase
timing therefore changes the identity. Any approved procedure must set the two
variables in the controlled arm only, at a constant value for every repetition
of one arm and trial, and record that they were set. A per-invocation path
would change the identity and suppress the intended hit.

## Matrix

| Requested quantity | Existing measurement source | Required action | Available? |
| --- | --- | --- | --- |
| End-to-end execution | `time.monotonic_ns` in `harness/runner.py::_raw_for` around the subprocess | Preserve. This is the primary `t_k` and is not a production phase. | Yes |
| Cache preparation | `PhaseTimings.cache_prepare_ns`, `sqlite_open_ns`, `sqlite_schema_ns` | Audit attribution. Sum only if the spans are disjoint; otherwise subtract the nested spans. `cache_prepare_ns` may already contain the SQLite spans. | Partly; attribution not yet audited |
| Lookup | `lookup_key_ns`, `sqlite_query_ns`, `record_decode_ns` | Audit attribution. Decode is part of producing a candidate, so it belongs to lookup. | Partly; attribution not yet audited |
| Guard validation | `guard_validation_ns`, plus `guard_recheck_ns` for a second pass | Add the recheck only if disjoint; otherwise subtract the nested span. Report only the measured total guard time. | Yes, as total guard time |
| Restoration | `cas_restore_ns` | Audit attribution. Confirm it covers every restored path and no delivery work. | Partly; attribution not yet audited |
| Delivery | `stdio_replay_ns` and `present_ns` | Avoid double counting. With `--json`, presentation may be zero; measure it, never assume it. | Partly; double-count rule not yet audited |
| Recording overhead | `decision_persist_ns` | Exact attribution required. This field covers decision persistence only. Trace and effect recording during a miss has no separate span. | No exact source for miss recording |
| Refusal and fallback overhead | None. The report carries `cache_decision`, `decision_reason` and `reasons`, but no time span. | Exact attribution required. | **No.** Do not insert zero. |
| Safely removable guard cost | None. Total guard time is measured; the removable subset is not. | Report only a justified measured removable bound, never an exact removable cost inferred from total validation. | **No exact source** |
| Process startup and CLI parse | `process_startup_ns`, `cli_parse_ns` | Keep inside end-to-end only. Do not charge them to a component. | Yes, outside the nine components |

## Mapping to the nine registered components

| Component | Source | Result |
| --- | --- | --- |
| `cache_creation` | `cache_prepare_ns` + SQLite spans, after overlap audit | Partly |
| `recording` | `decision_persist_ns` only | **Unsupported exactly** |
| `lookup` | `lookup_key_ns` + `sqlite_query_ns` + `record_decode_ns` | Partly |
| `guard_validation` | `guard_validation_ns` + `guard_recheck_ns`, only if disjoint | Yes |
| `restoration` | `cas_restore_ns` | Partly |
| `fallback` | None | **Unsupported** |
| `delivery` | `stdio_replay_ns` and `present_ns`, after the double-count rule | Partly |
| `contract_preparation` | `identity_prepare_ns` is identity capture, not contract preparation. No contract-specific span was found. | **Unsupported** |
| `persistent_storage` | `decision_persist_ns` overlaps recording; no separate record-write span | **Unsupported exactly** |

## Exact conditions

1. No phase may be counted twice.
2. A nested span is subtracted from its containing span before reporting.
3. `guard_validation = guard_validation_ns + guard_recheck_ns` only if the two
   spans are disjoint.
4. The sum of reported phases must not exceed measured `t_k`.
5. Instrumentation overhead is measured by an A/B control at the same
   coordinate. It is subtracted with the subtraction recorded, or reported
   separately as `instrumentation_overhead_ns`.
6. An unavailable component is `null` with a reason, never zero.

## Consequence

The existing production interface cannot support four of the nine registered
components exactly: `recording`, `fallback`, `contract_preparation` and
`persistent_storage`. It supports `guard_validation` directly. The other four
are only partly attributable and need an audit of overlapping spans.

No component value may be synthesised, copied from the aggregate, or set to
zero. No production code may be changed to satisfy this schema. A pre-execution
amendment that narrows the diagnostic component set while keeping the primary
end-to-end `S_net` estimand is the only route this amendment recommends.
`INSTRUMENTATION-AMENDMENT.md` is registered for review, not applied.

Until it is approved, `harness/adapter.py` refuses every controlled economic
record, and `_require_approved_instrumentation` refuses every run.
