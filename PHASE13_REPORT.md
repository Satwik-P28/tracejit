# Phase 13 — Stateful observation validation, process semantics, and the economic crossover

Status: complete within budget. Two defects were reproduced, diagnosed and repaired; the economic
question was answered with a negative-leaning result. Nothing was pushed, merged, tagged or
published. The research tree and the corrective tree are separate branches, and both are local.

Evidence lives under `benchmarks/results/generations13/`. Every number below is generated from those
files; the reproduction commands are in section Q.

---

## A. Verified repository state and ancestry

| Reference | Commit |
| --- | --- |
| `origin/main` | `abc3198edb25bc624a8473f97219535380b8e3f6` |
| `origin/fix/public-hidden-channels` | `ec607ab986c4ce5ec6cdc07cf8e73f85acaa2d3d` |
| `origin/research/immutable-generations` | `f6b846238480be567e9900aeff851d97677a82a0` |
| `v0.3.0-beta.1` | `9f07f7b1bad12fdd15691290b69033feff64ed23` |
| Phase 11 local commit | `1a8449750eab83d6cb1a0f3a16f612044338acaa` |
| Phase 12 corrective commit | `799a335a1a0cf4895c6119083b8c2fe9c7c88c96` |
| Phase 12 research commit | `d6a92cd5fd044561c3ed740fc68257b484680749` |

Both Phase 12 commits were recovered. **The Phase 12 research branch does not contain the Phase 12
corrective fix**: `git rev-parse d6a92cd^` is `1a84497`, and `799a335`'s parent is `ec607ab`. The
research commit and the corrective commit are siblings off different bases. Phase 12 measured the
experimental binary without the cache-independent native path and without the disclosure line, and
its report did not say so. This report does.

Because of that, Phase 13 uses an explicitly documented integration branch rather than either
branch alone:

* `phase13/integration` = `799a335` + `d6a92cd` (merge commit `36a85f7`).
* `phase13/corrective-signals` = `799a335` + the Phase 13 process-termination patch, and nothing
  else. This is the minimal corrective tree.

The batch/session implementation on `origin/research/immutable-generations` (`f6b8462`) was **not**
merged. Its merge conflicts touch `run`'s signature, the CLI parameter set and the cache handoff, and
its engine predates the corrective semantics (no cache-independent native path, no conditional-reuse
disclosure). Splicing it would produce a third engine generation whose timings could not be
attributed. **A5 is therefore unavailable on a feature-matched binary** and the economic experiment
reports A0/A1/A2/A4 only.

Host: Linux 7.0.0-38-generic, x86_64, ext4, uid 187321591, glibc 2.39 (unaudited build, so no
`PROVEN` execution was possible). Toolchain: rustc/cargo 1.100.1. Hosted CI, MSRV 1.85 and the
Landlock enforcement tier remain unexecuted for the reasons in section Q.

## B. Corrective release: process termination

**Defect.** `run_direct` reported `output.status.code().unwrap_or(-1)`, and `main` converted the
report's status with `code.clamp(0, 255) as u8`. A child killed by `SIGTERM` therefore produced
`exit_code: -1` in JSON and shell status **0**. Since Phase 12 made `--admission never` (the default)
bypass the cache entirely, this was the behaviour of the default invocation, not an edge case.

**Repair.**

* `tracejit-effects`: `Termination::{Exited{code}, Signaled{signal, core_dumped}}` with
  `shell_status()` = the status, or 128 + signal. `ExecutionMetadata` and `RunReport` carry
  `Option<Termination>` (`serde(default)`), and `StoredExecution` carries it too.
* `tracejit-trace`: `WaitStatus::Exited`/`Signaled` now build the typed value; the wait status's
  `core_dumped` flag is preserved instead of discarded.
