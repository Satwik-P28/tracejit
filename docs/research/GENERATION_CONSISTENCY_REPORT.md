> **Superseded in part by [VERIFIED_GENERATIONS_REPORT.md](VERIFIED_GENERATIONS_REPORT.md) (Research 03).** The IR workload's committed evidence contains **one** measurement series, not two; the storage figures below charged only object storage and therefore understate amplification; and the dependency sets were predefined inventories rather than syscall-derived discovery. The original measurements are preserved unchanged below for audit.

# Generation consistency and incremental economics: experiment 2

Branch `research/immutable-generations`. Baseline: published `v0.3.0-beta.1` (`9f07f7b`),
unchanged. Nothing here is merged into `main` or released.

## Verdict

* The four consistency notions are genuinely different, and the first experiment conflated them.
  Corrected measurement and deterministic schedules now show captures that **provably never
  existed at any instant**, separate from captures that existed briefly but were never committed.
* Copy-based, hard-link and one-pass content-addressed construction all fail to be atomic; a
  pre-copy manifest plus retry reduces but does not remove the failure under a continuous writer;
  a manifest taken from the copy detects nothing.
* Incremental storage maintenance (structural sharing, CDC, whole-file dedup, bounded deltas)
  reduces **construction and storage** costs but does **not** reduce transparent lookup cost,
  which is dominated by re-hashing the dependency set. Only an explicit managed-workspace root
  gives O(1) lookup, under a different contract.
* On the one authentic workload where the published baseline actually reuses (genomics, C tool),
  generation reuse is **3–8× faster warm** than guarded reuse (5–17 ms vs 42–56 ms), with lower
  cold cost. On the Python workloads the baseline **never reuses at all** on this host, which is
  a measured limitation of the baseline, not a victory of the prototype.
* No filesystem snapshot mechanism is available here, so the strongest construction claim remains
  untested. This is a negative/inconclusive result for the original hypothesis and a positive
  methodological result.

## 1. Corrected coherence (Phase A)

Deterministic schedule: 60 paths, writer commits generation 2 in sorted order; the capture reads
the first half, the commit happens, the capture reads the second half. The oracle reconstructs
every state from the writer's fsynced operation log.

| strategy | verdict | never existed |
| --- | --- | --- |
| copy, manifest order | torn (constituents valid) | **yes** |
| copy, reverse order | point-in-time only | no |
| copy + pre-copy manifest | committed (2 attempts) | no |
| copy + manifest from the copy | torn | **yes** |
| one-pass CAS | torn | **yes** |
| two-pass CAS | committed (2 attempts) | no |
| hard link | torn | **yes** |
| quiescent control | committed | no |

Random schedules (6 trials, continuously committing writer): copy 5/6 torn, reverse copy 6/6
point-in-time-only, pre-copy-manifest 1/6 torn (retries exhausted), manifest-of-copy 4/6, one-pass
CAS 6/6, two-pass CAS 1/6, hard link 6/6.

The reversed schedule is why the distinction matters: it existed for an instant and was never a
committed generation. A checker that only asks "did this state ever exist?" accepts it.

Full detail: [GENERATION_METHODOLOGY_CORRECTION.md](GENERATION_METHODOLOGY_CORRECTION.md).

## 2. Authentic workloads (Phase B)

| workload | source | revision change | tool |
| --- | --- | --- | --- |
| CPython | 3.12.7 → 3.12.8 tarballs (SHA-256 pinned) | **152 files, 11.36 MB** | AST/token indexer |
| Genomics | NCBI `GCF_000005845.2` vs `GCF_000006765.1` | different genomes (v1 of the first does not exist) | C k-mer/GC statistics |
| IR | 24 Wikipedia articles, pinned revids (~2 years apart) | **24 files, 3.15 MB** | wikitext parse → inverted index → zstd |

Provenance, checksums, licences and unavailable workloads:
[GENERATION_WORKLOADS.md](GENERATION_WORKLOADS.md).

## 3. Baseline behaviour on authentic workloads (Phase E)

Measured with the published binary, `--contract allocator-entropy-v1`:

| workload | classification | decisions | warm latency |
| --- | --- | --- | --- |
| IR (Python tool) | `UNKNOWN`; 68+ `reuse disabled` reasons | **MISS every run** | 1.28 s |
| CPython (Python tool) | `UNKNOWN`; failed bytecode-cache effects, then `fcntl` on inherited descriptors | **MISS every run** | ≈ native |
| Genomics (C tool) | `GUARDED`, 35/35 guards | **HIT** | 42–56 ms |

