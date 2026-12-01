# Phase 13 evidence

Entry point for `PHASE13_REPORT.md`. Two defects were repaired (typed process termination, and
directory records that compared bytes the kernel never writes), then the economic question was
measured on the Phase 12 fixture.

## Identities

| Item | Value |
| --- | --- |
| Corrective base | `799a335a1a0cf4895c6119083b8c2fe9c7c88c96` |
| Phase 12 research base | `d6a92cd5fd044561c3ed740fc68257b484680749` |
| Integration branch | `phase13/integration` (merge `36a85f7`, repair commit `c103b58`) |
| Corrective branch | `phase13/corrective-signals` (`799a335` + `c103b58`) |
| Kernel / filesystem | Linux 7.0.0-38-generic, ext4 |
| Toolchain | rustc 1.100.1 |

## Layout

| Path | Contents |
| --- | --- |
| `fixtures/dirprobe.c` | directory fixture: `--raw`, `--stack`, `--prefill`, `--partial`, `--seek`, `--dup`, `--twice`, `--fork`, `--grow`, `--buf`, `--order`, `--deps`, `--work` |
| `fixtures/raw_stack.c` | standalone uninitialized-stack-buffer probe (12/12 distinct native digests at 902 entries) |
| `scripts/phase13_directory.py` | mechanism (100–10,000 entries), original-vs-repaired scaling, V0–V3 variants, buffer and name sweeps |
| `scripts/phase13_adversarial.py` | 23-case matrix (A–W) with an independent native oracle per case, plus the 20-attempt concurrency probe |
| `scripts/phase13_economics.py` | calibration, frozen pilot/confirmation configurations, pilot-only model fit and held-out prediction |
| `scripts/phase13_authentic.py` | three chronological `gzip -9 -c` revisions and the eligibility census |
| `campaign/` | one JSON per stage: `mechanism`, `scaling`, `variants`, `buffers`, `names`, `adversarial`, `authentic`, `census` |
| `economics/` | `work-map.json`, `analysis-pilot.json` (model frozen before confirmation), `analysis.json`, and the raw rows of every pilot and confirmation configuration |

## Measurement definitions

* **Hit** — `cache_decision` is `Reused`. A hit is *correct* only when the replayed stdout equals an
  independent native execution of the same command on the same workspace. The engine's own record is
  never the oracle.
* **Cold** — first invocation against a fresh cache (discovery).
* **Warm** — second invocation, same command, same workspace.
* **Warm native** — the fixture executed natively, timed in the same process placement.
* **Directory validation** — `guard_validation_ns` from `TRACEJIT_PHASE_TIMING=1`, on the warm run.
* **Economic savings** — `(native_ms - arm_ms) / native_ms` over a session of 20 invocations; a
  negative value means the arm is slower than executing the command.

## Reproduction

See section Q of `PHASE13_REPORT.md`. Short version:

```bash
cargo build --release --workspace
cargo build --release --manifest-path benchmarks/declared_input/Cargo.toml
cc -O2 -o /tmp/workload benchmarks/results/generations12/fixtures/workload.c
python3 benchmarks/results/generations13/scripts/phase13_directory.py --stage mechanism --out /tmp/p13
python3 benchmarks/results/generations13/scripts/phase13_adversarial.py --out /tmp/p13
python3 benchmarks/results/generations13/scripts/phase13_economics.py calibrate --out /tmp/p13/eco --fixture /tmp/workload
python3 benchmarks/results/generations13/scripts/phase13_economics.py run --stage pilot --out /tmp/p13/eco \
  --fixture /tmp/workload --tracejit "$PWD/target/release/tracejit" \
  --baseline "$PWD/benchmarks/declared_input/target/release/declared-cache" \
  --work-map /tmp/p13/eco/work-map.json
python3 benchmarks/results/generations13/scripts/phase13_economics.py analyze --out /tmp/p13/eco
```

## Superseded runs

The first calibration in this campaign divided by a factor of `10^6` and produced work counts around
`2.1×10^12`; it was discarded before any measurement ran and its only artifact (`work-map.json`) was
regenerated. No other run in this directory is superseded.
