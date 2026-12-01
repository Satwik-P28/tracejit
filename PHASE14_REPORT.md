# TraceJIT Phase 14 — semantic computational reuse, first bounded campaign

One campaign, three certificate families, 14,640 correctness trials and 1,920 held-out session
queries. The central question — *when can a previously computed result remain valid after its inputs
change?* — has a precise answer for each family, and the economic answer is mostly **no**:

> Certificate-based reuse is sound and cheap to verify, but it only pays when a *maintained
> structure* is expensive or unavailable. For shortest paths it loses to incremental repair by an
> order of magnitude; for top-k it is a wash against a maintained index; for maximum flow it wins by
> 6.5–8.9× at the sizes tested, on synthetic data only.

Nothing here is merged, released or pushed.

---

## A. Verified repository state

| Ref | Full hash | Note |
| --- | --- | --- |
| `main` | `abc3198edb25bc624a8473f97219535380b8e3f6` | |
| `fix/public-hidden-channels` | `ec607ab986c4ce5ec6cdc07cf8e73f85acaa2d3d` | |
| `research/immutable-generations` | `f6b846238480be567e9900aeff851d97677a82a0` | predates the corrective semantics; not merged |
| `v0.3.0-beta.1` | `9f07f7b1bad12fdd15691290b69033feff64ed23` | published tag |
| Phase 11 | `1a8449750eab83d6cb1a0f3a16f612044338acaa` | |
| Phase 12 corrective | `799a335a1a0cf4895c6119083b8c2fe9c7c88c96` | parent `ec607ab` |
| Phase 12 research | `d6a92cd5fd044561c3ed740fc68257b484680749` | parent `1a84497` — **not** built on the corrective commit |
| Phase 13 integration | `15ff7c38f0cde17767ec1e8e0131ce31e32d2171` | `799a335` + merge `36a85f7` + repair `c103b58` + research `7c1543e` |
| Phase 13 corrective | `5fedfbd` | `799a335` + the termination/directory repair only |

The working tree was clean before this campaign; no earlier semantic-reuse experiment existed in the
repository (no `research/` directory, no Dijkstra or certificate code). The 12,000-mutation
shortest-path experiment reported to the principal investigator is **not present in this
repository**, so it could not be reproduced from artifacts — only re-derived independently, which is
what this campaign did. The engine is untouched by this campaign.

## B. Existing findings and evidence status

| Finding | Status |
| --- | --- |
| Signal-terminated children reported as shell success | reproduced in Phase 13 and repaired (`PHASE13_REPORT.md` §B) |
| Directory guard compared uninitialised padding; reuse collapsed above ~850 entries | reproduced from the Phase 12 fixture and repaired |
| 23-case directory matrix, 0 incorrect hits | reproduced |
| Declared-input caching beats traced reuse | Phase 12, unchanged |
| Multi-predecessor certificates recover reuse a single tree loses | **reproduced independently**: 38 of 874 valid cases (4.3 %), certificate size 1.19 preds/vertex |
| Runtime entropy narrows eligibility | Phase 13 census, unchanged |
| The validate-to-restore race exists | measured (13/20 stale hits) |

The full ledger with evidence levels is `research/STATE.md`; the claims ledger is
`research/CLAIMS.md`.

## C. Correctness defects: status

| Defect | Status |
| --- | --- |
| Signal termination mapped to 0 | **closed** (typed `Termination`, 128+signal, never reused) |
| Directory padding comparison | **closed** (kernel-initialised prefix + returned length) |
| Validate-to-restore race | **open by design**, documented; 13/20 concurrent insertions produced stale hits |
| Raw-padding-reading programs | **outside contract**, justified: 12/12 distinct native digests over one unchanged directory |
| Zero-weight shortest paths | **refused** by the certificate (Lemma 1 needs strict decrease); measured, not silently accepted |
| `--admission` default | unchanged: ordinary execution never replays |

No engine change was needed for the reuse research, and none was made.

## D. Mathematical formulation

State `X` (graph, capacities, scores), computation `F`, result `Y`, certificate `C = (Y, W)` with
witness `W`, verifier `V`. The reuse rule is

```
accept(X', C)  ⇔  V(X', C) = true
```

with the obligation `V(X', C) ⇒ Y ∈ F(X')` under a stated contract. Four guarantees are kept
separate and are **not** unified in the prototypes:

1. **Exact input equality** — not used here (that is a conventional cache).
2. **Dependency-closure reuse** — Phase 12/13 territory.
3. **Semantic result reuse** — this campaign: `V` proves `Y` is still a valid result for `X'`.
4. **Approximate reuse** — not attempted; no error bound was claimed anywhere.

