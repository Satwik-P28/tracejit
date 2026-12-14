# TJ-CACHE-001: budgeted materialisation in an execution DAG — preregistered protocol

Status: **frozen before any enumerated experiment**. This file, `MODEL.md`, `PRIOR_ART.md` and
`enumerate.py` are committed as the freeze commit, and the sha256 of each is stated in
`REPORT.md`. The freeze commit predates the commit that carries `evidence/results.json`,
`REPORT.md`, `decision.md` and `README.md`. No value in §1–§10 is edited after the freeze;
corrections go to §11 as dated amendments and the frozen value stays visible.

| | |
| --- | --- |
| Assignment | TJ-CACHE-001, owner: this agent |
| Repository | `Satwik-P28/tracejit` |
| Base | `main` `8d9077009672c159029c2bf7d90165c063492e80` |
| Branch | `freebuff/a6878335a9a57324c87b56d4` |
| Unit of work | `research/tj-cache-001/` only, plus one section of `PROJECT_STATE.md` |
| Product code | **not modified**: no crate, guard, classifier, admission rule or default |
| Candidate | **none implemented**. No selector, scheduler or cache is written |
| Runtime | **none measured**. No timing of anything is taken or claimed |
| Spend | zero. Synthetic integer instances only, no network, no dataset, no real workload |
| Merge | draft PR only. Merging needs an independent review of the exact head |

## 1. Question

Can budget-constrained materialisation in an execution DAG choose what to keep so that total
execution plus reuse cost is lower than established caching and recomputation algorithms
achieve, under a fixed storage budget?

## 2. Falsifiable claims and gates

The question is split into three claims, each with a gate fixed here.

**H1 (set-dependence).** The value of materialising a result depends on the *set* that is
kept, not only on the result's own statistics. Separating instance required: an instance
whose optimal set contains a node `v` with independent value `u(v) ≤ 0`, where
`u(v) = (c(v) − h(v))·uses(v) − m(v)`.

**H2 (separation of the screened algorithms).** There is an instance on which **every**
comparator of §4 costs strictly more than `OPT`. The gate is an instance found by the frozen
search in which `min_k cost_k > OPT` for all seven comparators.

**H3 (unbounded gap for the per-item class).** The family of §5.4 has ratio
`best per-item rule / OPT` growing without bound. The gate is the closed-form ratio checked
against exact enumeration for `k ≤ 8`, `T ≤ 8`.

If H1 and H2 hold, the answer to §1 is *yes, strictly lower cost is achievable, but only by
set-aware selection*. If H2 fails on the whole frozen space, the answer is *no* — and that is
a negative result, reported as one.

## 3. Model

`MODEL.md` is the formal statement and is frozen here. In short: a DAG `D` with sizes,
compute costs, reuse costs, materialisation costs; a budget `B`; a workload `W`; a decision
set `S` with `Σ s ≤ B`; objective `C(S) = Σ_t E(r_t,S) + Σ_{v∈S} m(v)` (+ eviction costs in
the dynamic variant, which is stated but **not enumerated**). `MODEL.md` §6 separates what
the system supplies from what is modelled, and `MODEL.md` §5 states the exactness and
hardness facts that are used later.

## 4. Frozen comparators

Every comparator is a map from an instance to an **admissible set** `S`; its cost is `C(S)`.
This makes all comparisons exact and puts the comparators inside the enumerated decision
space instead of beside it.

| name | rule | family it represents |
| --- | --- | --- |
| `never` | `S = ∅` | no cache |
| `all` | fill by `(size, id)` ascending until full | store everything |
| `roots` | only the query targets, filled by `(size, id)` | materialise the requested results only |
| `lru` | size-aware LRU over the canonical reference string; `S` = final resident set | every deployed build cache in the screen |
| `belady` | size-aware farthest-next-use over the same string; `S` = final resident set | the offline-optimal paging rule (Mattson et al. 1970) |
| `density` | greedy by `u(v)/s(v)` descending, `u(v) > 0` only | value-density cache admission |
| `knapsack` | exact 0/1 knapsack DP on `u(v)`, sizes `s(v)` | the strongest per-item offline selector |

**Canonical reference string.** For each query in workload order, the nodes of
`closure(r_t)` in increasing id order. Id order is a topological order by construction
(edges only go from a lower to a higher id). The string does **not** depend on `S`, so `lru`
and `belady` are well defined without circularity. Both are simulated with capacity `B` on
sizes `s`; a node larger than `B` is never stored; ties evict the larger size, then the lower
id.

**Frozen definitions.** `uses(v)` = number of queries whose closure contains `v`.
`u(v) = (c(v) − h(v))·uses(v) − m(v)`. All comparators are deterministic. The knapsack DP
breaks ties toward fewer items and then lower ids, so it has one well-defined output.

## 5. Frozen search space and caps

All instances are integer and synthetic. Sizes are **frozen at `s(v) = 1`** for the search
so that the search measures structure, not size arithmetic; `h(v) ≤ c(v)` is required
(a reuse dearer than recomputation is never useful). `e ≡ 0`.

