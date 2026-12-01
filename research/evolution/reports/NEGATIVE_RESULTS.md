# Negative results

Retained deliberately. A direction that does not work is a result.

## N15-1 — A certified top-k policy cannot beat a maintained index on examinations

Both pay exactly |Δ| reads per query; the certificate only wins on comparisons and memory. The measured driver is the rebuild rate, not the verification cost. This resolves the Phase 14 F8 sign flip: it was a metric artifact, not a disagreement about the algorithm.

## N15-2 — Forward worklist invalidation is dominated by target-directed verification

Propagating every change to every consumer costs the whole change cone even when the query concerns one target. Target-directed verification costs the intersection and never more.

## N15-6 — No learned allocation policy beat uniform search at this budget

Winner by mean discoveries: ucb1. The paired bootstrap interval against uniform search includes zero, so the honest reading is 'not detected', not 'no effect'. Three seeds and a small budget can only detect a large effect; the allocator is kept as a configurable, unproven component and is not promoted.

## N15-5 — The first break-even law for certified top-k reuse was wrong

It priced a rescan at n examinations and ignored the n*ceil(log2 n) comparisons of the sort that rescan performs. Its own held-out validation disagreed on 10 of 12 configurations. The corrected law (Lemma A1) then agreed 16/16. The correction is recorded rather than silently replacing the original, and the erroneous form stays in the evidence ledger.

## N15-4 — The conjectured join/meet duality between the two domains is false

This phase conjectured that dependency states are the order-theoretic dual of top-k evidence: meets without joins against joins without meets. Exhaustive enumeration over every DAG on at most 4 nodes shows input-closed sets are closed under both union and intersection, so they form a distributive lattice. The asymmetry requires an existential witness over edges, which is what the recovered predecessor-set certificate has and the dependency state does not. Own hypotheses are reported when they fail.

