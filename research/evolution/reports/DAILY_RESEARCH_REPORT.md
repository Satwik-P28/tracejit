# Daily research report

Campaign `phase-15 initial cycle` · commit `30cb16369bb1` · profile `local-research`

## What was attempted

- recover the repository's scientific history before running anything
- enumerate and evolve top-k decision policies under an operation-count budget
- verify candidates through a staged pipeline with fault injection
- discover, minimise, classify and repair a real failure
- compare bandit allocators at equal budget
- measure both domains against strong baselines on held-out seeds

## What was verified

- guarded is exact on 126/126 dependency cases
- naive is exact on 126/126 dependency cases
- propagate is exact on 126/126 dependency cases
- recompute is exact on 126/126 dependency cases
- best enumerated policy is exact on the development suite (80 cases)

## What failed

- wrong-result on top-k (minimised): result differs from the oracle
- wrong-result on top-k (minimised): result differs from the oracle
- wrong-result on top-k (minimised): result differs from the oracle

## Numbers

| quantity | value |
| --- | --- |
| enumeration size | 120 |
| archive cells | 6 |
| counterexamples retained | 0 |
| ledger experiments | 0 |
| dependency speed-up vs recompute | 4.2x |

## Decisions