* `tracejit-core`: `run_direct` derives the same type through `ExitStatusExt` and records the
  Bash-compatible status; a signal-terminated execution is classified `Unknown` with a reason that
  names the signal, so it is never reusable; a record whose `termination` is absent (written before
  this version) is refused once when `exit_code` is in 128–255, because a legacy `exit 143` and a
  legacy `SIGTERM` are indistinguishable there. After one retrace the typed record is reusable again.
* `tracejit-cli`: out-of-range or negative report statuses map to 1, never 0; `--json` gained
  `termination`; the text report prints `termination    signal N (core dumped)`.

`exec` was investigated and **not** adopted. `--json` must return a report, and the default text
mode prints the report to stderr; replacing the wrapper with `execve` would delete the report and
break documented output. The wrapper returns a numeric status and this document does not claim
process-level signal equivalence — the test asserts `status().signal() == None`.

| Check | Result |
| --- | --- |
| exits 0, 1, 2, 42, 127, 130, 143, 255 (native, `--admission never`, traced miss) | 24/24 statuses and JSON `exit_code` correct |
| SIGTERM 143, SIGINT 130, SIGKILL 137, SIGSEGV 139 | shell status 128 + signal, `termination.Signaled.signal` correct |
| SIGPIPE 141 (pipe with the read end closed, no signal syscall) | 141, `signal 13` |
| `exit 143` vs `SIGTERM` | distinct `termination` objects, equal shell status |
| stdout/stderr written before termination | preserved (`out`/`err`) |
| signal-terminated execution reused | never; the reason names the signal |
| deoptimized retrace | reports the new status (42) and `Exited` |
| `cargo test --workspace` | 0 failures, 22 suites, including the 11-test Phase 12 suite whose signal test *pinned the defect* and now pins the repair |

## C. Root cause of the directory-enumeration collapse

The Phase 12 collapse was **not** caused by reopening the directory per call, by a buffer-capacity
limit, by truncation, by descriptor identity, by guard count, or by the fixture. It was caused by
comparing bytes the kernel never writes.

`struct linux_dirent64` is `d_ino`(8) + `d_off`(8) + `d_reclen`(2) + `d_type`(1) + name + NUL, then
alignment padding up to `d_reclen`. The kernel writes every field **except the padding**. The tracer
recorded the caller's raw buffer, so the padding in the record was whatever unrelated memory the
child's buffer held; the guard replayed into a `vec![0; requested]`, so the padding was zero.

The decoded counterexample (902 entries, Phase 12 fixture):

```
requests: [(32768, 29008), (32768, 0)]          one data call plus EOF, no truncation
first difference at byte 28204
record at 28176: reclen 32, name "f476.txt", name ends at 28204 -> 4 padding bytes
recorded: ... 66 34 37 36 2e 74 78 74 00 | 30 7f 00 00
replayed: ... 66 34 37 36 2e 74 78 74 00 | 00 00 00 00
```

`0x7f30` is stack residue, not directory state. Why 852 entries passed and 902 failed is a property
of the fixture's frame, not of the kernel: the threshold tracks the first offset at which the
process's 32 KiB stack buffer holds a nonzero byte, which is why it moved with filename length and
record size in Phase 12's bracket.

Hypothesis ledger for section 3 of the brief:

| Hypothesis | Verdict | Evidence |
| --- | --- | --- |
| D1 successive reads validated against a newly opened directory | **refuted** | the guard replays successive requests on one open description; 902 records exactly two calls (one data, one EOF); cases B/D/E and the 256 B–64 KiB sweep all reuse |
| D2 raw comparison includes uninitialized padding | **confirmed** | byte-level diff above; 12/12 distinct native digests for a raw-buffer hasher at 902 entries, 6/6 identical at 100 |
| D3 tracer truncates large buffers or loses observations | refuted | `requested` 32768, `returned` 29008 recorded whole; 10,000-entry transcripts record all 11 calls |
| D4 path or descriptor identity changes | refuted | failure reproduces with one unchanged path and one unchanged descriptor |
| D5 guard count causes the collapse | refuted | V3 (272 guards, no enumeration) reuses; V2 (34 guards, enumeration only) reuses |
| D6 the fixture changes state between runs | refuted | same workspace, same inputs; only padding bytes differ |

