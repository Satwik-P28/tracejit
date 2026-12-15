# TJ-E001 state

**State: `BLOCKED_ON_HOST_QUALIFICATION`. PREREGISTERED. Bounded implementation repair complete (Stages C and D). Host-independent findings closed. Host pin UNPINNED and host-dependent. Execution not authorised.**

The protocol (`PROTOCOL.md`, revision 1.3.27), the population (`population.json`, 200
specifications, 10 families, 20 pilot) and the artifact hashes are frozen at base `ed18578`, tree
`6b727a6e`, before any experimental execution. Revision 1.3.27 is the host-independent closure
revised as amendment A-18. It reconciles one revision identifier `1.3.27` across the protocol, the
record model, the grant and every document; it prepares reviewer-owned key registration; it
reviews the guard ceiling; it prepares amendment A-17 for review without adopting it; and it
records input-preparation digests and competitor availability. It changes no population id,
family, contract, count, demand weight, pilot membership, seed, trial count, repetition count or
threshold. It grants no clearance.

The 1.3.5 review resolved two findings (B8.2 and B10.2), partly resolved eight and left B7.4
open. The complete pilot bundle is built by the full runner, control producer and
contract-reference producer, written by the evidence writer and accepted by `verify_run_bundle`
with disposition `PILOT PASS`. Stage C is complete. The bundle is synthetic: it is not a pilot
run, it executes no workload and it makes no measurement. Nothing here is independently reviewed
yet. The only remaining open finding is the host pin: missing audited runtime builds and missing
Landlock support, plus absent host-materialised inputs, keep the state
`BLOCKED_ON_HOST_QUALIFICATION`. A cloud-container class is not the registered host pin and was
not substituted.

## Stage C: producer-generated synthetic pilot bundle (complete)

- `tests/test_pilot_bundle_integration.py` drives `experiment.run_experiment` with a
  non-test-mode grant. The schedule, the trials, the controls, the contract references, the
  evidence writer and the blob store are the production implementations. Only external process
  execution (a process double for the CLI and for direct commands) and test-only approval
  boundaries (approved host pin, grant loading, reviewed artifact digests, input preflight,
  unapproved guard-instrumentation procedure, audited `contract_builds`) are substituted. No
  trial record, control result or contract attempt is built by hand.
- Accepted evidence: 200 trial records (10 trials at the 20 registered pilot workloads), 3,000
  arm invocations (N=5, 3 arms, 200 trials), complete coverage, four controls reconstructed from
  their frozen definitions and passing, no incorrect hit, decision `PILOT PASS`.
- Boundary repaired: `harness/controls.py` retained `stdout_hex`/`stderr_hex` but named the
  stream digests only `process_*_sha256`, so the verifier's byte binding failed for every control
  attempt. The producer now also records `stdout_sha256` and `stderr_sha256`. The verifier is
  unchanged and no check was weakened.
- Seal: `protocol.json` was resealed. Only `controls_sha256` and `tests_sha256` changed. No
  population id, family, contract, count, demand weight, pilot membership, seed, trial count,
  repetition count, threshold or decision rule changed, and the revision number did not change.
- The bundle is synthetic and no economic workload was executed. Two `derived` pilot inputs
  (E001-121, E001-131) use a deterministic stand-in tree because the pinned toolchain and the
  pinned zlib artifact are absent on this host. The records and pre-state manifests are still
  produced by the runner from that stand-in; this is fixture setup, not evidence construction.
- Integration test evidence: the first run
  `python3 -m unittest tests.test_pilot_bundle_integration -v` failed in 163.686 s at the control
  attempt byte binding; the final run on the committed files passed in 182.783 s.

## Stage D: adversarial acceptance of the producer baseline (complete)

- `tests/test_stage_d_adversarial.py` generates the accepted producer bundle once, in
  `setUpClass`, through the same producer as the integration test, and confirms `PILOT PASS`.
  Each case copies that baseline and mutates only the named bytes or records. No trial,
  control or contract record is built by hand. All test-only approval boundaries stay active.
- Eight categories, with the asserted disposition:
  1. contract report contradiction — `test_contract_report_contradiction` rewrites an original
     native-engine report and keeps its embedded copy; rejected with `disagrees with the
     embedded evidence`.
  2. transition contradiction — `test_transition_contradiction` rewrites the original report
     bytes, their digests and their embedded copy so the decision says `Executed`, and the only
     remaining contradiction is the registered `verified_reuse` transition; rejected with
     `transition decision disagrees`.
  3. direct-output contradiction — `test_direct_output_contradiction` changes a direct
     contract attempt's retained stdout; rejected with `does not match the delivered stream`.
  4. attempt completeness — `test_attempt_completeness` removes a `process` attempt
     (`has no process attempt at its accepted retry`) and duplicates one
     (`repeats the process attempt at retry 0`).
  5. diagnostic integrity — `test_diagnostic_integrity` changes retained diagnostic bytes and
     keeps the old digest; rejected with `diagnostic bytes do not match their digest`.
  6. control reconstruction — `test_control_reconstruction` changes a retained cold report
     decision and re-signs the summary; rejected with `cold report decision contradicts its
     original bytes`.
  7. invocation identity — `test_invocation_identity` substitutes the target command executable
     hash in a retained explanation and re-signs its three digests; rejected with `target
     executable identity contradicts the retained explanation`. The engine digest and the
     runtime identity are approved material and are not substituted.
  8. correctness precedence — `test_correctness_precedence` rewrites the delivered stream,
     its digest, the retained CLI report and the trial observation together, so the original
     process evidence supports the claim, and deletes an unrelated control attempt. The
     returned report keeps `CORRECTNESS FAILURE` with the workload identifier despite the
     structural defect. A summary that contradicts the original process report is refused and
     is not a correctness failure; an `incorrect_hit` label with no failing observation is
     refused with `incorrect hit without a failing observation`.
