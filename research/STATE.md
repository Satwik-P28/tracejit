# TraceJIT research state — Phase 16

Updated by the Phase 16 campaign. `research/` is the persistent scientific memory; the Phase 16 report is
`research/evolution/PHASE16_REPORT.md` and the corrected mathematics is
`research/evolution/FORMAL_RESULTS_PHASE16.md`. Phase 15 documents are retained as history and are
superseded where they disagree; nothing was rewritten in place.

## Current identity

| Item | Value |
| --- | --- |
| Integration branch | `phase15/integration`, based on `origin/main` `abc3198` + all qualified work |
| Engine gates | fmt, clippy `-D warnings`, workspace tests, `linux_integration`, release build — see `PHASE15_REPORT.md` §F and `PROJECT_STATE.md` |
| Research crate | `crates/tracejit-reuse` (not a dependency of the engine) |
| Prototype language | Rust 1.100.1 (research crate), Python 3.12.3 (audit and tables) |
| Host | Linux, ext4, 2 cores, 3 GiB RAM |
| Absent tooling | Lean 4, TLA+, Alloy, Z3, external max-flow solvers, dynamic graph-cut datasets, network |

## Evidence ledger

### 1. Independently reproducible in this repository

| Finding | Artifact |
| --- | --- |
| Monotone capacity decreases preserve optimality with an `O(\|Δ\|)` check (Lemma 9) | `crates/tracejit-reuse`, `pass1`/`pass2`, `holdout` decrease arm |
| Fixed-cut delta verification is sound and complete for its witness (Lemma 11) | 17,768 trials, 0 incorrect accepts |
| Exact witness relocation decides cut survivability in `O(E+\|Δ\|)` (Lemma 15) | relocation vs exhaustive cut enumeration, 0 mismatches |
| Minimum cuts are closed under union/intersection; essential arcs are `Reach(s)→Anc(t)` | `tests/properties.rs`, `lattice.rs` |
| Portfolios never exceed one relocated cut (Lemma 16) | `distribution.json`, `k=1/3/5` |
| verify-then-warm-start beats the warm start by 3.9× and recomputation by 51× | `holdout.json` |
| The Phase 14 break-even was inverted (`1 − H/N` reported instead of `H/N`) | `evidence15/economics_audit.json` |

### 2. Previously reported, reproduced here

| Claim | Status |
| --- | --- |
| Signal-terminated children, directory padding, and cache independence are repaired | reproduced by the Phase 13/12 gates merged into this line |
| A 94 %-class hit rate can still lose economically | reproduced, and the reason isolated: the fallback cost dominates, not the verification |

### 3. Superseded measurements

* Phase 14's `breakeven_p` values for all three families. They are `1 − H/N`; the correct thresholds are
  `H/N` (0.043 / 0.0019 / 0.00015). See `PHASE14_REPORT.md` §W.
* An early Phase 15 scaling/holdout run used a layered generator that could leave the sink with one
  incoming arc; its zero-value rows were discarded, not averaged in (F13).
* A Phase 15 `verify_decrease` that accepted capacity increases (F10) and one that scanned every arc
  (F11). Both repaired before the reported numbers.

### 4. Contradicted hypotheses

| Hypothesis | Verdict |
| --- | --- |
| More cut diversity recovers reuse a single cut loses | contradicted: `k=3,5` never beat `k=1`; dominance proved (Lemma 16) |
| The Phase 14 flow result was economically indefensible | contradicted: the threshold was miscomputed; the real reason flow is interesting is composition with a warm start |
| Certificate reuse beats a maintained dynamic algorithm on its own | contradicted: 0.0087 vs 0.0041 ms/query on mixed changes |
| Verification cost is the bottleneck | contradicted again: verification is 0.02 µs; survival and fallback cost decide |

### 5. Unverified claims

* All proofs are paper proofs; nothing is machine-checked.
* Baseline competitiveness: Dinic is mine; push-relabel is mine and slow. No external solver.
* Held-out numbers come from one synthetic family, one host, one build.

## Known defects in the research code

* Push-relabel lacks gap/global relabeling (26× slower than Dinic at n≈8.7k); reported separately.
* `lattice::all_cuts` is a bitmask enumeration capped at 18 components; larger lattices are sampled via
  relocation only.
* `bounds` uses a single stored cut plus the trivial cut; a portfolio of bounds was not measured.
* `pass_distribution` caps candidate cuts at 64, so portfolio coverage is a lower bound on what a full
  lattice could offer (dominance makes this immaterial for survival).

## Next experiment

Authentic dynamic graph cuts: measure survival `p` and warm-start miss cost on a real sequence with
ground truth (Waterloo dynamic max-flow sets). Falsifier: `p < H/W ≈ 0.005`, or warm-start miss cost
above recomputation.

## Phase 16 (current)

| Item | Value |
| --- | --- |
| Branch | `research/phase16-continuous-discovery`, branched from `30cb163` |
| Corrections | A–F, all with executable checks; see `FORMAL_RESULTS_PHASE16.md` §1 |
| Machine-checked | exchange lemma, closure soundness, repair witness exists iff `n > k+1` (bounded SMT, Z3 5.4.1) |
| New problem | adaptive certificate-guided dependency validation under partial observability (`tj_evolve/observation.py`) |
| Headline withdrawn | cone intersection is `1.128×`/`1.445×` vs full recompute but `0.523×`/`0.670×` vs lazy reverse |
| Learning | 100/1 000/10 000 evaluations per arm, 9 allocators, no arm beats uniform → uniform stays default |
| Discovery | tiers 0–6 activated, 17 unique behaviours, 12 negative-memory entries, state reused across processes |
| Scheduler | atomic leases, monotonic fencing, persisted breaker, enforced deadlines, cumulative budgets, skip log |
| Workflows | 6 research workflows + production-safety, YAML-validated; schedules need the default branch |
| Real traces | 16 live executions, all refused (fail-closed), 0 guards compiled; per-guard timing is the blocker |
| Evidence | `research/evidence16/campaign_{A..G}.json`, `state/phase16.json`, append-only `corrections/` |
| Promotions | none. `improvements_reproduced = 0`; no independent runner has reproduced a claim |
| Absent tooling | Lean 4, Coq, TLA+, GitHub Actions API credential |
