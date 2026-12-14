# TJ-CACHE-001 — budgeted materialisation in an execution DAG

## Decision: REVISE

Short answer to the owner's question. **Yes, a budgeted selector can have strictly lower
total cost than every established rule screened here — but only by deciding on sets, not on
results, and the gain costs a complexity price that no screened result removes.** The
smallest fully enumerated witness is a 3-node, 1-edge, budget-1 DAG with a 25 % gap; on a
3-node DAG with budget 1 and 3 queries the gap is 50 %. For the whole class of rules that
value a result by its own statistics the gap is **unbounded** (`k+1` on the family of §7).
The question must be revised because the remaining half — "lower than established algorithms
achieve, in practice" — is a runtime claim about an implemented selector, which this work
order forbids, and the optimality half is already answered by known hardness results.

| | |
| --- | --- |
| Base | `main` `8d9077009672c159029c2bf7d90165c063492e80` |
| Branch | `freebuff/a6878335a9a57324c87b56d4` |
| **Freeze commit** (predates every enumerated run) | `8a19eadf4b98d42234f3951ebd8a3aff7807df71` |
| Amendment commit A-1 (predates the strict run) | `298215a29eb8d38016652b85684e457e3164d474` |
| Protocol sha256 at freeze | `3b3cf19c1976bf4afbc222bdb4acef098d177c48d753f50c185fd942dbd5e522` |
| Protocol sha256 after A-1 | `b788fb8f407f92b59a9725399c3178b3f9da797fbe8bc1b7f79c16430980f5e8` |
| A-1 enumerator sha256 | `b5e05af3b7b2635392dcde9a1478ef059d1e272c4a0db7660d45271e62487dfa` |
| Evidence sha256 | `results.json` `73248196…`, `results-strict.json` `064765ca…` |
| Model / prior-art / enumerator sha256 at freeze | `f00afb47…`, `b9f0dc24…`, `d7b6e578…` (full values in the freeze commit) |
| Product code | not modified. No crate, guard, classifier, admission rule or default |
| Candidate | **none implemented**. The only code is a cost oracle, seven comparators and a search |
| Runtime | **none measured**. Every number below is a model cost, not a timing |
| Spend | zero. Synthetic integer instances, no network, no dataset |

## 1. Formal statement

Full statement: `MODEL.md`. The part that matters:

- **Input** `(D, W, B)` with `D = (V,E)` a finite DAG, `s(v)` bytes, `c(v)` compute cost,
  `h(v)` reuse cost, `m(v)` materialisation cost, `B` the storage budget, and
  `W = (r_1,…,r_T)` an ordered query workload of known targets.
- **Decision**: a materialisation `S ⊆ V` with `Σ_{v∈S} s(v) ≤ B`.
- **Cost**: `C(S) = Σ_t E(r_t,S) + Σ_{v∈S} m(v) + Σ_{v∈S} e(v)`, where
  `E(r,S) = f(r)`, `f(v) = h(v)` if `v ∈ S` else `c(v) + Σ_{p∈pred(v)} f(p)`; `e` is the
  eviction term of the dynamic variant.
- **`OPT = min{C(S) : S admissible}`**, and `BMD` is the decision form `OPT ≤ K`.
- **Constraints**: budget; exactness (recomputation is exact in this model, so the
  constraint forbids only substituted or stale values); causality.
- **Complexity measure**: `|V| + |E| + T` with `s,c,h,m,B` in binary; parameters `n`, `T`, `B`.
- **Given by the system**: `D`, `s`, `c`, `h`, `m`, `e`, `B`. **Modelled**: additivity of
  costs, a known workload, a set rather than a schedule, exact reuse, a scalar cost, and no
  invalidation. `MODEL.md` §6 names each assumption and `MODEL.md` §7 fixes the scope limit:
  this is the **fine-grained** model, not whole-command reuse, where a command's own cost
  already contains its inputs' cost.

## 2. Prior-art outcome

Full screen with URLs: `PRIOR_ART.md`.

