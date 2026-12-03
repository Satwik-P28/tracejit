# Benchmark harness

Build and run the harness on Linux x86_64:

```bash
./scripts/benchmark.sh --runs 30 --warmups 5
```

The harness sets `PYTHONHASHSEED=0`, `PYTHONDONTWRITEBYTECODE=1`,
`GLIBC_TUNABLES=glibc.malloc.tcache_count=0`, and `MALLOC_ARENA_MAX=1`. It uses a
fresh TraceJIT cache for every cold sample and a separate stable cache for
guarded hits. It records baseline,
traced-cold, internal guard/restore, and end-to-end cached timings. It also checks
exit status, captured streams, output hashes, reversible input invalidation, and
the corresponding `tracejit explain` records. Results are written to
`benchmarks/results/latest.json` and `benchmarks/results/latest.md`.

Timed runs use `benchmarks/workloads/c-etl`. It reads the committed CSV inputs,
observes its current working directory and `TRACEJIT_REPORT_REGION`, performs a
fixed integer mix, and writes `output/report.json`. It uses no external service.
The Python ETL is analyzed in the same invocation and kept as a refusal record
when CPython calls `gettid` or `getrandom`.

## Reuse correctness campaigns

A differential campaign only means something if it observes a hit. Both harnesses
below therefore carry a non-vacuity gate, and a refusal is never recorded as a
pass:

```bash
# shell tools; on many hosts every case is refused (getpid/getrandom), so PASS is vacuous
python3 benchmarks/differential/fuzz.py --seed 7 --require-reuse

# reusable C fixtures: fixture workloads reaching Guarded, native twin oracle
python3 benchmarks/pass001/adversarial.py --seed 7 --require-reuse
```

`benchmarks/pass001/adversarial.py` uses `cc -O0` fixtures on purpose: `fuzz.py`'s
shell workloads read process identity on some hosts, where they cannot reach a hit
at all. Use the C corpus when the host refuses the shell corpus, and keep
`--require-reuse` in CI so a refusal-only runner fails instead of passing.

`benchmarks/pass001/decompose.py` is the paired warm-hit decomposition. It
measures `native`, `hit` and `profiled` in an interleaved order, reports the
instrumentation cost separately, and decomposes only inside `runtime_ns`: the SQLite
query and record decode happen *before* `runtime_ns` begins, and decision
persistence *after* it, so a naive sum of the phase struct is wrong.
`process_startup_ns` is a tick-quantized upper bound (10 ms quantum) and is never
summed.
