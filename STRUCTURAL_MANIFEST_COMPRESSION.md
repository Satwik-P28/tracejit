# Manifest compression ablations and the structural-sharing decision (deliverable E)

Phase 10's generation store lost to Git mainly through representation overhead: the manifest was 29%
of retained bytes for `crates/` and 45% for `docs/`. The mandatory question before building any
persistent Merkle directory DAG is how much of that is simply "uncompressed, verbose manifest".

Ablations were run **before** considering a DAG, in the order the brief demands (simplest first).

## 1. Corpus and method

Real repository history, 40 chronological revisions per subtree (`docs/` and `crates/` at
`abc3198`), entries taken from `git ls-tree -r -l`: path, mode, blob digest, size. Payload is
identical across arms, so only the manifest encoding varies.

| arm | definition |
| --- | --- |
| M0 | flat canonical text manifest, one line per entry (`path \t mode \t digest \t size`) |
| M1 | M0 compressed independently with Zstandard level 19 |
| M2 | compact canonical binary: varint count/lengths, 1-byte mode code, raw 32-byte digest, varint size |
| M4 | bounded adjacent-manifest delta: M2-encoded added/changed/tombstoned entries against the previous revision, then Zstandard |
| Git | tree + commit objects actually retained on disk for the same revisions (`%(objectsize:disk)`, compressed and packed) |

Script: `benchmarks/results/generations11/scripts/manifest_baselines.py`. Evidence:
`benchmarks/results/generations11/storage/manifest-{docs,crates}.json`. `zstd` 1.5.x from the image.

## 2. Results

### docs/ — 40 revisions, 207 entries at tip

| arm | retained manifest bytes | vs M0 | vs Git trees |
| --- | ---: | ---: | ---: |
| M0 | 630,065 | — | 22.4× |
| M1 | 267,795 | **−57.5%** | 9.51× |
| M2 | 417,939 | −33.7% | 14.84× |
| M4 | 15,952 | **−97.5%** | **0.57×** |
| Git tree+commit | 28,165 | −95.5% | 1.00× |

Construction (total ms for 40 revisions): M0 2.0, M1 1,635, M2 10.7, M4 1,419.
Single final-revision manifest: M0 18,342 / M1 7,768 / M2 12,110 / M4 120.

### crates/ — 40 revisions, 28 entries at tip

| arm | retained manifest bytes | vs M0 | vs Git trees |
| --- | ---: | ---: | ---: |
| M0 | 95,253 | — | 2.14× |
| M1 | 39,397 | **−58.6%** | 0.886× |
| M2 | 64,250 | −32.5% | 1.44× |
| M4 | 6,202 | **−93.5%** | **0.139×** |
| Git tree+commit | 44,474 | −53.3% | 1.00× |

Payload (identical for M-arms): `docs/` 284 unique blobs, 2,494,394 logical bytes; `crates/` 103
unique blobs, 9,504,813 logical bytes. Git's on-disk payload is 825,143 and 497,396 bytes
respectively — zlib in the repo's pack, not zstd, so payload figures are not codec-comparable and are
reported as logical bytes for M-arms.

## 3. What this establishes

1. **Independent zstd compression alone clears the stated target.** The Phase 11 goal was "reduce
   generation manifest storage by at least 50% on suitable sparse-change histories". M1 achieves
   57.5% (`docs/`) and 58.6% (`crates/`) with no schema change, no new subsystem and ~7% of the
   construction cost of a delta chain. That is the cheapest possible answer and it is measured, not
   argued.
2. **A compact binary encoding without compression is not a win** (−33.7% / −32.5%, worse than
   plain zstd). Its value would be decode speed, and that was not measured here; it should not be
   adopted on the strength of size.
3. **Bounded adjacent deltas dominate everything, including Git's trees**, on manifest bytes:
   0.57× and 0.14× of Git's tree+commit bytes. M4 is simpler than a content-addressed directory DAG
   and cheaper: it stores only what changed.
4. **M4's win has a price that must be stated with it:** reconstruction is a chain. Revision *n*
   needs every delta back to the last full manifest, so reconstruction depth grows with history,
   random access is lost, and a missing delta base costs the whole suffix. That is exactly the
   Pareto trade the brief warned about — "a smaller store with prohibitive reconstruction cost is
   not automatically superior". Reconstruction latency was **not measured** here, so M4 is not
   claimed to be superior overall.

## 4. Decision on WP-D (structural sharing)

Per the brief's own instruction — *"If independent manifest compression provides most of the
available benefit, do not introduce a large DAG subsystem unnecessarily"* —

- **Implement M1 (and M2 as the decode-oriented alternative) as the next generation format.** Both
  are small, reviewable changes to the manifest writer, with no new storage layer.
- **Do not implement the persistent Merkle directory DAG (M5–M7) in this phase.** It cannot beat M4
  on bytes for these histories, and its remaining advantage is random-access reconstruction at
  bounded depth, which has not been shown to matter for the actual workload (chronological
  reconstruction of a generation). Building it now would be complexity bought with a hypothesis.
- **Re-open the DAG only if** a measured reconstruction-latency result shows the delta chain's depth
  is a real cost. That is a concrete, falsifiable condition, recorded here so the next phase cannot
  quietly build the DAG "because it was planned".
- **M4 should be prototyped** once reconstruction depth is measured, because it is the only arm that
  beats Git on both byte counts with a small implementation.

`MERKLE_GENERATION_SPEC.md` is therefore **not written**: producing a specification for a
representation that the measurements do not justify would be exactly the placeholder artifact the
brief forbids.

## 5. What was not measured (stated, not implied)

- **Reconstruction latency and depth**, for any arm. This is the single most important missing
  measurement for a fair verdict on M4.
- **Execution-linked generations**: certificates, runtime references, declared outputs and the
  supported-metadata contract all live in the Phase 10 store, not in a Git tree. Comparison
  class **C** ("execution-linked generations") is therefore **not attempted**, and no arm here is
  called equivalent to a generation.
- **Payload with a common codec** (zstd for both Git and M-arms), which would be needed for a
  payload-level Pareto claim.
- **Compaction, GC, reader-safe retention and crash durability.** All untouched.
- The Phase 10 store itself was not rebuilt to accept M1/M2: this is an offline representation
  ablation over the same logical content, not an integrated result.

## 6. Hypothesis classification

| id | hypothesis | classification | basis |
| --- | --- | --- | --- |
| H7 | structural sharing substantially reduces retained manifest bytes | **SUPPORTED but not necessary** | adjacent deltas −93.5%/−97.5%; independent compression already meets the ≥50% target |
| H8 | a new generation representation improves the storage/construction/reconstruction Pareto frontier | **INCONCLUSIVE** | storage and construction measured; reconstruction (the axis where the delta chain is weakest) not measured |
| H10 | expected-cost scheduling improves real invalidation latency | **NOT TESTED** | no guard-cost instrumentation was collected in this phase |

## 7. Reproduce

```bash
python3 benchmarks/results/generations11/scripts/manifest_baselines.py \
  --repo . --subtree docs   --revisions 40 --out out/manifest-docs.json
python3 benchmarks/results/generations11/scripts/manifest_baselines.py \
  --repo . --subtree crates --revisions 40 --out out/manifest-crates.json
```
