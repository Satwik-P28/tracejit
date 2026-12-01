# Formal results — Phase 15

Paper proofs. **Nothing here is machine-checked**: there is no Lean 4, Coq, TLA+,
Alloy or Z3 in this environment and no network. Each lemma states its assumptions,
and each is accompanied by the *bounded* evidence that this repository actually
contains. A finite exhaustive pass is never called a proof, and a paper proof is
never called machine-checked.

Notation. `n` is the number of elements (or vertices), `ℓ = ⌈log₂ n⌉`, `Q` the
number of queries in a session, `d = |Δ|` the number of changed ids, and `s` the
fraction of queries answered without a rescan ("survival").

---

## Lemma A1 — the break-even between certified reuse and a maintained index

**Assumptions.** Exact top-k with a total tie order. A query supplies
`Δ = {id → new value}`, so changed values are free to every algorithm. A *rescan*
reads the entire stored state, costing `n` examinations and `nℓ` comparisons (it
is a full sort). A certified policy answers a query with one comparison per
changed id and must rescan on a miss. A maintained sorted index pays one build
(`n` examinations, `nℓ` comparisons) and then two binary searches (`2ℓ`
comparisons) per changed id.

**Claim.** With unit weights,

```
C_cert = (1 + (1-s)Q) · n(1+ℓ) + Q d
C_index = n(1+ℓ) + 2 Q d ℓ

C_cert < C_index  ⟺  s > 1 - d(2ℓ - 1) / (n(1+ℓ)).
```

**Proof.** Subtract `n(1+ℓ)` from both sides and divide by `Q`:

```
(1-s) n(1+ℓ) + d < 2 d ℓ
(1-s) n(1+ℓ) < d (2ℓ - 1)
s > 1 - d(2ℓ - 1) / (n(1+ℓ)).
```
∎

**Consequences.**

1. The threshold rises with `n` toward 1: at `n = 4096` (`ℓ = 13`) it is
   `1 - 25d/(4096·14)`, so with `d = 1` the certificate must survive 99.96 % of
   queries to pay for itself.
2. The threshold *falls* with `d`, because the index pays `2ℓ` per changed id
   while the certificate pays 1. Wide updates therefore favour the certificate.
3. That advantage is unreachable in practice: measured survival is 0.92 at
   `d = 1` and 0.00 at `d = n/2`, while the threshold only falls to about 0.14.
   The two curves do not cross, and the certificate's best case is its widest
   update, where it is still ~7 % behind.

**Evidence.** `evidence/campaign/D_mathematical_structure.json` — 16 held-out
configurations, four sizes × four change widths, agreement 16/16 after the
correction below.

**Correction (recorded, not hidden).** The first form of this law priced a rescan
at `n` examinations and forgot its `nℓ` sort cost. Its own validation agreed on 2
of 12 configurations. It is kept in the record as **N15-5**, with the corrected
algebra above. Note that the *sign* of the disagreement pointed the right way: the
experiment said "the index wins", and the corrected derivation explains why.

---

## Lemma A2 — no scan-free repair exists for the top-k certificate

**Assumptions.** A certificate is `(R, φ)` with `R` the stored sorted top-k and
`φ` a sound lower bound on every non-kept key. A repair policy sees only
`(R, φ, Δ)` and must output the new exact top-k. "Scan-free" means it reads
neither the whole state nor any element outside `Δ`, and it holds no exact order
structure.

**Claim.** No scan-free repair policy is exact.

**Proof.** Exhibit two instances with identical `(R, φ, Δ)` and different exact
answers. Let `k = 2` and `Δ = {0 ↦ 0, 2 ↦ 8}`.

- `X₁ = (10, 10, 5, 9)`: `R = {0, 1}`, `φ = key(2) = (-5, 2)`. After `Δ` the
  vector is `(0, 10, 8, 9)`, whose top-2 is `{1, 3}`. The entrant, id 3, is **not
  in `Δ`**.
- `X₂ = (10, 10, 5, 4)`: `R = {0, 1}`, `φ = key(2) = (-5, 2)`, and after the same
  `Δ` the vector is `(0, 10, 8, 4)`, whose top-2 is `{1, 2}`. The entrant *is* in
  `Δ`.

