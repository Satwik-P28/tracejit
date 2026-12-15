# TJ-CACHE-001 decision

## Decision: REVISE

The owner's question — *can budget-constrained materialisation choose what to keep so that
total execution plus reuse cost is lower than established caching and recomputation
algorithms achieve, under a fixed storage budget?* — has a two-part answer, and the parts
point in different directions.

**The optimality half is answered: yes, but only under a charged store, and the gap is
small.** With the fill charged — the ordinary reading, adopted as amendment A-2 — both
revision-1 witnesses stop separating (`REPORT.md` §4): the strict one becomes `{1}:7,
{0}:7, {2}:6, ∅:6`, so its optimum is `∅` and `never` attains it. The "minimal separating
instance" claim for those two instances is **withdrawn**.

A charged-model witness does exist. On a 3-node DAG with one edge `1→2`, `c = [1,2,1]`,
`h = m = 0`, `B = 1`, `W = [2,2,0]`, `OPT = 4` where `never`, `all`, `roots`, `lru` and
`belady` pay 7 and the exact per-item rule pays 5; the per-item knapsack strictly prefers a
set with a **larger** `Σu'` (2 against 1), so no tie-break recovers the optimum. A second
witness has `u'(v) = 0` for the node the optimum keeps (`REPORT.md` §5). The gap against
per-item rules that admit a node only when its charged value `u'(v)` is positive is unbounded,
with ratio `T(k+1)/(T+k+1)`, i.e. about `k/2` at `T = k`. Rules that also admit a node with
`u'(v) ≤ 0` are not covered by that proof.

**The practical half cannot be answered here.** Set-aware exact selection contains 0/1
knapsack on edgeless instances (weakly NP-hard), its eviction variant is strongly NP-hard
(Chrobak et al. 2012), and its working-set feasibility question is PSPACE-complete
(Gilbert–Lengauer–Tarjan 1980). The remaining claim — that an *implementable* selector wins
on *real* workloads — is a runtime claim about a reviewed candidate, which this work order
forbids and which no number in this record supports.

So the question is **REVISE**d as follows, and this is the successor work order I would
defend:

> **Does a set-aware selector that (a) computes the exact single-query cost of a fixed set by
> the tree DP of `MODEL.md` §5.1 (corrected: the stored branch pays the closure fill; stated
> for `T = 1` only), and (b) couples queries by a marginal greedy over the fill, keep its
> advantage over exact per-item knapsack on a real build graph, at a per-decision cost of at
> most `X`?**

That question needs an implementation and a measurement. It is not this session.

## Why not another label

| label | why not |
| --- | --- |
| **BLOCKED** | Nothing was blocked. The base is pinned, three protocol freezes predate their runs (`8a19ead`, `298215a`, `ec1e118`), both enumerations ran, and the evidence is committed |
| **KILL** | The evidence does not kill the question: charged separating instances exist, positive-value per-item rules have an unbounded gap, and the exact per-item rule is wrong on 39.07 % of the densest census stratum (measured under the coded `E`; that stratum is the diamond, `MODEL.md` Lemma 1) |
| **DEVELOP** | No polynomial selector attaining or approximating `OPT` within a stated factor was found. The only exact selectors are exhaustive or pseudopolynomial, the tree DP is exact for one query only, and no approximation guarantee survives the screen |
| **READY_FOR_INDEPENDENT_REVIEW** | Not this label: the review at `da1f3ce` found seven blockers, all fixed here, and this head has not been reviewed. Approximability of the static case with edges is open, and the practical claim needs a runtime study |

## Gate table

Fixed in `PROTOCOL.md` §11 A-2 **before** the charged run. `u'(v) = (c(v)−h(v))·uses(v) − c(v) − m(v)`.

