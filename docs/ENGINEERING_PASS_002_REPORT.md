# Engineering pass 002

Pass 001 fixed a harness defect and measured the engine, but shipped no Rust change. This
pass ships engine changes: an atomic restoration path for a single output, a versioned timing
model, and a non-vacuous qualification gate.

Nothing here is a claim about workloads other than the ones listed, on any host other than
this one, and none of it is published.

## 1. Pass 001 preserved

| check | result |
| --- | --- |
| `git status --short` | clean |
| branch / head | `engineering/freebuff-major-pass-001` / `59d65a8` |
| `git log -15 --oneline` | the 15 commits of `6657b399..59d65a8` |
| `git remote -v` | `origin  https://github.com/Satwik-P28/tracejit.git` |
| push | **pushed** to `origin/engineering/freebuff-major-pass-001`; `git` reported `[new branch]` |
| bundle | `tracejit-pass001.bundle`, 5 555 750 bytes, complete history, `sha256 269d50ef96106675e769e92954d64560afa8437c18b51e32c48baf1ece2fb408` |
| patch | `tracejit-pass001.patch`, 762 455 bytes, `sha256 c3a278d548156ba763d336cd85d8cf6e63698169a854f10661d1d94d4f9f782e` |

`git bundle verify` reported `The bundle records a complete history` and listed
`59d65a8… refs/heads/engineering/freebuff-major-pass-001`. No force-push was used, and the
previous branch was not rewritten, merged or deleted.

The draft PR could not be opened: this session can push a branch but has no tool that creates
a pull request. The branch is on GitHub, so the PR can be opened from
`https://github.com/Satwik-P28/tracejit/pull/new/engineering/freebuff-major-pass-001`.

Pass 002 branches from `59d65a8` as `engineering/freebuff-major-pass-002`. It merges with
`origin/main` without conflicts: `git merge-tree` produced no conflict output, and the branch
differs from `origin/main` by 19 files before this pass (8 263 insertions).

## 2. Actual Rust changes

### 2.1 A single output is one atomic mutation (`tracejit-cache`)

`Cache::restore_outputs` ran every restoration as a journalled transaction: stage, persist a
durable restore intent naming every planned backup, create a private backup namespace,
hard-link every existing destination, rename each staged file, unlink the backups, remove the
namespace, clear the intent.

With exactly one output that machinery has nothing to describe. One destination is mutated by
one `rename(2)` (or one `unlink(2)`), so the workspace is either exactly the caller's
pre-state or exactly the staged, verified result:

* there is no earlier output to roll back to, so no backup is needed;
* there is no half-applied set to repair, so no durable intent is needed;
* a hard kill can only land before the mutation (pre-state untouched) or after it (complete
  result), so the next run needs no recovery marker.

The intent was one of the two dominant durability costs Pass 001 measured (`fdatasync` of the
staged bytes and of the intent). The atomic path removes the intent's serialization, write,
`sync_data`, rename and directory fsync, and the namespace's creation, ownership token,
`sync_all` and removal. The staged-bytes `sync_data` (durability of the bytes before the
rename) and the destination-parent directory fsync are kept.

Preconditions, the restore lock, the fail-closed refusals, the TOCTOU window and the
journalled path are unchanged. The path is recorded as `restore.path` in the profile.

### 2.2 Restoration operations are measured separately (`tracejit-cache`)

`TRACEJIT_RESTORE_PROFILE=1` now records a `RestoreTimings` per call: lock, preconditions,
staging (with CAS open/read, content hashing, temp creation, temp write, `sync_data`, metadata
replay), directory sync, backup namespace creation and links, intent serialization, intent
sync, apply, cleanup, and `other_ns`. `measured: false` means the numbers are **unavailable**,
not zero. `RestoreTimings::defects` detects a bucket larger than its call, exclusive buckets
that sum to more than the call (double counting), and a staging interval smaller than one of its
own buckets.

Measured on 150 atomic single-output restores (median): total 1.541 ms, staging 1.008 ms
(`sync_data` 0.949 ms, CAS load 0.006 ms, hashing 0.001 ms, metadata 0.018 ms), directory
sync 0.369 ms, apply 0.024 ms, backup / intent / cleanup 0.000 ms.

