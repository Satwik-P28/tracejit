# TJ-E001: eligibility-weighted reuse economics

This study is a synthetic workload economics census. It asks whether verified reuse pays for itself
at the repetition counts a developer or a CI job performs, on a fixed population of 200 registered
command specifications across ten descriptive workload families, costed end to end: recording,
guard validation, restoration, misses and refusals included.

It measures economic viability only. It does **not** authorise guard optimisation, admission
weakening, a contract change or a production change, and it makes no speed claim on selected hits.

**Current state: PREREGISTERED. Bounded implementation repair incomplete. Production integration
and pinned-host preparation unverified. Execution not authorised.** Revision 1.3.5 corrects the
eleven partly resolved or open findings of the independent review of 1.3.4. It isolates the
controlled-contract transitions, corrects the phase mapping, completes test-mode isolation, binds
the provider entry point and module source, reconciles attempts exactly, verifies every pre-state
blob, retains original cold-report and explanation bytes, reconstructs the exact mutation, gives
correctness precedence across failure paths, and makes per-N break-even admissibility-aware. No
pilot, no full run, no competitor comparison and no measurement exists. See `STATE.md`.

## Scope

"TJ-E001 is a prospective, fixed-population synthetic workload economics census of 200 registered
command specifications across ten descriptive workload families. Three specifications incorporate a
pinned public zlib artifact; the remaining specifications use constructed inputs. The study estimates
end-to-end reuse economics under equal specification demand, registered execution contracts, and a
pinned production implementation and host environment. It does not estimate the distribution of
real-world developer workloads, public CI/build coverage, production adoption economics, or universal
TraceJIT performance. The 20-workload pilot is a feasibility and measurement-integrity gate. The
remaining 180 specifications are an unseen-specification extension, not an independent
family-disjoint confirmation population. Independent review has approved this narrower scope for
TJ-E001 only. The broader public CI/build evaluation requirement in issue #76 remains outstanding."

The population is diverse by construction, not representative by demonstrated sampling.

| File | Content |
| --- | --- |
| `PROTOCOL.md` | frozen protocol, revision 1.3.5: contracts and mixed-contract policy, raw records, cumulative measured cost, whole-population net aggregate, sustained break-even, eligibility ceiling and guard ceiling, outcome classes, population and provenance, input preflight, frozen runner, executable oracle and controls, pilot gate, frozen competitor criteria, decision states, authorisation sequence |
| `population.json` | frozen corpus manifest: 200 specifications in 10 families, 20 pilot, each with an executable generator specification, a preparation command and one applicable contract |
| `protocol.json` | machine-readable freeze: base, counts, cost model, trials, seed, outcome classes, decision states, thresholds, acceptance gate, mixed-contract policy, grant binding, guard-instrumentation status, implementation inventory, competitor policy, prohibitions, artifact SHA-256 |
| `corpus/generators.py` | frozen input generator implementation, derived-fixture recipes and registered file metadata |
| `corpus/input-manifest.json` | expected path, kind, size, SHA-256, mode, owner, group, mtime and symlink target for every input (76 configurations, 3,048 filesystem entries) |
| `corpus/derived-manifest.json` | materialised derived-fixture hashes, sizes, modes, ownership, timestamp, source provenance and toolchain fingerprint |
| `corpus/pinned-artifacts.json` | pinned zlib 1.3.1 identity and per-layout file metadata |
| `corpus/command-map.json` | frozen command-to-fixture mapping for all 200 specifications |
| `corpus/prepare.py` | `author` (manifest creation) and `preflight` (read-only execution preparation) |
| `corpus/validate.py` | static command-to-fixture mapping validation (no semantics claim) |
| `corpus/approved-environment.json` | approved host pin; `UNPINNED` until an independent reviewer records it, including the effective `PATH` and both complete `contract_builds` entries |
| `corpus/reviewer-key.json` | pinned reviewer Ed25519 public key; `UNPINNED` until the independent reviewer records it |
| `INSTRUMENTATION-AMENDMENT.md` | diagnostic-narrowing schema amendment; registered for review, not applied, and no provider is approved |
| `harness/model.py` | observation-based raw records, derived oracle state and independent setup fields |
| `harness/adapter.py` | production-compatible invocation, report parsing and guard-instrumentation validation |
| `harness/grant.py` | independently issued clearance grant bound to the reviewed artifacts |
| `harness/experiment.py` | single frozen execution entry point and incremental evidence writer |
| `harness/controls.py` | four concrete executable correctness controls |
| `harness/runner.py` | restored pre-states, independent setup spans, sandbox and cache lifecycle |
| `harness/oracle.py` | observation digests, pre-state restoration and preserved oracle status |
| `harness/accounting.py` | trial-level totals, median bootstrap and sustained break-even |
| `harness/verifier.py` | independent correctness and economic reconstruction with a decision |
| `harness/decision.py` | verifier-issued full-study evidence and a separate pilot gate |
| `STATE.md` | decision line and the explicit list of what has not been done |

## How a later run must proceed

1. A separately reviewed research-only guard-instrumentation procedure must be approved and the
   registered-for-review schema amendment applied. Without it no controlled economic record can be
   produced, because the unchanged CLI does not expose the nine components.
2. Record the collected host pin, tested binary SHA-256 and both complete `contract_builds` entries
   in `corpus/approved-environment.json` with status `APPROVED`.
3. Materialise every input into a clean isolated directory outside the study tree with
   `corpus/prepare.py author`, build the derived fixtures on the same host with an explicit `--out`
   outside the study tree, then run `corpus/prepare.py preflight --root <dir> --derived-build <dir>`.
   Reproduce and compare the committed `corpus/derived-manifest.json` and
   `corpus/pinned-artifacts.json`; never rewrite them. Do not commit a newly authored candidate
   manifest after the freeze. Stop if preflight fails. Never regenerate the expected hashes to fit
   the bytes.
4. Run `corpus/validate.py preflight`. This checks static mappings only.
5. Only after an independently issued grant, run the 20-workload pilot at 5 repetitions with
   `harness/experiment.py:run_experiment` and evaluate the pilot gate in `PROTOCOL.md` §11. Stop and
   report if any condition fails.
6. After the pilot passes and an independent evidence audit completes, run the 180 extension
   specifications at `N = 1, 2, 5, 10, 100`, paired and randomised.
7. Verify every claimed hit against a fresh execution under its own contract, and recompute every
   total and oracle state from the stored original observations.
8. Cost every outcome from cumulative raw records, keep every refusal and miss, and compute
   `S_net(N)` (headline), `S_cond(N)` (conditional diagnostic), sustained `N*`, `Smax,eligible` and
   `Smax,guard` exactly as defined in the protocol.
9. Compare with native rerun and, where present and matched, Firebuild. Mark unsupported workloads
   as unsupported.

No file in this directory may be edited after a run starts. A change is a new revision that
supersedes earlier measurements.
