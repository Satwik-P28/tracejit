# Adaptive packed storage on three independent deep histories

Phase 8 measured one held-out corpus (20 `bitcoin/bips` revisions, adaptive 9 % below `git gc`).
Phase 9 repeats the measurement on three projects the representation has never seen, with the codec
frozen by the Phase 8 commit. Same harness, same arms, same reconstruction checks
(`benchmarks/research/generations8/storage/holdout.py`), 30 chronological revisions each.

Class A only: every arm stores and reconstructs **file contents and revision trees**. Nothing here
stores execution certificates, mode/ownership metadata, symlinks or directory entries as a full
generation. These are content-history numbers.

## Corpora

| corpus | path | revisions | logical bytes | commits |
| --- | --- | ---: | ---: | --- |
| `sqlite/sqlite` | `src/` | 30 | 264.5 MB | `a0fc6338..5deadf6d` |
| `pallets/flask` | `src/` | 30 | 10.2 MB | `68150d4c..7203feab` |
| `django/django` | `docs/` | 30 | 227.5 MB | `8aab4fa1..95636a4d` |

All three were cloned once, at a fixed depth, *after* the codec was frozen. The Phase 8 BIP corpus is
not reused here.

## Retained bytes (MB) and construction time

| arm | sqlite | flask | django |
| --- | ---: | ---: | ---: |
| snapshot | 264.606 | 10.297 | 228.278 |
| zstd-snapshot | 68.198 | 2.580 | 77.980 |
| cas | 19.960 | 2.830 | 14.037 |
| zstd-cas | 5.956 | 1.008 | 6.984 |
| packed | 19.583 | 2.642 | 11.911 |
| packed-zstd | 5.038 | 0.754 | 4.387 |
| packed-delta | 8.843 | 0.459 | 7.725 |
| packed-delta-zstd | 8.843 | 0.401 | 7.713 |
| **packed-adaptive** | **2.314** | **0.164** | **3.092** |
| git gc | 2.461 | 0.172 | 3.152 |
| git gc --aggressive | 2.460 | 0.172 | 3.082 |

Construction and reconstruction, adaptive versus git:

| corpus | adaptive insert | adaptive reconstruct | `git gc` | `git gc --aggressive` |
| --- | ---: | ---: | ---: | ---: |
| sqlite | 4.94 s | 0.08 s | 0.04 s | 3.06 s |
| flask | 0.56 s | 0.02 s | 0.02 s | 0.16 s |
| django | 2.62 s | 0.03 s | 0.05 s | 4.76 s |

`git gc` timings are a re-gc of the already-packed 30-commit repository (they are what a `gc` run
costs at that point, not cold-history construction). The adaptive arm's insert time is a Python
driver writing through the Rust `packbench` binary; it is not an optimized ingestion path.

## Findings

- **EMPIRICAL FINDING:** adaptive is smaller than `git gc` on all three corpora: −6.0 % (sqlite),
  −4.7 % (flask), −1.9 % (django). The earlier 9 % on BIPs does not generalise; the advantage is real
  but smaller on these trees.
- **EMPIRICAL FINDING:** adaptive is smaller than compressed CAS everywhere: 2.6× (sqlite), 6.1×
  (flask), 2.3× (django).
- **FALSIFIED (as a general claim):** "adaptive beats Git." On django, `git gc --aggressive` is
  3.082 MB against adaptive's 3.092 MB: adaptive is 0.3 % **larger**. Git's aggressive search is
  competitive when the history is dominated by a few large, heavily-edited files.
- **EMPIRICAL FINDING:** adaptive is 19× (flask), 52× (sqlite) and 52× (django) slower to build than
  `git gc` on an already packed repository, and 1.6–1.8× faster than `git gc --aggressive` except on
  flask where aggressive is still 3.5× faster. Construction cost is not competitive; retained size is.
- **CONDITIONAL RESULT:** none of these arms charge Git's revision metadata (commits, trees, author
  identities) against the pack, and none charge the pack's index or manifest either. The comparison
  is object-payload to object-payload, which is the only like-for-like quantity this harness measures.

## Pareto position

Cheapest to build: `git gc` (≈0.04 s, 2.46 MB on sqlite). Smallest: adaptive (2.31 MB), but 4.9 s.
`git gc --aggressive` is between them (3.06 s, 2.460 MB). So on these corpora the Pareto frontier has
three points and adaptive holds only the size extreme. A system that can amortize a 5 s build over
thousands of restores might prefer it; one that ingests continuously will not.

## Verdicts

- **H7 SUPPORTED:** adaptive packing beats compressed CAS on all three independent histories.
- **H8 FALSIFIED as stated:** adaptive is *not* uniformly competitive against Git once aggressive
  repacking is allowed; it wins two of three and loses one by 0.3 %.
- Class B (generations with certificates, metadata and reconstruction after workspace deletion) is
  **NOT TESTED**: the harness has no generation store to test.

Evidence: `benchmarks/results/generations9/storage-{sqlite,flask,django}/storage-arms.json`,
`benchmarks/results/generations9/git-construction.json`.
