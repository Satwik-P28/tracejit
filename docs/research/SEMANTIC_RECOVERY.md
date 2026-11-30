# Semantic recovery: what the refusal census looks like now

Status: supersedes the refusal tables in `SEMANTIC_REFUSAL_CENSUS.md` for the two classes below.
Everything else in that document stands.

## Measured, this host, one execution each

The binary is the product engine, `tracejit 0.3.0-beta.1`, sha256
`1d966952a6939a7f16cce08c86dbf3360d08921ea6c447bcd820a7b1ac442ab7`. Baseline arm is a worktree
build of `a57e7c2`. Raw data: `benchmarks/results/generations5/semantic-ab.json`.

| workload | baseline class / reasons | now class / reasons |
| --- | --- | --- |
| `python3 -I prog.py` | UNKNOWN / 47 | NONDETERMINISTIC / 4 |
| `python3 -I -B -c 'import asyncio,email,json,unittest; print(len(email.__all__))'` | UNKNOWN / 43 | NONDETERMINISTIC / 4 |
| denied-create fixture | UNKNOWN / 2 | **GUARDED** / 2 |
| `gzip -6 -c prog.py` | GUARDED / 2 | GUARDED / 2 |

The four surviving Python reasons, in order:

1. `process read randomness via getrandom`
2. `process read system clock: monotonic`
3. `process read process identity via gettid`
4. `process read system clock: realtime`

Resolved classes:

| class | resolution | evidence |
| --- | --- | --- |
| failed `openat` EACCES on unwritable `__pycache__` (44 of 47) | `FAILED_EFFECT_CONTRACT.md` — denied creates are recorded as a predicate over discretionary state and re-validated without repeating the call | census above; adversarial sequence; three integration tests |
| `fcntl F_GETFD` on fds 0/1/2 (3 of 47) | `DESCRIPTOR_STATE_SPEC.md` — typed origins; descriptor 0 is an input, 1/2 are capture-pipe constants | census above; descriptor integration test |

## What this does *not* mean

`cache_eligible()` is still false for both Python arms: the classification moved from `UNKNOWN` to
`NONDETERMINISTIC`, and neither reuses. Certified Python coverage is **still zero**. The change is a
correct-refusal improvement with a measurable cause, not coverage.

The reason count is not a progress metric on its own. What changed, in the units the phase brief
asks for:

| unit | before | after |
| --- | --- | --- |
| independently resolved semantic blockers | 0 | **2** |
| workloads newly eligible (any) | — | **1** (denied-create fixture) |
| workloads newly eligible (meaningful benchmark workload) | — | **0** |
| correct refusals with a minimal, explainable reason set | 0/2 Python arms | **2/2** |
| incorrect hits observed in any arm | 0 | **0** |

## The remaining blocker is not a tracer gap

`getrandom`, `CLOCK_MONOTONIC`, `CLOCK_REALTIME` and `gettid` are genuine observations of a live
machine. No amount of syscall modelling makes them reproducible. The honest routes are:

* a controlled-runtime contract pinned to one CPython build (a *new* contract with its own audit, in
  the shape of `allocator-entropy-v1`), or
* accept that ordinary CPython cannot be certified, and report that.

Nothing in this round takes the first route, and the second must not be dressed up as the first.

## Reproduce

```bash
python3 -I prog.py                        # the workload
TRACEJIT_CACHE_DIR=/tmp/c1 tracejit run --json -- python3 -I prog.py | python3 -m json.tool
```

Two runs in one cache: the first reports `Ineligible`/`Executed`, the second reports `Executed`
again with `cache_decision: "Ineligible"`. A `Reused` second run here would be a bug.