- Verifier and instrumentation corrections exposed by the suite (additive; no check removed
  or relaxed): B8.4 exact phase/retry multiplicities and per-attempt diagnostic byte
  reconstruction; B10.3 delivered output, exit status, invoked mechanism, cache and working
  directory bound across raw attempts and evidence blocks, and observed-reuse controls now
  reconstruct their retained cold report like the miss controls; B7.2 content pre-state
  equality for the content transition; B7.4 attempt coordinates reconstructed from attempt
  ids or fields and unique participation; B9.4 retained report name, explanation identity and
  approved binary digest must agree; B12.1 correctness aggregated locally from trial and
  control evidence before any structural return.
- Fixtures follow the corrected contract: `tests/helpers.py` and `tests/test_pilot_gate.py`
  retain production-shaped cold report bytes, and `tests/test_regression_137.py` emits the
  durable `process` attempt and diagnostic digest. No implementation requirement was
  weakened to accommodate them.
- Seal: `protocol.json` is resealed for `verifier_sha256`, `instrumentation_sha256` and
  `tests_sha256` only. No population id, family, contract, count, demand weight, pilot
  membership, seed, trial count, repetition count, threshold or decision rule changed, and
  the protocol revision number did not change.
- Full suite: `python3 -m unittest discover -s tests -t . -v` passed.

## Revision 1.3.27: host-independent findings closed, host qualification left

- **One revision identifier.** `harness/model.py::REVISION`, `protocol.json` -> `revision`,
  `implementation.revision`, `pins.revision`, `pins.record_revision`, the authorisation sequence,
  `corpus/approved-environment.json`, `corpus/reviewer-key.json` and the current documentation all
  name `1.3.27`. The 1.3.26 three-way mismatch (record 1.3.4, document 1.3.26, README/STATE body
  1.3.11) is closed by amendment A-18. No scientific parameter changed. The manifest-format
  revision `1.3.2` in the three fixture manifests is separate and unchanged.
- **Reviewer key registration prepared, reviewer-owned.** `REVIEWER-KEY-REGISTRATION.md` records
  the reviewer-only procedure. `corpus/reviewer-key.json` stays `UNPINNED` with `public_key: null`,
  `registration_owner: independent-reviewer` and `operator_may_generate_key: false`. The operator
  did not generate, hold or write a key.
- **Guard instrumentation review.** `GUARD-INSTRUMENTATION-REVIEW.md` verifies the deficit: the
  threshold is 1.10× (`harness/decision.py::GUARD_CEILING_THRESHOLD`), a measured zero guard cost
  gives exactly 1.00× (insufficient), and an unmeasured guard cost leaves `smax_guard` absent and
  the decision `INCOMPLETE`. Two gaps were closed: `harness/reporting.py::trial_row` now requires
  an explicit `guard_measured` boolean, and `harness/verifier.py` no longer defaults a missing
  `guard_measured` flag to measured. A missing or false flag is never counted as zero.
- **Amendment A-17 prepared, not adopted.** `AMENDMENT-A-17.md` contains the full proposal to
  extend pilot repetitions from `(5,)` to `(5, 10)`. `harness/grant.py::PILOT_REPETITIONS` stays
  `(5,)`, `protocol.json` -> `pilot.repetitions` stays `5`, and `protocol.json` ->
  `proposed_amendments` records A-17 as `PREPARED FOR REVIEW`, `adopted: false`, `applied: false`.
- **Preparation records.** Input preparation without workload execution is in
  `INPUT-PREPARATION.md` and `INPUT-PREPARATION-RECORD.json`; competitor availability and the
  would-be matched procedure are in `COMPETITOR-AVAILABILITY.md`. No workload, benchmark or
  competitor was executed and no retrieval was made.
- **Tests.** `tests/test_regression_140.py` fails on the previous head `170b6aa` (4 failures and 3
  errors) and passes here. `tests/test_regression_137.py` follows record revision `1.3.27`;
  `tests/test_pilot_gate.py` sets the explicit `guard_measured` flag; `tests/test_regression_133.py`
  passes `guard_measured` to `trial_row`. Seal: `accounting`, `decision`, `model`, `reporting`,
  `verifier`, `tests`, protocol, README, STATE, PROTOCOL and the two pin artifacts are resealed;
  no approval was issued, no pilot ran and no measurement exists.

## Revision 1.3.26: readiness preparation (three reviewer requirements)

- **Evidence-writer and reporting binding closed.** `corpus/seal.py` and `protocol.json` already
  sealed `harness/evidence.py` and `harness/reporting.py`, but `harness/grant.py::ARTIFACT_FILES`
  — the artifact set a grant must name and that `authenticate_run_bundle` enforces — did not bind
  them. The binding now covers every harness and corpus module the seal registers, including the
  evidence writer, the reporting module, the oracle, the controls, the contract-reference producer,
  the registry, the timing module, the production identity, the generators, `prepare.py`,
  `validate.py` and the seal itself. Nothing was removed from the binding.
- **Attempts, final status and the fault log.** No code change was needed: `verify_run_bundle`
  loads `trials.jsonl`, `raw-attempts.jsonl`, `faults.jsonl` and `run.json` and refuses when any of
  them is missing, and `_reconcile_attempts` checks the final status, an abort record, the trial
  count, the exact schedule order, every attempt multiplicity and each fault record's own attempt.
  That coverage is pinned by `tests/test_stage_d_adversarial.py` (`test_attempt_completeness`, the
  R18–R21 retry and fault controls, `test_incomplete_original_attempt_collection`). The gap was the
  binding, not the reconciliation.