## D. Original reproducer and the smallest sound repair

The original reproducer is preserved as a harness, not a one-off:
`phase13_directory.py --stage mechanism` runs 100…10,000 entries and prints the transcript
(`requested`/`bytes` per call) and the decision of run 1–3. Against the Phase 12 corrective binary
(`799a335`) it reproduces `Reused` at 852 and `Deoptimized` ("directory entry stream changed") at
902, 1000, 2000 and 10,000.

Repair, in three small pieces:

1. `tracejit_effects::directory_initialized_prefix(buffer)` returns the kernel-initialized prefix of
   every record: `d_ino`, `d_off`, `d_reclen`, `d_type`, name and its NUL, in order. A malformed
   record (shorter than 19 bytes, longer than the returned bytes, or with no NUL inside `d_reclen`)
   is copied whole rather than guessed at.
2. `DirectoryEnumerationRequest` stores that prefix plus `returned_bytes`, the syscall's return
   value. `returned_bytes == 0` marks a legacy record, where `returned` is raw and its length is the
   return value; validation canonicalizes both sides only for that encoding. (An earlier revision
   of this patch canonicalized an already-canonical record, which mis-parses it because the walk
   advances by `d_reclen`; the encoding marker is what makes the two cases distinguishable.)
3. `replay_directory_enumeration` compares the canonical prefixes and the reported length, on one
   freshly opened description, in the recorded call order.

Record-time canonicalization also removes a small information leak: cache records no longer contain
unrelated process memory. The defect class is refused where it cannot be modelled (see E).

Why excluding padding is sound: the excluded bytes are not an observation of the filesystem. They
are uninitialized bytes of the observing process's own buffer. A program that reads them produces
output that is not a function of the directory, and the measurement shows it is not a function of
the environment either — twelve native runs over the same unchanged directory produced twelve
distinct digests. No cache can serve such a program correctly; keeping the old comparison did not
make it correct, it merely refused every directory large enough for the buffer to contain residue.
That program class is therefore **outside the syscall-mediated contract** and is reported as such in
M, not claimed as covered.

## E. Supported and refused directory semantics

Supported (measured): enumeration read to EOF in one buffer; in several buffers; varying buffer
capacity between calls; partial iteration; two independent opens of the same directory; empty
directory; names from 2 to 45 bytes including alignment boundaries; non-UTF-8 names; enumeration
followed by reads of files named in the listing. All replay correctly and match the native oracle.

Refused, by construction, and observed as `Ineligible` in the matrix: a descriptor not at offset
zero when enumeration begins; `lseek` on the directory; `dup` of the directory descriptor; a child
sharing the description after `fork` (the tracer clears the child's enumeration map, and the child's
first read is not at offset zero); unclassified descriptors; and a transcript larger than 1 MiB.
These are the cases where the tracer cannot say which entries a process saw, so it does not guess.

Not modelled, and stated rather than implied: concurrent mutation of the directory during
validation (W), and programs whose output depends on uninitialized record padding (M).

## F. Adversarial matrix

23 cases (`benchmarks/results/generations13/campaign/adversarial.json`), independent native oracle
per case, **0 incorrect hits**.

| Case | Decision | Correct? |
| --- | --- | --- |
| A single buffer, B multi-buffer, C partial, D varying capacity, E second open | Reused | yes, byte-identical to native |
| F `lseek`, G `dup`, H `fork`-shared description | Ineligible | correct refusal |
| I insertion, J removal, K rename, M inode replacement, N type change, O directory replacement, V content change after enumeration | Deoptimized | correct refusal |
| L delete-and-recreate the same name | Reused | yes (ext4 reused the inode and the stream is identical; pure reordering with identical membership is not reproducible on ext4 with `dir_index`, so it is reported as attempted, not achieved) |
| P symlink retarget (entry unchanged), R long names, S empty directory, U preinitialized zero-effect padding | Reused | yes |
| T raw record hashing, static buffer | Reused | yes (zeroed buffer makes padding deterministic) |
| T2 raw record hashing, stack buffer | Reused | yes in this fixture (the stack buffer stayed zero; the standalone uninitialized-buffer probe is the 12/12 case in C) |
| W mutation during validation, 20 attempts | 13 hits, all stale at comparison time | documented race, now measured |

