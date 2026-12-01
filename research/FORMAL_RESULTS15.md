# Formal results — Phase 15 (dynamic maximum flow)

Paper proofs only; no proof assistant was available (no Lean 4, TLA+, Alloy or Z3, and no network).
Known results are marked **[known]** and cited; the rest are proved here. Notation:

* `G = (V, E, c)`: directed multigraph, capacities `c(e) ∈ ℕ`, source `s`, sink `t`.
* `f`: an integral flow; `v = value(f)`; `R_f` its residual graph (`c(e) − f(e)` forward, `f(e)`
  backward).
* `S ⊆ V` with `s ∈ S`, `t ∉ S`; `δ⁺(S)` its outgoing arcs; `c(S)` its capacity.
* `Δ`: a capacity update batch, `c'` the updated capacities.

Self-loops are excluded from conservation, from flow value and from cut capacity; the implementation
does the same and the tests pin it.

## Lemma 9 (monotone decrease preserves optimality) — **new**

If `c' ≤ c` componentwise, `f` is feasible for `c'`, and `f` is maximum for `c`, then `f` is maximum
for `c'`.

*Proof.* Every forward residual capacity under `c'` is `c'(e) − f(e) ≤ c(e) − f(e)`, and every
backward residual capacity is `f(e)`, unchanged. Hence `R'_f` is a subgraph of `R_f`. Since `f` is
maximum in `G`, `t` is unreachable from `s` in `R_f` (augmenting-path theorem **[known]**), so `t` is
unreachable in `R'_f`, and `f` is maximum in `G'`. ∎

*Remark.* The hypothesis "still feasible" is not removable: decreasing `c(e)` below `f(e)` destroys
the result even though the optimum may not change. Feasibility is checked in `O(|Δ|)` because
conservation does not depend on capacities.

## Lemma 10 (a change outside a tight cut preserves optimality) — **new**

If `f` is feasible for `c'`, `S` is tight for `f` in `G` (`c(S) = v`), and no arc of `Δ` lies in
`δ⁺(S)`, then `f` is maximum in `G'`.

*Proof.* `c'(S) = c(S)` because only arcs in `δ⁺(S)` contribute to `c(S)`. Feasibility gives
`v ≤ F*(G')`; weak duality gives `F*(G') ≤ c'(S) = v`. ∎

This is the fixed-cut verifier: `O(|Δ|)`, no traversal, and it covers increases as well as decreases
on non-cut arcs.

## Lemma 11 (change-local verification against one cut) — **new**

With `f` feasible and `S` tight in `G`, the pair `(f, S)` certifies optimality in `G'` iff

1. `f(e) ≤ c'(e)` for every `e ∈ Δ`, and
2. no `e ∈ Δ` lies in `δ⁺(S)`.

*Proof.* Conservation and `v` are invariant under capacity edits, so the only propositions that can
change are feasibility of the retained flow and tightness of `S`. (1) checks the first: arcs outside
`Δ` keep their capacity. (2) checks the second: arcs outside `Δ` keep their capacity, and arcs of `Δ`
outside `δ⁺(S)` do not contribute to `c(S)`. ∎

The verifier is `O(|Δ|)`. It is *sound and complete for that witness*, which is not the same as
complete for the instance: an instance may still be optimal when this witness fails (Lemma 15).

## Lemma 12 (residual refresh is complete for feasible flows) — **known** (augmenting-path theorem)

If `f` is feasible for `G'`, then `f` is maximum iff `t` is not reachable from `s` in `R'_{f}`, and
the reachable set is a minimum cut of capacity `v`.

*Proof.* Standard max-flow/min-cut and augmenting-path theorems. ∎

Cost `O(E)`. This is the completeness ceiling that any cut-based witness is measured against.

## Lemma 13 (minimum-cut lattice) — **known** (Picard–Queyranne, 1980)

For a maximum flow `f`, let `D` be the condensation of `R_f`, `A` the component of `s`, `B` that of
`t`. Then `S` is a minimum cut iff `S` is a union of components that is successor-closed in `D`,
contains `A` and excludes `B`. Consequently:

* the minimum cuts are closed under union and intersection;
* the source-minimal minimum cut is the residual-reachable set `Reach(A)`;
* the sink-maximal minimum cut is `V ∖ Anc(B)`, where `Anc(B)` are the components that reach `B`.

*Proof.* If `S` is a minimum cut, no residual arc leaves `S` (a leaving residual arc would let `c(S)`
exceed `v`), so `S` is a union of components and successor-closed. Conversely a successor-closed union
with `A ⊆ S`, `B ⊄ S` has no residual arc leaving it, so all its outgoing arcs are saturated and all
incoming arcs carry zero flow, giving `c(S) = v`. Closure under `∪,∩` follows because both operations
preserve successor-closure. ∎

The implementation builds `D` with iterative Kosaraju and enumerates all cuts for `|D| ≤ 18`.

## Lemma 14 (essential arcs) — **new** (immediate corollary of Lemma 13)

An arc `e` crosses every minimum cut iff `comp(tail(e)) ∈ Reach(A)` and `comp(head(e)) ∈ Anc(B)`.