### 2.3 Versioned timing accounting (`tracejit-core::timing`)

Pass 001 found that the flat `PhaseTimings` record is easy to misread: several intervals are
not additive with `runtime_ns`, one is captured after it, and `process_startup_ns` is derived
from a tick-quantized `/proc/self/stat` field. `PhaseTimings` now carries `schema` (1 for every
record written before it, so no existing field is reinterpreted), `restore_recovery_ns` and the
nested `restore` profile.

`timing::PHASES` classifies every field as measured / inclusive / exclusive / quantized and
places it inside, before, after or outside `runtime_ns`. `timing::validate` reports a bucket
larger than the hit interval, exclusive buckets that sum to more than it, a restore profile
larger than its `cas_restore_ns`, and nested restore defects. `timing::describe` publishes the
classification, the inside/outside split, `residual_ns` and the `not_additive` list next to the
raw numbers, under `"timing"` in `tracejit run --json`. The quantized startup is never part of
the decomposition. Regression tests pin the legacy schema, the round trip, the partition, a
bucket larger than the runtime, double counting and an oversized restore profile.

The recovery interval is recorded only when phase timing is on, and only on the run that
retraces after it: that path has no hit interval to decompose, so it carries a record with
that one interval rather than a record of zeros.

## 3. Non-vacuous CI qualification

`benchmarks/differential/fuzz.py` now assigns exactly one category per case:

`VERIFIED_REUSE`, `VERIFIED_DEOPTIMIZATION`, `EXPECTED_REFUSAL`, `INCORRECT_REUSE`,
`INCORRECT_EXECUTION`, `INCONCLUSIVE`, `ENVIRONMENT_UNSUPPORTED`.

A refusal is never `ok`. Correctness qualification requires a verified case, no incorrect case
and no inconclusive or unsupported case; `--require-reuse` also requires a `VERIFIED_REUSE`.
An environment probe runs `/bin/true` first: if the engine cannot run here at all, every case is
`ENVIRONMENT_UNSUPPORTED` and the run fails, instead of reporting an unsupported host as a
passing correctness check.

`benchmarks/differential/test_qualification.py` is the negative control for the gate itself:
a refusal-only run cannot pass a reuse gate, a mismatching oracle fails, a missing result
fails, a wrong child status fails, and an unsupported environment is not represented as
correctness verification. A non-vacuous control must still pass, so the gate is not a constant
`false`. It runs without the engine; the workflow runs it **before** the corpus, so a later
`PASS` is not a pass of an unqualified gate.

## 4. Paired measurement

Both arms are built with `cargo build --release` from a clean `git archive` of `59d65a8` and
from this tree. Each arm gets an independent cache root and an independent workspace, the same
bytes and an equivalent pre-state (the recorded output is absent) before every measured hit,
and the arms alternate order per sample. Every sample is a warm run the engine served as
`Reused`; a refusal is recorded as a refusal, not as a zero. 30 paired samples per workload.

| workload | baseline | candidate | paired difference (median, 95% CI) | ratio |
| --- | --- | --- | --- | --- |
| single-copy-1k | 3.309 ms | 2.289 ms | **−1.019 ms** [−1.204, −0.946] | 0.693 |
| single-copy-1m | 5.123 ms | 4.067 ms | **−1.109 ms** [−1.228, −0.964] | 0.782 |
| single-negative | 3.678 ms | 2.342 ms | **−1.245 ms** [−1.475, −0.989] | 0.652 |
| multi-copy (control) | 5.219 ms | 4.412 ms | −0.043 ms [−0.508, +0.245] | 0.989 |
| stdout-filter-1m (control) | 1.864 ms | 1.913 ms | +0.030 ms [−0.007, +0.237] | 1.016 |

The single-output workloads improve by 20–35% of a hit's internal runtime with a confidence
interval below zero. The two-output and no-output controls have intervals that include zero;
the journalled path was not changed. The `multi-copy` difference is not a speedup: its interval
includes zero and the path is untouched.