Result-identity distinctions are respected: the shortest-path certificate proves the *distance
vector*; the flow certificate proves the *stored flow is optimal*, not that it equals some canonical
recomputation; the top-k certificate proves the *ordered list* is unchanged.

Cost model used for the economics (§13):

```
E[cost per query] = p·H + (1−p)(N + M) + U,   B amortised over the session
```

with `N` recomputation, `H` verification, `M` overhead after a failed verification, `U` maintenance,
`B` construction, `p` survival probability. The model is fitted on pilot distributions and evaluated
on held-out seeds; it is never presented as predictive beyond that.

## E. Lemmas

All in `research/FORMAL_RESULTS.md`, with proofs and assumptions.

| Lemma | Content |
| --- | --- |
| 1 | Distances + tight predecessors certify exact shortest paths (positive weights). |
| 2 | Change-local verification is *equivalent* to full verification, cost `O(|Δ|)`. |
| 3 | Valid certificates over a fixed distance vector form a join-semilattice; **no meet** (two-tree counterexample). |
| 4 | Certificate selection is **not** a coverage problem: survival depends only on `|P(v)|`, so budget allocation is separable and greedy is optimal. |
| 5 | Feasible flow + equal-capacity cut certifies optimality (integer capacities). |
| 6 | Change-local flow verification is sound, incomplete only on cut-arc capacity changes; an `O(E)` refresh is complete. |
| 7 | Among min cuts, the one minimising expected invalidation is found by a min cut with change-probability weights (structural remark, not measured). |
| 8 | Sorted top-k + boundary + floor bound is sound and change-locally complete. |

## F. Counterexamples and unsupported assumptions

| # | Broken statement | Consequence |
| --- | --- | --- |
| C1 | Zero-weight edges satisfy the certificate conditions | strictly decreasing walk fails; such graphs are **refused** (Pass D) |
| C2 | Intersection of valid certificates is valid | no meet; the poset is not a lattice |
| C3 | "A kept id may move while its key stays ≤ the old boundary" | rejected a valid reuse (`[0,0,0,2,2]`, id 4: 2→1); replaced by the `floor_lb` rule — 35 false invalidations → 1 |
| C4 | "A warm-started flow is maximum" | an infeasible start produced 29/160 wrong values; baseline now falls back to a full solve |
| C5 | "Semantic reuse beats incremental repair" | contradicted for shortest paths (10.7× slower) |

## G. Application feasibility matrix

See `research/APPLICATION_MATRIX.md`. Summary: A (shortest paths) and G (top-k) reached Stage 5 with
authentic revisions; C (max flow) reached Stage 4, synthetic only; B/E/F/H/I/J/K/L were rejected at
Stage 0 or blocked by absent solvers/datasets, with the reason recorded for each.

## H. Repeated experimental results

All numbers regenerate from `research/prototypes/`. Oracles are independent: Dijkstra for paths,
Dinic cross-checked against Edmonds–Karp and brute-force min cut on 400 graphs (0 mismatches), and a
full sort for top-k.

| Pass | Trials | Incorrect accepts (delta) | Incorrect accepts (refresh) | Notes |
| --- | --- | --- | --- | --- |
| A exhaustive (all 243 small instances/family × single-arc mutations) | 9,700 | 0 | 0 | includes zero-weight refusal |
| B randomised, 6 seeds | 3,600 | 0 | 0 | mixed mutation kinds |
| C distributional, 6 graph families / 3 score distributions | 1,320 | 0 | 0 | survival detail by distribution |
| D adversarial, 20 handcrafted cases | 20 | 0 | 0 | 19/20 match the stated expectation; the 20th is the zero-weight refusal |
| **Total** | **14,640** | **0** | **0** | |

False invalidations (result still valid, certificate refused):

| Family / verifier | Valid cases | Refused | Rate |
| --- | --- | --- | --- |
| SP multi, delta | 2,148 | 0 | 0 % |
| SP single-tree, delta | 874 | 38 | 4.3 % |
| Flow, delta | 2,584 | 189 | 7.3 % |
| Flow, refresh | 2,584 | 0 | 0 % |
| Top-k, delta | 1,634 | 1 | 0.06 % |
| Top-k, refresh | 1,634 | 0 | 0 % |

The flow gap is structural: any capacity change on a *cut* arc moves `c(S)` away from the unchanged
`value(f)`, so the stored dual witness is invalidated even when the optimum is unchanged. The `O(E)`
refresh recovers all of them at 8–20× the verification cost (0.582 ms vs 0.043 ms per query in
sessions).

