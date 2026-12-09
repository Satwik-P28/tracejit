# TJ-E001 state

**Decision: PREREGISTERED, implementation complete, execution not cleared.**

The protocol (`PROTOCOL.md`, revision 1.3.2), the population (`population.json`, 200
specifications, 10 families, 20 pilot) and the artifact hashes are frozen at base `ed18578`, tree
`6b727a6e`, before any experimental execution. Revision 1.3.2 is the bounded repair of the twelve findings of
the two-part independent review of 1.3.1. Part one repaired B4.1, B4.2, B7.1, B7.3, B8.1, B8.2
and B8.4. Part two repaired B9.1–B9.4, B10.1–B10.4 and B12.1–B12.3 and added the fourteen
mandatory regression tests. B7.2 (contract-matched fresh procedure for the two controlled
contracts) remains an honest refusal, not an implemented procedure. No 1.3.2 review has run. This
revision grants no clearance and changes no threshold.

## What revision 1.3.2 repaired (part two)

- **B9.1.** The output-producing positive control registers `/bin/sh -c` explicitly and starts its
  second invocation from the registered pre-state, where `output.txt` is absent.
- **B9.2.** The forced-miss controls change the first selected input line, not an appended line.
  The pre-mutation and post-mutation native references are retained and must differ.
- **B9.3.** A control compares the command's delivered bytes from the production report, never the
  engine JSON report.
- **B9.4.** Observed dependency paths come from the production record returned by `explain`. When
  the record does not name them, the control reports that and does not pass.
- **B10.1.** The verifier checks that the embedded fresh reference of item *i* equals the fresh-arm
  observation at the same workload, trial and index. It checks the manifest and pre-state too.
- **B10.2.** Every observation stores a structured manifest, and original bytes go to a
  content-addressed blob store. The verifier reconstructs the seven digests before comparing.
- **B10.3.** The verifier binds every record to the approved environment fingerprint and checks
  the exact registered arm permutation, not merely a permutation.
- **B10.4.** Controls and host stability are reconstructed from their original observations and
  probe timings, not from summaries.
- **B12.1.** An established incorrect hit is preserved when other evidence is malformed. The
  returned disposition stays CORRECTNESS FAILURE.
- **B12.3.** A frozen reporting estimand reconstructs eligibility by execution-time weight inside
  a trial, eligibility changes between trials, conditional speedup, guard headroom, per-contract
  and per-family aggregates, and first and sustained break-even. No ratio mixes aggregation levels.
- **B4.1.** `preflight` requires `--derived-build`. All six derived files must exist, match their
  registered hashes and metadata, and match the toolchain fingerprint and retained `build-log.json`.
  A copied fixture without a retained rebuild record fails.
- **B4.2.** The oracle records the sandbox root as entry `.` and modification times. Every restored
  pre-state is compared entry by entry, including the root and times, with the registered pristine
  input. Times are excluded from delivered-output equality only, because new outputs get new times.
- **B7.1.** `corpus/command-map.json` carries a frozen argument vector and a `shell` flag for each
  specification. A shell appears only where shell interpretation is registered; a direct command
  gets no wrapper.
- **B7.3.** Explicit Always admission is registered under `implementation.admission_policy` and is
  labelled as not default TraceJIT performance.
- **B8.1.** One stable absolute working directory per arm and trial is restored in place before
  every repetition; the cache stays outside it. An integration test checks stable identity inputs.
- **B8.2.** The grant is authenticated by a detached HMAC-SHA256 signature with a key held outside
  the repository. An unauthenticated document is refused, and the grant is checked at the
  execution boundary.
- **B8.4.** The run header is immutable. Host probes and attempted invocations are appended,
  infrastructure faults are distinguished from experiment defects, the retry limit is enforced and
  partial observations are kept.

**Still blocking.** B7.2: only the native fresh reference is implemented; `allocator-entropy-v1`
and `compiler-runtime-v1` have no approved fresh-reference procedure, so their workloads are
refused. B8.3: the entry point still accepts caller-supplied environment and contract objects for
its test path, which the production grant refuses but which the review requires to be removed.

## What revision 1.3.1 repaired

- **B3.** Sequence setup `A_i` is measured by its own span around arm initialisation. The first
  invocation's duration is recorded once, as `t_i,1`, and is never copied into setup. Break-even is
  sustained, not the first local crossing. An integration test supplies known invocation durations
  and checks the exact reconstructed native and controlled totals.
- **B4.** Manifest authoring (`author`) is separate from execution preflight (`preflight`).
  Preflight accepts no manifest path, loads the committed manifests from fixed paths and is strictly
  read-only. It verifies kind, bytes, SHA-256, mode, owner uid, owner gid, modification time and
  symlink target, and rejects an unexpected configuration root or file. The runner runs preflight
  before any experimental subprocess. The command-map claim is limited to static mapping validation.
- **B7.** The adapter invokes `tracejit run --json --contract <contract> -- <command tokens>` with
  preserved argument boundaries. Command output comes from the production report; CLI diagnostics
  are stored separately. Native and controlled environments are separate. The nine guard components
  are not exposed by the unchanged production CLI, so the adapter refuses to fabricate them. No
  research-only instrumentation procedure is approved.
