# MATHEMATICAL_CONJECTURE_FALSIFIED: cone-intersection verification does not beat lazy reverse verification

**Severity** high · **at** 2026-12-01T19:09:57Z

## What happened
Measured 0.67x against the strongest honest baseline (reverse traversal), and 1.445x against full recomputation.

## Why it matters
The Phase 15 mechanism was described as an improvement; against the nearest baseline it is a loss once traversal is charged.

## Evidence
- `evidence16/campaign_B.json`
- `research/evolution/reports/BASELINE_REGISTRY.md`

## Limitations
- Examinations only, on synthetic graphs, with deterministic seeds.

## Recommended next experiment
Measure on real traces once per-guard costs are instrumented.
