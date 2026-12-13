# TJ-EXP-002 — one live session (protocol, frozen before the session runs)

Two questions that TJ-EXP-001 could not settle because it had no live session. This protocol is
committed **before** any recorded run. The rules in §5 are the ones TJ-EXP-001 fixed in §5 of
`research/tj-exp-001-protocol.md`; nothing here weakens them.

| field | value |
| --- | --- |
| repo | `Satwik-P28/tracejit` |
| branch | `research/tj-exp-002-live-session` |
| base | `ed18578` (this branch is created from it; `main` is untouched) |
| predecessor | `research/tj-exp-001-reuse-audits.md` at `47f9d38`, branch `research/tj-exp-001-reuse-audits`, read-only, not edited |
| hypotheses | H1 key equivalence, H2 restore elision (as fixed in `research/b1-reuse-hypotheses.md` and audited by TJ-EXP-001) |
| spend | zero: local build, local runs, no external service |
| budget | one session; stop if the build alone exceeds 20 minutes |

## 1. Why a live session

TJ-EXP-001 measured two committed corpora. In both, the population was degenerate:

* H1: 0 conversion opportunities over 16 records, because every same-command pair differed in
  `FileMetadata`, and the two audit corpora are benchmark dumps, not a session.
* H2: 0 of 29 hits matched, because every hit in those corpora followed a deliberate output
  mutation, so the corpora sample only the make-rebuild side.

A session that controls the workspace and the environment can produce the missing populations. That
is the whole scope of this record. No product code changes.

## 2. Host, toolchain, cache

Recorded by the harness from the commands it runs (`uname`, `rustc --version`, `gcc --version`,
`hostname`, `/etc/os-release`, `stat -f`). Built at `ed18578` with
`cargo build --release --workspace`. Reuse is exercised with `--admission always`, because the
default policy (`never`) never consults the cache.

Mount properties matter and are recorded: the workspace is on `ext4` (`0xef53`); `overlayfs`
(`0x794c7630`) is refused by the output-filesystem allowlist, so no session directory is on
`/tmp` or `/var/tmp`. Both are `relatime`, which is why a repeated read of one input does not move
its `atime` after the first read. That is a property of this host and is reported as such.

## 3. The workload

`research/tj-exp-002/workload.c`, compiled by `gcc -O2` with two compile-time constants:

| shape | id | `-DTJEXP2_BLOCKS` | `-DTJEXP2_ROUNDS` | output | direct runtime |
| --- | --- | ---: | ---: | ---: | ---: |
| compute-heavy, small output | `w-small` | 1 | 16000 | 64 KiB | ~255 ms |
| restore-heavy, large output | `w-big` | 256 | 1 | 16 MiB | ~20 ms |

The program is allocation-free (the malloc path on this glibc probes `getrandom`, which makes a
workload `Nondeterministic` and disables reuse), calls `open`/`read`/`write`/`close` only, never
calls `getenv`, and computes its output from the input bytes alone. The calibration above was run
before this protocol was committed; the shapes are fixed here and do not change after it.

## 4. Run sequences

Every run uses one fixed environment, built with `env` from an empty environment, and a **regular
file** on stdin (`/dev/null`) because a pipe cannot be fingerprinted and disables reuse. The
environment is:

```
HOME, LC_ALL=C, PATH=/usr/local/bin:/usr/bin:/bin,
TRACEJIT_CACHE_DIR=<per-repetition cache>, TRACEJIT_PHASE_TIMING=1,
TRACEJIT_PHASE_TIMING_PATH=<per-repetition path>, TRACEJIT_DEBUG_LOOKUP=1
```

`TRACEJIT_DEBUG_LOOKUP` is supervisor instrumentation: it is removed from the child and filtered
out of the identity, so it cannot change the key it prints. All other names above are ordinary
application environment and are part of the key.

Each experiment runs three repetitions (reps 1–3), each with a **fresh cache and a fresh
workspace**, so no repetition borrows another's records. The workspace is `ws/` with
`input.bin` (16384 bytes, deterministic: the declared seed expanded by SHA-256) and, at the start of
every run, **no** `output.bin`. `output.bin` is removed after every run, so every run starts from
the same workspace state.

### 4.1 Experiment 1 (H1)

| step | command | policy | probe variable | expected |
| --- | --- | --- | --- | --- |
| `D` | `tracejit run --admission never -- w-small input.bin output.bin` | direct | absent | direct baseline `M` |
| `M1` | `tracejit run --admission always -- w-small input.bin output.bin` | always | absent | cold miss, records `R1` |
| `H1` | same as `M1` | always | absent | hit (control: the state is reusable) |
| `X2` | same, plus `TJ_EXP002_LIVE_PROBE=<value>` | always | **present** | the measured outcome |
| `X3` | same as `X2` | always | present | hit (proves the guards pass with the variable present) |
| `X4` | same as `M1` | always | absent | hit (proves `R1` is still valid) |