- **Controlled-contract reference procedure corrected to the registration, not the reverse.**
  `protocol.json` registers `audited-direct-repeat-v1` with `repeats: 2`, but the producer ran one
  direct execution per transition. `harness/contract_reference.py` now runs two independent direct
  executions per transition, each from the restored pre-state, retains both in the transition
  evidence (`reference_repeats`, `reference_repeat`), refuses when the registered count is not the
  implemented one, and requires the repeats to agree with each other and with the controlled
  delivery. `harness/verifier.py::_verify_contract_reference` rebuilds every repeat from its stored
  blobs and checks its pre-state, environment, contract and three identities before it accepts the
  transition. No threshold changed.
- **Pins named and honestly refused.** `PROTOCOL.md` §16 and `protocol.json` -> `pins` now name the
  host specification, the reviewer key and the check for each. Neither can be set at zero cost on
  this host: the pin needs a tested binary from base `ed18578` and two audited `contract_builds`,
  and the reviewer key belongs to the independent reviewer. Both artifacts stay `UNPINNED` and every
  execution path still refuses.
- **New regressions.** `tests/test_regression_139.py` fails on the previous head `3d86fc7` and
  passes here: seal-to-disk agreement, seal/binding module coverage, the required repeat (missing,
  disagreeing and reuse-claiming cases) and the registered repeat count. `tests/test_regression_138.py`
  now asserts the producer emits the repeat. Fixtures in `tests/test_regression_135.py` and
  `tests/test_regression_137.py` follow the corrected contract.
- Seal: `contract_reference_sha256`, `grant_sha256`, `protocol_md_sha256`, `tests_sha256` and
  `verifier_sha256` are resealed, and `pins` is registered. No population id, family, contract,
  count, demand weight, pilot membership, seed, trial count, repetition count, threshold or
  decision rule changed. No approval was issued, no pilot ran and no measurement exists. The
  readiness record is `READINESS.md`.

## Revision 1.3.25: a private trusted population

- **R24-B1, unaliased trusted population.** The reconstruction retained by the snapshot was the same
  mutable object the returned context carried, so a caller could change the family attribution
  through `context.population`, pass an unchanged population argument that satisfied both retained
  bindings, and have the mutated object consumed as the trusted one. The grant boundary now builds
  two reconstructions from the authenticated declared data and manifest: one for the returned
  context and a private one for the snapshot. Production verification consumes the private one, so a
  caller-visible mutation cannot reach the attribution used for scoring. The binding is unchanged.
- **Tests.** One new Stage D control: an authenticated context whose returned population has only
  its `_by_id` family changed, followed by a call with the clean population. The secondary entry
  point accepts it and its totals equal the unmutated run, and break-even returns the same estimates
  for the mutated context as for a clean one. The R23-B1 regression is unchanged.
- **Documentation.** The token-copy wording now says that copying an unchanged token does not itself
  cause a refusal; the refusal applies when a checked authorisation field changes. Seal:
  `verifier_sha256` and `tests_sha256` only. No scientific parameter changed, no approval was
  issued, no execution ran and corpus ownership qualification was not run.

## Revision 1.3.24: trusted population reconstruction

- **R23-B1, effective population binding.** `Population` derives `self.specs` and `self._by_id`
  from the declared data, and family and contract attribution is read from that derived state, so a
  digest of `data` and `manifest` alone did not cover what production verification consumes.
  `authenticate_run_bundle` now reconstructs the population from a deep copy of the authenticated
  declared data and manifest, and the snapshot retains that trusted reconstruction, its declared
  digest and its effective binding (ids, specification tuples, family and contract attribution, and
  the pilot and full scope sets). `verify(production=True)` refuses a population whose effective
  binding differs from the snapshot, then scores against the trusted reconstruction. In this revision
  that reconstruction was the same object the context returned, which revision 1.3.25 corrects.
- **Trial counts.** The repetition count and the per-workload trial count are derived from the
  authenticated schedule. The header's `expected_trials` counts scheduled entries, so it is no
  longer read as a per-workload count and is never compared with one.
- **Wording.** The context comparison is described as what it is: the effective authorisation fields
  that the boundary enforces (scope, environment fingerprint, binary digest, runtime identity
  digest, PATH, scheduled entry count and schedule binding), not every field of the context object.
- **Tests.** One new Stage D control: a population whose declared data and manifest are unchanged but
  whose `_by_id` family and contract change is refused before scoring with `the verified population
  classification is not the authenticated population`. Seal: `verifier_sha256` and `tests_sha256`
  only. No scientific parameter changed, no approval was issued, no execution ran and corpus
  ownership qualification was not run.

## Revision 1.3.23: retained authorisation and mandatory host-probe coverage

- **R22-B1, retained authorisation.** `authenticate_run_bundle` now retains what it authorised as one
  immutable `_AuthorizedSnapshot` (scope, environment fingerprint, binary digest, runtime identity
  digest, PATH, population digest, schedule binding, trial count), keyed by a per-run token that only
  identifies the snapshot. A secondary verification reads the snapshot, not the fields of the caller's
  object, and also requires the effective authorisation fields it enforces to equal it.
  Changing a checked authorisation field, for example with `dataclasses.replace(context, ...)`,
  yields `the authenticated run context was modified after authentication` before any evidence is
  scored; copying an unchanged token does not itself cause that refusal. The population is retained
  as a digest, so mutable population data cannot be changed under an existing authorisation. No new
  signature scheme and no duplicated authentication.
- **R22-B2, mandatory host-probe coverage.** The shared production boundary now derives the required
  host-probe count from the authenticated schedule (`len(schedule) + 1`). A missing count is filled
  from the schedule instead of staying optional; a different count is refused. `verify_break_even`
  calls the same boundary, so it can no longer omit the count.
- **Assertions.** The caller-mapping control asserts `requires the authenticated run context`; the
  break-even control asserts `controlled-contract reference evidence`.
- **Stale fixture repaired.** `tests/test_regression_137.py` built its durable attempts without the
  execution identity that revision 1.3.22 began to bind. The fixture now records the approved PATH in
  that identity; no verifier check was weakened and the test passes again.
