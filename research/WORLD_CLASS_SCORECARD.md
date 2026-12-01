# World-class scorecard (Phase 14, honest)

Scores are against the ten-point rubric in §24 of the programme brief, not against the previous
phase. A ten would require contributions comparable to established results in the field.

| Category | Score | Supporting evidence | Remaining gap | Highest-value improvement | Acceptance criteria for the next point |
| --- | --- | --- | --- | --- | --- |
| Mathematical depth | 4 / 10 | eight proved lemmas with explicit assumptions; two negative structural results (no meet, no coverage) | all proofs are short; one (Lemma 4) is nearly trivial; no complexity lower bounds | prove a non-trivial bound on certificate survival as a function of mutation locality | a theorem with a quantified trade-off (survival vs certificate size) that predicts experiments it was not fitted to |
| Algorithmic originality | 3 / 10 | change-local verifiers are straightforward instantiations of standard witnesses | every mechanism is textbook (certifying algorithms, weak duality, selection bounds) | find a family where verification is cheaper than *any* maintenance structure, and prove it | a mechanism with no equivalent in the dynamic-algorithms literature, or a proved separation |
| Correctness | 7 / 10 | 14,640 trials with 0 incorrect accepts at delta and refresh level; independent oracles (Dijkstra, Dinic vs Edmonds–Karp vs brute force, full sort); two unsound baselines found and fixed | paper proofs only; no machine checking; zero observed errors is not zero probability | machine-check Lemmas 1–8 in Lean 4 | a proof-assistant development covering soundness and change-local equivalence |
| Performance | 3 / 10 | verification 12–4,000× cheaper than recomputation; flow reuse 6.5–8.9× end-to-end | Python prototypes; two of three families lose to their baselines; no Rust implementation | port the flow certificate to Rust and measure against a C solver | competitive end-to-end numbers against a mature solver at realistic sizes |
| Applicability | 3 / 10 | three families, two with authentic revisions; explicit census of blocked families | no large real workload; max flow has no authentic data; LP/NLA/SAT blocked | find one authentic workload with expensive maintenance and cheap verification | a real pipeline where the certificate wins on held-out revisions |
| Engineering quality | 5 / 10 | single deterministic RNG path, JSONL evidence, replayable scripts, no hidden state | prototype code, some O(E) helpers inside "delta" paths, no CI | production-grade Rust prototypes with property tests | reviewed code, CI, documented invariants |
| Experimental rigour | 6 / 10 | exhaustive small enumeration, distributional and adversarial passes, held-out seeds, buggy baselines disclosed, negative results kept | medians only, no confidence intervals, single host, no independent reproduction | add paired bootstrap intervals and a second machine | interval estimates and a reproduction on another host |
| Reproducibility | 6 / 10 | every number regenerated from three commands; seeds fixed; no network dependency | Python-only, no pinned environment manifest, no container | lockfile + container image + recorded host metrics | byte-identical evidence from a clean checkout elsewhere |
| Practical significance | 4 / 10 | demonstrates when reuse economics fail, which prevents a costly wrong architecture | no user-facing benefit yet | apply the flow certificate to a real capacity-planning workflow | measurable cost reduction in a real workflow, with correctness evidence |
| Research maturity | 2 / 10 | claims are conservative and negative results retained | no external scrutiny, no venue-ready write-up, no related-work verification | submit the negative result to adversarial review | independent reviewers accept the claims and the evidence |

Total: 43 / 100. The strongest dimension is correctness evidence; the weakest are originality and
research maturity, which is the honest position for a first campaign.
