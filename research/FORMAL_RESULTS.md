# Formal results

Paper proofs, not machine-checked. Notation: `G = (V, E, w)` with `w(e) > 0`, source `s`,
`dist(v)` the true shortest-path distance, `d` a stored distance vector, `P(v)` the stored set of
tight predecessors. `T(v) = {u : (u,v) ∈ E, d(v) = d(u) + w(u,v), d(u) < d(v)}`.

## Lemma 1 (shortest-path certificate soundness)

If

1. `d(s) = 0`;
2. for every edge `(u,v)` with `d(u) < ∞`: `d(v) ≤ d(u) + w(u,v)`;
3. for every `v ≠ s` with `d(v) < ∞`: `P(v) ∩ T(v) ≠ ∅`;
4. for every `v` with `d(v) = ∞`: no `(u,v) ∈ E` has `d(u) < ∞`;

then `d = dist`.

*Proof.* (2) plus induction along any path gives `d(v) ≤ dist(v)`. For the other direction fix `v`
with `d(v) < ∞` and walk tight predecessors from (3). Each step strictly decreases `d`. A finite
graph admits no infinite strictly decreasing walk: an infinite walk revisits a vertex, and the
values around the resulting cycle would strictly decrease and return, a contradiction. The walk
therefore ends at a vertex with no tight predecessor, which by (3) can only be `s`. The traversed
edges form an `s → v` path of total weight `d(v)`, so `dist(v) ≤ d(v)`. ∎

*Remark.* Condition (3) uses `d(u) < d(v)`. Zero-weight edges can violate it on a genuine shortest
path (`d(u) = d(v)` with `w = 0`), and the walk argument then fails. The implementation refuses such
certificates instead of weakening the condition; the zero-weight case is measured in Pass D.

## Lemma 2 (change-local verification is exact)

Let `G'` differ from `G` only on `Δ`, and let `(d, P)` satisfy Lemma 1 for `G`. Then `(d, P)`
satisfies Lemma 1 for `G'` iff

