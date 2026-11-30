# Persistent session performance

## What was built

`tracejit_core::Session` holds one open `Cache`. `run_in_session(options, &mut Cache)` performs one
request against it; `run(options)` is now a wrapper that opens a cache and calls the same function.
Nothing about verification, identity or admission changed: the same `run_inner` body executes either
way, so a session cannot widen what a record authorizes.

Three properties were deliberate:

- **Lazy open.** `Session::open` only stores a path. A session asked to run native requests never
  creates a cache directory, matching the single-invocation guarantee.
- **No shared state.** Working directory, environment, argv and policy are read per request. The only
  state that survives is the SQLite connection.
- **Bounded batch input.** `tracejit batch manifest.json` accepts at most 4096 requests and 8 MiB of
  manifest, refuses unknown versions and empty commands before running anything, and contains
  argument vectors only — no shell, no serialized code, no environment overrides.

## Measurement

Workload: `/bin/true`, warmed cache, every request a hit. Host: 2 vCPU Ubuntu 24.04, x86_64.
`benchmarks/research/generations10/session/measure.py`; raw data in
`benchmarks/results/generations10/session-true.json`.

| requests | native p50 | CLI p50 | frozen p50 | session p50 | session wall |
|---|---|---|---|---|---|
| 1 | 0.58 ms | 5.37 ms | 8.54 ms | 2.30 ms | 3.3 ms |
| 10 | 0.62 ms | 3.89 ms | 5.29 ms | 1.41 ms | 15.5 ms |
| 100 | 0.70 ms | 5.02 ms | 4.76 ms | 1.28 ms | 130 ms |
| 1000 | 0.58 ms | 4.81 ms | 4.45 ms | 1.08 ms | 1.08 s |

Session open, charged once: 0.40–2.54 ms. All requests `Reused`; zero batch errors; per-request
stdout digest equal to native for every arm.

**Finding.** The per-invocation tool overhead drops from 4.81 ms to 1.08 ms at 1000 requests
(4.4×). The saving is process startup, SQLite open and schema validation — about 77 % of the
overhead. What remains (≈1.08 ms) is identity construction, guard validation and stream loading.

**Consequence for priorities.** The prepared-statement cache was already in place, so the session
does not touch the dominant remaining cost. The next optimisation must reduce guard work per hit,
not lookup work. That was not attempted in this phase.

## Inapplicability

`sha256sum input.bin` is classified `Nondeterministic` ("process read randomness via getrandom") on
this host even with `glibc.malloc.tcache_count=0`, so no arm can hit and the session cannot be
measured on a hashing workload. `benchmarks/results/generations10/session.json` preserves that run:
every request was `Ineligible`, and its timings are miss-path timings only.

## What the session does not do

- No network service, no daemon, no background execution.
- No per-request environment override: the batch process environment is the environment of every
  request, which keeps environment identity identical to a single `run`.
- No cross-request cache: a request cannot reuse another request's guard results.
- Serial only. Sequential execution is what makes `chdir` per request safe.
