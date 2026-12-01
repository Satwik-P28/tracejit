# Baseline registry

Each baseline states its contract, its owner (this repository), and whether it was verified
against an independent oracle before being used in a comparison.

| name | domain | contract | verified against | cost (mean examinations) |
| --- | --- | --- | --- | --- |
| full sort | top-k | exact top-k | independent full sort | n examinations per query |
| streaming bounded heap | top-k | exact top-k | independent full sort | n examinations per query |
| repeated minimum selection | top-k | exact top-k | independent full sort | k*n examinations per query |
| maintained sorted index | top-k | exact top-k | independent full sort | n examinations once, 2 log n comparisons per changed id |
| guarded | dependency-invalidation | exact digest of the target | recompute_all (unmetered, outside the metered region) | 3137 examinations over 126 cases, 126/126 correct |
| naive | dependency-invalidation | exact digest of the target | recompute_all (unmetered, outside the metered region) | 3584 examinations over 126 cases, 126/126 correct |
| propagate | dependency-invalidation | exact digest of the target | recompute_all (unmetered, outside the metered region) | 16882 examinations over 126 cases, 126/126 correct |
| recompute | dependency-invalidation | exact digest of the target | recompute_all (unmetered, outside the metered region) | 13186 examinations over 126 cases, 126/126 correct |
| stale | dependency-invalidation | negative control: ignores the change; must be rejected | recompute_all (unmetered, outside the metered region) | 0 examinations over 126 cases, 12/126 correct |

## Phase 16 baselines

Implemented in `tj_evolve/baselines16.py`. Each is a faithful implementation of an *idea*, not a port of
an implementation: no third-party source is included, so no licence obligation is created and no
bit-exact reproduction is claimed.

| name | contract | charged | measured (cold / warm vs full) |
| --- | --- | --- | --- |
| `full_recompute` | recompute every node | traversal + examination | 1.0 / 1.0 |
| `target_directed` | recompute the target's cone | traversal + examination | 0.750 / – |
| `guarded` | cone intersection, reflexive | traversal + examination | 1.128 / 1.445 |
| `reverse` | lazy reverse verification, post-order, cutoff | traversal + examination | 0.523 / 0.670 |
| `forward` | forward dirty propagation then verify | traversal + examination | 1.518 / – |
| `revision` | revision-based validation, oracle-assisted | examination | diagnostic upper bound only |
| `cached_session` | persistent validated state across queries | examination | 1.20× / 12.08× / 4.53× win |
| `shared_batch` | shared dependency indexing | examination | batching win only |

`reverse` is the strongest honest baseline and the reason the Phase 15 headline shrank: it recomputes
only the part of the target's cone that is not already fresh.

## Literature

| source | what was taken |
| --- | --- |
| Acar, *Self-adjusting computation* (2005); Hammer et al., *Adapton* (2014) | change propagation, demand-driven recomputation |
| Mokhov, Mitchell & Peyton Jones, *Build Systems à la Carte* (ICFP 2018) | the rebuild/verify/early-cutoff taxonomy |
| Salsa (Rust incremental framework) | red/green revision validation |
| McConnell et al., *Certifying algorithms* (2011) | witness-carrying results |
| Wald (1945); Smith (1956) | sequential testing and the `p/c` ordering rule |
| Cost-sensitive decision trees / active learning | adaptive observation ordering |

Primary sources were read where the network allowed; the original implementations were not built here,
which is a limitation of the comparison, not a licence to call these the only baselines.
