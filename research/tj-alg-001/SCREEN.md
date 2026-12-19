# TJ-ALG-001 — algorithmic discovery screen

Status: screening record, written before the diagnostic run. Branch `research/tj-alg-001`,
base `7e752ac9ea4960043131505177c896fd433ade2b` (includes the P0-F1 permission fix).

Zero spend. No new benchmark campaign. No run of the frozen TJ-E001 protocol. No production
code changed. No frozen record changed. No merge.

## 0. Question and the facts already fixed

The question is whether a mechanism can reduce the real, end-to-end cost of execution reuse when
strict correctness is kept, and whether a cheap local test rejects it.

The following facts are inputs, not claims re-derived here:

- TJ-ECON-001 is a bounded descriptive record. Its startup-inflated totals are withdrawn, and so
  is every U/H value. Its corrected residual still includes startup
  (`research/tj-econ-001/CORRECTION.md`).
- TJ-ADMIT-001's adaptive admission was tested end to end. It beat native by 1,492.60 ms, was
  670.62 ms worse than `always`, and the net came from one workload (`cpu-spin`)
  (`research/tj-admit-001/REPORT.md`).
- TJ-ADMIT-002 failed cross-host confirmation on two of three hosts. TJ-COST-001 failed its
  primary host-independent prediction gate (`research/tj-admit-002/REPORT.md`,
  `research/tj-cost-001/REPORT.md`).
- TJ-CACHE-001 is a model result (`REVISE`), not a runtime result. No selector was implemented
  (`research/tj-cache-001/REPORT.md`).
- The warm-hit path is close to the verified-replay floor. Sharing validated guard results across
  runs, skipping re-hashing on metadata, and exposing bytes before verification were rejected on
  correctness (`docs/VALIDATED_REPLAY_PERFORMANCE.md`).
- The warm-hit fixed cost is about 11 ms plus about 6 ms of strict hashing on one host; commands
  under about 15 ms lose on a hit. Lazy candidate decode is in place; candidate cost grows with
  retained records (`docs/HIT_OVERHEAD_PROFILE.md`, `docs/research/RESEARCH_GRAPH.md`).
- Restoring an already-matching destination is optional and measured: median hit 29.423 ms to
  7.120 ms on a 16 MiB output, with an inode/ctime difference and a concurrent-writer window
  (`research/tj-restore-001/README.md`).
- Phase 11 found independent zstd manifest compression already cuts manifest bytes 57.5–58.6 %,
  so the persistent Merkle directory DAG was not built. Phase 12's discovery-to-contract gate
  did not pass (`PROJECT_STATE.md`).
- The P0-F1 fix now refuses reuse when permission observations are missing or conflicting. This
  can only lower reuse eligibility; it cannot make an old hit cost disappear.

## 1. Notation and cost model

For one command identity, at the point a reuse decision is repeated:

- `D`: native execution cost, process startup included when the comparison is wall time.
- `C`: cold traced cost (`C = D + premium + capture/store` when there is a premium).
- `H`: hit cost.
- `q`: probability that a candidate passes all guards and is served.
- `n`: number of invocations in the session.

A hit decomposes as:

```
H = V + R + O + E
```

- `V`: validation (full content hashing and guard checks).
- `R`: restore or replay, after every guard passes.
- `O`: fixed lookup, decode, SQLite and process work.
- `E`: residual (startup not measured separately, allocation, presentation).

For a stable repeated identity, the usual integer break-even count after the cold run is:

```
n* = ceil((C - D) / (D - H)),  with a floor of 2 total invocations
```

This is a cost identity, not a measurement. It also shows the two ways a mechanism can win:
lower `H` (validation, representation, restore), or avoid paying `C - D` on identities that do
not repay it (admission). It cannot win by making `H > D` unless reuse is forced.

Correctness constraint for every row below: a mechanism may remove work only when the removed
work cannot change an observable. No result may expose output before every guard passes. No
metadata-only or event-only acceptance is allowed.

## 2. Mechanism screen

Each row states the closest known prior art, the gap that remains defensible, the terms it can
move, and the condition under which it beats the current approach.

### 2.1 Incremental dependency validation

