# Research 03 evidence

- `regressions.json` — 7/7 contract-defect regressions (each contains its pre-fix replica).
- `economics-ir.json` — 24 pinned Wikipedia revisions; native, published engine, closure, copy,
  whole CAS, chunk CAS. One series, 3 warm reps.
- `economics-genomics.json` — two E. coli assemblies (engine-certified `Guarded`).
- `economics-cpython-subset.json` — predeclared subset (`asyncio`, `json`, `email`, `unittest`),
  CPython 3.12.7 → 3.12.8.

Read `docs/research/VERIFIED_GENERATIONS_REPORT.md` first. These are single-series medians: no
confidence intervals are claimed. The Python warm figures rest on a closure the engine does not
certify; treat them as an upper bound.
