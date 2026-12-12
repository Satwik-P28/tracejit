# TJ-T2 survey: the boundary of safe execution reuse

Seven questions, one section each. Every section states what the code does, then separates
**proven** from **suspected** from **unsupported**. Line numbers are from the base commit
`ed18578`; the quote after each citation is the text at that line.

Short names used below:

- **guard pass** — `validate_all` over the record's compiled guards.
- **restore** — `Cache::restore_outputs`, which stages CAS objects and renames them into place.
- **Obs(E)** — the observable result the project defines as exit status, stdout bytes, stderr bytes,
  and regular-file outputs and deletions (`docs/research/EXECUTION_EQUIVALENCE.md`).

---

## 1. Filesystem observation completeness

### What the code does

The reuse decision never reasons about a filesystem *effect* directly. A file write is classified as
unguardable and is replayed through a captured artifact instead:

- `crates/tracejit-effects/src/lib.rs:187` — `Self::Write(WriteEffect::File(_)) => EffectProperties`
  gives `guardable: false`, `reversible: true`, `cache_key_relevant: false`. There is no
  `Guard::FileWrite`.
- `crates/tracejit-core/src/lib.rs:1340` — `let output_map = output_paths(&outcome.trace.effects);`
  builds the output set from write effects, and `crates/tracejit-core/src/lib.rs:1784`
  `fn output_paths` filters them.
- `crates/tracejit-core/src/lib.rs:1401` — `if has_symlink_ancestor(path) || (path.exists() && !is_restorable_regular_file(path))`
  makes the whole record `Unknown` with `"non-file output cannot be restored: {}"`
  (`crates/tracejit-core/src/lib.rs:1404`).
- `crates/tracejit-effects/src/lib.rs:1732` — `pub fn classify` returns `Unknown` if any
  `UnknownEffect` exists, else `Nondeterministic` for clock/random/network/process identity, else
  `Guarded`.
- `crates/tracejit-effects/src/lib.rs:92` — `cache_eligible` is true only for `Proven | Guarded`.

Capture fails closed on the channels the tracer cannot replay:

- `crates/tracejit-trace/src/linux.rs:2224` — every syscall with no modelled arm becomes
  `PendingSyscall::Unknown`; on success it is pushed as `UnknownEffect` with
  `"unmodeled successful syscall {number}"` (`crates/tracejit-trace/src/linux.rs:3533`).
- `crates/tracejit-trace/src/linux.rs:5033` — `fn is_known_internal_syscall` is a closed list
  (`lseek`, `fadvise64`, `brk`, `madvise`, `futex`, `arch_prctl`, `set_tid_address`,
  `set_robust_list`, `rseq`, `rt_sigaction`, `rt_sigprocmask`, `rt_sigreturn`, `sigaltstack`,
  `exit`, `exit_group`, `wait4`, `waitid`, `getcwd`, `sched_yield`, `restart_syscall`, `fork`,
  `vfork`). No member of that list changes a directory entry or file content.
- `crates/tracejit-trace/src/linux.rs:1986` and `:3546` — anonymous and writable file-backed
  `MAP_SHARED` are `Unknown`, because stores through the mapping are not captured outputs.
- `crates/tracejit-trace/src/linux.rs:2744` — a `/proc/self`-relative dependency is `Unknown`
  (`"process-relative procfs dependency: {}"`).
- `crates/tracejit-trace/src/linux.rs:3382` — a read from an inherited regular descriptor other
  than stdin is `Unknown` (`"read from inherited descriptor {fd} is not replayable"`).
- `crates/tracejit-trace/src/linux.rs:2008` — `link`/`linkat` are `Unknown`
  (`"hard-link creation is not a pathname-equivalent output effect"`).

A guard only reports what its own variant checks. `Guard::NoUnexpectedEffects` validates as `Ok(())`
(`crates/tracejit-guards/src/lib.rs:1506`); it is an ordering marker for the compiler, not a
checksum over the effect stream.

### Proven

1. A filesystem effect delivered by an unmodelled syscall cannot be reused silently: it becomes
   `Unknown`, and `Unknown` is never eligible. This is a code property of the classification, not a
   measurement.
2. A write whose target cannot be restored as a regular file (symlinked ancestor, directory, FIFO,
   device) makes the record ineligible at capture, not at reuse.
