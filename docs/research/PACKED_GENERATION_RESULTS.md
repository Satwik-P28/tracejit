# Packed generation store: implementation and results

`crates/tracejit-pack` — research prototype, **not** wired into `tracejit-cache`. The product's
storage did not change in this round. What follows is an implementation and a measurement, not a
proposal to adopt it.

## What was implemented

* **Logical identity**: BLAKE3 of the exact decoded content. Every reconstruction is verified
  against the identity it was requested under.
* **Physical representation**: one append-only pack (`pack-0.bin`) plus a text index
  (`index.txt`). Object payloads are raw or a copy/insert delta against a base object.
* **Delta**: byte-order-agnostic copy/insert stream with varints. Candidate matches come from an
  8-byte window index of the base, are confirmed at `MIN_MATCH = 16`, then extended forward.
  Chosen only when it saves more than the 8 bytes of base reference it costs.
* **Bounded chains**: `MAX_DEPTH = 16`; the writer refuses to extend a chain at the limit.
* **Index validation on open**: every entry must lie inside the pack, `decoded_len` is capped at
  64 MiB (a corrupt index cannot request an unbounded allocation), a delta must name an existing
  base with `base.depth + 1 == depth`, raw entries may not name a base, and depth is bounded.
* **Reconstruction**: iterative walk with a visited set (cycle detection), bounds-checked copy and
  insert ranges, then digest verification.
* **Tests (9)**: raw roundtrip, delta roundtrip, unrelated content stays raw, corrupted payload is
  a digest error (not wrong content), index span past the pack refused, delta cycle refused,
  decoded-length cap refused, delta shapes roundtrip, and a regression for a match at the tail of
  the base.

That last test exists because the prototype **panicked** on the first real corpus run: the encoder
indexed 8-byte windows but compared `MIN_MATCH` bytes at each candidate, reading up to 8 bytes past
the end of a base whose tail matched the target's head. Fixed by indexing only positions with a
full window, and pinned by a test over exactly that shape.

## Corpus — VERIFIED FACT

40 chronological snapshots of this repository's `docs/` tree taken from commits that touched it,
materialized from Git objects (`git show <commit>:<path>`). 3 788 file-versions, 24.49 MB logical.
Consecutive revisions share most files and differ in a few — the shape delta compression targets.

## Results — EMPIRICAL FINDING

Allocated bytes (`st_blocks × 512`), not apparent size. Single pack, single index.

| arm | physical | / logical | wall clock | note |
| --- | --- | --- | --- | --- |
| plain snapshots | 24.72 MB | 1.010 | 0.05 s | one file per revision |
| zstd-3 snapshots | 9.99 MB | 0.408 | 0.37 s | `zstd -3` per revision |
| per-object files (CAS) | 1.98 MB | 0.081 | 0.07 s | one file per distinct content |
| zstd-3 per-object files | 1.25 MB | 0.051 | 5.87 s | `zstd -3` per object |
| packed raw | 1.56 MB | 0.064 | 0.04 s | dedup by identity, no compression |
| **packed + deltas** | **1.08 MB** | **0.044** | 0.09 s | 67 deltas, max chain depth ≤ 16 |
| `git gc --aggressive` | **0.68 MB** | **0.028** | — | same 40 commits, `.git` allocated bytes |

Read the table as three findings:

1. **Batching beats per-object files by 21 %** even with no compression at all (1.56 vs 1.98 MB),
   because 3 788 files each waste most of a 4 KiB block. This is the "small-object overhead" the
   design predicted, and it is the cheapest win available.
2. **Deltas beat compression here**: packed+delta (1.08 MB) is 14 % below zstd-per-object
   (1.25 MB) and 45 % below plain CAS, at 1/60th of the compression time. Two-thirds of that is
   the block-overhead win, one-third the delta chain.
3. **Git is 37 % smaller than the prototype** (0.68 vs 1.08 MB). Git has zstd *inside* the pack,
   a 50-deep chain by default and a much larger candidate window; this prototype has none of those.
   The prototype does not approach Git and this document does not claim it does.

Only 67 of 3 788 objects became deltas. The corpus samples every ~`len/40`-th doc commit, so most
neighbouring revisions were far apart; a corpus of consecutive commits would produce more delta
candidates and a larger gap in the prototype's favour. That variant was **not** run, so the number
above is the conservative one.

## Not implemented, therefore untested

In-pack compression (the `zstd-cas` arm measures compression *outside* the pack; the pack itself
stores raw or delta bytes only), multiple packs and compaction, delta candidate selection beyond
"the previous version of the same path", checkpointing, garbage collection, reader leases, and
concurrent writers. The brief's S9 (CDG frames) and S10 (adaptive packing) are not attempted.

## Reproduction

```bash
cargo test -p tracejit-pack
cargo build --release -p tracejit-pack
python3 benchmarks/research/generations6/storage/corpus.py 40
```

Raw: `benchmarks/results/generations6/storage-arms.json` (includes the Git arm and the corpus
manifest).