* (2') every `(u,v) ∈ Δ` with new weight `w'` satisfies `d(u) = ∞` or `d(v) ≤ d(u) + w'`;
* (3') for every head `v` of a `Δ` edge, condition (3) holds in `G'`;
* (4') for every head `v` of a `Δ` edge with `d(v) = ∞`, no `(u,v) ∈ G'` has `d(u) < ∞`.

*Proof.* Every condition of Lemma 1 mentions only `d`, unchanged, and edges. Conditions about edges
outside `Δ` and vertices outside the heads of `Δ` are the same propositions as before, hence still
true. The three listed conditions are exactly the remaining propositions. ∎

Consequence: verification costs `O(|Δ| + Σ_{v ∈ heads(Δ)} |P(v)|)`, independent of `|V|` and `|E|`.
Measured: 0.0004–0.0013 ms against 0.08–1.93 ms recomputation (n = 100…1,600).

## Lemma 3 (join-semilattice, no meet)

Fix `d` satisfying (1), (2), (4). Define `P ≤ P'` iff `P(v) ⊆ P'(v)` for all `v`.

1. Validity is monotone: if `(d,P)` is valid and `P ≤ P'`, then `(d,P')` is valid.
2. The union of two valid certificates is valid.
3. The intersection of two valid certificates need not be valid.

*Proof.* (1) and (2) are immediate: condition (3) is an existential over `P(v)`, which a superset
preserves. (3) Counterexample: `s→a`, `s→b`, `a→v`, `b→v`, all weights 1; `d = (0,1,1,2)`;
`P₁(v) = {a}`, `P₂(v) = {b}` are both valid, `P₁(v) ∩ P₂(v) = ∅` is not. ∎

So the valid certificates over a fixed distance vector form a join-semilattice with maximum
`T`, and not a lattice. This is the precise sense in which "stronger certificate" is meaningful
here: it is set inclusion, and there is no canonical weakest certificate obtained by intersection.

## Lemma 4 (certificate selection is not a coverage problem)

Under a mutation model that deletes a uniformly random set `D` of `k` edges, a vertex `v` survives
iff `P(v) ⊄ D`. Consequently

`Pr[v survives] = 1 − C(|T(v)| − |P(v)|, k − |P(v)|) / C(|E|, k)` for `|P(v)| ≤ k`,

which depends on `P(v)` only through `|P(v)|`. Maximising the expected number of surviving vertices
under a budget `Σ|P(v)| ≤ B` is therefore a separable allocation: allocate the budget to the vertices
with the largest marginal gain per extra predecessor, greedily and optimally for the concave
increments. No set-cover/hitting-set structure arises, and no NP-hardness reduction is available.

*Remark.* A coverage formulation would require mutations whose effect on `v` depends on *which*
predecessors are kept in a non-separable way (for example overlapping failure sets per edge). None of
the three families tested has that shape. This is a negative result for §14 of the programme brief:
the sophisticated certificate-selection machinery is not justified by the mathematics of these
certificates.

## Lemma 5 (flow certificate soundness)

If `f` satisfies `0 ≤ f(e) ≤ c(e)` on every arc and conservation at every vertex except `s,t`, and
`S` is a cut with `s ∈ S`, `t ∉ S`, and `value(f) = c(S)`, then `f` is a maximum flow.

*Proof.* Feasibility gives `value(f) ≤ maxflow`. Weak duality gives `maxflow ≤ c(S)`. Equality of the
two ends gives `maxflow = value(f)`. ∎

## Lemma 6 (flow change-local verification)

With the flow unchanged, conservation and `value(f)` are invariant under capacity edits, so Lemma 5
can fail after a mutation only if (a) an arc carrying flow is deleted, (b) a capacity falls below the
flow on it, or (c) a cut arc's capacity changes, moving `c(S)` away from `value(f)`. Checking exactly
those conditions costs `O(|Δ|)` and is equivalent to full verification. Measured: 0.004–0.067 ms
against 0.047–2.12 ms recomputation.

## Lemma 7 (min-cut selection is a min-cut problem)

Among all minimum cuts, the one minimising the probability that a future capacity change invalidates
the witnessed duality is found by a minimum cut computation with arc weights equal to the change
probability of each arc. Hence cut selection, unlike predecessor selection, has exact polynomial
structure — but only when the change distribution is known, which no workload in this campaign
provides. Reported as a structural remark, not as a measured benefit.

## Lemma 8 (top-k certificate)

Let `key(i) = (−score(i), i)`, a total order. The certificate is `(R, β, φ)` where `R` is the stored
result, `β = key(R[−1])`, and `φ` is a lower bound on `min_{i ∉ R} key(i)`.

1. If `R` is sorted, `|R| = k`, every `i ∈ R` has `key(i) ≤ β`, `key(R[−1]) = β`, and every `i ∉ R`
   has `key(i) > β`, then `R` is the unique top-k.
2. Change-local: with `φ ≤ min_{i ∉ R} key(i)`, it suffices to check changed kept ids against `φ`
   and changed non-kept ids against `β`. Accepting implies every kept key is `< φ ≤` every non-kept
   key, so the result is exactly the top-k.

*Proof.* (1) is the definition of the `k` smallest keys under a total order. (2) Unchanged ids keep
their keys, so only changed ids can cross the boundary; the checks are exactly those crossings. ∎

## Counterexamples found

| # | Statement | Counterexample | Consequence |
| --- | --- | --- | --- |
| C1 | "distances + tight preds are always certifiable" | `s→v` weight 0 with `d(s)=d(v)` | certificate refused; zero-weight graphs unsupported (measured, Pass D) |
| C2 | "valid certificates are closed under intersection" | Lemma 3(3) | no meet; the poset is not a lattice |
| C3 | "a kept id may be accepted whenever its new key stays ≤ the old boundary" | scores `[0,0,0,2,2]`, k=2, id 4: 2→1: result `[3,4]` is still correct but the rule refused it | rule replaced by the `floor_lb` rule; recorded in `FAILURES.md` |
| C4 | "a warm-started flow is a maximum flow" | a capacity decrease below the recorded flow leaves an infeasible start | baseline repaired by falling back to a full solve; 29/160 wrong before the fix |

## Formal verification status

Blocked. Lean 4, TLA+, Alloy and Z3 are not installed and there is no network. In their place:
exhaustive enumeration of all 243 small instances per family, all single-arc mutations of each
(9,700 trials), and 4,940 randomised/adversarial trials, with an independent oracle (Dijkstra,
Dinic cross-checked against Edmonds–Karp and brute-force min cut on 400 small graphs, and full sort).
This is bounded evidence, not proof; the proofs above are paper arguments.
