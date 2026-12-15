# TJ-ECON-001 — measured cost decomposition of benign local workloads and synthetic instances

Status: **frozen before any run of this study.** This file and the two scripts beside it are one
freeze commit, and that commit is the last commit before the first measured run. Nothing in §1–§8
changes after the freeze; corrections go to §9 as dated amendments. **The scripts in that commit
are the pilot harness.** The evidence came from the harness committed in `9afbf98`, not from that
pilot harness; its amended form has no commit before the measurement, and no commit shows that
harness existing before the measurement. The pilot in `evidence/pilot-raw.json` is the only
committed support for A1's chronology. **The freeze covers `PROTOCOL.md` only**, not the two
scripts. §9 A1 records the change and `REPORT.md` §8 records the provenance.

| item | value |
| --- | --- |
| Question | Where does the per-invocation cost of a benign local workload go, and does that split explain the measured break-even? |
| Base | branch point `main` `082cc980f2c5b3e8840a7f6a1176cb06ec8552ff`; `origin/main` is `b8ea79c236f48a5f280fdb55429f22ee3e86b259`, four merges ahead (19 files, no product code) |
| Branch | `research/tj-econ-001-cost-decomposition` |
| Unit of work | `research/tj-econ-001/` only |
| Product code | **not modified**. No admission rule, threshold, guard, classifier or default changes |
| Instrumentation | the engine's own opt-in phase timing (`TRACEJIT_PHASE_TIMING=1`, `TRACEJIT_PHASE_TIMING_PATH`), already in the tree; no new timing code |
| Spend | zero. No paid API, no network target, no external service |
| Merge | draft PR only |

## 1. Question and unit

For one workload and one invocation, the wall time of `tracejit run` is split into the phases the
engine already records: process startup, CLI parse, identity preparation, cache preparation, SQLite
open and schema, lookup key, SQLite query, record decode, guard validation, guard recheck, CAS
restore, stdio replay, decision persist and presentation. The native execution of the same command
is measured separately, as is the cold traced run.

The unit is **one invocation, wall clock, nanoseconds, on this host**. Every reported quantity is a
median over the invocations of one arm. No quantity is a lower bound and none is extrapolated to
another host.

## 2. Workloads and synthetic instances

All inputs are **synthetic instances**: byte strings generated locally by a fixed 64-bit linear
congruential generator (seed `0x243F6A8885A308D3`, the seed the Phase 11 census uses), at 64 KiB,
1 MiB and 16 MiB. No downloaded data, no network target, no repository file is used as input.

| workload | command | instance | output |
| --- | --- | --- | --- |
| `true` | `/bin/true` | none | none |
| `gzip-c-64k` | `gzip -c in-64k.bin` | 64 KiB | stdout |
| `gzip-c-1m` | `gzip -c in-1m.bin` | 1 MiB | stdout |
| `gzip-c-16m` | `gzip -c in-16m.bin` | 16 MiB | stdout |
| `gzip-k-1m` | `gzip -kf in-1m.bin` | 1 MiB | file `in-1m.bin.gz` |
| `wc-1m` | `wc -c in-1m.bin` | 1 MiB | stdout |
| `cat-1m` | `cat in-1m.bin` | 1 MiB | stdout |
| `sed-1m` | `sed -e s/[0-9]/#/g in-1m.bin` | 1 MiB | stdout |

These are benign: they read a local file, write stdout or one local file, open no socket and start
no child. A workload that the engine refuses is **reported as refused with its reasons** and is
never replaced by another workload.

## 3. Procedure

Per workload, in one fresh working directory and one fresh cache directory:

1. Write the instance file(s) once.
2. **Native arm:** run the command directly (no `tracejit`), 10 times. The output file, if any, is
   removed before each run.
3. **Traced arm:** run `tracejit run --json --admission always -- <command>`, once cold and then
   10 times warm. The output file, if any, is removed before each run. The cache is not cleared
   between the cold and warm runs.

Environment for the traced arm: `TRACEJIT_CACHE_DIR` (fresh per workload), `TRACEJIT_PHASE_TIMING=1`,
`TRACEJIT_PHASE_TIMING_PATH` (one fixed path per workload, outside the working directory), and
`GLIBC_TUNABLES=glibc.malloc.tcache_count=0` (the setting the Phase 11 census uses). Every other
`TRACEJIT_*` variable is removed. The same environment is used for every invocation of the arm, so
the phase variables are the same part of the cache identity in every run.

Wall time is measured around the child process with `time.perf_counter_ns`. The phase file is
deleted before each traced run and read after it.

## 4. Gates

A workload enters the decomposition only when **all** of these hold:

- every warm run reports `cache_decision = Reused`;
- every warm run's stdout bytes, exit status and output-file bytes equal the native arm's;
- every warm run writes a phase file.

A workload that fails a gate is reported as refused or as a gate failure, with the engine's own
reasons, and is excluded from the decomposition. No row is repaired, imputed or replaced.

## 5. Measured quantities

