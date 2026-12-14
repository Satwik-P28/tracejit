# TJ-CACHE-001 decision

## Decision: REVISE

The owner's question — *can budget-constrained materialisation choose what to keep so that
total execution plus reuse cost is lower than established caching and recomputation
algorithms achieve, under a fixed storage budget?* — has a two-part answer, and the parts
point in different directions.

**The optimality half is answered: yes, and only by deciding on sets.** An explicit
3-node instance (§4 of `REPORT.md`) has `OPT = 4` where every one of the seven screened
comparators pays 5 or more, and the exact per-item knapsack strictly prefers a set with a
*better* per-item score that still costs more. On the family of §7 the gap against the whole
per-item class is `k+1`, unbounded. So "can it be lower" is yes.

**The practical half cannot be answered here, and is not answered by the mathematics.** The
advantage exists only for set-aware selection; set-aware exact selection contains 0/1
knapsack (weakly NP-hard), its eviction variant is strongly NP-hard (Chrobak et al. 2012),
and its working-set feasibility question is PSPACE-complete (Gilbert–Lengauer–Tarjan 1980).
The remaining claim — that an *implementable* selector wins on *real* workloads — is a
runtime claim about a reviewed candidate, which this work order forbids and which no number
in this record supports.

So the question is **REVISE**d as follows, and this is the successor work order I would
defend:

> **Does a set-aware selector that (a) computes the exact single-query cost by the
> `O(|E|·B²)` DAG knapsack of `MODEL.md` §5.1, and (b) couples queries by the marginal
> greedy of §8, keep its advantage over exact per-item knapsack on a real build graph, at a
> per-decision cost of at most `X`?**

That question needs an implementation and a measurement. It is not this session.

## Why not another label

| label | why not |
| --- | --- |
| **BLOCKED** | Nothing was blocked. The base is pinned, the protocol is frozen in `8a19ead` before every run, both enumerations ran, and the evidence is committed |
| **KILL** | The evidence does not kill the question: a separating instance exists, the per-item class has an unbounded gap, and the strongest screened rule is strictly wrong on 19.32 % of 200,000 instances |
| **DEVELOP** | No polynomial selector attaining or approximating `OPT` within a stated factor was found. The only exact selectors are exhaustive or pseudopolynomial, and no approximation guarantee survives the screen |
| **READY_FOR_INDEPENDENT_REVIEW** | The mathematics here is not the whole question. Approximability of the static overlapping case (§10.2) is open, and the practical claim needs a runtime study. Sending this for review as a finished answer would overstate it |

## Gate table (fixed in `PROTOCOL.md` §2)

| gate | required | measured | status |
| --- | --- | --- | --- |
| H1: optimal set contains a node with `u(v) ≤ 0` | 1 instance | 1 (A-1, `u = [1,0,1]`, `v = 1`) | pass |
| H2: every comparator strictly worse than `OPT` | 1 instance | 2 (primary at index 12,529; A-1 at index 39,097) | pass |
| H3: unbounded per-item ratio | grows in `k` | `k+1`, exact for `k ≤ 8`, `T ≤ 8`; analytic for all `k` | pass |
| Primary witness exhibits H1 | — | **no** (tie in `u`; disclosed before A-1) | recorded, superseded by A-1 |
| Protocol frozen before any enumerated run | yes | `8a19ead` predates both evidence files | pass |
| Amendment frozen before its own run | yes | `298215a` predates `results-strict.json` | pass |
| Product code, default, guard changed | none | none | pass |
| Runtime measured or claimed | none | none | pass |
| Spend | zero | zero | pass |

## Protocol status

**Amended-protocol study.** The primary search ran under the frozen protocol. A-1 was added
after the primary result was read, with its four predicates fixed before its own run, and the
primary result is kept and reported beside it. No frozen value in `PROTOCOL.md` §1–§10 was
edited. The primary enumerator's missing early exit is disclosed in `REPORT.md` §3 and
changed no outcome.

## What an independent reviewer should check first

1. `MODEL.md` Lemma 1 and §5.1–§5.4: whether the four variants and the four hardness
   mappings are stated correctly, and whether the tree DP is claimed only where it is exact.
2. The comparator definitions in `PROTOCOL.md` §4 and `enumerate.py`: whether any of the
   seven is weaker than the family it stands for. This is the weakest link in the study, and
   `REPORT.md` §10.5 says so.
3. The §4 witness by hand: four admissible sets, costs 4, 5, 5, 6.
4. Whether `REPORT.md` §8's `LB2` should be stated at all, given that it rests on an
   unproved submodularity.

## Resources

| | |
| --- | --- |
| Enumerated instances | 2,000,000 (primary stage 3, cap) + 39,097 (A-1) + 200,000 (census) |
| Subset evaluations | ≈ 17.9 M |
| Wall time of the two runs | ≈ 21 s and ≈ 2 s, both in this workspace |
| Files created | 10, all under `research/tj-cache-001/`; plus one section of `PROJECT_STATE.md` |
| Disk added | under 200 KB |
