# Fair cold construction: Git versus adaptive generation storage

## The defect in the Phase 9 comparison

Phase 9 timed `tracejit` inserting revisions into an empty store and compared that with `git gc`
repacking an **already packed** 30-commit repository. The Git number included a pack that had
already been built and excluded the object ingestion that preceded it. It was not a construction
comparison at all.

## Method

`benchmarks/research/generations10/storage/fair_construction.py`:

- Both arms start from nothing and receive the same revisions in the same chronological order,
  exported from this repository with `git archive`.
- **Git:** fresh `git init`; per revision, copy the tree, `git add -A`, `git commit`. That is timed.
  Then, from the same loose repository (a copy is taken first), `git gc` and `git gc --aggressive`
  are timed separately. Neither packs an already packed repository.
- **Generation store:** fresh store; per revision, `tracejit generation save`, parented on the
  previous generation so a same-path delta base is available. That is timed.
- Both arms charge hashing, compression, delta search and index/metadata construction.
- Reconstruction: `git archive` of each commit versus `generation restore`, each into a fresh
  directory, each compared with a re-export by type, path, mode and content digest.

Git additionally records author, committer, message and timestamp for every commit. The generation
store does not. That is a capability difference, reported rather than netted out; it is one reason a
direct byte comparison is not a like-for-like compression score.

## Results

| corpus | revisions | tip bytes | Git build | generation build | Git loose | Git + `gc` | Git + `--aggressive` | generation retained |
|---|---|---|---|---|---|---|---|---|
| `crates` | 20 | 1,113,363 | 418 ms | 2014 ms | 2.152 MiB | 0.332 MiB | 0.332 MiB | 0.550 MiB |
| `docs` | 20 | 1,782,582 | 518 ms | 1064 ms | 1.232 MiB | 0.903 MiB | 0.902 MiB | 1.586 MiB |

Append p50, restore/checkout p50, per-revision timings, delta counts and retained-bytes breakdowns
are in `benchmarks/results/generations10/fair-construction-{A,B}.json`.

Reconstruction p50: Git 11.4 ms / 35.0 ms, generations 13.2 ms / 27.7 ms for `crates` / `docs`.

## Interpretation

**EMPIRICAL FINDING (negative).** On these corpora the adaptive generation store is 1.7× larger than
Git after packing, and construction is 2–5× slower. Phase 9's advantage (6–7 % over `git gc` on
SQLite/Flask/Django sources) does not reproduce here.

The difference is explained by the corpora and by what is charged:

- These trees are mostly small text files with long delta-friendly histories, which is Git's
  strongest case and the worst case for a per-file object format with per-generation manifests.
- The manifests are 29 % (`crates`) and 45 % (`docs`) of retained bytes. They carry the complete
  entry list, including every path, mode and digest, once per generation.
- Phase 9's corpora were binary-heavy with fewer, larger files, where whole-object compression is
  competitive and Git's per-file delta chains are weaker.

**CONDITIONAL RESULT.** Adaptive packing is competitive on some histories and not others. The
honest summary across Phases 6–10 is: it beats whole-file CAS everywhere it was measured, and it
beats Git on binary-heavy corpora but not on small-text ones. No claim of general superiority is
supported.

## What would be measured next

1. A shared path/metadata representation, to stop re-stating identical entries per generation.
2. The same corpora with per-object headers reduced, to see whether the gap is metadata or content.
3. A binary-heavy holdout corpus untouched by earlier phases, before any tuning is attributed.

None of these were run, and no tuning was applied after seeing these numbers.
