# Packed compression, delta encoding and bounded checkpoints

All numbers here are from `benchmarks/results/generations7/storage-arms.json` and
`checkpoints.json`, produced by `cargo run --release -p tracejit-pack --bin packbench` over a
regenerated 40-revision corpus of this repository's `docs/` tree (24 486 527 logical bytes). Every
arm must reconstruct the exact bytes of every revision; the harness verifies that before it reports
a size.

## What was added

| id | mechanism | status |
| --- | --- | --- |
| P0 | packed raw objects | pre-existing, re-measured |
| P1 | packed objects compressed with zstd level 9 (`Encoding::RawZstd`) | implemented |
| P2 | packed copy/insert deltas (`Encoding::DeltaZstd` when the delta is compressed, raw otherwise) | implemented |
| P2c | compression of the delta representation itself | implemented |
| P3 | adaptive per-object choice between compressed full and compressed delta using **final encoded size** | implemented |
| P4 | reference-based zstd patches | not attempted |
| P5 | multiple delta candidate windows | not attempted |
| P6 | Git-inspired candidate sorting | not attempted |
| P7 | bounded adaptive checkpoints | implemented as an exact DP (§2) |

`PackPolicy` is `RawOnly`, `CompressedFull`, `DeltaOnly`, `CompressedDelta`, `Adaptive`; `put_with`
takes it explicitly so each arm is measured alone. Decompression is bounded (`ZSTD_LEVEL` and the
size hint are checked before allocation), decoded content is digest-checked, and a delta whose base
is missing or whose chain would cycle is refused.

## Results

| arm | physical | ratio to logical | deltas | compressed objects |
| --- | ---: | ---: | ---: | ---: |
| snapshot | 24.719 MB | 1.0095 | 0 | 0 |
| zstd snapshot | 9.994 MB | 0.4082 | 0 | 0 |
| CAS | 1.982 MB | 0.0810 | 0 | 0 |
| zstd CAS | 1.245 MB | 0.0509 | 0 | 0 |
| packed (P0) | 1.556 MB | 0.0636 | 0 | 0 |
| packed + zstd full (P1) | 0.754 MB | 0.0308 | 0 | 219 |
| packed + delta (P2) | 1.081 MB | 0.0442 | 67 | 0 |
| packed + delta + zstd (P2c) | 1.024 MB | 0.0418 | 67 | 56 |
| **packed adaptive (P3)** | **0.553 MB** | **0.0226** | 64 | 208 |
| `git gc` | 0.589 MB | — | — | — |
| `git gc --aggressive` | 0.588 MB | — | — | — |

Interesting and unexpected: compressing the *deltas* barely helps (1.081 → 1.024 MB), because the
copy/insert stream is already close to incompressible at this delta size; what helps is compressing
the **full** objects that serve as bases. Adaptive selection then wins another 8 % by refusing deltas
whose compressed form is larger than the compressed full.

**CONDITIONAL RESULT.** One corpus, one repository, Class A only (contents and revision identity —
no execution records, no metadata, no certificates, so this is *not* a full execution-generation
comparison). Git is charged object database + refs/index and not a working tree. The 6.1 % advantage
over `git gc` is not claimed to generalise; `git gc --aggressive` moving 0.589 → 0.588 MB is a
reminder that at this corpus size Git's own heuristics are saturated.

Phase 6's denominator correction stands separately: the old 1.081 MB packed-delta arm against 0.589 MB
of Git is **84 % larger**, and Git is 45.5 % smaller than that arm — not 37 % either way.

## Bounded checkpoints

Long delta chains trade storage for reconstruction cost. With `F_i` the compressed full cost, `D_i`
the compressed adjacent-delta cost and `K` the depth limit, the exact DP is

    best(i, d) = min over placements of i:  F_i + best(i−1, 0 with a new frame)  or  D_i + best(i−1, d−1)

implemented as `plan_min_storage` (O(n·K)) and `plan_penalized` (adds a Lagrangian read penalty λ
per unit depth). `plan_exhaustive` enumerates every full/not-full mask for tiny histories; the two
agree on 40 seeds × lengths 0–10 × depths 1–4, which is the only validation that matters for an
exactness claim.

At K = 4/8/16 the DP beats periodic checkpointing by 0.92 %/0.59 %/1.07 % of stored bytes. The larger
effect is on reads: at K = 16, λ = 10 holds the minimum-storage plan (1 053 990 B) while reducing
reconstruction steps from 30 430 to 27 652 (−9.1 %).

**EMPIRICAL FINDING, small effect.** A 1 % storage win does not justify much complexity, and the
report does not pretend otherwise. The justification for keeping it is that the DP is exact, is
validated against exhaustive enumeration, and gives a principled way to trade the read dimension —
which fixed periodic checkpoints cannot express at all.

## Not done

Multiple delta candidate windows, reference-based patches, Git-compatible pack encoding, Class B
equivalence, deeper corpora and chronological holdouts, encoder/decoder fuzzing beyond the property
tests already in `tracejit-pack`.
