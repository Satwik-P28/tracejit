# Verified findings

Each row names the revision it was read from. ``re-derived`` means this phase rebuilt the result
independently; ``recovered`` means it was read from the committed record and not re-run.

| id | statement | revision | verification | scope |
| --- | --- | --- | --- | --- |
| H-SP-SOUND | A distance vector plus tight-predecessor sets certifies exact shortest paths on strictly positive weights. | `15ff7c3` | recovered, not re-run | directed graphs, w(e) > 0, single source |
| H-SP-DELTA | Change-local verification of that certificate is equivalent to full verification at cost O(|delta|). | `15ff7c3` | recovered, not re-run | graphs differing only on the change set |
| H-SP-ECON | Certificate reuse beats incremental repair on shortest paths. | `15ff7c3` | recovered negative result | n = 400, 20-query sessions, Python prototypes |
| H-SELECT | Selecting which predecessors to keep is a set-cover-like NP-hard problem. | `15ff7c3` | recovered negative result | uniform random edge deletion model |
| H-LATTICE | Certificates form a lattice under a strength order. | `15ff7c3` | re-derived independently in this phase (dependency domain is the dual) | fixed distance vector, predecessor sets |
| H-TOPK-SOUND | A sorted top-k with a boundary key and a floor lower bound certifies the exact top-k change-locally. | `15ff7c3` | re-derived in this phase on a 648-case exhaustive box plus a pair-change box | total tie order, exact top-k |
| H-TOPK-ECON | Certificate reuse beats a maintained top-k index. | `15ff7c3` | resolved in this phase under a single deterministic metric | n = 10,000-20,000, 1-2 changed ids per query |
| H-FLOW-ECON | Certificate reuse beats both full Dinic and a feasible-flow warm start for capacity edits. | `15ff7c3` | recovered, not re-run (needs a compiled solver to be meaningful) | synthetic bipartite networks only |
| F4-C3 | A kept id may be accepted whenever its new key stays at or below the old boundary. | `15ff7c3` | same mechanism rediscovered here by synthesis (738/3888 exhaustive pair-change failures) | top-k, boundary and floor rules |
| H-FORMAL | The certificate soundness theorems can be machine-checked in this environment. | `15ff7c3` | re-confirmed in this phase; still blocked | this environment |