- **Tests.** Three new Stage D controls: a context field replaced by `dataclasses.replace` (refused); a
  shortened authenticated schedule replaced by copying, refused inside break-even before any estimate;
  two positive host timings with otherwise complete evidence, refused by both the secondary entry point
  and break-even. Seal: `verifier_sha256` and `tests_sha256` only. No scientific parameter changed, no
  approval was issued, no experimental workload ran and corpus ownership qualification was not run.

## Revision 1.3.22: contradictory retry evidence and the authenticated context

- **R21-B1, contradictory fault evidence.** `_retry_authorization` now inspects a fault record that
  names the supporting attempt at another invocation coordinate. That record contradicts the
  coordinate binding, so it authorizes nothing; the local path can no longer authorize on the record
  the global reconciler would reject. Retry indices must be exact integers: `False` and `0.0` are
  refused for the supporting attempt and for the fault record. The shared helper and the one retry
  policy are unchanged; only their validation is narrower.
- **R21-B2, authenticated secondary context.** The primary authentication is now one function,
  `authenticate_run_bundle`, which loads the committed population, the approved environment, the
  reviewed artifacts and the signed grant, and returns an `AuthenticatedRunContext`. `verify_run_bundle`
  uses it. `verify(production=True)` and `verify_break_even` accept only that context; a
  caller-supplied mapping is refused, however consistent it is. `verify_break_even` needs one context
  for every populated N. No signature scheme, grant format or scientific parameter changed, and the
  authentication logic is not duplicated.
- **Tests.** `tests/test_stage_d_adversarial.py`: one identity at two coordinates; a boolean retry; a
  floating-point retry; a caller mapping instead of an authenticated context; a coherently substituted
  run header refused at the grant boundary; break-even without contract-reference evidence. The two
  positive cases use the context the primary boundary authenticates. The R19-B1 other-coordinate case
  now asserts the stricter `another invocation coordinate` reason.
- Seal: `verifier_sha256` and `tests_sha256` are resealed. The other 31 registered hashes and the
  non-hash protocol content are unchanged. No scientific parameter changed, no approval was issued, no
  experimental workload ran and corpus ownership qualification tests were not run.

## Revision 1.3.21: unambiguous retry authorization and an authenticated secondary context

- **R20-B1, unambiguous retry authorization.** `_retry_authorization` requires exactly one failed
  retry-zero process attempt with a valid identity and exactly one fault record for that invocation.
  The record must name that attempt, carry retry zero, set `reattempted` to true and give a failure
  reason. A second failed attempt, a second record, or an unexplained record makes the support
  ambiguous, and ambiguity authorizes nothing. The reconciler and the local validator call this one
  helper; the local validator no longer keeps a membership rule of its own.
- **R20-B2, authenticated secondary production context.** `verify(production=True)` now requires the
  authenticated run header. The recorded environment must reconstruct its fingerprint and equal the
  verified environment; the frozen `PATH` must equal the recorded `PATH` and the verified `PATH`; the
  header binary digest must equal the verified engine digest; the schedule length and its
  reconstructed digest must equal the header trial count and schedule digest; and every original
  trial attempt must retain an execution identity whose `PATH` is the approved `PATH`.
  `verify_break_even` requires a header at every populated N, and `verify_run_bundle` passes the
  header it authenticated from the grant.
- **Break-even regression.** `verify_break_even` now returns the measured per-N estimates beside the
  aggregate. The complete-evidence Stage D case asserts the N=5 estimate is complete, admissible and
  has a measured `S_net` above 1.0 (3.696 on the synthetic baseline), not an aggregate status string.
- **Tests.** Five new Stage D cases: two failed retry attempts; an unexplained fault record; a
  secondary call without a run header; a tampered schedule context; attempts that retain another
  `PATH`. The strengthened break-even case asserts the measured admissibility.
- Seal: `verifier_sha256` and `tests_sha256` are resealed because those files changed. The other 31
  registered hashes and the non-hash protocol content are unchanged. No scientific parameter changed,
  no approval was issued and no experimental workload ran. Corpus ownership qualification tests were
  not run because the owner has not authorised them.

## Revision 1.3.20: validated retry authorization and one production evidence policy

- **R19-B1, the fault record must authorize the retry.** `_retry_authorization` replaces bare
  attempt-identity membership. The supporting attempt must be a failed retry-zero process attempt
  with a valid identity. Its fault record must name that attempt, carry retry zero, set
  `reattempted` to true and give a failure reason. Duplicate records for one attempt are refused.
  A record with no identity, or one that names another invocation, authorizes nothing. Both the
  reconciler and the local validator call this helper; there is no second retry policy.
- **R19-B2, one production evidence policy.** `verify(production=True)` now requires the original
  blob store and manifest verification. It derives the required controlled-contract set from the
  registered population and scope, refuses without reference evidence for every required
  contract, requires the approved PATH, and reuses `_verify_contract_reference` for semantic
  reconstruction. `verify_break_even` passes the same evidence and PATH. The primary boundary
  passes the same PATH from the run header.
- **Documentation corrected.** Retry authorization is a validated fault record, not the presence
  of an identity. `verify_break_even` raises for structurally invalid evidence or a missing input
  collection at a populated N. A structurally valid but economically inadmissible repetition
  marks the estimate incomplete; it does not raise. Only complete admissible evidence at every
  registered N computes break-even.
- Seal: `verifier_sha256` and `tests_sha256` are resealed because those files changed. The other 31
  registered hashes and the non-hash protocol content are unchanged. No scientific parameter
  changed and no approval was issued.

## Revision 1.3.19: registered retry evidence and one production boundary

