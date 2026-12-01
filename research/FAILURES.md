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

## F10 — `verify_decrease` accepted capacity increases (Phase 15)

The first monotone-decrease verifier received only the *new* network, so it could not check that the
transition was a decrease. The exhaustive pass caught **283 incorrect accepts** in Pass 1 (851 in
Pass 2): it accepted increases whose optimum had moved. Repaired by passing the old network and
rejecting any update with `c'(e) > c(e)`. After the fix: 0 incorrect accepts.

## F11 — `verify_decrease` was `O(E)`, not `O(|Δ|)` (Phase 15)

Even after F10, the verifier called a full feasibility scan. Its measured cost was 3.5 µs/query at
n=501 — the cost of a graph traversal, not of a two-arc check — and it made the monotone fast path
look like a tie with the warm start. Removed: conservation is invariant under capacity edits and the
stored flow was feasible, so checking the changed arcs is complete. Measured afterwards: 0.00002 ms
per accepted query.

## F12 — The push-relabel baseline is not competitive (Phase 15)

FIFO push-relabel without gap or global relabeling took 0.94 ms at n≈8.7k against Dinic's 0.036 ms
(26×), and 1.34 s in an earlier run before a generator fix. It is reported separately and the
recompute baseline is the faster of the two. This is disclosed rather than tuned, but it means the
"strong push-relabel" arm of the brief is not satisfied.

## F13 — The layered generator could isolate the sink (Phase 15)

Random arcs were the only path into `n−1`, and with 300 arcs into the last layer the probability that
none targets that vertex is about 4.9 %. One seed produced a 600-vertex "benchmark" whose maximum
flow was 1, making every policy trivially correct and every timing meaningless. The zero-value rows
were discarded, not averaged in. Repaired by a single-sink construction with `width·degree` incoming
arcs, and pinned by `tests/large.rs`.

## F14 — Negative result: cut portfolios add no survival (Phase 15)

Greedy portfolios of `k=1,3,5` minimum cuts were selected on 16 training scenarios and evaluated on 16
held-out scenarios per window. `k=3` and `k=5` never exceeded `k=1`, and none exceeded the per-scenario
relocated cut. This is the predicted dominance (Lemma 16), but it falsifies the Phase 14 follow-up
hypothesis H3 that "a spanning set of minimum cuts" would recover the 7.3 % false-invalidation rate at
`o(E)` cost. The rate is recoverable, but by *adaptivity*, not by a portfolio.
