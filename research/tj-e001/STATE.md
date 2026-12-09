# TJ-E001 state

**Decision: PREREGISTERED, execution not cleared.**

The protocol (`PROTOCOL.md`, revision 1.2.0) and the population (`population.json`, 200
specifications, 10 families, 20 pilot) are frozen at base `ed18578`, tree `6b727a6e`, before any
execution. The artifact SHA-256 values are in `protocol.json`, and the orchestrator fills them after
the corpus and harness files are committed.

Revision 1.1.0 applied review corrections E001-B1 (headline aggregate is the ratio of total costs
over the whole population, with equal frozen demand weights) and E001-B2 (two separate ceilings:
eligibility share and removable guard cost). Revision 1.2.0 applies E001-B3 to E001-B12: cumulative
measured cost accounting, executable frozen inputs and provenance, an unseen-specification
extension instead of a false family-disjoint claim, a frozen pilot rationale, three separate
baseline arms, a frozen runner, an executable oracle, missing-workload accounting, frozen competitor
criteria, and seven decision states. No measurement existed at any revision, so nothing is
superseded. Population ids, families, contracts and counts are unchanged.

## Not done

- No workload was executed. No pilot run exists.
- No timing was measured. No eligibility, reuse, overhead, break-even or ceiling number exists.
- No competitor was installed, run or compared. Firebuild availability is untested.
- No input file was materialised from the registered generators, so `corpus/input-manifest.json` has
  no measured hashes yet.

## Open items before a run

1. Orchestrator: fill the artifact hashes in `protocol.json` and re-check them.
2. Host pinning: record kernel, filesystem, CPU count, load and the built `tracejit` binary hash in
   `environment.json`.
3. Input materialisation: produce every input from `corpus/generators.py`, record its SHA-256 in
   `corpus/input-manifest.json`, and confirm the manifest matches before the pilot.
4. Firebuild: check whether it can be built and run under the same output contract on this host; if
   not, record COMPETITOR UNAVAILABLE. It must not be scored.
5. Independent re-review of revision 1.2.0 across the protocol, the harness and the verifier tests.
6. Pilot clearance: the 20-workload pilot at `N = 5` runs only under new clearance, then an
   independent pilot evidence audit, then the 180 extension specifications.

Correctness before performance stays binding. A positive economic result would be a precondition for
a later, separately reviewed proposal. It would not authorise guard optimisation or admission
weakening.