- **R18-B1, registered retry authorization.** `_local_invocation_validity` accepts only retry 0 and
  retry 1. Retry 1 requires a failed attempt at retry 0 whose identity appears in the fault
  records, which are passed into local reconstruction. The accepted process and observation
  attempts stay bound to the accepted retry. The positive case is produced by `execute_trial` and
  the runner's infrastructure-fault path, so the failed attempt, the fault record and the accepted
  attempts are the producer's own. Revision 1.3.20 replaces the identity membership rule with
  validation of the record itself.
- **R18-B2, one production verification boundary.** `verify(production=True)` requires the
  original attempts, the fault records, the final status and the schedule, and it calls the one
  complete reconciliation boundary (`_reconcile_attempts`) before it derives anything. A
  correctness-specific validator is not a substitute for that boundary. `verify_break_even`
  requires the same reconciled evidence at every populated N. Structurally invalid evidence or a
  missing input collection raises; a structurally valid but economically inadmissible repetition
  marks its estimate incomplete.
- **Stage D.** New direct entry-point cases: unregistered retry two; retry one without its fault
  record; producer-shaped authorized retry with incorrect reuse; complete secondary verification;
  missing native attempts; missing raw control attempts; contradictory attempt duration;
  break-even with incomplete evidence; break-even with complete evidence. The out-of-range index
  case now moves the fresh side with the TraceJIT side, so the index range is the only defect.
- Seal: `verifier_sha256` and `tests_sha256` are resealed because those files changed. The other 31
  registered hashes and the non-hash protocol content are unchanged. No population id, family,
  contract, count, demand weight, pilot membership, seed, trial count, repetition count, threshold
  or decision rule changed, and no approval was issued.

## Revision 1.3.18: reference stream, invocation and secondary evidence binding

- **R17-B1, reference stream binding.** `_control_correctness_evidence` now compares the direct
  reference attempt's own `stdout_sha256` and `stderr_sha256` with the reference observation it
  explains. A substituted observation, manifest, blob and delivered digest is refused because the
  unchanged process bytes are the original stream. Raw copies must also carry the same registered
  phase, not only the same attempt identity.
- **R17-B2, complete invocation binding.** `_local_invocation_validity` requires a non-negative
  integer index inside the registered repetition count, so a trial registered at N cannot
  establish invocation N. It selects the process attempt at the accepted retry, so a failed
  retry-0 attempt may sit beside the accepted retry-1 attempt. It requires both accepted attempts
  to describe an observed process, binds their pre-state digests to each other and to the
  invocation pre-state, and still accepts a valid incorrect reuse after a recorded retry.
- **R17-B3, secondary verification.** `verify(production=True)` rejects an empty attempt
  collection, reconciles the complete original attempt evidence before it returns a report, and
  turns every local exclusion into an evidence problem. `verify_break_even` refuses an empty
  attempt collection at any repetition that has records. Complete authenticated attempt evidence
  passes every existing gate.
- **Stage D.** Five new cases: a coordinated reference substitution that also moves the delivered
  digests; an invocation index at the repetition count; supporting pre-states that disagree with
  the invocation; a valid incorrect reuse after a recorded retry that carries its fault record;
  and an incomplete original attempt collection. `tests/test_regression_133.py` now also asserts
  that an explicitly empty attempt collection is refused.
- Seal: `verifier_sha256` and `tests_sha256` are resealed because those files changed. The other 31
  registered hashes and the non-hash protocol content are unchanged. No population id, family,
  contract, count, demand weight, pilot membership, seed, trial count, repetition count, threshold
  or decision rule changed, and no approval was issued.

## Revision 1.3.17: correctness evidence and evidence boundaries

- **R16-B1, control reference reconstruction.** `_control_correctness_evidence` selects exactly one
  delivered attempt and exactly one reference attempt by their registered identities
  (`control:<kind>:delivered` and `control:<kind>:reference`), reconstructs both from their retained
  bytes, and requires the reference attempt's delivered streams and exit status to be the reference
  observation it explains. A substituted reference observation, with a manifest and blob that agree
  with it, is refused because the unchanged direct process bytes contradict it.
- **R16-B2, one gate for every kind.** The correctness gate runs before the control-kind branch, so
  `forced_hit_readonly`, `forced_hit_output`, `forced_miss_read` and `forced_miss_output` share the
  same validator. The ordinary return path no longer derives a correctness violation from the
  summary; a forced-hit incorrect reuse is established only through the gate.
- **R16-B3, fail-closed supporting evidence.** Local validity requires an empty problem list, so a
  missing manifest or a corrupt blob cannot pass while the observation itself is well formed. It
  binds the retained attempt identity to the accepted observation attempt, requires the fresh
  reference manifest and pre-state to be the fresh arm's, and reconstructs against the
  authenticated schedule. `verify()` now filters every incorrect hit it counts during structural
  verification through the same local validator, so a claim without supporting evidence is not
  established even when no other structural check failed.
- **R16-B4, remaining boundaries.** Contract resolution is bound to the retained environment, which
  must reconstruct its declared digest and equal the approved `PATH`. A coordinated substitution of
  the `PATH` and an executable with its genuine digest is refused by that binding.
  `verify(production=True)` refuses without the original attempts, and `verify_break_even` requires
  attempts at every repetition that has records. The real environment artifact stays unapproved.
- **Stage D.** Eleven new cases: substituted reference observations for both a hit control and an
  output hit control; a valid forced-hit incorrect reuse; a forced-hit report, raw attempt and
  reference that each contradict their own evidence; a missing supporting manifest; a corrupt
  supporting blob; a mismatched fresh pre-state; a mismatched retained attempt identity; an
  incorrect reuse outside the registered schedule; and a coordinated contract `PATH` and executable
  substitution. `tests/test_regression_133.py` also asserts that both secondary production helpers
  refuse without attempt evidence.
