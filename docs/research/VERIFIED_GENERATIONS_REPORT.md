# Verified Incremental Execution Generations — Research 03

Status: experimental branch `research/immutable-generations`. No product code. Nothing merged into
`main`; `v0.3.0-beta.1` is untouched. Evidence:
`benchmarks/results/generations3/*.json`; harness `benchmarks/research/generations2/`.

## 1. Question and answer

**Question.** Do automatically discovered dependency closures, verified immutable generations and
compressed versioned storage give a defensible correctness/performance advantage over existing
execution-reuse systems?

**Answer (this round).** They give a large *latency and eligibility* advantage on workloads the
published engine refuses, and no storage advantage at all. The advantage is **conditional**: it
holds only under a closure contract that the published engine does not certify for those workloads.
That condition is the finding, not a footnote.

| claim | verdict |
|---|---|
| automatic discovery instead of a hand-written inventory | **holds** (closure is built from `tracejit explain --json`) |
| cached outputs verified before replay | **holds** (digest checked; tamper regression) |
| newly added dependencies invalidate | **holds** (union rescan; regression) |
| warm latency gain on Python workloads the engine refuses | **holds** (29–33 ms vs 1.45–2.09 s) |
| warm latency parity on engine-certified workloads | **holds** (7.4 ms vs 38.4 ms engine, 339 ms native) |
| storage advantage from content addressing / chunking | **fails** (whole CAS 1.4–2.0× the source tree) |
| safe concurrent publication + collection | **not established** (mechanisms implemented, no concurrent run) |
| certified correctness of replay under refusal | **not established** (see §5) |

## 2. Contract defects repaired (Phase A)

Seven defects were repaired in the harness and each has a regression that contains the pre-fix
implementation, asserts it exhibits the defect, then asserts the repaired path does not
(`regressions.py`, 7/7 passing, evidence `generations3/regressions.json`).

| # | defect | repair | regression |
|---|---|---|---|
| 1 | predefined file inventory | closure from engine discovery, all eight dependency classes | `R1` — unread file is absent from the closure; editing it does not invalidate |
| 2 | `apply_update()` iterated only the initial relative list | union of both trees; additions and removals | `R2` — added `pkg/added.txt` is applied |
| 3 | warm replay copied cached outputs unverified | SHA-256 + size checked before publish | `R3` — tampered cache is refused |
| 4 | CAS materialisation defaulted to `verify=False` | default `verify=True` | `R4` — corrupted blob is detected with no explicit argument |
| 5 | predictable `<name>.tmp` under shared locks | `pid.uuid` temporary, `fsync`, atomic rename; planted orphan never adopted | `R5` |
| 6 | storage charged only the object store | objects + generations + cached outputs + engine cache + retained versions | `R6` — total is the sum of the components |
| 7 | IR evidence had one series, report claimed two | `series_count()` counts distinct series in evidence | `R7` — duplicate rows count once |

`R5` is a hardening regression: the pre-fix failure is name predictability, not an observed
corruption. That is stated in the evidence rather than inflated.

**Superseded claims.** The earlier report's "2 series" for the IR workload is withdrawn: the
committed evidence contained one. The earlier storage figures are withdrawn: they omitted
materialised generations, cached outputs and retained versions, so they understated amplification.
The earlier dependency sets were inventories, so "dependency coverage" in that report described
the harness, not the engine.

## 3. Feature-matched engine (Phase B)

`featurized.capture()` runs the workload once under the published engine, reads
`tracejit explain --json`, and binds **every** dependency class the engine guards:

`file` (content SHA-256, size, mode), `metadata` (stat observation, including absent-path probes),
`executable` (content hash), `directory_open`, `directory_enum` (name, type and inode of every
entry), `symlink` (resolution), `symlink_metadata`, `entropy` (library hash), plus environment,
argv, cwd, runtime identity and the output digest. `verify()` recomputes all of it; any difference
is a miss, and a miss re-captures rather than replays.