*Proof.* Every minimum cut contains `Reach(A)` and is contained in `V ∖ Anc(B)`. If the tail is in
`Reach(A)` it is in every cut; if the head is in `Anc(B)` it is in no cut. Conversely, if the tail is
outside `Reach(A)`, the minimum cut `Reach(A)` does not contain it, so `e` does not cross that cut
(and symmetrically for the head). ∎

Corollary: a change set `Δ` can be survived by *some* cut witness only if `Δ` avoids the essential
arcs and the retained flow is feasible.

## Lemma 15 (exact witness relocation) — **new**

Let `f` be maximum, `Δ` a change set, and let `X` be the least set of components containing `A` and
closed under (i) successor edges of `D` and (ii) the added edges `comp(tail(e)) → comp(head(e))` for
each `e ∈ Δ`. Then a minimum cut avoiding every arc of `Δ` exists iff `B ∉ X`; when `B ∉ X`, `X` is
such a cut.

*Proof.* A minimum cut `S` avoiding `Δ` is successor-closed (Lemma 13) and, for each `e = (u,v) ∈ Δ`,
cannot have `u ∈ S` and `v ∉ S`; hence it is closed under the added edges too. So `S` contains `X`,
which proves necessity. If `B ∉ X`, then `X` is successor-closed, contains `A` and excludes `B`, so
by Lemma 13 it is a minimum cut, and by construction no `Δ` arc crosses it. ∎

Cost `O(E + |Δ|)`: one condensation, one closure traversal. `X` depends on `Δ`, so this is a
per-mutation witness, not a maintained structure.

## Lemma 16 (portfolios are dominated in survival) — **new**

For any scenario set `Σ` and any fixed portfolio `P` of minimum cuts,

`|{σ ∈ Σ : some cut in P survives σ}| ≤ |{σ ∈ Σ : some minimum cut survives σ}|`,

and the right-hand side is attained scenario-by-scenario by the relocation of Lemma 15.

*Proof.* The left set is a subset of the right set; per scenario, relocation returns a surviving cut
whenever one exists. ∎

Consequence: a portfolio cannot buy survival over relocation; only cost. Verifying `k` fixed cuts
costs `O(k|Δ|)` against `O(E + |Δ|)` for relocation. Selecting `k` cuts to maximise covered scenarios
of a *training* set is weighted maximum coverage (NP-hard in general), so greedy gives the usual
`1 − 1/e` guarantee **[known]**; but by this lemma the achievable survival is capped by relocation,
and the measurements show `k = 3, 5` never improve held-out coverage over `k = 1`.

This is the structural contrast with Phase 14's shortest-path result: predecessor certificates had
*no* coverage structure (Lemma 4 there), while cut portfolios do — but the structure is useless for
survival because one adaptive witness dominates every fixed portfolio.

## Lemma 17 (economic break-even) — **new** (correction of the Phase 14 formula)

Let `H` be verification cost, `p` the probability the retained result is still valid, and `B` the cost
of the fallback actually used on failure (warm start `W`, or recomputation `N`). The
"verify-then-fallback" policy costs

`H + (1 − p)·B`,

so it beats the fallback alone iff `p > H/B`. In particular, against a warm start the threshold is
`H/W`, and against recomputation `H/N`.

Phase 14 computed a miss as `M = H + N` and reported `(N − H)/(M − H)`, which equals `1 − H/N`: the
*complement* of the threshold. The correct value is `H/N`, which is `0.043` for its flow instance, not
`0.957`. The apparent contradiction between a `0.938` hit rate and a `0.957` "requirement" was this
sign error, compounded by a pilot/holdout population difference (`n = 82` vs `n = 60`) and by charging
certificate construction in the model but not in the holdout timing.

## Complexity summary

| Mechanism | Cost | Complete? |
| --- | --- | --- |
| Full verification | `O(V + E)` | yes |
| Fixed-cut delta check (Lemma 11) | `O(\|Δ\|)` | for that witness only |
| Monotone-decrease check (Lemma 9) | `O(\|Δ\|)` | yes, for `c' ≤ c` and feasible `f` |
| Residual refresh (Lemma 12) | `O(E)` | yes, for feasible `f` |
| Lattice build (Lemma 13) | `O(V + E)` | — |
| Witness relocation (Lemma 15) | `O(E + \|Δ\|)` | yes, for cut witnesses |
| Portfolio of `k` cuts | `O(k\|Δ\|)` | dominated in survival (Lemma 16) |
| Warm start | `O(E + work to augment)` | yes |
| Recompute | Dinic / push-relabel | yes |

## Machine-checked status

**Blocked.** No proof assistant and no network. Substitutes: exhaustive enumeration of all 64
loop-free unit-capacity digraphs on three vertices and 400 sampled four-vertex digraphs, every
single-arc capacity change in `{0,1,2}` (7,758 trials), 10,000 randomised trials, and 400
independent exhaustive min-cut comparisons. This is bounded evidence, not proof. Lemma 15's exactness
was checked against exhaustive enumeration of all minimum cuts with **0 mismatches** over every case
where enumeration was tractable.