- Seal: `verifier_sha256` and `tests_sha256` are resealed because those files changed. The other 31
  registered hashes and the non-hash protocol content are unchanged. No population id, family,
  contract, count, demand weight, pilot membership, seed, trial count, repetition count, threshold
  or decision rule changed, and no approval was issued.

## Revision 1.3.16: production equivalence and correctness precedence

- **R15-B1, runtime serialization and collection.** `runtime_identity_bytes()` now rebuilds the
  nested `stdin` enum in declaration order as well as the outer struct, so a retained mapping with
  sorted keys serializes to the same bytes. Credentials are validated as `u32` and limits and the
  stdin length as `u64`. `stdin_identity_for` is reproduced, including its refusals: an
  uninspectable or unreadable source raises instead of becoming `unfingerprintable`, and the
  unfingerprintable reason is the production text with the link target and the full `st_mode` in
  octal. The process-wide collection cache is removed because credentials, limits and stdin can
  change; a caller that needs one identity collects it once and retains it. BLAKE3 finalization no
  longer consumes the hasher's stack. `tests/test_production_identity.py` now checks the literal
  `serde_json` bytes and its independently computed digest, and the 29-size differential evidence
  is committed as `tests/data/blake3-differential.json`, generated by the official BLAKE3 Python
  bindings 1.0.12 with the input construction and streaming pattern recorded there.
- **R15-B2, executable resolution and wire forms.** `resolve_executable` reproduces the pinned Rust
  component count, so `./command` is joined to the execution working directory instead of searched
  on `PATH`, and relative and empty `PATH` entries are evaluated against the execution working
  directory, never the verifier's. The explanation's `Vec<OsString>` argv and `os_map` environment
  are decoded from the actual serde wire form (`{"Unix": [bytes]}` and pairs of it); plain strings
  are refused. Resolver tests use a working directory different from the verifier's.
- **R15-B3, contract binding.** Each controlled transition now binds its target evidence to the
  registered command, resolves it from the transition's recorded environment and execution
  working directory, requires the resolved path to be the retained path and re-hashes the artifact.
  The validated record and the engine and runtime digests are also required in every embedded
  attempt. A coordinated substitution of another existing executable with its real digest is
  refused by the path binding, not by a digest mismatch.
- **R15-B4, approved boundary.** `REQUIRED_IDENTITY_KEYS` adds `execution_runtime_identity`,
  `runtime_identity_sha256`, `runtime_identity_algorithm` and `host_fingerprint` to the
  approved-environment schema. `load_approved_environment(require_identity=True)` and
  `verify_environment(..., require_identity=True)` require and reconstruct them, the run-bundle
  boundary compares them field by field, and the host fingerprint is recomputed from the recorded
  host fields. `verify()` and `verify_break_even()` refuse production use without authenticated
  engine and runtime identity digests. No approval was issued: the committed
  `corpus/approved-environment.json` is unchanged and still unapproved.
- **R15-B5, local correctness precedence.** One local supporting-evidence validator now covers each
  trial invocation and each control correctness claim. It requires the exact observation and
  process attempt cardinality at the accepted retry, attempt bytes that reconstruct their own
  digests, agreement between raw and embedded control attempts, a parsed report that carries the
  claimed reuse, the delivered stdout, stderr and exit status, a reference reconstructed from its
  own original bytes, observation, pre-state and blob integrity, and a recomputed oracle state.
  A contradiction inside that evidence refuses the claim; an unrelated defect does not suppress a
  valid one. The six mandatory adversarial cases are in `tests/test_stage_d_adversarial.py`.
- Seal: `environment_sha256`, `experiment_sha256`, `production_identity_sha256`,
  `verifier_sha256` and `tests_sha256` are resealed. `controls_sha256` and
  `contract_reference_sha256` are unchanged because those files did not change. The BLAKE3
  differential transcript is registered as `blake3_differential_sha256`, so the declaration set
  grows from 32 to 33 artifacts; that is a provenance registration. No population id, family,
  contract, count, demand weight, pilot membership, seed, trial count, repetition count,
  threshold or decision rule changed.

## Revision 1.3.15: production identity and local evidence validity

- **B9.4/B7.2, actual production identity.** `harness/production_identity.py` now begins from the
  pinned Rust types. The target command executable digest is BLAKE3 (`hash_reader`,
  `crates/tracejit-guards/src/lib.rs` lines 227-242), not SHA-256. The execution runtime identity
  is the production `RuntimeIdentity` struct (`crates/tracejit-effects/src/lib.rs` lines
  1330-1370) with its exact fields, declaration order, tagged `stdin` enum, unsigned limits and
  compact `serde_json` bytes; its digest is BLAKE3 over those bytes. The host environment
  fingerprint (CPU, filesystem, toolchain, PATH) is separate approval material and is never
  compared with a runtime identity. Sources are recorded in `IDENTITY-SOURCES.md`.
- **Target identity evidence.** Every control and controlled-contract transition retains
  independently established target evidence: registered argv[0], resolved absolute path, byte
  length, algorithm and BLAKE3 digest. The verifier resolves the command again from the
  explanation's recorded environment, re-reads the artifact, and compares the explanation's
  `executable_hash` with that fact. This is resolution-time artifact identity, not a claim about
  the inode a running process executed. A missing engine, target or runtime record, a substituted
  digest, a wrong algorithm or a host-shaped runtime identity is a rejection.
- **B12.1, local evidence validity.** Correctness is reconstructed at the individual invocation
  boundary from the original report bytes, the raw attempts and the fresh reference evidence:
  report parse, engine decision, reuse flag, delivered streams, exit status, manifest and blob
  reconstruction, process/observation agreement and a recomputed oracle state. One invalid
  invocation no longer suppresses a valid incorrect reuse in the same trial. Unsupported
  observations are returned with their coordinate and reason; whole trials are not filtered.
