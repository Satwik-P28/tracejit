# TJ-CACHE-001 — formal statement of the budgeted materialisation problem

Revision 2 (amendment A-2, `PROTOCOL.md` §11). Revision 1 was frozen at `8a19ead`.
Revision 2 charges the store fill, which revision 1 did not. The reason, and the effect on
the results, are in `REPORT.md` §2 and §4. Revision 1's objective is kept below as a
documented variant, because the frozen evidence was produced under it.

## 0. Revision history

| rev | commit | change |
| --- | --- | --- |
| 1 | `8a19ead` | the model as frozen. The store is taken as pre-populated: a materialised node pays `h(v)` per query and `m(v)` once, and its own compute is never charged |
| 2 | this commit | the store is charged. Placing `v` in the store costs its compute once, and the fill pass computes the closure of `S`. `§2` states both objectives; `§5.1` and `§5.2` are corrected; `§5.3` attribution corrected; `§6` lists the two weight-bearing assumptions that revision 1 did not list |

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

**Lemma 1.** `E(r,S)` is the least cost of serving `r` from a state in which exactly the
nodes of `S` are available, when a node of `S` costs `h(v)` to serve and any other node the
service needs costs `c(v)` to compute from its predecessors, and each needed node is served
once. A materialised node's predecessors are not needed. *Proof.* Induct on a topological
order of `D`. A service pays at least `h(v)` for a node of `S` and at least
`c(v) + Σ_p f(p)` for any other node, and the recursion attains both. Nodes outside
`closure(r)` are never served. ∎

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

**5.1 Single query, tree closure (exact polynomial algorithm).** If every node of
`closure(r)` has out-degree ≤ 1 inside the closure, `OPT` for **`T = 1`** is computed
exactly by the recursion

```
K(v,b) = min(  c(v) + min { Σ_{p∈pred(v)} K(p, b_p) : Σ b_p ≤ b } ,      v ∉ S
               c(v) + m(v) + h(v)   if s(v) ≤ b )                        v ∈ S
```

with `K(v,b) = min(c(v), c(v)+m(v)+h(v))` for a node with no predecessors, and
`OPT = K(r,B)`.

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
- **Any closure with an edge: the identity fails.** Chain `0→1`, `T = 1`, `W = [1]`, `B = 1`,
  `s = [1,1]`, `m = 0`, `c = [2,3]`, `h = [1,2]`: `C(∅) = 5`, `C({0}) = 2 + (3+1) = 6`,
  `C({1}) = 3 + 2 = 5`. The formula predicts a saving of `u(0) = 1` for `{0}` where the truth
  is a **loss** of 1, and a saving of `u(1) = 1` for `{1}` where the truth is 0. The reason is
  the one the review gave: materialising a node also removes its un-materialised prefix from
  the cost (or, under `C₁`, its ancestors' compute is still paid by the fill but the query no
  longer needs it). So no additive per-item identity exists beyond the edgeless case, and the
  static problem's **weak** hardness comes from its edgeless sub-case, which is the
  weighted-caching/knapsack sub-model, not from a separate chain argument.

  Note on the review's example: for the chain it gives (`c = [2,3]`, `h = [1,2]`, `m = 0`,
  target 1, `B = 1`), my recomputation under `C₁` gives `C(∅) = 5`, `C({0}) = 4` — a saving
  of 1, which the formula matches — and `C({1}) = 2`, a saving of 3 against a formula value of
  1. The blocker stands: the identity fails, on `{1}` rather than on `{0}` in that instance.
  The chain above states it under `C`, which is now the primary reading.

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
4. **Submodularity of the saving** `g(S) = C(∅) − C(S)`. It is **not proved**. It is used
   for `LB2` (`REPORT.md` §8) and checked by exhaustive diminishing-return tests. Revision 1
   left it out of this list (review finding, N4).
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
