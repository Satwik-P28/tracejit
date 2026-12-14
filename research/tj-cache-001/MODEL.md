# TJ-CACHE-001 — formal statement of the budgeted materialisation problem

Revision 2 (amendment A-2, `PROTOCOL.md` §11). Revision 1 was frozen at `8a19ead`.
Revision 2 charges the store fill, which revision 1 did not. The reason, and the effect on
the results, are in `REPORT.md` §2 and §4. Revision 1's objective is kept below as a
documented variant, because the frozen evidence was produced under it.

## 0. Revision history

| rev | commit | change |
| --- | --- | --- |
| 1 | `8a19ead` | the model as frozen. The store is taken as pre-populated: a materialised node pays `h(v)` per query and `m(v)` once, and its own compute is never charged |
| 2 | `ec1e118` | the store is charged. Placing `v` in the store costs its compute once, and the fill pass computes the closure of `S`. `§2` states both objectives; `§5.1` and `§5.2` are corrected; `§5.3` attribution corrected; `§6` lists the two weight-bearing assumptions that revision 1 did not list |

Corrections after review rv100 (`REPORT.md` §12.2), which do not change the model, the
objective or any number: `§5.1`'s recursion now charges the closure fill in the materialised
branch; `§5.2`'s worked example is recomputed and its claim narrowed; `§6.4`'s stale `LB2`
sentence is replaced.

## 1. Input

A **budgeted materialisation instance** is a tuple `I = (D, W, B)` with data
`(s, c, h, m)`:

| symbol | meaning | range |
| --- | --- | --- |
| `D = (V, E)` | finite directed acyclic graph of computations; `pred(v) = {u : (u,v) ∈ E}` | `V ≠ ∅`, acyclic |
| `s(v)` | **size**: bytes of the stored result of `v` | `ℤ≥1` |
| `c(v)` | **compute cost**: cost of computing `v` from its direct predecessors | `ℤ≥1` |
| `h(v)` | **reuse cost**: cost of serving a materialised `v` from the store | `ℤ≥0` |
| `m(v)` | **materialisation cost**: cost of writing `v` into the store, additional to computing it | `ℤ≥0` |
| `B` | **storage budget** | `ℤ≥1` |
| `W = (r₁,…,r_T)` | **query workload**: an ordered sequence of targets, `r_t ∈ V` | `T ≥ 1` |

`c(v)` excludes the cost of `v`'s predecessors. This is the fine-grained case (one node =
one action, e.g. a build action or a derivative stage), not the whole-command case in which
a command's measured time already contains its inputs' computation. §6 and §7 state why the
distinction matters, and what a measured `c` would need first.

## 2. Decision, admissibility, objective

A **materialisation** is a set `S ⊆ V` kept for the whole workload.
`S` is **admissible** iff `Σ_{v∈S} s(v) ≤ B`.

For a fixed admissible `S` and a target `r`, the **query cost** `E(r,S)` is the unique
solution of

```
E(r,S) = f(r),      f(v) = h(v)                        if v ∈ S
                          = c(v) + Σ_{p∈pred(v)} f(p)   otherwise.
```

**Lemma 1.** `E(r,S)` is the cost of the **walk** that starts at `r`, goes down the edges,
pays `h(v)` and stops at a node of `S`, and pays `c(v)` and continues into every predecessor at
any other node. A node is paid once per **visit** of the walk, so a node that two paths of the
walk from `r` reach is paid twice. Against the least cost `L(r,S)` of serving `r` from `S` with
every needed node paid once, at `h(v)` if it is stored and `c(v)` otherwise, the walk is
therefore an **upper bound**: `E ≥ L`. The walk is exact, `E = L`, iff every node it visits
more than once has zero cost there, which can only be a stored node with `h(v) = 0`, because
`c(v) ≥ 1`. *Proof.* Induct on a topological order of `D`. The recursion charges each visit
once: a computed node contributes `c(v)` plus one `f(p)` per predecessor edge, and a stored
node contributes `h(v)` alone. So `E = Σ_x n(x)·cost(x)`, where `n(x)` counts the visits of
`x`. The visited nodes are exactly the nodes that serving needs, because a stored node cuts the
paths above it instead of passing through. `L` must pay each of them at least once, and
`L = Σ_x cost(x)` is attainable by computing each node once in topological order, so
`E − L = Σ_x (n(x)−1)·cost(x) ≥ 0`, and that is zero iff every over-visited node costs zero.
Every node of `closure(r)` having out-degree ≤ 1 inside it gives `n(x) ≤ 1` everywhere and so
`E = L`, but the converse fails: a stored node can cut the second path (review rv102, L1).
Nodes outside `closure(r)` are never served. ∎