The engine never replays because an output file and a content id exist: it replays only when the
whole recomputed closure and the cached output digest match.

### Contract differences, stated rather than hidden

1. **No snapshot while replaying.** The guarantee is "this output was produced from this verified
   closure", not "the tree was frozen". A generation that must survive deletion of the live tree
   needs the copy/CAS arms, at 1.8–17× the closure arm's storage.
2. **Refusal is not covered.** The engine refuses Python workloads because of effects it cannot
   guard (`failed filesystem effect is not guardable`, `unmodelled fcntl` on inherited
   descriptors). Binding the guarded inputs is *necessary* but not *sufficient* to prove those
   effects cannot reach the output. §5 quantifies this.
3. **Input/output overlap.** The IR workload stats its own output path before writing it; the
   closure records that observation, but the copy arms exclude the output from the generation, so
   copy semantics differ from live-tree semantics for that path.
4. **Inherited descriptor flags** are not in the closure. The declared contract excludes a caller
   that changes `O_NONBLOCK` on fds 0–2 between capture and replay.

## 4. Measurements (Phase H, partial)

One series per workload, 3 warm repetitions, medians; **no confidence intervals** because a single
series cannot support them. Every arm was checked against an independent oracle run on the same
tree; `ok`/`bad` counts are in the evidence. Unsupported arms are zero, not successes.

### IR corpus (24 pinned Wikipedia revisions, 3.15 MB, 24 changed files)

| arm | cold | warm | update | warm after update | retained |
|---|---|---|---|---|---|
| native | 1963 ms | 2088 ms | 1976 ms | 1785 ms | 0 |
| published engine | 2310 ms | 1889 ms (all MISS) | 2533 ms | 2172 ms | 8.8 MiB |
| **verified closure** | 2572 ms | **33 ms** | 1802 ms | **48 ms** | **3.4 MiB** |
| copy generation | 2109 ms | 32 ms | 2055 ms | 25 ms | 9.4 MiB |
| whole CAS | 2740 ms | 32 ms | 2195 ms | 21 ms | 15.5 MiB |
| chunk CAS | 2649 ms | 30 ms | 2389 ms | 43 ms | 15.5 MiB |

### Genomics (two *E. coli* assemblies, engine-certified `Guarded`)

| arm | cold | warm | retained |
|---|---|---|---|
| native | 336 ms | 339 ms | 0 |
| published engine | 526 ms | 38 ms (`HIT`), with `DEOPT`/`MISS` also observed | 129 KiB |
| **verified closure** | 544 ms | **7 ms** | 113 KiB |
| copy generation | 478 ms | 6 ms | 10.9 MiB |
| whole CAS | 570 ms | 17 ms | 21.7 MiB |

### CPython source subset (predeclared: `asyncio`, `json`, `email`, `unittest`; 3.12.7 → 3.12.8, 12 changed files)

| arm | cold | warm | retained |
|---|---|---|---|
| native | 1585 ms | 1454 ms | 0 |
| published engine | 1637 ms | 1646 ms (all MISS) | 11.1 MiB |
| **verified closure** | 1987 ms | **30 ms** | 3.9 MiB |
| copy generation | 1804 ms | 30 ms | 6.2 MiB |
| whole CAS | 2143 ms | 39 ms | 7.7 MiB |

**Break-even.** Extra cold cost over native is 0.2–0.6 s; warm saving is 0.33–2.06 s per
invocation, so break-even is 1–2 invocations on all three workloads. This is a small-corpus
result: the full CPython `Lib` corpus (≈12 s per invocation) was **not** run and is reported
separately as infeasible in this budget, per the predeclaration in `workloads.SUBSETS`.

**Dependency coverage** (closure classes, IR / CPython / genomics): files 79 / 132 / 3; metadata
144 / 193 / 4; directory enumerations 10 / 14 / 0; symlinks 2 / 2 / 0; executables 2 / 1 / 1;
guards 341 / 507 / 23. Zero incorrect hits across all completed arms.