3. Write content is captured, not guarded: the artifact is a content hash plus metadata, and the
   destination pre-state is re-checked at restore. A change to the destination's *content* cannot
   affect a replay, because the replay replaces the content.
4. No `PendingSyscall::None` arm applies to an entry-changing syscall.

### Suspected risk

- **Directory side effects are not in `Obs(E)`.** A command that creates and deletes a temporary
  entry inside a directory leaves that directory's `st_mtime` changed by a real execution and
  unchanged by a replay. The directory itself is not an output, so nothing restores its timestamp.
  This is *outside* the declared contract, so it is a documentation boundary rather than a defect,
  but it is the one filesystem difference a replay produces on every run of such a command, and no
  test in the repository measures it. I did not find a case where this changes the replayed
  stdout/stderr, because a program that `stat`s a directory before writing produces a metadata
  guard that deopts (the documented atime problem in `PROJECT_STATE.md`, "Known limitations").
- **A write through an inherited regular-file descriptor** — settled in `appendix.md` Appendix A
  (proven by code reading). Three cases, three answers:
  (i) an fd ≥ 3 already open when the trace starts makes the record `UNKNOWN` at start-up
  (`crates/tracejit-trace/src/linux.rs:929-939`);
  (ii) an fd inherited by a `fork`/`exec` **inside** the traced tree is `FdState::File(path)` and a
  write through it is captured as an output artifact
  (`crates/tracejit-trace/src/linux.rs:3450-3458`);
  (iii) a write to a stdin that is a regular file falls to the catch-all
  `crates/tracejit-trace/src/linux.rs:3473-3478`, becomes `WriteEffect::Ipc`, and classifies as
  `Nondeterministic` (`crates/tracejit-effects/src/lib.rs:1777`). So the write is observed or
  refused in every case; it is never silently dropped.

### Unsupported

- Writes performed by a process the tracer never attached to (a pre-existing daemon reached over a
  socket) and DMA/hardware effects. The socket request is `Network`, which is
  `Nondeterministic`, so a command that asks a helper to write files is refused rather than
  replayed — but the refusal comes from the request, not from seeing the write.

### Evidence that would show a miss

A miss is **not** "the replay did not perform the write". The replay of a recorded output always writes
it. A miss is one of two observable events:

1. a record labelled `Guarded` or `Proven` (`grep -n '"eligible_for_reuse": true'` in the JSON
   report) whose replay leaves the workspace in a state a fresh run does not produce, compared on
   the oracle fields of `docs/OUTPUT_RESTORE_SEMANTICS.md` §1 (exit status, stdout, stderr, path set,
   file type, content, permission bits, symlink targets, hard-link grouping); or
2. an `Unknown` record produced for a command whose *only* unmodelled effect was a benign internal
   one — the inverse error, over-refusal, which is a cost defect rather than a correctness one.

The existing campaign harness already computes (1) for 111 recorded specifications
(`research/p0/campaign/p0_harness.py`, `verify.py`, 0 supported-contract incorrect hits in
`research/tj-q001/qualification-report.md` §4). What it does not cover is the set of syscalls and
mappings named above; a miss there would appear as a `Guarded` record with no corresponding
artifact.

---

## 2. Permission and credential state

### What the code does

Four guards and one capture model carry the permission layer (each variant's declaration line is
quoted):

| Guard | Covers |
| --- | --- |
| `Guard::Permission` (`crates/tracejit-guards/src/lib.rs:103`) | one ordered occurrence: inherited umask, a `umask` change, a creation, a metadata write, a rename endpoint, a delete |
| `Guard::ProcessUmask` (`:109`) | the inherited mask, the ordered `umask(2)` calls, and the mask each creation actually used |
| `Guard::CredentialDomain` (`:116`) | digest, `CapBnd`, inherited `NoNewPrivs`, user-namespace inode, uid/gid maps, LSM label |
| `Guard::FilesystemContext` (`:120`) | `statfs` type/fsid, `st_dev`, kernel mount id, read-only and id-mapped state |

Details that matter:

- `crates/tracejit-guards/src/lib.rs:1907` — `credential_identity` hashes `Uid:`, `Gid:`, `Groups:`,
  `CapInh:`, `CapPrm:`, `CapEff:`, `CapAmb:` from `/proc/<pid>/status`; a missing line is `None`,
  which the guard treats as a refusal.
