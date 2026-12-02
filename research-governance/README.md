# Scientific evidence governance

The purpose of this subsystem is to increase credible information gain per runner-hour. It does not certify novelty or replace peer review.

## Separate evidence levels

1. Exploratory: a candidate or result has been observed on development data.
2. Internally reproduced: the original evidence was replayed on a clean environment or recomputed independently, within a prespecified tolerance. Name the exact kind of internal check.
3. Prospectively confirmed: the candidate, baseline, evaluation, selection rules, primary endpoint, multiplicity correction, and stopping rule were frozen before exposure to a new source-disjoint or otherwise genuinely unseen cohort.
4. Externally replicated: an independent researcher/team actually validated the claimed result. Do not infer this from a separate Actions runner, AI role, code implementation, or an automated workflow.

A successful workflow is not evidence of any of these levels by itself. A skipped, expired, refused, failed, null, or inconclusive experiment must retain its own status. No automatic claim promotion.

## Workflows

- research-originality.yml: bounded weekly scholarly metadata retrieval and search provenance. Read closest primary papers and implementations; bibliographic matches are only leads.
- research-evidence-audit.yml: daily default-branch workflow health audit; detects missing, stale, failed, and skipped executions without treating them as measurement.
- research-claim-audit.yml: independent arithmetic reanalysis of recorded results without importing the original experiment implementation. This is not a new experiment or independent oracle replay.

The existing project-specific reproduction, oracle, falsification and benchmark workflows remain separate mandatory research evidence sources. Review source code, inputs, raw observations, environment and limitations before interpreting an audit.

## Protocol for a new candidate

Before collecting confirmation data, commit an immutable protocol identifying:
- precise hypothesis and predicted mechanism, null hypothesis, novelty scope;
- candidate and strongest fair baseline commits, implementation assumptions, and observable semantics;
- development versus confirmation source identities, hashes, inclusion/exclusion, rights, and leakage controls;
- primary endpoint, minimum meaningful effect, timing/resource accounting, randomization, units of analysis, independent runner blocks and interval method;
- correctness oracle, nonvacuous positive controls, negative controls, failure/abstention accounting, and adversarial tests;
- candidate selection, sample budget, stopping rule, multiple-testing correction, and acceptance criteria;
- exact commands, dependency/toolchain lock, environment capture, raw evidence schema, and reproduction tolerances.

Never silently rewrite an already exposed protocol. Amendments are timestamped, retained, and classified as exploratory where appropriate.

## Originality review

For each serious claim, record searches and dates, nearest works (DOI/URL), primary-source mechanism, assumptions and guarantees, complexity, baseline, overlap, difference and a discriminating experiment. Review cited references and implementations, not just Crossref results. Include evidence against the claim. Search absence is not proof of originality.

## Self-correcting dispatch

Prioritize actual CI failures and invalid evidence, then new falsifiable hypotheses and diverse data. Track unique candidates, valid measurements, novel input families, counterexamples, duplicated work and job-seconds. If two cycles fail for the same reason, stop repeating and fix the root cause. If three batches show no meaningful information gain, change one factor or broaden the search. Optional exploration may defer under queue pressure; correctness gates must not be weakened.

Archive exact source SHA, input hashes, raw observations, plan, environment, analysis, artifact identifiers and known limitations. Independent human reproduction and prospective confirmation remain separate milestones.

## References

- ACM Artifact Review and Badging: https://www.acm.org/publications/policies/artifact-review-and-badging-current
- Center for Open Science preregistration: https://www.cos.io/initiatives/prereg
- SPEC CPU run and reporting rules: https://www.spec.org/cpu2026/docs/runrules.html
- Crossref REST API: https://www.crossref.org/documentation/retrieve-metadata/rest-api/
