# TJ-CACHE-001 — budgeted materialisation in an execution DAG

Revision 2 of this record, after the independent review at `da1f3ce` (blob `2001d159…`,
sha256 `dd0f4818…`, draft PR #100). Every blocker in that review is answered where it
belongs; §12 is the point-by-point response. Amendment A-2 (`ec1e118`) changed the model
before the new run: the store is now charged, and it was not in revision 1.

This record has four fix rounds. The **second** review (rv100, draft PR #103, ACCEPT WITH
CHANGES, three blockers) re-ran the frozen enumerator to a byte-identical results file and
recomputed the numbers with its own implementation, so no number changed: a derivation and
three claims did. §12.2 answers it. The **third** review (rv101, draft PR #105, ACCEPT WITH
CHANGES, three blockers) reproduced the corrected recursion on 885,804 instances with 0
mismatches and found that Lemma 1 was false on a diamond; §12.3 answers it, and no measured
number changed there either. The **fourth** review (rv102, PR #106, ACCEPT WITH CHANGES, one
blocker) showed that "`E = L` exactly when out-degree ≤ 1" is a false biconditional, though the
bound and the implication hold; §12.4 answers it, and again no number moved.

## Decision: REVISE

The owner's question: *can budget-constrained materialisation choose what to keep so that
total execution plus reuse cost is lower than established caching and recomputation
algorithms achieve, under a fixed storage budget?*

**Yes, but the gap is smaller than revision 1 reported, and it does not come from the
mechanism revision 1 named.** With the store charged — the ordinary reading, and the one
adopted here — every witness of revision 1 stops separating (B5, §4). A charged-model
witness does exist: on a 3-node, one-edge DAG with budget 1 and 3 queries, `OPT = 4` where
`never`, `all`, `roots`, `lru` and `belady` pay 7 and the exact per-item rule pays 5 (§5).
A second witness has a zero-valued node inside the optimum (§5.2). Against per-item rules that
admit a node only when its charged per-item value is positive, the gap is still unbounded, but
the ratio is `T(k+1)/(T+k+1)`, about half of what revision 1 printed, and it needs
`k ≥ 2, T ≥ 2` (§7). Rules that also admit a non-positive node are not covered by that proof.

The question still needs REVISE, for the same reason as before: the optimality half is
answered and the practical half is a runtime claim about an implemented selector, which this
work order forbids. §10 lists what is still not settled.

| | |
| --- | --- |
| Base | `main` `8d9077009672c159029c2bf7d90165c063492e80` |
| Branch | `freebuff/a6878335a9a57324c87b56d4` |
| Freeze commit (revision 1) | `8a19eadf4b98d42234f3951ebd8a3aff7807df71` |
| Amendment A-1 freeze | `298215a29eb8d38016652b85684e457e3164d474` |
| Amendment A-2 freeze (charged model) | `ec1e118589b2707ae5041aa31dbfae994ca7d1e2` |
| Protocol sha256 at freeze / after A-1 | `3b3cf19c…` / `b788fb8f…` |
| Protocol sha256 after A-2 | `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420` |
| `MODEL.md` sha256 after A-2 (revision 2) | `82e3ed047f71940fa8b90c2c5bb4d1f678de736473e99ce87be53a30f8ba820e` |
| `enumerate_charged.py` sha256 | `1a023bb15a652f4b1929a44df65648fa666b95829e58f2cf2d8cd1dc3495de16` |
| Product code | not modified |
| Candidate | none implemented. The only code is a cost oracle, comparators and searches |
| Runtime | **not measured and not claimed**. Revision 1 recorded wall times against its own protocol; they are removed and the gate row is corrected (§12, B6) |
| Spend | zero. Synthetic integer instances, no network, no dataset |

## 1. Formal statement

Full statement: `MODEL.md` revision 2. The paragraph that matters:

- **Input** `(D, W, B)`: a finite DAG `D = (V,E)`; `s(v)` bytes; `c(v)` compute cost;
  `h(v)` reuse cost; `m(v)` write cost; budget `B`; workload `W = (r₁,…,r_T)` of known
  targets.
- **Decision**: `S ⊆ V` with `Σ_{v∈S} s(v) ≤ B`.
- **Objective (charged, primary)**:
  `C(S) = Σ_{v∈closure(S)} c(v) + Σ_{v∈S} m(v) + Σ_t E(r_t,S)`, with
  `E(r,S) = f(r)`, `f(v) = h(v)` if `v ∈ S` else `c(v) + Σ_{p∈pred(v)} f(p)`.
  Reading: the store starts empty, one fill pass computes `closure(S)` and writes `S`, its
  scratch is discarded, and each query then serves from `S` alone. `E` pays a node that lies
  on two paths to the target once per path, so it is an upper bound on the least cost, and
  equal to it iff every node the walk from the target visits more than once costs zero there
  (`MODEL.md` Lemma 1). Both witnesses and the family are in the equality case; the `|E| = 3`
  census stratum is not uniformly (§6.1).
- **Objective (revision 1, documented variant)**: `C₁(S) = Σ_{v∈S} m(v) + Σ_t E(r_t,S)`.
  It never charges a materialised node's own compute, i.e. the store is pre-populated. The
  frozen v1 evidence is labelled with this variant.
- **Complexity measure**: `|V| + |E| + T` with `s,c,h,m,B` in binary; parameters `n`, `T`, `B`.
- **Given by the system**: `D`, `s`, `h`, `m`, `e`, `B`, and a per-node `c`. **Modelled**:
  the charged fill; a fine-grained `c` (a measured command time must be decomposed first);
  additive scalar costs; submodularity of the saving (unproved, and no longer used); a
  known static workload; a set rather than a schedule; exact reuse; no invalidation.
  `MODEL.md` §6 names all nine and §7 fixes the scope: this is the fine-grained model, not
  whole-command reuse.

## 2. Prior-art outcome

Full screen with URLs: `PRIOR_ART.md`. Corrected after the review: the treewidth/pathwidth
example, the Venue for the 4-approximation, the page-size attribution, and the
Bodlaender–Gilbert–Hafsteinsson–Kloks record.

**Build caches.** ccache (mtime LRU), sccache (in-process LRU), Bazel (mtime-age and size
GC; no eviction before 7.4), BuildXL (LRU + TTL per store), Firebuild (unusable-first, then
recency, 20 % under a soft limit), Nix (reachability GC; binary-cache retention is the
operator's policy), Buck2/DICE (memory-pressure LRU over paged values). All seven are
**online** and **none claims optimality**.

**Recomputation and checkpointing.** Exact on chains: Revolve (Griewank 1992), optimality by
Grimm–Pottier–Rostaing-Schmidt 1996, two storage levels by Aupy–Herrmann–Hovland–Robert
(SISC 2016). Hard on DAGs: call-tree reversal (Naumann 2008) and DAG reversal under a memory
and cost bound (Naumann, *J. Discrete Algorithms* 2009) are NP-complete; practice uses MILP
(Checkmate, MLSys 2020; Moccasin, ICML 2023) with no worst-case guarantee.

**Pebbling and space.** Register sufficiency is NP-complete (Sethi 1975, GJ [PO1]); the black
pebble game is PSPACE-complete for in-degree ≤ 2 (Gilbert–Lengauer–Tarjan 1980); black-white
is PSPACE-complete for unbounded fan-in (Hertel–Pitassi 2010); the red-blue trade-off is
PSPACE-complete (Demaine–Liu, SPAA 2018). Pathwidth equals the pebble demand **minimised over
orientations** (Bodlaender, TCS 1998), so it is not the pebble demand of a given DAG.

**Offline caching.** Belady MIN, with the optimality proof of Mattson et al. (1970), is
optimal for equal-size pages with unit fetch cost. Weighted caching with unit sizes is
polynomial offline. **Variable-size caching is strongly NP-hard offline**: Chrobak,
Woeginger, Makino, Xu, *Algorithmica* 63(4), 2012, whose proof needs pages larger than half
the cache, strengthened to page sizes `{1,2,3}` by Folwarczný–Sgall, *Algorithmica* 79(2),
2017. Best known offline ratio 4: Bar-Noy, Bar-Yehuda, Freund, Naor, Schieber, "A unified
approach to approximating resource allocation and scheduling", *J. ACM* 48(5):1069–1090,
2001. No FPTAS, because the problem is strongly NP-hard.

**Four premises of the work order that the screen did not support**, with the correction the
review forced:

1. Bounded treewidth does not bound the pebbling number, and bounded pathwidth does not
   either. The refutation is the complete binary tree `T_h`: `tw(T_h) = 1` while
   `Peb(T_h) = h+2` is unbounded. Revision 1 also wrote `pw = 1`, which is **false**:
   `pw(T_h) = ⌈h/2⌉` (B7).
2. There is no "Bodlaender–Gilbert" pebbling paper. Their joint paper is the
   treewidth/pathwidth approximation: *J. Algorithms* 18(2):238–255, 1995 (the WG'91
   abstract is a preliminary version).
3. Black-white PSPACE is Hertel–Pitassi, not Gilbert–Lengauer–Tarjan, and it needs unbounded
   fan-in; the 1980 black game is the in-degree ≤ 2 result.
4. No "Fiat–Rosen 2012 caching with recomputation" paper exists. The real Fiat–Rosen record
   is SODA 1997, an online access-graph heuristic.

**What is left open** is the composite: budgeted selection over a general DAG with a known
workload, where the value of keeping a result is a function of the set. General caching has no
DAG coupling; checkpointing has no cross-query persistence and no reuse cost; pebbling is
feasibility; build caches are online.

## 3. What revision 1 claimed, and what holds

Revision 1 reported two separating instances and an 80.68 % census. With the store charged
(§4), the two instances stop separating, and the census number changes shape (§6). What
survives is the existence of separating instances under the charged model (§5), the
unbounded gap against positive-value per-item rules with a smaller ratio (§7), and the
exactness of the per-instance optimum, which is unaffected because it never depended on the
objective's form.

## 4. Revision 1's witnesses under the charged model (B5)

Both revision-1 witnesses are 3-node, one-edge instances with budget 1 and `W = [0,1,2]`.
The v1 costs are the committed ones; the charged costs are computed by
`enumerate_charged.py`, whose v1 branch reproduces the committed per-set `C₁` costs for both
instances (`v1_witnesses_under_v2`, field `cost_v1_by_set`: 4, 5, 5, 6 for the strict witness
and 2, 3, 4, 5 for the primary one). The same file records
`reproduces_committed_v1: false` for the strict witness, and that is correct as well: the
field compares **comparator costs**, and the restated `density` and `knapsack` rules return 6
where the committed file records 5, because they use the charged `u'`, which is `[-1,-1,0]` on
that instance (§12.2, note 2).

**Strict witness** (`c=[2,1,1]`, `h=[1,0,0]`, `m=[1,1,0]`):

| `S` | `C₁` (v1) | `C` (charged) |
| --- | --- | --- |
| `{1}` | 4 (**OPT**) | 7 |
| `{0}` | 5 | 7 |
| `{2}` | 5 | 6 |
| `∅` | 6 | **6 (OPT)** |

The charged optimum is `∅` or `{2}`, both 6, and `never` attains it. **The separation is
gone.** The reviewer's numbers (7, 7, 6, 6) are exactly right.

**Primary witness** (`c=[1,2,1]`, `h=[0,0,0]`, `m=[0,0,0]`):

| `S` | `C₁` (v1) | `C` (charged) |
| --- | --- | --- |
| `{1}` | 2 (**OPT**) | 5 |
| `{0}` | 3 | **4 (OPT)** |
| `{2}` | 4 | 5 |
| `∅` | 5 | 5 |

The charged optimum is `{0}` at 4, and four comparators (`all`, `roots`, `density`,
`knapsack`) find it. **That separation is gone too.**

So revision 1's headline — a 1.25 gap on the strict witness and a 1.5 gap on the primary one
— **rests on an assumption that revision 1 did not state**, and does not survive the
ordinary reading. The "smallest separating instance" claim for either witness is
**withdrawn**. The witnesses are kept in the record only as the demonstration of what the
uncharged reading buys, and both are labelled `C₁`.

## 5. Charged-model witnesses (amendment A-2)

A-2 fixed four predicates before its run: `Q1` every comparator strictly worse than `OPT`,
`Q2` unique optimum, `Q3` the exact per-item knapsack set has a **strictly larger** charged
per-item score `Σu'` than the optimum, so no tie-break in the per-item class recovers it,
and `Q4` the optimum contains a node with `u'(v) ≤ 0`. `u'(v) = (c(v)−h(v))·uses(v) − c(v) − m(v)`.
The search implements the declared key order `(n, |E|, B, T, c, h, m, topology, W)` by loop
nesting (B4), so the claims below are "first in that order", not "smallest".

**5.1 Pass A (`Q1∧Q2∧Q3`).** First in the declared order at index **45,396** (45,396
instances examined, no cap reached).

| | |
| --- | --- |
| DAG | `n = 3`, one edge `1 → 2`. Node 0 is isolated |
| costs | `c = [1,2,1]`, `h = [0,0,0]`, `m = [0,0,0]`, `s = [1,1,1]` |
| budget, workload | `B = 1`, `W = [2,2,0]` |
| uses | `[1,2,2]` |
| `u'` | `[0,2,1]` |

All admissible sets, exactly:

| `S` | `C(S)` | `Σu'` | |
| --- | --- | --- | --- |
| `{2}` | **4** | 1 | **OPT**, unique |
| `{1}` | 5 | 2 | the per-item maximum |
| `{0}` | 7 | 0 | |
| `∅` | 7 | 0 | `never` |

`C({2}) = fill(closure{1,2}) + 2·h(2) + c(0) = 3 + 0 + 1 = 4`. Comparators: `all` 7,
`roots` 7, `lru` 7, `belady` 7, `density` 5, `knapsack` 5, `never` 7. The best comparator
pays 5, `Σu'({1}) = 2 > 1 = Σu'({2})`, so **Q1, Q2 and Q3 hold**; the gap is `5/4 = 1.25`.

The mechanism is not the one revision 1 described. Here every item has a positive per-item
score; the per-item rule is wrong because it prices the *root's* coverage of its cheap
ancestor at zero, so it prefers a mid-DAG node with a higher own score.

**5.2 Pass B (`+Q4`).** First at index **45,504**, the next cost variant of the same shape:
`m = [0,1,1]`, everything else as §5.1. `u' = [0,1,0]`.

| `S` | `C(S)` | `Σu'` | |
| --- | --- | --- | --- |
| `{2}` | **5** | 0 | **OPT**, unique; `u'(2) = 0` |
| `{1}` | 6 | 1 | the per-item maximum |
| `{0}` | 7 | 0 | |
| `∅` | 7 | 0 | |

`Q1`–`Q4` all hold. The optimum contains a node whose **own** per-item score is zero; only
its sub-DAG makes it worth keeping. Gap `6/5 = 1.20`. So the charged model **does** admit the
"H1 shape" that revision 1 sought, at a smaller gap.

**5.3 What the search covers.** Every admissible subset is costed exactly, so `OPT` is exact
per instance. The space is the frozen one: `n = 3`, `|E| ∈ {1,2,3}`, `B ∈ {1,2,3}`,
`T ∈ {2,3}`, `c ≤ 3`, `0 ≤ h ≤ c`, `m ∈ {0,1}`, `s ≡ 1`, every node used. **No `n = 4`
instance was examined**: stage 4 runs only if stage 3 finds nothing, and stage 3 did find
something (review finding, N8). Both witnesses sit at `|E| = 1`, `B = 1`, `T = 3`
(`W = [2,2,0]`). Revision 2 printed `T = 2` there; that was a slip in the text, and the search
space `T ∈ {2,3}` is unaffected (§12.2, note 1).

## 6. Census, by stratum (B3)

The revision-1 census was 104,976 edgeless instances plus 95,024 from the single edge set
`{0→1}`, with no `|E| ≥ 2` instance and the last block cut mid-way. A-2 replaced it with a
declared stratified sample: up to 50,000 covered instances per stratum `|E| = 0,1,2,3`, in the
declared order, charged objective. The budget loop is the outer one, so a stratum that fills
its cap early holds only the low budgets; §6.5 reports the split.

| stratum | instances | `knapsack` = `density` | `never` | `belady` | `lru` | `all` | `roots` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `\|E\| = 0` | 50,000 (capped) | 100.00 % | 100.00 % | 12.64 % | 12.71 % | 12.79 % | 12.79 % |
| `\|E\| = 1` | 50,000 (capped) | **98.35 %** | 88.51 % | 22.48 % | 22.48 % | 21.92 % | 23.18 % |
| `\|E\| = 2` | 50,000 (capped) | **84.58 %** | 49.16 % | 38.35 % | 38.35 % | 33.39 % | 54.15 % |
| `\|E\| = 3` | 50,000 (capped) | **60.93 %** | 13.09 % | 52.59 % | 52.59 % | 35.60 % | 55.77 % |

Three things this table can support, and one it cannot:

1. **Measured, with a caveat at the top point**: the per-item rule's error rate grows with the
   number of edges, from 1.65 % at `|E| = 1` to 39.07 % at `|E| = 3`. The `|E| = 3` stratum has
   one topology, the diamond `0→1, 0→2, 1→2`, and on that graph the coded query cost `E` pays
   a shared node once per path (`MODEL.md` Lemma 1): on the reviewer's instance `E = 4` against
   a least cost of 3. So the 39.07 % is measured under an over-charging cost on some sets, and
   the rise cannot be attributed to the DAG alone — part of it may come from the cost
   definition. It is not over-charging on every set of that graph: with `S = {1}` and
   `h = [0,5,0]` the walk stops at `1`, node `0` is paid once, and `E = L = 7` (review rv102,
   L1). So the percentages of that stratum are statements about the coded `E`, and statements
   about the least cost only on the sets where the walk duplicates no payment. The strata
   `|E| ≤ 2` contain no node with two paths to a target (the only out-degree-2 topology there,
   `0→1, 0→2`, has incomparable successors), so there `E` is the least cost and the three
   lower points are statements about it.
2. **Supported**: `density` and `knapsack` are the same measurement (identical counts in
   every stratum), because `s ≡ 1`. The screen has **six** distinct rules, not seven
   (review finding, N5); `PROTOCOL.md` §10's "seven" is corrected by A-2.
3. **Supported**: the edgeless identity of `MODEL.md` §5.2 holds exactly — 245,024 set-cost
   checks over the 50,000 edgeless instances, **0 violations** — so the weak-hardness
   sub-case is real, not asserted.
4. **Not supported, and stated as a defect of the design**: the `|E| = 0` stratum is
   degenerate. `covers_all` plus edgeless closures force every node to appear exactly once
   across the workload, so every `u'(v) ≤ 0` and `never` is optimal by construction. Its
   100 % is not evidence about anything except the identity it was used to check. The same
   criticism applies to the revision-1 census's edgeless half, which supplied the 80.68 %.
5. Also disclosed, and corrected after rv100 D3: the edgeless stratum is **not** all at
   `B = 1`. It holds 34,992 instances at `B = 1` and 15,008 at `B = 2`, which the committed
   245,024 set-cost checks already imply: with `n = 3`, `B = 1` admits 4 sets and `B = 2`
   admits 7, and `4·34,992 + 7·15,008 = 245,024`. The other three strata are entirely at
   `B = 1`, because each cap is reached inside its first budget block, and `B = 3` is never
   sampled. So the three strata with edges say nothing about `B ≥ 2`, and the edgeless one
   says only what its degenerate construction allows. A better design would stratify on
   `(|E|, B)` jointly; that is a limitation of this study, not a result.

**Submodularity: withdrawn.** A-2 restricted the diminishing-return probe to `|E| ≥ 1` for
the reason the review gave (on edgeless instances the saving is modular, so those checks were
equalities by construction, N10). The probe then found **no admissible triple at all**: with
`s ≡ 1` and `B = 1`, no `S ⊂ T` has both `S∪{v}` and `T∪{v}` admissible, so the count is
**0 checks, 0 violations**. The 815,088 checks of revision 1 are therefore not evidence, and
`LB2` is **withdrawn** (§8). This is a null result, and it is reported as one.

## 7. Unbounded gap for positive-value per-item rules, charged

Family `F(k,T)`: leaves `l₁..l_k`, root `r` with `pred(r) = {l₁..l_k}`; `c = h = 1`, `s = 1`,
`m = 0`, `B = 1`; workload `r` repeated `T` times.

- `u'(v) = (1−1)·T − 1 − 0 = −1` for **every** node, so every rule that admits a node only
  when `u'(v) > 0` admits nothing and pays `T(k+1)`.
- Keeping the root costs the fill (`k+1`) plus `T` hits: `T + k + 1`.
- For `k ≥ 2` and `T ≥ 2`, `T + k + 1 < T(k+1)`, so the ratio is `T(k+1)/(T+k+1) > 1`.
  With `T = k` it is `k(k+1)/(2k+1) ≈ k/2`, **unbounded**.
- At `T = 1` the fill never pays and `OPT = k+1` (no store); at `k = 1, T = 2` the ratio is
  exactly 1. Revision 1's closed form `OPT = T` and ratio `k+1` were wrong for the charged
  model; the evidence file `closed_form_opt` field is `T+k+1` and its 8 mismatches are exactly
  the `T = 1` rows.

Verified by exact enumeration for every `k ≤ 8`, `T ≤ 8` (64 rows): `OPT = T+k+1` and
`no_store = T(k+1)` for every `T ≥ 2`, and `roots`, `lru`, `belady` all attain `OPT` on every
row. So the unbounded gap is **against rules that admit a node only when `u'(v) > 0`**, and the
claim must be quoted that way. The proof says nothing about a rule that would also admit a
node with `u'(v) ≤ 0`: such a rule can keep the root and attain `OPT` on this family, so no
gap is claimed against it.

## 8. Bounds

| bound | statement | valid |
| --- | --- | --- |
| `UB1` | `C(∅)` — a feasible set | always |
| `UB2` | `min` over the six distinct screened rules — each a feasible set | always |
| `EXACT` | every admissible set, enumerated | `n = 3` instances only; no `n = 4` instance was examined |
| `LB1` | `max_t min_{S admissible} [E(r_t,S) + Σ_{v∈S} m(v)]` | always: the total dominates one query |
| `LB2` | `C(∅) − FK(Δ)` | **withdrawn**: it needed submodularity, which is now unbacked (§6) |

Measured under the charged objective (every value recomputed from the instance, not quoted):

| instance | `OPT` | `LB1` | `UB2` | `OPT/LB1` | `UB2/OPT` |
| --- | --- | --- | --- | --- | --- |
| pass A (§5.1) | 4 | **0** | 5 | undefined | 1.25 |
| pass B (§5.2) | 5 | **1** | 6 | 5.00 | 1.20 |
| `F(8,8)` (§7) | 17 | **1** | 17 | 17.0 | 1.00 |

`LB1` is very weak, and worse here than in revision 1: on pass A one query can be served at
zero cost by a set that stores its own target, so the bound is 0 and carries nothing. It
charges nothing shared, nothing for the fill, and nothing for the queries after the cheapest
one. Only `UB2` is informative, and it is what §5 reports as the gap. No constant-factor
approximation for the composite survived the screen: the 4-approximation for general caching
(Bar-Noy et al., *J. ACM* 48(5), 2001) treats items as unrelated, and here an item's value
depends on which other items are kept.

## 9. Complexity: in `P` or hard

| variant | result | source |
| --- | --- | --- |
| one target, tree closure, **`T = 1`** | exact `O((|V|+|E|)·B²)` (`MODEL.md` §5.1); the stored branch pays the closure fill | mine; standard tree knapsack |
| one target, tree closure, `T ≥ 2` | **not** covered by that DP: the fill is shared, so the state must be a set | — |
| static, **edgeless** | exactly 0/1 knapsack with values `u'` (`MODEL.md` §5.2) ⇒ weakly NP-hard | Karp's reduction is known; the instantiation is mine |
| static, any edge | the additive identity is **not** a theorem: for every DAG with an edge some instance breaks it, and some edge instances satisfy it; no per-item reduction follows (`MODEL.md` §5.2) | — |
| eviction between queries | strongly NP-hard, no FPTAS | Chrobak et al. 2012, mapping mine; sizes `{1,2,3}` from Folwarczný–Sgall 2017 |
| working set, no recomputation | PSPACE-complete | Gilbert–Lengauer–Tarjan 1980; mapping is the identity |
| working set, cost version | PSPACE-complete trade-off | Demaine–Liu, SPAA 2018 |
| closest published relative | DAG reversal with a memory bound and a cost bound is NP-complete | Naumann, *J. Discrete Algorithms* 7(4), 2009 |

Revision 1's §5.1 (`OPT = min(K(r,B), h(r))`) and §5.2 (an additive chain identity) were both
wrong as printed. §5.1 of `MODEL.md` now charges `c(r) + m(r) + h(r)` **and** the whole
closure fill `fill(v)` in the materialised branch, and checks `s(r) ≤ B`. The second of those
terms was still missing in revision 2: that branch charged the stored node alone, so it paid
nothing for its predecessors and returned 1 on a chain where every admissible set costs 2
(review rv100, D1). §5.2 is restricted to edgeless instances, and the counterexample is a
two-query chain whose identity error is exactly `c(0)` (review findings B1 and rv100 D2). The
`O((|V|+|E|)·B²)` claim holds for one query only.

## 10. What I could not settle

1. **Approximability of the static case with edges.** No guarantee better than the trivial
   ones, and no strong hardness either: the reduction gives only weak hardness, through the
   edgeless sub-case. Whether a PTAS exists is open here.
2. **Submodularity of `g`.** No evidence now (§6). Both `LB2` and the `(1−1/e)` bound that
   would follow (Sviridenko 2004, for monotone submodular under a knapsack constraint) are
   unavailable until someone proves it.
3. **Whether any of this survives on a real build graph.** That needs an implemented
   selector, a real DAG and measured costs — what this order forbids.
4. **Why the per-item rule's error rate rises with `|E|`** (1.65 % → 39.07 %). The trend is
   measured under the coded `E`, and its top stratum is the diamond, where `E` over-charges a
   shared node on some sets and equals the least cost on others (`MODEL.md` Lemma 1), so the
   rise is not a clean statement about set-dependence on either reading. I have no model for
   it.
5. **`B ≥ 2` and `n = 4`.** Not sampled by the census and not searched, so nothing here is a
   statement about them.
6. **No instance shows an unbounded gap against the whole screened set.** `roots`, `lru` and
   `belady` are optimal on the family; the unbounded gap is against positive-value per-item
   rules only.

## 11. Prohibited claims

No runtime, speedup or throughput claim is made or supported. No claim is made about
tracejit's engine, admission rule or performance. No screened system is said to be deficient:
all seven are online by design and none claims optimality. No found instance is claimed to
occur in practice. No claim is made that revision 1's witnesses are wrong as recomputed —
they are correct under `C₁` and are labelled as such; what was wrong was not naming the
assumption that made them work.

## 12. Response to review rv99

| id | response |
| --- | --- |
| **B5** charged fill | Fixed before the new run. `MODEL.md` revision 2 makes the charged objective primary, revision 1's objective is kept as the labelled `C₁` variant, and `§6.1` names the assumption. Both v1 witnesses **collapse** under the charged reading (§4) and the "smallest separating instance" claim for them is **withdrawn**. Two charged witnesses are found and enumerated exactly (§5). The `k+1` family survives with a smaller, corrected ratio (§7). |
| **B1** saving identity | Fixed. §5.2 is restricted to edgeless instances, where the identity is proved and then checked on 245,024 set costs with 0 violations. With an edge the identity is not an identity: a two-query chain breaks it by exactly `c(0)` (§5.2). Revision 2's one-query example was mis-computed and is corrected by rv100 D2. The weak-hardness claim is re-stated as coming from the edgeless sub-case only, and the §9 row is corrected. On the review's own chain under `C₁` the `{0}` saving is 1, which the formula matches, and `{1}` is 3 against 1. |
| **B2** tree DP | Fixed, then **superseded by rv100 D1**. The standalone `h(r)` term is removed, the materialised branch checks `s(r) ≤ B`, and the review's counterexample returns 1. But that branch also owed its predecessors' fill: the corrected recursion is in `MODEL.md` §5.1 and §12.2. The `O((|V|+|E|)·B²)` claim is limited to `T = 1`. |
| **B3** census | Fixed. Stratified by `|E|` with 50,000 per stratum, all four strata present, composition reported, and two further design defects disclosed (§6.4–§6.5): the edgeless stratum is degenerate by construction, and the sample is almost entirely at `B = 1` — 184,992 of the 200,000; the 15,008 at `B = 2` are all edgeless, and `B = 3` is never sampled (corrected after rv100 D3). The 80.68 % headline is replaced by the per-stratum table. |
| **B4** key order | Fixed. `enumerate_charged.py` nests its loops in the declared order and reports the position in that order. The claims are "first in the declared order", not "smallest". The v1 indices 12,529 and 39,097 are no longer used for any minimality claim. |
| **B6** timing | Fixed. Every wall time is removed from `REPORT.md`, `README.md` and `decision.md`; the gate row is corrected; A-2 §11.8 records the contradiction and the removal. No timing is claimed anywhere. |
| **B7** pathwidth | Fixed. The refutation now rests on `tw(T_h) = 1` alone, and the false `pw = 1` is replaced by `pw(T_h) = ⌈h/2⌉`. |

Notes: N1 (the `e` term is not a constant offset) and N2 (the Lemma 1 wording) and N3 (a
measured `c` must be decomposed) are fixed in `MODEL.md` §2, Lemma 1 and §6.2. N4 is fixed in
`MODEL.md` §6.4, with the `LB2` consequence reported in §6 and §8. N5 is fixed in §6.2 and
A-2 §11.7. N6 and N6b are fixed in `PRIOR_ART.md` §4 and §3. N1b is fixed in `MODEL.md` §5.3.
N7 is fixed by §5's wording. N8 is stated in §5.3. N9 is discharged by withdrawing `LB2`.
N10 is fixed and its null result reported (§6). N11 is corrected in `decision.md`'s resources.

## 12.2 Response to review rv100

The second review (draft PR #103, file `research/tj-cache-001/REVIEW-rv100.md`, which is not on
this branch) returned ACCEPT WITH CHANGES with three blockers. It re-ran the frozen enumerator
to a byte-identical results file and recomputed the numbers with its own implementation. No
number changed here; a derivation and three claims did.

| id | response |
| --- | --- |
| **D1** tree DP | **Closed by correcting the recursion, not by withdrawing it.** The stored branch now pays `fill(v) = Σ_{closure(v)} c(u)` on top of `m(v) + h(v)`, so the stored node's predecessors are charged (`MODEL.md` §5.1). On the review's instance (chain `0→1`, `c = [1,1]`, `h = m = 0`, `s = [1,1]`, `B = 1`, `T = 1`, `W = [1]`, every admissible set costs 2) the old recursion returned 1, the cost of no set; the corrected one returns 2. The order is unchanged at `O((|V|+|E|)·B²)` time and `O(|V|·B)` space, plus `O(|V|+|E|)` for `fill`. §9's row and the successor question in `decision.md` are updated. |
| **D2** §5.2 counterexample | **Closed.** The printed instance was mis-computed: `C({1}) = 5 + 2 = 7`, not `3 + 2 = 5`, and `u = [-1,-2]`, not `1,1`. Recomputed, the identity **holds** on that one-query instance, so it is no longer offered as a counterexample. A two-query chain now carries the claim: on `0→1` with `W = [1,1]`, the identity's excess on `{1}` is exactly `c(0) ≥ 1`. The universal is stated as: every DAG with an edge has an instance that breaks it. The stale §6.4 sentence that said submodularity "is used for `LB2`" is replaced. |
| **D3** census budgets | **Closed.** "Every stratum holds only `B = 1`" was false. The edgeless stratum holds 34,992 instances at `B = 1` and 15,008 at `B = 2` (with `n = 3`, `B = 1` admits 4 sets and `B = 2` admits 7, and `4·34,992 + 7·15,008 = 245,024` set costs, the committed total). The three strata with edges are entirely at `B = 1`; `B = 3` is never sampled. No percentage moves. |

Wording narrowed as asked: the unbounded gap is claimed against per-item rules that admit a
node only when `u'(v) > 0`, not against the whole per-item class (§7, §10.6).

Two notes recorded, both correct in the review:

1. Both charged witnesses sit at `T = 3` (`W = [2,2,0]`), not `T = 2`. Revision 2's §5.3 said
   `T = 2`; that was a slip in the text, and the search space `T ∈ {2,3}` is unaffected.
2. `evidence/results-charged.json` records `reproduces_committed_v1: false` for the strict
   witness. The per-set `C₁` costs do match the committed file (4, 5, 5, 6), but the restated
   `density` and `knapsack` comparators return 6 where the committed file records 5, because
   they use the charged `u'`, which is `[-1,-1,0]` on that instance. §4 now says this.

Kept and not touched by this round: the `F(k,T)` result and its proof, both charged witnesses,
the census percentages, and every `LB1` value (0, 1, 1). No code, no protocol and no evidence
file changed, and the experiment was not re-run.

## 12.3 Response to review rv101, and one supersession

The third review (draft PR #105, file `research/tj-cache-001/REVIEW-rv101.md`, which is not on
this branch) returned ACCEPT WITH CHANGES with three blockers. It reproduced the corrected
recursion on 885,804 instances with 0 mismatches. No measured number changes in this round:
what changes is a lemma, two statements of a claim, and one supersession.

| id | response |
| --- | --- |
| **K1** Lemma 1 | **Closed by correcting the lemma, not the code.** `E` pays a node that lies on two paths to the target once per path, so it is an upper bound on the least cost of serving; the two agree when every node of the closure has out-degree ≤ 1 inside it, and the exact case is given in §12.4. `MODEL.md` Lemma 1 now states this, proves the bound and the equality case, and carries the reviewer's diamond (`E = 4` against 3; with `h(0) = 5` and `S = {0}`, 12 against 7). The census reading is corrected in §6.1: the `|E| = 3` stratum is that diamond, so its 39.07 % is measured under an over-charging cost and the trend is no longer attributed to the DAG alone. Every number stays as measured under the coded definition. |
| **K2** the universal | **Closed.** The universal negative survived in `MODEL.md` §5.2 and in §9's table, twelve lines from its own correction. Both now state the bounded form: the identity breaks on a family for every DAG with an edge, and it holds on some edge instances, so it reduces nothing in general. |
| **K3** `PROTOCOL.md` §2 H3 | **Closed by supersession in this record.** H3 claims an "unbounded gap for the per-item class" with ratio "best per-item rule / OPT". `PROTOCOL.md` stays byte-identical: it is a frozen file and is not edited after its run. What supersedes it: §7, where the ratio is `T(k+1)/(T+k+1)` and the gap is proved only for rules that admit a node only when `u'(v) > 0`; and A-2 §11.2, which replaced the v1 per-item value `u` by the charged `u'`. On the family the per-item rules `density` = `knapsack` (identical at unit size, A-2 §11.7) and `never` all pay `T(k+1)`, so H3's numerator is `T(k+1)` under the charged model. H3's class wording is therefore narrower in the record, and its v1 ratio is superseded. |

Nothing else moved: the `F(k,T)` result and its proof, both charged witnesses, the census
percentages and every `LB1` value are unchanged, and the enumerators and evidence files are
untouched.

## 12.4 Response to review rv102

The fourth review (PR #106, file `research/tj-cache-001/REVIEW-rv102.md`, which is not on this
branch) returned ACCEPT WITH CHANGES with one blocker, L1, at head `4887a1b`. It computed the
coded `E` and the least cost `L` on 67,136 triples — every DAG on `n ≤ 4`, `c ≡ 1`, `h ∈ {0,1}`,
every `S`, every target — and found no case with `E < L` and no case with out-degree ≤ 1 and
`E > L`. Its count of equality cases at a two-path node was wrong. The fifth review (PR #107,
file `research/tj-cache-001/REVIEW-rv103.md`, which is not on this branch) recomputed it in this
scope: with "two paths" defined as a node of out-degree ≥ 2 in the visited closure the count is
2,236, and with "two paths" defined as a node the walk visits twice it is 460. The 67,136 total
and both zero counts are unchanged. Text only; no study number moves.

| id | response |
| --- | --- |
| **L1** the biconditional | **Closed as text.** `MODEL.md` Lemma 1 no longer says `E = L` "exactly when" every node of the closure has out-degree ≤ 1. It keeps the bound `E ≥ L`, states `E = L` iff every node the walk visits more than once has zero cost (which can only be a stored node with `h(v) = 0`), and keeps out-degree ≤ 1 as a sufficient condition only. The reviewer's case is in the lemma: diamond `0→1, 0→2, 1→2`, `c = [1,1,1]`, `h = [0,5,0]`, `S = {1}`, target `2`, `E = L = 7`, because the walk stops at `1` and node `0` is paid once; with `S = {0}` and `h = 0`, `E = L = 2`. §2 of `MODEL.md` and §6.1 here no longer say the `|E| = 3` stratum speaks about the coded `E` only: some of its sets are in the equality case, so its percentages are the least cost on those sets and the coded `E` on the rest. `README.md`, `decision.md`, `PROJECT_STATE.md` and the PR body carry the same correction. |

Notes N1–N7 of the review are not blockers and are not changed in this round.

Nothing else moved: both charged witnesses, the family, the census percentages and every `LB1`
value are unchanged, and the enumerators and the three evidence files are untouched.

## 13. Reproduction

```sh
python3 research/tj-cache-001/enumerate.py --out research/tj-cache-001/evidence
python3 research/tj-cache-001/enumerate_strict.py --out research/tj-cache-001/evidence
python3 research/tj-cache-001/enumerate_charged.py --out research/tj-cache-001/evidence
```

Deterministic, standard library only. `evidence/results.json` and
`evidence/results-strict.json` are the revision-1 (`C₁`) outputs and are unchanged;
`evidence/results-charged.json` is the revision-2 output. No timing is reported.

**File hashes.** The authoritative check is `git show <sha>:<path> | sha256sum`. Values at
commit `b5c2440`, the one that first carried this revision:

| file | sha256 |
| --- | --- |
| `MODEL.md` | `82e3ed047f71940fa8b90c2c5bb4d1f678de736473e99ce87be53a30f8ba820e` |
| `PROTOCOL.md` | `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420` |
| `enumerate_charged.py` | `1a023bb15a652f4b1929a44df65648fa666b95829e58f2cf2d8cd1dc3495de16` |
| `evidence/results-charged.json` | `a5ccddc0c36576e1eba310778eb77f7aa628244f3fd9e617c57b27b822ce2607` |
| `evidence/results.json` (v1, unchanged) | `73248196a8056c36166715a5a1ad7cd832fe077d5150a59cb94184bd9a9b3aee` |
| `evidence/results-strict.json` (v1, unchanged) | `064765ca791c99bcc5a6d2fc7f5ace89cc96277b1bebfbc200e9cacb39f248d2` |
| `README.md` | `46b703335378e2224b76f8aba2c065c51a401237a0e99cfb46bab303a446bef7` |
| `decision.md` | `0ebe1d0627c75095a9da795f0a3dc688a953fc311fcd8a35d48bd7c88c721691` |
| `PRIOR_ART.md` | `e40b846ecb2bc9c430a02dbe799bb88c9d360f9af579641cd6508e96151d61b0` |
| `REPORT.md` | `5c94ac77b8ae763bc44e901baed3f79b428ebace624da4ee216c9a28e1d8ea46` **at `b5c2440`**; it changes again with this paragraph, which cannot quote itself |

Correction: the commit message of `b5c2440` quotes a **wrong** sha256 for this file
(`c62a0e4b…`). That value was written before the last edit and is not any version's hash.
The correct value at `b5c2440` is `5c94ac77…`, as in the table. The later commit that adds
this paragraph is a correction, not an amend: history is not rewritten.

**The rv100 fix round** (head `b81abb0`) changed five files and nothing else: `MODEL.md`,
`REPORT.md`, `README.md`, `decision.md` and `PROJECT_STATE.md`. No code, no protocol and no
evidence file changed, and the experiment was not re-run. Values at that head, by
`git show <sha>:<path> | sha256sum`:

| file | sha256 |
| --- | --- |
| `MODEL.md` | `6a6cda5e1287a3a821db09b95b8fe406453d6cf743313937cbbd7c05c81ddbc4` |
| `README.md` | `8d0e2020d5a08a3119a6875356b621782919cf839b1e223197119e517d5874ba` |
| `decision.md` | `93fd863e2da9231b344607edb2ff06c031f774d8db37efb0538ca15fc33bb2b4` |
| `PROJECT_STATE.md` | `31a59ceb4275066b7eadc52c50a89bb957bbf27eadc6d3be3b4a44833e8edc50` |
| `REPORT.md` | cannot quote itself; the head sha256 is in the commit message and the reply |

**The rv101 fix round** changed the same five files and nothing else, for Lemma 1, the two
statements of the identity claim, the census reading and the supersession note. `PROTOCOL.md`
stays byte-identical at `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420`: its
frozen `§2 H3` is unchanged, and §12.3 says exactly what supersedes it and why. Values at that
head:

| file | sha256 |
| --- | --- |
| `MODEL.md` | `4a3375c0df733515a1de0263e0102b5b6008be92cc8950f5efc8eff2c442c6c6` |
| `README.md` | `f5acadb42728ea272193767cc68970713fa4e8297d42e7019cdabe0b4298f908` |
| `decision.md` | `b2e66513bf364d9d3a7a1333f9216291847899c889c28762139401bc5f478608` |
| `PROJECT_STATE.md` | `640aa4dbd53480ce42c2114c58de160204a515492ea638fc4dfe7c60280859f6` |
| `REPORT.md` | cannot quote itself; the head sha256 is in the reply |

**The rv102 fix round** changed the same five files and nothing else, for the equality clause
of Lemma 1 and the two readings of the `|E| = 3` stratum. `PROTOCOL.md`, `enumerate_charged.py`
and the three evidence files are byte-identical to `4887a1b`. Values at this head:

| file | sha256 |
| --- | --- |
| `MODEL.md` | `42db9e459f392ee21f18cf15a82975eea05ea742eb0c51094d39da562479102b` |
| `README.md` | `949ee4fc30a41477d781a035cde426d9437c119794e63b8437a5e97558e94e75` |
| `decision.md` | `874797b5fe484ff2819380369e4875947d912a4305fb533d4683561714c11bee` |
| `PROJECT_STATE.md` | `2e97433c3305512d727d1223db170bce0bdcb333ba8cbe8c1afee09756364a99` |
| `REPORT.md` | cannot quote itself; the head sha256 is in the reply |

The first table stays as the record of `b5c2440`, the second as the record of `b81abb0` and
the third as the record of `4887a1b`. `PROTOCOL.md`, `enumerate_charged.py` and the three
evidence files are byte-identical at all four heads.