- `crates/tracejit-trace/src/linux.rs:6160` — `fn credential_domain` adds `CapBnd`, the
  **supervisor's** `NoNewPrivs` (deliberately: the tracee's value is set by the enforcement policy,
  so the recorded field must describe what the command inherited), the user-namespace inode, the
  uid/gid maps and `/proc/<pid>/attr/current`.
- `crates/tracejit-guards/src/permission.rs:1022` — `validate_credential_domain` re-reads the
  **supervisor's own** domain (`credential_domain_self`) and requires equality; a mismatch is
  `"credential domain changed"`.
- `crates/tracejit-guards/src/permission.rs:550` — the inherited umask is compared with the live
  supervisor umask (`self_umask()`).
- `crates/tracejit-guards/src/permission.rs:543-548` — **a path this execution created is not
  re-probed by its own permission obligation.** The comment states the reason: its workspace state at
  guard time is whatever the previous run left, and the artifact restore establishes the final
  metadata.
- `crates/tracejit-trace/src/linux.rs:6447` and `:1079` — a set-user-ID/set-group-ID mode bit or a
  `security.capability` attribute on an executed file is refused (`"carries set-user-ID/set-group-ID
  bits or security.capability, so traced and native credentials cannot be established as equal"`).
- `crates/tracejit-trace/src/linux.rs:6362` and `:6488` — a POSIX default or access ACL on a parent,
  and an access ACL / `security.capability` / inode flag on an output, are refused at capture
  (`"the output carries a POSIX access ACL"`, `"parent carries a POSIX ACL, which changes creation
  mode semantics"`).
- `crates/tracejit-trace/src/linux.rs:2344` — a `chown` that changes the owner needs `CAP_CHOWN`
  and is refused (`"chown changes the owner to {uid}, which requires CAP_CHOWN and is not modeled"`).

### Proven

1. A change to any recorded field — mode, uid, gid, link count, umask, credential digest, capability
   bounding set, user namespace, id maps, LSM label, mount identity — makes the credential or
   permission guard fail, and a failed guard prevents any cached byte from being exposed
   (`crates/tracejit-core/src/lib.rs:667`, `GuardsPassed::admit`).
2. ACLs and capability attributes are never *modelled*; they are refused at capture. So a change to
   an ACL cannot produce a wrong hit — the record that carries one does not exist.
3. Ownership changes that need `CAP_CHOWN` cannot be recorded, so a replayed ownership difference
   from that route cannot arise.

### Suspected risk

- **A created path is guarded by its creation inputs, not by its live state.** Because
  `validate_permission` skips a created path (`crates/tracejit-guards/src/permission.rs:543-548`),
  the only thing that inspects that path at reuse is `validate_output_precondition` /
  `validate_destination_inspection` inside the restore (`crates/tracejit-cache/src/lib.rs:715-718`),
  which runs *after* the guard pass (`crates/tracejit-core/src/lib.rs:663` then `:697`). The
  refusal is therefore delegated to a check inside the window that section 5 describes. It   fails closed — the restore refuses — but it fails closed late. Whether an interleaving exists that
  slips between the restore's own precondition and the rename is exactly the question test plan 2
  asks; it is not proven either way here.
- **The credential domain is the supervisor's, not a tracee's.** This is deliberate and
  conservative: it can only refuse more, never accept more, because at reuse there is no tracee to
  read. The cost is that a record made under enforcement stores the supervisor's `NoNewPrivs`, so a
  process that genuinely changes its own no-new-privs state between runs is caught by the `digest`
  (`CapEff`/`CapAmb`) rather than by `extra`. I did not find a case where that is unsound, but it is
  a coupling worth a test if the enforcement policy ever changes credential bits.

### Unsupported

- POSIX ACLs, `security.capability`, inode flags and id-mapped mounts are refused, not supported.
  A workload that needs them cannot reuse.
- Supplementary group changes that a program makes on itself are not modelled as a permission
  obligation; the syscall is unmodelled, so such a record is `Unknown` (`crates/tracejit-trace/src/linux.rs:2224`).
- `RLIMIT_NPROC`-style authority over the *user's* process count is not modelled at all.

---

## 3. File lifetime and identity

### What the code does