`(R, φ, Δ)` is identical in both, so any function of it returns the same answer on
both, and it is wrong on at least one. ∎

**Corollary.** An exact repair requires either a rescan or an exact order
structure over the non-kept set — that is, an index. The certificate can prove
*stability* cheaply (this is what the decaying bound buys) but cannot *repair*
cheaply. This is the structural reason the top-k economics of Lemma A1 look the
way they do, and it explains the recovered Phase-14 F4/C3 failure without
contradicting it.

**Evidence.** `mathlab.conjecture_A2()`: 738 of 3,888 cases in the exhaustive
single- and pair-change box fail, and the minimiser reduces the witness to
`scores=[0,0,0,1], k=1, Δ={1↦0, 3↦0}`.

---

## Lemma D1 — guarded verification computes the exact target digest

**Setting.** A DAG `G = (V, E)`; each node has a payload and a digest
`digest(v) = H(payload(v), [digest(u) : u ∈ inputs(v)])`. `C ⊆ V` is the set of
changed leaves and is assumed **complete**. `cone(C)` is the strict transitive set
of consumers of `C`; `cone(t)` is the strict transitive set of inputs of `t`.

**Claim.** Let `S = (C ∪ cone(C)) ∩ (cone(t) ∪ {t})`. Recomputing the digests of
`S` in topological order, reading every other node's digest from the stored
state, yields the exact digest of `t`.

**Proof.** It suffices that every node `v ∉ S ∪ C` has an unchanged digest. Take
`v ∈ cone(t)` with `v ∉ cone(C) ∪ C`. Every input `u` of `v` is outside
`C ∪ cone(C)`: if `u ∈ C` then `v ∈ cone(C)` because `v` consumes `u`, and if
`u ∈ cone(C)` the same closure argument applies. So by induction along the
topological order, `v`'s inputs are unchanged; internal payloads never change and
leaves outside `C` are unchanged; hence `digest(v)` is unchanged. Nodes outside
`cone(t) ∪ {t}` cannot influence `t` at all. ∎

**Cost.** `Σ_{v ∈ S} (1 + |inputs(v)|)`, i.e. at most
`min(|cone(C)|, |cone(t)|)` nodes, and typically far fewer than either.

**Completeness matters.** If `C` omits a changed leaf, the claim fails and the
procedure silently returns a stale digest. That is not a weakness of the lemma; it
is precisely the "hidden dependency channel" defect Phase 12 found in the engine,
and it is injected on purpose in the fault suite.

---

## Lemma D2 — input-closed states form a distributive lattice

**Claim.** Let `𝓘 = {S ⊆ V : ∀v ∈ S, inputs(v) ⊆ S}`. Then `𝓘` is closed under
both `∪` and `∩`, hence is a distributive sublattice of the Boolean lattice with
least element `∅` and greatest element `V`.

**Proof.** If `v ∈ S₁ ∪ S₂` then `v ∈ Sᵢ` for some `i`, so
`inputs(v) ⊆ Sᵢ ⊆ S₁ ∪ S₂`. If `v ∈ S₁ ∩ S₂` then `inputs(v) ⊆ S₁` and
`inputs(v) ⊆ S₂`, so `inputs(v) ⊆ S₁ ∩ S₂`. Distributivity is inherited from the
Boolean lattice. ∎

**What this refutes.** This phase conjectured that the dependency domain is the
order-theoretic *dual* of the predecessor domain — meets without joins, against
joins without meets. It is not: both operations are preserved. The asymmetry needs
an **existential witness over edges**, which the predecessor certificate has (each
non-source vertex needs *some* tight predecessor in `P(v)`) and an input-closed set
of vertices does not. The falsified conjecture is **N15-4**.

**Evidence.** `mathlab.order_axioms_dependency(max_n=4)`: every DAG on at most 4
nodes and every subset — 4,638 pairs, 0 broken for either operation.

---

## Lemma D3 — the minimum sound certificate is the backward closure

**Claim.** For a target `t`, the minimum sound certificate is `cl({t})`, the
backward closure of `t`; it is unique; and `cl` is a closure operator — extensive
(`A ⊆ cl(A)`), monotone (`A ⊆ B ⇒ cl(A) ⊆ cl(B)`) and idempotent
(`cl(cl(A)) = cl(A)`).

