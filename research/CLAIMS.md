# Claims ledger

Each claim carries its evidence level: **proved** (paper proof), **measured** (experiment in this
repository), **reported** (from an earlier phase, not re-run here), **blocked**.

| # | Claim | Level | Evidence | Falsifier that would have mattered |
| --- | --- | --- | --- | --- |
| 1 | A distance vector with tight predecessors certifies exact shortest paths on positive weights. | proved | Lemma 1 | a verified certificate whose distances differ from Dijkstra |
| 2 | Change-local verification is equivalent to full verification and O(\|Δ\|). | proved + measured | Lemma 2; 4,346 trials, 0 false invalidations | one false invalidation in the exhaustive pass |
| 3 | Keeping all tight predecessors recovers reuse a single tree loses. | measured | 38/874 (4.3 %) | zero recovered cases |
| 4 | Certificate reuse is slower than incremental shortest-path repair. | measured | 0.179 ms vs 0.017 ms per query, both 0 incorrect | certificate winning at any tested size |
| 5 | A feasible flow with an equal-capacity cut certifies optimality. | proved + measured | Lemma 5; 3,876 trials, 0 incorrect | one incorrect accept |
| 6 | Change-local flow verification is sound but incomplete (7.3 % false invalidations); an O(E) cut refresh is complete. | measured | 189/2,584 vs 0/2,584 | a refresh false invalidation |
| 7 | Flow certificate reuse beats recompute and warm start at n ≤ 162. | measured (preliminary) | 0.043 vs 0.383 / 0.278 ms, 0 incorrect | — (holds in this configuration only) |
| 8 | A boundary+floor certificate certifies top-k exactly and change-locally. | proved + measured | Lemma 8; 3,998 trials, 0 incorrect | one incorrect accept |
| 9 | Top-k certificate reuse vs a maintained index is scale-dependent. | measured (preliminary) | 0.010 vs 0.034 ms at n=20k; 0.0012 vs 0.0022 ms in microbenchmark | either side winning at both scales |
| 10 | Certificate selection has no set-cover/submodular structure for these families. | proved | Lemma 4 | an instance where survival depends on which predecessor, not how many |
| 11 | Valid certificates form a join-semilattice without meets. | proved | Lemma 3 and counterexample | a meet construction |
| 12 | Authentic top-k revisions accept 3 of 4 real revision pairs, refusing the one that changed the result. | measured | `authentic.json` | an incorrect accept |
| 13 | Authentic commit-DAG shortest paths are append-only, so reuse is trivially valid. | measured | `authentic.json`, 4/4 accepted, 0 distance changes | — |
| 14 | Machine-checked formalisation is unavailable here. | blocked | no Lean/TLA+/Alloy/Z3 | — |
| 15 | Zero-weight graphs are outside the supported contract. | measured | Pass D refuses; Lemma 1's walk needs strict decrease | a zero-weight case accepted incorrectly |

## What is *not* claimed

* That semantic reuse is generally faster than recomputation. It is not, in two of three families.
* That the certificates are novel.
* That the flow result generalises beyond synthetic bipartite networks and Python Dinic.
* That any measurement transfers to the Rust engine.
* That zero observed incorrect accepts implies zero probability of one.

## Phase 15 claims

| # | Claim | Level | Evidence | Falsifier that would have mattered |
| --- | --- | --- | --- | --- |
| 16 | If all capacities weakly decrease and the retained flow stays feasible, it stays maximum. | proved + measured | Lemma 9; 7,145 accepted decrease checks, 0 incorrect | one accepted decrease with a changed optimum |
| 17 | Fixed-cut change-local verification is `O(\|Δ\|)`, sound and complete for that witness. | proved + measured | Lemma 11; 17,768 trials, 0 incorrect accepts | one accepted case whose optimum moved |
| 18 | Minimum cuts form a lattice, and the arcs crossing every one are `Reach(s)→Anc(t)`. | proved | Lemmas 13–14; closure and essential-arc assertions over 300 random graphs | a non-closed union or a non-essential arc crossing all cuts |
| 19 | Whether any minimum cut survives a change set is decidable exactly in `O(E+\|Δ\|)`. | proved + measured | Lemma 15; 0 mismatches against exhaustive cut enumeration | one relocation that disagreed with enumeration |
| 20 | No fixed portfolio of cuts beats one adaptively relocated cut in survival. | proved + measured | Lemma 16; `k=3,5` coverage identical to `k=1` on held-out scenarios | a portfolio covering a scenario no single cut covers |
| 21 | A certificate check composed with a warm start beats the warm start by ~`1/(1−p)` where `p` is survival. | proved + measured | Lemma 17; 0.00106 vs 0.00412 ms/query, p=0.819 | a session where the composition is slower |
| 22 | The Phase 14 break-even probabilities were the complements of the correct thresholds. | measured | `economics_audit.json`; reported = `1 − H/N` exactly for all three families | any family where the identity fails |
| 23 | Certificate-only reuse loses to a warm start on mixed changes. | measured | 0.0087 vs 0.0041 ms/query, 0 incorrect | any size where it won |
| 24 | A portfolio adds no survival and its `O(E)` relocation variant costs more than the warm start it avoids. | measured | 0.0309 vs 0.0041 ms/query | a workload where relocation was cheaper |

### What Phase 15 does *not* claim

* That the composition wins on authentic data. No authentic dynamic max-flow sequence was available.
* That the baselines are competitive with external solvers. Dinic and push-relabel are mine.
* That acceptance is `O(|Δ|)` worst-case update time. It is an `O(|Δ|)` fast path in front of an
  `O(E)` fallback; construction, refresh and repair are all `O(E)` or worse.
* That Lemma 15 is algorithmically novel relative to a residual BFS refresh; it is a sharper
  *decision* about witnesses, at the same cost order.
