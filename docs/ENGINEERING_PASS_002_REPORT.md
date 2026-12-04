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

Measured on the candidate arm (30 profiles per single-output workload, so 90 atomic and 60
journalled profiles; medians):

| workload | total | staging | `sync_data` | directory sync | apply |
| --- | --- | --- | --- | --- | --- |
| single-copy-1k | 1.641 ms | 1.112 ms | 1.019 ms | 0.455 ms | 0.025 ms |
| single-copy-1m | 4.160 ms | 3.496 ms | 2.562 ms | 0.565 ms | 0.036 ms |
| single-negative | 1.399 ms | 0.927 ms | 0.856 ms | 0.382 ms | 0.023 ms |

Staging is inclusive of `sync_data`. Backup, intent and cleanup are 0 on the atomic path, as
the pass predicts. The multi-output control still records the journalled profile and the
no-output control records none. These tables are printed by
`python3 benchmarks/pass002/report_tables.py` from the committed artifact, not transcribed.

### 2.3 Versioned timing accounting (`tracejit-core::timing`)

Pass 001 found that the flat `PhaseTimings` record is easy to misread: several intervals are
not additive with `runtime_ns`, one is captured after it, and `process_startup_ns` is derived
from a tick-quantized `/proc/self/stat` field. `PhaseTimings` now carries `schema` (1 for every
record written before it, so no existing field is reinterpreted), `restore_recovery_ns` and the
nested `restore` profile.

`timing::PHASES` classifies every field as measured / inclusive / exclusive / quantized and
places it inside, before, after or outside `runtime_ns`. Each spec carries its own accessor, so
a classified field cannot be read as zero. `timing::validate` reports a bucket larger than the
hit interval, exclusive buckets that sum to more than it, a restore profile larger than its
`cas_restore_ns`, and nested restore defects. `timing::describe` publishes the classification,
the inside/outside split, `residual_ns` and the `not_additive` list next to the raw numbers,
under `"timing"` in `tracejit run --json`. The quantized startup is never part of the
decomposition. A field that has not happened when the JSON is printed (`present_ns`, because
the presentation is what prints it) is listed under `timing.not_measured` and left out of both
bucket lists, rather than reported as a measured zero. Regression tests pin the legacy schema, the round trip, the partition, a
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
| single-copy-1k | 4.642 ms | 2.563 ms | **−1.466 ms** [−4.341, −0.978] | 0.624 |
| single-copy-1m | 7.864 ms | 6.156 ms | **−0.809 ms** [−2.660, −0.578] | 0.859 |
| single-negative | 3.451 ms | 2.297 ms | **−1.151 ms** [−1.429, −0.993] | 0.669 |
| multi-copy (control) | 3.802 ms | 3.698 ms | −0.120 ms [−0.136, −0.059] | 0.968 |
| stdout-filter-1m (control) | 1.768 ms | 1.769 ms | −0.002 ms [−0.031, +0.024] | 0.999 |

The three single-output workloads improve with a confidence interval below zero: −1.466 ms
(−31.6% of the baseline hit), −0.809 ms (−10.3%) and −1.151 ms (−33.4%). The no-output control
is unchanged (its interval includes zero). The journalled control moves by −0.120 ms (−3.2%)
with an interval below zero, although this pass does not change that path: it pays one extra
`len()` check, not 3%, so the difference is not explained by the change. It is recorded as an
unexplained small shift, not as a supported speedup, and the journalled path is not claimed to be
faster.

Absolute levels are not comparable across runs on this shared host. An earlier run of the same
script and the same binaries measured 3.309/2.289 ms for `single-copy-1k` where this artifact
measures 4.642/2.563 ms (a 40% shift), so the claim here is the *sign and the paired confidence
interval*, not the level. Within the reported run the pairing is balanced (the arms alternate order
per sample) and the interval is the median paired difference.

`runtime_ns` is the in-process hit interval, not wall time (process startup dominates wall
time). Every measured hit was paired; no sample was dropped.

| workload | samples | refusals | warm-up decisions |
| --- | --- | --- | --- |
| all five workloads | 30 | baseline 0, candidate 0 | baseline `Executed`, candidate `Executed` |

