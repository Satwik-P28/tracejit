# TraceJIT Phase 15 — autonomous verified algorithm discovery

A bounded research engine that proposes algorithms, verifies them against
independent oracles, discovers and minimises counterexamples, repairs failures,
learns how to allocate its own search effort, and records everything in an
append-only evidence ledger.

It is **isolated from TraceJIT's production correctness boundary**. Nothing here
is linked into, imported by, or executed by the Rust crates. This environment has
no Rust toolchain, so no engine claim is made or repeated from here.

Standard library only (Python 3.12). No network, no dependency installation, no
process creation from candidates.

## Quick start

```bash
python3 research/evolution/bin/tracejit-evolve doctor
python3 research/evolution/bin/tracejit-evolve inventory
python3 research/evolution/bin/tracejit-evolve init
python3 research/evolution/bin/tracejit-evolve search --domain top-k --seed 42 --budget-seconds 60
python3 research/evolution/bin/tracejit-evolve verify
python3 research/evolution/bin/tracejit-evolve repair
python3 research/evolution/bin/tracejit-evolve benchmark
python3 research/evolution/bin/tracejit-evolve learn
python3 research/evolution/bin/tracejit-evolve reproduce --experiment <id>
python3 research/evolution/bin/tracejit-evolve report
python3 research/evolution/bin/tracejit-evolve audit
python3 research/evolution/bin/tracejit-evolve checkpoint
python3 research/evolution/bin/tracejit-evolve recover
python3 research/evolution/bin/tracejit-evolve pause --reason maintenance
python3 research/evolution/bin/tracejit-evolve run --profile local-research --cycles 6
```

Every command accepts `--json` for machine-readable output.

Run the whole campaign:

```bash
python3 research/evolution/campaigns.py --campaign all --cycles 6
```

Run the tests:

```bash
python3 -m unittest discover -s research/evolution/tests -v
```

## The cost model, stated once

Every algorithm is measured under one deterministic model:

- a query supplies `Δ = {id → new value}`; those values are free for every
  algorithm, because that is what a supervisor actually holds;
- a **scan** reads the whole stored state and costs `n` examinations *and*
  `n⌈log₂n⌉` comparisons;
- a **comparison** costs 1 and is reported separately;
- **memory** is counted in retained slots.

The primary metric is examinations. Wall-clock time is never used for ranking: it
is not reproducible inside a search loop. This is the decisive difference from
the recovered Phase 14 top-k comparison, whose sign flipped between two metrics
(its F8); here there is exactly one metric, so the question has one answer.

## Domains, and why only two

**Domain A — exact dynamic top-k.** Activated because Phase 14 left its economics
unresolved and because its oracle (a full sort) is free.

**Domain D — dependency invalidation.** Activated because no earlier phase tested
it, its structure is TraceJIT's own safety contract, and it has an exact oracle at
negligible cost.

**Not activated, with reasons.** Domain B (shortest paths): Phase 14 already
falsified certificate reuse there (10.7× loss to incremental repair); re-running
it would spend budget to learn nothing. Domain C (max flow): its positive result
needs a compiled solver to be meaningful and Phase 14's own recommendation
requires one. Domain E (linear algebra): exact rational work is tractable but
there is no recovered evidence or baseline in this repository to build on.

## Layout

```
constitution/    protected manifest, amendments, the constitution itself
tj_evolve/       the engine (core IR, domains, verify, repair, synthesis,
                 learning, ledger, mathlab, orchestrator, publish, cli)
knowledge/       recovered history: inventory, findings, superseded claims,
                 failure modes, provenance, unresolved questions
state/           supervisor state: latest.json/md, open questions, frontier,
                 recent failures, compute budget, queue, PAUSE flag, leases
reports/         the eight generated research artifacts
evidence/        campaign evidence, content-addressed objects, checkpoints
ledger/          SQLite index plus the content-addressed bundle store
intake/          pending / accepted / rejected / completed proposals
tests/           infrastructure tests (45 of them)
```

## How correctness is enforced

A candidate is a **decision program** over a small typed IR. It has no I/O, no
recursion, no unbounded loop, and no way to fabricate a result. The host owns
every state transition and refuses `ACCEPT` unless both mandatory checks ran and
returned clean. Every result is then compared to an independent oracle *outside*
the metered region; a single mismatch rejects the candidate.

The staged pipeline runs schema/type/bounds, regression, single-change exhaustive,
pair-change exhaustive, property-based, differential, metamorphic, adversarial,
certificate verification and — for qualified candidates only — a frozen holdout.
Stage 8 (symbolic) is recorded as **blocked**: there is no Z3, Lean, Alloy or TLA+
here and no network.

The pipeline is itself tested: nine defect classes are injected and the verifier
must reject all nine. A verifier that has never rejected anything has no evidence
value.

## What is not claimed

- No claim about the Rust engine, its performance or its correctness.
- No machine-checked proof. Paper proofs are in `FORMAL_RESULTS_PHASE15.md`;
  everything else is bounded-exhaustive or measured, and labelled.
- No state-of-the-art claim. The strongest competitors are implemented in this
  same repository, under the same oracle and the same meter.
- No novelty claim. `NEGATIVE_RESULTS.md` and the discovery ledger classify each
  result, and the literature has not been re-read here (no network).
- No wall-clock speedups. Operation counts only.
- The reproduction in Campaign E is a clean directory and a separate interpreter
  on the same host. It is not a second machine and not a from-scratch clone.