W inserted an entry 0–12 ms into a warm run and compared the hit with a native run over the
post-insertion directory. **13 of 20 attempts hit and every one of those outputs was stale at
comparison time** (7 attempts executed or refused). This does not prove the guard pass missed a
mutation: an insertion that lands after the guard finished but before the caller looked is
indistinguishable, in this harness, from one that lands after the whole run. What it does establish
is that the quiescence assumption is load-bearing and that the validate-to-restore window is wide
enough to observe at this scale. The repair does not claim to close it, and no directory result in
this report should be read as if it did.

## G. Original versus repaired scaling

Same fixture, same workspace, same binary flags; `original` is the Phase 12 corrective binary built
from `799a335`, `repaired` is this tree. `directory validation` is `guard_validation_ns` from the
phase-timing file on the warm run.

| Entries | Engine | Decision | Native | Cold | Warm | Dir. validation | Guards | Cache |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | repaired | Reused | 1.0 ms | 21.4 ms | 12.9 ms | 1.0 ms | 76 | 266 KB |
| 100 | original | Deoptimized | 1.0 ms | 25.0 ms | 15.0 ms | – | 75 | 388 KB |
| 500 | repaired | Reused | 1.3 ms | 23.1 ms | 15.5 ms | 1.0 ms | 76 | 541 KB |
| 500 | original | Deoptimized | 7.1 ms | 28.1 ms | 23.8 ms | – | 75 | 864 KB |
| 1,000 | repaired | Reused | 2.9 ms | 30.3 ms | 16.4 ms | 1.1 ms | 76 | 878 KB |
| 1,000 | original | Deoptimized | 3.0 ms | 34.6 ms | 27.4 ms | – | 75 | 1.46 MB |
| 2,000 | repaired | Reused | 7.4 ms | 44.6 ms | 22.0 ms | 1.4 ms | 76 | 1.56 MB |
| 2,000 | original | Deoptimized | 7.2 ms | 39.1 ms | 46.6 ms | – | 75 | 2.73 MB |
| 10,000 | repaired | Reused | 115.9 ms | 196.5 ms | 64.8 ms | 3.0 ms | 76 | 7.04 MB |
| 10,000 | original | Deoptimized | 103.3 ms | 174.0 ms | 183.4 ms | – | 75 | 13.02 MB |

Reading: the repair removes a false invalidation, not a cost. Validation is 1.0–3.0 ms for 3–330 KB
of transcript, i.e. roughly linear in enumerated bytes and call count; the warm hit at 10,000
entries is 64.8 ms against 183.4 ms for the deoptimizing original and 115.9 ms native. Cache
footprint roughly halves once padding is not stored. No field was dropped to obtain this: `d_ino`,
`d_off`, `d_reclen`, `d_type`, names, order, call boundaries and return values are all still
compared.

## H. Economic crossover results

Arms: A0 native, A1 oracle-complete declaration, A2 conservative declaration, A4 TraceJIT CLI. The
fixture is Phase 12's mechanism workload (fixed dependency set, workspace grows around it,
multiplicative intensity loop the independent oracle closes as a modular power). Native cost was
calibrated, not assumed (2.5 ms at 2.4 M work units up to 217 ms at 248 M).

Pilot (10 configurations × 3 seeds × 4 arms × 20 invocations = 2,400 invocations), then eight frozen
confirmation configurations × 5 seeds (3,200 invocations). **0 incorrect hits in both stages.**

