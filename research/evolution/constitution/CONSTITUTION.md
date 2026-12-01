# Research constitution

This document protects the parts of the laboratory that the laboratory is not
allowed to redesign. It is enforced mechanically: `tj_evolve/constitution.py`
hashes the protected components into `protected_manifest.json`, and
`tracejit-evolve audit` fails when a protected file changes without a recorded
amendment.

The constitution is subordinate to TraceJIT's existing safety contract
(`AGENTS.md`, `SAFETY.md`, `docs/FINAL_CORRECTNESS_CONTRACT.md`). Nothing here
grants the research engine any influence over the production engine.

## What the discovery engine may change

- candidate algorithms and mathematical expressions
- search policies, mutation operators and probabilities
- resource allocation, evaluation ordering and portfolios
- experimental hypotheses
- optimization parameters
- candidate-specific auxiliary data structures

## What it may not change

The following are protected. Changing one requires a **separately reviewed
amendment**: an entry in `AMENDMENTS.jsonl` naming a human reviewer, the reason,
and the new digest. The engine cannot write an amendment, and no automated
process may approve one.

| protected component | file | why |
| --- | --- | --- |
| correctness oracles and the fail-closed host | `tj_evolve/domains.py` | defines what "exact" means and refuses unchecked answers |
| IR typing, execution bounds and the cost meter | `tj_evolve/core.py` | defines what a candidate is and what a unit of cost is |
| the staged pipeline and fault injection | `tj_evolve/verify.py` | defines what counts as verified |
| frozen workload partitions and generators | `tj_evolve/workloads.py` | defines the development/validation/holdout split |
| order axioms and derived laws | `tj_evolve/mathlab.py` | defines what a claim is tested against |

Also protected, though not files: the held-out seed ranges, the benchmark
accounting rules, the promotion gates, and the append-only historical record.

## Correctness labels are not extended

`PROVEN` keeps TraceJIT's meaning: the enforcement policy was actually installed
and the execution observed under it. It is **not** an equivalence proof.
`GUARDED`, `UNKNOWN`, `NONDETERMINISTIC` and `EMPIRICALLY_STABLE` keep theirs.
Reuse still requires `PROVEN` or `GUARDED`. Nothing in this directory reuses
anything, so nothing in this directory can weaken that rule.

## Evidence classes

Every claim carries exactly one of these, and none is ever upgraded by rhetoric:

| class | meaning |
| --- | --- |
| `proved` | a paper proof is written out in `FORMAL_RESULTS_PHASE15.md` |
| `bounded-exhaustive` | true on every instance in a stated finite box |
| `measured` | an experiment in this repository, with its seed and manifest |
| `recovered` | read from a committed record and not re-run here |
| `blocked` | the tooling to check it is absent; said plainly |
| `unverified` | could not be recovered; listed as unverified |

Zero observed incorrect answers is never called zero probability of error. A
finite exhaustive pass is never called a proof.

## Ranking and promotion

Eligibility gates are lexicographic and non-negotiable:

```
correctness → security → reproducibility → contract compatibility
```

Only an eligible candidate is compared on performance. Performance is never
traded against correctness, and no weighted score exists that could do so.

Promotion stages: `GENERATED → SCREENED → VERIFIED → BENCHMARKED → REPRODUCED →
SCIENTIFICALLY_REVIEWED → PROMOTION_PROPOSED → HUMAN_APPROVED`.

Human approval is required for any change to production code, correctness
infrastructure, security policy or a release contract. There is no auto-merge.
A `PUBLICATION_CANDIDATE` is not a novel discovery until the literature has been
checked and independent reviewers have agreed.

## Security boundaries

Candidate generation, candidate execution, trusted verification, evidence
publishing and promotion are separate. A candidate is an IR program: it has no
filesystem access, no network access, no process creation, no credential access
and no way to reach the verifier's decision. It can only choose which primitive
action runs next; the host owns every state transition and refuses `ACCEPT`
unless the mandatory checks ran and came back clean.

External proposals are untrusted data. They are validated against a schema and a
forbidden-operation list, translated into bounded experiment plans, and never
executed as commands.

## Amendment record

Amendments live in `constitution/AMENDMENTS.jsonl`, one JSON object per line:

```json
{"path": "tj_evolve/domains.py", "reviewer": "<human>", "reason": "<why>", "at": "<iso8601>", "new_sha256": "<digest>"}
```

The manifest was frozen at the end of the phase in which these components were
built. Defects found while building them — a verifier that rejected every `k = 0`
certificate, a relabelling relation that is false under id-based tie-breaking, a
degenerate behavioural deduplicator — were fixed *before* freezing, and are
recorded in the campaign evidence rather than hidden.