## I. Competitive baselines

All baselines are implemented and verified sound against the oracle before being used; two earlier
versions were wrong and are recorded (`research/FAILURES.md`).

| Baseline | Correctness | Cost |
| --- | --- | --- |
| Full recomputation (Dijkstra / Dinic / sort) | oracle | 0.38 / 0.38–2.1 / 24.8 ms at the session sizes |
| Tight-descendant incremental SSSP | 0/4,000 wrong | 0.017 ms per query |
| Feasible-flow warm start | 0/500 wrong | 0.278 ms per query |
| Maintained top-k index | 0 wrong | 0.034 ms per query (0.002 ms microbenchmark) |
| `O(E)` certificate refresh | 0 wrong | 0.582 / 2.84 ms |

Not implemented, and therefore not claimed against: dynamic max-flow algorithms, dynamic MST,
link-cut trees, interval/Bayesian certificate maintenance, incremental SAT.

## J. End-to-end economics (held-out)

8 sessions × 20 queries per arm, seeds disjoint from every development seed. Served results are
checked against the oracle **outside** the timed region.

| Family | Policy | Hit rate | Median ms/query | Incorrect |
| --- | --- | --- | --- | --- |
| SP (n=400) | certificate (delta) | 0.644 | 0.1785 | 0 |
| SP | refresh | 0.656 | 0.4833 | 0 |
| SP | **incremental repair** | — | **0.0167** | 0 |
| SP | recompute | — | 0.4560 | 0 |
| Flow (n≈62) | **certificate (delta)** | **0.938** | **0.0429** | 0 |
| Flow | refresh | 0.969 | 0.5820 | 0 |
| Flow | warm start | — | 0.2783 | 0 |
| Flow | recompute | — | 0.3829 | 0 |
| Top-k (n=20,000) | **certificate (delta)** | **1.000** | **0.0104** | 0 |
| Top-k | refresh | 1.000 | 2.8420 | 0 |
| Top-k | maintained index | — | 0.0338 | 0 |
| Top-k | recompute | — | 24.7585 | 0 |

Stationary model on pilot distributions: S P 2.56×, flow 5.34×, top-k 1.66× against recomputation;
the model is descriptive, not predictive, and the sessions above are the primary evidence.

**Crossover.** The break-even survival probability is `p* = (N − H)/(N + M − H)`, which is 0.998 for
shortest paths, 0.957 for flow and 0.9998 for top-k at these sizes. **[Corrected in Phase 15 §W:
this formula is wrong; it returns the complement of the threshold, and the conclusions drawn from it
below are superseded.]** Because the flow hit rate (0.938)
is the only one that clears its threshold with margin, flow is the only family where the mechanism is
economically defensible. For top-k the threshold is met only because `N` is enormous (24.8 ms) and
mutations are 1–2 ids out of 20,000; the maintained index still does the job 3.2× faster than the
certificate at that scale and 5× faster in the microbenchmark.

**Pareto frontier.** For each family the frontier is: `recompute` (always correct, expensive),
`refresh` (always correct for feasible flows, `O(E)`), `delta` (cheapest, incomplete), and the
dynamic structure (cheapest where it exists). No point dominates another across all families.

## K. Authentic evidence

`research/evidence/authentic.json`, generated by `python3 research/prototypes/authentic.py`.

* **Top-k file ranking** across four chronological revision pairs of this repository
  (`9f07f7b → 1a84497 → 799a335 → abc3198 → HEAD`, 1,341–1,423 files, 21–103 changed files per
  pair): three pairs accepted with the result unchanged, the fourth **correctly refused** because the
  top-10 did change. 0 incorrect accepts.
* **Shortest paths on the commit DAG** (309–313 commits, 2–11 new edges per pair): all four pairs
  accepted, every old distance preserved. This is authentic but **weak** evidence: the history is
  append-only, so reuse is trivially valid and the certificate adds nothing over computing the new
  commits.
* **Maximum flow**: blocked. The repository has no capacity-revision dataset, and no synthetic data
  is relabelled as authentic.

## L. Negative results

1. **Incremental repair dominates shortest-path certificates** (10.7× end-to-end). The certificate's
   verification is ~200× cheaper than the repair, but the 36 % miss rate forces full recomputation
   often enough to lose.
2. **Certificate selection has no combinatorial structure** here (Lemma 4): the anticipated
   set-cover/hitting-set formulation does not exist, so the sophisticated selection machinery is not
   justified.
3. **No lattice**: the certificate order is a join-semilattice without meets (Lemma 3), so
   "combining certificates by intersection" is unsound.