- **B10.3/B8.4, control and contract reconstruction.** A control's claimed reuse flag must be the
  decision its original report carries, the cold report may not claim reuse, and a control
  correctness claim whose delivered report, streams or observation contradict it is refused.
  Control diagnostic bytes are cross-checked against the raw attempt record. Controlled-contract
  transitions bind the parsed report to the transition observation and the direct side to the
  reference observation, including the reuse decision.
- **Stage D.** Eight categories plus the bounded residuals: substituted contract target digest,
  SHA-256 instead of BLAKE3, host-shaped runtime schema, missing runtime evidence, a summary and
  an attempt digest that agree with each other but contradict the original report, a valid
  incorrect reuse with an invalid sibling invocation, a contradictory control correctness claim,
  a control reuse flag contradicting its report, and simultaneous trial and control failures.
- Seal: `protocol.json` is resealed for the artifacts whose files changed in this revision:
  `environment_sha256`, `controls_sha256`, `contract_reference_sha256`, `verifier_sha256` and
  `tests_sha256`. The new identity implementation is registered as
  `production_identity_sha256`, so the declaration set grows from 31 to 32 artifacts; that is a
  provenance registration, not a scientific parameter. No population id, family, contract, count,
  demand weight, pilot membership, seed, trial count, repetition count, threshold or decision
  rule changed. Ownership metadata and the protocol revision number are unchanged.

## Revision 1.3.14: Stage D correction and Stage E closure

- **B9.4, production identity.** The production CLI report does not emit `binary_sha256` or
  `runtime_identity`; those synthetic-only fields are removed from the engine, the control
  records and the verifier requirement. Three identities are now distinct and separately
  bound. The engine digest is the approved pin, authenticated by the grant and the run header.
  The target command executable is the retained explanation's `executable_hash`, and it must
  equal the digest the producer computed for the command it ran. The runtime identity is the
  approved host pin's own runtime identity, retained as `runtime_identity_sha256`. The same
  three are retained per controlled-contract transition.
- **B12.1, correctness priority.** `verify_run_bundle` reconstructs correctness only from
  trial summaries whose raw attempts reproduce the delivered streams, the exit status and the
  engine decision. A summary that contradicts the original process record is excluded, so it
  cannot establish an incorrect reuse. Valid trial and control identifiers are aggregated into
  one disposition; economic admissibility stays separate.
- **B8.4, attempt lifecycle.** A retry at 1 requires a failed attempt at retry 0 and the fault
  record that names it. Diagnostic bytes are reconstructed in the trial, control and
  contract-reference namespaces. The process and observation records must describe the same
  invocation: identical retained streams, exit status, diagnostics and pre-state.
- **B10.3, mechanism and control reconstruction.** The execution mechanism is derived from the
  registered comparison side (`run` is engine, `reference` is direct), not from the claimed
  label. The cold and delivered control report bytes must reproduce their observations.
- **B7.2, contract identity.** Each controlled transition retains and binds the engine, target
  and runtime identities in its evidence block and in every attempt.
- **B7.4, instrumentation roles.** Each pair names its registered conditions
  (`phase_instrumentation_off` as baseline, `phase_instrumentation_on` as instrumented), each
  retained attempt carries its own condition and arm, and a duplicate or missing attempt
  identity is refused. No amendment is applied.
- Fixtures follow the corrected contract: the production-shaped CLI report, the three retained
  identities and the registered instrumentation roles are recorded in `tests/helpers.py`,
  `tests/test_pilot_gate.py`, `tests/test_regression_133.py`, `tests/test_regression_135.py`
  and `tests/test_regression_137.py`. No verifier check was weakened.
- Seal: seven registered artifacts changed, each because its file changed:
  `experiment_sha256`, `controls_sha256`, `contract_reference_sha256`,
  `instrumentation_sha256`, `environment_sha256`, `verifier_sha256` and `tests_sha256`. The
  other 24 artifact declarations and the non-hash protocol content are unchanged. No
  population id, family, contract, count, demand weight, pilot membership, seed, trial count,
  repetition count, threshold or decision rule changed, and the protocol revision number did
  not change.

## Workstream A: experiment feasibility

- **B7.2, controlled references.** The fresh and native direct arms are compared on semantically
  relevant observations in the reachable baseline path. A controlled contract must name a complete
  `contract_builds` entry: audited build id, executable path and SHA-256, runtime path and SHA-256.
  The actual files are hashed and compared; a nonempty label is not a build binding. The direct-repeat
  procedure is an audited empirical reference, not a claim of universal controlled-runtime
  equivalence. The historical contract checks are registered as their own procedure.
  *Limit:* no approved pin, no audited build and no production contract run exists.
- **B7.4, diagnostic narrowing.** `INSTRUMENTATION-AMENDMENT.md` is a registered-for-review schema
  amendment. It keeps end-to-end `t_k`, whole-population `S_net`, correctness and eligibility
  mandatory; available phase counters are secondary; unavailable components are `null` with a
  reason; overlap, subtraction and A/B overhead rules are explicit. A guard ceiling needs a measured
  removable bound, otherwise the decision is `INCOMPLETE`. *Limit:* not applied and no provider is
  approved.

## Workstream B: execution and evidence boundaries

- **B8.2, grant boundary and key validation.** A test-mode grant cannot reach a production-capable
  adapter or subprocess invoker. Ed25519 key validation rejects small-order public keys, and RFC 8032
  standard vectors are checked. *Limit:* the reviewer key is `UNPINNED`; no grant can be
  authenticated.
- **B8.3, instrumentation and schedule identity.** The approved identity binds the exact
  instrumentation entry point, class source and effective configuration, not the whole containing
  file. The guard-profile subset is frozen separately and compared for exact equality; the ordinary
  pilot remains 200 paired trials. *Limit:* no approved instrumentation and no pinned host.