**Prior art.** Salsa red-green validation (revisioned database, equal recomputed values stop
propagation), Adapton (demand-driven dirtying), Riker (re-evaluates a traced dependency model
before skipping a command), Firebuild (revalidates recorded inputs at reuse), and ccache direct
mode (manifest of include paths and hashes). The local records already cover this ground in
`docs/research/RESEARCH_GRAPH.md` (P4, H3, H7, H8) and `docs/final/P1_DEPENDENCY_DAG.md`.

**Defensible gap.** None for general mutable inputs. Salsa's revision and Adapton's dirty edges
need a source-level dependency graph or a trustworthy change source. A traced Linux process has
neither. `mtime`/size, inotify/fanotify, or a prior validation result cannot prove that bytes did
not change: the project already has a same-size, same-timestamp rewrite regression, and the text
in `docs/VALIDATED_REPLAY_PERFORMANCE.md` rejects cached guard results and metadata fast paths.
fs-verity is sound only for explicitly immutable files and was already rejected as a default
because ordinary writable inputs dominate and setup is not portable (H7). fanotify still needs
overflow, gap, rename and mount handling plus a full fallback, so it adds complexity without
removing validation on the general path (H8).

**Cost model.** It could reduce `V` from `hash(bytes(inputs))` to `O(changed bytes)` only if a
trusted change channel were free. With a fallback the expected validation is
`P(trusted) * V_cheap + (1 - P(trusted)) * V_full`; if `P(trusted) < 1` it is not a strict
correctness mechanism unless the trusted case is itself a proof (for example, a kernel-verified
immutable object).

**Condition to beat current.** An input class whose bytes are provably immutable under a supported
kernel/filesystem contract, where guard hashing dominates `H`. That is a separate opt-in
workload contract, not a general reduction.

**Screen outcome: KILLED on the gap, not by a new run.** The general mechanism is closed by prior
correctness analysis. Immutable fs-verity inputs remain a possible opt-in contract, but H7
already rejected that for the default path and this task asks not to repeat prior negatives.

### 2.2 Hierarchical reuse decisions

**Prior art.** Riker and ccache operate at command/compilation-unit granularity. Firebuild caches
commands inside a build and uses recorded processes as its unit. Build Systems à la Carte and
Adapton describe task/function-level incremental graphs; Bazel and Ninja reuse targets, not
arbitrary subprocesses of an unmodified command. TraceJIT's own graph records P6 ("workflow-level
reuse is not implemented") and the Phase 1 handoff deferred partial-graph/sub-command caching
until whole-command dependency completeness was demonstrated.

**Defensible gap.** Yes, for a narrow class: a child process inside a traced command whose inputs
are unchanged while the outer command's key changes (for example, a parameter to a later stage).
The child's output is a reusable partial computation. This is different from whole-command reuse
and from build-system target reuse: TraceJIT observes the process tree directly, but has no
record or replay decision at a child boundary.

The gap is not free. Reuse at a child requires: (a) that child's own effect closure is complete,
(b) a sound way to replay its outputs (streams/files/descriptors) into the parent without exposing
unverified bytes, (c) correct ordering of side effects relative to siblings, and (d) a rule for
when the added bookkeeping is cheaper than running the child. Current pipes and descriptor
provenance make this a restricted-workload pilot, not a general V1 feature.

**Cost model.** Let a command have a reusable child stage `A` and a changing remainder `B`:

```
D = c_A + c_B + overhead
H_hier = V_A + R_A + c_B + O + overhead
```

The saving per hit is `c_A - (V_A + R_A + O)` when `A`'s guards pass. The cold cost is
`C_hier = D + capture_A`; a missing or invalidated `A` pays `c_A` again and must retrace. With
whole-command reuse unavailable because `B` changes, the relevant comparison is
`H_hier < D`. For a stable child and changing outer work, the break-even count is
`1 + (C_hier - D) / (D - H_hier)`.

**Condition to beat current.** `A`'s native cost is larger than the full validation of `A`'s
inputs plus verified replay of `A`'s output, and the outer variation defeats whole-command reuse.
Stream replay is cheaper than file restore; large or expensive children are the favourable case.
Small children lose to fixed overhead and validation.