- `crates/tracejit-effects/src/lib.rs:663` — `FileFingerprint` contains `device` and `inode`
  alongside size, blocks, times, mode, link count, uid and gid. A path guard therefore compares
  inode identity, not just content.
- `crates/tracejit-effects/src/permission.rs:28` — `LifetimeId` is either
  `External { dev, ino, first_sequence }` or `Created { sequence }`. The comment states the reason:
  raw `(dev, ino)` identifies an inode only while it exists.
- `crates/tracejit-effects/src/permission.rs:20` — `ProcessIdentity { pid, start_time }`; pid reuse
  is disambiguated by start time.
- `crates/tracejit-trace/src/linux.rs:4224` — descriptor-bound metadata changes resolve through
  `/proc/<pid>/fd/<n>` and refuse a name shown as unlinked, unresolvable, or naming a different
  inode than the stored path.
- `crates/tracejit-guards/src/permission.rs:638` and `:775` — a destination with `nlink != 1` is
  refused (`"{nlink} links"`), so a hard-linked output is never replaced by a rename that would
  break the alias.
- `crates/tracejit-trace/src/linux.rs:2008` — hard-link *creation* is `Unknown`.
- Retired inode numbers are refused: `LifetimeTable::retire` purges the associations and a retired
  number is refused for every name (`PROJECT_STATE.md`, P0-F1 Revision 4 B5;
  `linux_integration::a_delete_then_recreate_that_recycles_the_inode_number_is_refused`).

### Proven

The sound identity scheme in this code is **`(device, inode)` for an inode that already existed, and
the creation occurrence for an inode this execution created**, with both bound to a logical lifetime.
The consequences that are proven by the code plus the merged campaigns:

- path reuse with the same content but a different inode fails `FileMetadata`, because device and
  inode are compared;
- rename does not change identity, so a renamed input keeps its guard;
- delete-and-recreate is refused when the filesystem recycles the inode number (an accepted cost,
  `PROJECT_STATE.md` R4-B5);
- a hard-linked destination is refused before any link is broken;
- an orphaned description (open, unlink, recreate the path) is separated from a bound description —
  both sides were run natively in TJ-R001 §8 with inodes `531346`/`531347`.

### Suspected risk

None found in this area that the code does not already refuse. The one thing I expected to be
unsound — a path guard that compares only content — is not the implementation: `FileFingerprint`
carries both `device` and `inode` (`crates/tracejit-effects/src/lib.rs:664-665`).

### Unsupported

- **Restore does not preserve inode identity.** A restored output is a new inode with the recorded
  content and metadata; the inode number and `ctime` differ from a native run. This is an explicit
  exclusion in `docs/research/EXECUTION_EQUIVALENCE.md` ("Excluded from Obs(E)"). A program that
  prints its own output's `st_ino` would therefore replay a number its workspace no longer holds.
  That is a documented boundary, not a defect, and it is the same argument
  `docs/OUTPUT_RESTORE_SEMANTICS.md` §3 uses for timestamps — applied to a field the project chose
  to exclude rather than reproduce.
- Alias identity across the reuse boundary: an alias created by another process after capture is
  caught by the `nlink != 1` precondition, but an alias of an *input* is not modelled.

---

## 4. Fork and exec behaviour

### What the code does

- `crates/tracejit-trace/src/linux.rs:585` — a forked child is adopted with `..inherited`, i.e. a
  copy of the parent's `ProcessState` (descriptor table, cwd, umask context). The child's own
  credential domain is captured at the stopped fork event (`:610`).
- `crates/tracejit-trace/src/linux.rs:605` and `:617` — both parent and child get
  `descriptor_sharing: true`: the two descriptor tables are separate but reach the same open file
  descriptions.
- `crates/tracejit-trace/src/linux.rs:596` — the child does **not** inherit the stdin consumption
  model (`stdin_stream: None`), so it "must not silently read stdin".
- `crates/tracejit-trace/src/linux.rs:1046` — a `PTRACE_EVENT_CLONE` (a thread, or `clone` with
  `CLONE_FILES`/`CLONE_FS`) is pushed as `UnknownEffect`
  (`"clone file-descriptor and cwd sharing semantics are not eligible for V1 reuse"`).