**Proof.** `cl(A)` is by construction the least input-closed superset of `A`: it is
obtained by iterating `F(S) = A ∪ ⋃_{v ∈ S} inputs(v)`, and any input-closed `S ⊇ A`
satisfies `F(S) ⊆ S`, so the least fixed point is contained in every such `S`. The
three closure axioms follow from "least superset". For `t`, soundness needs
`t ∈ S` and input-closure, so every sound `S` contains `cl({t})`; hence it is the
unique minimum. ∎

**Algorithmic consequence.** Maintaining the validated set is exactly maintaining
a least fixed point, so a worklist is not merely *a* way to invalidate — it
computes the minimum sufficient certificate. That answers the question the brief
posed in §11, and it is why the worklist and the guard-based procedures agree on
certificate size even where they differ in cost.

**Evidence.** `mathlab.minimum_sufficient_certificate(max_n=4)`: 285 targets, 0
violations; closure axioms hold on every graph tested.

---

## Lemma D4 — predecessor certificates: joins survive, meets fail

**Claim.** Let `T(v)` be the tight predecessors of `v` under a fixed distance
vector, and call `P` valid when `P(v) ⊆ T(v)` and `P(v) ∩ T(v) ≠ ∅` for every
`v ≠ s`. The pointwise union of two valid assignments is valid; the pointwise
intersection need not be.

**Proof.** Union: `P₁(v) ⊆ P₁(v) ∪ P₂(v) ⊆ T(v)`, and any witness from `P₁(v)`
survives. Intersection: take `s→a`, `s→b`, `a→v`, `b→v` with all weights 1 and
`dist = (0,1,1,2)`; `P₁(v) = {a}` and `P₂(v) = {b}` are both valid, and
`P₁(v) ∩ P₂(v) = ∅` is not. ∎

**Evidence.** `mathlab.order_axioms_predecessors(max_n=4)`: every DAG on at most 4
nodes with weights 1–2 and every valid assignment — 434 graphs, joins preserved
1,498/1,498, meets broken 314 times. This independently re-derives the recovered
Phase-14 Lemma 3 rather than quoting it.

---

## Lemma D5 — the regime where verification cannot beat recomputation

**Claim.** If `cone(t) ⊆ cone(C) ∪ C`, then `S = cone(t) ∪ {t}` and guarded
verification costs exactly what recomputing the target's cone costs. There is no
asymptotic advantage, only the constant saved on nodes outside the target's cone.

**Proof.** Immediate from `S = (C ∪ cone(C)) ∩ (cone(t) ∪ {t})` and the premise. ∎

**Evidence.** `mathlab.limit_D1()`: on chain graphs with the far leaf changed,
`guarded / recompute` is 1.00–1.02 at `n = 32 … 512`. On layered graphs, where the
intersection is a strict subset, the ratio is 2.0–2.6, and against *forward*
propagation (which pays the whole change cone) it is far larger.

---

## Bound L1 — information limits on dependency summaries

**Claim.** A `b`-bit summary is a function into `{0,1}^b`. If a summary must
distinguish `D` possible change patterns, then `b ≥ ⌈log₂ D⌉`; and for a node with
`c` independent boolean inputs, distinguishing which subset changed requires at
least `c` bits, so a `b`-bit summary has a false-accept rate of at least
`max(0, 1 - 2^b / 2^c)` on uniformly random patterns.

**Proof.** Pigeonhole: two patterns with the same summary are indistinguishable by
any procedure that sees only the summary. ∎

This is a counting argument, not an experiment; no measurement is claimed for it,
and the Bloom prefilter in `domains.py` exists only to make the bound concrete.

---

## What is *not* proved here

- That any of these mechanisms is novel. They are not, and `LITERATURE.md` from
  Phase 14 remains the honest position: certifying algorithms, weak duality,
  early cutoff and change propagation are all standard.
- That the measurements transfer to the Rust engine. They do not, and nothing here
  depends on the engine.
- That zero observed incorrect answers implies zero probability of one.
- Anything about maximum flow, dynamic MST, link-cut trees or incremental SAT.