**Screen outcome: SURVIVOR, rank 1.** The gap is real, the cost model can move `H`/avoid a
useless whole-command miss, and one small diagnostic can measure it on a benign local workload.

### 2.3 Amortized validation cost

**Prior art.** Riker validates a dependency model once per build step; build systems hash shared
inputs per graph; Buck2/DICE and Salsa reuse values across a revision. TraceJIT's cache is
per-command and one process per command. Its records explicitly reject shared cross-command
validation summaries without a trustworthy change channel and reject sharing a digest between
guard kinds in one pass (`docs/final/P1_DEPENDENCY_DAG.md`, `docs/HIT_OVERHEAD_PROFILE.md`).

**Defensible gap.** None for separate invocations. Validating two commands against the same file
at times `t1 < t2` does not prove the bytes were unchanged between them; any external write in
the interval is unobserved. Holding locks over both executions would change the execution
contract and does not cover writers that ignore advisory locks. Within one guard pass, sharing a
digest between different guard kinds was already rejected because the same path can be observed
under different predicates.

**Cost model.** Amortization divides `V` by the number of cached consumers `m`, but only if all
`m` validations are covered by one proof. Without a snapshot or immutability proof, the expected
cost includes the probability of an unobserved mutation times an unbounded correctness failure;
that is not an admissible trade.

**Condition to beat current.** An atomic snapshot or a trusted immutability contract that covers
all consumers, with a single proof significantly cheaper than `m` full validations. That is the
same missing oracle as §2.1, not a new mechanism.

**Screen outcome: KILLED on strict correctness.**

### 2.4 Adaptive admission under observed cost

**Prior art.** Existing project policies `never`, `always`, `auto`, `auto-v1`, and
`--admission adaptive`; TJ-ADMIT-001 measured per-identity `D`, `C`, `H`, a Jeffreys reuse
estimate, an exploration budget, durable pending evaluation and abandonment. TJ-ADMIT-002 tested
the rule on three hosts and fresh workloads; TJ-COST-001 tested host-independent prediction. The
older `auto` threshold and mixed-session numbers are in `docs/ECONOMIC_ADMISSION.md`.

**Defensible gap.** None. The remaining uncertainty is not an estimation method that a better
online algorithm can remove: before a first trace, the future number of reuses is unobserved, and
`always` pays no measurement run while an adaptive policy must. Cross-host failures were caused
by host-dependent hits and ceilings, not by a missing bandit or regression. Changing the rule
again would repeat tested work.

**Cost model.** For `k` repeats with reuse probability `p` and premium `W = C - D`, expected
benefit is `p (D - H) - W`; the break-even is `p* = W / (D - H)`. The existing policy already
refuses when its estimate fails this test, and the hard part is estimating `p`, not tuning it.

**Condition to beat current.** A new cheap observation that predicts future reuse before the
first trace. No such observation is available in the current interface, and prior feature-based
attempt failed its primary gate.

**Screen outcome: KILLED.** Already tested, including cross-host; do not repeat.

### 2.5 Partial execution reuse

**Prior art.** Checkpoint/restart and process snapshot systems (for example CRIU), incremental
computation (Adapton/Salsa), Firebuild command reuse, content-defined chunking for partial
artefacts (FastCDC), and the project's partial-output/restore work. TraceJIT's contract forbids
exposing any output byte before every guard passes, and the multi-output restore is not
crash-atomic. Phase 14 also tested semantic certificate reuse and found certificate checks lose
to incremental repair for shortest paths and win only in synthetic flow cases; nothing was
integrated.

**Defensible gap.** None for an unmodified process under this contract. A black-box trace can
group effects by process or file output, but it cannot attribute parts of stdout or of one output
file to a subset of inputs without a semantic model. Reusing a prefix or a subset of execution
would need a proof that the skipped operations cannot affect the retained suffix, including
stream ordering, exit status and hidden side effects. Without that proof it is either a cache of
unverified bytes or a domain-specific certificate, which Phase 14 already bounded.

**Cost model.** A partial reuse scheme must pay a partition/attribution cost plus validation of
the retained part and recomputation of the changed part. If the attributable fraction is `f`,
the best case is `f * (D - H) - attribution_cost`; for arbitrary commands attribution is the
unsolved term.