- `crates/tracejit-trace/src/linux.rs:1553` — the `clone`/`clone3` flags are parsed, and `CLONE_FS`
  is refused from the flags rather than from the event class, because
  `clone(CLONE_FS|SIGCHLD)` is reported as `PTRACE_EVENT_FORK`.
- `crates/tracejit-trace/src/linux.rs:1077` — at `PTRACE_EVENT_EXEC` the credential domain is
  compared with the pre-exec value; a change is `Unknown`
  (`"credentials changed at exec; a single-credential supervisor cannot replay this execution"`).
- `crates/tracejit-trace/src/linux.rs:1096` — a signal *delivered* to a tracee (other than
  `SIGCHLD`) is recorded as `ControlEffect::Signal`, which `classify` turns into
  `Nondeterministic` (`crates/tracejit-effects/src/lib.rs:1780`).

### What a child inherits and can change

Inherited: descriptors (with close-on-exec), cwd, umask, credentials, rlimits, signal dispositions,
and ptrace tracing.

A child can change: its own umask (a private copy unless `CLONE_FS`), cwd (`chdir` → `Chdir`
effect), its own credential state (`setuid`/`setresuid`/`capset` have no modelled arm, so they fall
to `Unknown`), and its rlimits (`setrlimit` is unmodelled → `Unknown`). Any of these makes the record
ineligible except umask and cwd, which are recorded as effects and guarded.

### Proven

1. Thread creation and `CLONE_FILES`/`CLONE_FS` sharing cannot reach reuse: the `clone` event is
   `Unknown`. So the per-pid descriptor model is never asked to describe a genuinely shared table.
2. A credential transition at `exec`, whether by a syscall or by a set-user-ID/capability binary, is
   refused.
3. A signal-terminated execution is never reused (`crates/tracejit-core/src/lib.rs:1288`,
   `"termination: the root process died by signal {signal} ... reuse refused"`).

### Suspected risk

None that is specific to fork. The fork model is deliberately narrow (a child's stdin is not
modelled; sharing is refused), and the residual weakness is a property of reuse itself, not of the
fork model: **a replay runs no process tree at all**, so anything a child would do that the tracer
did not record is simply not done. That is safe only under the syscall-observation assumption below.

### Unsupported

- Non-syscall observations. The supervisor's own comment names them
  (`crates/tracejit-cli/src/main.rs:538-541`): "It cannot see `RDTSC`, `AT_RANDOM` or an observed code
  address, so replay rests on the caller's assumption that the process observes only through
  syscalls." A child receives a fresh `AT_RANDOM` at every `exec`; a replayed run receives none,
  because no `exec` happens. A program that hashes `AT_RANDOM` into its output is recorded as
  `Guarded` and replayed with the cold run's bytes. This is stated in `docs/LIMITATIONS.md`
  ("Observation is ptrace-level") and is the widest unsupported channel in the system.
- Shared anonymous memory across a fork is refused (`crates/tracejit-trace/src/linux.rs:1986`), so
  the converse — a replay that does not share what a native run shared — is at least refused rather
  than mis-replayed.

---

## 5. Concurrent mutation

### What the code does

- `crates/tracejit-core/src/lib.rs:663` — `let guards = validate_all(&candidate.guards, options.guard_mode);`
  is the single surviving validation pass. The comment above it records that a first pass was
  removed in Phase X.
- `crates/tracejit-core/src/lib.rs:667` — `reuse_hit::GuardsPassed::admit(guards)`; on success the
  record becomes admitted and only then can streams be exposed.
- `crates/tracejit-core/src/lib.rs:697` — `let restore = cache.restore_outputs(&candidate.outputs);`
  runs after admission.
- `crates/tracejit-cache/src/lib.rs:714` — restores are serialised by `<cache root>/restore.lock`;
  `:715-718` re-validate every output's precondition and destination inspection; `:1514`
  `validate_output_precondition`, `:4229` `validate_destination_inspection`.
- `crates/tracejit-cache/src/lib.rs` around `:744` — the apply loop renames each staged file over its
  destination, and the Revision 4/5 prepublication checks run inside that loop after the backup and
  before the rename (`PROJECT_STATE.md`, P0-F1 R4-B7 and R5).

### The exact interleaving that breaks soundness

Two variants. The first is measured; the second is the one this survey adds.

**Variant A — an input changes after validation (measured).**

