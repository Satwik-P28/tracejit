# Adaptive storage (Research 04, Phase E) — mostly negative

Evidence: `benchmarks/results/generations4/storage-baselines.json`,
`benchmarks/results/generations3/economics-*.json`.

## Measured this round (logical bytes, two retained revisions)

| backend | IR (24 docs × 2 revs) | CPython subset (4 pkgs × 2 rels) |
|---|---|---|
| S0 plain complete snapshots | 6,178,824 | 2,389,424 |
| S1 per-file Zstandard `-19` | 1,987,126 (0.322×) | 581,790 (0.243×) |
| S13 git object store, `gc --aggressive` | 1,468,170 (0.238×) | 358,621 (0.150×) |
| S2 our whole-file CAS (previous round) | 15,491 KiB | 7,693 KiB |

S1 and S13 are real external baselines run here (`zstd 1.5.5`, `git 2.43.0`). S2 is from the
previous round and was not re-measured this round.

## Reading the CAS number honestly

Our whole-file CAS retained ~15.5 MiB for a 6.2 MiB two-revision history. Part of that is a
**defect**: the store writes a materialised tree snapshot under `trees/` in addition to the blobs,
so the same bytes are charged twice (roughly 6 MiB). Subtracting that duplicate gives ~9.5 MiB —
still 1.54× plain snapshots and 6.5× the git pack. Even after the accounting defect is removed, CAS
loses.

The comparison is also not like-for-like in the other direction: S0/S1/S13 store *files*, while the
CAS number includes manifests and tree records. Manifests are small relative to the duplicate tree
(~1 MiB), so the conclusion does not change.

## Why the earlier "storage advantage" hypothesis fails

Content-defined chunking was expected to exploit cross-version redundancy. On this corpus the
redundancy is **within-file** (prose revisions, source edits), which zstd and git's delta selection
exploit far better than chunk deduplication: the two revisions share few identical chunks but many
similar byte sequences. Chunking matched whole-file CAS in the previous round (15.5 MiB vs 15.5 MiB),
which is consistent with that explanation.

## Not measured this round

S3 fixed-chunk, S4 FastCDC, S5–S8 dictionary/delta chains, S9–S10 adaptive checkpoints, S11
CDG-inspired frames, S12 hybrid, S14 reflink/snapshot (unsupported: `EOPNOTSUPP`, no
`CAP_SYS_ADMIN`). The delta backend exists in the harness but was excluded from the run, so no
claim is made about it.

## Required next experiment

The only representation that beat snapshots in this round is per-file zstd (0.24–0.32×). A defensible
storage design therefore starts from **per-file compressed blobs plus git-style delta selection**,
not from chunk dedup. The target of "25% reduction against whole-file CAS" is trivially met by
deleting the duplicate tree snapshot and compressing blobs; that would be an engineering fix, not a
research result, and should be reported as such.

CDG's bounded frames remain interesting for *reconstruction latency* under a bounded chain depth,
but nothing in this round shows a storage advantage over zstd/git, so the CDG track stays
`UNTESTED HYPOTHESIS`.
