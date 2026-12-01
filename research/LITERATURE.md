# Prior art relevant to this campaign

Written from prior knowledge; no citation was re-read during this campaign (no network), and no
claim of novelty rests on this list. Where a mechanism is standard, it is labelled standard.

| Area | Closest prior work | What it already gives | What this campaign adds | Honest assessment |
| --- | --- | --- | --- | --- |
| Incremental shortest paths | Ramalingam & Reps, *An incremental algorithm for a generalization of the shortest-path problem* (1996); Frigioni, Marchetti-Spaccamela & Nanni; Even & Shiloach (1981) | exact repair of distances under insertions/deletions/weight changes, with output-sensitive bounds | a *verification* alternative that never repairs | The repair algorithm is strictly better on the measured workload. The certificate's only advantage is that it needs no dynamic structure; that advantage did not pay for the miss rate. |
| Certifying algorithms | McConnell, Mehlhorn, Näher & Schweitzer, *Certifying algorithms* (2011) | the framework of witness + checker, and the discipline of returning a certificate with the result | applying it to cross-state reuse with change-local checks | The certificate idea is entirely standard. What is new here is the *economic* comparison against dynamic maintenance, and the negative result. |
| Dynamic graph algorithms | Eppstein, Galil, Italiano & Pallottino survey; Alberts et al. on dynamic DSSSP | fully/partially dynamic algorithms for many problems | nothing algorithmic | Any claim that "certificates beat dynamic algorithms" would be false in general; this campaign measures the opposite for shortest paths. |
| Self-adjusting computation | Acar; Acar, Blelloch & Harper; Hammer et al., *Adapton* | change propagation through a dependency graph, memoisation keyed by change | per-family mathematical certificates instead of generic dependency tracking | Adapton-style systems already handle the SP case by re-executing affected nodes; the certificate trades that machinery for a proof obligation. |
| Incremental dataflow | McSherry, Murray, Isaacs & Isard, *Differential dataflow* | incremental view maintenance over arbitrary collections | a domain-specific certificate check | Differential dataflow subsumes the top-k maintenance baseline in expressiveness; the certificate is only interesting when the maintenance structure is expensive or unavailable. |
| Build systems | Mokhov, Mitchell & Peyton Jones, *Build Systems à la Carte*; BuildXL; Riker; Rattle; Firebuild; Bazel; Nix | scheduler/rebuilder abstractions, early cutoff, content hashing, traced dependencies | nothing for build scheduling | The Phase 12/13 results already showed declared-input caching beating traced reuse; this campaign does not change that. |
| Max flow | Ford–Fulkerson; Edmonds–Karp (1972); Dinic (1970); Goldberg–Tarjan (1988, dynamic trees); push–relabel | exact algorithms and duality | certificate reuse for capacity edits | Weak duality is textbook; the contribution would be the measured survival/economics, which is preliminary and synthetic-only. |
| Dynamic max flow | Goldberg & Tarjan; Kumar & Gupta; incremental flow literature | dynamic flow maintenance | a cheap sound check plus a refresh fallback | A serious dynamic-flow baseline was not implemented; the comparison here is against recompute and a feasible warm start, which is weaker. |
| Selection / top-k | heap-based selection; Fagin's threshold algorithm; incremental top-k maintenance | exact and approximate top-k with pruning | a boundary+floor certificate with O(1) change-local checks | The maintained index is a strong competitor; the certificate's win is not robust. |
| Submodular maximisation | Nemhauser, Wolsey & Fisher (1978) | greedy 1−1/e for monotone submodular coverage | a proof that the certificate-selection problem here is *not* of that form | Negative result: no submodular structure to exploit. |
| Lattices / orders | standard order theory | join/meet semilattices | explicit counterexample that the certificate order has no meet | Prevents an overclaimed lattice story. |
| Provenance | Green, Karvounarakis & Tannen, *Provenance semirings* (2007) | annotating results with derivation structure | nothing | The tight-predecessor set is a provenance annotation; the semiring view adds no algorithm here. |
| Incremental view maintenance | Gupta & Mumick survey | maintaining views under updates | nothing | Again, the maintenance literature is the stronger baseline. |
| Formal methods | Lean 4; TLA+ (Lamport); Alloy (Jackson); bounded model checking | machine-checked proofs and protocol models | nothing (blocked) | Not available in this environment; the report marks all formal claims as paper proofs. |

## Novelty statement

Nothing in the prototype is a new algorithm. The defensible contributions of this campaign are:

1. A precise, proved characterisation of when change-local verification equals full verification for
   three certificate families (Lemmas 2, 6, 8).
2. A measured economic comparison showing that certificate reuse **loses** to incremental repair for
   shortest paths and is **scale-dependent** for top-k, while winning for max flow at the sizes tested.
3. Two negative structural results: certificate selection has no coverage structure (Lemma 4), and the
   certificate order is a join-semilattice without meets (Lemma 3).

Those are characterisation results, not new algorithms, and should be presented as such.
