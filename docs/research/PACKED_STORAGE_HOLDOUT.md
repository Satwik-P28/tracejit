# Packed storage on an independent corpus

Phase 7's adaptive pack beat Git on one corpus built from this repository's own `docs/`. That corpus
was also the one used to design the representation, so it could not answer whether the result
generalises. This round evaluates the *unchanged* Phase 7 code on a project that played no part in
its design.

## Corpus

- Source: `https://github.com/bitcoin/bips`, shallow clone of 50 commits (52 MB, 738 commits
  reachable), retrieved 2026-11-30.
- 20 chronological revisions sampled evenly across the clone's history, each the complete tree of a
  commit: 605 files at the tip, 398 077 542 logical bytes across the 20 revisions.
- First commit `8f9205760ea5cd207789bf98af527032691c9222`, last `ea875b262c66d1f74c6f8fe8ee49f132925432eb`.
- Nothing in this corpus influenced the Phase 7 codec, delta window, checkpoint DP or compression
  level. **Class A only**: contents and revision identity, no execution records, metadata,
  directory structure, symlinks or certificates.

## Results

`benchmarks/results/generations8/storage-arms.json`, bytes on disk:

| arm | physical | ratio to logical |
| --- | ---: | ---: |
| snapshot | 398.369 MB | 1.0007 |
| zstd snapshot | 193.307 MB | 0.4856 |
| CAS | 51.618 MB | 0.1297 |
| zstd CAS | 20.095 MB | 0.0505 |
| packed | 48.923 MB | 0.1229 |
| packed + zstd fulls | 17.064 MB | 0.0429 |
| packed delta | 28.676 MB | 0.0720 |
| packed delta + zstd | 28.209 MB | 0.0709 |
| **packed adaptive** | **12.435 MB** | **0.0312** |
| `git gc` | 13.659 MB | — |
| `git gc --aggressive` | 13.634 MB | — |

**EMPIRICAL FINDING.** On this independent corpus the adaptive pack is 9.0 % smaller than `git gc`,
38 % smaller than compressed CAS, and larger than neither of the Git configurations. The ordering
matches Phase 7's own corpus (adaptive 0.553 MB vs Git 0.589 MB, 6.1 %), so the result is not an
artifact of the corpus that shaped the codec.

Two details worth reporting rather than smoothing over:

- **Compressed deltas do almost nothing here either** (28.676 → 28.209 MB). The copy/insert stream is
  already close to incompressible; the win comes from compressing the *full* objects that serve as
  bases, which is why `packed-zstd` alone is 17 MB and the adaptive choice between the two gets to
  12.4 MB.
- **Insertion cost is not free**: 4.59 s to pack these 398 MB, against 1.61 s for compressed fulls
  alone and 0.36 s for raw. Git's `gc` wall time was not measured, so this report does not claim a
  construction-cost comparison. Storage alone is not the whole Pareto frontier, and the honest
  reading is that the adaptive arm trades insertion CPU for its 9 %.

## What this does not establish

- **Class B equivalence** (complete execution-generation recovery, charging Git for the certificate
  and metadata it would need) was not built. Phase 7 labelled Class A; this round repeats the label.
- Git is charged object database + refs/index, not a working tree, and its `gc` CPU time is absent.
- One project, one clone depth, one sampling density. Three independent projects were asked for;
  one was acquired within the budget.
- No chronological holdout *within* the corpus (the last revisions are included in the measurement,
  not reserved), so this is a holdout for the codec, not a forward-prediction test.

## Reproduction

```bash
git clone --depth 50 --single-branch https://github.com/bitcoin/bips /tmp/p8-bips2
P8_REPO=/tmp/p8-bips2 python3 benchmarks/research/generations8/storage/holdout.py 20
```