| Time | Actor | Event |
| --- | --- | --- |
| T0 | supervisor | guard pass reads input `F` and yields `F = h0`; every guard passes |
| T1 | external writer | `F` is replaced with content `h1` (same path, same inode or a new one) |
| T2 | supervisor | restore stages and renames the cached output over the destination |
| T3 | supervisor | cached stdout/stderr are exposed; report says `Reused` |

A native run at T1 would have read `h1`. The replay reports the result of `h0`. This is recorded as
measured, not assumed: `docs/TOCTOU_CORRECTNESS_BOUNDARY.md` §2, row 4 — with
`TRACEJIT_TEST_RESTORE_PAUSE_PATH` and an external writer after 1 s, the decision is **`Reused`**,
the output is the old-input output, and the field `undetected_stale_bytes` is `true`. That document
also records the pre-validation and pre-load mutations as detected, and a transient
mutate-then-revert as detected by the metadata guard.

**Variant B — a created path changes after the guard pass (suspected, not measured).**

| Time | Actor | Event |
| --- | --- | --- |
| T0 | supervisor | guard pass runs. The created output's permission obligation is skipped by design (`crates/tracejit-guards/src/permission.rs:543-548`) |
| T1 | external writer | a foreign inode, a directory or a symlink is placed at the recorded output path |
| T2 | supervisor | `restore_outputs` compares the destination (`crates/tracejit-cache/src/lib.rs:715-718`) and refuses |
| T3 | supervisor | retraces; the oracle result is delivered |

At T2 the restore fails closed, so variant B is safe *if* T2 happens after T1. The open question is
the intra-restore window: the prepublication check runs after the backup and before the rename, so a
change in that gap is caught only by the in-loop check, and a change after that check and before the
`rename` is caught by nothing. The Revision 5 experiment closed exactly this case for an in-place
`chmod` **by inserting a check at the last checkpoint**, not by removing the window
(`PROJECT_STATE.md`, R5-B7-PREPUBLICATION-PERMISSION: "Revision 5 refuses, the inode survives"). So:
the window is narrowed and demonstrated, not closed.

### Proven

1. Cached bytes are never exposed before the guard pass admits the record (typestate).
2. A mutation before the guard pass, or before the stream objects are loaded, is detected.
3. A mutation of an *output destination* after the backup, before the rename, is detected for
   identity, link count, mode, uid and gid (Revision 4 and 5 evidence).
4. A mutation of an *input* after the guard pass produces a wrong hit. This is measured and
   documented, not suspected.

### Suspected risk

- The intra-restore gap between the per-output prepublication check and the `rename` is unmeasured.
  Every experiment so far pauses *at* a checkpoint; none races the check itself.

### Unsupported

- A hostile local writer. The trust model states that a process which can write the workspace during
  a hit is outside the contract (`docs/TOCTOU_CORRECTNESS_BOUNDARY.md` §5, "No hostile local writer").
- Two TraceJIT processes restoring the same record are serialised by `restore.lock` within one cache
  root; two processes with different cache roots restoring into one directory are outside it
  (`docs/OUTPUT_RESTORE_SEMANTICS.md` §11).

---

## 6. Output replay

### What the code does

- `crates/tracejit-cli/src/main.rs:586-589` — the supervisor writes the recorded stdout bytes to
  fd 1, flushes, then writes the recorded stderr bytes to fd 2, flushes. Both arms (`Executed` and
  `Reused`) take this path.
- `crates/tracejit-cli/src/main.rs:707` — after the child streams, the supervisor writes its own
  report text to **stderr**: an empty line, `TraceJIT`, `cache HIT`/`MISS`, `stdout`, `stderr`, and
  for a hit the `reuse conditional (assumes syscall-mediated observations; not certified)` line
  (`crates/tracejit-cli/src/main.rs:546`).
- `crates/tracejit-cache/src/lib.rs:943` `fn stage_output` applies the recorded permission bits
  (line 1023) and both recorded timestamps (`crates/tracejit-cache/src/lib.rs:1026-1060`,
  `FileTimes::new().set_accessed(...).set_modified(...)`) to the staged file, then
  `verify_staged_metadata`.
- `crates/tracejit-cache/src/lib.rs:959` — a recorded deletion stages as `StagedOutput::Absence`.
- `crates/tracejit-core/src/lib.rs:1288` — a signal-terminated execution is refused, so a replay
  never has to reproduce a signal death.
