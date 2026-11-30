# Phase 7 raw evidence

Produced on the host described in `environment.json` (kernel 7.0.0-38-generic, glibc 2.39,
rustc 1.100.1, 2 vCPU, `CapEff=0`, `NoNewPrivs=1`). Baseline source `b866c64`, baseline binary
`0b79344444b3a52f920759b7ab4d7ce080531c627f60b132af89558c54555936`.

| file | produced by | what it holds |
| --- | --- | --- |
| `environment.json` | inline shell + probes | host, toolchain, tool availability, binary hashes, `PR_SET_TSC` probe for six execution modes |
| `before-after.json` | `benchmarks/research/generations7/profile/before_after.py` | five independent `cat` populations × 12 observations, native / p6-always / p6-auto / p7-always / p7-auto, median + bootstrap CI |
| `negative-admission.json` | `benchmarks/research/generations7/profile/negative_admission.py` | `always` vs `auto` vs `auto` with the advisory file unreadable; first, second and steady invocations measured separately |
| `hidden-channels.json` | `benchmarks/research/generations7/hidden/reproduce.py` | `rdtsc`, `auxv`, `addr`, `getcpu` under T1 and under `--observation-model strict` |
| `storage-arms.json` | `benchmarks/research/generations7/storage/corpus.py` | 11 storage arms over 40 revisions / 24 486 527 logical bytes, physical bytes, insert and reconstruct time |
| `checkpoints.json` | `cargo run --release -p tracejit-pack --bin checkpointbench` | C0–C5 checkpoint policies at K = 4/8/16, stored bytes and read steps |
| `restore-faults.json` | `benchmarks/research/generations7/restore/fault_matrix.py` | seven end-to-end restore cases with a native oracle |
| `certificate-mutations.json` | `benchmarks/research/generations7/certificate/mutate.py` | 13 mutation classes and the verifier's rejection reason for each |

## Reproduce

```bash
cargo build --release --workspace
python3 benchmarks/research/generations7/storage/corpus.py 40
python3 benchmarks/research/generations7/profile/before_after.py
python3 benchmarks/research/generations7/profile/negative_admission.py
python3 benchmarks/research/generations7/hidden/reproduce.py
python3 benchmarks/research/generations7/restore/fault_matrix.py
python3 benchmarks/research/generations7/certificate/mutate.py
./target/release/checkpointbench --root . --max-depth 16
```

Timing uses Python's `perf_counter_ns` because `/usr/bin/time`, `hyperfine` and `perf` are absent.
`--json` is never passed to a timed invocation: it serialises the child's output as an integer
array and measures serde rather than the engine. Every timed arm runs in a fresh cache population
unless the experiment is explicitly about a warm cache, and the populations are interleaved.