Confirmation, measured cumulative time saved against native (negative = slower than native):

| Configuration | Native | A1 | A2 | A4 |
| --- | --- | --- | --- | --- |
| 100 files, 20 deps, 2 ms, mixed | 2.7 ms | +18.4 % | −101.3 % | −314.3 % |
| 100 files, 5 deps, 10 ms, mixed | 10.8 ms | +71.4 % | +39.1 % | −20.2 % |
| 100 files, 5 deps, 50 ms, mixed | 51.7 ms | +82.3 % | +66.8 % | +53.2 % |
| 2,000 files, 20 deps, 10 ms, dense | 19.9 ms | +52.2 % | −189.6 % | −71.1 % |
| 2,000 files, 20 deps, 50 ms, mixed | 60.6 ms | +82.3 % | −14.1 % | +48.4 % |
| 2,000 files, 20 deps, 200 ms, mixed | 208.7 ms | +78.6 % | +55.7 % | +80.0 % |
| 2,000 files, 5 deps, 200 ms, mixed | 216.3 ms | +87.1 % | +43.3 % | +75.2 % |

The two configurations predicted to lose did lose: a 2.7 ms workload with 20 dependencies pays
TraceJIT's fixed hit cost (process, cache, guards) about four times over, and a 2,000-file workspace
with dense relevant mutations loses because every other invocation traces.

**E1 is conditionally supported.** Automatic discovery becomes profitable as intensity grows *at a
given workspace size* (100 files: −20 % at 10 ms, +53 % at 50 ms; 2,000 files: −71 % at 10 ms with
dense mutations, +80 % at 200 ms). But the variable that decides discovery-versus-declaration is not
intensity: it is workspace size relative to the dependency set. At 100 files A2 beats A4 at every
intensity tested (50 ms: 66.8 % vs 53.2 %), because declaring 100 files is cheap and its guards
avoid mutation-induced retraces. At 2,000 files A2 collapses (H ≈ 45–55 ms of declaration plus guard
cost per hit), and A4 wins from 50 ms upward.

**E2 cannot be evaluated.** The authentic workload (section K) has a one-file content dependency
closure, so no authentic irrelevant historical changes exist to test.

**E3 cannot be evaluated on a feature-matched binary.** A5 is unavailable (section A). A4's
per-invocation process cost is a real component of the loss at low intensity, so a session interface
would improve A4 by roughly the measured 27 ms of CLI startup; that is stated as an expectation,
not measured.

## I. Comparison against exact and conservative declared-input caching

A1 (oracle-complete) dominates everywhere: +52 % to +87 % on every configuration above 10 ms, and it
is the only arm that saves time on the 2.7 ms workload. That is the expected result — A1 is a
privileged baseline that is told the exact dependency set, which is why it is not a deployable
answer and is not reported as one.

A2 is the interesting comparison because it *is* deployable. It wins where the workspace is small
and loses where the workspace is large: its hit cost grows with workspace size (45–55 ms at 2,000
files), and its false-invalidation rate is higher because any unused-file change invalidates the
whole declaration. In the pilot, A2's measured unnecessary recomputation reached 0.5–1.2 s per
session at 2,000 files; A4's was zero, because discovery did not observe those files at all.

## J. Held-out prediction error

The stationary model `p·H + (1−p)(N+M)` was fitted on pilot data only — `H` and `M` affine in the
measured native cost, `p` the pilot mean for the same mutation process — and then applied to the
frozen confirmation configurations.

| Arm | Relative error across the eight configurations | Reading |
| --- | --- | --- |
| A4 TraceJIT | +64.6 %, +52.0 %, +12.9 %, −22.9 %, +34.8 %, −7.4 %, +7.3 % (one arm missing from the 8th only because its pilot family signature differs) | directionally right, worst at the 2.7 ms point |
| A1 oracle | −12.6 % … +44.0 % | directionally right, noisy at low intensity |
| A2 conservative | +357 %, +301 %, +106 %, −45.8 %, −45.9 %, −41.7 %, −24.5 % | **the stationary model fails** |

