# TJ-E001: eligibility-weighted reuse economics

This study measures whether verified reuse pays for itself at the repetition counts a developer or a
CI job actually performs, on a frozen family-disjoint population of 200 safe command/workload
instances, weighted by admission eligibility and costed end to end: recording, guard validation,
restoration, misses and refusals included.

It measures economic viability only. It does **not** authorise guard optimisation, admission
weakening, a contract change or a production change, and it makes no speed claim on selected hits.

**Current state: PREREGISTERED, execution pending.** The protocol and the population were frozen
before any run. No pilot, no full run, no competitor comparison and no measurement exists yet. See
`STATE.md`.

| File | Content |
| --- | --- |
| `PROTOCOL.md` | frozen protocol, revision 1.1.0: contracts, recorded quantities, net cost, whole-population net aggregate, break-even, eligibility ceiling and guard ceiling, population rules, pilot gate, integrity, decision rule |
| `population.json` | frozen corpus manifest: 200 specifications in 10 families, 20 pilot, each with a pinned source and one applicable contract |
| `protocol.json` | machine-readable freeze: base, counts, repetition counts, metric names, formula strings, prohibitions, protocol and population SHA-256 |
| `STATE.md` | decision line and the explicit list of what has not been done |

## How a later run must proceed

1. Materialise every input from its pin and record the SHA-256 of each input file.
2. Run the 20-workload pilot at 5 repetitions under the applicable contract and evaluate the four
   pilot gates in `PROTOCOL.md` §9. Stop and report if any gate fails.
3. Only after the pilot passes, run all 200 workloads at `N = 1, 2, 5, 10, 100`, paired and
   randomised, with forced-hit and forced-miss controls.
4. Verify every claimed hit against a fresh execution under its own contract.
5. Cost every outcome, keep every refusal and miss, and compute `S_net(N)` (headline),
   `S_cond(N)` (conditional diagnostic), `N*`, `Smax,eligible` and `Smax,guard` exactly as defined
   in the protocol.
6. Compare with native rerun and, where present and matched, Firebuild. Mark unsupported workloads
   as unsupported.

No file in this directory may be edited after a run starts. A change is a new revision that
supersedes earlier measurements.
