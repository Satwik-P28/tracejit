# TJ-E001 state

**Decision: PREREGISTERED, execution pending.**

The protocol (`PROTOCOL.md`, revision 1.0.0) and the population (`population.json`, 200
specifications, 10 families, 20 pilot) are frozen at base `ed18578`, tree `6b727a6e`, before any
execution. Their SHA-256 values are in `protocol.json`.

## Not done

- No workload was executed. No pilot run exists.
- No timing was measured. No eligibility, reuse, overhead, break-even or ceiling number exists.
- No competitor was installed, run or compared. Firebuild availability is untested.
- No input material was generated or hashed beyond the frozen descriptions.
- No production, admission, guard or contract change was made.

## Open items before a run

1. Host pinning: record kernel, filesystem, CPU count, load and the built `tracejit` binary hash in
   an `environment.json` that does not exist yet.
2. Input materialisation: generate the deterministic corpora from their seeds and record each input
   SHA-256, plus the pinned zlib 1.3.1 archive.
3. Firebuild: check whether it can be built and run under the same output contract on this host; if
   not, record it as unsupported. It must not be scored.
4. Runner and oracle: reuse the existing harness and verifier conventions rather than duplicating
   them, and add the forced-hit and forced-miss controls.
5. Pilot gate: run the 20-workload pilot at `N = 5` and evaluate the four gates before any full run.

Correctness before performance stays binding. A positive economic result would be a precondition for
a later, separately reviewed proposal. It would not authorise guard optimisation or admission
weakening.
