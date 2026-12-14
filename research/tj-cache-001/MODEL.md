# TJ-CACHE-001 — formal statement of the budgeted materialisation problem

This file fixes the problem. It is frozen with `PROTOCOL.md` before any enumerated
experiment. Nothing here is measured; every quantity is a model quantity.

## 1. Input

A **budgeted materialisation instance** is a tuple `I = (D, W, B)` with data
`(s, c, h, m)`:

| symbol | meaning | range |
| --- | --- | --- |
| `D = (V, E)` | finite directed acyclic graph of computations; `pred(v) = {u : (u,v) ∈ E}` | `V ≠ ∅`, acyclic |
| `s(v)` | **size**: bytes of the stored result of `v` | `ℤ≥1` |
| `c(v)` | **compute cost**: cost of computing `v` from its direct predecessors | `ℤ≥1` |
| `h(v)` | **reuse cost**: cost of serving a materialised `v` from the store | `ℤ≥0` |
| `m(v)` | **materialisation cost**: one-off cost of writing `v` into the store | `ℤ≥0` |
| `B` | **storage budget** | `ℤ≥1` |
| `W = (r₁,…,r_T)` | **query workload**: an ordered sequence of targets, `r_t ∈ V` | `T ≥ 1` |

`c(v)` excludes the cost of `v`'s predecessors. This is the fine-grained case (one node =
one action, e.g. a build action or a derivative stage), not the whole-command case in which
a command's measured time already contains its inputs' computation. §6 states why the
distinction matters.

## 2. Decision, admissibility, objective

A **materialisation** is a set `S ⊆ V` that is kept for the whole workload.
`S` is **admissible** iff `Σ_{v∈S} s(v) ≤ B`.

For a fixed admissible `S` and a target `r`, the **query cost** `E(r,S)` is the unique
solution of

```
E(r,S) = f(r),      f(v) = h(v)                       if v ∈ S
                          = c(v) + Σ_{p∈pred(v)} f(p)  otherwise.
```

**Lemma 1.** `E(r,S)` is the minimum cost of evaluating `r` when each materialised node is
served from the store and each other node of `closure(r)` is computed exactly once, and no
node outside `closure(r)` is computed. *Proof.* Induct on a topological order of `D`.
`f(v) ≥ h(v)` when `v ∈ S` and `f(v) ≥ c(v) + Σ_p f(p)` otherwise, because every
evaluation pays at least the reuse cost of a stored node and at least the compute plus
predecessor costs of a computed one; the recursion attains both. ∎

The **total cost** of `S` is

```
C(S) = Σ_{t=1..T} E(r_t, S)  +  Σ_{v∈S} m(v)  +  Σ_{v∈S} e(v)
```

with `e` an optional **eviction cost** paid once per removed item. Under static residency
every admissible `S` pays `Σ_{S} e(v)` as a constant offset, so `e` does not change the
argmin; it appears only in the dynamic variant of §5. The enumeration uses `e ≡ 0`.

**Problem BMD (decision form).** Given `I` and a bound `K`, is there an admissible `S` with
`C(S) ≤ K`?
**Problem BMD-opt.** Find `OPT(I) = min { C(S) : S admissible }`.

## 3. Constraints

1. **Budget.** `Σ_{v∈S} s(v) ≤ B` at all times. In the static model this is checked once;
   in the dynamic variant it is an invariant of every prefix of the schedule.
2. **Correctness (exactness).** Every node whose value must be bit-exact is either served
   from the store at the recorded value or recomputed from its predecessors by the same
   deterministic function. In `BMD` recomputation is exact by construction, so this
   constraint forbids only substituted, approximated or stale values. It becomes binding
   only in the working-set model of §5, where forbidding recomputation turns feasibility
   into a pebbling question.
3. **Causality.** A node may be computed only after all its predecessors are available.

## 4. Complexity measure

Input size is `|V| + |E| + T` in **binary** encoding of `s, c, h, m, B` (this is what makes
the reduction of §5.2 weak rather than strong). The natural parameters are `n = |V|`,
`T`, and `B`.

## 5. Four model variants, and which one the study enumerates

| variant | what it adds | status in this study |
| --- | --- | --- |
| **M1 static** | one set `S`, no eviction, unbounded live memory during a query | **the object of the enumeration** |
| **M2 eviction** | `S` may change between queries; eviction cost `e` applies | model statement only (§5.3 hardness) |
| **M3 working set** | live values share the budget inside a query; a value may be dropped and recomputed | model statement only (§5.4 hardness) |
| **M4 dynamic** | M2 + M3 | not modelled here |