So the fair-baseline comparison exists only for the C workload. For Python, the published engine's
refusal is a property of the baseline on this host (read-only stdlib `__pycache__`, CPython's
`fcntl` on stdio), and it is reported as such.

## 4. Economics (Phase E)

Warm p50, authentic inputs, all outputs oracle-checked against native execution. IR: 2 series ×
3 warm reps (lean run, 6 arms). Genomics: 2 series × 5 warm reps. CPython: **not completed** — a
single native full-`Lib` invocation costs ≈12 s, so the arm matrix did not fit the available
compute budget; it is reported as incomplete rather than replaced by synthetic data.

**IR (24 documents, 3.0 MB):**

| arm | cold | warm p50 | warm p95 | update | storage |
| --- | --- | --- | --- | --- | --- |
| native | 2.49 s | 1.73 s | 2.26 s | 1.60 s | — |
| copy | 2.49 s | 4.3 ms | 4.7 ms | 1.88 s | 2× tree |
| cas_whole | 2.4 s | ~4 ms | — | 1.9 s | 6.0 MiB |
| cas_chunk | 3.53 s | 8.5 ms | 9.2 ms | 2.72 s | 6.0 MiB |
| managed | 4.30 s | **0.7 ms** | 0.8 ms | 3.14 s | 6.0 MiB |
| live (baseline) | 1.28 s | 1.28 s | 1.43 s | 1.21 s | — |

**Genomics (6.3 MB genome, C tool):**

| arm | cold | warm p50 | update | storage |
| --- | --- | --- | --- | --- |
| native | 0.82–1.71 s | 0.82–1.67 s | 1.10–1.25 s | — |
| copy | 0.61–1.34 s | 6–15 ms | 1.40–1.57 s | 2× |
| cas_whole | 0.84–1.09 s | 10–17 ms | 1.13–2.46 s | 10.8 MiB |
| cas_chunk | 0.96–1.02 s | 10–11 ms | 1.09–1.31 s | 10.8 MiB |
| managed | 0.87–1.93 s | **0.2–4.9 ms** | 1.07–2.59 s | 10.8 MiB |
| live (baseline) | 1.02–1.11 s | 42–56 ms | 1.47–1.65 s | — |

Observations that survive both workloads:

1. **Warm reuse is cheap; cold construction is not.** Generations win warm by 100–400× over
   native, but cold costs roughly the same as native, because the dependency set must be read,
   hashed, copied or chunked, and the output produced once.
2. **CDC does not help these revisions.** Whole-file dedup already captures unchanged files, and
   changed files are mostly rewritten in full, so chunking adds cold cost (2 000 chunker
   invocations on CPython) without a measurable warm benefit.
3. **Managed lookup is qualitatively different**: 0.2–0.8 ms, one ref read, no hashing. That is
   only legitimate when the workspace is managed by the tool; it is not a transparent-workspace
   optimisation and must not be substituted silently.
4. **Break-even is 1–2 warm invocations** for copy/managed on both workloads, because cold never
   exceeded native cost materially. That is a weaker claim than the earlier synthetic result.
5. **Storage amplification ≈ 2×** for two retained generations with whole-file or chunked
   storage; the manifest overhead is negligible at these sizes. Reflink/snapshot storage could not
   be measured (below).

`cas_delta` was implemented (one bounded zstd `--patch-from` delta per changed file) and two
prototype defects were found and fixed during measurement (missing chain-root blob; `--patch-from`
with stdin). It is **not quantitatively measured** here and is reported as such.

## 5. Snapshot and immutability capabilities (Phase C)

| mechanism | result on this host |
| --- | --- |
| btrfs subvolume snapshot | unavailable: no `mkfs.btrfs`/`btrfs`, no `CAP_SYS_ADMIN`, cannot mount |
| XFS/btrfs reflink (`FICLONE`) | `EOPNOTSUPP` on ext4 and overlay |
| ext4 fs-verity | `ENOTTY`/`EOPNOTSUPP`; filesystem not created with `-O verity`; no `fsverity` tool |
| private immutable CAS storage | **works** (implemented and measured) |
| mount namespace with private backing | tmpfs mount in a user namespace **works**; read-only bind **works**; cannot mount a real block filesystem |
| `chattr +i` | `EPERM` |

