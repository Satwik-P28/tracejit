# Failures, counterexamples and superseded work

Append-only. Unfavourable results are kept.

## F1 — Dynamic shortest-path baseline returned wrong distances (Phase 14)

First implementation re-expanded from the changed edge's tail and head. It cannot express a distance
*increase*, so after an edge deletion or weight increase it returned stale, too-small distances:
**28 of 160 holdout steps wrong**. Superseded by the tight-descendant cone reset
(`affected_region_recompute`), verified 0/4,000 wrong against Dijkstra. The wrong numbers were
discarded, not averaged in.

## F2 — Warm-started max flow returned a value that was not maximum (Phase 14)

`max_flow_warm_start` clamped flows when a capacity decreased and dropped flows on deleted arcs,
which breaks conservation; augmenting from an infeasible flow cannot recover. **29 of 160 holdout
steps wrong**. Repaired by testing feasibility first and falling back to a full solve. Verified
0/500 against Dinic.

## F3 — The mutation generator conflated insert with reweight (Phase 14)

`random_sp_delta` chose a random arc for "insert" without checking that it was absent; `Graph.add`
on an existing pair overwrites the weight, so an increase was labelled an insertion. That produced
the residual wrong results in F1's first probe (16/4,000) and would have miscounted mutation kinds in
Pass B. Fixed: inserts target absent arcs only, for both graphs and flow networks.

## F4 — First top-k change-local rule rejected a valid reuse (Phase 14)

Rule: "a kept id may move as long as its new key stays ≤ the old boundary". Counterexample:
scores `[0,0,0,2,2]`, k=2, result `[3,4]`; change id 4 from 2 to 1. The result is still the exact
top-2 (every non-kept score is 0), but the rule refused it. Diagnosis: checking against the old
boundary cannot distinguish "crossed a non-kept item" from "still above all of them". Replaced with
the `floor_lb` rule (Lemma 8), which accepts it and keeps soundness. The exhaustive pass then showed
0 false invalidations instead of 35.

## F5 — Uninitialised padding, Phase 13 (kept for the record)

The directory guard compared bytes the kernel never writes; reuse collapsed above ~850 entries. This
was a real engine defect, now repaired. Reported in `PHASE13_REPORT.md`.

## F6 — Negative result: incremental repair dominates shortest-path certificates

At every size tested the tight-descendant incremental repair is 10.7× faster end-to-end than the
certificate policy (0.017 ms vs 0.179 ms per query) with identical correctness. The certificate's
verification is 200× cheaper than the incremental repair, but the 35 % miss rate forces full
recomputation often enough to lose. This is the campaign's clearest negative result for the central
hypothesis.

## F7 — Negative result: certificate selection has no combinatorial structure here

The programme brief anticipated set cover / hitting set / submodular optimisation. Lemma 4 shows the
objective is separable in `|P(v)|`, so greedy budget allocation is optimal and no NP-hard instance
exists for these certificate types. Sophisticated selection machinery is not justified.

## F8 — The top-k comparison is implementation-sensitive

The maintained index costs 0.002 ms per update in the microbenchmark and 0.034 ms in the end-to-end
session (lazy heaps accumulate stale entries), while the certificate costs 0.010 ms. The sign of the
comparison therefore depends on index quality, and no claim of a robust win is made.

## F9 — Authentic shortest-path history is append-only

Four real revision pairs preserve every old distance, so the certificate is trivially valid. This
does not distinguish certificate reuse from the obvious "compute the new commits" strategy, and is
reported as weak authentic evidence rather than support for the framework.
