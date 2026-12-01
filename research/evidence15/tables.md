# Phase 15 tables (generated)

## Correctness passes

| Pass | Trials | Accepted (delta) | Incorrect accepts | False invalidations | Recovered by relocation |
| --- | --- | --- | --- | --- | --- |
| 1 exhaustive + sampled | 7758 | 6056 | 0 | 665 | 382 |
| 2 randomised | 10000 | 7572 | 0 | 232 | 94 |
| 3 adversarial | 10 cases | — | 0 | — | — |

Total lightweight trials: **17768**.

Oracle cross-checks against exhaustive min cut: 400 trials, 0 mismatches. Relocation vs exhaustive cut enumeration: 0 mismatches.

Certified bounds: lower = upper = optimum in 7814/10000 random trials (mean gap 3.53).

## Scaling (median of repeated runs, milliseconds unless noted)

| Graph | n | m | recompute | warm start | delta verify (µs) | refresh | relocate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| layers=10,width=10 | 91 | 270 | 0.004 | 0.001 | 0.02 | 0.001 | 0.016 |
| layers=6,width=100 | 501 | 1500 | 0.003 | 0.003 | 0.02 | 0.005 | 0.117 |
| layers=8,width=250 | 1751 | 5250 | 0.011 | 0.009 | 0.02 | 0.018 | 0.367 |
| layers=8,width=1250 | 8751 | 26250 | 0.040 | 0.049 | 0.02 | 0.082 | 2.021 |
| random_n=2000 | 2000 | 6000 | 0.749 | 0.011 | 0.02 | 0.021 | 0.488 |

## Portfolio coverage on held-out mutation scenarios

| Family | Mutation | Scenarios | Stored cut | Best single cut | k=1 | k=3 | k=5 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| random | mixed | 464 | 0.838 | 0.879 | 0.862 | 0.866 | 0.866 |
| random | on_cut | 512 | 0.219 | 0.256 | 0.256 | 0.256 | 0.256 |
| random | outside_cut | 496 | 0.952 | 0.952 | 0.952 | 0.952 | 0.952 |
| layered | mixed | 240 | 0.717 | 0.746 | 0.729 | 0.738 | 0.738 |
| layered | on_cut | 128 | 0.000 | 0.031 | 0.031 | 0.031 | 0.031 |
| layered | outside_cut | 192 | 0.859 | 0.859 | 0.859 | 0.859 | 0.859 |
| grid | mixed | 64 | 0.688 | 0.719 | 0.688 | 0.703 | 0.703 |
| grid | on_cut | 80 | 0.000 | 0.500 | 0.500 | 0.500 | 0.500 |
| grid | outside_cut | 112 | 0.804 | 0.804 | 0.804 | 0.804 | 0.804 |
| bipartite | mixed | 192 | 0.385 | 0.427 | 0.385 | 0.396 | 0.396 |
| bipartite | on_cut | 240 | 0.000 | 0.104 | 0.075 | 0.075 | 0.075 |
| bipartite | outside_cut | 128 | 0.688 | 0.688 | 0.688 | 0.688 | 0.688 |

## Held-out sessions (8 sessions x 20 queries per arm)

| Mutation family | Policy | Hit rate | Incorrect | Mean ms/query | Median session ms/query |
| --- | --- | --- | --- | --- | --- |
| mixed | single | 0.819 | 0 | 0.008935 | 0.009755 |
| mixed | refresh | 0.819 | 0 | 0.011085 | 0.010472 |
| mixed | relocate | 0.819 | 0 | 0.031435 | 0.032698 |
| mixed | verify_warm | 0.819 | 0 | 0.001010 | 0.001061 |
| mixed | relocate_warm | 0.819 | 0 | 0.051791 | 0.028497 |
| mixed | warm | 0.000 | 0 | 0.004575 | 0.004546 |
| mixed | recompute | 0.000 | 0 | 0.069336 | 0.064054 |
| decrease | decrease | 0.988 | 0 | 0.000847 | 0.000046 |
| decrease | warm | 0.000 | 0 | 0.003604 | 0.003331 |
| decrease | recompute | 0.000 | 0 | 0.057123 | 0.057512 |