| symbol | definition |
| --- | --- |
| `D` | median native wall time of the direct command |
| `C` | wall time of the cold traced run |
| `H` | median wall time of the warm (hit) runs |
| `P_i` | median of phase `i` over the hit runs |
| `S` | `sum_i P_i`, the accounted hit cost |
| `U` | `H - S`, the unaccounted hit cost |
| `fixed` | `process_startup_ns + cli_parse_ns + cache_prepare_ns + sqlite_open_ns + sqlite_schema_ns + lookup_key_ns + sqlite_query_ns` |
| `delivery` | `guard_validation_ns + guard_recheck_ns + cas_restore_ns + stdio_replay_ns` |

Break-even uses the harness definition already in the repository:
`max(1, ceil((C - D) / (D - H)))` when `D > H`, and "never" when `D <= H`.

## 6. Hypotheses and decision rules

| id | hypothesis | accepted when |
| --- | --- | --- |
| H1 | on a hit, validation and delivery dominate | `delivery / H > 0.5` for at least half of the admitted workloads that produce output |
| H2 | for a tiny workload the fixed supervisor cost exceeds the native work | for `true`, `fixed > D` |
| H3 | the phase record accounts for the hit wall time | `U / H <= 0.10` for every admitted workload |
| H4 | the decomposition explains the break-even | the sign of `D - H` and the predicted break-even agree with the same quantities computed from `D`, `C`, `H` alone (they are the same numbers, so this is a consistency check, not a prediction) |

H4 is stated as a consistency check on purpose: the decomposition cannot predict a break-even it
does not measure. A disagreement is a defect in the record, not a finding.

## 7. What this cannot establish

- Nothing about another host, kernel, libc or CPU. One host, one operator, one session.
- Nothing about workloads that allocate, read clocks, use sockets or start children; those are
  refused by design and are outside this study.
- Nothing about the product's admission rule. The decomposition is descriptive.
- The phase boundaries are the engine's own; a phase that is charged to the wrong bucket is
  invisible to this study.

## 8. Reproduction

```bash
cargo build --workspace --release
python3 research/tj-econ-001/measure.py --binary target/release/tracejit \
  --out research/tj-econ-001/evidence/raw.json
python3 research/tj-econ-001/analyze.py --raw research/tj-econ-001/evidence/raw.json \
  --out research/tj-econ-001/evidence/analysis.json
```

## 9. Amendments

### A1 — 2026-12-14, before the study run: the timing arm uses the default presentation

A pilot run of the frozen harness (168 rows, kept as `evidence/pilot-raw.json`) failed every gate.
Two causes, both in the harness and the presentation, not in the engine:

1. The gate compared the CLI's `--json` stdout to the native command's stdout. Under `--json` the
   CLI prints its report, and the child's stdout travels inside it as `stdout_bytes`; the two
   streams are different by construction. The gate now compares the report's `stdout_bytes` (census
   arm) or the process stdout (timing arm) to the native stdout.
2. `--json` serializes the captured stdout as a JSON byte array. On the 16 MiB workload that
   presentation took 579.7 ms of a 633.2 ms hit, while the engine's own `runtime_ns` was 16.1 ms.
   That cost belongs to the JSON format, not to the hit path, and it would dominate the
   decomposition. Note: that figure is one pilot invocation, not a median as §1 requires; the ten
   warm pilot medians are 694.499 ms hit, 625.778 ms presentation and 18.470 ms `runtime_ns`.

Therefore the study has two arms:

- **Census arm** (`--json`, one cold and one warm run per workload, fresh cache): records the
  engine's decision, classification and refusal reasons. It is not timed.
- **Timing arm** (default presentation, 10 native runs, one cold and 10 warm traced runs, fresh
  cache): the child's stdout is the process stdout and the report text is on stderr. A warm run
  counts as a hit only when stderr carries the `cache          HIT` line, its stdout bytes and exit
  status equal the native arm's, and it wrote a phase file.

Working directories are created on the workspace filesystem (ext4), not `/tmp`, because `/tmp` is
overlayfs and the engine refuses file outputs there (`output filesystem type 0x794c7630 is outside
the supported allowlist`). The scratch directory is removed after the run and is never committed.

The unit, the workloads, the quantities and the hypotheses are the frozen ones. **The gates are not
unchanged:** gate 1 is now evaluated on the census run and on the `cache HIT` stderr line of each
timed warm run, not on `cache_decision` from the timed runs themselves. Gate 2's output-file clause
is unchanged but is never exercised, because every admitted workload writes stdout only.

The amended harness is committed with the evidence in the result commit (`9afbf98`); it has no
commit of its own before the measurement. The freeze at `90d69c0` holds `PROTOCOL.md` and the two
pilot scripts; the freeze guarantee covers `PROTOCOL.md` only, and those scripts cannot produce the
committed evidence.

Note, recorded after the run: the repair chain rewrote A1 in place, so its pre-run wording at
`9afbf98` (blob `495cd997…`, saying the gates were unchanged) no longer exists in this file.