| stage | `n` | edges `|E|` | `c(v)` | `h(v)` | `m(v)` | `B` | `T` | cap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| stage 3 | 3 | 1, 2, 3 | 1..3 | 0..c | 0, 1 | 1, 2, 3 | 2, 3 | 2 000 000 instances |
| stage 4 | 4 | 1, 2, 3 | 1..3 | 0..c | 0, 1 | 1, 2 | 2 | 3 000 000 instances |
| census | 3 | 0..3 | 1..3 | 0..c | 0, 1 | 1, 2, 3 | 2, 3 | 200 000 instances |
| family | `n = k+1` | `k` | 1 | 1 | 0 | 1 | `T` | `k ≤ 8`, `T ≤ 8` |

`covers_all` is required: every node must lie in the closure of at least one target, so no
instance carries an unused node. Stage 4 runs only if stage 3 finds nothing.

**Search order (lexicographic, early exit).** `(n, |E|, B, T, c, h, m, topology, W)`, with
topologies enumerated as subsets of the id-ordered edge list in increasing mask order and
workloads in lexicographic order. The first instance on which every comparator costs
strictly more than `OPT` is the **smallest separating instance** for the frozen key order.
The claim of minimality is therefore *relative to this key order and to this space*, and
`REPORT.md` states both.

**Exhaustiveness of the optimisation.** `OPT` is computed by enumerating **every** subset
`S ⊆ V` with `Σ s(v) ≤ B` and taking the exact `C(S)` of `MODEL.md` Lemma 1. There is no
sampling, no heuristic and no pruning of the decision space: for `n = 3` that is all 8
subsets, for `n = 4` all 16. The enumeration therefore covers the *whole* decision space of
the static model on each instance; what it does not cover is instances outside the space.

## 6. Frozen commands

```sh
python3 -m py_compile research/tj-cache-001/enumerate.py
python3 research/tj-cache-001/enumerate.py --out research/tj-cache-001/evidence
sha256sum research/tj-cache-001/PROTOCOL.md research/tj-cache-001/MODEL.md \
          research/tj-cache-001/PRIOR_ART.md research/tj-cache-001/enumerate.py
```

No build, no test suite and no benchmark is run: no product code changes.

## 7. Outcome axes (never combined)

1. **Existence**: a separating instance exists / does not exist in the frozen space.
2. **Attainment**: for each comparator, whether it equals `OPT` on the instance (a cost
   statement, never a runtime statement).
3. **Structure**: whether the optimal set is unique, whether it contains a zero-value node,
   whether the saving function is submodular on the census instances.
4. **Complexity**: which of `MODEL.md` §5.1–§5.4 applies, and whether the hardness is known
   (with citation) or mine.

No percentage, ratio or bound is formed by mixing the axes.

## 8. Decision rules

| decision | condition |
| --- | --- |
| **BLOCKED** | the base cannot be pinned, the enumerator cannot be frozen, or the frozen commands cannot run |
| **KILL** | no separating instance exists anywhere in the frozen space (H2 false), or the found separation is removed by a comparator definition defect, or an established algorithm attains `OPT` on the found instance |
| **REVISE** | H2 holds, but the owner's question as posed cannot be answered without a runtime measurement of an implemented candidate, which this work order forbids |
| **DEVELOP** | H2 holds **and** a polynomial-time selector is visible that attains or approximates `OPT` within a stated factor, so implementing it is the next step |
| **READY_FOR_INDEPENDENT_REVIEW** | the mathematics is complete, no in-session step remains, and the successor question is precisely defined |

`REVISE` is the expected outcome if H2 holds and no polynomial selector is visible: the
optimality half is then answered by known hardness results, and the remaining half is a
runtime claim, which §"Candidate" of this protocol forbids in this session.

## 9. Artifacts

`README.md`, `PROTOCOL.md`, `MODEL.md`, `PRIOR_ART.md`, `enumerate.py`, `evidence/results.json`,
`REPORT.md`, `decision.md`. No other file is created; no file outside this directory is changed
except one section of `PROJECT_STATE.md`.

## 10. Declared limits before the run

- The space is small: three and four nodes, sizes 1, costs ≤ 3, `T ≤ 3`. A separation found
  there is a statement about that space, not about all DAGs.
- The comparators are seven. An eighth, better rule may exist; §2 H2 is therefore a
  statement about the *screened* set, and `REPORT.md` must say so wherever it is quoted.
- The static model has no eviction and no live pressure. `MODEL.md` §5.3–§5.4 show that the
  richer variants are strongly hard, and they are not enumerated.
- Cost is a scalar. No vector cost, no concurrency, no invalidation.

## 11. Amendments

**A-1 (2026-12-14). Strict separating instance, added after the primary run was read.**

The primary run (§6) found a separating instance at search index 12,529 on which every
comparator of §4 costs more than `OPT`. Two defects of that witness are recorded here, in
the same terms as the run:

* its separation is decided by a **tie** in the independent value (`u = [2, 2, 1]`, and the
  four set-valued comparators all break the tie toward the lower id), so a different
  tie-break would remove it; and
