# TJ-E001 state

**Decision: PREREGISTERED. Bounded implementation repair incomplete. Production integration and pinned-host preparation unverified. Execution not authorised.**

The protocol (`PROTOCOL.md`, revision 1.3.3), the population (`population.json`, 200
specifications, 10 families, 20 pilot) and the artifact hashes are frozen at base `ed18578`, tree
`6b727a6e`, before any experimental execution. Revision 1.3.3 is the bounded repair of the fourteen
outstanding findings of the independent review of 1.3.2. It changes no population id, family,
contract, count, demand weight, pilot membership, seed, trial count, repetition count or threshold.
It grants no clearance.

## What revision 1.3.3 repaired, with its limits

- **B7.1.** `corpus/validate.py::freeze_argv` is quote-aware. A shell is registered only for an
  explicit `sh -c` or an actual unquoted operator. Quoted sed, awk, jq, glob and `find ... {} +`
  arguments stay direct. The command map has six shell entries and 194 direct entries.
  *Limit:* the rule is statically checked; no command was executed.
- **B7.2.** Both controlled contracts now have a registered fresh-reference procedure,
  `audited-direct-repeat-v1`: independent direct executions of the frozen argument vector from the
  registered pre-state, under the controlled arm environment, with the audited build identity from
  the approved pin and repeats that must agree. The verifier also requires the fresh and native
  direct observations to agree. *Limit:* the procedure is implemented and statically tested, but it
  has never run against the production binary. No approved pin names an audited build identity.
- **B7.4.** `INSTRUMENTATION-AMENDMENT.md` prepares the diagnostic-narrowing amendment for
  independent review. It keeps end-to-end cost, whole-population speedup and correctness/eligibility
  mandatory; available phase counters are secondary; unavailable subdivisions stay unavailable;
  safely removable guard cost is not established. *Limit:* the amendment is `PROPOSED`, not
  registered and not applied. No instrumentation is approved.
- **B8.2.** The grant is authenticated by an Ed25519 signature against the reviewer public key
  pinned in `corpus/reviewer-key.json`. No environment variable or caller argument supplies
  verification material. The execution boundary requires an authenticated `Grant` object; the
  test-only loader accepts only a test-mode grant. *Limit:* the pinned key is `UNPINNED`, so no
  production grant can be authenticated.
- **B8.3.** The instrumentation digest is computed from the actual implementation source, never a
  claimed attribute. The effective `PATH` comes from the approved pin. The signed schedule is the
  registered seeded workload permutation and the registered repetition order; a correctly signed
  but incorrectly ordered schedule is refused. *Limit:* no approved pin exists, so the frozen
  environment is not materialised.
- **B8.4.** The stale retry reference is removed. Every arm and every attempted invocation is
  persisted with its original process observation. A malformed production report is an experiment
  defect, not an infrastructure fault. Host-probe coverage is checked against the frozen schedule in
  the production entry point. *Limit:* the retry path is exercised with a synthetic invoker only.
- **B9.2.** The read-only control compares selected stdout. The output-producing control compares
  the registered destination file's content digest. Both validate the original pre-mutation
  observation manifest. *Limit:* the control path is exercised with a synthetic adapter; the
  production explanation path has not run.
- **B9.4.** The original production `explain` record is retained, bound to the cold execution id,
  and the verifier reconstructs the dependency set from it. If the explanation is unavailable, the
  negative control stays unresolved and the pilot is INCOMPLETE. *Limit:* the production
  explanation path has not been executed here.
- **B10.2.** Production evidence verification requires the original blob store and retained
  pre-state manifests. Missing required metadata is rejected. The verifier reconstructs pre-state
  digests from manifests instead of trusting paired digest strings. *Limit:* the real blob path is
  tested with a temporary store; no production run has written one.
- **B10.3.** `verifier.verify_run_bundle` loads the authenticated grant, immutable run header,
  approved environment and exact schedule together, and refuses a test-mode header or synthetic
  record as production evidence. *Limit:* no production bundle exists to verify.
- **B10.4.** Controls are reconstructed against their frozen `ControlSpec` definitions: command,
  mutation, output path, cold observation, pre-state manifests and the production explanation.
  *Limit:* reconstruction is tested with synthetic control evidence.
- **B12.1.** An independently verified reuse with a failing observation is a correctness failure
  whatever the outcome label. A failed negative control has the same priority. *Limit:* tested
  synthetically; no engine reuse has been observed.
- **B12.2.** The pilot gate consumes the reconstructed controls, host evidence and unresolved
  control evidence. *Limit:* no pilot has run.
- **B12.3.** Conditional speedup is the registered arithmetic mean over eligible workloads inside a
  trial, then the median over trials. Break-even is reconstructed from raw evidence at every
  registered N; caller-supplied estimates are refused. *Limit:* no measured estimate exists.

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
  `preflight` compares the materialised root with the committed manifests and never rewrites one.
- `corpus/validate.py preflight` passes for all 200 static command-to-fixture mappings. This does
  not prove command semantics, Makefile target validity, script behaviour or executable success.

## Static verification (not experimental execution)

- The stdlib unit tests pass (see `protocol.json` `implementation.tests.count`). They cover the
  quote-aware argv rule, the registered fresh procedures, the authenticated grant and pinned key,
  the execution boundary, the retry path, all-arm attempt persistence, malformed-report
  classification, selected-output control comparison, retained explanation reconstruction,
  mandatory blobs and pre-state manifests, the production bundle entry point, frozen control
  reconstruction, correctness priority, the conditional mean and reconstructed break-even.
- The artifact hashes in `protocol.json` match the committed files after resealing.

## Not done

- No economic workload was executed. No pilot run exists and no full run exists.
- No timing was measured. No eligibility, reuse, overhead, break-even or ceiling number exists.
- No competitor was installed, run or compared. Firebuild availability is untested.
- No approved environment pin is registered; `corpus/approved-environment.json` is `UNPINNED`.
- No reviewer public key is pinned; `corpus/reviewer-key.json` is `UNPINNED`.
- No guard-instrumentation procedure is approved, so a controlled economic record cannot yet be
  produced.
- No clearance grant exists. No independent implementation review of revision 1.3.3 has happened.
- The generated and derived inputs are not committed. They must be materialised and preflighted on
  the pinned execution host before the pilot.

## Open items before a run

1. Independent executable implementation review of revision 1.3.3 on the new head, with complete
   artifact hashes.
2. Independent review of `INSTRUMENTATION-AMENDMENT.md`, then registration if approved.
3. Host pinning: record the collected pin, the audited contract build identities and the tested
   binary SHA-256 in `corpus/approved-environment.json` with status `APPROVED`.
4. Reviewer key pinning: record the reviewer Ed25519 public key in `corpus/reviewer-key.json` with
   status `APPROVED`.
5. Input materialisation: `corpus/prepare.py author` into a clean isolated directory outside the
   study tree, `build-derived` on the same host, then `preflight --root <dir> --derived-build
   <dir>`. Stop on any discrepancy. Do not commit a new candidate manifest.
6. Firebuild: check whether it can be built and run under the same output contract on this host; if
   not, record COMPETITOR UNAVAILABLE. It must not be scored.
7. Pilot clearance: an independently issued grant for the 20-workload pilot at `N = 5`, then an
   independent pilot evidence audit, then the 180 extension specifications.

Correctness before performance stays binding. A positive economic result would be a precondition for
a later, separately reviewed proposal. It would not authorise guard optimisation or admission
weakening.
