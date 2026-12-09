# TJ-E001: eligibility-weighted reuse economics

This study measures whether verified reuse pays for itself at the repetition counts a developer or a
CI job actually performs, on a frozen family-disjoint population of 200 safe command/workload
instances, weighted by admission eligibility and costed end to end: recording, guard validation,
restoration, misses and refusals included.

It measures economic viability only. It does **not** authorise guard optimisation, admission
weakening, a contract change or a production change, and it makes no speed claim on selected hits.

**Current state: PREREGISTERED, execution not cleared.** The protocol and the population were
frozen before any run. No pilot, no full run, no competitor comparison and no measurement exists
yet. See `STATE.md`.

| File | Content |
| --- | --- |
| `PROTOCOL.md` | frozen protocol, revision 1.2.0: contracts and baseline arms, cumulative measured cost, whole-population net aggregate, break-even, eligibility ceiling and guard ceiling, outcome classes, population and provenance, frozen runner, executable oracle, pilot acceptance gate, frozen competitor criteria, decision states, authorisation sequence |
| `population.json` | frozen corpus manifest: 200 specifications in 10 families, 20 pilot, each with an executable generator specification, a preparation command and one applicable contract; the 180 non-pilot specifications are an unseen-specification extension |
| `protocol.json` | machine-readable freeze: base, counts, cumulative cost model, trials, seed, outcome classes, decision states, thresholds, acceptance gate, competitor policy, prohibitions, artifact SHA-256 |
| `STATE.md` | decision line and the explicit list of what has not been done |

## How a later run must proceed

1. Materialise every input from `corpus/generators.py` and confirm `corpus/input-manifest.json`.
2. Only after new clearance, run the 20-workload pilot at 5 repetitions under the applicable
   contracts with the frozen runner, and evaluate the acceptance gate in `PROTOCOL.md` §11. Stop and
   report if any condition fails.
3. After the pilot passes and an independent evidence audit completes, run the 180 extension
   specifications at `N = 1, 2, 5, 10, 100`, paired and randomised, with forced-hit and forced-miss
   controls.
4. Verify every claimed hit against a fresh execution under its own contract.
5. Cost every outcome cumulatively, keep every refusal and miss, and compute `S_net(N)` (headline),
   `S_cond(N)` (conditional diagnostic), `N*`, `Smax,eligible` and `Smax,guard` exactly as defined
   in the protocol.
6. Compare with native rerun and, where present and matched, Firebuild. Mark unsupported workloads
   as unsupported.

No file in this directory may be edited after a run starts. A change is a new revision that
supersedes earlier measurements.