`runtime_ns` is the in-process hit interval, not wall time (process startup dominates wall
time). Every measured hit was paired; no sample was dropped.

### Economic series (median, per arm)

| workload | arm | native/direct | cold discovery | first reuse | steady state | invalidation |
| --- | --- | --- | --- | --- | --- | --- |
| single-copy-1k | baseline | 2.370 | 3.349 | 8.404 | 3.309 | — |
| | candidate | 2.858 | 2.231 | 2.779 | 2.289 | — |
| single-copy-1m | baseline | 18.550 | 5.201 | 5.090 | 5.123 | — |
| | candidate | 15.279 | 4.125 | 4.152 | 4.067 | — |
| multi-copy | candidate | 2.924 | 4.705 | 5.723 | 4.412 | — |

"Direct" is the engine's own measured direct-dispatch cost (`baseline_runtime_ns`), which
includes the trace overhead; it is not a raw native wall clock. Cumulative cost across 5/10/25/50
invocations is an **arithmetic projection** of the measured cold run plus `n − 1` measured
steady-state hits, recorded next to each component; it is not a separately measured sequence.
For `single-copy-1m` that projects 20.4 / 40.7 / 101.7 / 203.4 ms against 76.4 / 152.8 / 382.0 /
764.0 ms of direct dispatch. For `multi-copy` it projects 22.4 / 44.4 / 110.6 / 220.9 ms against
14.6 / 29.2 / 73.1 / 146.2 ms, i.e. tracing **loses** on that small multi-output workload at
every count, which is the expected economic control, not a regression from this pass.

The invalidation columns are present in the artifact but their run was not stable enough to
quote: the mutation is followed by a cold re-record in the same arm, so the recorded value is
not a clean "notice the change" cost. It is reported as a limitation rather than a number.

Two workloads refused one lookup at the start of a fresh cache root, for both arms, before any
measurement; those pairs are discarded as warm-up and recorded in `warmup_decisions`. Every
reported sample is a steady-state hit. The cause was not established in this pass.

## 5. Admission: no change

The production policy is unchanged. `never` is the default because replaying a record whose
nondeterministic inputs the engine cannot observe was a correctness defect; `always` and `auto`
are explicit opt-ins. This pass measured a *cost* change, not a policy change: a steady-state
hit on a single-output workload is 1.0–1.2 ms cheaper, so the cumulative break-even falls by
roughly that amount (`(C − H) / H` moves). That shift is in the direction of admitting, but it
is not evidence that any particular policy is better on held-out sessions, and this pass did not
collect held-out regret. Adding a model on the strength of a cost improvement it did not fit
would be exactly the kind of change the brief forbids. No engine decision path was touched, so
admission cannot promote a record, bypass a guard or change a classification.

## 6. Eligibility: a counterexample, not an extension

The Pass 001 census reported `fstat` on an inherited descriptor as unmodelled in 16 workloads.
`benchmarks/pass002/eligibility_fstat.py` tests whether that is worth admitting.

**Counterexample (measured).** A C fixture calls `fstat(0)` and writes the reported size to its
own output. The run reads a regular file; another process appends to that file; the warm run is
compared with a fresh native twin:

| recorded output | native output | warm decision | warm output |
| --- | --- | --- | --- |
| `086` | `807` | `Executed` (refused, `Guarded`) | `807` |

The value changed while nothing the process did changed. The recorded bytes are stale, the
engine refuses, and the refusal produces the native bytes. Modelling an inherited descriptor's
`fstat` as "just its flags" would replay 086.

**The pipe is not safe either (measured).** The same program reporting the inherited pipe's
inode produced two different inodes on two runs with identical stdin bytes (`206113`, `606113`),
so a recorded identity is stale on reuse. The narrow class that *would* be safe — a content
guard that compares the whole returned structure at replay — is not implemented; a descriptor
metadata guard, a dependency representation and a native oracle are a full lifecycle, and this
pass does not have the budget to test it below the safety bar.

