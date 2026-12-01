# TraceJIT research state — Phase 14

Updated by the Phase 14 campaign. This directory is the persistent scientific memory; the campaign
report is `PHASE14_REPORT.md` at the repository root.

## Current identity

| Item | Value |
| --- | --- |
| Engine commit | `15ff7c3` (branch `phase13/integration`) |
| Corrective branch | `5fedfbd` (`phase13/corrective-signals`) |
| Engine gates | fmt, clippy `-D warnings`, workspace tests, `linux_integration` 90/90, release build — all green at `15ff7c3` |
| Prototype language | Python 3.12.3, standard library only |
| Host | Linux 7.0.0-38-generic, ext4, 2 cores, 3 GiB RAM |
| Absent tooling | Lean 4, TLA+, Alloy, Z3, numpy, scipy, networkx |

## Evidence ledger

### 1. Independently reproducible in this repository

| Finding | Artifact |
| --- | --- |
| Signal-terminated children were reported as shell status 0 on the default path | `PHASE13_REPORT.md` §B, `phase13_signal_semantics.rs` |
| Directory reuse collapsed above ~850 entries because the guard compared uninitialised dirent padding | `PHASE13_REPORT.md` §C–F, `benchmarks/results/generations13/` |
| Repaired directory reuse holds from 100 to 10,000 entries | same |
| 23-case directory adversarial matrix: 0 incorrect hits | same |
| Static certificate reuse is sound for shortest paths, max flow and top-k over 14,640 trials | `research/evidence/` |
| Change-local verification is O(|Δ|) for all three families and 12–4,000× cheaper than recomputation | `research/evidence/scaling.json` |
| Certificate reuse is dominated by incremental repair for shortest paths (10.7×) and by a maintained index for top-k at small n | `research/evidence/holdout.json` |
| Certificate reuse beats recomputation and warm start for max flow (8.9× / 6.5×) | `research/evidence/holdout.json` |

### 2. Previously reported, reproduced here

| Claim | Status |
| --- | --- |
| Declared-input caching can outperform TraceJIT | reproduced in Phase 12 (`d6a92cd`), not re-run in Phase 14 |
| Native workload eligibility is narrow | reproduced in Phase 13 census; unchanged |
| Multi-predecessor shortest-path certificates recover opportunities a single tree loses | reproduced: 38 of 874 valid cases (4.3 %) |
| The validate-to-restore race exists | measured in Phase 13 (13/20 stale hits) |

### 3. Local artifacts only

* The 14,640-trial certificate campaign, its scaling and holdout sessions, and the authentic
  revision passes exist only in `research/evidence/`. They are not in any release.
* The prototype is Python; none of its measurements transfer to the Rust engine without re-running.

### 4. Superseded measurements

* An early Phase 14 dynamic shortest-path baseline (28/160 wrong results) and warm-start flow
  baseline (29/160 wrong) were superseded by corrected implementations. Both failures are recorded in
  `FAILURES.md`; the numbers above are from the corrected versions.
* The first top-k change-local rule (`new key ≤ old boundary`) was unsound-ish in the opposite
  direction: it *rejected* a valid reuse. Superseded by the `floor_lb` rule. Counterexample in
  `FAILURES.md`.

### 5. Contradicted hypotheses

| Hypothesis | Verdict |
| --- | --- |
| Multi-predecessor certificates need cost/benefit selection (Max Coverage, NP-hard) | contradicted: under every mutation model tested the objective is separable in `|P(v)|`, so the selection problem is a greedy budget allocation, not a coverage problem (Lemma 4) |
| Semantic reuse will beat incremental algorithms on shortest paths | contradicted: incremental repair is 10.7× faster with equal correctness |
| Semantic reuse will beat a maintained top-k index | mixed: at n=20,000 with 1–2 changed ids the certificate is 3.2× faster; in the microbenchmark the index is 1.8× faster; neither is decisive |
| Certificate verification is the bottleneck | contradicted: verification is 0.0008–0.04 ms; the cost is the miss rate |

### 6. Unverified claims

* Formal proofs are paper proofs (Section D/E of the report); no proof assistant was available, so
  nothing is machine-checked.
* The flow positive result depends on a Python Dinic implementation whose recompute cost is dominated
  by graph setup at these sizes; a C or Rust solver would shift the ratio.
* Authentic evidence covers two families only. Max flow has no authentic revision dataset.

### 7. Proposed

See "Next experiment" below.

## Known defects in the research code (not the engine)

* `affected_region_recompute` is exact on 4,000/4,000 randomized checks but its dirty region is
  conservative; a cheaper exact DRL implementation was not attempted.
* `IncrementalTopK` uses lazy heaps and grows across updates; its 20,000-element session cost
  (0.034 ms) is about 16× its steady-state microbenchmark (0.002 ms), so the top-k comparison is
  sensitive to implementation quality.
* The certificate economics model charges construction once per 20-query session; longer histories
  would lower the amortised construction cost.

## Next experiment

Freeze the three families, then test the one configuration where certificates have a structural
advantage and no cheap dynamic competitor: **maximum flow with capacity increases on arcs away from
the cut, at sizes where Dinic's recompute cost is augmentation-dominated rather than setup-dominated**
(capacities ≥ 10^4, n ≥ 2,000). If the certificate still wins there, it justifies a Rust prototype;
if not, the direction is closed for flow as well.