- `crates/tracejit-trace/src/linux.rs:6488` — an output carrying an access ACL, a capability
  attribute or an unsupported inode flag cannot be restored and is refused at capture.

### Categories of difference between a replay and a real execution

| # | Difference | Status |
| --- | --- | --- |
| 1 | Nothing: stdout bytes, stderr bytes, exit status/termination, output content and recorded deletions | proven equal by construction — the bytes are the record |
| 2 | Stream **interleaving**: stdout is written in full before stderr starts; a real execution keeps program order | **proven, wrapper-level** — `crates/tracejit-cli/src/main.rs:586-589`; executed for all three arms (plan 3): direct `A1 B1 A2 B2`, cold `A1 A2 B1 B2`, reuse `A1 A2 B1 B2` |
| 3 | The supervisor's report text on stderr, which names the decision (`HIT` vs `MISS`, and the `reuse conditional` sentence) | proven; both arms add text, but not the same text |
| 4 | Inode number and `ctime` of restored files | documented exclusion (`docs/research/EXECUTION_EQUIVALENCE.md`) |
| 5 | `atime`/`mtime` of restored files: the **recorded** times, not "now" | proven and deliberately kept; a stale archive is reproduced on Lua 5.4.6 and zlib 1.3.1 (`docs/OUTPUT_RESTORE_SEMANTICS.md` §2) |
| 6 | Wall-clock fields in the JSON report (`runtime_ns`, `started_unix_ms`, `baseline_runtime_ns`) | proven; a replay is shorter by construction |
| 7 | Parent-directory timestamps and any side effect outside `Obs(E)` | unsupported (section 1) |
| 8 | Non-syscall observations (`AT_RANDOM`, `RDTSC`, code addresses) | unsupported (section 4) |

### Proven

- Content, exit status and termination are the recorded values and cannot drift.
- A restored mode is replayed from the record; the P0-F1 work pinned this, and the pre-P0-F1 blocking
  finding was seven reproductions of a restored `0644` where a fresh run gives `0600`
  (`PROJECT_STATE.md`, "P0 observation-completeness audit"). That defect is now closed by the
  permission layer and the prepublication checks.

### Proven, with the evidence

- **Stream interleaving** (row 2) is proven, and it is a **wrapper** property. Executed on a built
  binary: a direct execution of the alternating fixture leaves `A1 B1 A2 B2`; a cold run under
  TraceJIT and a reuse run both leave `A1 A2 B1 B2`. The supervisor writes all of stdout and then all
  of stderr (`crates/tracejit-cli/src/main.rs:586-589`), so the order is fixed for every run it
  performs. A consumer that merges the streams (`> log 2>&1`, `|&`) therefore sees a different
  sequence from **any** TraceJIT run, cold or warm; reuse adds nothing. Rank 3 in `risk-table.md`,
  with that qualification.
- Row 5 is proven and remains a real limitation: a replayed run can leave an archive older than its
  members.

### Suspected risk

- No suspected risk is left in this section. The one candidate, interleaving, is proven above and is
  attributable to the wrapper rather than to replay.

### Unsupported

- Inode-preserving restore, ACL/capability/inode-flag restore, fresh-timestamp mode. All are
  refused or excluded, not silently approximated.

---

## 7. Cache invalidation and unsupported system effects

### What the code does

The lookup key is only command identity: executable hash, argv, cwd, the whole inherited environment,
and `RuntimeIdentity` (`crates/tracejit-effects/src/lib.rs:1373-1381`). Everything else is invalidated
by a guard failing at hit time, not by the key.