**Build caches.** ccache (approximate mtime LRU), sccache (in-process LRU), Bazel (mtime-age
+ size GC, no eviction before 7.4), BuildXL (LRU + TTL per store), Firebuild (unusable-first,
then recency, 20 % under a soft limit), Nix (reachability GC; binary caches are the
operator's policy), Buck2/DICE (memory-pressure LRU over paged values). All seven are
**online** and **none claims optimality**; none takes a known future workload as input.

**Recomputation and checkpointing.** Exact on chains: Revolve (Griewank 1992), optimality by
Grimm–Pottier–Rostaing-Schmidt 1996, two storage levels by Aupy–Herrmann–Hovland–Robert
(SISC 2016). Hard on DAGs: call-tree reversal (Naumann 2008) and DAG reversal under a memory
and cost bound (Naumann, JDA 2009) are NP-complete; practice uses MILP (Checkmate, MLSys
2020; Moccasin, ICML 2023) with no worst-case guarantee.

**Pebbling and space.** Register sufficiency is NP-complete (Sethi 1975, GJ [PO1]); the black
pebble game is PSPACE-complete for in-degree ≤ 2 (Gilbert–Lengauer–Tarjan 1980); black-white
is PSPACE-complete for unbounded fan-in (Hertel–Pitassi 2010); the red-blue trade-off is
PSPACE-complete (Demaine–Liu, SPAA 2018). Pathwidth equals the pebble demand **minimised over
orientations** (Bodlaender, TCS 1998), so it is not the pebble demand of a given DAG.

**Offline caching.** Belady MIN with the optimality proof of Mattson et al. (1970) is optimal
for equal-size pages and unit fetch cost; weighted caching with unit sizes is polynomial
offline (min-cost flow); **variable-size caching is strongly NP-hard offline** (Chrobak et
al., *Algorithmica* 2012; sizes `{1,2,3}` in Folwarczný–Sgall 2017), best known ratio **4**
(Bar-Noy et al. 2001), no FPTAS.

**Four premises of the work order that the screen did not support** (`PRIOR_ART.md` §5):
bounded treewidth does **not** bound the pebbling number (binary tree: `tw = pw = 1`,
pebbling `h+2`); there is no "Bodlaender–Gilbert" pebbling paper; black-white PSPACE is
Hertel–Pitassi, not GLT; and no "caching with recomputation (Fiat–Rosen 2012)" result exists
to cite.

**What is left open.** Budgeted selection over a general DAG with a known workload where the
value of keeping a result is a function of the **set**, and where the budget may also hold
live values. General caching has no DAG coupling; checkpointing has no cross-query
persistence and no reuse cost; pebbling is feasibility; build caches are online. The
composite is what this study enumerated.

## 3. Primary counterexample (frozen protocol, first separating instance)

Found by the frozen search at key-order index **12,529** of the declared order.

| | |
| --- | --- |
| DAG | `n = 3`, one edge `0 → 1`. Node 2 has no edges |
| `c` | `[1, 2, 1]` |
| `h` | `[0, 0, 0]` |
| `m` | `[0, 0, 0]` |
| `s` | `[1, 1, 1]` |
| `B` | `1` |
| `W` | `[0, 1, 2]` |
| independent value `u` | `[2, 2, 1]` |

- `OPT = 2`, unique set `{1}`: query 0 pays `c(0)=1`, query 1 pays `h(1)=0`, query 2 pays
  `c(2)=1`. Keeping node 1 also removes the need for its predecessor in query 1.
- Every comparator loses: `never` 5, `all` 3, `roots` 3, `density` 3, `knapsack` 3, `lru` 4,
  `belady` 4. Best comparator `3`, gap `3/2 = 1.50`.
- **Weakness, recorded before A-1:** `u(0) = u(1) = 2`. The four set-valued comparators lose
  through a **tie broken by node id**, not through a strictly wrong estimate. So this witness
  satisfies H2 but **not H1** (no zero-value node in the optimum), and a different tie-break
  would remove it. It is reported for completeness, not as the counterexample.
- The primary run reached the 2,000,000-instance cap because the search loop had no early
  exit after the find (a defect of the frozen enumerator, disclosed here). It does not change
  which instance is first: all indices below 12,529 were examined before it.

## 4. Strict counterexample (amendment A-1)

A-1 fixed four predicates **before** its run: every comparator strictly worse, unique
optimum, a zero-value node in the optimum, and the exact per-item knapsack set having a
**strictly larger** independent value than the optimum. Found at index **39,097**; the search
stopped at the find and no cap was reached.

| | |
| --- | --- |
| DAG | `n = 3`, one edge `0 → 1` |
| `c` | `[2, 1, 1]` |
| `h` | `[1, 0, 0]` |
| `m` | `[1, 1, 0]` |
| `s` | `[1, 1, 1]`, `B = 1` |
| `W` | `[0, 1, 2]` |
| `u` | `[1, 0, 1]` (`u(1) = (1−0)·1 − 1 = 0`) |

All four admissible sets, exactly:

| `S` | `C(S)` | `Σ u` |
| --- | --- | --- |
| `{1}` (**OPT**) | **4** | 0 |
| `{0}` | 5 | 1 |
| `{2}` | 5 | 1 |
| `∅` | 6 | 0 |

`OPT = 4` with `S = {1}`: `c(0) + h(1) + c(2) + m(1) = 2 + 0 + 1 + 1`. The exact per-item
knapsack maximises `u`, picks `{0}` with `Σu = 1`, and pays 5. Every comparator pays 5 or
more; the gap is `5/4 = 1.25`. Because the knapsack's `Σu` is **strictly** larger than the
optimum's, **no tie-break rule can rescue the per-item class**: a rule that maximises `u`
must prefer a set that costs more.

Why the per-item estimate is wrong here: `u(1) = (c(1) − h(1))·uses(1) − m(1) = 0`, because
its own reuse cost equals its own compute cost and it must be written once. What `u` cannot
see is that keeping node 1 also removes its predecessor from query 1. The saving of keeping a
node is the cost of the sub-DAG it subsumes, which is a function of the **set**.

## 5. What the enumeration covers

- **Decision space**: every subset `S ⊆ V` with `Σ s(v) ≤ B`, all `2^n` of them (`8` at
  `n = 3`, `16` at `n = 4`), each with the exact `C(S)`. The optimum is therefore exact — not
  a sample, not a heuristic, not a bound.
- **Instance space**: `PROTOCOL.md` §5 — `n ∈ {3,4}`, `|E| ≤ 3`, `s ≡ 1`, `c ≤ 3`,
  `h ≤ c`, `m ∈ {0,1}`, `B ≤ 3`, `T ≤ 3`, every node used by some query. The search is
  lexicographic in `(n, |E|, B, T, c, h, m, topology, W)`.
- **Not covered**: `n > 4`; sizes other than 1; `c > 3`; `T > 3`; the eviction and
  working-set variants (`MODEL.md` §5.3–§5.4, which are hard for known reasons, not
  enumerated here). The minimality claim is **relative to this key order and this space**.

## 6. Census: how often each screened rule is optimal

200,000 covered instances at `n = 3` (cap reached, `exhausted: false` in the evidence).

| rule | instances where `cost = OPT` | fraction |
| --- | --- | --- |
| `knapsack` (exact per-item) | 161,368 | **80.68 %** |
| `density` (greedy per-item) | 161,368 | 80.68 % |
| `roots` | 115,351 | 57.68 % |
| `belady` | 102,019 | 51.01 % |
| `lru` | 98,707 | 49.35 % |
| `all` | 72,248 | 36.12 % |
| `never` | 13,932 | 6.97 % |

Two readings, both needed. The exact per-item knapsack is a **good** rule — optimal on four
instances in five — so "established algorithms are bad" is false as a blanket statement. It
is **strictly wrong on 19.32 %** of the space, and §7 shows the error is unbounded in
magnitude. LRU is optimal about half the time; Belady, the offline-optimal paging rule, is
optimal barely more often, because its exchange argument needs a fault to cost one item,
while here a fault costs a whole sub-DAG.

**Structural probe.** `815,088` diminishing-return triples `(S ⊂ T, v ∉ T)` were checked
over the same instances; the saving function `g(S) = C(∅) − C(S)` had **0 violations** of
`g(S∪{v}) − g(S) ≥ g(T∪{v}) − g(T)`. That is evidence for submodularity on this space, not a
proof (see §10).

## 7. Unbounded gap for the per-item class

Family `F(k,T)`: leaves `l_1..l_k`, root `r` with `pred(r) = {l_1..l_k}`; all `c = h = 1`,
`s = 1`, `m = 0`, `B = 1`; workload `r` repeated `T` times.

- `OPT = T`: keep the root, every query pays `h(r) = 1`.
- No-store: `T(k+1)`.
- Every `u(v) = (c(v) − h(v))·uses(v) − m(v) = 0`, so **every rule that admits a node only
  when `u(v) > 0` admits nothing** and pays `T(k+1)`.
- Ratio `T(k+1)/T = k+1`, **unbounded in `k`**.

Verified by exact enumeration for every `k ≤ 8`, `T ≤ 8` (`evidence/results.json.family`):
`OPT = T` and `no_store = T(k+1)` on all 64 rows, ratio `k+1` exactly. The field
`closed_form_opt` in the evidence file records a mis-derived value `k+T`; the correct closed
form is `OPT = T`, which every row confirms. `roots`, `lru` and `belady` are **optimal** on
this family, so the unbounded gap is against the per-item class only, and that must be said
wherever the number is quoted.

## 8. Bounds

For an instance `I`:

| bound | statement | valid |
| --- | --- | --- |
| `UB1` | `C(∅)` — feasible set | always |
| `UB2` | `min` over the seven screened policies — each is a feasible set | always |
| `EXACT` | exhaustive enumeration over all admissible sets | only for small `n` |
| `LB1` | `max_t min_{S admissible} [E(r_t,S) + Σ_{v∈S} m(v)]` | always: the total dominates one query |
| `LB2` | `C(∅) − FK(Δ)` with `Δ_v = C(∅) − C({v})` and `FK` the fractional knapsack on `Δ/s` | **if `g` is submodular** (checked, not proved) |

Measured on the two witnesses:

| instance | `OPT` | `LB1` | `LB2` | `UB2` | `OPT/LB1` | `OPT/LB2` | `UB2/OPT` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| primary (§3) | 2 | 0 | 2 | 3 | unbounded | 1.00 | 1.50 |
| strict (§4) | 4 | 2 | 4 | 5 | 2.00 | 1.00 | 1.25 |

`LB1` is weak, and it collapses on the primary witness (`LB1 = 0`): it charges nothing for a
write that is shared across queries, and nothing for a hit when `h = 0`. `LB2` is tight on both witnesses, but it rests on submodularity, which is verified
here only by exhausting a finite space. **No constant-factor approximation for the composite
problem survived the screen.** The 4-approximation for general caching (Bar-Noy et al. 2001)
does not transfer, because it treats items as unrelated, and here an item's value depends on
which other items are kept. If `g` is submodular **and** `m ≡ 0` (so `g` is also monotone),
the classical `(1−1/e)` bound for monotone submodular maximisation under a knapsack constraint
applies (Sviridenko, *Oper. Res. Lett.* 32(1):41–43, 2004). With `m > 0`, monotonicity fails,
so that bound does not apply either.

## 9. Complexity: in `P` or hard

| variant | result | source of the reduction |
| --- | --- | --- |
| one target, tree closure | exact in `O(|E|·B²)` by min-plus knapsack over the DAG (`MODEL.md` §5.1) | mine; the recursion is the standard tree knapsack |
| static, disjoint closures | **exactly 0/1 knapsack** ⇒ weakly NP-hard (`MODEL.md` §5.2) | Karp's reduction is known; the instantiation is mine |
| static, overlapping closures | weakly NP-hard; **approximability open here** (§10) | — |
| eviction between queries | **strongly NP-hard**, no FPTAS (`MODEL.md` §5.3) | Chrobak et al. 2012; the mapping to this model is mine |
| working set, no recomputation | **PSPACE-complete** (`MODEL.md` §5.4) | Gilbert–Lengauer–Tarjan 1980; the mapping is the identity |
| working set, cost version | **PSPACE-complete** trade-off | Demaine–Liu, SPAA 2018 |
| closest published relative | DAG reversal with a memory bound and a cost bound is NP-complete | Naumann, *J. Discrete Algorithms* 7(4), 2009 |

So the problem is **not** in polynomial time in general, and the hardness is not new: it is
inherited from knapsack, from general caching, and from pebbling. What is new in this study
is only the explicit composition and the two witnesses.

## 10. What I could not settle

1. **Submodularity of `g`.** 0 violations in 815,088 checks; no proof. If it holds, `LB2` and
   (with `m ≡ 0`) the `(1−1/e)` guarantee apply; if it fails somewhere outside the space, both
   are void.
2. **Approximability of the static overlapping case.** No guarantee better than the trivial
   ones was found, and no strong hardness either: the static model contains knapsack only
   weakly, so an FPTAS is not excluded by that reduction alone. Whether a PTAS exists is open
   here.
3. **Whether any of this survives on real workloads.** That needs an implemented selector,
   a real DAG and measured `c`, `h`, `m` — exactly what this work order forbids.
4. **The frequency of separation against the strongest screened rule** is 19.32 % on 200,000
   synthetic instances of at most 3 nodes. I cannot say what it is for a real build graph.
5. **No instance shows an unbounded gap against the whole screened set.** The family of §7 is
   unbounded only against the per-item class; `roots`, `lru` and `belady` are optimal there.

## 11. Prohibited claims

No runtime, speedup or throughput claim is made or supported by this document. No claim is
made about tracejit's engine, its admission rule or its performance. No claim is made that
any screened system is deficient: all seven are online by design and none claims optimality.
No claim is made that the found instances occur in practice.

## 12. Reproduction

```sh
python3 research/tj-cache-001/enumerate.py --out research/tj-cache-001/evidence
python3 research/tj-cache-001/enumerate_strict.py --out research/tj-cache-001/evidence
```

Both are deterministic, standard-library only, and finish in about 25 s and 2 s here.
`evidence/results.json` and `evidence/results-strict.json` are the committed outputs.