Every workload, including the journalled control, served every sample as a warm `Reused` hit and
refused none. All five refused exactly one lookup at the start of a fresh cache root on both arms,
before any measurement; those pairs are discarded as warm-up and recorded in `warmup_decisions`.
The cause was not established in this pass. (An earlier version of this report said "two
workloads"; the artifact records it for all five, and this number is now generated from it.)

### Cumulative cost

The projected cost of 5 / 10 / 25 / 50 invocations is `cold + (n − 1) × steady state`, an
arithmetic projection of two measured components, recorded next to them in the artifact:

| workload | arm | 5 | 10 | 25 | 50 |
| --- | --- | --- | --- | --- | --- |
| single-copy-1k | baseline | 24.0 ms | 47.2 ms | 116.8 ms | 232.8 ms |
| | candidate | 13.0 ms | 25.8 ms | 64.3 ms | 128.4 ms |
| single-copy-1m | baseline | 40.4 ms | 79.7 ms | 197.7 ms | 394.3 ms |
| | candidate | 30.1 ms | 60.9 ms | 153.2 ms | 307.1 ms |
| single-negative | baseline | 17.3 ms | 34.6 ms | 86.3 ms | 172.6 ms |
| | candidate | 11.5 ms | 23.0 ms | 57.4 ms | 114.9 ms |
| multi-copy (control) | baseline | 19.0 ms | 38.1 ms | 95.1 ms | 190.1 ms |
| | candidate | 18.6 ms | 37.1 ms | 92.6 ms | 185.0 ms |
| stdout-filter-1m (control) | both | 8.8 ms | 17.7 ms | 44.2 ms | 88.4 ms |

This is a projection, not a measured sequence, and it is only as trustworthy as the
steady-state hit it multiplies. The artifact's *native* comparison column is **not usable**: for
`stdout-filter-1m` it reports a 5-invocation native cost of 8.8 ms while its own
`native_execution_ns` is 9.570 ms, so the two disagree by 5×. The block is preserved in the raw
artifact and the defect is named here rather than repaired by hand; the *trace* column above is
derived from the same components as the paired table and is internally consistent.

The invalidation probe is a single run per arm (n = 1), taken after a dependency is mutated and
before any cold re-record: for `single-copy-1k` both arms decide `Deoptimized` (2.531 / 2.487 ms),
for `single-copy-1m` 14.965 / 17.101 ms, and for `single-negative` both arms decide `Reused`
(3.118 / 3.925 ms). That last row measures nothing useful: the negative fixture never reads
`in.txt`, so mutating it does not invalidate the record. With n = 1 these numbers are recorded as
probes, not as medians, and no conclusion is drawn from them.

## 5. Admission: evaluated, not changed

`crates/tracejit-core/examples/pass002_admission.rs` evaluates the existing policies (their
constants come from earlier passes, so this is a held-out evaluation of them) on a session per
workload built from the *measured* components above: 10 invocations, the first a cold run and
the rest steady-state hits. The session is synthetic (one measured hit repeated), and no policy
was fitted on it.

Total cost on the 10-invocation sessions, candidate arm (`Always` is the offline oracle unless
stated):

| workload | `Always` | `CurrentAuto` | `Never` | auto's regret |
| --- | --- | --- | --- | --- |
| single-copy-1k | 25.84 ms | 28.64 ms | 28.64 ms | 2.80 ms |
| single-copy-1m | 60.87 ms | 76.82 ms | 221.04 ms | 15.95 ms |
| single-negative | 23.00 ms | 25.95 ms | 25.95 ms | 2.95 ms |
| stdout-filter-1m | 17.69 ms | 103.24 ms | 103.24 ms | 85.56 ms |
| multi-copy (control) | 37.09 ms | 31.03 ms | 31.03 ms | −6.05 ms |
| **mixed (all five)** | **164.48 ms** | **265.68 ms** | 409.91 ms | **101.20 ms** |

The regret column is measured against the offline oracle (`Never` on the journalled control,
`Always` elsewhere), so the control's `CurrentAuto` row is 0.00 ms, not the −6.05 ms difference
between `auto` and `Always`. `Always` has 6.05 ms of regret on the mixed matrix, all of it from
the journalled control where tracing loses. On the other four workloads `CurrentAuto` does not
trace at all except on `single-copy-1m`, where it traces after paying a cold run and missing the
first hit (1 trace, 8 hits) and still ends 15.95 ms behind. It does not trace on the other three
because their direct cost is below `2 × max(hit, 6 ms)` (`HIT_COST_FLOOR_NS`), including the
filter workload where tracing would save 85.56 ms. The floor itself is above the 1 KiB and
deletion hits (2.56 / 2.30 ms) and just below the 1 MiB hit (6.16 ms), so on this profile both
the floor and the 2× rule are what block reuse the oracle would take.

`direct_ns` here is the artifact's `native_execution_ns`, the engine's measured direct-dispatch
path, not a raw native wall clock and not `baseline_runtime_ns`. For `stdout-filter-1m` that
number is 10.324 ms against a 1.769 ms hit, so that row's regret is dominated by a comparator
5.8× its hit and is not comparable to the copy rows; it is reported because it is measured, not
because it is representative.

**No default change.** `never` remains the default: replaying a record whose nondeterministic
inputs the engine cannot observe was a correctness defect, so tracing is an explicit opt-in. The
`Always` experiment shows the existing opt-in wins on this profile, but one host, one session
length and a synthetic repetition are not the held-out evidence a default change needs, and
`Always` loses on the journalled control. The next step (not this pass) is a policy that traces
when the expected cumulative benefit over the *remaining* invocations is positive, then
validating it on sessions this pass did not measure. No engine decision path was touched, so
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
| `cargo test --workspace --no-fail-fast` | exit 0; 28 test binaries, 0 failed, 1 ignored (including 8 timing tests and the new restore tests) |
| `cargo +1.89.0 test --locked --workspace` | exit 0 (MSRV, re-run after the audit fixes) |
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
  in-process hit interval. **No end-to-end wall clock was measured**, so the brief's 10%
  end-to-end promotion target is not evaluated: the pass shows the restore is cheaper in
  process, not that a command finishes sooner.
* The cumulative figures are projections of measured components, not measured sequences.
* The first lookup in a fresh cache root was refused once on both arms; the cause is not
  established and those pairs are discarded, not reported.
* The new integration test and the restore set ran under `TRACEJIT_REQUIRE_PROVEN=1` on this
  host; the full suite ran with the default policy. Hosted CI had not run when these
  measurements were taken; the branch is pushed, so it can.
* Eligibility: three of the five descriptor classes are not measured here.
* The multi-copy control's −0.120 ms is not explained by the change (the journalled path only
  pays one extra branch on an integer); it is recorded, not claimed as a speedup.
* The artifact's `economics[*].cumulative[*].native_ns` is internally inconsistent for
  `stdout-filter-1m` (8.8 ms at 5 invocations against `native_execution_ns` 9.570 ms). The
  trace column is used above; the native column is preserved, not repaired.
* The invalidation probe is n = 1 per arm and the `single-negative` row measures a no-op: its
  fixture never reads the mutated `in.txt`.
* `renameat2(RENAME_EXCHANGE)` is already covered by
  `crates/tracejit-cli/tests/linux_integration.rs::renameat2_exchange_is_unknown_and_never_reused`
  and writable and anonymous `MAP_SHARED` by `mmap_shared_write`, `mmap_shared_mprotect` and
  `mmap_anon_shared`; this pass adds no coverage on those axes.
* Refused workloads are recorded, not omitted: in this pass's census `gzip` executes
  (`Guarded`), while `bzip2` is `Ineligible` with inherited-descriptor `fstat` as its **only**
  blocker, and `cp`/`tar` are blocked by other unmodelled calls (`ioctl` 16,
  `copy_file_range` 326, `fcntl` queries). No `gzip` file-output workload was measured for
  cost in this pass, so it has no economics row.
* No PR was opened (no tool for it); the branch is pushed.