| System effect | Code path | Class |
| --- | --- | --- |
| clocks (`clock_gettime`, `gettimeofday`, `time`) | `crates/tracejit-effects/src/lib.rs:1741` `"process read system clock: {}"` | `Nondeterministic` |
| randomness (`getrandom`, `/dev/urandom`, `/dev/random`) | `crates/tracejit-effects/src/lib.rs:1747`; the device form at `crates/tracejit-trace/src/linux.rs:2738-2743` | `Nondeterministic` |
| network read | `crates/tracejit-effects/src/lib.rs:1753` | `Nondeterministic` |
| network write | `crates/tracejit-effects/src/lib.rs:1771` | `Nondeterministic` |
| IPC write (external) | `crates/tracejit-effects/src/lib.rs:1777` | `Nondeterministic` |
| internal pipe traffic | `crates/tracejit-effects/src/lib.rs:181` (`Ipc`, `cache_key_relevant: false`); packetisation dependence refused (`crates/tracejit-trace/src/linux.rs:3348`) | guarded, not keyed |
| signal sent (`kill`/`tgkill`) | `crates/tracejit-effects/src/lib.rs:1783` | `Nondeterministic` |
| signal delivered to a tracee | `crates/tracejit-trace/src/linux.rs:1096` → same variant | `Nondeterministic` |
| process identity (`getpid`, `getppid`, …) | `crates/tracejit-trace/src/linux.rs:2092`, classified at `crates/tracejit-effects/src/lib.rs:1765` | `Nondeterministic` |
| system information (`sysinfo`, `sched_getaffinity`) | `crates/tracejit-trace/src/linux.rs:2090-2091`, classified at `crates/tracejit-effects/src/lib.rs:1759` | `Nondeterministic` |
| rlimits: stack, nofile, as, rss | in the identity, `crates/tracejit-effects/src/lib.rs:1352-1368`; pure queries are no-ops, `crates/tracejit-trace/src/linux.rs:2025-2040` | guarded by key |
| rlimits: any other (`CPU`, `FSIZE`, `NPROC`, `CORE`, `MEMLOCK`, …) | `crates/tracejit-trace/src/linux.rs:2091` `system_information("prlimit64")` | `Nondeterministic` |
| `setrlimit`/changing `prlimit64` | no modelled arm → `Unknown` (`crates/tracejit-trace/src/linux.rs:2224`) | `Unknown` |
| cgroup placement read via `/proc/self/cgroup` | `crates/tracejit-trace/src/linux.rs:2744` | `Unknown` |
| cgroup limit read via `/sys/fs/cgroup/...` | ordinary file read → content guard; on this host a refused read becomes `"failed filesystem effect is not guardable"` (`crates/tracejit-trace/src/linux.rs:3772`), visible in `benchmarks/results/phaseaa1/` | guarded, or refused |
| cgroup **pressure** (memory available, OOM behaviour) | not observed at all | unsupported |

### Proven

1. An execution that reads a clock, entropy, the network, a process identity or unmodelled system
   information is never eligible. This is `classify` plus `cache_eligible`, and it is why a census
   finds most real commands ineligible (`PROJECT_STATE.md`, "Eligibility is narrower than reported").
2. Clock/entropy/network/process-identity effects are `cache_key_relevant: true` *and*
   `guardable: false` (`crates/tracejit-effects/src/lib.rs:160-172`), so they cannot be smuggled
   into a guard.
3. A cgroup *limit* that the command reads as a file is invalidated by content, the same as any
   other read.
4. The internal-pipe exception cannot hide an input: pipes are process-internal, their content is a
   function of already-guarded inputs, and a packetisation-dependent transfer refuses the record.

### Suspected risk

- **Cgroup pressure is invisible.** A command whose allocation succeeds under one `memory.max` and
  fails under another produces different output without reading any file that a guard compares. The
  identity carries no cgroup path, no `memory.max`, and no OOM score (`crates/tracejit-effects/src/lib.rs:1342-1370`
  lists exactly stack, nofile, as, rss). This is *unsupported* rather than a code defect, but it is
  the closest thing to a silent input in the system, and it is untested.
- **`RLIMIT_CPU`/`RLIMIT_FSIZE` are only caught if the program asks.** A program that hits
  `RLIMIT_FSIZE` gets `EFBIG`, and a failed write is `Unknown` (`crates/tracejit-trace/src/linux.rs:3865`,
  `"failed I/O on fd {fd} is not modeled"`), so that path fails closed. A program whose behaviour
  changes *before* the limit without ever reaching it is not distinguishable. Suspected, low value.

### Unsupported

- Wall-clock duration, scheduling, CPU frequency, memory pressure, cgroup limits not read as files,
  and any observation that does not cross a syscall stop. `docs/research/EXECUTION_EQUIVALENCE.md`
  excludes performance, scheduling, cgroup pressure and wall-clock duration from `Obs(E)`;
  `docs/final/INVARIANTS.yaml:30` records the same exclusion as a named invariant.