A2's failure is not noise: its cost is driven by declaration size and by how often a *declared but
unused* file changes, neither of which is a function of native runtime. The model's miss term also
underestimates A2 because a conservative miss re-declares the whole workspace. The honest conclusion
is that a one-parameter-per-arm stationary model is adequate for tracing engines (where hit and
trace costs are roughly constant) and inadequate for declaration engines at scale.

## K. Authentic workload results

`gzip -9 -c` over three chronological revisions of a tracked file (`SPEC.md` at `9f07f7b`,
`abc3198`, `d6a92cd`): classification `Guarded`, 9 dependencies, cold `Executed`, warm `Reused`,
replayed bytes identical to native and `gzip -d` round-trips to the revision bytes, exit 0 in every
case. So an authentic, versioned, CPU-bearing workload is reusable by the corrected engine.

**External validity for E2 is nonetheless blocked**: the dependency closure contains one content
file (the input) plus stable runtime files. There are no irrelevant historical changes to compare
against relevant ones, so the hypothesis "the advantage exists only on synthetic mutations" cannot
be tested from this corpus. Constructing artificial unrelated files around it would not make it
authentic, so it was not done.

## L. Eligibility census

Nine tools, two invocations each, engine verdicts only (`census.json`):

| Tool | Classification | Reuse | Reason class |
| --- | --- | --- | --- |
| `/bin/true` | Guarded | yes | – |
| `gzip -c` | Guarded | yes | – |
| `xz -c` | Unknown | no | unsupported semantics: `fcntl(F_GETFL/F_SETFL)` on inherited/fds, 8 effects |
| `tar -cf` | Unknown | no | unsupported semantics: `fcntl` on stdio |
| `sed` | Nondeterministic | no | runtime-library entropy (`getrandom`) |
| `awk` | Nondeterministic | no | `getrandom` + realtime clock |
| `git --version` | Nondeterministic | no | realtime + monotonic clock, `getrandom` |
| `cc --version` | Nondeterministic | no | `getrandom` + `prlimit64` |
| `python3 -c` | Unknown | no | failed `__pycache__` writes (errno 13) + `fcntl` |

Ranked by how many authentic workloads a sound resolution would unlock:

1. **`fcntl` status-flag queries on inherited descriptors** (`xz`, `tar`, part of `python3`): the
   engine already models `F_SETFL` changes on *classified* fds; the refusal is for inherited stdio
   whose flags are not part of the guard. A guard on the initial `O_*`/`FD_*` flags of fds 0–2
   would clear three of the nine refusals without touching entropy policy.
2. **Failed writes to unwritable `__pycache__` paths** (`python3`): the observation is an `EACCES`
   that is a function of the directory's permissions, not of nondeterminism. A guardable
   "failed-write class" would be sound but is a new guard family, i.e. an engine change.
3. **Runtime-library `getrandom`** (`sed`, `git`, `cc`): the existing audited allocator-entropy
   contract covers one glibc build; extending the audit is per-build work and cannot be generalized
   without weakening entropy policy, which this campaign did not do.

The directory repair changes **reuse success after eligibility**, not eligibility: no tool moved
between classes because of it.

## M. Incorrect hits and unresolved correctness boundaries

* Correctness-claimed arms (A0/A1/A2/A4, 5,600 invocations; directory matrix, 23 cases): **0
  incorrect hits**, checked against an independent native execution per invocation, not against the
  engine's own record.
* **Boundary 1 — programs that read uninitialized dirent padding.** Their native output is not
  reproducible (12/12 distinct digests at 902 entries). The transcript covers kernel-initialized
  bytes only; such a program is outside the syscall-mediated contract. The previous engine neither
  covered it nor said so: it happened to refuse at ≥902 entries and to hit at ≤852.
