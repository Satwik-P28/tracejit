# Generation consistency: correction of the first experiment's methodology

Status: supersedes specific claims in
[GENERATION_FEASIBILITY_REPORT.md](GENERATION_FEASIBILITY_REPORT.md) (commit `e54f571`).
The original numbers are preserved in `benchmarks/results/generations/` and are **not**
rewritten; this document states exactly which of them were measuring the wrong thing and why.

## 1. The oracle conflated four different questions

The first coherence experiment raced a writer that alternated two states, and classified a
captured tree as "torn" when it matched neither end state. That test could not distinguish:

1. **point-in-time filesystem consistency** — the captured mapping equals the live tree at some
   instant;
2. **application-level committed-generation consistency** — it equals a state the writer
   committed as a whole;
3. **per-file integrity** — each captured file is a version that existed for that path;
4. **cross-file consistency** — the files satisfy the application's relational invariant.

This matters because a *sequential* writer creates intermediate filesystem states. A capture that
reads file A before a commit and file B after it produces a mixture that may have existed for a
moment (after B was written, before A was) even though the application never committed it. The
first experiment called that "a state that never existed", which is too strong. The corrected
oracle (`benchmarks/research/generations2/oracle.py`) reconstructs every state that existed from
the writer's fsynced operation log and answers all four questions separately.

Demonstration on a deterministic schedule (60 paths, writer writes paths in sorted order, the
capture reads the first half, the writer commits generation 2, the capture reads the second half):

| strategy | verdict | never existed |
| --- | --- | --- |
| plain copy (manifest order) | torn, constituents valid | **yes** |
| copy in reverse order | point-in-time only | no |
| copy with a manifest taken before copying | committed (2 attempts) | no |
| copy with a manifest taken from the copy | torn, constituents valid | **yes** |
| one-pass content addressing | torn, constituents valid | **yes** |
| two-pass content addressing (hash, then chunks) | committed (2 attempts) | no |
| hard-link generation | torn, constituents valid | **yes** |
| quiescent control | committed | no |

The reversed schedule is the important one: it is **point-in-time consistent but never a committed
generation**. A checker that only asks "did this state exist for an instant?" would accept it. The
first experiment's two-state writer could produce exactly this case and mislabel it.

## 2. Deterministic schedules where the mixture provably never existed

With the writer ordering paths within a commit, a capture that reads early paths *before* the
commit and late paths *after* it cannot correspond to any instant: by the time a late path has its
new content, every earlier path already had its new content. The oracle proves this from the log
(`prefix_states` contains no equal mapping), rather than the experiment asserting it.

Random schedules against a continuously committing writer, judged by the same oracle:

| strategy | torn / 6 | point-in-time only | committed |
| --- | --- | --- | --- |
| plain copy | 5 | 1 | 1 |
| reverse copy | 6 | 6 | 0 |
| manifest-before copy | 1 (gave up after 6 attempts) | 1 | 6 |
| manifest-of-copy | 4 | 1 | 2 |
| one-pass CAS | 6 | 4 | 0 |
| two-pass CAS | 1 | 0 | 6 |
| hard link | 6 | 4 | 0 |

Consequences for the earlier report:

* "21 of 30 torn constructions" was directionally right but not a proven non-existence claim. The
  corrected statement is: copy-based construction produced a capture that matched **no committed
  generation**, and in the deterministic schedule matched **no instant at all**. The first
  report's number should be read as committed-inconsistency, not as non-existence.
* "Verify-and-retry reduces torn to 2 of 30" stands, with a sharper cause: verification only helps
  when the expected manifest is taken **before** the copy. A manifest computed from the copy is a
  tautology and detects nothing (4/6 torn above).
* A bounded retry can still give up under a continuous writer (1/6 here), so it is not a fix.

## 3. Cold-start accounting was wrong

The first economics harness populated the cache twice and then timed a third invocation as
"cold". That measures a warm hit with extra steps, not a cold start. `economics2.py` now measures
the **first** invocation from an empty cache and an empty generation store, and includes every
cost the mechanism incurs: dependency scan and hashing, generation construction, materialisation,
execution, output caching and publication. Discovery cost for the published baseline is its
tracing, which is inside its own invocation.

## 4. Timed outputs were not always oracle-checked

Every timed invocation now records its exit status, its execution decision (`HIT`, `MISS`,
`MISS-AFTER-UPDATE`, `EXECUTED`, `HIT(explicit-root)`, `UNSUPPORTED`) and its output digest, and is
compared against a native run on the corresponding input tree. Cases are counted separately as
completed, incorrect, stale, invalid (no decision or no output), failed, and unsupported. A run
that exits non-zero never counts as a successful correctness case.

## 5. What remains from the first experiment

Unaffected and still valid: the published-binary TOCTOU reproduction, the capability probes, the
prior-art survey, the execution-contract specification, and the observation that hard-link
generations share mutable inodes. The economics table from the first phase is retained only as a
synthetic-input result; it is superseded for decision-making by the authentic-workload results in
[GENERATION_CONSISTENCY_REPORT.md](GENERATION_CONSISTENCY_REPORT.md).

## 6. Reproduction

```sh
python3 benchmarks/research/generations2/coherence2.py --reps 6
```

writes `benchmarks/results/generations2/coherence.json`. The original run remains at
`benchmarks/results/generations/adversarial.json`.