`D` is a direct run, so it never opens the cache. The probe variable is not read by the workload
(no `getenv` in the source) and was absent when `R1` was recorded.

**Outcome.** "Hit" or "miss", the lookup key of each run, the candidate count, and the guard result
on the run that hits (`guards passed/checked`; a failure would name its guard, expected and actual).
If it misses, the reason and the miss cost are reported.

**Guard comparison.** The two records `R1` (probe absent) and `R2` (probe present, written by `X2`
or `X3`) are compared under the **frozen TJ-EXP-001 §3 pairing rule**: group by
`(executable hash, argv, contract)`, then compare the multiset of non-demotable guard entries
(`fixed`) and the demotable entries (`EnvironmentValue`, `WorkingDirectory`, `RuntimeIdentity`,
`FilesystemContext`). A pair with equal `fixed` and differing demotable entries is one **conversion
opportunity**. Every difference between the two records is listed field by field, so the claim
"only the environment changed" is a measurement and not an assertion.

**Cost and pass rate.** `M` is the direct runtime from `D`, `H` the hit runtime from `H1`/`X3`, and
`V = guard_validation_ns + guard_recheck_ns` from a hit, all from the product's own phase timing.
The break-even pass rate an H1 conversion must reach is `p* = V / (M - R)` with `R = H - V`
(TJ-EXP-001 §2.4, carried over unchanged). The miss cost is the wall and reported runtime difference
between the miss run and the hit run at the same environment.

### 4.2 Experiment 2 (H2)

| step | command | policy | workspace at start | purpose |
| --- | --- | --- | --- | --- |
| `D` | `run --admission never -- w-big …` | direct | no output | direct baseline `M` |
| `C1` | `run --admission always -- w-big …` | always | no output | cold miss, records the execution |
| `H1` | same as `C1` | always | output from `C1` | first hit, the restore-cost sample |
| `H2` | same as `C1` | always | output from `H1` | second identical hit: destination already equals the recorded post-state |
| `H3…H13` | same as `C1` | always | output from the previous hit | repeats, so the population is not degenerate |

The destination is **not** reset between hits: from `H1` on, the file on disk is exactly what the
record says the post-state is. Each hit's pre-state is compared with the record's output artifact on
`type, mode, uid, gid, atime_ns, mtime_ns` (`strict`, the TJ-EXP-001 §4 rule) and on
`type, mode, uid, gid` (`content_owner`, amendment 2 of TJ-EXP-001) with the content compared by
SHA-256 across the session. `e` is `content_owner` matches / hits in the population; `strict` and
content-only are reported beside it.

**Measured terms.** For each hit: `runtime_ns`, `cas_restore_ns`, and the restore share
`cas_restore_ns / runtime_ns`. The restored file's size, mode, uid, gid, `atime` and `mtime` are
recorded before and after, together with the record's own artifact fields, so "the equality test is
derivable" is shown field by field and not inferred.

**Decision costs.** A metadata equality test costs one `stat` (measured); a content equality test
costs a full read of the destination (measured with `dd` of the destination to `/dev/null`, reported
as a read floor for the record's own hash). The record stores no size field, which is reported as a
fact about derivability.

## 5. Decision rules (carried from TJ-EXP-001 §5, unchanged)

* **H1 is killed** if the conversion-opportunity count is 0.
* **H1 survives to a prototype gate** only if the count is ≥ 1 **and** `p* < 1` on the measured
  workload. A count above zero where the hit already costs more than the direct run is reported as
  "population exists, economics refuse".
* **H2 is killed** if `e < 0.10` on every measured population.
* **H2 is not decidable** if the population is 0, or if every member is degenerate (fewer than 10
  cases, or a single workload whose `e` is explained by the harness rather than by the destination).
* A hypothesis may be killed and the kill recorded as corpus-limited. Both facts are stated.
* A hypothesis TJ-EXP-001 recorded as killed or not-decidable is **overturned** only if this
  session's population satisfies the rule above. The earlier record is not edited; the change is
  stated in this record and in its verdict table.

## 6. Exact commands

The harness is `research/tj-exp-002/run_session.py`. It builds the two workload binaries, runs the
sequences above, reads the phase file and the product's own SQLite records read-only, and writes
`research/tj-exp-002/session.json`. The deliverable's numbers come from that file and from nothing
else.

## 7. Reporting rules

* Every number is copied from `research/tj-exp-002/session.json`, which one command in this session
  wrote. No number is quoted from TJ-EXP-001 or from `crates/`.
* Every outcome carries its denominator: runs per repetition, repetitions, and hits in the
  population.
* Run-to-run noise is reported: median, min, max and the coefficient of variation per repetition
  and pooled, for hit runtime, restore cost and miss cost.
* Nothing is extrapolated to other workloads. No product change, no PR, no merge, no force-push.