Counterexample for the bound (review rv101, K1): diamond `0→1`, `0→2`, `1→2`, target `2`,
`c = [1,1,1]`, `h = m = 0`. `E(2,∅) = c(2) + f(1) + f(0) = 1 + (1+1) + 1 = 4`, and the least
cost is `c(0)+c(1)+c(2) = 3`. With `h(0) = 5` and `S = {0}`, `E = 1 + (1+5) + 5 = 12` and the
least cost is `c(1) + h(0) + c(2) = 7`.

Counterexample to the biconditional (review rv102, L1): the same diamond with `c = [1,1,1]`,
`h = [0,5,0]`, `S = {1}`, target `2`. The walk stops at `1` and pays `h(1) = 5`, so node `0`
is visited once and `E = c(2) + h(1) + c(0) = 7 = L`, although node `0` has two paths from `2`
and out-degree 2 inside `closure(2)`. With `S = {0}` and `h = 0` the walk visits `0` twice and
still `E = L = 2`, because `h(0) = 0`. So out-degree ≤ 1 is a sufficient condition for `E = L`,
not a necessary one.

The model, the enumerators and every number in this study use this `E` as it is coded. Where
`E = L` — both charged witnesses (one edge), the family of §7 (each leaf has one successor),
the tree closures of §5.1, and the census strata `|E| ≤ 2` — the numbers are also statements
about the least cost, because the walk visits each node once there. The `|E| = 3` census
stratum is the diamond, where the coded `E` is **not necessarily** the least cost: it
over-charges a set when an over-visited node costs more than zero, and it agrees with `L` when
a stored node cuts the second path or the extra visit is free. So that stratum's numbers are
statements about the coded `E`, and a statement about the least cost only on those sets
(`REPORT.md` §6.1).

Note the wording: it is **not** "every node of `closure(r)` is computed once". When a
materialised node has ancestors inside the closure, those ancestors are not computed at all
(a review finding, N2).

**Revision 2 objective (primary: the store is charged).**

```
C(S) = Σ_{v∈closure(S)} c(v)  +  Σ_{v∈S} m(v)  +  Σ_{t=1..T} E(r_t, S)
```

Reading: the cache starts empty. A **fill pass** computes every node of `closure(S)` once
and writes `S`; its scratch is discarded. Each query then starts with only `S` available.
Every node of `closure(S)` is computed exactly once by the fill, so the fill costs
`Σ_{closure(S)} c(v)`, and placing `v` costs `m(v)` on top of its compute.

**Revision 1 objective (documented variant: the store is pre-populated).**

```
C₁(S) = Σ_{v∈S} m(v)  +  Σ_{t=1..T} E(r_t, S)
```

`C₁` never charges a materialised node's own compute. It is either a system whose store is
filled out of band, or one in which filling is free. Revision 1 stated neither assumption.
The frozen evidence (`evidence/results.json`, `evidence/results-strict.json`) was produced
under `C₁`; `evidence/results-charged.json` is produced under `C`.

**Eviction.** An optional term `Σ_{v∈S} e(v)` for a per-item eviction cost belongs to the
dynamic variant. It is **not** a constant offset: it depends on `S`, so a large `e(v)`
changes which set is optimal (review finding, N1). The static enumeration sets `e ≡ 0`,
where the claim "it does not change the argmin" is true but for the trivial reason.

**Problem BMD.** Given `I` and `K`, is there an admissible `S` with `C(S) ≤ K`?
**BMD-opt.** Find `OPT(I) = min{C(S) : S admissible}`.

## 3. Constraints

