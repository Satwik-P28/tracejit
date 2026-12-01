# Phase 12 evidence

Dependency precision, contract compilation and corrective qualification. Every file here was
produced by the scripts listed below on this host; nothing is hand-written and no number in
`PHASE12_REPORT.md` lacks a row in these files.

## Identity

| item | value |
| --- | --- |
| host | Ubuntu 24.04, glibc 2.39, kernel `7.0.0-38-generic`, x86_64 |
| toolchain | rustc 1.100.1, cc 13.x, python 3.12 |
| fixture | `fixtures/workload.c`, binary `7b6f9817…de4d10436` (built with `cc -O2`, dynamically linked) |
| TraceJIT, corrective + fixes | `cc15f85a…1ab5952b` at `phase12/corrective-gate` |
| TraceJIT, research (A5 batch) | `7c013978…c251078a0` at `f6b8462` |
| TraceJIT, published tag | `0da008dd…a026dd89` at `9f07f7b` |
| declared-input baseline | `0ff45258…72b7e97` at this branch |

The fixture must be built **without libc allocation**: on this glibc the malloc path reads
`getrandom`, which makes any allocating program ineligible for reuse. A static build is also
ineligible. This is why the fixture uses raw syscalls and `getdents64`.

## Reproduction

```bash
# 0. fixture and binaries
cc -O2 -Wall -Wextra -o /tmp/p12/bin/workload benchmarks/results/generations12/fixtures/workload.c
( cd benchmarks/declared_input && cargo build --release )
( cd .wt/corrective && cargo build --release )   # or any build of phase12/corrective-gate

# 1. corrective property probe (P3-P7) and the release gate
python3 benchmarks/results/generations11/scripts/corrective_properties.py \
  --binary .wt/corrective/target/release/tracejit --label phase12 \
  --out benchmarks/results/generations12/corrective/properties.json

# 2. campaign stages
for stage in A B C; do
  python3 benchmarks/results/generations12/scripts/phase12_campaign.py --stage $stage \
    --out benchmarks/results/generations12/campaign/stage-$(echo $stage | tr 'ABC' 'abc').json \
    --fixture /tmp/p12/bin/workload \
    --tracejit  $PWD/.wt/corrective/target/release/tracejit \
    --baseline  $PWD/benchmarks/declared_input/target/release/declared-cache
done

# 3. sessions, directory-guard bracket, held-out prediction
python3 benchmarks/results/generations12/scripts/phase12_sessions.py \
  --out benchmarks/results/generations12/campaign/sessions \
  --fixture /tmp/p12/bin/workload \
  --tracejit  $PWD/.wt/corrective/target/release/tracejit \
  --research  /tmp/tj/bin/research/tracejit \
  --baseline  $PWD/benchmarks/declared_input/target/release/declared-cache \
  --stage-b benchmarks/results/generations12/campaign/stage-b.json \
  --stage-c benchmarks/results/generations12/campaign/stage-c.json

# 4. adversarial matrix
python3 benchmarks/results/generations12/scripts/phase12_adversarial.py \
  --out benchmarks/results/generations12/campaign/adversarial.json \
  --fixture /tmp/p12/bin/workload \
  --tracejit $PWD/.wt/corrective/target/release/tracejit

# 5. eligibility census
python3 benchmarks/results/generations11/scripts/eligibility_census.py \
  --binary $PWD/.wt/corrective/target/release/tracejit \
  --out benchmarks/results/generations12/campaign/eligibility-census.json
```

Paths must be absolute for the session script: it changes the working directory of child processes.

## Files

| file | content |
| --- | --- |
| `fixtures/workload.c` | Group S workload: configurable workspace, dependency set, config branch, negative probe, directory enumeration, multiplicative intensity knob |
| `campaign/stage-a.json` | correctness pilot, 200 invocations, all mutation families |
| `campaign/stage-b.json` | mechanism pilot, 2,250 invocations, 3 seeds |
| `campaign/stage-c.json` | confirmation, 6,000 invocations, 10 seeds, bootstrap intervals |
| `campaign/sessions/` | session arms, directory-guard bracket, held-out prediction |
| `campaign/adversarial.json` | 11 adversarial cases against the conditional arm |
| `campaign/eligibility-census.json` | 12 authentic candidates on the patched binary |
| `campaign/directory-guard-threshold.json` | first bracket (500–2,000 files) |
| `corrective/properties.json` | P3–P7 measured on the patched binary |
| `corrective/integration.log` | `cargo test --workspace` and `linux_integration` output |

## Measurement definitions

- **Incorrect hit** — the arm's stdout differs from the independently computed oracle for the same
  pre-state. Any incorrect hit in `A1`/`A2`/`A4`/`A5` blocks promotion of that arm.
- **Unnecessary invalidation** — a miss whose output equals the previous output. A conservative miss
  is a valid decision; this counts what it costs.
- **Hit rate** — fraction of invocations whose decision was `Hit`/`Reused`, including the cold start.
- **Elapsed** — wall clock for the whole arm invocation, process start included, measured by the
  driver rather than reported by the engine. Engine-internal timings are stored beside it.

## Superseded data

`campaign/stage-*.json` from this directory are the only current results. Two intermediate runs were
discarded and are **not** present as evidence: an early one whose Python oracle compared a hex-formatted
counter, and one whose oracle arm omitted the optional configuration file (which looked like 16
baseline stale hits and was the harness's omission, not the baseline's). Both are described in the
report's adversarial section because a deleted run is still a thing that happened; neither is quoted
as a measurement.