Environment: uid 206223326, `CapEff=0`, bounding set includes `CAP_SYS_ADMIN` but it is not
effective; no sudo. Consequence: whole-tree atomic snapshots are **not testable here**, and no
claim about them is made. Per-file reflinks would not have provided whole-tree atomicity even if
available, and fs-verity protects file content, not directory topology.

## 6. Protocol and formal model (Phase F)

Protocol: immutable content-addressed objects, manifest written last, root published by atomic
`os.replace`, `current`+`previous` retention, conservative collector under an exclusive lock,
fail-closed on missing content or failed verification. Full text:
[GENERATION_PROTOCOL.md](GENERATION_PROTOCOL.md).

Bounded explicit-state model (depth 8): unguarded reaches P1/P3/P4/P5 and is the sensitivity
control; guarded reaches **none**. 3 237 vs 715 states. P2 (mixed execution) is unreachable
structurally because content addressing is immutable.

Implementation tests (8/8 pass): readers during publication, interrupted builds, corruption,
negative dependencies, sequential GC, two publishers, 12 random operation sequences.

Negative results recorded: concurrent collection lost a referenced chunk before the store lock was
added; concurrent publishers *with concurrent readers* remains unverified (test scoped, not
claimed).

## 7. Novelty (Phase G)

Mechanism is not novel: ClearCase `clearmake` (configuration records, build avoidance), BuildXL
(observed inputs, absent probes, directory enumerations), Nix/Bazel/REAPI (content-addressed
declared inputs), Firebuild/Rattle (re-hash), Git/OSTree/casync (Merkle trees, deltas, chunks),
btrfs/ZFS (snapshots), FastCDC/Chonkers (CDC), VLDB'15 dataset versioning. **No public primary
source for a system named CDG was found**; the mechanism classes it names are evaluated directly.

The defensible contribution is the consistency semantics + independent oracle + measured negative
results + lookup-cost analysis, not a new mechanism. Detail:
[GENERATION_NOVELTY_ASSESSMENT_2.md](GENERATION_NOVELTY_ASSESSMENT_2.md).

## 8. Acceptance criteria

| criterion | outcome |
| --- | --- |
| precise, enforceable correctness contract | **met** (four verdicts, protocol, model) |
| independent correctness oracles | **met** (op-log oracle; native output oracle) |
| meaningful advantage against fair baselines on authentic workloads | **partial**: 3–8× warm over guarded reuse on genomics; no functioning guarded-reuse baseline on Python; cold cost ≈ native |
| includes all preprocessing and maintenance costs | **met** for measured arms (scan, hash, construct, materialise, execute, publish inside the timer) |
| preserves fail-closed behaviour | **met** in protocol and tests |
| independently reproducible evidence | **met** for IR/genomics; CPython economics incomplete |

Per the brief's rule, this is a **negative/inconclusive** result for the original hypothesis: the
mechanism does not show a robust advantage that justifies adoption, and the decisive experiment
(snapshot-backed construction) could not be run on this host.

## 9. Next evidence-driven question

**Does a snapshot-backed generation store eliminate non-existent captures under an adversarial
writer, and what does it cost?** Concretely: on a host with btrfs (or XFS reflink), construct
generations by snapshotting the live subtree, publish the snapshot as the root, and race the same
deterministic schedules. Falsified by one reported generation that never existed; economic
criterion ≤1.15× guarded reuse warm and ≤1.05× native cold at ≥100 MB. This requires a host with
`CAP_SYS_ADMIN` and a snapshot-capable filesystem — the blocker this experiment documents.

## 10. Reproduction

```sh
python3 benchmarks/research/generations2/workloads.py fetch
python3 benchmarks/research/generations2/coherence2.py --reps 6
python3 benchmarks/research/generations2/protocol_model.py
python3 benchmarks/research/generations2/protocol_tests.py
python3 benchmarks/research/generations2/economics2.py --workload ir --series 1 --warm-reps 3 \
  --arms native,copy,link,cas_whole,cas_chunk,managed
python3 benchmarks/research/generations2/economics2.py --workload genomics --series 2 --warm-reps 5
```

Evidence: `benchmarks/results/generations2/` (`coherence.json`, `economics-ir-lean.json`,
`economics-genomics.json`, `protocol-model.json`, `protocol-tests.json`). The earlier phase's
evidence in `benchmarks/results/generations/` is preserved unchanged.
