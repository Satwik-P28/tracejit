# Reproducibility

## Entry point

```bash
cargo build --release --workspace
benchmarks/reproduce.sh                 # all suites
benchmarks/reproduce.sh gates tail      # selected suites
```

`benchmarks/reproduce.sh`:

1. Checks that `cargo`, `python3` and `cc` exist and builds the workspace if the release binary is
   missing.
2. Runs each requested suite, reporting a missing tool or an unavailable corpus as a skip rather than
   a pass, and continuing after a failure. The exit status is non-zero if any suite failed.
3. Writes `benchmarks/results/generations8/provenance.json`: UTC timestamp, suites, repository
   commit/branch/dirty flag/`main` commit, binary path + SHA-256 + `--version`, contract version,
   kernel/machine/CPU count/Python/Rust/glibc, seed, and a digest of every artifact in the results
   directory.

A number without a provenance record is not evidence in this project.

## Suites

| suite | command | produces |
| --- | --- | --- |
| `gates` | fmt, clippy, workspace tests, Linux integration, safe-default acceptance | — |
| `contract` | `cargo test -p tracejit-cli --test phase8_safe_default` | — |
| `hotpath` | `hotpath/profile.py --label reproduction --observations 15` | `hotpath-reproduction.json` |
| `tail` | `admission/tail.py --invocations 300 --repeats 3` | `admission-tail.json` |
| `restore` | `generations7/restore/fault_matrix.py` | `restore-faults.json` |
| `storage` | `storage/holdout.py ${P8_REVISIONS:-20}` | `storage-arms.json` |

The storage suite needs a historical repository and skips without one:

```bash
git clone --depth 50 --single-branch https://github.com/bitcoin/bips /tmp/p8-bips2
P8_REPO=/tmp/p8-bips2 benchmarks/reproduce.sh storage
```

## Measurement hygiene learned the hard way

- **Instrumentation variables are part of the identity.** `TRACEJIT_PHASE_TIMING`,
  `TRACEJIT_GUARD_PROFILE` and `TRACEJIT_PHASE_TIMING_PATH` are inherited by the child, so they are
  hashed into the execution identity. Setting them only on the runs that are supposed to hit produced
  a stream of misses and an empty phase file. Every run in a population must carry identical values,
  including the same phase path (which is why the profile script reuses one path and overwrites it).
- **Never time with `--json`.** The report serialises captured stdout/stderr as integer arrays;
  measuring that measures serde, not the engine.
- **One population per cache state.** Each arm gets a fresh `TRACEJIT_CACHE_DIR`; repeats within one
  population are not independent samples.
- **Alternate arms within one loop.** On a shared 2-vCPU VM the absolute median moves by tens of
  percent between minutes; `hotpath/compare.py` alternates A/B per observation, asserts identical
  stdout on every pair, and reports paired ratios plus min/median/p95.
- **`min` is reported next to the median**, because scheduling noise only adds time.

## What "independent" means here

The BIPs corpus was cloned after the Phase 7 codec was frozen, and it did not participate in any
design decision. That makes it a holdout for the *codec*. It is not an independent reproduction by
another person or machine: no second host, no CI runner and no external operator took part, and the
report does not describe it as such.