1. **Budget.** `Σ_{v∈S} s(v) ≤ B`. In the static model this is checked once; in the dynamic
   variant it is an invariant of every prefix of the schedule.
2. **Correctness (exactness).** Every node whose value must be bit-exact is either served
   from the store at the recorded value or recomputed from its predecessors by the same
   deterministic function. In `BMD` recomputation is exact by construction, so this
   constraint forbids only substituted, approximated or stale values. It becomes binding
   only in the working-set model of §5.4, where forbidding recomputation turns feasibility
   into a pebbling question.
3. **Causality.** A node may be computed only after all its predecessors are available.

## 4. Complexity measure

Input size is `|V| + |E| + T` in **binary** encoding of `s, c, h, m, B`. The natural
parameters are `n = |V|`, `T`, and `B`.

## 5. Four model variants, and which one the study enumerates

| variant | what it adds | status in this study |
| --- | --- | --- |
| **M1 static** | one set `S`, no eviction, one fill pass | the object of the enumeration, under `C` and (frozen) `C₁` |
| **M2 eviction** | `S` may change between queries; eviction cost `e` applies | model statement only (§5.3 hardness) |
| **M3 working set** | live values share the budget inside a query; a value may be dropped and recomputed | model statement only (§5.4 hardness) |
| **M4 dynamic** | M2 + M3 | not modelled here |

**5.1 Single query, tree closure (exact polynomial algorithm).** Restrict to **`T = 1`**, a
target `r`, and every node of `closure(r)` having out-degree ≤ 1 inside the closure. In that
case `E` is the least cost of serving (Lemma 1), so the recursion is exact for the charged
objective. Write
`fill(v) = Σ_{u∈closure(v)} c(u)`, computed for all nodes in `O(|V|+|E|)`. Then `OPT = G(r,B)`
with

```
G(v,b) = min(  fill(v) + m(v) + h(v)                            if s(v) ≤ b      v ∈ S
               c(v) + min { Σ_{p∈pred(v)} G(p, b_p) : Σ b_p ≤ b }                 v ∉ S
```

and `G(v,b) = min(c(v), c(v)+m(v)+h(v) if s(v) ≤ b)` for a node with no predecessors.

**The stored branch pays `fill(v)`, not `c(v)`.** Placing `v` in the store makes `closure(v)`
part of the fill, and the fill computes each ancestor once, whether or not a query needs it.
Revision 2 printed `c(v) + m(v) + h(v)` there and so paid nothing for `v`'s predecessors
(review rv100, D1). Counterexample: chain `0→1`, `c = [1,1]`, `h = m = 0`, `s = [1,1]`,
`B = 1`, `T = 1`, `W = [1]`. Every admissible set costs 2 (`∅` and `{0}` pay `c(0)+c(1)`,
`{1}` pays the fill of `{0,1}`), and the old recursion returned `min(1+1, 1) = 1`, which is
no set's cost. The recursion above returns 2.

The computed branch needs no extra term: if a predecessor `p` is stored, `G(p,·)` already
contains `fill(p)`. Those closures are disjoint across the parents of `v`, because a node
shared by two parents of `v` would have two successors, which out-degree ≤ 1 forbids. So a
stored node's ancestors are paid once overall, not once per query and not twice.

*Why it is exact.* Let `G(v,b)` be the minimum over `S' ⊆ closure(v)` with `Σ_{u∈S'} s(u) ≤ b`
of `Σ_{closure(S')} c` + `Σ_{S'} m` + the `h` of each stored node the walk from `v` reaches
first + the `c` of each node the walk computes. If `v ∈ S'`, then `closure(S') = closure(v)`,
any other stored node only adds `m ≥ 0`, and the cost is `fill(v)+m(v)+h(v)`. If `v ∉ S'`, the
walk pays `c(v)` and continues independently into each parent's closure, where the least cost
is `G(p,·)` and the parts add. Induction on a topological order of `closure(r)`, and the
minimisation over the budget split, give the recursion. ∎

Cost: `O(|V|+|E|)` for `fill`, one `O(B²)` knapsack merge per parent edge, so
`O((|V|+|E|)·B²)` time and `O(|V|·B)` space — the order revision 2 claimed, with the fill now
charged.

