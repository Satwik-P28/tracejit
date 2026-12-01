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