**Census (measured on 16 commands).** 12 of 16 report inherited-descriptor metadata as their
*only* unmodelled observation (`bzip2`, `md5sum`, `sha256sum`, `sed`, `wc`, `sort`, `head`,
`tail`, `cut`, `cat`, `ls`, `find`). Admitting it would remove 12 classification errors and
would make those workloads *eligible* — but the counterexamples show that the observation is
not reproducible without a guard, so the honest count of newly **reusable** workloads is 0.
The census also found two unmodelled calls in `cp` that were not in the Pass 001 aggregate:
`copy_file_range` (326) and `ioctl(TIOCGWINSZ)` (16, `EOPNOTSUPP`).

Remaining classes are not measured here: anonymous pipe (counterexample above), named pipe,
socket, terminal. All remain fail-closed.

## 7. Qualification

| gate | result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -D warnings` | exit 0 |
| `cargo test --workspace --no-fail-fast` | exit 0; 92 integration tests, 7 new timing tests and 4 new restore tests, 0 failed, 1 ignored |
| `cargo +1.89.0 test --locked --workspace` | exit 0 (MSRV) |
| `TRACEJIT_REQUIRE_PROVEN=1 cargo test -p tracejit-cli --test linux_integration -- restore` | 8 passed, 0 failed, including `a_single_output_restore_is_atomic_across_a_kill_and_leaves_no_marker` |
| `python3 -m unittest benchmarks/differential/test_qualification.py` | 10 passed |
| `cargo build --release` | exit 0 |

The new integration test stops a real process after staging and before the single rename,
asserts the exact state (the caller's pre-state, **no** restore intent, **no** backup link),
kills it with `SIGKILL`, and requires that the next run restores the recorded bytes, leaves no
backup and no marker, and that a later run reuses. The six journalled boundaries still pass.

## 8. Rejected candidates

| candidate | verdict |
| --- | --- |
| Remove the staged `sync_data` | **rejected**: the bytes must be durable before the rename |
| Remove the parent directory fsync | **rejected**: the rename's durability depends on it |
| Let a refusal-only run pass the differential gate | **rejected**: pinned by a negative control |
| Admit `fstat` on an inherited regular file | **rejected**: the value is stale (counterexample) |
| Admit `fstat` on an inherited pipe | **rejected**: the identity changes per pipe (measured) |
| Add the quantized startup to the decomposition | **rejected**: the validator and tests refuse it |
| Treat the restore profile as measured when profiling is off | **rejected**: `measured: false` |
| Change the default admission policy on the new cost | **rejected**: no held-out evidence |
| Run the defects check on the hot path without profiling | **rejected**: measured after the first lab run, gated |

## 9. Evidence and reproduction

* `benchmarks/results/pass002/restore/restore-profiled.json` — every sample, per arm, with
  decisions, hit times, the restore profile and the economic components.
* `benchmarks/results/pass002/eligibility/eligibility-fstat.json` — the counterexample, the
  pipe identity measurement, the blind case and the 16-command census.
* `python3 benchmarks/pass002/restore_profile.py --baseline /tmp/pass001-baseline/target/release/tracejit --candidate target/release/tracejit --samples 30`
* `python3 benchmarks/pass002/eligibility_fstat.py --binary target/release/tracejit`
* `python3 -m unittest benchmarks/differential/test_qualification.py -v`

## 10. Limitations

* One shared 2-vCPU host, overlayfs; `fdatasync` varies by about 6× between runs. The paired
  design and the intervals are what make the 1 ms differences reportable; a single run is not.
* No `strace` here, so the restore's own syscall split is inferred from the per-operation
  profile, not traced.
* `native` here is the engine's direct dispatch, not a raw wall clock, and `runtime_ns` is the
  in-process hit interval.
* The cumulative figures are projections of measured components, not measured sequences.
* The first lookup in a fresh cache root was refused once on both arms; the cause is not
  established and those pairs are discarded, not reported.
* The new integration test and the restore set ran under `TRACEJIT_REQUIRE_PROVEN=1` on this
  host; the full suite ran with the default policy. Hosted CI was not executed (nothing is
  pushed yet at the time of the measurement).
* Eligibility: three of the five descriptor classes are not measured here.
* No PR was opened (no tool for it); the branch is pushed.
