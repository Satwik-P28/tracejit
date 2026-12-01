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
