# World-class scorecard (Phase 15)

Scores are against the ten-point rubric of the programme brief, not against the previous phase. A ten
would require contributions comparable to established results in the field. Previous total: 43/100.

| Category | Prev | Now | Evidence for the change | Largest remaining obstacle | Next measurable milestone |
| --- | --- | --- | --- | --- | --- |
| Mathematical depth | 4 | 5 | Lemmas 9–17: monotone-decrease preservation, exact witness relocation with a completeness proof, essential-arc characterisation, portfolio dominance, corrected economic threshold | all proofs are short; relocation is close in power to residual BFS | a theorem with a quantified survival/cost trade-off that predicts unseen measurements |
| Algorithmic originality | 3 | 4 | exact `O(E+\|Δ\|)` decision of cut-witness survivability; dominance theorem closes the portfolio design space | every ingredient is standard duality plus closure | a mechanism with no equivalent to a residual traversal, or a proved separation |
| Correctness | 7 | 8 | 17,768 trials, 0 incorrect accepts; three independent solvers vs exhaustive cut enumeration, 0 mismatches; two prototype defects found and fixed before measurement | paper proofs only; one host | machine-checked Lemma 15 |
| Competitive performance | 3 | 5 | verify-then-warm-start 4.5× the warm start and 69× recomputation on held-out sessions; monotone fast path 61× (median session) | own baselines only; synthetic data; one family | authentic sequence where the composition wins |
| Applicability | 3 | 3 | scenario families mapped; explicit census of blocked datasets | no authentic dynamic max-flow data | one real sequence, with ground truth |
| Engineering quality | 5 | 6 | isolated crate, no engine coupling, 10 tests, clippy `-D warnings`, deterministic seeds, JSON evidence | no CI run for the crate; no property-based fuzzing | CI job + proptest |
| Experimental rigour | 6 | 7 | exhaustive + randomised + adversarial + scaling + distributional + held-out; generator and solver defects disclosed and repaired | medians only; no intervals; single host | paired bootstrap intervals; second host |
| Reproducibility | 6 | 7 | one script regenerates every number from fixed seeds; tables generated, never transcribed | Rust/Python versions not pinned in a lockfile for the crate | container image |
| Practical significance | 4 | 5 | a concrete composition rule that beats a warm start by 3.9×; a proof that portfolio complexity is unnecessary | no deployed workflow | a capacity-planning workflow with measured savings |
| Research maturity | 2 | 3 | negative results retained; prior art separated; economic error self-corrected | no external scrutiny; no venue-ready write-up | independent review accepts the claims |

Total: **53 / 100**. The gain is concentrated in correctness and rigour, which is where the evidence
is; originality and maturity remain the weakest dimensions and are not inflated by extra experiments.
