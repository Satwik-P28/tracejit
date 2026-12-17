# TJ-DIFF-001 — matched-information cost model and screening result

| item | value |
| --- | --- |
| Status | Analytical development and synthetic mathematical checks only. No experiment, benchmark, build, product code, spend, frozen confirmation run, or new performance claim. |
| Date | 2026-12-17 |
| Branch | `research/tj-diff-001` (PR #124, open draft, additive commit) |
| Base | `main` `4c17dcd56e9cd8167590d350084d0c6a7dc753d1`; PR #124 head at start `a1e64a22c1777449727c70a8ee21e1a5e13ea657` |
| Question | Does TraceJIT have a defensible computational advantage over existing reuse mechanisms under explicitly matched information and resource assumptions? |
| Prior work | `research/tj-diff-001/ANALYSIS.md` (same branch) is the base analysis. This file adds the requested baseline matrix, formal cost model, break-even derivations, narrow-family screen, and synthetic checks (`check_cost_model.py`, `evidence/cost_model_checks.json`). |
| Non-claim | Nothing here measures TraceJIT or any baseline. No number below is a performance confirmation. No frozen, killed, or negative record is reopened, replaced, or weakened. |

**Labels.** **FACT** is stated in a cited repository record or a cited source. **ARGUMENT** is derived here from stated premises. **HYPOTHESIS** is unverified. **SYNTHETIC CHECK** is a finite arithmetic check of a derivation on chosen parameters, not a measurement and not a proof over all inputs.

## 0. Live state and scope

- **FACT.** At the start of this work order: `main` = `4c17dcd56e9cd8167590d350084d0c6a7dc753d1`; PR #124 is open draft, base `main`, head `a1e64a22c1777449727c70a8ee21e1a5e13ea657`; branch `research/tj-diff-001`; mergeable. The PR adds only `research/tj-diff-001/ANALYSIS.md` (253 lines).
- **FACT.** Binding prior records read before writing: `research/tj-diff-001/ANALYSIS.md`; `research/tj-econ-001/REPORT.md` and `CORRECTION.md`; `docs/COMPETITIVE_EVIDENCE_AUDIT.md`; `docs/FIREBUILD_CROSS_VERSION_RESULTS.md`; `DECLARED_ACTION_BASELINE.md`; `research/tj-cache-001/MODEL.md` and `PRIOR_ART.md`; `research/LITERATURE.md`; `research/CLAIMS.md`.
- **FACT.** Preserved as-is: TJ-E001 is frozen `BLOCKED_ON_HOST_QUALIFICATION`; TJ-ALG-001 and TJ-ALG-002 are killed at their design gates; TJ-ECON-001 is a closed descriptive record with its startup-related values withdrawn. This document does not change them.
- **ARGUMENT.** Therefore all conclusions below are conditional on the stated model and on the cited qualitative behavior of each baseline. They are not confirmation of any runtime property.

## 1. Matching rule (information and resources)

**ARGUMENT.** A comparison is *matched* when both candidate and baseline receive the same dependency information and the same preprocessing budget, and pay the same correctness policy. Concretely:

| dimension | matched condition |
| --- | --- |
| Dependency information | The baseline knows the same dependency set that TraceJIT observes: executable and loader identity, argv, environment, cwd, credentials, file and directory content/metadata, descriptor state, output pre-state. |
| Preprocessing | If TraceJIT traces to discover dependencies, the baseline receives an equally strong discovery pass or an oracle dependency list at no cost. Discovery cost is counted once in both arms. |
| Correctness policy | Both refuse unmodelled or nondeterministic state; both verify cached output before exposure; both use full content digests where no trusted immutable summary exists. |
| Storage and restore | Same cache placement, capacity/eviction, restore method, page-cache warmth, and delivery requirement (bytes must reach the caller). |
| Workload and admission | Same invocation sequence, repetition model, cold/warm state, and break-even definition. |

**ARGUMENT.** If a baseline is denied information TraceJIT uses, a TraceJIT win only shows that the baseline's key is incomplete. That is a configuration/coverage difference, not a computational advantage. This document therefore screens two baseline variants separately: **matched (oracle)** with acquisition cost `A = 0`, and **human-declared** with one-time authoring cost `A > 0` and possible omission error.

## 2. Cost model

**ARGUMENT.** For one command identity, define scalar costs in the same unit (for example, CPU-plus-I/O-equivalent time):

| symbol | meaning |
| --- | --- |
| `D` | Native execution cost of one invocation (no reuse). |
| `O` | Observation/acquisition premium of one traced execution: tracing, classification, guard synthesis, and record write. `O = C - D` is the cold premium over native execution `D`. |
| `H` | Hit path cost = fixed startup/lookup + validation + output verification/restoration/delivery. |
| `M` | Metadata maintenance cost charged per invocation (record decode, schema upkeep, eviction/GC share, decision persistence). Included in `H` when `H` is the total hit cost; kept separate in the derivation below. |
| `V`, `R`, `F` | Components of `H`: validation `V`, verification + restoration + delivery `R`, fixed cost `F`; so `H = F + V + R` excludes `M`, and total hit cost is `H + M`. |
| `p` | Reuse probability: probability that an invocation serves a valid recorded result. |
| `q` | Invalidation probability: conditional probability that a record which exists fails validation because observed state changed. For a persistent record, `p = (1 - q)` when every invocation is a lookup; keep general `p` where record existence and validity differ. |
| `t` | Probability that a miss triggers a trace/refresh (instead of a direct native run). `0 <= t <= 1`. |
| `N` | Number of invocations of the same command identity in the session, `N >= 1`, including the cold invocation. |
| `A` | One-time declaration authoring cost of a declared-input baseline (matched oracle: `A = 0`). |

### 2.1 Expected cost of one invocation and of a session

The first invocation pays the cold path. Each later invocation either hits, paying `H + M`, or misses, paying `D` plus `t O` for an optional refresh trace. Therefore:

```text
Total_TJ(N) = D + O + (N - 1) [ p (H + M) + (1 - p) (D + t O) ]
```

Saving against `N D`:

```text
Saving_TJ(N) = N D - Total_TJ(N)
            = (N - 1) [ p (D - H - M) - (1 - p) t O ] - O
```

Define the **per-invocation gain** (conditional on the first cold run already paid):

```text
G = p (D - H - M) - (1 - p) t O
```

Then:

```text
Saving_TJ(N) > 0  <=>  (N - 1) G > O
```

**Break-even condition (session).** Reuse recovers its cost over a session (`Saving_TJ(N) >= 0`) iff `G > 0` and

```text
N >= 1 + O / G          (minimal break-even N* = 1 + ceil(O / G))
```

when `G > 0`; never when `G <= 0`. Strictly positive net saving (`Saving_TJ(N) > 0`) needs `N > 1 + O / G`: minimal `N = 2 + floor(O / G)`, which is one more than `N*` when `O / G` is an exact integer. In hit-opportunity terms (`n = N - 1`), break-even is `n* = ceil(O / G)`. Under the ideal case `p = 1`, `t = 0`, `M = 0`, this reduces to `n* = ceil((C - D) / (D - H))`, the repository's break-even convention; if `D <= H`, then `G <= 0` and reuse never breaks even.

**Per-hit condition.** For a single reuse to save work, `D > H + M`. If `D <= H + M`, no number of hits repays anything: every hit is a loss.

### 2.2 Invalidation

Let a record exist and let each lookup fail with probability `q`; take `p = 1 - q`. Then:

```text
G = (1 - q)(D - H - M) - q t O
```

`G > 0` iff

```text
q < (D - H - M) / (D - H - M + t O)          (requires D > H + M)
```

High invalidation is tolerable only when a miss is cheap (`t O` small) and native work is much larger than the hit. If a failed validation requires a full retrace (`t = 1`), `q` also multiplies the trace premium, so frequent mutation can erase reuse entirely. The model also shows why a cache with `q` near 1 can be worse than no cache: it pays `O` and `H` and still runs `D`.

### 2.3 Baseline cost and comparison

Let a baseline have the same `D`, `p`, `t`, `N` (matched information and policy) and its own `O_B`, `H_B`, `M_B`. Then:

```text
Total_B(N) = A + D + O_B + (N - 1) [ p (H_B + M_B) + (1 - p)(D + t O_B) ]
```

The difference is:

```text
Total_TJ(N) - Total_B(N) = (O - O_B) - A
                         + (N - 1) [ p (H + M - H_B - M_B) + (1 - p) t (O - O_B) ]
```

Define the accumulated TraceJIT premium over the baseline:

```text
Delta(N) = (O - O_B) + (N - 1) [ p (H + M - H_B - M_B) + (1 - p) t (O - O_B) ]
```

Then TraceJIT has lower total cost iff `A > Delta(N)`.

**Consequence 1 (matched oracle, `A = 0`).** If `O >= O_B`, `H + M >= H_B + M_B` (TraceJIT does at least the baseline's work plus trace-derived guard allocation, record decode, and metadata), then `Delta(N) >= 0` for every `N`, so `Total_TJ(N) >= Total_B(N)` with no exception. Matching information therefore gives TraceJIT **no** strict computational advantage; it is dominated or tied. This is the central screening result.

**Consequence 2 (human declaration, `A > 0`).** Even with `A > 0`, TraceJIT wins only when `Delta(N) < A`. Because `Delta(N)` is nondecreasing in `N` whenever the per-invocation bracket is nonnegative, the acquisition window is **bounded**:

```text
N < 1 + (A - (O - O_B)) / [ p (H + M - H_B - M_B) + (1 - p) t (O - O_B) ]
```

(provided `A > O - O_B` and the bracket is positive). The declaration cost is one-time; TraceJIT's extra per-hit and per-miss work accumulates. So an acquisition-cost advantage exists only for a finite number of repeats, not for large `N`.

### 2.4 Storage and metadata

**ARGUMENT.** Storage affects time only through capacity, eviction, and metadata maintenance. A cache with storage cost `S` per record under budget `B` can hold at most `floor(B / S)` records; eviction adds to `M` and can raise `q` (future lookups miss). TraceJIT stores observable outputs plus trace-derived metadata (guards, dependency records, identities); a declared-input baseline stores outputs plus its declared key. Per record, `S_TJ >= S_B` because TraceJIT's record contains at least the baseline's key plus guard/discovery metadata. Larger `S` reduces the number of distinct command identities retained, which raises miss probability, so storage pressure can only move the comparison toward the baseline unless the baseline's declaration metadata is larger (for example, huge explicit graphs). No cost model that ignores eviction can show a TraceJIT storage advantage.

### 2.5 What the equations separate

- **Correctness:** refusal of clocks, entropy, unmodelled syscalls, shared descriptors, and concurrent mutation is a correctness property. It can eliminate incorrect hits; it cannot by itself make `H` smaller.
- **Performance:** the model compares expected costs under stated correctness policies. A correctness advantage (for example, refusing a stale clock result that Firebuild's default replays) is not a computational speed advantage. The two must be reported separately.
- **Discovery/configuration:** `O` is paid by TraceJIT to learn dependencies; `A` is paid by a human to write them. Their difference is an acquisition-cost question, not a hit-cost advantage.

## 3. Baseline matrix under matched information

**ARGUMENT.** Each row gives the mechanism's behavior under the matching rule of §1, not its weakest default configuration. Where a system has a setting that changes its contract (Firebuild's strict config, ccache's direct mode), the row names the strongest relevant setting. Repository facts are cited; "dominates when" is a model conclusion from §2, not a measurement.

| baseline | information available before execution | information acquisition cost | validation cost at hit | storage requirements | reuse granularity | correctness assumptions | invalidation behavior | workload conditions where it dominates TraceJIT |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **Firebuild** (closest transparent baseline) | Process and children are intercepted; on a warm record it already has the recorded command fingerprint, executable/library hashes, and every recorded input path with content hash (`docs/COMPETITIVE_EVIDENCE_AUDIT.md` §2). Under matching it is also given the full dependency set up front. | Trace once to build the record; matched equivalent of TraceJIT's `O`. | Walks every recorded input and checks type, size, mode and content hash (`pio_matches_fs`, `HashCache::file_info_matches`); output preconditions checked. Content-hash validation is comparable to TraceJIT's. | Output blobs plus fingerprint/subkeys and recorded `FileInfo`. | Whole process (and children) output reuse; shortcut-based. | Process behavior is deterministic enough for its configured contract; default config can replay clock reads, strict config refuses caching them; cached blobs are replayed without re-hashing (`docs/COMPETITIVE_EVIDENCE_AUDIT.md` §3). Under matching policy both refuse clocks/entropy and verify outputs. | Validates recorded input content hashes at reuse; mismatches cause execution. Default clock quirk is configuration-dependent. | Any workload Firebuild supports where its hit path is at least as cheap as TraceJIT's: no separate guard replay, simpler record decode, or fewer metadata reads. Also `gzip -9 -n -k` where Firebuild 0.8.6.2 was measured faster than TraceJIT (`docs/FIREBUILD_CROSS_VERSION_RESULTS.md` §3–§4; historical bounded result). |
| **ccache** | Compiler invocation: compiler identity/options, source, headers/includes, relevant environment. Uses direct mode with a manifest of include files and an inode/metadata cache (`research/tj-diff-001/ANALYSIS.md` §6; ccache manual). Under matching it receives all observed inputs. | One compiler preprocessing pass on direct-mode miss; manifest is updated incrementally. | Looks up direct hash; validates manifest paths/metadata/content according to configured hashing and inode cache; reads compiler outputs from CAS. | Object files plus manifest/result entries; bounded `max_size`/`max_files`. | Single compiler action (object file, diagnostics). | Compiler behavior is a deterministic function of compiler, flags, source and included headers/environment in the key. Not designed for arbitrary non-compiler commands. | Direct-mode manifest mismatch falls back to preprocessing/depend mode; content change updates key. | Compiler-like workloads: same language/compiler/options with many headers. Hit cost is lower because the key is predeclared and no syscall guard synthesis or replay dispatch is needed. |
| **sccache** | Compiler/preprocessor invocation: compiler, args, environment, source and preprocessed outputs; optional preprocessor cache. Under matching, same dependency set. | Preprocessor run (or cached preprocessing) on miss. | Key lookup plus preprocessor-cache validation; local/remote CAS read. | Cached object files and preprocessed source; configurable local disk size; optional remote store. | Single compiler action; can also cache preprocessor output. | Compiler and preprocessor deterministic enough for keyed inputs; local/remote store assumed available and untampered or verified. | Key mismatch or missing preprocessor entry causes recompile/preprocess. | Compiler workloads, especially distributed/remote builds where baseline avoids local restore cost and TraceJIT has no remote equivalent. |
| **Bazel-style action caching** | Declared action graph: command, arguments, environment, platform, declared input Merkle digests, declared output names. Under matching, the same complete input set is declared. | Action graph construction and input hashing; no tracing of unmodified processes. | Computes action key from declared inputs and fetches `ActionResult`; validates digests per policy. | `ActionResult` (streams, exit code, declared outputs) in CAS; local/remote storage. | Single declared action; supports fine-grained graph and early cutoff. | Inputs are completely declared; undeclared state (env var, file, clock, network) is outside the contract. A missing declaration yields a stale hit (as measured for the declared-input reference on undeclared `GZIP`; `DECLARED_ACTION_BASELINE.md` §5). | Key changes when declared inputs change; undeclared changes are invisible. | Any workload expressible as a declared action with a correct graph. It dominates on hit cost because the key is computed from already-known declared inputs without a trace replay. |
| **Conventional memoization** (e.g., `functools.cache`) | Only the function arguments included by the caller; process memory state. Under matching, all external dependencies must be passed as arguments. | Programmer refactoring to pass dependencies; negligible runtime key cost. | Hash/equality of argument tuple; no file hashing unless arguments contain digests. | In-memory map (or custom persistent store); eviction policy chosen by caller. | Function-call result; per-process, usually ephemeral. | Function is pure with respect to its arguments; no hidden file/env/time/network/side effects. | Key changes when arguments change; caller must include all state. | In-process repeated calls with small pure arguments. It dominates TraceJIT because lookup is one in-memory hash with no process start, tracing, guards, or file restoration. |
| **Container-layer caching** (e.g., Docker BuildKit) | Build instruction, build context, and layer digests of prior instructions; explicit cache mounts/secret declarations if used. Under matching, all instructions' inputs are declared. | Build-context scan and instruction keying; layer pulls/builds on miss. | Checks instruction key against cached layers; layer store lookup. | Compressed layer tarballs plus image metadata; daemon storage. | `RUN`/`COPY` instruction layer, not individual command result; coarse granularity. | Instruction plus declared context determines layer; undeclared network/time/host state is outside the contract unless declared. `RUN` is not automatically invalidated by every undeclared external input (`ANALYSIS.md` §6; Docker docs). | Cache invalidation when instruction or context changes; `--no-cache`/cache mounts are explicit workarounds. | Build-pipeline workloads where the unit is a Dockerfile instruction. It dominates on lifecycle/build integration and shares filesystem layers; TraceJIT cannot reuse an image layer. |
| **Warm page cache** (OS-level) | None beyond the kernel's cached file pages; the program still runs. | No acquisition; the previous reads populated the cache. | No semantic validation; OS checks page validity at read time. | Kernel page cache, bounded by memory; evictable. | File page/block, not command result. | Reads see current file contents through the kernel; no assumption about output determinism. Correct by construction because the program actually runs. | Kernel invalidates/updates pages on write; memory pressure evicts. | All workloads: it is the I/O floor and applies to native execution itself. It dominates TraceJIT whenever native execution is already I/O-warm and cheap enough that `D <= H + M`, because the program runs with no trace, guard, or restore overhead. |
| **Simple reference reuse implementation** (`benchmarks/declared_input`) | Complete declared action key: domain tag, cwd, argv, resolved executable digest, declared env, declared input content digests, declared outputs (`DECLARED_ACTION_BASELINE.md` §1). Under matching it receives the same dependency set TraceJIT observes. | Caller declares inputs or an oracle supplies them; key computation hashes declared content. No tracing or guard synthesis. | BLAKE3 over declared content, then CAS lookup; re-hashes cached object on read and treats mismatch as miss (`Store::get_object`). | CAS objects for streams and outputs plus small key/index; roughly output bytes and metadata, less than TraceJIT's guard/record metadata (`DECLARED_ACTION_BASELINE.md` §4). | Whole command/action. | Correctness follows from caller's declaration being complete; no discovery. Undeclared `GZIP` produced a measured stale hit (`DECLARED_ACTION_BASELINE.md` §5). | Key changes when declared input digests change; undeclared changes invisible. | Every workload where the caller can supply a correct declaration: it dominates TraceJIT on hit latency because it has no guard dispatch, no trace classification, and smaller records. The repository's own bounded record found the declared session faster than TraceJIT CLI at every size (1.8–5.7×) (`DECLARED_ACTION_BASELINE.md` §7). |

**ARGUMENT (summary of the matrix).** Under matched information, the baselines split into two groups. Scope-limited mechanisms (ccache, sccache, Bazel, memoization, container layers) cannot express arbitrary unmodified ad-hoc commands; on workloads they do express, their keys are predeclared and their hit paths skip discovery/guard overhead. General transparent mechanisms (Firebuild) and the simple reference implementation do express whole-command reuse; with the same information they do at least as well as TraceJIT on hit cost. Warm page cache is not a semantic cache at all: it sets the I/O baseline and dominates whenever reuse's `H + M` exceeds native `D`. The only cost term that can favor TraceJIT is the one-time acquisition cost `A` of a human declaration, not the hit path.

## 4. Is there a narrow workload family where TraceJIT has an advantage unavailable to equal-information baselines?

**ARGUMENT.** Try to construct the strongest candidate family: ad-hoc, unmodified commands whose dependency set is large, changes with the task, and includes hidden environment or file inputs; the command is compute-heavy and repeats many times. A human writing a declaration for this family faces a one-time cost `A(d)` that grows with the number `d` of dependencies and a nonzero omission probability `epsilon`. A stale hit can cost `L` per occurrence. TraceJIT discovers the dependencies with one trace (`O`), so it avoids `A(d)` and can refuse when observations are unmodelled.

Write the expected declared-baseline cost including omission, with the authoring cost `A(d)` already inside `Total_B(N)`:

```text
Total_declared(N) = epsilon * L + Total_B(N)
```

TraceJIT is cheaper iff `Total_TJ(N) < Total_declared(N)`, that is

```text
Delta(N) < A(d) + epsilon * L
```

which is the same acquisition window as §2.3, widened by the expected cost of stale hits. The `O(d) - O_B(d)` term is already inside `Delta(N)` and must not be added again. On the assumptions:

1. **Under matched information (`A = 0`, oracle dependency list).** The right side is at most `epsilon * L`; with correct information `epsilon = 0`, so the condition becomes `Delta(N) < 0`. Since `Delta(N) >= 0`, TraceJIT loses or ties for every `N`. **No advantage exists under matched information.**
2. **Under a correct human declaration (`epsilon = 0`, `A > 0`).** TraceJIT can be cheaper only inside a bounded repeat window. Because `Delta(N)` grows with `N`, the advantage vanishes as `N` grows; the declaration amortizes. It is an acquisition-cost effect, not a hit-cost or scalability advantage.
3. **Under a possibly incomplete declaration (`epsilon > 0`).** TraceJIT may avoid stale hits. That is a **correctness** advantage in the stated model. A baseline with the same refusal/validation contract and the same information does not have it. It does not lower TraceJIT's hit cost or raise its throughput.

**ARGUMENT (why no family survives as a computational advantage).** To be unavailable to equal-information baselines, a workload would need either (a) a lower `O` or `H` than a baseline that receives the same information, or (b) a capability the baseline cannot express even with complete information. The model rejects (a): every term in TraceJIT's hit path (process start, lookup, record decode, guard dispatch, validation, output verification, delivery) is also required by a matched baseline, and TraceJIT additionally stores and replays guards. Capability (b) is coverage of unmodified commands and refusal of unmodelled state, which Firebuild and a simple traced reference implementation also have; the remaining distinction is the specific fail-closed contract, a correctness property. A semantic-certificate workload (Phase 14–15) is outside the engine and outside whole-command reuse; it is not a TraceJIT mechanism advantage. **Therefore no defensible narrow workload family gives TraceJIT a computational advantage over equal-information baselines.** The only surviving families are bounded acquisition-cost/coverage cases (ad-hoc commands with expensive hand-written declarations) and correctness cases (incomplete declarations, nondeterministic commands refused rather than mis-reused). Both must be reported as such, not as speed.

## 5. Synthetic mathematical checks

**SYNTHETIC CHECK.** `research/tj-diff-001/check_cost_model.py` uses exact `Fraction` arithmetic on chosen grids and writes `research/tj-diff-001/evidence/cost_model_checks.json`. It does not read any host workload, run TraceJIT, or time anything. Results from the committed run:

| check | cells | violations | what it verifies |
| --- | ---: | ---: | --- |
| Break-even formula | 2,400 (822 with `G > 0`) | 0 | `Saving(N) >= 0` at `N* = 1 + ceil(O/G)` and `< 0` at `N* - 1`; strict positive saving needs one more when `O/G` is an exact integer; `G <= 0` never recovers cost. |
| Per-hit condition | 120 (`D <= H + M`) | 0 | If `D <= H + M`, saving is never positive for any tested `N`. |
| Invalidation threshold | 84 | 0 | With `p = 1 - q`, `G > 0` exactly when `q < (D - H - M) / (D - H - M + t O)`. |
| Matched-information dominance | 108 (`O_T >= O_B`, `H_T + M_T >= H_B + M_B`) | 0 | With `A = 0`, `Total_TJ >= Total_B` for all tested `N`; 90 cells are strict TraceJIT losses. |
| Acquisition window | 220 | 0 | `Total_TJ < Total_B` exactly when `A > Delta(N)`; 143 of 220 cells have a winning `N` (3,808 cell-`N` winning pairs); with `A = 0`, no cell has TraceJIT lower; winning windows are bounded. |
| Storage capacity | 1,653 | 0 | `S_TJ >= S_B` never increases `floor(B/S)`. |

**Synthetic illustration (not a measurement).** With `D = 100`, `O_B = 0`, `O_T = 10`, `H_B = 5`, `H_T = 8`, `M_B = 0`, `M_T = 1`, `p = 1`, `t = 0`, `A = 50`: `Delta(N) = 10 + 4(N - 1)`. TraceJIT total cost is lower for `N <= 10` (for example 191 vs 195 at `N = 10`); at `N = 11` the two are equal (200 vs 200); from `N = 12` the declared baseline is lower (for example 281 vs 245 at `N = 20`). These are chosen integers that illustrate the finite window, not measurements of any system.

**Limit of the checks.** A zero-violation finite grid checks arithmetic consistency on those points only. It is not a proof over reals and says nothing about whether the parameter orderings hold on a real host; those orderings are premises of §2.3 and §4.

## 6. Screening verdict

1. **No computational advantage survives under matched information and resources.** The model gives an explicit dominance condition: with the same information and correctness policy, TraceJIT's cold, hit, metadata, and maintenance costs are at least those of a simpler baseline (`O_T >= O_B`, `H_T + M_T >= H_B + M_B`), so `Total_TJ(N) >= Total_B(N)` for every `N`. Warm page cache also sets a native-execution floor that TraceJIT must beat, and it removes TraceJIT's advantage on I/O-bound work.
2. **What remains is not a speed claim.** TraceJIT has a possible **configuration/acquisition-cost** advantage for ad-hoc unmodified commands with hidden dependencies and an expensive or error-prone manual declaration. That advantage is bounded in `N` against a correct declaration and disappears under a matched oracle. TraceJIT also has a **correctness boundary** (fail-closed refusal of clocks, entropy, unmodelled syscalls, and shared state) that can matter when a declaration is incomplete or when default Firebuild-style replay would serve stale clock output. Correctness and performance are separate and must not be merged.
3. **Existing negative evidence is consistent.** The repository's own bounded records already found the declared session faster than TraceJIT CLI on identical workloads (`DECLARED_ACTION_BASELINE.md` §7), discovery beating a conservative declaration only at large file counts (`PROJECT_STATE.md` Phase 13), and Firebuild faster on `gzip -k` while TraceJIT covers `bzip2 -k` (`FIREBUILD_CROSS_VERSION_RESULTS.md` §4). None of those is re-measured here; they support the screening direction without being treated as confirmation.

**Plain answer:** under explicitly matched information and resource assumptions, TraceJIT does not have a defensible computational advantage over Firebuild, ccache/sccache, Bazel-style action caching, conventional memoization, container-layer caching, warm page cache, or a simple reference reuse implementation. The direction survives screening only as a fail-closed correctness contract and a bounded declaration-acquisition trade-off for ad-hoc workloads, not as a performance or generality advantage.

## 7. Limits and what would change the conclusion

- **Parameter orderings are premises.** `H_T + M_T >= H_B + M_B` and `O_T >= O_B` follow from additivity of work under a matched contract; a breakdown of additivity (for example, a baseline implementation with a much slower hash, or TraceJIT avoiding a baseline's metadata tax) could flip cells. No such case is shown, and a measurement would be needed to establish one; this work order authorizes none.
- **Single-command model.** Multiple command identities add storage/eviction and selection (TJ-CACHE-001 shows budgeted selection is hard); they do not create a per-hit advantage for the more expensive engine.
- **Acquisition cost `A(d)` and omission probability `epsilon` are not estimated here.** Their existence is qualitative; no claim is made about how large the TraceJIT window is on real workloads.
- **Correctness model is conservative.** Refusing unmodelled state avoids stale hits but also rejects valid reuse; that trade can make TraceJIT lose on coverage while winning on soundness. Coverage is not speed.
- **No new measurements, no frozen records reopened.** All baseline facts are cited from existing repository records or public documentation, and all model checks are synthetic arithmetic.

## 8. Prior-art references and links

Repository records (primary for this document):

- `research/tj-diff-001/ANALYSIS.md` — baseline taxonomy, information lower bounds, equivalent-information requirement, open questions.
- `research/tj-econ-001/REPORT.md`, `CORRECTION.md` — measured cost decomposition and withdrawn startup fields (historical, host-specific; not re-used as confirmation).
- `docs/COMPETITIVE_EVIDENCE_AUDIT.md`, `docs/FIREBUILD_CROSS_VERSION_RESULTS.md` — Firebuild validation path, contract differences, cross-version limits.
- `DECLARED_ACTION_BASELINE.md`, `benchmarks/declared_input/` — simple reference reuse implementation, stale-hit counterexample, configuration burden.
- `research/tj-cache-001/MODEL.md`, `PRIOR_ART.md` — budgeted materialisation model and prior-art screen (eviction, caching hardness, pebbling, offline caching).
- `research/LITERATURE.md`, `research/CLAIMS.md` — adjacent prior art and claim levels.

External sources (as cited in the records above; accessed 2026-12-15/17):

1. Firebuild project — https://github.com/firebuild/firebuild ; Firebuild 0.8.2/0.8.6.2 behavior recorded in `docs/FIREBUILD_CROSS_VERSION_RESULTS.md`.
2. ccache manual — https://ccache.dev/manual/latest.html .
3. sccache caching docs — https://github.com/mozilla/sccache/blob/main/docs/Caching.md .
4. Bazel remote caching — https://bazel.build/remote/caching .
5. Python `functools.cache` — https://docs.python.org/3/library/functools.html#functools.cache .
6. Docker build cache invalidation — https://docs.docker.com/build/cache/invalidation/ .
7. Linux page cache — https://docs.kernel.org/mm/page_cache.html .
8. Linux `fs-verity` — https://docs.kernel.org/filesystems/fsverity.html .
9. H. G. Rice, “Classes of Recursively Enumerable Sets and Their Decision Problems,” *Trans. AMS* 74(2):358–366, 1953 — https://doi.org/10.1090/S0002-9947-1953-0053041-6 .
10. A. Mokhov, N. Mitchell, S. Peyton Jones, “Build systems à la carte,” *PACMPL* 2(ICFP), art. 79, 2018 — https://doi.org/10.1145/3236774 .
11. R. L. Mattson et al., “Evaluation techniques for storage hierarchies,” *IBM Systems Journal* 9(2):78–117, 1970 — https://doi.org/10.1147/sj.92.0078 .
12. M. Chrobak et al., “Caching Is Hard—Even in the Fault Model,” *Algorithmica* 63(4):781–794, 2012 — https://doi.org/10.1007/s00453-011-9502-9 .