- **B8.** A single entry point (`harness/experiment.py`) constructs the environment pin, preflight,
  sandbox, cache, schedule and adapter. It requires an independently issued grant file bound to the
  reviewed commit, tree, every artifact digest, the environment fingerprint, the binary digest and
  the exact schedule. A test-mode grant can never activate the production adapter. Trials, faults,
  controls, host stability and an abort record are written incrementally. The 10 percent host probe
  and the one permitted infrastructure re-attempt are implemented. The filesystem pin finds the
  containing mount.
- **B9.** The registered pristine input is restored before every invocation, so every repetition
  starts from the same pre-state while the cache is retained. The actual oracle status, its
  mismatches and the original digests are preserved; a failed reuse is recorded as `incorrect_hit`
  or as unusable evidence, never rewritten as PASS. Four concrete controls are registered outside
  the economic pilot: read-only reuse, output-producing reuse, mutated read dependency and mutated
  output dependency.
- **B10.** The evidence stores stdout, stderr, tree and permission digests plus both pre-state
  digests. The verifier recomputes PASS, FAIL or UNRESOLVED from them instead of trusting a claim,
  binds each invocation to its workload, contract, trial and index, preserves failed and incomplete
  trials under `excluded`, and returns a reconstructed decision.
- **B12.** The median is bootstrapped as a median, and the interval is never widened. A separate
  `PilotEvidence` and `decide_pilot` evaluate the 20-workload `N = 5` gate. Evidence is issued only
  by the verifier. The 1.10 threshold is inclusive. Zero measured guard cost gives a ceiling of
  exactly 1.00. Eligibility quantities come from the same trials.

## Input preparation done (not experimental execution)

- The committed manifest covers **76 input configurations** and **3,048 filesystem entries**:
  2,854 regular files, 5 symlinks and 189 directories, with **39,415,338** registered regular-file
  bytes. Every entry registers kind, bytes, SHA-256, mode, uid, gid, mtime and symlink target.
- Derived toolchain fixtures were materialised from the frozen recipes with the pinned local
  toolchain: `main.o`, `util.o`, `util-pic.o`, `app`, `libutil.a` and `libutil.so`. Their hashes,
  sizes, modes, ownership, fixed timestamp, source provenance and toolchain fingerprint are
  committed in `corpus/derived-manifest.json`. The binaries are not committed; they are rebuilt and
  verified on the pinned host.
- The pinned public zlib 1.3.1 archive was verified against
  `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23`. Its archive and flat-source
  layouts are recorded with file metadata in `corpus/pinned-artifacts.json`.
- `corpus/prepare.py preflight --root <dir>` passes on a clean isolated materialisation and fails on
  a changed byte, size, mode, owner, timestamp, symlink target, missing entry, unexpected file or
  unexpected configuration root. It never writes a manifest or a hash.
- `corpus/validate.py preflight` passes for all 200 static command-to-fixture mappings. This does
  not prove command semantics, Makefile target validity, script behaviour or executable success.

## Static verification done (not experimental execution)

- The stdlib unit tests pass (see `protocol.json` `implementation.tests.count`). They cover the
  observation-based record schema, the derived oracle state, the schedule and sandbox, the runner's
  exact totals, the verifier's independent correctness reconstruction, accounting, the median
  bootstrap, sustained break-even, the full-study and pilot decisions, the grant binding, the
  adapter argv and report parsing, and the corpus author/preflight split.
- All twelve required adversarial results are present. Several now exercise the integrated
  production-to-evidence path rather than an isolated helper.
- The artifact hashes in `protocol.json` match the committed files.

## Not done

- No economic workload was executed. No pilot run exists and no full run exists.
- No timing was measured. No eligibility, reuse, overhead, break-even or ceiling number exists.
- No competitor was installed, run or compared. Firebuild availability is untested.
- No approved environment pin is registered; `corpus/approved-environment.json` is `UNPINNED`.
- No guard-instrumentation procedure is approved, so a controlled economic record cannot yet be
  produced.
- No clearance grant exists. No independent implementation review of revision 1.3.2 has happened.
- The instrumentation matrix finds four of the nine components unsupported exactly. No procedure
  is approved, so a controlled economic record still cannot be produced.
- The pinned host preparation could not be re-verified here: the materialised inputs, derived
  build and pinned zlib artifact do not survive in this environment.
- The generated and derived inputs are not committed. They must be materialised and preflighted on
  the pinned execution host before the pilot.

## Open items before a run

1. Independent executable implementation review of revision 1.3.2 on the new head, with complete
   artifact hashes.
2. Separately reviewed research-only guard-instrumentation procedure, then registration in
   `protocol.json`.
3. Host pinning: record the collected pin and tested binary SHA-256 in
   `corpus/approved-environment.json` with status `APPROVED`.
4. Input materialisation: `corpus/prepare.py author` into a clean isolated directory, commit the
   candidate manifest, then `corpus/prepare.py preflight --root <dir>`. Stop on any discrepancy.
5. Firebuild: check whether it can be built and run under the same output contract on this host; if
   not, record COMPETITOR UNAVAILABLE. It must not be scored.
6. Pilot clearance: an independently issued grant for the 20-workload pilot at `N = 5`, then an
   independent pilot evidence audit, then the 180 extension specifications.

Correctness before performance stays binding. A positive economic result would be a precondition for
a later, separately reviewed proposal. It would not authorise guard optimisation or admission
weakening.
