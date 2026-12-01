# Reproducibility report

- Repository commit: `a36404fed9368536f07df8bc0d66ff07ef0ed885`
- Branch: `unknown`
- Python: 3.12 (stdlib only)
- Hash function: blake2b-256
- Workload manifests: 8 frozen
- Ledger: {'objects': 4, 'corrupt': [], 'missing_bundles': [], 'experiments': 2, 'decisions': {'EMPIRICAL_IMPROVEMENT': 1, 'VERIFIED': 1}, 'ok': True}
- Independent reproduction: {'agrees': True, 'bundle_hash': '274fdab898b1c3ecda9b143cd67c06e3c88d9d5face7164cccfbb2cdac7e7c72', 'decision': 'REPRODUCED_IMPROVEMENT', 'experiment_id': 'E15-VERIFY-0001', 'recorded_mean_examinations': 12.8, 'replayed_correct': True, 'replayed_mean_examinations': 12.8, 'suite': 'regression'}

## Commands

```bash
python3 research/evolution/bin/tracejit-evolve doctor
python3 research/evolution/bin/tracejit-evolve search --domain top-k --seed 42 --budget-seconds 300
python3 research/evolution/bin/tracejit-evolve verify
python3 research/evolution/bin/tracejit-evolve reproduce --experiment <id>
python3 research/evolution/bin/tracejit-evolve report
python3 -m unittest discover -s research/evolution/tests -v
```

## Manifest digests

- `development/regression`: 504 cases, digest `e5dcf0f5ef22351c`
- `exhaustive/single-change`: 648 cases, digest `878f4a806347db96`
- `exhaustive/pair-change`: 3888 cases, digest `f493ac3c8421e6d4`
- `development/property`: 54 cases, digest `8a439cb2c9534214`
- `development/fuzz`: 192 cases, digest `fe9a7bde260b4735`
- `validation`: 378 cases, digest `902bab51a728082f`
- `holdout`: 54 cases, digest `486f7321bffd1bf2`
- `development/dependency`: 126 cases, digest `86bf6f97cf76d9d4`