**Condition to beat current.** Programs whose partial results have explicit, mechanically
checkable dependency partitions (for example pure functional stages or certified algorithms),
not arbitrary Linux processes. That is outside the V1 mechanism.

**Screen outcome: KILLED on the gap/strictness.**

### 2.6 Compositional execution fingerprints

**Prior art.** Merkle trees and content-addressed stores (Git, Nix), ccache direct-mode
manifests, Bazel action keys, functional build systems, and Riker's trace-derived model. Within
TraceJIT, the lookup key plus flat guard list is the current fingerprint; the Phase 11 manifest
compression negative and the Phase 12 discovery-to-contract gate are local prior work. The P1
dependency DAG design lists Merkle/chunk hashing for mutable files as deferred and mtime-only
acceptance as rejected.

**Defensible gap.** No gap that lowers the hit path. A compositional root over leaf content
digests still needs every leaf digest computed unless a trusted change channel or immutable
representation supplies them. It can speed up comparison of already-computed digests, but the
dominant hit cost is reading and hashing the bytes, not comparing 32-byte hashes. Using a
metadata-only composition is the rejected shortcut. Using it only as a rejection precheck is
already allowed and does not improve a successful hit; the existing guard order is fixed and
pinned by tests.

**Cost model.** For `m` dependencies of sizes `s_i`, current `V = Σ hash(s_i)`. A Merkle root
over leaves costs at least `Σ hash(s_i)` to build or check on mutable files; it saves only
`Σ compare(digest_i)`, which is negligible against the hashes. Shared subtree reuse across records
again requires a trusted immutability oracle.

**Condition to beat current.** If a dependency subtree's digest can be obtained from a trusted
kernel/object store without reading its bytes, and many records share that subtree. That reduces
to §2.1/§2.7 and is not available for general writable files.

**Screen outcome: KILLED on the cost model and prior manifest results.**

### 2.7 Low-overhead correctness-preserving state representations

**Prior art.** fs-verity authenticated Merkle trees (H3/H7), FastCDC content-defined chunking
(H4), compressed manifests (Phase 11), reflink/chunk dedup (unavailable on ext4 here), CAS
compression, lazy candidate decode, and the TJ-RESTORE-001 destination-elision representation.
The project also rejected daemons/shared-memory caches on complexity and measured startup, and
rejected mmap/fused hashing because it exposes bytes before verification
(`docs/HIT_OVERHEAD_PROFILE.md`, `docs/VALIDATED_REPLAY_PERFORMANCE.md`).

**Defensible gap.** No general one. A representation can only omit work when it carries a proof:
fs-verity does for immutable files, but H7 rejected that as a default and it requires a
filesystem/setup contract; chunk dedup changes storage and does not remove the write needed to
publish a fresh verified inode; restore elision already exists as an opt-in with disclosed
inode/ctime and writer-window limits. A compressed or lazy representation still must materialise
and verify bytes before exposure. No new representation was identified that preserves the
contract across ordinary writable inputs.

**Cost model.** A representation with storage cost `S` and restore cost `R` trades bytes moved for
a proof or for a different I/O path. Saving `R` by reference-counting or hard-linking breaks
isolation (the destination can mutate the cached inode); CoW/reflink would preserve isolation but
was not available on the measured filesystem. Compression saves storage at the cost of
decompress+verify on every hit.

**Condition to beat current.** A filesystem guarantee (immutable digest or CoW clone) available on
the workload, plus a proof that metadata and inode semantics match native. That is an opt-in
environment contract, not a broad mechanism.

**Screen outcome: KILLED for the general contract.** fs-verity and restore elision are already
bounded/rejected; no new state representation survives without an environment contract.

### 2.8 Online estimation of reuse profitability

**Prior art.** TJ-ADMIT-001's per-identity online measurement with measured `D`, `C`, `H`,
Jeffreys prior, exploration budget and one-way abandonment; TJ-ADMIT-002 cross-host failure;
TJ-COST-001 host-independent prediction failure; the older `auto` policy in
`docs/ECONOMIC_ADMISSION.md`. General online-learning literature (bandits, change-point
detection) is applicable only if a better decision can be made from the same observations.