- **B8.4, durable attempts.** Each attempted invocation is persisted immediately after its process
  result and before parsing, instrumentation or retry work. Original stdout, stderr, diagnostics,
  timing, attempt coordinates and filesystem observations are retained. An exception records that no
  process was observed; it does not fabricate empty streams. The production verifier reconciles raw
  attempts with accepted trials. *Limit:* exercised with synthetic invokers only.
- **B9.4, cold explanation binding.** The original cold production report is retained. The
  explanation must match its execution id, registered command and cache identity, so an explanation
  from another execution cannot be substituted. *Limit:* the production explanation path has not
  run.
- **B10.2, pre-state bytes.** Original pre-state bytes and manifests are stored for delivered,
  reference and control pre-states, and the verifier checks the blobs. *Limit:* tested with a
  temporary store; no production run has written one.
- **B10.3, complete run bundle.** Production verification loads the committed population and
  approved pin itself, checks the final status, fault log, incremental attempt records, ordered trial
  coordinates, binary identity and schedule against the authenticated grant, and rejects a
  caller-supplied population or artifact set. *Limit:* no production bundle exists.
- **B10.4, controls.** The output negative control restores the pristine output-absent state before
  mutation. Cold correctness is compared with an independent native reference. The exact mutation
  is reconstructed from original before-and-after bytes. *Limit:* synthetic control evidence only.
- **B12.1, correctness priority.** Available correctness evidence is checked before a
  structural-failure disposition. Established incorrect reuse gives `CORRECTNESS FAILURE`; missing or
  invalid mandatory observation gives `INCOMPLETE`; a failed control without established incorrect
  reuse gives a failed pilot gate or `INCOMPLETE`. *Limit:* no engine reuse has been observed.
- **B12.3, break-even and ceiling.** Verified per-N measurement estimates are separate from the
  full-study decision at `N = 10`. Break-even is reconstructed from complete authenticated
  measurements across the registered grid. An eligibility ceiling of one is represented explicitly
  as unbounded, without a nonfinite JSON number. *Limit:* no measured estimate exists.

## Input preparation (not experimental execution)

- The committed manifest covers **76 input configurations** and **3,048 filesystem entries**:
  2,854 regular files, 5 symlinks and 189 directories, with **39,415,338** registered regular-file
  bytes. Every entry registers kind, bytes, SHA-256, mode, uid, gid, mtime and symlink target.
- The revision 1.3.2 repair run retained a passing preflight for 76 configurations, 3,048 entries
  and six derived files with matching hashes, metadata, toolchain fingerprint and `build-log.json`.
  That evidence is revision-scoped and was not re-created in this session.
- A fresh preflight attempt here reports missing material: `/tmp/tj-e001-inputs-v131`,
  `/tmp/tj-e001-derived-v132` and `/tmp/tj-e001-artifacts/zlib-1.3.1.tar.gz` do not exist. This is
  missing material. It does not by itself prove the preflight code is correct.
- Preparation must not require committing a newly authored candidate manifest after the freeze.
  `corpus/prepare.py author` writes a candidate outside the study tree for comparison only;
  `build-derived` must also write outside the committed tree; `preflight` compares the materialised
  root with the committed manifests and never rewrites one.
- `corpus/validate.py preflight` passes for all 200 static command-to-fixture mappings. This does
  not prove command semantics, Makefile target validity, script behaviour or executable success.

## Static verification (not experimental execution)

- The stdlib unit tests cover the changed paths: controlled build binding and reachable
  fresh/native comparison, strict key validation, test/production grant separation, exact
  instrumentation identity, frozen guard-profile schedule, immediate attempt retention, cold
  explanation binding, pre-state blobs, complete bundle reconciliation, control state and mutation
  reconstruction, correctness priority, per-N estimates and the unbounded ceiling.
- The artifact hashes in `protocol.json` match the committed files after resealing. The seal now
  includes `harness/evidence.py` and `harness/reporting.py`.

## Not done

- No economic workload was executed. No pilot run exists and no full run exists. The accepted
  synthetic bundle is not a pilot run and cannot substitute for one.
- No timing was measured. No eligibility, reuse, overhead, break-even or ceiling number exists.
- No competitor was installed, run or compared. Firebuild availability is untested.
- No approved environment pin is registered; `corpus/approved-environment.json` is `UNPINNED`.
- No reviewer public key is pinned; `corpus/reviewer-key.json` is `UNPINNED`.
- No guard-instrumentation procedure is approved, so a controlled economic record cannot yet be
  produced.
- No clearance grant exists. No independent implementation review of revision 1.3.27 has happened.
- The generated and derived inputs are not committed. They must be materialised and preflighted on
  the pinned execution host before the pilot.

## Open items before a run

1. Independent executable implementation review of revision 1.3.27 on the new head, with complete
   artifact hashes.
2. Independent review of `INSTRUMENTATION-AMENDMENT.md`, then application if approved.
3. Host pinning: record the collected pin, both complete `contract_builds` entries and the tested
   binary SHA-256 in `corpus/approved-environment.json` with status `APPROVED`.
4. Reviewer key pinning: record the reviewer Ed25519 public key in `corpus/reviewer-key.json` with
   status `APPROVED`.
5. Input materialisation: `corpus/prepare.py author` into a clean isolated directory outside the
   study tree, `build-derived --out` outside the study tree, then `preflight --root <dir>
   --derived-build <dir>`. Stop on any discrepancy. Do not commit a new candidate manifest.
6. Firebuild: check whether it can be built and run under the same output contract on this host; if
   not, record COMPETITOR UNAVAILABLE. It must not be scored.
7. Pilot clearance: an independently issued grant for the 20-workload pilot at `N = 5`, then an
   independent pilot evidence audit, then the 180 extension specifications.

Correctness before performance stays binding. A positive economic result would be a precondition for
a later, separately reviewed proposal. It would not authorise guard optimisation or admission
weakening.