**5.1 Single target, tree closure (exact polynomial algorithm).** If every node of
`closure(r)` has out-degree ≤ 1 inside the closure, `OPT` is computed exactly by a min-plus
knapsack recursion: `K(v,b)` = least cost to serve `v` with at most `b` budget spent on
materialised nodes strictly below `v`, where
`K(v,b) = min( c(v) + ⊛_{p∈pred(v)} K(p,·) at b , m(v) + h(v) )`, `⊛` the min-plus
convolution over the budget split, and `OPT = min(K(r,B), h(r))`. Cost
`O(|E|·B²)`, space `O(|V|·B)`. The recursion is exact on trees and **not** exact on general
DAGs, where a predecessor reachable by two paths is counted twice.

**5.2 Containment of 0/1 knapsack (weak hardness).** Take `T` queries whose closures are
pairwise disjoint chains and whose nodes have `h(v) = c(v) − u(v)` for a chosen `u(v) ≥ 0`.
Then `C(S) = C(∅) − Σ_{v∈S} (uses(v)·u(v) − m(v))`, `uses(v)` the number of queries whose
closure contains `v`, and `BMD-opt` is 0/1 knapsack with item sizes `s(v)` and values
`uses(v)·u(v) − m(v)`. So `BMD` is NP-hard unless P = NP, and the reduction is the
classical Karp reduction from KNAPSACK/SUBSET-SUM; only its instantiation in this model is
mine. Weakness is real: with unary `B` the instance is solved exactly by a
pseudopolynomial DP.

**5.3 Strong hardness of the eviction variant.** Map general caching with multi-size pages
(Chrobak, Woeginger, Makino, Xu, *Algorithmica* 2012: strongly NP-complete already for page
sizes `{1,2,3}`, fault model) onto M2 with `D` edgeless, one node per page, `s` = page size,
`c` = fault cost, `h = m = e = 0`, one query per page request, `B` = cache size. `C` then
equals the caching cost, so M2 is strongly NP-hard and has no FPTAS unless P = NP. The
mapping is mine; the hardness is theirs.

**5.4 Feasibility of the working-set variant is a pebbling question.** In M3, forbid
recomputation (each node computed at most once) and let live values share the budget. Then
"is `r` computable with budget `B`?" is exactly the black pebble game with `B` pebbles.
Deciding it is PSPACE-complete for single-sink DAGs of in-degree ≤ 2 (Gilbert, Lengauer,
Tarjan, *SIAM J. Comput.* 1980). So M3 feasibility is PSPACE-complete; the reduction is the
identity, and the result is theirs. With recomputation allowed, M3 is never infeasible: it
trades cost for space, which is the red-blue model (Hong–Kung 1981) whose exact optimal
trade-off is PSPACE-complete (Demaine–Liu, SPAA 2018).

## 6. What the system gives and what I model

**Given by the system** (measured by a real tracejit-like engine, not chosen here): `D` for
a fine-grained pipeline, `s(v)` from output bytes, `c(v)` from whole-command wall time,
`h(v)` from restore cost, `m(v)` from write cost, `e(v)` from unlink cost, `B` from the
operator's disk limit.

**Modelled by me, with the assumption named:**
1. **Additivity.** `c(v)` excludes predecessor cost, and costs add without interference.
   Real caches have contention and page-cache effects; the repo's own record (TJ-ADMIT-001,
   TJ-RESTORE-001) shows a hit whose 95.5 % is restore, so `h` is measured, not additive
   theory.
2. **Static workloads.** `W` is known in advance and does not change during the run. Every
   deployed build cache is online; only the offline question is asked here.
3. **Set-valued, not schedule-valued.** `S` is fixed for the workload, so the study asks
   which results to keep, not when to evict. §5 shows the schedule question is the harder
   one and is not enumerated.
4. **Exact reuse.** A hit returns the recorded value. Violations of this are a correctness
   defect elsewhere in the project, not a cost trade-off; constraint 3 of §3.
5. **Unit-cost granularity.** Costs are integer scalars, not vectors (no separate CPU/IO
   budget).
6. **No invalidation.** A materialised result cannot become stale, because the workload
   does not change its inputs. Cache invalidation on changed inputs is out of scope.

## 7. Why fine-grained granularity matters for the question

In the whole-command model that tracejit implements, `c(v)` for a command already contains
the time of every input it read, so a command's own cost is a good proxy for the value of
reusing it, and per-item admission rules are close to correct. The set-dependence in §3 of
`REPORT.md` is a property of the **fine-grained** model, where a node's own `c(v)` does not
include its sub-DAG. This scope limit is fixed here, before the experiment, so that no
result is later presented as a claim about whole-command reuse.