**Storage.** Content addressing did not help: whole-file CAS retained 1.4–2.0× the source tree,
chunking matched it, and plain copies were smaller. The only compact arm is the closure arm, which
retains no generation and therefore cannot serve a deleted live tree. Compression, delta chains and
CDG-style frames were implemented in earlier rounds but are not measured here; the delta arm was
excluded from this run, so no claim is made about it.

## 5. Correctness under refusal (Phase C, partial)

Refusals observed: IR 88 reasons / 341 guards (`UNKNOWN`); CPython subset 69 / 507 (`UNKNOWN`);
genomics 2 / 23 (`Guarded`). Example reasons from the IR dump: `failed filesystem effect is not
guardable`, `unmodelled successful syscall 72` (`fcntl`), `clone file-descriptor`, `syscall 5`
(`fstat` on a pipe).

The Python warm speedups in §4 are therefore **not** an engine-certified reuse result. They are the
latency of replaying a cached output after recomputing a closure that the engine's own analysis
says is incomplete for those effects. Two readings are possible and this round cannot separate
them:

* the unguarded effects are irrelevant to the output, so the closure is sufficient in practice;
* some invocation would differ because an unguarded effect reached the output, and the closure would
  replay a stale result.

The experiments show zero incorrect hits on three workloads; that is evidence, not proof. Until the
`fcntl`/failed-effect semantics are implemented with adversarial tests, the Python numbers must be
read as an **upper bound on the benefit of verified closure reuse**, not as a certified guarantee.
This is exactly the gate the brief says not to skip, and it is not met.

## 6. Concurrent publication and collection (Phase E, mechanism only)

Implemented: unpredictable temporary objects with `fsync` before atomic rename; generation content
addressed by digest; root publication with optional compare-and-swap under the store lock
(`Store.Conflict`); reader leases with expiry, consulted by `gc()`; verification by default on
materialisation.

**Not verified.** No concurrent publisher/reader run, interruption test or crash-boundary test was
executed this round, so the gate "concurrent publication and collection are safe" is **open**.
Visibility atomicity (`os.replace`) is not crash durability: the rename is atomic for observers, but
directory entry durability needs `fsync` of the containing directory, which is not yet done.

## 7. Adoption gates

| gate | status |
|---|---|
| automatic dependency discovery intact | **met** |
| cached outputs verified | **met** |
| newly added dependencies invalidate | **met** |
| concurrent publication/collection safe | **not met** (no run) |
| equivalent correctness work in comparisons | **partly met** (closure verified in every arm; engine refuses Python) |
| benefit across multiple authentic workloads | **met for latency** (3 workloads, 46–64× on refused ones), **not met for storage** |

**Decision.** Do not release v0.4 and do not merge. Retain the generation architecture as a
documented, conditional positive for latency and a clear negative for storage, and prioritise
Phase C runtime compatibility: the engine's refusal, not the absence of a cache, is the binding
constraint on Python reuse.

## 8. What this round did not do

Full CPython corpus; ≥100 Wikipedia documents; second/third measurement series and confidence
intervals; delta and CDG-inspired arms; Firebuild, samtools, minimap2 or seqkit; snapshot, reflink,
fs-verity or private backing filesystems (no `CAP_SYS_ADMIN`, `EOPNOTSUPP`, `ENOTTY` — unchanged);
concurrent and crash tests; a complete Phase C classification census. Each is a real gap, not a
silent omission, and none is counted as a success above.

## 9. Reproduction

```
python3 benchmarks/research/generations2/regressions.py
python3 benchmarks/research/generations2/economics3.py --workload ir --series 1 --warm-reps 3 \
  --arms native,live,closure,copy,cas_whole,cas_chunk \
  --output benchmarks/results/generations3/economics-ir.json
# same for --workload genomics, and --workload cpython --subset cpython-subset
```

Requires the published binary at `/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit`
and the cached workloads from `workloads.fetch_all()` (all downloads are pinned by digest in the
evidence `provenance`).