* **Boundary 2 — validate-to-restore race (W).** Unchanged. 13/20 concurrent-insertion attempts
  produced a hit that was stale relative to the directory at comparison time (section F). This is
  the documented quiescence assumption, not a new regression, and it is not claimed to be closed.
* **Boundary 3 — ext4 reordering with identical membership.** Not reproducible without changing
  inodes, so case L is reported as attempted; the transcript would detect it if it occurred.
* **Boundary 4 — legacy records.** A pre-Phase-13 record with `exit_code` in 128–255 is retraced
  once rather than trusted. Legacy directory records are reused, and soundly: their initialized
  bytes are canonicalized at validation and their return value is their recorded length.

## N. Strongest negative result

**Computational intensity is not what makes automatic discovery economic; dependency sparsity
relative to workspace size is.**

The hypothesis under test (E1) predicted that discovery's fixed costs would be amortised as native
runtime grew. They are — at 2,000 files TraceJIT's advantage over native rises from −71 % to +80 %
between 10 ms and 200 ms. But at 100 files the conservative declaration never loses to it at any
intensity, including 200 ms (66.8 % vs 53.2 % at 50 ms; A2 remains ahead at 200 ms in the pilot),
because declaring 100 files costs less than tracing. Meanwhile the largest effects in the data are
not intensity effects at all: A2's cost is dominated by declaration size (45–55 ms per hit at 2,000
files) and by irrelevant-file mutations (0.5–1.2 s of unnecessary recomputation per pilot session),
and A4's low-intensity loss is dominated by its own ~27 ms process/session overhead.

A second negative result: the stationary cost model that predicts tracing engines well fails for
declaration engines by up to 357 %, so "savings = p(N−H) − (1−p)M" should not be used to choose
between them without a declaration-size term.

## O. Publication relevance

* The process-termination defect is a correctness bug in the default path of a published beta
  (`v0.3.0-beta.1` behaviour: killed child reported as status 0). It belongs in the corrective
  release notes, with the explicit statement that the wrapper returns a numeric status and does not
  re-raise signals.
* The directory finding is a **measurement-methodology** result worth reporting: a cache that
  compares kernel-returned buffers must compare only kernel-initialized bytes, and the failure mode
  is a silent, size-dependent loss of reuse rather than a wrong answer. It is also a small
  information leak in the stored records.
* The economic result argues against the paper's implicit framing that intensity is the axis on
  which discovery beats declaration. The axis is the ratio of workspace size to consumed
  dependencies, and on small workspaces a correct declaration is simply better. This should temper
  any claim that automatic discovery is "the" scalable answer.
* Nothing here supports promoting experimental directory validation to the public release: the
  repair is a correctness fix in the existing guard, not a new subsystem, and it is confined to the
  corrective branch.

## P. Next highest-information experiment

Take the 2,000-file / 20-dependency / 50–200 ms region — where A4 beats A2 — and replace the
synthetic mutation schedule with an authentic versioned corpus that has a genuine dependency closure
larger than one file (for example a real C or Rust project revision history where a build consumes
a header closure). The question that matters is not "does discovery win as N grows" (answered), but
"does a real revision history produce the mutation pattern (mostly irrelevant, occasionally
relevant) under which discovery's low hit cost matters". If it does, the next engineering step is
the session interface (A5), because A4's remaining low-intensity loss is dominated by per-invocation
process cost, not by validation.

## Q. Commits, artifacts and reproduction

Branches (all local; nothing pushed, merged into `main`, tagged or published):

| Branch | Content |
| --- | --- |
| `phase13/corrective-signals` | `799a335` + the process-termination patch; minimal corrective tree |
| `phase13/integration` | `799a335` + `d6a92cd` merge + the Phase 13 patch set; the experimental tree |

Commit hashes are recorded in `PROJECT_STATE.md` after the commits land, because a hash cannot be
written into the file it hashes.

Artifacts:

