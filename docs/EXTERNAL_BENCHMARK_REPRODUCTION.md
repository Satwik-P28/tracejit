# External benchmark reproduction guide

This guide is for someone outside the project who wants to check the published numbers on their own
machine, including the numbers where TraceJIT loses. It is written to be run without contacting the
maintainer, and it states up front what a reproduction can and cannot establish.

Nothing here asks you to trust a transcript. Every number in `benchmarks/` comes from a committed
script writing raw samples; if you cannot regenerate a number with the commands below, that is a
finding worth reporting.

## 1. What a reproduction establishes

| Established by a reproduction | Not established |
| --- | --- |
| The harness runs from a clean checkout and produces the same *decisions* (executed, reused, deoptimised) | The same wall-clock milliseconds on different hardware |
| The correctness oracle passes for every reused sample on your host | Anything about a workload you did not run |
| The direction of each comparison on hardware of your choosing | That a speedup generalises to another workload class |
| That a negative result (a loss) reproduces as a loss | That the project's claims are peer reviewed |

Wall-clock comparisons across different machines are not meaningful. Compare *within* your host,
interleaved, and report your host.

## 2. Host requirements

- Linux x86_64 with GNU libc, `ptrace` permitted (`tracejit doctor` prints `ptrace yes`).
- Rust stable 1.85 or newer, `cc`, `python3` 3.11+, `gzip`, `tar`, `sha256sum`.
- `bzip2`, `gzip`, `sed`, `sha256sum`, `readelf` for the workload table.
- Optional, for the competitive column: Firebuild (0.8.2 or 0.8.6.2) and `ccache` 4.10.2. Absent
  tools must be recorded as `not available` — never scored as a win.
- A Landlock ABI ≥ 3 kernel if you want to check the `PROVEN` path. Without it, `--enforce` never
  reuses; that is the documented behaviour, not a failure.

## 3. Build and check the tool itself

```bash
git clone https://github.com/Satwik-P28/tracejit
cd tracejit
git checkout v0.3.0-beta.1          # the published tag
cargo build --workspace --release
./target/release/tracejit doctor    # record this output verbatim
cargo test --workspace              # unit + regression suites
cargo test -p tracejit-cli --test linux_integration -- --nocapture
```

`doctor` output, `rustc --version`, `uname -a` and the filesystem type of the workspace belong in
your report. The integration suite compiles C fixtures with `cc` and needs a writable workspace.

## 4. The compressed workload table

```bash
python3 benchmarks/phase_af/build_tables.py --check     # tables match committed evidence
python3 benchmarks/phase_af/test_tables.py              # integrity tests
```

`--check` verifies that the tables in `paper/` and the documents match the raw JSON in
`benchmarks/results/`. It does not re-time anything; it tells you the published tables were not
edited by hand.

To re-time the workload table on your host:

```bash
python3 benchmarks/releases/run_release.py --runs 25 --warmups 3
```

This writes `benchmarks/releases/v<version>/results.json` with every raw sample, medians, p95,
bootstrap 95 % confidence intervals and the environment. `--runs`, `--warmups` and `--skip-delegated`
change scale or scope, never methodology.

## 5. A single honest end-to-end check

```bash
mkdir /tmp/tracejit-repro && cd /tmp/tracejit-repro
python3 -c "open('corpus.txt','wb').write(b''.join(b'line %06d\n' % i for i in range(200000)))"
export TRACEJIT_CACHE_DIR="$PWD/cache"

# native oracle, twice
/usr/bin/time -f 'native %e s' gzip -9 -n -k -f corpus.txt
rm corpus.txt.gz
/usr/bin/time -f 'native %e s' gzip -9 -n -k -f corpus.txt

# trace once, then reuse
rm corpus.txt.gz
/usr/bin/time -f 'cold %e s' tracejit run --contract allocator-entropy-v1 -- gzip -9 -n -k -f corpus.txt
rm corpus.txt.gz
/usr/bin/time -f 'warm %e s' tracejit run --json --contract allocator-entropy-v1 -- gzip -9 -n -k -f corpus.txt
```

Accept the run only if the warm report says `Reused` **and** `corpus.txt.gz` is byte-identical to a
fresh native `gzip` of the same input. A fast run that is not a hit is a miss, not a result.

The controlled contract is required here: `gzip` sets its output's timestamp, which the native
classifier refuses. That is the applicability difference the published table describes. Without the
contract, expect a refusal, and record it as a refusal.

## 6. Comparing against Firebuild and ccache

Follow the recorded commands in `benchmarks/releases/v0.3.0-beta.1/RESULTS.md`. Three rules:

1. Use the same input file for every tool, and re-create it from the committed generator before
   each sample.
2. Record the exact Firebuild configuration (`-s` for statistics, tuning files). Untuned Firebuild
   and tuned Firebuild are different results.
3. If a tool declines to cache a workload, report `declines` — do not substitute a different
   workload and do not drop the row.

## 7. Reporting

Open an issue with the `Benchmark reproduction` template and include:

- the published claim you tested (document and section), and its value;
- your `doctor`, `uname -a`, `rustc --version`, filesystem and CPU;
- the exact commands, the raw `results.json`, and the oracle comparison;
- your measured value with the confidence interval, and whether it agrees, disagrees, or is
  inconclusive on your hardware;
- for a disagreement: whether it is a correctness disagreement (a wrong hit), a decision
  disagreement (reused where the documentation says it should refuse, or vice versa) or a timing
  disagreement.

Correctness and decision disagreements are defects regardless of the hardware. Timing
disagreements are expected across hosts; report them anyway, because the *direction* is supposed to
hold and a flipped direction is a finding.

## 8. What will not be accepted as a reproduction

- a single timing sample, or a warm run that was a miss;
- a comparison across different machines, CPUs or cache states;
- a result that omits the correctness oracle;
- a benchmark edited to make the tool look better (see `docs/RESEARCH_GUIDELINES.md` §6);
- a report that redacts the environment.
