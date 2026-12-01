# Superseded findings and withdrawn claims

Kept so that no later phase can quietly re-assert them.

| id | item | superseded by | reason | artifact |
| --- | --- | --- | --- | --- |
| S1 | Phase 14 dynamic shortest-path baseline | tight-descendant cone reset | 28/160 holdout steps wrong: it could not express a distance increase | `research/FAILURES.md#f1` |
| S2 | Phase 14 warm-started max-flow baseline | feasibility test with full-solve fallback | 29/160 holdout steps wrong: augmenting from an infeasible flow cannot recover | `research/FAILURES.md#f2` |
| S3 | Phase 14 first top-k change-local rule | floor_lb rule | rejected a valid reuse; 35 false invalidations -> 1 | `research/FAILURES.md#f4` |
| S4 | Phase 14 mutation generator insert/reweight conflation | inserts target absent arcs only | mislabelled an increase as an insertion | `research/FAILURES.md#f3` |
| S5 | Phase AD claim that Firebuild performs unvalidated reuse | retraction | Firebuild validates recorded inputs by content hash | `docs/COMPETITIVE_EVIDENCE_AUDIT.md` |