4. **Top-k is not a robust win**: measured 3.2× faster than my index in sessions, 1.8× slower in the
   microbenchmark. The sign depends on index quality, which is disclosed rather than tuned away.
5. **Static certificate reuse does not need TraceJIT**: all three mechanisms work without tracing,
   generations or the engine. The value, if any, is a library-level optimisation, not a
   tracing-engine feature.

## M. Originality assessment

Nothing implemented is a new algorithm. Certifying algorithms, weak duality and selection bounds are
standard; the incremental baselines are implementations of published dynamic algorithms. The
campaign's contributions are characterisations:

* equivalence of change-local and full verification for three certificate families, with proofs;
* a measured economic comparison that **falsifies** the hypothesis that semantic reuse generally
  beats incremental maintenance;
* two negative structural results (no meet; no coverage).

Presented as a paper, the honest framing is "when certified reuse does *not* pay", which is a useful
but modest contribution.

## N. Formal verification opportunities

Blocked in this environment: no Lean 4, TLA+, Alloy or Z3, and no network. The tractable targets, in
order of value:

1. Lemma 2 in Lean 4 (change-local equivalence) — small, self-contained, high value.
2. Lemma 3's counterexample as a machine-checked non-theorem.
3. A TLA+ model of publication consistency and cache-refusal (engine-level, from Phase 13), which
   needs no new mathematics.

Substitute evidence used here: exhaustive enumeration of all 243 small instances per family (9,700
trials) plus 4,940 randomised/adversarial trials. That is bounded verification, not proof, and is
labelled as such everywhere.

## O. Proposed architecture changes

**None are justified by this campaign.** The mechanisms are library-level; integrating them into the
engine would add a second correctness contract to a system whose current contract (syscall-mediated
exact replay) is already hard to enforce. Two small, defensible changes if the direction continues:

1. Add an explicit reuse-class tag to any future result (`Exact | Closure | Semantic | Approximate`)
   so a semantic result can never be confused with byte-identical replay. This is a disclosure
   requirement, not a feature.
2. Keep semantic verification out of the engine until a family wins against a strong baseline on
   authentic data (flow is the only candidate, and it needs a Rust solver comparison first).

## P. Updated scorecard

43 / 100, detailed in `research/WORLD_CLASS_SCORECARD.md`. Strongest: correctness evidence (7/10).
Weakest: research maturity (2/10) and originality (3/10). Performance is 3/10 because two of three
families lose to their baselines.

## Q. Commits and artifacts

| Item | Path |
| --- | --- |
| Prototypes | `research/prototypes/tjreuse/model.py`, `campaign.py`, `authentic.py`, `verify_oracles.py` |
| Evidence | `research/evidence/` (`pass_A–D.jsonl`, `summary.json`, `scaling.json`, `economics.json`, `holdout.json`, `authentic.json`) |
| Scientific memory | `research/STATE.md`, `HYPOTHESES.json`, `EXPERIMENTS.jsonl`, `CLAIMS.md`, `LITERATURE.md`, `FAILURES.md`, `APPLICATION_MATRIX.md`, `FORMAL_RESULTS.md`, `WORLD_CLASS_SCORECARD.md` |
| Engine | unchanged at `15ff7c3` |

The campaign is committed on a dedicated research branch; the corrective branches and `main` are
untouched, and nothing is pushed, merged, tagged or published.

## R. Reproduction

```bash
python3 research/prototypes/verify_oracles.py                     # oracle independence: 0/400
python3 research/prototypes/campaign.py passes  --out research/evidence   # 14,640 trials
python3 research/prototypes/campaign.py scaling --out research/evidence
python3 research/prototypes/campaign.py economics --out research/evidence
python3 research/prototypes/campaign.py holdout --out research/evidence   # 1,920 queries
python3 research/prototypes/authentic.py                          # real revisions
```

Requirements: Python 3.12, standard library only, and a git checkout of this repository for the
authentic pass. Seeds are hard-coded; no network, no dependency installation.

## S. Computational resources consumed

* Wall time: about 3.5 h including implementation, six full campaign runs and two baseline repairs.
* Lightweight correctness trials: 14,640 campaign + 4,500 baseline probes + 400 oracle checks ≈ 19,500
  (limit 30,000).
* Measured invocations: 1,920 holdout queries + ~600 scaling medians ≈ 2,500 (limit 12,000).
* Peak memory: well under 1 GiB; evidence on disk 1.1 MB.
* No engine build was required; the engine gates from Phase 13 stand unchanged at `15ff7c3`.

## T. Unresolved reviewer objections