Revision 1 printed `OPT = min(K(r,B), h(r))`. That term is wrong twice over: serving `r`
from the store still has to pay for computing and writing it (`c(r) + m(r)`, and `h(r)` per
use), and the term ignored `s(r) ≤ B`. On the review's instance (`n = 1`, `T = 1`, `c = 1`,
`h = 0`, `m = 5`, `s = 1`, `B = 1`) the old formula returned `min(1,0) = 0` against a true
`OPT = 1`; the recursion above returns `min(1, 6) = 1`. The per-item formula in §5.2 has the
same defect and is corrected there.

`T ≥ 2` breaks this recursion: the fill `Σ_{closure(S)} c(v)` is paid **once** and shared by
all queries, so the budget cannot be split per query independently. The exact value then
needs a set-valued state. `REPORT.md` §9 must not claim the tree DP for `T ≥ 2`, and does
not.

**5.2 Additivity: where it holds and where it fails (weak hardness).** Let
`u(v) = (c(v) − h(v))·uses(v) − c(v) − m(v)` be the **charged per-item value**, with
`uses(v)` the number of queries whose closure contains `v`.

- **Edgeless instances only** (`E = ∅`, so every closure is one node):
  `C(S) = C(∅) − Σ_{v∈S} u(v)`. *Proof.* `C(∅) = Σ_t c(r_t)`. Moving `v` into `S` removes
  `uses(v)·c(v)` of compute, and adds `uses(v)·h(v)` of reuse plus `c(v) + m(v)` of fill. ∎
  On edgeless instances `BMD-opt` is therefore **exactly** 0/1 knapsack with sizes `s(v)` and
  values `u(v)`, and `BMD` is NP-hard unless P = NP by Karp's reduction from KNAPSACK. The
  reduction is known; its instantiation here is mine.
- **A closure with an edge: no identity in general.** Chain `0→1` with **two** queries,
  `W = [1,1]`, `c = [1,2]`, `h = [0,1]`, `m = 0`, `s = [1,1]`, `B ≥ 1`. Then `uses = [2,2]`,
  `u(0) = 1`, `u(1) = 0`, and `C(∅) = 2(c(0)+c(1)) = 6`, `C({0}) = c(0) + 2(c(1)+h(0)) = 5`,
  `C({1}) = c(0)+c(1)+m(1)+2h(1) = 5`. The identity predicts `C({1}) = 6 − u(1) = 6`, so it
  over-credits by `c(0) = 1`. In general the excess on `{1}` is exactly `c(0)`, so it is
  positive for every `c(0) ≥ 1`: for any DAG with an edge `u→v`, the workload `[v,v]` and the
  set `{v}` break the identity by `c(u)`. So the identity is **not a theorem** beyond the
  edgeless case: for every DAG with an edge some instance breaks it, while some instances with
  an edge satisfy it. It therefore reduces nothing in general, and the static problem's
  **weak** hardness comes from its edgeless sub-case, which is the
  weighted-caching/knapsack sub-model, not from a chain argument.

  Correction (review rv100, D2). Revision 2 printed a **one-query** chain (`T = 1`, `W = [1]`,
  `c = [2,3]`, `h = [1,2]`) with `C({1}) = 3 + 2 = 5` and `u = 1,1`. Both were wrong: the
  charged cost of `{1}` is `fill({0,1}) + h(1) = 5 + 2 = 7`, and `u = [-1,-2]`. Recomputed
  correctly, `C(∅) = 5`, `C({0}) = 2 + (3+1) = 6`, `C({1}) = 5 + 2 = 7`, and
  `C(∅) − u(v) = C({v})` for both singletons: the identity **holds** on that instance, which
  is therefore not a counterexample. One query is not enough; two are. The identity can also
  hold on some instances with edges, so it is not claimed to fail on every such instance.

  Note on review rv99's example, under `C₁`: for its chain (`c = [2,3]`, `h = [1,2]`, `m = 0`,
  target 1, `B = 1`) `C₁(∅) = 5`, `C₁({0}) = 4` — a saving of 1, which the formula matches —
  and `C₁({1}) = 2`, a saving of 3 against a formula value of 1. That blocker stands, on `{1}`
  rather than on `{0}`.