| gate | required | measured | status |
| --- | --- | --- | --- |
| Q1 every comparator strictly worse than `OPT` | 1 instance | 2 (pass A at declared-order index 45,396; pass B at 45,504) | pass |
| Q2 optimum unique | 1 instance | yes in both | pass |
| Q3 `Σu'` of the per-item knapsack set strictly larger than of the optimum | 1 instance | `2 > 1` (pass A), `1 > 0` (pass B) | pass |
| Q4 a node with `u'(v) ≤ 0` inside the optimum | 1 instance | 1 (pass B, `u'(2) = 0`) | pass |
| H1–H3 of the frozen protocol (`C₁`) | as recorded | met at `298215a`; both witnesses now labelled `C₁` and **not** claimed to separate under `C` | recorded, superseded |
| H3 unbounded per-item ratio | grows in `k` | corrected to `T(k+1)/(T+k+1)` for rules that admit a node only when `u'(v) > 0`; exact for `k ≤ 8`, `T ≤ 8`; analytic for all `k` | pass, formula and class narrowed; `PROTOCOL.md` §2 H3 superseded in `REPORT.md` §12.3 |
| Protocol frozen before every enumerated run | yes | `8a19ead`, `298215a` and `ec1e118` each predate the evidence their run wrote | pass |
| Declared key order implemented | yes | `enumerate_charged.py` nests `n, |E|, B, T, c, h, m, topology, W` in that order | pass |
| Census composition declared | yes | four strata, 50,000 each, all capped; the budget split reported (184,992 at `B = 1`, 15,008 at `B = 2`, `B = 3` never sampled); two further design defects disclosed in `REPORT.md` §6.4–§6.5 | pass, with limits |
| Product code, default, guard changed | none | none | pass |
| Runtime measured or claimed | none | **none is claimed now.** Revision 1 recorded wall times against its own protocol; A-2 removed them and records the correction | corrected |
| Spend | zero | zero | pass |

## Protocol status

**Amended-protocol study, twice amended.** The primary search ran under the frozen protocol.
A-1 was added after the primary result was read. A-2 was added after the independent review
found that the objective never charged a materialised node's own compute; it changes the
model, the comparators' per-item estimate, the search order and the census design, and it was
frozen at `ec1e118` before the charged run. No value in `PROTOCOL.md` §1–§10 was edited; each
amendment is a new section. The revision-1 evidence stays in the tree, unchanged and labelled
`C₁`. The primary enumerator's missing early exit is still disclosed (`REPORT.md` §4).

## What an independent reviewer should check first

1. The charged cost in `enumerate_charged.py::total` against the words of `MODEL.md` §2: is
   "fill `closure(S)` once, discard the scratch, then serve each query from `S` alone" what
   the code does, and is it the ordinary reading?
2. The collapse in `REPORT.md` §4: four costs per instance, recomputed by hand.
3. The two charged witnesses in §5: every admissible set, and that the per-item score
   ordering really contradicts the cost ordering.
4. The census in §6, including the two defects it discloses: the edgeless stratum is
   degenerate by construction, and every sampled instance has `B = 1`.
5. That no claim of separation is still attached to either `C₁` witness.
6. The corrected recursion in `MODEL.md` §5.1 against the charged objective: the stored
   branch pays `fill(v)`, and review rv100's chain (`c = 1,1`, `h = m = 0`, `B = 1`, `T = 1`,
   `W = [1]`) returns 2, the cost of every admissible set, not 1.
7. `MODEL.md` Lemma 1 against the diamond `0→1, 0→2, 1→2`: `E = 4` where the least cost is 3,
   and with `h(0) = 5`, `S = {0}`, `E = 12` where the least cost is 7. With `S = {1}` and
   `h = [0,5,0]` the two agree at 7, because the walk stops at `1`, so out-degree ≤ 1 is
   sufficient for equality and not necessary (rv102). The lemma claims a bound plus the exact
   case, not the least cost.

## Resources

| | |
| --- | --- |
| Instances actually evaluated | 542,526 — 12,529 (v1 primary, up to the find) + 39,097 (A-1) + 200,000 (v1 census) + 45,396 (A-2 pass A) + 45,504 (A-2 pass B) + 200,000 (A-2 census) |
| Set costs | about 2.2–4.3 M, because each instance has 4–8 admissible subsets. Revision 1's "≈ 17.9 M subset evaluations" was wrong: it multiplied the *examined* count by 8.95, and most of those instances were never costed |
| Wall time | **not reported**. No timing is measured or claimed anywhere in this record |
| Files | 12 under `research/tj-cache-001/`, plus one section of `PROJECT_STATE.md` |
| Round | revision 2 answered review rv99 (seven blockers); the final fix round answers review rv100 (draft PR #103, D1–D3). No number changed in that round |
| Disk added | under 220 KB |