* it does **not** exhibit H1: no node of its optimal set has `u(v) ≤ 0`.

So `enumerate_strict.py` is added, with four predicates fixed **before it is run**:
P1 = §2 H2 (every comparator strictly worse), P2 = the optimal set is unique, P3 = §2 H1
(the optimal set contains a node with `u(v) ≤ 0`), P4 = the exact per-item knapsack set has
**strictly larger** independent value than the optimal set, so no tie-break rule can rescue
the per-item class. The search order, the space, the caps and every comparator are imported
from the frozen `enumerate.py`, not copied, so no rule can drift. Stage 4 (`n = 4`) runs
only if stage 3 finds nothing.

The primary result is not withdrawn or re-run. Both results are reported side by side, and
this amendment makes the study an **amended-protocol** study, not an untouched
preregistered one. No frozen value in §1–§10 changes. The sha256 of the amended file is
stated in `REPORT.md`; the sha256 of the frozen file is in the freeze commit.

**A-2 (2026-12-14, review rv99). The store is charged, the declared order is implemented, and
the census is stratified. Frozen before its run.**

The independent review at `da1f3ce` (blob `2001d159…`, sha256 `dd0f4818…`) found that the
objective never charged a materialised node's own compute, so the store was assumed
pre-populated, and that this unlisted reading carried the 3-node witnesses. A-2 changes the
model, not the evidence:

1. **Charged fill (B5).** `MODEL.md` revision 2 makes `C(S) = Σ_{closure(S)} c(v) + Σ_{v∈S} m(v)
   + Σ_t E(r_t,S)` the primary objective: the cache starts empty, one fill pass computes
   `closure(S)`, and each query then serves from `S` alone. Revision 1's objective `C₁` is kept
   as a documented variant and the frozen evidence is labelled as produced under it.
2. **Charged per-item value.** The comparators of §4 restate their per-item estimate net of
   the fill, `u'(v) = (c(v)−h(v))·uses(v) − c(v) − m(v)`. Charging the fill to the objective
   and not to the baseline's estimate would manufacture a separation out of the accounting.
3. **Declared key order (B4).** `enumerate_charged.py` nests its loops in exactly the order
   §5 declares, `(n, |E|, B, T, c, h, m, topology, W)`. The claim it supports is "first in the
   declared order", and the index it reports is that position.
4. **Predicates, fixed here before the run.**
   * `Q1` every comparator of §4 costs strictly more than `OPT`;
   * `Q2` the optimal set is unique;
   * `Q3` `Σu'` of the exact per-item knapsack set is **strictly larger** than `Σu'` of the
     optimal set, so no tie-break inside the per-item class recovers the optimum;
   * `Q4` the optimal set contains a node with `u'(v) ≤ 0` (the charged analogue of H1).
   Pass A tests `Q1∧Q2∧Q3`. Pass B tests `Q1∧Q2∧Q3∧Q4`. Both run whether or not the other
   finds anything, and a pass that finds nothing is reported as a negative over the space it
   examined.
5. **Space and caps.** Same space as §5 (`n = 3`, `|E| ∈ {1,2,3}`, `B ∈ {1,2,3}`,
   `T ∈ {2,3}`, `c ≤ 3`, `0 ≤ h ≤ c`, `m ∈ {0,1}`, `s ≡ 1`, every node covered). Caps: pass A
   at `n = 3` 12,000,000 covered instances, pass B at `n = 3` 2,000,000, and `n = 4`
   (`|E| ∈ {1,2,3}`, `B ∈ {1,2}`, `T = 2`) 3,000,000, which runs only if pass A at `n = 3`
   finds nothing. A pass that hits its cap reports `cap_hit` and its claim is limited to the
   prefix it examined.
6. **Stratified census (B3).** The census takes up to **50,000 covered instances per stratum**
   `|E| = 0, 1, 2, 3`, each in the declared order, and reports the composition, whether each
   stratum was capped, and the attainment of every comparator per stratum. Because the
   edgeless stratum is additive by construction (§5.2 of `MODEL.md`), the edgeless
   additivity identity is checked there rather than cited, and the submodularity probe runs
   **only on `|E| ≥ 1`** (review finding, N10).
7. **Comparator count (N5).** `density` and `knapsack` coincide when `s ≡ 1`. The results
   state which comparators are computed and, separately, how many are distinct at unit size.
8. **Withdrawal of a timing (B6).** §1 of this protocol says no timing is taken or claimed.
   Three artifacts nevertheless recorded wall times of the enumerator: `REPORT.md` §12,
   `README.md` and `decision.md`, and commit `da1f3ce` existed only to change one of them.
   Those sentences are **removed**, the gate row that denied them is corrected, and no wall
   time is reported anywhere in the amended record. The removal is a correction, not a claim
   that the times were wrong; they were unbacked by any committed log and outside the
   protocol.

No other frozen value changes. `enumerate.py`, `enumerate_strict.py` and both v1 evidence
files are unchanged, so the v1 result stays reproducible byte for byte.