**Defensible gap.** None. The online estimator already measures the identity's own costs when it
can and pays the minimum number of observations needed to see the first hit. A more elaborate
estimator cannot know the session end or future invalidation before they occur. The earlier
cross-host rule failed because constants estimated on one host did not transfer, not because a
stronger online algorithm was absent; a per-identity method is already the conservative answer.

**Cost model.** The same expected-cost inequality as §2.4;
`E[benefit] = p(D - H) - (C - D)`. Better estimation can only reduce uncertainty in `p` or the
cost components. The current rule already refuses on missing direct sample, no observed repeat,
`H >= D`, and insufficient margin; additional modelling would require new information, not a new
estimator.

**Condition to beat current.** Direct observation of future repeat count or invalidation, which
the process interface does not provide. Without that, a new online scheme cannot be shown to beat
the tested one for the right reason.

**Screen outcome: KILLED. Do not repeat.**

### 2.9 Workload-specific break-even boundaries

**Prior art.** The harness definition `max(1, ceil((C-D)/(D-H)))`; four explicit break-even
definitions in Phase AF; artifact-size break-even in `docs/ARTIFACT_BENCHMARKS.md`; the Phase 13
economic crossover (intensity alone does not make discovery beat declaration); TJ-ECON-001's
withdrawn totals; TJ-ADMIT-002's host-specific ceilings; and TJ-COST-001's failed feature-based
prediction. The per-row cost table in TJ-ADMIT-002 gives `D`, `C`, `H` on three hosts.

**Defensible gap.** No useful new boundary is identifiable from available measurements without a
new data campaign, which this task forbids. A workload-specific boundary would need either a
cheap predictor of `D`, `C`, `H` from features (tested and failed at the primary gate) or a
per-workload measurement pass (which is adaptive admission already tested). A boundary derived
from a fixed workload class would overfit one host; the cross-host record already shows the sign
of the same row changes across hosts.

**Cost model.** Break-even is not a mechanism by itself; it is a decision threshold on the same
`D`, `C`, `H` terms. A better boundary can only help if it predicts one of those terms more
accurately before they are measured. No such predictor is established.

**Condition to beat current.** A calibration-free, host-independent predictor of `H` or `p` that
beats the current rule on held-out hosts. TJ-COST-001 did not. Repeating the search on the same
exposed rows would not be new evidence.

**Screen outcome: KILLED on prior negative evidence and no new data allowed.**

## 3. Ranking and selection

The table scores survivors only; all other rows are killed above.

| rank | mechanism | expected gain | cost of a bounded test | gain / test-cost | decision |
| ---: | --- | --- | --- | --- | --- |
| 1 | hierarchical reuse decisions (§2.2) | moderate to high only when a child stage is expensive relative to validation and replay | low: one local two-stage diagnostic on CPU with fabricated benign input | high | **pick for diagnostic** |
| — | all other eight mechanisms | none with a defensible strict-correctness gap, or already measured negative/bounded | not tested again | — | killed |

No second pick: the remaining rows fail on either a tested negative result or a strict-correctness
argument, so spending a diagnostic on them would only repeat work.

## 4. Diagnostic plan for the one pick

The diagnostic is a mechanism screen, not an engine change. This host has no Rust toolchain and
the project records have no reusable binary, so the test uses a small standalone strict-caching
harness on a benign, deterministic local workload. No production code, guard, protocol or frozen
record is touched.

**Workload.** A two-stage local pipeline over a fixed generated input:

1. Stage A: `/usr/bin/gzip -n -6 -c <input>` produces an intermediate byte stream. With `-n` and
   a fixed environment, its output depends only on the input bytes and the executable.
2. Stage B: a small compiled C consumer reads the intermediate stream, combines it with a
   per-invocation parameter, and writes a tiny final line. The parameter changes every
   invocation, so the whole-command identity changes every time and whole-command reuse cannot
   hit.

**Arms.** `direct` runs A and B every invocation. `hierarchical` caches only A's output under a
key of the A invocation and the full content digest of A's input and executable; on every
invocation it validates the full input digest, verifies A's cached output digest before use, and
then runs B. On a miss it runs A, stores the verified output, and then runs B. All validation,
storage and replay are inside the timed end-to-end region. Output verification against an
independent oracle is outside the timed region.