1. **"Your strongest competitors are your own implementations."** True. Incremental repair, warm
   start and the maintained index are mine, and two of them were initially wrong. No external
   solver, dynamic-flow library or interval library was available; every such comparison is marked
   blocked.
2. **"Python timing at these sizes says nothing."** True for absolute numbers; the ratios are the
   claim, and the flow ratio in particular depends on Dinic's setup-dominated cost. This is the
   weakest part of the positive result.
3. **"Zero incorrect accepts proves nothing."** Accepted; no probabilistic claim is made. The
   exhaustive pass covers *all* small instances and *all* single-arc mutations, which is stronger
   than sampling but not a proof.
4. **"Authentic evidence is thin."** One ranking workload and an append-only commit DAG. Max flow has
   none.
5. **"The economic model is fitted to the same data it explains."** The holdout sessions do not use
   development seeds, but the model parameters come from pilot distributions; the model is reported as
   descriptive.
6. **"Certificates here are a library optimisation, not a research system."** Agreed; §O says so.

## U. Five strongest remaining hypotheses

1. **H1.** On augmentation-dominated max-flow instances (capacities ≥ 10⁴, n ≥ 2,000), certificate
   reuse beats a feasible warm start by ≥ 5× while remaining exact. *Test:* Rust prototype vs a C
   solver at those sizes.
2. **H2.** For workloads where the maintained structure costs `Ω(log n)` per changed element but
   verification is `O(|Δ|)`, certificates dominate; top-k at n ≥ 10⁶ with ≤ 10 changes per query is
   the cleanest instance. *Test:* memory-resident index vs certificate at 10⁶–10⁷ elements.
3. **H3.** The 7.3 % flow false-invalidation rate is recoverable at `o(E)` cost by maintaining a
   *spanning set of min cuts* rather than one cut. *Test:* maintain two or three cuts and check the
   union; measure survival recovery vs cost.
4. **H4.** Bursty, correlated mutations (a changed vertex taints all its incident edges) restore
   combinatorial structure to certificate selection, making it a genuine coverage problem.
   *Test:* prove the reduction under a vertex-taint model, then measure whether greedy beats uniform
   selection.
5. **H5.** Semantic reuse is useful primarily inside multi-stage workflows where the *result* is
   expensive and the *state* is cheap to inspect (e.g. a solver's optimal basis across parameter
   sweeps). *Test:* one authentic multi-stage pipeline, with a solver warm start as the baseline.

## V. Single next highest-information campaign

**H1/H3 on maximum flow.** It is the only family where the mechanism currently wins, it has a clear
structural reason to win (Dinic's warm start cannot cheaply repair infeasibility, and dual witnesses
are `O(E)` to refresh), and it can be falsified in one experiment:

1. Implement flow certificates and both baselines in Rust against a C max-flow solver.
2. Use augmentation-dominated instances (large capacities, layered networks, n = 2,000–20,000).
3. Add the multi-cut maintenance idea (H3) and measure survival recovery per unit cost.
4. If the certificate does not beat the warm start by ≥ 3× on held-out instances, close the semantic
   reuse direction for optimisation problems and report the negative result.

That experiment decides whether the framework has a defensible positive case at all.

---

## W. Phase 15 correction (supersedes §J's crossover paragraph)

With `M = H + N`, the quantity `(N − H)/(M − H)` equals `1 − H/N`, not a break-even probability. The
model's own cost is `p·H + (1−p)(H+N) = H + (1−p)N`, so the certificate beats recomputation iff
`p > H/N`, which is **0.043** for flow, 0.0019 for shortest paths and 0.00015 for top-k. The reported
values were the probabilities at which the certificate would *stop* winning, read as probabilities it
needed. The apparent contradiction between a 0.938 hit rate and a 0.957 threshold was therefore an
inversion, not an inconsistency.

Two secondary modelling errors are quantified in `research/evidence15/economics_audit.json`: the pilot
population (n=82, single-arc mutations) differed from the holdout (n=60, session mutations), and the
model charged one construction over 20 queries while the holdout timing excluded the initial solve.
Together they account for a 2.1× over-prediction.

The corrected conclusion is narrower and different: **recomputation is the wrong fallback.** The
Phase 15 campaign shows that verifying and then falling back to a *warm start* beats the warm start by
3.9× and recomputation by 51×, because the threshold against a warm start is `H/W ≈ 0.005`. The
Phase 14 statement that flow is "the only economically defensible family" is withdrawn; what survives
is that a certificate must be composed with the strongest available fallback, and that shortest paths
still lose because their clean incremental repair is cheaper than any fallback.