**5.3 Strong hardness of the eviction variant.** Map general caching with multi-size pages
onto M2 with `D` edgeless, one node per page, `s` = page size, `c` = fault cost,
`h = m = e = 0`, one query per page request, `B` = cache size. `C` then equals the fault
cost with free reconfiguration, so M2 is strongly NP-hard. The hardness is inherited from
Chrobak, Woeginger, Makino, Xu, *Algorithmica* **63**(4):781–794, 2012, whose proof needs
pages larger than half the cache. The strengthening to page sizes `{1,2,3}` is
**Folwarczný–Sgall**, *Algorithmica* **79**(2):319–339, 2017, not Chrobak et al.
(review finding, N1b). The mapping to this model is mine; the hardness is theirs.

**5.4 Feasibility of the working-set variant is a pebbling question.** In M3, forbid
recomputation (each node computed at most once) and let live values share the budget. Then
"is `r` computable with budget `B`?" is exactly the black pebble game with `B` pebbles.
Deciding it is PSPACE-complete for single-sink DAGs of in-degree ≤ 2 (Gilbert, Lengauer,
Tarjan, *SIAM J. Comput.* 9(3):513–524, 1980). The reduction is the identity; the result is
theirs. With recomputation allowed, M3 is never infeasible: it trades cost for space, which
is the red-blue model (Hong–Kung 1981) whose exact optimal trade-off is PSPACE-complete
(Demaine–Liu, SPAA 2018).

## 6. What the system gives and what I model

**Given by the system**: `D` for a fine-grained pipeline, `s(v)` from output bytes, `h(v)`
from restore cost, `m(v)` from write cost, `e(v)` from unlink cost, `B` from the operator's
disk limit, and `c(v)` from a per-node execution measurement.

**Modelled by me, with the assumption named:**

1. **Charged fill.** The store starts empty and is filled once (§2). A system whose store
   is pre-populated is the `C₁` variant, and the frozen evidence is labelled as such.
2. **Fine-grained `c`.** `c(v)` excludes predecessor cost. A measured command time includes
   its inputs' time, so **a measured `c` would have to be decomposed before it fits the
   model** (review finding, N3). A whole-command measurement cannot be used as `c(v)` here
   without that step.
3. **Additivity.** Costs add without interference: no contention, no page-cache effects, no
   concurrency. The repo's own record (TJ-ADMIT-001, TJ-RESTORE-001: a hit whose 95.5 % is
   restore) shows that `h` is measured, not derived.
4. **Submodularity of the saving** `g(S) = C(∅) − C(S)`. It is **not proved**, and it is
   **not used**: the fixed probe finds no admissible triple, so `LB2` is withdrawn
   (`REPORT.md` §6, §8). Revision 1 left it out of this list (review finding, N4); revision
   2's text still said it was used for `LB2`, which stopped being true when `LB2` was
   withdrawn (review rv100, D2).
5. **Known, static workload.** `W` is known in advance and does not change during the run.
   Every deployed build cache is online; only the offline question is asked here.
6. **Set-valued, not schedule-valued.** `S` is fixed for the workload: the study asks which
   results to keep, not when to evict. §5.3–§5.4 show the schedule question is harder, and it
   is not enumerated.
7. **Exact reuse.** A hit returns the recorded value; constraint 2 of §3.
8. **Scalar cost.** Costs are integers, not vectors (no separate CPU and I/O budget).
9. **No invalidation.** A materialised result cannot become stale, because the workload does
   not change its inputs.

## 7. Scope: fine-grained, not whole-command

In the whole-command model that tracejit implements, `c(v)` for a command already contains
the time of every input it read, so a command's own cost is a good proxy for the value of
reusing it, and per-item admission rules are close to correct. The set-dependence reported
in `REPORT.md` §3 is a property of the **fine-grained** model, where a node's own `c(v)` does
not include its sub-DAG. This limit is fixed before the experiment so that no result is
presented as a claim about whole-command reuse.
