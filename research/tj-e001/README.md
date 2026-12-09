# TJ-E001: eligibility-weighted reuse economics

This study is a synthetic workload economics census. It asks whether verified reuse pays for itself
at the repetition counts a developer or a CI job performs, on a fixed population of 200 registered
command specifications across ten descriptive workload families, costed end to end: recording,
guard validation, restoration, misses and refusals included.

It measures economic viability only. It does **not** authorise guard optimisation, admission
weakening, a contract change or a production change, and it makes no speed claim on selected hits.

**Current state: PREREGISTERED, implementation complete, execution not cleared.** Revision 1.3.0
completes the executable implementation required by the implementation review. No pilot, no full
run, no competitor comparison and no measurement exists. See `STATE.md`.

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
| `PROTOCOL.md` | frozen protocol, revision 1.3.0: contracts and mixed-contract policy, raw records, cumulative measured cost, whole-population net aggregate, break-even, eligibility ceiling and guard ceiling, outcome classes, population and provenance, input verification, frozen runner, executable oracle, pilot acceptance gate, frozen competitor criteria, decision states, authorisation sequence |
| `population.json` | frozen corpus manifest: 200 specifications in 10 families, 20 pilot, each with an executable generator specification, a preparation command and one applicable contract; the 180 non-pilot specifications are an unseen-specification extension |
| `protocol.json` | machine-readable freeze: base, counts, cost model, trials, seed, outcome classes, decision states, thresholds, acceptance gate, mixed-contract policy, input verification, implementation inventory, competitor policy, prohibitions, artifact SHA-256 |
| `corpus/generators.py` | frozen input generator implementation and derived-fixture recipes |
| `corpus/input-manifest.json` | expected path, kind, size and SHA-256 for every input, including derived fixtures and pinned files |
| `corpus/derived-manifest.json` | materialised derived-fixture hashes, sizes, source provenance and toolchain fingerprint |
| `corpus/pinned-artifacts.json` | pinned zlib 1.3.1 identity and per-layout file hashes |
| `corpus/command-map.json` | frozen command-to-fixture mapping for all 200 specifications |
| `corpus/prepare.py` | input materialisation separated from verification |
| `corpus/validate.py` | static command-to-fixture validation |
| `harness/` | raw records, registry coverage, timing, environment pin, runner, accounting, oracle, verifier and decision |
| `STATE.md` | decision line and the explicit list of what has not been done |

## How a later run must proceed

1. Materialise every input into a clean isolated directory and verify it against the committed
   manifest. Stop if verification fails. Never regenerate the expected hashes to fit the bytes.
2. Run `corpus/validate.py validate`. Stop if any command-to-fixture mapping fails.
3. Only after new clearance, run the 20-workload pilot at 5 repetitions under the applicable
   contracts with the frozen runner, and evaluate the acceptance gate in `PROTOCOL.md` §11. Stop and
   report if any condition fails.
4. After the pilot passes and an independent evidence audit completes, run the 180 extension
   specifications at `N = 1, 2, 5, 10, 100`, paired and randomised.
5. Verify every claimed hit against a fresh execution under its own contract.
6. Cost every outcome from cumulative raw records, keep every refusal and miss, and compute
   `S_net(N)` (headline), `S_cond(N)` (conditional diagnostic), `N*`, `Smax,eligible` and
   `Smax,guard` exactly as defined in the protocol.
7. Compare with native rerun and, where present and matched, Firebuild. Mark unsupported workloads
   as unsupported.

No file in this directory may be edited after a run starts. A change is a new revision that
supersedes earlier measurements.
