# TraceJIT research state

Generated 2026-12-01T19:16:39Z · commit `cba722404cfe` · branch `research/phase16-continuous-discovery` · profile `local-research`

## Last activity

- Last verified experiment: `E15-REPAIR-0002` (EMPIRICAL_IMPROVEMENT)
- Last independent reproduction: `E15-VERIFY-0001` (bundle digest matches: None, cost matches: None; )

## Verified discoveries

- check-both-then-rebuild is the cheapest verified policy in the enumerated space
- cone-intersection verification costs a fraction of full recomputation at equal exactness
- scan-free boundary repair is unsound; the only sound repair in the action space is fallback

## Counterexamples retained

- `wrong-result`: result differs from the oracle
- `wrong-result`: result differs from the oracle
- `wrong-result`: result differs from the oracle

## Compute

- budget: 3600s, consumed: 5.6s, evaluations: 133

## Open blockers

- stage 8 blocked: no solver

## Recommended next actions

- close the top-k repair question by adding an exact-order action and measuring its cost
- activate max flow only when a compiled solver is available
- run the scheduler for several cycles and confirm evidence carry-over