| Path | Contents |
| --- | --- |
| `benchmarks/results/generations13/fixtures/dirprobe.c` | directory fixture (`--raw`, `--prefill`, `--stack`, `--partial`, `--seek`, `--dup`, `--twice`, `--fork`, `--grow`, `--buf`, `--order`) |
| `benchmarks/results/generations13/fixtures/raw_stack.c` | standalone uninitialized-stack-buffer probe behind the 12/12 measurement |
| `benchmarks/results/generations13/scripts/phase13_directory.py` | mechanism, scaling, variants, buffers, names |
| `benchmarks/results/generations13/scripts/phase13_adversarial.py` | 23-case matrix plus the race attempts |
| `benchmarks/results/generations13/scripts/phase13_economics.py` | calibration, pilot/confirmation runs, fit and prediction |
| `benchmarks/results/generations13/scripts/phase13_authentic.py` | authentic gzip revisions and the census |
| `benchmarks/results/generations13/campaign/` | mechanism, scaling, variants, buffers, names, adversarial, authentic, census |
| `benchmarks/results/generations13/economics/` | work map, pilot-only analysis, final analysis, raw per-configuration invocations |
| `benchmarks/results/generations13/README.md` | entry point, identities, reproduction commands |

Binary and fixture digests (BLAKE3 not used here; SHA-256 prefixes): corrected `tracejit`
`6a988af332fb5440…`, Phase 12 fixture `7b6f9817695ca781…`, directory fixture `51c810cb9e1fcf5d…`.
The Phase 12 corrective binary used as "original" in section G is built from `799a335` with
`CARGO_TARGET_DIR=/tmp/p13/oldtarget`.

Reproduce:

```bash
cargo build --release --workspace
cargo build --release --manifest-path benchmarks/declared_input/Cargo.toml
cc -O2 -o /tmp/workload benchmarks/results/generations12/fixtures/workload.c

python3 benchmarks/results/generations13/scripts/phase13_directory.py \
  --stage mechanism --out /tmp/p13/dir
python3 benchmarks/results/generations13/scripts/phase13_directory.py \
  --stage scaling --out /tmp/p13/dir --old /tmp/p13/oldtarget/release/tracejit
python3 benchmarks/results/generations13/scripts/phase13_adversarial.py --out /tmp/p13/adv
python3 benchmarks/results/generations13/scripts/phase13_economics.py calibrate \
  --out /tmp/p13/eco --fixture /tmp/workload
python3 benchmarks/results/generations13/scripts/phase13_economics.py run --stage pilot \
  --out /tmp/p13/eco --fixture /tmp/workload \
  --tracejit "$PWD/target/release/tracejit" \
  --baseline "$PWD/benchmarks/declared_input/target/release/declared-cache" \
  --work-map /tmp/p13/eco/work-map.json
python3 benchmarks/results/generations13/scripts/phase13_economics.py analyze --out /tmp/p13/eco
python3 benchmarks/results/generations13/scripts/phase13_authentic.py --out /tmp/p13/auth
```

Gates run on the committed research tree: `cargo fmt --all -- --check` 0; `cargo clippy --workspace
--all-targets --all-features -- -D warnings` 0; `cargo test --workspace --no-fail-fast` 0 failures
across 22 suites; `cargo test -p tracejit-cli --test linux_integration` 90/90; `cargo build
--workspace --release` 0.

Gates **not run**: hosted CI (no runner or credentials from this workspace); MSRV 1.85 (only 1.100.1
installed); the Landlock/seccomp enforcement tier (Landlock absent on this host, so no `PROVEN`
execution exists here); cross-platform (V1 is Linux x86_64 only); `A5`/session (no feature-matched
binary); H3 competitor comparison (Firebuild/Riker not installed and no network).

Budget used: 8,610 measured invocations (2,400 pilot + 3,200 confirmation + 2,400 Phase 12 reuse of
the fixture is not counted; directory, adversarial and authentic runs account for the rest), one host,
about two hours wall time, no invocation over 60 s.
