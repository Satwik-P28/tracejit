# TJ-E001 state

**Decision: PREREGISTERED. Bounded implementation repair incomplete. Production integration and pinned-host preparation unverified. Execution not authorised.**

The protocol (`PROTOCOL.md`, revision 1.3.9), the population (`population.json`, 200
specifications, 10 families, 20 pilot) and the artifact hashes are frozen at base `ed18578`, tree
`6b727a6e`, before any experimental execution. Revision 1.3.9 is the bounded producer-first repair
authorised by the independent review of revision 1.3.8 at head `022e748`. It changes no population
id, family, contract, count, demand weight, pilot membership, seed, trial count, repetition count or
threshold. It grants no clearance.

The 1.3.5 review resolved two findings (B8.2 and B10.2), partly resolved eight and left B7.4
open. Revision 1.3.9 exercises the actual contract-reference producer with a fake external
process. It repairs the observation tuple, retains reference process results, separates the
owned study from the invoked contract, derives contract attempts from the registered checks,
and binds paired timing to retained attempts. The full producer-to-verifier bundle remains
built by a test fixture, not by the complete runner path. Nothing here is independently
reviewed yet.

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

- No economic workload was executed. No pilot run exists and no full run exists.
- No timing was measured. No eligibility, reuse, overhead, break-even or ceiling number exists.
- No competitor was installed, run or compared. Firebuild availability is untested.
- No approved environment pin is registered; `corpus/approved-environment.json` is `UNPINNED`.
- No reviewer public key is pinned; `corpus/reviewer-key.json` is `UNPINNED`.
- No guard-instrumentation procedure is approved, so a controlled economic record cannot yet be
  produced.
- No clearance grant exists. No independent implementation review of revision 1.3.6 has happened.
- The generated and derived inputs are not committed. They must be materialised and preflighted on
  the pinned execution host before the pilot.

## Open items before a run

1. Independent executable implementation review of revision 1.3.6 on the new head, with complete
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
