# Generation publication protocol

This document defines the protocol implemented by `benchmarks/research/generations2/cas.py`, the
bounded formal model in `protocol_model.py`, and the implementation tests in
`protocol_tests.py`. It is a research prototype, not a product interface.

## 1. Objects

* **blob** — immutable file content addressed by SHA-256 (`blobs/<sha>`), used by the whole-file
  strategy.
* **chunk** — immutable content-defined chunk addressed by a 64-bit FNV-1a digest
  (`chunks/<low-byte>/<id>`). Whole-file SHA-256 remains the integrity check; the chunk id is an
  addressing hint, not a cryptographic claim.
* **delta** — one zstd `--patch-from` delta against the previous version of the same path; chains
  are bounded at depth 1 by construction.
* **manifest** — canonical JSON list of entries `{rel, mode, sha256, size, chunks|delta_base}`,
  addressed by SHA-256 over that canonical form. This is the generation identifier.
* **root** — a name (`refs/current`, `refs/previous`) holding a manifest digest.

## 2. Operations

| operation | atomicity |
| --- | --- |
| write blob/chunk | write to a temporary name, then `os.replace`; fsync the file |
| ingest tree | read every file, write new content, write the manifest last |
| publish root | write `refs/<name>.tmp.<pid>.<tid>`, fsync, `os.replace`, fsync the directory |
| materialise | build the tree in a private directory; never mutate a published generation |
| collect | exclusive store lock; delete content no stored manifest references |

Publication is atomic. **Construction is not**: a manifest assembled while a writer mutates the
live tree can name a mixture of contents that no committed generation ever had. The protocol does
not claim otherwise; the coherence experiment measures that gap and the only remedy tested is a
manifest taken before construction plus bounded retry, which can still fail under a continuous
writer.

A reader that resolves a root may still be reading when a newer root is published. Publication
therefore retains `current` and `previous`, and collection keeps content referenced by **any**
stored manifest. Readers older than the retained window are outside the contract.

## 3. Safety rules (fail-closed)

1. A manifest is published only if every object it names is present.
2. A root whose manifest or content is missing is treated as a miss: execute natively.
3. A generation that fails verification is withdrawn (`current` cleared) and quarantined; it is
   not republished.
4. Collection never deletes content a stored manifest references.
5. An interrupted builder never publishes: the manifest is written last, and a root only names a
   complete manifest.
6. A failed integrity check never replays: native execution is the fallback.

## 4. Bounded model

`protocol_model.py` explores the state machine exhaustively to depth 8 (two generations, two
paths, one reader; 3 237 reachable states unguarded, 715 guarded). Properties:

| property | unguarded | guarded |
| --- | --- | --- |
| P1 reader executes a root with missing blobs | reachable | **unreachable** |
| P2 reader executes a mixed generation | unreachable (structural: immutable content addressing) | unreachable |
| P3 collector deletes a reachable blob | reachable | **unreachable** |
| P4 interrupted builder publishes | reachable | **unreachable** |
| P5 replay after a failed integrity check | reachable | **unreachable** |

The unguarded run is the control: it shows the model can find the failures. The guarded run is the
claim, bounded by depth. This is a model result, not a proof about the implementation, and it does
not cover concurrent publishers.

P2 is structural rather than enforced: a root names immutable content, so a reader cannot observe
a mixture once it has resolved a root. It would stop being structural if content were ever
overwritten in place, which is why the store never does that.

## 5. Implementation tests

`protocol_tests.py` (all pass; `benchmarks/results/generations2/protocol-tests.json`):

| test | what it exercises | result |
| --- | --- | --- |
| T1 | 3 readers during 40 publications | 0 failures, 2 roots observed |
| T2 | 8 builds killed before publication | published root unchanged in all 8 |
| T3 | readers during 30 publications (no collector) | 0 failures, final root resolves |
| T3b | sequential collection with a retired manifest | orphan removed, published root resolves |
| T4 | corrupted blob | detected by verification |
| T5 | file deleted between generations | removed from manifest, not materialised |
| T6 | two concurrent publishers | one complete surviving root |
| T7 | 12 random operation sequences, 152 reads | 0 failures |

## 6. Negative results and open questions

1. **Concurrent collection was observed to lose a referenced chunk** before the store lock and
   conservative collector were added. The current design requires collection to take an exclusive
   lock and to retain every manifest; lease-based reclamation of manifests is future work.
2. **Concurrent publishers with concurrent readers is unverified.** An early version of T6
   combined them and produced failures this experiment did not diagnose in the available time. T6
   therefore verifies concurrent publishers, and says so rather than claiming the combined case.
3. **Manifests are never collected.** Storage accounting includes them; they are small, but this
   is unbounded growth until leases exist.
4. **Trust boundary.** The store trusts its own objects after writing them. A reader that
   re-verifies every chunk pays the full hashing cost; the economics experiment measures the
   unverified hit path and reports verification separately.