**Sizes and repetitions.** 256 KiB, 4 MiB and 32 MiB inputs, to expose the break-even boundary.
One cold invocation is timed separately per size for the hierarchical arm. Then 12 paired
repetitions per size alternate direct and hierarchical invocations with distinct B parameters.
Report medians, means, sample standard deviation, coefficient of variation, min/max, and a paired
median difference with a bootstrap 95 % interval. At least 10 warm repetitions are required;
12 are used.

**Correctness gate.** Every timed invocation's final stdout bytes and exit status must equal a
fresh direct oracle for that input/parameter. A separate in-place same-size mutation restores the
input's mtime, keeps all metadata otherwise equal where possible, and must make the hierarchical
arm miss and recompute; its output must equal a direct oracle on the mutated input. A cache with
a corrupted stored output must also be rejected rather than exposed. Any failure kills the
mechanism regardless of timing.

**Verdict rule (fixed before the run).** `WORTH A BOUNDED PILOT` only if every correctness check
passes and the hierarchical arm reduces steady-state end-to-end median cost by at least 20 %
against direct at 4 MiB or 32 MiB, with the paired bootstrap 95 % lower bound above zero.
Otherwise `KILLED`, with the failing measurement named.

**Known limits of the diagnostic.** It tests economics and a restricted replay contract, not
TraceJIT's trace-level composition or pipe model. The harness hash is BLAKE2b, not TraceJIT's
BLAKE3; the timing therefore describes this prototype and does not claim an engine speedup. It
does not test file-output restoration or concurrent writers. No result may be promoted to the
engine without a separate bounded pilot and correctness design.

## 5. Files and citations

Local evidence used in this screen:

- `PROJECT_STATE.md` (TJ-ADMIT-001, TJ-ECON-001, Phase 11–15, P0-F1)
- `research/tj-admit-001/REPORT.md`
- `research/tj-admit-002/REPORT.md`
- `research/tj-cost-001/REPORT.md`
- `research/tj-cache-001/REPORT.md`
- `research/tj-restore-001/README.md`
- `research/tj-econ-001/CORRECTION.md`
- `docs/ECONOMIC_ADMISSION.md`
- `docs/VALIDATED_REPLAY_PERFORMANCE.md`
- `docs/HIT_OVERHEAD_PROFILE.md`
- `docs/research/RESEARCH_GRAPH.md`
- `docs/final/P1_DEPENDENCY_DAG.md`
- `docs/audits/PHASE1_PHASE2_HANDOFF.md`

External prior art (read from the cited work or from the project's prior-art notes; no novelty
claim rests on this list):

1. C. Curtsinger, D. W. Barowy, *Riker: Always-Correct and Fast Incremental Builds from Simple
   Specifications*, USENIX ATC'22, <https://www.usenix.org/system/files/atc22-curtsinger.pdf>.
2. Salsa reference, red-green algorithm, <https://salsa-rs.github.io/salsa/reference/algorithm.html>.
3. Adapton project and PLDI 2014 paper (Hammer et al.), <https://github.com/adapton/adapton.rust>.
4. A. Mokhov, N. Mitchell, S. Peyton Jones, *Build Systems à la Carte*, ICFP 2018,
   <https://doi.org/10.1145/3236774>.
5. Firebuild, <https://github.com/firebuild/firebuild>.
6. ccache manual, direct mode and manifests, <https://ccache.dev/manual/latest.html>.
7. Linux fs-verity, <https://docs.kernel.org/filesystems/fsverity.html>.
8. Linux fanotify, <https://man7.org/linux/man-pages/man7/fanotify.7.html>.
9. E. Dolstra, *The Purely Functional Software Deployment Model*, PhD thesis, 2006,
   <https://edolstra.github.io/pubs/phd-thesis.pdf>.
10. W. Xia et al., *FastCDC: A Fast and Efficient Content-Defined Chunking Approach for Data
    Deduplication*, USENIX ATC'16,
    <https://www.usenix.org/system/files/conference/atc16/atc16-paper-xia.pdf>.
11. CRIU checkpoint/restore, <https://criu.org/>.
