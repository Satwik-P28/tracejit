# P0-F1-D3: sound output-permission reuse — final permission enforcement specification

Status: **implemented and merged.** This document is the contract PR #79 implements; PR #79 merged at
`3fe2d39995b2dd7aff7bf18b83504cdc00822c29` (tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994`).
The table below records the design-time base and the review history, and is kept unchanged as
history. `research/tj-q001/` qualifies the merged implementation against this document; its
`contract-reconciliation.md` lists every statement it checked and any divergence it found.

| | |
| --- | --- |
| Base | `2dd1272711e09fea79c8fa3d803bc32425c66acb` (merge of PR #78; `main` tree `c487a7cceaede8ff7c7237b0370c3e705ae6bd4a`) |
| Branch | `fix/output-prestate-permission-soundness` |
| Review 01 head | `f8c858b88386553459d9256be296f3ab8a5a2d4c` — **CHANGES REQUIRED**, findings B1–B6 |
| Review 02 head | `38009aaee6e9e69250a7be7445df2cb95b08b155` — **CHANGES REQUIRED**, corrections C1–C6 plus nine regression specifications |
| Review 02 verdict | "The staged postcondition architecture is otherwise approved"; production implementation remains gated |
| This revision | D3: closes C1–C6 with the Linux semantics each names, the production location, and the enforcement mechanism; adds the nine review-02 regression specifications (§7.10) |
| Revision 2 scope | supported/refused/limitation contract, ordered permission effects, operation-specific authorization, restoration postconditions, structural completeness, amended matrix |
| Audit evidence | PR #78 at `b9d3b7eba78ef3ac87f55c85c1fa530e1f9360f9`; `docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md` |
| Mandatory counterexamples | `PROC-01`, `PROC-03`, `PROC-04`, `PROC-08`, `FD-06`, `RESTORE-02`, `RESTORE-03` |
| Implementation | merged in PR #79 at `3fe2d399` (tree `29b426e9`); qualified by `research/tj-q001/` |
| Production diff in this branch | none |

The architecture from review 01 is retained: guard the permission-relevant pre-state and creation
context, replay the recorded metadata, refuse ACL-bearing states, and version the record. Review 01
correctly found that this was still a collection of independent metadata checks rather than an
ordered state-transition model, and that several of its assumptions were incomplete. Revision 2
supplied those semantics. Section 3 states exactly what is supported, what is conservatively
refused, and what remains a documented limitation; no requirement is satisfied by silence.

Review 02 accepted that architecture and the six closures above as a design-level improvement, then
rejected six specific enforcement rules as still incorrect or underspecified, and asked for nine
additional regression specifications before approval. Revision 3 corrects the rules in place; it
does not add a new architecture, and it does not substitute an assumption for an obligation.

| Review 01 finding | Where revision 2 closes it |
| --- | --- |
| B1 observable umask, inherited state, shared context | §2.1, §5.2, O1–O6, §7.2 (`R-UMASK-*`, `R-CLONE-*`) |
| B2 complete filesystem credential context | §2.3, §5.3, O9–O12, O34, §7.3 (`R-CRED-*`, `R-CHOWN-AUTHORITY`) |
| B3 ordered permission effects and inode lifetimes | §2.6, §5.1, O22–O23, O36, §7.4 |
| B4 operation-specific parent and destination authorization | §2.4, §5.4, O13–O21, O30–O33, O35, §7.5 |
| B5 special bits and staged-metadata postconditions | §2.5, §5.5, O24–O26, §7.6 |
| B6 structural completeness of permission guards | §2.7, §5.6, O27–O28, §7.7 |

| Review 02 correction | What was wrong in revision 2 | Where D3 fixes it |
| --- | --- | --- |
| C1 shared `fs_struct` | The entry-time mask read was justified with "every `PTRACE_EVENT_CLONE` is `Unknown`". Linux derives the event class from the child's exit signal, so `clone(CLONE_FS\|SIGCHLD, …)` is reported as `PTRACE_EVENT_FORK` and the refusal never fires. | §2.1, §5.2, O6, `R-CLONE-FS-SIGCHLD`, `R-UMASK-MASK-BITS` |
| C2 credential authority | `chmod` and `chown` were grouped under "owner or `CAP_FOWNER`"; ownership changes need `CAP_CHOWN`, and the uncaptured securebits/LSM boundary had no admission predicate and no way to identify the states that depend on it | §2.3, §5.3, O19, O34, `R-CHOWN-AUTHORITY` |
| C3 ordered obligations | The timeline kept every operation and then derived one obligation per final artifact, collapsing `truncate → unlink → recreate`; raw `(dev, ino)` cannot separate recycled inode identities | §2.6, §5.1, §5.6, O22, O36, `R-REPEATED-CREATION` |
| C4 authorization completeness | Missing parent access ACL, parent inode flags, rename-destination ownership and sticky authorization, the recorded access mode, filesystem/mount context, and a probe-failure taxonomy; the default-ACL inheritance sentence was factually reversed | §2.2, §2.4, §5.4, O13, O30–O33, O35, `R-PARENT-ACCESS-ACL`, `R-PARENT-INODE-FLAGS`, `R-RENAME-DEST-OWNER` |
| C5 restoration comparison | `st_mode & 0o7777 == artifact.unix_mode` cannot hold: `output_from_path` stores `st_mode` including `S_IFREG`, so a correct `0644` file records `0o100644` | §2.5, §5.5, O24, `R-STAGE-FULL-MODE` |
| C6 structural completeness | `ObligationId { path, operation }` cannot separate repeated occurrences of one kind on one path, and deriving obligations only from timelines cannot detect an observation and its guard being omitted together | §2.7, §5.6, O27–O28, `R-COMPLETE-MISSING-EFFECT` |

## 1. Causal analysis of the seven counterexamples

The pipeline that matters, in order:

| Stage | Location |
| --- | --- |
| syscall decode | `crates/tracejit-trace/src/linux.rs:1187` (`decode_entry`), open handling `:2380`–`:2432`, `creat` `:1228`–`:1235` |
| pre-state capture | `crates/tracejit-trace/src/linux.rs:2399`–`:2420` (only when `O_TRUNC` is clear) |
| write effects | `crates/tracejit-trace/src/linux.rs:2425`, `:2585`, `:2592`–`:2599`, rename `:2647`–`:2673` |
| identity | `crates/tracejit-core/src/lib.rs:1391`–`:1420`; runtime fields `crates/tracejit-effects/src/lib.rs:1260`–`:1292` |
| dependency reconstruction | `crates/tracejit-effects/src/lib.rs:1333`–`:1533` |
| guard compilation | `crates/tracejit-guards/src/lib.rs:2060`–`:2202` |
| guard validation | `crates/tracejit-guards/src/lib.rs:674`–`:700`; hit path `crates/tracejit-core/src/lib.rs:596`–`:620` |
| output artifact capture | `crates/tracejit-cache/src/lib.rs:1238`–`:1288` (`output_from_path`) |
| restore | `crates/tracejit-cache/src/lib.rs:853`–`:960` (`stage_output`), preconditions `:1349`–`:1400`, parent check `:2224`–`:2250` |

Three facts explain all seven reproductions.

1. **A truncating write records no destination pre-state.** In
   `crates/tracejit-trace/src/linux.rs:2399`, the pre-state read is emitted only when
   `flags & O_TRUNC == 0`. `O_TRUNC` is treated as "old bytes are not an input", which is true for
   content but false for mode: `truncate(2)` and `O_TRUNC` preserve the existing inode's mode and
   ownership. `FileWrite` (`crates/tracejit-effects/src/lib.rs:1009`–`:1014`) carries only path,
   operation and `allows_create`; it carries no mode, owner, umask or destination class.
2. **umask is neither observed nor modelled.** `crates/tracejit-trace/src/linux.rs:4460` lists
   `SYS_umask` among the "known internal" syscalls that decode to `PendingSyscall::None`
   (`linux.rs:1911`). Outside that ignore arm, no production crate mentions umask
   (`rg -n 'umask' crates/tracejit-{core,cache,guards,effects}/src` returns nothing). It is not in `RuntimeIdentity` (`crates/tracejit-effects/src/lib.rs:1260`–
   `:1292`) and therefore not in the lookup key (`crates/tracejit-core/src/lib.rs:1391`–`:1420`).
   Because the return value of `umask(2)` is the previous mask, the omission is observable even
   when the command creates no file at all.
3. **Restoration writes the recorded post-state mode.** `output_from_path` records
   `st_mode`/`st_uid`/`st_gid`/atime/mtime (`crates/tracejit-cache/src/lib.rs:1260`–`:1287`);
   `stage_output` applies ownership and then mode to the staging inode (`:919`–`:947`) and does not
   verify the result. The `OutputPrestate` guard (`crates/tracejit-guards/src/lib.rs:79`–`:91`,
   validation `:674`–`:700`) compares only "absent or writable regular file", and only the compiler
   contract synthesizes it at all (`crates/tracejit-core/src/lib.rs:1085`–`:1130`). Nothing checks
   that the *current* destination mode or the current umask would make a fresh execution leave the
   recorded mode.

| Case | What was observed at record time | Recorded artifact | Reuse-time pre-state | Why every guard passed | Restored vs fresh |
| --- | --- | --- | --- | --- | --- |
| `PROC-01` | `open(O_CREAT\|O_WRONLY\|O_TRUNC, 0666)` on an absent path under umask `022`; no read effect | mode `0644` | path absent, umask `077` | write has no pre-state guard; absence is allowed by `allows_create` (`cache:1371`–`:1375`); no umask anywhere | `0644` vs `0600` |
| `PROC-03` | same under umask `022` | `0644` | absent, umask `002` | same | `0644` vs `0664` |
| `PROC-04` | same under umask `077` | `0600` | absent, umask `022` | same | `0600` vs `0644` |
| `PROC-08` | `O_CREAT\|O_APPEND` creates `log.txt` under `022`; absence *is* recorded as a negative metadata read | `0644` | absent again (deleted), umask `077`; decision reuses the cold record, not the warm one | the negative metadata guard passes on absence; nothing binds the creation to umask `022` | `0644` vs `0600` |
| `FD-06` | `O_TRUNC` over an existing `out.bin` mode `0644`; pre-state not read | `0644` | exists, mode `0600` | no destination guard; precondition only opens for write (`cache:1364`–`:1399`) | `0644` vs `0600` (truncate preserves `0600`) |
| `RESTORE-02` | truncating open over an existing mode `0600` file | `0600` | path deleted; creation under umask `022` | absence allowed; recorded mode replayed | `0600` vs `0644` |
| `RESTORE-03` | truncating open over existing mode `0644` | `0644` | mode changed to `0755` | no destination guard | `0644` vs `0755` |

`PROC-08` is the same mechanism with two candidates: the warm run deoptimised, the mutation removed
the output, and the decision matched the earlier cold candidate whose only pre-state observation was
the negative metadata read. The audit recorded 20/20 guards passed; the guards were correct about
what they were asked and silent about creation mode.

## 2. Linux permission semantics in scope

### 2.1 umask is process state with an observable return value

- `umask(2)` sets the calling process's file-mode creation mask and **returns the previous mask**.
  That return value is an ordinary process observation. A command such as
  `mode_t old = umask(0022); printf("%03o\n", old);` has an observable result that depends on the
  initial inherited mask even though it creates no file. Treating `SYS_umask` as an ignorable
  internal call is therefore unsound independently of output creation.
- **Both the argument and the return value are normalized to `0777`.** The kernel stores
  `mask & 0777` and returns the previously stored value, so bits above `0777` in the argument are
  discarded rather than rejected and the returned value is already masked. `umask(07777)` sets
  `0777`, so a following `0666` creation produces `0000`, not `0600`; `umask(0644)` followed by
  `umask(0)` returns `0644`. The model records `set & 0o777`, and the exit return is normalized the
  same way before it is compared with `previous`.
- The mask lives in the process's `fs_struct`, is copied by `fork(2)`, preserved by `execve(2)`, and
  **shared** by tasks created with `CLONE_FS`. A sibling sharing the structure can change the mask
  concurrently; a value read at syscall exit is not necessarily the value the kernel used for an
  earlier creation.
- **The ptrace event class does not identify shared filesystem state.** Linux reports a forking
  syscall as `PTRACE_EVENT_FORK` when the child is to receive `SIGCHLD`, as `PTRACE_EVENT_VFORK`
  when it is to receive `SIGVFORK`, and as `PTRACE_EVENT_CLONE` otherwise. `clone(CLONE_FS|SIGCHLD,
  …)` is therefore reported as `PTRACE_EVENT_FORK` and never reaches the `PTRACE_EVENT_CLONE`
  refusal at `linux.rs:888`–`:899`. Sharing must be decided from the parsed `clone`/`clone3` flags
  (§5.2); the event-class refusal is kept only as a redundant backstop.
- The mask used for a creation is the one in effect when the creating syscall executes. Once every
  task-creating syscall in the trace has parsed flags containing no `CLONE_FS`, reading
  `/proc/<pid>/status` `Umask:` at the syscall-entry stop observes the value the syscall will use.
- A child inherits the parent's mask **as it stands at the forking syscall**, not as it stood when
  the parent started: `umask(077); fork()` gives the child `077`. A child may then change its own
  copy without affecting the parent, so each process has a separate timeline from that event.
  Capture reads the child's `Umask:` at its first stop and requires it to equal the parent's mask at
  the forking sequence number; a disagreement is a refusal, not an inference.

### 2.2 creation, existing inode, rename and unlink are different operations

- **Creation** (`O_CREAT` on an absent name): with no default ACL on the parent, mode is
  `open.mode & ~umask`; ownership is the effective UID and, for a setgid parent, the parent's GID;
  `O_EXCL` turns an existing destination into `EEXIST`. **A parent default ACL takes precedence over
  umask**, it does not filter the result of umask: when one is present the kernel derives the new
  object's access ACL from the default ACL and uses the requested mode's group bits as the ACL
  mask, and umask is not applied at all. The resulting mode is therefore not `mode & ~umask` and
  cannot be derived from the umask obligation, which is why ACL-bearing parents are refused rather
  than approximated (§5.4). Revision 2 described the opposite order.
- **Truncating write** on an existing inode (`O_TRUNC`, `truncate(2)`, `ftruncate(2)`): mode,
  owner, group and inode identity are preserved; only size, timestamps and content change. umask is
  irrelevant. Writes may clear set-user-ID/set-group-ID bits (see §2.5).
- **Append/write** on an existing inode: same metadata preservation; the pre-state *content* is an
  input and is already guarded when `O_TRUNC` is clear (`linux.rs:2401`–`:2414`).
- **Rename**: the destination receives the *source inode*; the destination's previous metadata is
  irrelevant, but its type decides success (file over directory is `EISDIR`, directory over file is
  `ENOTDIR`), and `RENAME_NOREPLACE`/`RENAME_EXCHANGE` change the operation. The source's mode,
  owner and group travel with it.
- **Unlink/recreation**: removal ends the inode's lifetime; a later creation produces a fresh inode
  with creation semantics again. The final mode of "truncate → unlink → recreate" is determined by
  the *recreation* context, not by the first pre-state.
- **chmod/fchmod/fchown**: override earlier metadata, but they are different authorities. `chmod`
  is permitted for the file's owner or with `CAP_FOWNER`; setting set-group-ID additionally requires
  membership in the file's group or `CAP_FSETID`, otherwise the kernel silently clears the bit.
  `chown` is separate: changing the owner requires `CAP_CHOWN`, an unprivileged caller may only pass
  its own current uid (a no-op), changing the group requires owning the file and belonging to the
  target group or holding `CAP_CHOWN`, and a chown by a caller without `CAP_FSETID` clears
  set-user-ID/set-group-ID. Grouping `chmod` and `chown` under one authority, as revision 2 did, is
  wrong (§5.3).

### 2.3 credentials

The filesystem permission checks use the effective UID/GID, the filesystem UID/GID, the
supplementary group set, and the capability sets that can bypass discretionary checks. The kernel
exposes them in `/proc/<pid>/status`:

- `Uid:` holds real, effective, saved-set and **filesystem** UID (four fields); `Gid:` likewise.
- `Groups:` holds the supplementary group set.
- `CapInh:`, `CapPrm:`, `CapEff:`, `CapAmb:` hold the capability sets; `CapBnd:` bounds what an
  exec can gain.

`credential_identity(pid)` (`crates/tracejit-guards/src/lib.rs:1710`–`:1728`) already hashes `Uid:`,
`Gid:`, `Groups:`, `CapInh:`, `CapPrm:`, `CapEff:` and `CapAmb:` from that file, so the existing
digest covers fsuid/fsgid, supplementary groups and capabilities. What it does **not** do is enforce
that digest for output writes: it is checked for `DirectoryOpened` (`guards:879`–`:893`),
`DirectoryEnumerated` (`guards:947`–`:958`), `FilesystemStats` (`guards:1013`–`:1026`) and
`AccessCheck` (`guards:1271`–`:1286`), but not by `OutputPrestate` or by `FileWrite`. That is gap
B2: the observation exists, the obligation is not attached.

Credential changes matter in two forms:

- **Explicit syscalls** (`setuid`, `setresuid`, `setfsuid`, `setgroups`, `capset`, …) have no typed
  decode arm in `linux.rs`; they fall through the unmodeled branch at `linux.rs:1912`–`:1917` to
  `Effect::Unknown`, which classifies the execution `Unknown` and therefore ineligible
  (`tracejit-effects/src/lib.rs:1709`–`:1713`). This is already fail-closed and is retained.
- **Transitions through exec** happen with no credential syscall at all: a set-user-ID/set-group-ID
  executable or a file with `security.capability` changes the tracee's effective credentials at
  `PTRACE_EVENT_EXEC` (`linux.rs:905`–`:944`). The event emits `ControlEffect::Exec` but no
  credential effect, and `getuid`/`geteuid` are recorded as `KernelStateRead::Identity`
  (`linux.rs:1787`–`:1790`). A record whose process credentials change at exec cannot be replayed by
  a single-credential supervisor and must be refused at record construction.

The supervisor is not privileged: it runs as the invoking user, so a tracee that stays at its
inherited credentials has exactly the supervisor's filesystem context. The design makes that an
explicit invariant rather than an assumption: the tracee's initial credential digest must equal the
supervisor's, and every permission obligation carries the digest of the process that performed it.

Two consequences follow, and revision 2 left both implicit.

- **An exec transition must be observed, not assumed.** A process that is being traced ignores
  set-user-ID and set-group-ID on `execve`, so a fixture whose executable carries the setuid bit can
  legitimately produce no credential change. The obligation is the pre/post digest comparison; a
  capability-gated exec regression must first demonstrate that the intended transition actually
  occurred in the recorded trace (the digest differs and the expected `Uid:`/`CapEff:` fields
  changed). A fixture whose transition did not occur is a fixture failure, not a pass.
- **The supported credential domain needs an admission predicate that can be evaluated.** Revision 2
  named securebits and LSM labels as uncaptured and then treated them as irrelevant without saying
  which states depend on them. §5.3 replaces that with state that is readable
  (`/proc/<pid>/ns/user`, `uid_map`/`gid_map`, `/proc/<pid>/attr/current`) plus an explicit argument
  for why securebits cannot change a DAC decision under the admitted contract.

### 2.4 authorization depends on the operation and the parent

Creating, writing, appending, deleting, renaming and chmod-ing ask the kernel different questions:

- Creation needs write and search permission on the resolved parent, absence of a conflicting
  entry (or `O_EXCL` semantics), no default-ACL masking, and the parent's ownership/setgid state.
- Writing an existing file needs the inode's identity, mode/owner/group, no access-ACL denial, no
  immutable/append-only flag where the operation would fail, and a successful open with the recorded
  access mode: `O_WRONLY` needs `W_OK`, `O_RDONLY` needs `R_OK`, and `O_RDWR` needs both. Read and
  write access are separately authorized, so one "writable " probe does not establish every
  operation on the file.
- Deletion needs write and search on the parent, the target's identity and type, and, in a
  sticky parent, that the caller owns the target, owns the directory, or has `CAP_FOWNER`.
- Rename needs both parents, both sticky rules, source inode identity, and the destination's type
  **and ownership**: replacing an entry in a sticky directory requires owning that entry, owning
  the directory, or having `CAP_FOWNER`, so the destination inode's uid is part of the obligation,
  not just its type.
- chmod/fchown need the target's identity and ownership/authority, not the parent's, and the two have
  different authorities (§2.3).
- An access ACL on the **parent** participates in creating, deleting and renaming inside it, not only
  a default ACL; both must therefore be inspected and refused.
- Directory inode restrictions change the answer independently of mode: `FS_IMMUTABLE_FL` on the
  parent forbids creating, deleting and renaming entries in it, and `FS_APPEND_FL` on the parent
  forbids deleting and renaming existing entries while still permitting creation.
- The filesystem and mount decide whether these questions are even the ones the kernel asks.
  Overlayfs performs copy-up, which changes inode identity in the middle of a run; FUSE and network
  filesystems implement their own permission and caching semantics; a remount or bind mount can
  change `st_dev` under a recorded path. The supported set is explicit (§5.4.4) and everything else is
  refused.

Absence must also be distinguished from an unresolved path, and a confirmed negative from a probe
that could not run: `ENOENT` for the final component under a fully resolved, non-symlink parent is
absence; `EACCES`, `ENOTDIR`, `ELOOP`, `ENAMETOOLONG`, `EIO` or an unresolvable ancestor is *not*
absence and must fail closed. The same distinction applies to the ACL and inode-flag probes (§5.4.5):
`ENODATA`/`ENOTSUP` from the xattr probe and `ENOTTY`/`EOPNOTSUPP` from `FS_IOC_GETFLAGS` are
confirmed absence, while an unreadable result is unresolved and refuses. The cache already refuses
symlinked or non-directory output ancestors (`cache:2224`–`:2250`), and output paths with symlink
ancestors are made ineligible at record time (`core:1219`–`:1225`); the new guard must preserve
those invariants rather than re-resolving the path differently.

### 2.5 special bits and metadata restoration

A write does not universally preserve set-user-ID/set-group-ID. The kernel clears them on write by
a process without `CAP_FSETID`, and `chown` clears them as well. `chmod` can also silently clear
set-group-ID when the caller is not in the file's group and lacks `CAP_FSETID`. Therefore:

- the recorded artifact is the authority for the *final* mode, because it is captured after the
  native execution (including any kernel clearing);
- a regression expectation for a special bit must come from fresh native execution under the same
  credentials, not from an assumption that the bit survives;
- restoration must verify the staged mode/owner/group after chown+chmod (`cache:923`–`:947`), because a successful
  `chmod` does not prove every requested bit was retained;
- comparisons must use all `07777` bits. The audit harness already does
  (`benchmarks/phase_w1/audit.py:60`), while an existing integration assertion masks to `0777`
  (`crates/tracejit-cli/tests/linux_integration.rs:2386`); the implementation must use `07777`
  everywhere. **The artifact itself does not store a permission mask today**: `output_from_path`
  records `metadata.permissions().mode()` (`cache:1258`–`:1266`), which is the whole `st_mode`
  including `S_IFREG`, so a regular `0644` file is stored as `0o100644`. A comparison of
  `st_mode & 0o7777` against that value can never hold, and revision 2 wrote exactly that
  comparison. The recorded value must be normalized (§5.5), with the file type kept separately;
  passing the full mode to `chmod` happened to work because `chmod` ignores the type bits, which is
  why the defect was invisible at restore time.

Immutable (`FS_IMMUTABLE_FL`) and append-only (`FS_APPEND_FL`) inode flags make writes fail
regardless of mode, and cannot be reproduced by writing a staging file and renaming it. They are
detected and refused.

### 2.6 permission effects are ordered, and a pathname is neither an inode nor a lifetime

A pathname can name different inodes during one execution: an existing file can be truncated,
unlinked, recreated, renamed, or replaced while a descriptor still refers to the old inode. The
first pre-state per path therefore cannot describe the final permission state. The model keeps an
ordered timeline per path and an inode identity (`st_dev`, `st_ino`) for descriptor operations.

Raw `(st_dev, st_ino)` is an identity while the inode exists, but it is not a lifetime: a
filesystem may reuse an inode number after unlinking, and the trace cannot tell a recycled number
from the original without a creation event between the two observations. The model therefore uses a
logical `LifetimeId` (§5.1) that is derived from the trace's own create/unlink/recreate sequence and
carries the raw identity only as diagnostic data. Two lifetimes observing the same raw identity in
one trace are ambiguous and refuse reuse rather than being merged.

A descriptor metadata operation after its pathname was replaced must be attached to the inode the
descriptor actually refers to, or refused; it must never be attributed to the current name.

### 2.7 record version alone is not completeness

`artifact_version` and a record-level marker say which schema was intended, not that every required
obligation was actually captured, compiled and attached. A version-3 record missing one creation
guard would pass a version check.

Two further properties are required, and revision 2 had neither:

- **Occurrence identity.** An obligation is identified by the effect occurrence that produced it, the
  performing process, the inode lifetime and the operation — not by its pathname and operation kind.
  A path created twice, or truncated and then recreated, yields distinct obligations; a set keyed by
  `(path, operation)` collapses them.
- **Independent reconciliation.** Deriving the required set from the permission timeline alone cannot
  detect a timeline observation and its guard being dropped together: the reduced set is still
  internally consistent. The completeness check must reconcile the ordinary effect stream — which is
  recorded for content, dependency and output reasons and is consumed by the existing pipeline —
  against the permission observations and the compiled guards, so that a missing pair leaves a
  mismatch on the ordinary side.

The record carries the explicit obligation set, and admission re-derives the required set from the
candidate's own effects and outputs and requires exact equality with the stored set and the
compiled guard obligations (§5.6).

## 3. Supported contract, conservative refusal, documented limitation

Every new requirement in this design falls into exactly one class. "Refused" means the record is
made ineligible (`DeterminismClass::Unknown`) or the candidate is rejected before any destination
mutation; it is never a silent pass.

| Area | Supported | Conservatively refused | Documented limitation |
| --- | --- | --- | --- |
| umask | initial mask read before exec; every `SYS_umask` observed and normalized to `0777`; fork children with their inherited value checked against the parent at the forking event; exec preserving the mask; dynamic changes fully replayed from the guarded initial mask | unreadable `Umask:` field; entry/exit mask disagreement; child mask not equal to the parent's at fork; any parsed `clone`/`clone3` flags containing `CLONE_FS`, regardless of ptrace event class; a task-creating syscall whose flags were not parsed | a future relaxation of `CLONE_FS` eligibility requires a shared-`fs_struct` model |
| credentials | inherited credentials; `Uid`/`Gid` (including fsuid/fsgid), `Groups`, `CapInh/Prm/Eff/Amb/Bnd`, `NoNewPrivs`; identical user namespace and LSM label; non-root and root alike | explicit credential-changing syscalls (already `Unknown`); credentials that differ between effects; an exec that changes the digest; a nested or remapped user namespace; an unreadable or differing LSM label | securebits are not captured, and cannot affect a DAC decision because no credential transition is admitted (§5.3) |
| output creation | absent or existing regular file, exact `07777` mode/uid/gid, parent identity/mode/uid/gid/setgid/sticky, both ACL-absence and inode-flag absence on the parent, `O_EXCL`, `O_TRUNC`, `O_APPEND`, the recorded access mode, explicit `chmod` and supported `chown` | ACL-bearing parents or destinations; symlinked or non-directory ancestors; special files; multi-link destinations; `O_TMPFILE`; parent `FS_IMMUTABLE_FL`; a uid-changing or foreign-group `chown` | file capabilities and other permission-affecting xattrs |
| ordered effects | truncate → unlink → recreate; create → rename → chmod; multiple writes; repeated creation of one path; descriptor metadata with a tracked lifetime | rename exchange/noreplace flags; descriptor metadata on an inode whose lifetime cannot be tracked; two lifetimes observing one raw `(dev, ino)`; writes through inherited descriptors | mmap writes are already outside the accepted contract |
| parent authorization | exact parent `(dev, ino, uid, gid, mode 07777, setgid, sticky, default ACL, access ACL, immutable, append-only)` for creation/deletion/rename | parent changed, inaccessible, resolution ambiguous, any ACL present, or an inode restriction set | mount-option changes are covered by the existing mount-namespace guard where recorded |
| rename destination | destination class, type compatibility, destination inode identity, destination uid for the sticky rule, both parent contexts | destination is a directory; sticky replacement without ownership or `CAP_FOWNER`; nonzero `renameat2` flags | none: the destination is an obligation, not an inference from type |
| filesystem and mount | the supported `statfs` type set on a local device, with stable `st_dev` and mount identity between record and reuse | overlayfs, FUSE, network filesystems, unknown types, `st_dev` change, read-only mount at reuse | the set is a first-patch decision and may be widened with evidence |
| restoration | chown → chmod → timestamps, then verified staged metadata (normalized `07777` mode, type, uid, gid, one link) before publication | staged metadata differs from the artifact; non-regular staging inode; immutable/append-only destination; ACL or capability xattr on destination, parent or staging inode | multi-output restoration is still not crash-atomic (existing limitation) |
| completeness | occurrence-identified obligations, exact equality of ordinary-effect occurrences, timeline observations and compiled guards, artifact-to-creation anchoring | version-3 record missing, duplicating or over-claiming an obligation; unknown obligation schema; legacy record; an artifact naming a creation occurrence that does not exist | none: a record that fails the invariant is never admitted |

## 4. Permission obligation matrix

Mechanisms: **ID** = execution identity; **E** = captured effect/timeline; **G** = synchronous
guard; **R** = conservative refusal. "Production location today" and "Observed today" describe the
production code at the design-time base, **before** PR #79: they are a historical column pair, not a
statement about the merged implementation. The obligations the merged code enforces are listed in
`research/tj-q001/contract-reconciliation.md`.

| # | Obligation | Linux semantics | Production location today | Observed today | Proposed enforcement |
| --- | --- | --- | --- | --- | --- |
| O1 | Initial inherited umask | process `fs_struct` mask, inherited across fork and preserved by exec | `linux.rs:4460` ignores `SYS_umask`; `linux.rs:1911` decodes it to `None`; no field in identity or effects | not observed | **E**: read `/proc/<pid>/status` `Umask:` at the first pre-exec stop; store per process. **G**: new `ProcessUmask` obligation requires the supervisor's current mask to equal it. **R** if unreadable |
| O2 | `SYS_umask` return value | returns the previous mask; observable even with no creation | ignored like O1; stdout is replayed on a hit | return not recorded; an observable `umask()` return can diverge | **E**: typed `UmaskChange { previous, set }` at syscall entry, cross-checked against the exit return; **G** initial-mask equality plus timeline replay. **R** on disagreement |
| O3 | umask used by each creation | creation mode is `mode & ~umask` at syscall execution | no per-open mask; pre-state only when `O_TRUNC` is clear (`linux.rs:2399`) | not observed | **E**: mask read at open entry, verified unchanged at exit; per-creation timeline. **G**: initial mask + replayed change sequence must reproduce it |
| O4 | dynamic umask changes and their order | later creations use later masks; returned values depend on the sequence | ignored | not observed | **E**: ordered per-process timeline; **G**: derive each creation mask from the guarded initial mask and the recorded `set` sequence. **R** if any step is missing |
| O5 | child umask inheritance | `fork` copies the mask; the child may then diverge | ignored; `fork` children are adopted (`linux.rs:879`–`:903`) | not observed | **E**: child's inherited mask read at its first stop; separate timeline; **G**: same simulation, keyed by pid |
| O6 | shared filesystem context | `CLONE_FS` shares the mask; a sibling can change it concurrently | only `PTRACE_EVENT_CLONE` pushes an ineligibility `Unknown` (`linux.rs:888`–`:899`); `SYS_clone`, `SYS_clone3`, `SYS_fork`, `SYS_vfork` are known-internal and decode to `None` (`linux.rs:4478`–`:4481`), so their flags are never read | ineligible only when the kernel happens to classify the call as `PTRACE_EVENT_CLONE` | **E**: parse `clone` flags from `args[0]` and `clone3` from `struct clone_args` in tracee memory; **R**: any parsed `CLONE_FS`, and any unparsed task-creating syscall, independent of the event class (O30 keeps the event-class refusal as a backstop only) |
| O7 | destination class and `O_EXCL` | `O_TRUNC` preserves an existing inode; `O_CREAT` creates only when absent; `O_EXCL` fails when present | class only for `O_CREAT` without `O_TRUNC` (`linux.rs:2399`–`:2420`); restore precondition `cache:1371`–`:1399` | partial: writable regular file vs absent | **E**: `Absent`/`Existing{type, mode 07777, uid, gid}` at the first permission-relevant operation on the inode, including `O_TRUNC`, plus the open flags. **G**: exact class comparison; `O_EXCL` + existing fails |
| O8 | existing mode/owner/group | truncate/append preserve `07777`, uid and gid | `FileWrite` has no metadata (`effects:1009`–`:1014`); artifact records the post-state (`cache:1260`) | not observed at the destination | **E/G**: exact pre-mode `07777`, uid, gid, type and link count |
| O9 | credential digest for permission operations | checks use EUID/EGID, fsuid/fsgid, groups, capabilities | `credential_identity` hashes seven `/proc/status` keys (`guards:1710`–`:1728`); enforced for directory/statfs/access guards (`:879`, `:947`, `:1013`, `:1271`) but not for outputs | observed but not enforced for writes/creation | **E**: digest on every permission obligation; **G**: equality with `credential_identity(0)` before any mutation. **R** if absent |
| O10 | fsuid/fsgid, supplementary groups, capabilities | all participate in DAC and ownership outcomes | included in the seven-key digest; credential-changing syscalls have no arm and fall to `Unknown` (`linux.rs:1912`) | digest available; syscalls already ineligible | **G**: digest equality; **R** retains ineligibility for `setuid`/`setgid`/`setfsuid`/`setgroups`/`capset` and friends |
| O11 | credential transition through exec | setuid/setgid executables and file capabilities change effective credentials without a credential syscall | `PTRACE_EVENT_EXEC` emits only `ControlEffect::Exec` (`linux.rs:905`–`:944`) | not observed as a credential change | **E**: pre/post digest at exec; **R** if the digest changes. A future guarded model may admit it; this patch does not |
| O12 | supervisor represents the tracee | permission probes and restoration run as the supervisor | guards compare `credential_identity(0)` to the tracee's recorded digest (`guards:879`–`:893`, `:1314`–`:1334`) | true for inherited credentials; false after a setuid exec | **G**: every permission obligation carries a digest equal to the supervisor's at validation; **R** if the record contains more than one permission digest or the initial digest differs |
| O13 | parent identity and restrictions | new inode's GID and visibility depend on the parent; setgid/sticky change outcomes; an access ACL or `FS_IMMUTABLE_FL`/`FS_APPEND_FL` on the parent independently forbids or restricts creation, deletion and rename | none; cache checks only that ancestors are real directories (`cache:2224`–`:2250`) | not observed | **E**: parent `(dev, ino, uid, gid, mode 07777, setgid, sticky, default ACL, access ACL, immutable, append-only)`; **G**: exact equality and absence of both ACLs and both flags |
| O14 | creation authorization | write + search on the parent, ACL absence, `O_EXCL` semantics | none | not observed | **G**: parent metadata equality plus credential equality determines the answer; `faccessat2(AT_EACCESS, W_OK\|X_OK)` on the resolved parent is a cross-check, not the proof. **R** on any probe error |
| O15 | default ACL on the parent | masks the creation mode and inherits ACL entries | none | not observed | **R** if present at record or reuse; **G** requires absence otherwise (`system.posix_acl_default`) |
| O16 | access ACL on a destination | grants/denies access independently of mode | none | not observed | **R** if present at record or reuse; **G** requires absence (`system.posix_acl_access`) |
| O17 | existing write/truncate authorization | needs a successful writable open; mode/owner/ACL/flags decide | restore opens write-only and requires one link (`cache:1364`–`:1399`) | access checked, permission context not | **G**: O7/O8/O9 plus immutable/append-only refusal; `faccessat2` cross-check |
| O18 | append | content is an input; metadata preserved | content/fingerprint recorded when `O_TRUNC` is clear (`linux.rs:2401`–`:2414`) | content guarded; metadata not | **E/G**: existing-write obligations plus the retained content guard |
| O19 | chmod and chown authority, separately | `chmod`: owner or `CAP_FOWNER`, setgid also needs group membership or `CAP_FSETID`. `chown` uid: `CAP_CHOWN`. `chown` gid: owner and member of the target group, or `CAP_CHOWN`. `chown` without `CAP_FSETID` clears setuid/setgid | `MetadataWrite` (`linux.rs:1245`–`:1255`, `:2592`–`:2599`), final mode captured in the artifact | effect recorded; target identity and authority not guarded | **E**: target inode identity, operation kind (`Chmod`/`ChownUid`/`ChownGid`) and requested values; **G**: target type/uid/mode at the recorded lifetime, credential equality. **R**: uid-changing and foreign-group chown; **supported**: `chmod`, and gid change by the owner into a group it belongs to |
| O20 | deletion authorization | parent write+search; sticky parent restricts deletion to the target owner, directory owner or `CAP_FOWNER` | delete effect (`linux.rs:2647`–`:2653`); restore requires absent or one-link regular file (`cache:1362`–`:1370`) | target type checked at restore; parent/sticky not | **E**: parent context, target inode identity/type/uid/nlink; **G**: parent equality, sticky rule, target state. **R** if unresolvable |
| O21 | rename authorization | source inode moves; both parents authorize; destination type decides success; exchange/noreplace differ | rename effects (`linux.rs:2655`–`:2661`); source fingerprint recorded as a read | source metadata partially guarded; parents and destination type not | **E**: source inode metadata, both parent contexts, destination class, flags; **G**: all of them. **R** for directory destinations and non-zero `renameat2` flags (already `Unknown` today) |
| O22 | ordered effects and inode lifetime | truncate/unlink/recreate and rename/chmod change which context determines the final mode; inode numbers can be recycled after unlink | dependencies collapse to the first write per path (`effects:1333`–`:1369`); outputs keep only the last operation (`core:1523`–`:1536`) | order lost for permissions | **E**: ordered `PermissionTimeline` per path and per logical `LifetimeId` derived from create/unlink/recreate (O36); external pre-state separated from internal transitions; one obligation per occurrence, never one per final artifact; **R** for sequences the model cannot represent |
| O23 | descriptor metadata after pathname replacement | an fd refers to an inode, not to the current name | fd effects resolve through the recorded path (`linux.rs:1236`–`:1255`) | may attribute a metadata write to a replaced path | **E**: `(dev, ino)` captured at open, rename/unlink tracked; **G** attaches the operation to the inode. **R** if identity is unknown or the inode has multiple links |
| O24 | staged metadata postcondition | `chmod`/`chown` may silently clear special bits; success does not prove the requested metadata; the recorded value is a full `st_mode`, not a permission mask | `stage_output` chowns then chmods (`cache:919`–`:947`) and does not verify; `output_from_path` stores `metadata.permissions().mode()` (`cache:1258`–`:1266`) | not checked | **E**: artifact v3 stores `unix_mode = st_mode & 0o7777` and `unix_file_type` separately, and decoding rejects any mode with bits outside `07777`. **G/postcondition**: after metadata application, `fstat` the staging inode and require `(st_mode & 0o7777) == unix_mode`, `(st_mode & S_IFMT) == unix_file_type == S_IFREG`, one link, uid and gid equal; **R** the candidate before publication on mismatch |
| O25 | special bits in tests and artifacts | write/chown/chmod can clear setuid/setgid; final state is execution-dependent | artifact stores `st_mode`; one integration assertion masks `0777` (`tests/linux_integration.rs:2386`) | artifact correct; some comparisons lose bits | **E/G**: pre-mode equal; artifact is the authority; regression expectations from fresh native execution; all comparisons use `07777` |
| O26 | immutable / append-only inode flags | `FS_IMMUTABLE_FL`/`FS_APPEND_FL` make writes fail irrespective of mode | none | not observed | **R** if either flag is set on a destination or metadata target (`FS_IOC_GETFLAGS`) |
| O27 | structural completeness of obligations | a version marker does not prove guards exist, and a path-keyed identity cannot separate repeated occurrences | artifact version checked at `cache:854`; no record-level obligation manifest | version only | **E**: occurrence-keyed obligation manifest on the record, artifacts anchored to their creation obligation; **G/admission**: independently reconcile ordinary effect occurrences, timeline observations and compiled guards, and require exact equality (O28) |
| O28 | legacy/version handling | old records lack the new semantics | `OUTPUT_ARTIFACT_VERSION = 2` (`cache:48`); `StoredExecution` has no obligation marker (`cache:93`–`:113`) | v2 artifacts are accepted and replayed | **R**: artifact v3 (normalized mode, file type, lifetime, origin), record `permission_obligations` manifest with `schema = 2`, new guard variants; legacy records retrace once and are never admitted |
| O29 | other permission-affecting metadata | file capabilities, SELinux labels and other xattrs are not reproduced by content+mode | not captured | not observed | **R** when present on a destination, parent or staging inode (§5.5 inspection table); documented limitation otherwise. ACLs are covered by O15/O16 |
| O30 | task creation without shared filesystem state | `CLONE_FS` is a flag, not an event class; `fork`/`vfork` never share it | `clone`/`clone3`/`fork`/`vfork` are known-internal (`linux.rs:4478`–`:4481`); only `PTRACE_EVENT_CLONE` refuses (`:888`–`:899`) | not parsed | **E**: `clone` flags from `args[0]`, `clone3` from `clone_args` (pointer `args[0]`, size `args[1]`); **R**: `CLONE_FS` present, struct unreadable, size below `CLONE_ARGS_SIZE_VER0`, or no parsed flag set for a task-creating syscall. **G**: no reuse-time check is possible or needed; the refusal is at record construction |
| O31 | recorded access mode | `O_WRONLY` needs `W_OK`, `O_RDONLY` needs `R_OK`, `O_RDWR` needs both; the owner/group/other class and `CAP_DAC_OVERRIDE`/`CAP_DAC_READ_SEARCH` decide the answer | open flags decoded for content purposes; no access obligation | partially | **E**: the open access mode with the operation; **G**: derive the required `R_OK`/`W_OK` set from the flags and evaluate it from the guarded mode/uid/gid/groups/capabilities, modelling the capability bypasses exactly. `faccessat2(AT_EACCESS)` is a cross-check only |
| O32 | parent inode restrictions | `FS_IMMUTABLE_FL` on a directory forbids creating, deleting and renaming entries; `FS_APPEND_FL` forbids deleting and renaming entries but permits creation | none | not observed | **E**: both flags in `ParentContext`; **G**: equality plus refusal when set for an operation they obstruct. Probe `FS_IOC_GETFLAGS` on an `O_RDONLY|O_DIRECTORY` fd; `ENOTTY`/`EOPNOTSUPP` is confirmed absence |
| O33 | rename destination authorization | replacing an entry in a sticky directory needs ownership of the entry, ownership of the directory, or `CAP_FOWNER`; the destination type decides success | rename effect records source and destination; destination metadata not recorded | not observed | **E**: destination class, inode identity, uid, type, link count, destination parent context; **G**: type compatibility, sticky rule, parent equality. **R** for directory destinations and nonzero `renameat2` flags |
| O34 | supported credential domain | DAC decisions depend on credentials *and* on the namespace and LSM context in which they are interpreted | the seven-key digest covers credentials only; `/proc/<pid>/ns/user` and `attr/current` are never read | not observed | **E/G**: an admission predicate over `ns/user` identity, `uid_map`/`gid_map`, LSM label and the digest; **R** on a namespace or label mismatch, or an unreadable label. Securebits are excluded by argument, not by assumption (§5.3) |
| O35 | probe-failure taxonomy | a negative answer and an unanswerable question are different facts | not applicable today (no ACL/flag probes) | not observed | **E/G**: per-probe classification — `ENODATA`/`ENOTSUP` (xattr) and `ENOTTY`/`EOPNOTSUPP` (`FS_IOC_GETFLAGS`) are confirmed absence; every other error is unresolved and refuses; `ENOENT` on a final component under a resolved parent is absence, while `EACCES`/`ELOOP`/`ENOTDIR`/`ENAMETOOLONG`/`EIO` is unresolved |
| O36 | logical inode lifetime | `(dev, ino)` identifies an inode while it exists but can be recycled after unlink | none | not observed | **E**: `LifetimeId::{External{dev,ino,first_sequence}, Created{sequence}}` assigned from the trace's own create/unlink/recreate sequence; **G/admission**: refuse two lifetimes that observe the same raw identity in one trace, and refuse descriptor operations whose lifetime is unknown |

## 5. Architecture

### 5.1 Ordered permission effects (closes B3, C3)

The permission model is a timeline, not a first-write snapshot. Both are derived from the same
ordered `EffectRecord` list, but they answer different questions:

- the **content** dependency keeps the existing "first read before the first write" rule, because
  bytes observed before the first write are the input;
- the **permission** model keeps every permission-relevant transition, in sequence, with inode
  identity.

```rust
// tracejit-effects
pub struct InodeId { pub dev: u64, pub ino: u64 }

/// A logical lifetime, not a raw identity: the same `(dev, ino)` can be recycled after unlink.
pub enum LifetimeId {
    /// An inode that existed before the run, keyed by its first observation.
    External { dev: u64, ino: u64, first_sequence: u64 },
    /// An inode created by this run, keyed by the creating occurrence.
    Created { sequence: u64 },
}

pub enum PermissionOp {
    Observe  { lifetime: LifetimeId, prestate: OutputPrestate, parent: ParentContext },
    Create   { lifetime: LifetimeId, context: CreationContext },
    Truncate { lifetime: LifetimeId, access: AccessMode },
    Append   { lifetime: LifetimeId, access: AccessMode },
    Write    { lifetime: LifetimeId, access: AccessMode },
    Chmod    { lifetime: LifetimeId, mode: u32 },
    ChownUid { lifetime: LifetimeId, uid: u32 },
    ChownGid { lifetime: LifetimeId, gid: u32 },
    Rename   { lifetime: LifetimeId, from: PathBuf, to: PathBuf,
               source_parent: ParentContext, destination_parent: ParentContext,
               destination: DestinationClass },
    Unlink   { lifetime: LifetimeId, parent: ParentContext },
}

/// One occurrence. `sequence` is the effect sequence number, and it is part of the obligation's
/// identity, so two creations of one path are two obligations and never one.
pub struct PermissionOccurrence {
    pub sequence: u64,
    pub process: ProcessIdentity,
    pub path: PathBuf,          // diagnostic: a name, not an identity
    pub operation: PermissionOp,
}

pub struct PermissionTimeline {
    pub lifetime: LifetimeId,
    pub occurrences: Vec<PermissionOccurrence>, // ordered, never collapsed
}
```

Construction rules:

1. The first operation on a lifetime not created by the run is an **external** obligation: exact
   prestate (class, `07777` mode, uid, gid, link count) plus the operation-specific parent context.
2. Operations on a lifetime created earlier in the same run are **internal**. They are not guarded
   against the current filesystem; they are replayed symbolically from the creation context so the
   final state is derived, not assumed.
3. A creation is an obligation in its own right: umask, requested mode, parent context, credential
   digest, flags. This is why "truncate → unlink → recreate" needs the creation context even though
   its first pre-state is an existing file, and why the resulting obligation count is greater than
   one for one final artifact.
4. Rename moves a lifetime from one path to another; subsequent operations on either path are
   attached to the lifetime, not the name.
5. A lifetime is assigned by the trace's own sequence: an `External` lifetime begins at its first
   observation, a `Created` lifetime at its creating occurrence. A raw `(dev, ino)` observed in two
   lifetimes within one trace is ambiguous (possible recycling) and the record is `Unknown`.
6. If an operation cannot be attached to a known lifetime (descriptor metadata after the path was
   replaced without captured identity, writes through inherited descriptors, an inode with multiple
   hard links, `renameat2` exchange/noreplace, `O_TMPFILE`), the record is `Unknown`.
7. The final artifact is still the recorded post-state. Admission validates that the guarded initial
   state plus the fixed occurrence sequence and guarded contexts produce it; it does not recompute
   or rewrite the artifact. Each artifact names the `LifetimeId` it left behind and the creation or
   external occurrence that produced it (§5.6), so it cannot be satisfied by a different occurrence.

Supported multi-transition sequences (each one is an explicit regression row): truncate → unlink →
recreate; create → rename → chmod; multiple writes; truncate → chmod; unlink → create; repeated
creation of one path; descriptor metadata after a rename **when the descriptor's lifetime was
captured**. Anything outside that set is refused, not interpreted: this first patch does not carry a
symbolic permission interpreter, and a sequence it cannot represent is `Unknown` rather than an
approximation. Narrowing eligibility is the accepted cost of not guessing.

`reconstruct_dependencies` gains `InputDependency::PermissionTimeline`; the existing first-write
folding at `effects:1333`–`:1369` remains for content and is no longer used to derive permission
obligations. `output_paths` (`core:1523`) still identifies which paths need artifacts; the timeline
determines which obligations each artifact requires.

### 5.2 umask model (closes B1, C1)

`SYS_umask` becomes a modelled operation, not an ignored internal call, and the shared-context
refusal moves from the ptrace event class to the syscall's own flags.

**Parsing the sharing flags.** `SYS_clone`, `SYS_clone3`, `SYS_fork` and `SYS_vfork` are listed as
known-internal (`linux.rs:4478`–`:4481`) and decode to `PendingSyscall::None`, so no flag is examined
today. Capture gains a decode arm:

- `clone`: `flags = args[0]` (x86_64).
- `clone3`: `struct clone_args` at `args[0]`, size `args[1]`; read it from tracee memory at entry. A
  size below `CLONE_ARGS_SIZE_VER0`, a short read, or an unreadable address is a refusal.
- `fork` and `vfork`: no `CLONE_FS` is possible; no flag parse is required.

Any parsed flag word containing `CLONE_FS` makes the record `Unknown` with reason "shared filesystem
context", whichever ptrace event the kernel reports. A task-creating syscall whose flags were not
successfully parsed is also `Unknown`, because an absent flag set is not evidence that sharing is
absent. The `PTRACE_EVENT_CLONE` refusal (`linux.rs:888`–`:899`) stays as a redundant backstop and is
no longer the justification for anything.

```rust
pub struct UmaskChange { pub previous: u32, pub set: u32 } // both already & 0o777

pub struct ProcessUmaskContext {
    pub pid: u32,
    pub start_time: u64,                  // disambiguates pid reuse
    pub inherited: u32,                   // read before exec can change it
    pub fork_sequence: Option<u64>,       // the forking occurrence, for a child
    pub parent_pid: Option<u32>,
    pub changes: Vec<(u64, UmaskChange)>, // sequence-ordered, normalized
}
```

Capture:

- **Initial mask.** At the first pre-exec stop, read `/proc/<pid>/status` `Umask:` for the root
  tracee and for every forked/adopted child at its first stop. This is the mask inherited from the
  parent; `fork` copies it and `exec` preserves it.
- **`umask(2)` calls.** At syscall entry, read the mask in effect from `/proc/<pid>/status` and record
  it as `previous`; record `set = args[0] & 0o777`. At syscall exit, compare the return register
  with `previous` after the same normalization; a disagreement makes the record `Unknown`. Bits
  above `0777` in the argument are not an error and do not refuse the record: the kernel discards
  them, so the model must normalize them the same way rather than reject the case.
- **Creations.** At every creation-capable open entry, read the creating process's mask and store
  it in `CreationContext.umask`; at exit, re-read and require the same value. This is the mask the
  kernel used, not one inferred after the fact.
- **Inheritance.** For a child, require `child.inherited == parent mask at child.fork_sequence`.
  The comparison is against the parent's mask at the forking event, not at process start, so
  `umask(077); fork()` correctly gives the child `077` while `fork(); umask(077)` in the child gives
  the parent's earlier value. A mismatch is `Unknown` and is reported as a capture defect.
- **Shared contexts.** Refused from the parsed flags above. This is what makes reading the mask at
  entry sound: no admitted record contains a sibling that could change the `fs_struct` concurrently.
- **Unreadable status.** A missing `Umask:` field, an unreadable `/proc/<pid>/status`, or an
  unparsed task-creating syscall makes the record `Unknown`.

Guard:

```rust
pub struct UmaskExpectation {
    pub pid: u32,
    pub start_time: u64,
    pub inherited: u32,
    pub fork_sequence: Option<u64>,
    pub parent_pid: Option<u32>,
    pub changes: Vec<(u64, UmaskChange)>,
}

Guard::ProcessUmask { expectations: Vec<UmaskExpectation> }
```

Validation reads the supervisor's mask non-mutating from `/proc/self/status` and requires it to
equal the root expectation's `inherited` for any record that has a permission obligation or an
observable `umask()` return. It then replays each pid's `set` sequence from its inherited value,
requires the recorded `previous` of every change to equal the replayed value, and requires every
recorded creation mask to match. Fork expectations must be internally consistent (the parent's
replayed value at `fork_sequence` equals the child's `inherited`). No `umask(2)` call is made by the
guard: calling it would mutate the supervisor and race with other threads. A program that only
calls `umask()` and prints the previous value is guarded by the same equality, because the returned
value is the inherited mask. A program that changes the mask and creates nothing is also supported,
because the change sequence is deterministic and the initial mask is guarded.

### 5.3 credential context (closes B2, C2)

```rust
pub struct PermissionCredential {
    pub digest: Hash,      // Uid/Gid (incl. fsuid/fsgid), Groups,
                           // CapInh/Prm/Eff/Amb/Bnd, NoNewPrivs
    pub pid: u32,
}
```

- The existing `credential_identity` hashing (`guards:1710`–`:1728`) is retained. A second,
  permission-specific digest adds `CapBnd:` so that exec-time privilege gain is represented.
  `NoNewPrivs` is compared separately, through the domain's `extra` field, and both sides read the
  value the command inherited: capture reads `/proc/self/status`, not the tracee, because the
  supervisor sets the bit in the tracee before `execve` when it installs the policy (see the
  credential table above). Existing guards keep their current digest; the new digest is used only by the new
  permission obligations (no silent semantic change to `AccessCheck` and friends).
- Every permission obligation carries the digest of the process that performed the operation.
  Validation compares it with `credential_identity(0)` / the permission digest of the supervisor.
  A record whose permission obligations carry more than one digest is refused at construction: a
  single supervisor cannot represent two filesystem identities, and the cause is normally a setuid
  exec or a credential syscall.
- Explicit credential-changing syscalls remain unmodeled (`linux.rs:1912`) and therefore `Unknown`.
- `PTRACE_EVENT_EXEC` gains a pre/post digest comparison. If the digest changes, the record is
  `Unknown` with the reason "credentials changed at exec". This closes the setuid-exec transition
  that has no credential syscall.
- The supervisor-representation invariant is stated and checked: at record time the tracee's
  initial digest must equal the supervisor's digest (it does, because the tracee is forked from the
  supervisor and inherits its credentials); if it ever does not, the record is refused.
- Root receives no bypass. Its `CapEff` is part of the digest, the same creation, prestate and
  postcondition rules apply, and root's DAC bypass does not change the recorded mode/umask
  arithmetic. An ACL-bearing state is refused for root as well.
**`chmod` and `chown` are separate authorities.** Revision 2 grouped them under "owner or
`CAP_FOWNER`", which is correct only for `chmod`:

| Operation | Kernel authority | First patch |
| --- | --- | --- |
| `chmod`/`fchmod` | owner or `CAP_FOWNER`; setting set-group-ID also needs membership in the file's group or `CAP_FSETID`, otherwise the bit is cleared | supported; the resulting mode comes from the artifact |
| `chown`/`fchown` uid change | `CAP_CHOWN`; an unprivileged caller may only pass its own current uid, which is a no-op | **refused**: an owner change is outside the supported contract |
| `chown`/`fchown` gid change | owner **and** member of the target group, or `CAP_CHOWN` | supported only for owner + member; a `CAP_CHOWN`-dependent change is refused |
| `chown` without `CAP_FSETID` | clears set-user-ID and set-group-ID | expected final mode from fresh native execution; artifact is authoritative |

Descriptor forms are attached to the descriptor's lifetime (§5.1) and carry the same authority
obligation as the pathname form.

**An enforceable supported credential domain.** Revision 2 listed securebits and LSM labels as
uncaptured and then assumed they were irrelevant, which is exactly the kind of silence this design
forbids. The replacement is a predicate over state that can actually be read, evaluated at record
construction and again at admission:

| State | Source | Rule |
| --- | --- | --- |
| `Uid:`, `Gid:` (4 fields each) | `/proc/<pid>/status` | in the digest; exact equality at reuse |
| `Groups:` | same | in the digest; exact set equality |
| `CapInh/Prm/Eff/Amb`, `CapBnd:` | same | in the digest; exact equality |
| `NoNewPrivs:` | the inherited value | part of the domain, exact equality. Both capture and validation read the value the command inherited: capture reads it from the supervisor, not from the tracee, because the supervisor sets the bit in the tracee before `execve` when it installs the enforcement policy. Reading the tracee compared the policy tier (`1`) with the supervisor (`0`) and refused every `PROVEN` record. A supervisor that starts with the bit set records `1`, and only an equally restricted replay matches |
| user namespace | `/proc/<pid>/ns/user` inode, plus `uid_map`/`gid_map` | must equal the supervisor's; a nested or remapped namespace is refused |
| LSM label | `/proc/<pid>/attr/current` | must be readable; must be equal at record and reuse; unreadable is a refusal |
| securebits | not exposed by procfs | no credential transition is admitted (no credential syscall, no digest change at exec), and securebits only change capability behaviour **across** uid/exec transitions, so they cannot alter a DAC decision for a fixed credential tuple. That is the argument for the boundary; it is not an assumption that the value is irrelevant in general |

A record failing any row is `Unknown` with a typed reason. This predicate *is* the supported
configuration: a single inherited filesystem identity in the supervisor's user namespace and LSM
label, no credential-changing syscall, no credential-changing exec, no ACL, and capability sets
captured and compared exactly. Everything else is refused before reuse.

### 5.4 operation-specific authorization (closes B4, C4)

`ParentContext` is expanded and used per operation:

```rust
pub struct ParentContext {
    pub dev: u64,
    pub ino: u64,
    pub uid: u32,
    pub gid: u32,
    pub mode: u32,            // 0o7777
    pub setgid: bool,
    pub sticky: bool,
    pub default_acl: bool,    // system.posix_acl_default present
    pub access_acl: bool,     // system.posix_acl_access present
    pub immutable: bool,      // FS_IMMUTABLE_FL
    pub append_only: bool,    // FS_APPEND_FL
}

pub enum AccessMode { Read, Write, ReadWrite, PathOnly }

pub struct DestinationClass {
    pub kind: DestKind,       // Absent | Regular { ino, uid, nlink } | Directory | Other
    pub replaced_uid: Option<u32>, // needed for the sticky rule
}
```

| Operation | Obligations |
| --- | --- |
| creation | destination class (absent, or existing + `O_EXCL` failure); exact parent context including both ACL flags and both inode flags; creation umask and requested mode; credential digest; open flags |
| existing write / truncate | resolved regular file, one link, exact `07777` mode/uid/gid; no access ACL; no immutable/append-only flag; credential digest; the recorded `AccessMode` evaluated as `R_OK`/`W_OK`/both |
| append | existing-write obligations plus the already-recorded content guard |
| deletion | parent context (including access ACL and both inode flags), target inode/type/one link, sticky rule (target uid == EUID, parent uid == EUID, or `CAP_FOWNER`), credential digest |
| rename | source lifetime metadata and one link; source and destination parent contexts; both sticky rules; destination class with the replaced entry's uid; type compatibility; credential digest; flags must be zero (nonzero `renameat2` flags are already `Unknown`) |
| chmod | target lifetime identity; target exists and is the recorded inode; owner/EUID or `CAP_FOWNER`; for setgid, group membership or `CAP_FSETID`; requested mode; credential digest |
| chown (gid) | target lifetime identity; owner and membership in the target group (or refusal, §5.3); requested gid; credential digest |

Pathname resolution for every operation:

1. Resolve each ancestor and require it to be a real directory (no symlink), matching the cache's
   existing invariant (`cache:2224`–`:2250`) and the record-time rejection of symlink ancestors
   (`core:1219`–`:1225`).
2. `fstatat(parent_fd, final_name, AT_SYMLINK_NOFOLLOW)`. `ENOENT` under a fully resolved parent is
   **absence**. `EACCES`, `ENOTDIR`, `ELOOP`, `ENAMETOOLONG`, `EIO`, or an unresolvable ancestor is
   **unresolved** and fails the guard; it is never treated as absent.
3. A final component that is a symlink is not a regular-file destination and fails closed.
4. `faccessat2(AT_EACCESS, R_OK|W_OK|X_OK)` matching the recorded access mode on the resolved
   parent is a cross-check, not the proof: the proof is exact parent metadata equality plus exact
   credential-digest equality. Probe errors fail closed.
5. Existing pathname/descriptor invariants (no lexical `..` collapse, replay the pathname the
   process passed, uncertainty fails closed) are unchanged.

#### 5.4.1 access mode is part of the obligation

Read and write access are separate questions. `O_WRONLY` needs `W_OK`, `O_RDONLY` needs `R_OK`, and
`O_RDWR` needs both; a destination that is writable but not readable (`0222`) makes an `O_RDWR` open
fail, so a guard that checks only write access admits a reuse whose fresh execution would fail.

- **E**: the access mode of every write-capable open is recorded with the operation (`AccessMode`).
- **G**: validation derives the required `R_OK`/`W_OK` set from that mode and evaluates it from the
guarded mode/uid/gid/group set/capabilities, modelling the bypasses exactly: `CAP_DAC_OVERRIDE`
  satisfies read and write (and directory search/write), `CAP_DAC_READ_SEARCH` satisfies read and
  search only, and ownership with the matching class bit is the ordinary path. Root has no separate
  rule — its `CapEff` supplies the bypass and is in the digest.
- `faccessat2(AT_EACCESS, …)` is a cross-check. Its failure refuses; its success never substitutes
  for the mode arithmetic.

#### 5.4.2 parent inode restrictions

`FS_IMMUTABLE_FL` on a directory forbids creating, deleting and renaming entries in it;
`FS_APPEND_FL` forbids deleting and renaming entries while still permitting creation. Both are
probed on an `O_RDONLY|O_DIRECTORY` descriptor with `FS_IOC_GETFLAGS` at record time (captured into
`ParentContext`) and again at validation:

- `ENOTTY` or `EOPNOTSUPP` means the filesystem has no inode flags: confirmed absence.
- Any other error is unresolved and refuses.
- A set flag refuses any operation it obstructs, per the table above, and is a refusal at record
  time as well, so the record is never written for such a parent.

#### 5.4.3 rename destination authorization

Replacing an entry in a sticky directory is authorized by owning the replaced entry, owning the
directory, or holding `CAP_FOWNER`; the destination's type decides success independently
(`EISDIR`/`ENOTDIR`). The destination is therefore an obligation in its own right:
`DestinationClass { kind, replaced_uid }` plus the destination parent context. The rule is the same
as deletion's sticky rule, applied to two parents, and it is checked before the source is moved.
Directory destinations and nonzero `renameat2` flags remain refused.

#### 5.4.4 filesystem and mount context

The permission questions above are only the questions the kernel asks on a filesystem with POSIX DAC
semantics and stable inode identity. The supported set is:

| Supported | Refused |
| --- | --- |
| local block- or memory-backed filesystems in an allowlist by `statfs(2)` `f_type` (ext4, xfs, btrfs, tmpfs), with equal `f_fsid` and `st_dev` at record and reuse | overlayfs (copy-up changes inode identity mid-run), FUSE, NFS/CIFS/9p and other network filesystems, any type outside the allowlist |
| a mount that is read-write at reuse, with no `st_dev` change | a read-only mount at reuse, a `st_dev` change, or a new bind mount over a recorded ancestor |

`MS_NOSUID` and `MS_NOEXEC` need no special handling: privilege gain through exec is refused and
`exec` of the traced program is the supervisor's own, so neither changes a permission obligation.
The allowlist is a first-patch decision recorded in the design so that widening it requires
evidence rather than an assumption.

#### 5.4.5 probe failure taxonomy

Every probe returns one of three answers: positive, confirmed absent, or unresolved. Only the first
two are usable, and conflating the last with absence is a soundness bug.

| Probe | Confirmed absent | Unresolved (refuse) |
| --- | --- | --- |
| `getxattr` for `system.posix_acl_default` / `_access` | `ENODATA`; `ENOTSUP`/`EOPNOTSUPP` (filesystem has no ACL support) | `EACCES`, `EPERM`, `EIO`, `ERANGE`, any other error |
| `FS_IOC_GETFLAGS` on the parent or destination | `ENOTTY`, `EOPNOTSUPP` | any other error |
| `getxattr` for `security.capability` | `ENODATA`, `ENOTSUP`/`EOPNOTSUPP` | any other error |
| `fstatat` on a final component | `ENOENT` under a fully resolved parent | `EACCES`, `ELOOP`, `ENOTDIR`, `ENAMETOOLONG`, `EIO` |
| `fstatat` on a parent | — | any error |
| `/proc/<pid>/status` `Umask:` | — | missing field or unreadable file |
| `/proc/<pid>/attr/current` | — | unreadable |
| `statfs` | — | any error |

### 5.5 metadata restoration postconditions (closes B5, C5)

**The recorded representation changes in v3.** `output_from_path` stores
`metadata.permissions().mode()` (`cache:1258`–`:1266`), which is the full `st_mode` including the
file-type bits, so a regular `0644` file is recorded as `0o100644`. Revision 2 compared
`st_mode & 0o7777` against that value, which can never hold and would reject every correct artifact.
The v3 artifact therefore stores:

```rust
pub struct OutputArtifact {
    // existing fields ...
    pub unix_mode: Option<u32>,      // st_mode & 0o7777
    pub unix_file_type: Option<u32>, // st_mode & S_IFMT (S_IFREG required for File)
}
```

Decoding rejects a v3 file artifact whose `unix_mode` has any bit outside `0o7777`, or whose
`unix_file_type` is not `S_IFREG`. Writing an artifact normalizes; there is no second representation
to guess at. `chmod` ignoring the type bits is why the old code survived at restore time: it was the
comparison that was wrong, not the syscall.

`stage_output` keeps its order — chown, then chmod, then timestamps (`cache:923`–`:947`) — and gains
a verification step before the staging file can be published:

1. `fstat` the staging file after metadata application.
2. Require `(st_mode & 0o7777) == artifact.unix_mode` with both sides normalized explicitly,
   `(st_mode & S_IFMT) == artifact.unix_file_type == S_IFREG` as a separate check, `nlink == 1`,
   `st_uid == artifact.unix_uid`, `st_gid == artifact.unix_gid`.
3. For a deletion artifact, there is nothing to stage; the existing destination preconditions
   (`cache:1362`–`:1370`) remain.
4. If any value differs, return `CacheError::OutputPrecondition` and never rename the staging file
   over the destination. Every output in a multi-output restore is staged and verified this way
   before the first destination is replaced. The candidate deoptimises and the command is
   re-executed.
5. Re-check the destination immediately before publication (type, ACLs, capability xattr, inode
   flags) so a state that changed while other outputs were staged cannot be overwritten.

**Where permission-affecting metadata is inspected.** Inspecting only the destination is
insufficient, because a mode is not the only way to change who may write a file:

| Point | ACLs | capability xattr | inode flags | mode/owner |
| --- | --- | --- | --- | --- |
| record time, final artifact inode | access ACL refused; default ACL not applicable to a file | refused | `FS_IMMUTABLE_FL`/`FS_APPEND_FL` refused | normalized `07777` + type captured |
| record time, each parent used by an obligation | default **and** access ACL refused | not applicable | both flags captured and refused if set for the operation | full `ParentContext` captured |
| admission, artifact | v3 normalization checked (`unix_mode` within `07777`, type `S_IFREG`) | recorded absence asserted | recorded absence asserted | decoded |
| admission, destination and parents | re-probed; present refuses, unresolved refuses | re-probed | re-probed | compared by the guard |
| staging inode | must be absent (a fresh temporary file) | must be absent | n/a | after chown/chmod/timestamps, `07777` mode, type, uid, gid, one link |
| immediately before publication | destination re-checked | destination re-checked | destination re-checked | destination identity re-checked |

This is a verification, not a recomputation: the artifact remains the authority, and a failed
postcondition means the record cannot be replayed under the current state, not that the mode should
be recalculated. Special-bit expectations in tests are taken from fresh native execution under the
same credentials, and every mode comparison includes `07777`.

### 5.6 structural completeness (closes B6, C6)

An obligation is an **occurrence**, not a path. The identifier therefore carries the effect sequence,
the performing process and the lifetime, so repeated operations of one kind on one path remain
distinct:

```rust
pub struct ProcessIdentity { pub pid: u32, pub start_time: u64 }

pub enum ObligationKind {
    InitialUmask, UmaskChange, CredentialDomain, FilesystemContext,
    Create, ExistingWrite, Append, Truncate, Delete,
    RenameSource, RenameDestination, Chmod, ChownGid, AccessMode, ParentFlags,
}

pub struct ObligationId {
    pub effect_sequence: u64,          // the occurrence
    pub process: ProcessIdentity,
    pub lifetime: Option<LifetimeId>,  // None only for process-level obligations
    pub operation: ObligationKind,
    pub path: PathBuf,                 // diagnostic only; never part of the key
}

pub struct ObligationManifest {
    pub schema: u16,                        // 2 for this design; 1 and 0 are rejected
    pub ids: Vec<ObligationId>,             // sorted by identity key, unique
    pub effect_anchors: Vec<(ObligationId, u64 /* ordinary effect slot */)>,
}
```

The identity key is `(effect_sequence, process, lifetime, operation)`; `path` participates in nothing,
because a pathname can be reused while an occurrence cannot.

**Three independent derivations.** The invariant is not a bijection between two lists built from the
same source; it is the equality of three sets computed independently:

| Set | Derived from | Why it is independent |
| --- | --- | --- |
| **A** required occurrences | the ordinary effect stream: `FileWrite`, `MetadataWrite`, rename/delete effects, and every open carrying `O_CREAT`/`O_TRUNC`/`O_APPEND`, each with its process and sequence | these effects are recorded for content, dependency and output reasons, and the existing pipeline already consumes them; they do not disappear because a permission observation is missing |
| **B** observed occurrences | the permission timelines and process contexts | a permission observation exists only where capture produced one |
| **C** enforced occurrences | the compiled guards and process-level guards | a guard exists only where compilation produced one |

Construction and admission both require `A == B == C` as multisets of identity keys. A missing
observation leaves `B` short; a missing guard leaves `C` short; **dropping both leaves `A` longer than
`B` and `C`**, so the joint omission that revision 2 could not detect is exactly the case this
comparison catches.

**Artifacts are anchored to occurrences.** Each v3 artifact carries
`final_lifetime: LifetimeId` and `origin: ObligationId` — the creation occurrence for a created
inode, the first external observation for an existing one. Admission requires that occurrence to be
present in A, B and C. An artifact therefore cannot be satisfied by "some" creation of the same
path, and a record whose manifest was reduced to match a dropped pair still fails because the
artifact names an occurrence that no longer exists.

**Process-level obligations** are derived from the syscall journal, not from the timeline: one
`InitialUmask` per process that has a timeline or a creation, one `UmaskChange` per recorded
`SYS_umask`, exactly one `CredentialDomain`, and one `FilesystemContext` per distinct output
filesystem. A record that calls `umask()` and creates nothing still requires the umask obligations;
a record with a creation and no `ProcessUmask` obligation is refused.

**Record construction** (before `put_execution`, `core:1216`–`:1232`):

1. Build A, B and C; require equality, no duplicates, no extras, and every artifact anchor present.
2. Compile guards so that every occurrence in C carries its `ObligationId`.
3. A mismatch is `DeterminismClass::Unknown` with a typed reason naming the side that differs; the
   record may be stored for diagnosis but its marker says "not admissible".
4. A record is only written with an admissible marker if steps 1–3 succeeded and every artifact is
   v3 with a normalized mode, a file type, a lifetime and an origin.

**Candidate admission** (`core:596`–`:620`, before any stream load or destination mutation):

1. Reject `schema` values other than `2` (including `1`, `0` and absent).
2. Reject a record with no `ObligationManifest` (legacy) with a typed reason and retrace.
3. Rebuild A, B and C from the candidate's own `effects`, timelines, guards and `outputs`; the
   stored `ids` are compared, never trusted.
4. Require `A == B == C`, unique keys, and every artifact anchor present and v3-normalized.
5. Only then proceed to the existing guard validation and restore. Any failure skips the candidate
   before stdout/stderr are exposed and before any destination is touched.

This is what makes the version gate meaningful: a v3 record with one omitted creation guard, or with
an observation and its guard omitted together, is refused even though its version number looks
current.

### 5.7 guard variant and validation order

The new guard remains a separate variant so old binaries fail closed on decode:

```rust
Guard::Permission {
    id: ObligationId,
    expected: PermissionExpectation, // prestate, creation context, parent, access mode, credential
}
Guard::ProcessUmask { expectations: Vec<UmaskExpectation> }
Guard::CredentialDomain { expected: DomainDigest }
Guard::FilesystemContext { expected: Vec<FilesystemIdentity> }
```

Validation runs in this order, all read-only, before the restore:

1. Obstruction checks: obligation schema `2`, marker, artifact v3 normalization (mode within
   `07777`, explicit file type), and the A == B == C reconciliation of §5.6 with artifact anchors.
2. User-namespace and LSM-label equality, then the credential digest equality for every permission
   obligation (a record with two digests cannot reach a single-supervisor pass).
3. Umask equality, per-pid timeline replay and fork-consistency.
4. Filesystem and mount identity for every affected output filesystem.
5. Per operation, the obligations of §5.4: access mode, parent context including both ACL flags and
   both inode flags, sticky and rename-destination rules, lifetime identity, immutable/append-only
   refusal, and the probe taxonomy (unresolved refuses).
6. Only after all guards pass: stage outputs, apply metadata, verify the §5.5 postcondition, re-check
   the destination, then publish. A failure at any step deoptimises the candidate and retraces; it
   is never a fatal error and never a partial publish.

The guard does not recompute a mode. Restoration still writes the recorded mode, and the guard
establishes that a fresh execution would produce it.

### 5.8 identity, eligibility and refusal policy

- `RuntimeIdentity` is unchanged; no lookup-key change, so existing records stay addressable and
  commands that never touch permissions keep their hit rate. umask and permission credentials are
  guard obligations, not identity fields.
- Unsupported states at record time become `DeterminismClass::Unknown` with a typed reason: any ACL
  present (parent default, parent access or destination access), parent or destination immutable /
  append-only flag, umask unreadable, entry/exit mask disagreement, child mask not equal to the
  parent's at fork, parsed `CLONE_FS`, a task-creating syscall with unparsed flags, credential change
  at exec, multiple permission digests, user-namespace or LSM-label mismatch or unreadable label,
  unsupported or changed filesystem, ambiguous inode lifetime, non-regular or multi-link output,
  directory destination, `O_TMPFILE`, capability xattr, and a `chown` that changes the owner or
  needs `CAP_CHOWN`.
- At reuse, a failed permission guard deoptimises that candidate only and retraces (`core:700`–
  `:760`); no fatal error, because re-execution can rewrite the output.

### 5.9 serialization and compatibility

| Item | Change |
| --- | --- |
| `OutputArtifact` | `OUTPUT_ARTIFACT_VERSION` 2 → **3** (`cache:48`); `unix_mode` becomes `st_mode & 0o7777` and a new `unix_file_type` holds `st_mode & S_IFMT`; add `permission: Option<PermissionArtifact>` carrying prestate, creation context, parent context, `final_lifetime`, `origin: ObligationId`. `validate_artifact_shape` (`cache:1295`) requires all of them for `OutputKind::File` in v3 and rejects a `unix_mode` with bits outside `07777`. |
| `StoredExecution` | add `permission_obligations: ObligationManifest` (`schema = 2`) with `#[serde(default)]` = absent/0. A default-constructed or schema-`1` value is never admitted. |
| Guards | new `Guard::Permission`, `Guard::ProcessUmask`, `Guard::CredentialDomain` and `Guard::FilesystemContext` variants. Older binaries fail to decode (safe skip); newer binaries decode v2 records but the marker gate refuses them. |
| SQLite | no schema change; JSON payload only. `CACHE_SCHEMA_VERSION` unchanged. |
| Migration | none. First run after upgrade retraces once and writes v3; later runs hit normally. Cost measured in the implementation phase. |
| Downgrade | old binary + new record: artifact version check at `cache:854` refuses, and the record marker is unknown; it retraces rather than replaying without the obligation. |

## 6. Competing designs

| Design | Why not selected |
| --- | --- |
| **D1** umask in `ExecutionIdentity` / lookup key | Changes the lookup key for every command, makes every existing record unreachable, and still misses `FD-06`/`RESTORE-03`; a guard is required anyway. It also does not by itself model the observable `umask()` return. |
| **D2** recompute the mode at restore under the current umask | Requires calling `umask(2)` (process-global mutation and race), ignores ACL masking, setgid inheritance and existing-inode preservation, and violates the recorded-metadata contract. |
| **D3** drop `unix_mode` and let the OS pick | Loses explicit `chmod`/`fchmod` results and breaks documented metadata replay. |
| **D4** mode-only destination guard | Fixes `FD-06`/`RESTORE-03`, misses the umask cases, the observable `umask()` return, parent/ACL/ownership inheritance and ordered transitions. |
| **D5** filesystem interception (FUSE/seccomp user notification) | Broad architectural change, new privilege requirements and latency; outside a focused correction. |
| **D6** first-write-per-path permission guard (review 01 proposal) | Review finding B3: discards truncate → unlink → recreate and rename/descriptor transitions. Replaced by the ordered timeline. |
| **D7** refuse every record that calls `umask()` | Removes a class of reusable commands and still leaves creations under a dynamically changed mask unmodelled; modelling the calls is strictly more precise and preserves the observable return value. |
| **D8** capture ACL digests and replay them | Deferred: more state, more failure modes, no counterexample requires it. ACL-bearing states are refused for this patch. |
| **D9** full symbolic permission interpreter for every sequence | Rejected for the first patch. It is the eventual generalization, but it widens the patch far beyond the seven counterexamples and would itself need the occurrence and lifetime model to be sound. Unsupported multi-transition sequences are refused instead, and the refusal is a named, tested outcome rather than a limitation (§5.1). |
| **Selected** | Ordered permission timeline + per-obligation permission guards (prestate, creation context, parent, credential, umask) + staged-metadata postcondition + explicit obligation manifest; identity unchanged; ACLs and unmodelled sequences refused; artifact v3 and record marker. |

## 7. Preregistered regression and evaluation matrix

All corrected runs use the audit's `minimal_repro.py --expect sound` acceptance semantics: a
matching hit or a correct conservative execution is a pass; any permission or observation mismatch
is a failure. The original base must reproduce the tabulated divergences on a freshly built binary.
Two independent trials per case per implementation. Every mode comparison uses `0o7777`.

### 7.1 Mandatory cases from the accepted audit

| Case | Record-time pre-state | Reuse-time change | Original base (must reproduce) | Corrected expectation |
| --- | --- | --- | --- | --- |
| `PROC-01` | absent, umask `022` | absent, umask `077` | hit, `0644` vs fresh `0600` | umask guard fails → execute, `0600` (or a hit with `0600`) |
| `PROC-03` | absent, umask `022` | absent, umask `002` | hit, `0644` vs `0664` | execute, `0664` |
| `PROC-04` | absent, umask `077` | absent, umask `022` | hit, `0600` vs `0644` | execute, `0644` |
| `PROC-08` | append creates absent under `022`; warm deopts | deleted, umask `077`; cold candidate selected | hit, `0644` vs `0600`, 20/20 guards | cold candidate's umask guard fails → execute, `0600`; the warm record is never reused under the wrong mask |
| `FD-06` | existing `0644`, truncating open | mode `0600` | hit, `0644` vs `0600` | pre-mode guard fails → execute, `0600` |
| `RESTORE-02` | existing `0600`, truncating open | deleted, umask `022` | hit, `0600` vs `0644` | prestate class mismatch → execute, `0644` |
| `RESTORE-03` | existing `0644` | mode `0755` | hit, `0644` vs `0755` | pre-mode guard fails → execute, `0755` |

### 7.2 B1 — umask semantics

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-UMASK-RETURN` | command creates no file; `old = umask(0022); print(old)`; record under inherited `022`, replay under `077` | no hit (initial mask differs); fresh execution prints `077`. Base replays `022` and diverges. Mandatory observable-return regression |
| `R-UMASK-RETURN-SAME` | same command, inherited mask unchanged | hit, identical stdout |
| `R-UMASK-CHANGE-NOOUTPUT` | `umask(077);` then unrelated stdout, no creation | hit is allowed (the change is deterministic); stdout identical; no permission obligation beyond the initial mask |
| `R-UMASK-SEQUENCE` | `umask(022); umask(077); print(returned values)` | hit with correct returned values when the initial mask matches; otherwise deopt |
| `R-UMASK-CHILD` | parent forks, child inherits `022` and creates a file; replay under `077` | no hit from the child's creation guard; fresh mode `0600` |
| `R-UMASK-CHILD-DIVERGE` | parent `022`, child calls `umask(077)` before creating, parent creates under `022` | both creations are modelled per pid; replay reproduces both; a changed inherited mask deopts both |
| `R-UMASK-EXEC` | `exec` preserves the mask; command creates after exec | hit when the inherited mask matches |
| `R-UMASK-SHARED` | command creates a thread (`pthread_create`/`clone`) and then a file | ineligible today because every `PTRACE_EVENT_CLONE` is `Unknown`; assert no hit in both base and corrected |
| `R-UMASK-ENTRY-EXIT` | test injection makes the entry-read mask differ from the exit return | record is `Unknown`; no hit; reason names the disagreement |
| `R-UMASK-UNREADABLE` | test injection removes/omits the `Umask:` field | record is `Unknown`; no hit |
| `R-CLONE-FS-SIGCHLD` | `clone(CLONE_FS\|SIGCHLD, …)` then a creation; separately `clone3` with `CLONE_FS`; control `clone(SIGCHLD)` without `CLONE_FS` | the first two are `Unknown` with reason "shared filesystem context" from the parsed flags, even though the kernel reports `PTRACE_EVENT_FORK`; the control is admitted and may hit. No hit for the refused cases in base or corrected |
| `R-CLONE-FLAGS-UNPARSED` | test injection makes the `clone3` `clone_args` read fail (short size or unmapped pointer) | `Unknown`; no hit. An unparsed task-creating syscall is never treated as sharing-free |
| `R-UMASK-MASK-BITS` | `umask(07777)` then create `0666`; `umask(07111)` then create `0666`; `umask(0644); umask(0)` printing the return | recorded `set` is `0777`, `0111`, `0000`; created modes `0000`, `0666`; the returned previous value is `0644`. Bits above `0777` do not refuse the record |
| `R-UMASK-CHILD-INHERIT` | parent `022`; `umask(077)`; `fork()`; child creates | child's `inherited` is `077`; replay under an initial mask of `002` deopts; an injected child value of `022` is `Unknown` with the fork-inheritance reason |

### 7.3 B2 — credentials

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-CRED-EXEC` | command execs a set-user-ID binary, then prints `geteuid()` and creates an output | record is `Unknown` because the exec changes the credential digest; no hit. Base may replay the pre-exec identity's stdout |
| `R-CRED-EXEC-SAME` | normal exec with no credential change | hit allowed; digest unchanged |
| `R-CRED-GROUPS` | supplementary group set changed between recording and reuse (creation/access obligation) | no hit; guard reports the digest mismatch |
| `R-CRED-CAPS` | `CapEff`/`CapPrm` changed (for example via a file capability or an ambient-capability launcher) | no hit; digest mismatch. Root is not exempt |
| `R-CRED-FSUID` | helper calls `setfsuid`/`setfsgid` before creating an output | unmodeled credential syscall → record `Unknown`; no hit in base or corrected |
| `R-CRED-SUPERVISOR` | test injection makes the tracee's initial digest differ from the supervisor's | record is `Unknown`; no hit; reason names the supervisor-representation invariant |
| `R-CRED-MULTI` | permission obligations in one record carry two different digests | refused at record construction; never admitted |
| `R-CHOWN-AUTHORITY` | create a file; `chown` to the same uid/gid (no-op), to a group the caller belongs to, to a group it does not belong to, and to another uid; capability-gated variants of each | no-op and owner+member gid change are supported, with final metadata from native execution; foreign-group and uid changes are refused at record construction; `CAP_CHOWN`-dependent cases are skipped with the capability named, never counted as a pass |
| `R-CRED-DOMAIN` | tracee in a nested user namespace; LSM label different from the supervisor; `/proc/<pid>/attr/current` unreadable (injection) | `Unknown` in all three with distinct reasons; no hit |
| `R-CRED-EXEC-EVIDENCE` | setuid/setgid executable fixture, capability-gated | the fixture asserts the recorded pre/post digests differ and the expected `Uid:`/`CapEff:` fields changed; if ptrace suppressed the transition the fixture fails as a fixture error rather than passing |

### 7.4 B3 — ordered permission effects

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-TRUNC-UNLINK-RECREATE` | existing `0600` file: truncate, unlink, recreate under umask `022`; replay under `077` | creation-context guard fails → execute, `0600`; the first pre-state alone must not admit the hit |
| `R-TRUNC-UNLINK-RECREATE-SAME` | same sequence, mask unchanged | hit with the recreated final mode |
| `R-CREATE-RENAME-CHMOD` | create, rename, `chmod 0640`; replay with the create umask unchanged / changed | hit with `0640` / deopt if the creation context changed; chmod target is the internal inode |
| `R-MULTI-WRITE` | create, write, truncate, write, chmod | one artifact, ordered timeline; hit only when every context matches |
| `R-FD-META-AFTER-RENAME` | open `a`, rename `a`→`b`, `fchmod(fd, 0600)` | supported when the fd's `(dev, ino)` is captured and tracked; hit with `b` at `0600` |
| `R-FD-META-AFTER-UNLINK` | open `a`, unlink `a`, `fchmod(fd, 0600)` | refused unless inode identity is tracked; never attribute the chmod to a recreated `a` |
| `R-RENAME-DEST-EXISTING` | rename over an existing file; destination type unchanged / changed to directory | hit / deopt; directory destination is refused |
| `R-RENAME-SWAP` | `renameat2(RENAME_EXCHANGE)` | already `Unknown`; assert ineligible |
| `R-INODE-LIFETIME` | first-write-only folding would pick a pre-state that the run itself replaced | assert the reconstruction keeps both the external prestate and the later creation context |
| `R-REPEATED-CREATION` | one path created, unlinked and recreated three times with different umasks in one run | three `Created` lifetimes, three creation obligations; the artifact is anchored to the third; a manifest carrying one creation obligation for that path is refused |
| `R-INODE-RECYCLE` | test injection makes a later creation report a `(dev, ino)` equal to a closed lifetime | refused as ambiguous; the lifetimes are never merged |

### 7.5 B4 — operation-specific authorization

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-DELETE-STICKY-OWNER` | sticky parent, target owned by EUID | hit allowed; fresh unlink succeeds |
| `R-DELETE-STICKY-FOREIGN` | sticky parent, target owned by another uid | refused; a fresh unlink would fail without `CAP_FOWNER` |
| `R-DELETE-PARENT-MODE` | parent loses write/search permission | no hit; fresh unlink fails |
| `R-RENAME-STICKY` | sticky source/destination parents, source owned by EUID / foreign | hit / refused |
| `R-PARENT-OWNER-GID` | parent uid/gid/setgid changed | no hit; fresh GID/mode differ |
| `R-PARENT-ENOTDIR` | an ancestor is replaced by a regular file | unresolved, not absent; no hit; no destination mutation |
| `R-PARENT-EACCES` | an ancestor becomes inaccessible | unresolved; no hit |
| `R-CHMOD-AUTHORITY` | chmod target becomes foreign-owned, or setgid requested by a non-member | no hit; fresh chmod fails or clears the bit |
| `R-RENAME-DIR-DEST` | destination is a directory | refused at record or guard; no hit |
| `R-CREATE-EXCL` | `O_EXCL` creation, destination absent / present | hit / deopt with `EEXIST` semantics |
| `R-PARENT-ACCESS-ACL` | parent carries `system.posix_acl_access` (capability-gated) | refused at record construction; if injected at reuse the guard refuses; never a hit |
| `R-PARENT-INODE-FLAGS` | parent `FS_IMMUTABLE_FL` before creation, deletion and rename; parent `FS_APPEND_FL` before deletion and rename, with a creation control | refused for the obstructed operations; the append-only creation control is supported; capability-gated rows report skip with the missing capability |
| `R-RENAME-DEST-OWNER` | sticky destination parent; destination owned by EUID, then by another uid; source renamed over each | hit / refused; the destination uid is part of the obligation, so a change between record and reuse deopts |
| `R-ACCESS-MODE` | record an `O_RDWR` open on a `0666` file; replay with the destination at `0222`; control `O_WRONLY` on the same file | no hit for `O_RDWR` because a fresh open fails the read half; the `O_WRONLY` control hits |
| `R-PROBE-UNRESOLVED` | ACL probe or `FS_IOC_GETFLAGS` returns `EACCES`/`EIO` (injection) | unresolved, not absent; no hit |
| `R-FS-CONTEXT` | output path on overlayfs; `st_dev` changed since record; read-only mount at reuse | refused; no hit; capability-gated mounts report skip |

### 7.6 B5 — special bits and restoration postconditions

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-SPECIAL-WRITE` | existing `04755`, truncating write, unchanged pre-state | hit; expected final mode is the one fresh native execution produces under the same credentials (the kernel may clear the bit); comparator uses `07777` |
| `R-SPECIAL-CHMOD` | explicit `chmod 04755` after creation | hit with `04755` if native produced it; if the chmod silently clears setgid, the artifact and fresh run agree and the test expects the cleared value |
| `R-SPECIAL-PRESTATE` | existing `04755` changed to `0755` | no hit; fresh preserves `0755` |
| `R-SPECIAL-GID` | setgid file, caller not in the file's group | expectation from native execution, not from assuming the bit survives |
| `R-STAGE-METADATA` | test injection makes chown/chmod on the staged file produce a different mode/uid/gid | candidate refused before publication; destination unchanged; command retraces |
| `R-IMMUTABLE` | destination has `FS_IMMUTABLE_FL` (capability-gated) | refused; fresh write would fail; skip reported as skip if the capability is unavailable |
| `R-APPEND-ONLY` | destination has `FS_APPEND_FL` (capability-gated) | refused; fresh write would fail |
| `R-MODE-COMPARATOR` | test asserts `04755` with a `0777` mask | must fail the fixture check; the implementation's comparator uses `07777` |
| `R-STAGE-FULL-MODE` | regular file whose real mode is `0644`, so `st_mode == 0o100644`; restore stages a correct `0644` | v3 stores `unix_mode = 0o644` and `unix_file_type = S_IFREG`; the normalized comparison passes and the hit restores `0644`. A literal comparison against `0o100644` fails the fixture |
| `R-STAGE-TYPE` | artifact `unix_file_type` is not `S_IFREG`, or the staged inode is not regular (injection) | refused before publication; destination unchanged |
| `R-STAGE-INSPECTION-SITES` | `security.capability` on the destination; access ACL on the destination; access ACL on a parent; capability xattr on the staging inode (injection) | each refused at the inspection point named in §5.5 with a distinct reason; no partial publication |

### 7.7 B6 — structural completeness

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-COMPLETE-MISSING-GUARD` | hand-built v3 record with the marker present but one creation guard removed | refused at admission before stream load or destination mutation |
| `R-COMPLETE-INCONSISTENT` | artifact creation record and guard expect different prestate/umask | refused; reason names the inconsistent obligation |
| `R-COMPLETE-MULTI-OUTPUT` | two outputs, only one has a permission obligation | refused; the unguarded output is never restored |
| `R-COMPLETE-LEGACY-GUARDS` | legacy record whose existing guards all pass | still refused by the marker gate; retrace |
| `R-COMPLETE-DELETE-ONLY` | deletion-only record | one deletion obligation, exact manifest; hit allowed when the destination is still the recorded one-link file |
| `R-COMPLETE-METADATA-ONLY` | chmod-only record | metadata obligation present; hit allowed only with the target identity/authority guards |
| `R-COMPLETE-UNKNOWN-VERSION` | obligation schema `0`, `1`, `3` or any unsupported value (schema `2` is current) | refused with a typed reason; never treated as current |
| `R-COMPLETE-DUPLICATE` | duplicate obligation ids | refused; the reconciliation requires uniqueness |
| `R-COMPLETE-MISSING-EFFECT` | v3 record with both the permission observation and its guard removed, manifest reduced to match | refused: set A, derived from the ordinary effects, still contains the occurrence, and the artifact's `origin` names an absent obligation |
| `R-COMPLETE-REPEATED` | manifest with one creation obligation for a path created twice, with one guard | refused; occurrence identity requires two |
| `R-COMPLETE-UMASK-ONLY` | command calls `umask()` and creates nothing; record without `ProcessUmask` | refused, because the syscall journal requires it; with the obligation present, hit allowed |
| `R-COMPLETE-DOMAIN` | record missing `CredentialDomain` or `FilesystemContext` | refused; both are derived independently of the timelines |

### 7.8 Expanded coverage retained from review 01

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-UMASK-SAME` | absent destination, same umask and parent at reuse | hit, mode identical to fresh |
| `R-TRUNC-SAME` | existing `0644`, unchanged | hit, mode `0644` |
| `R-UMASK-RESTRICT` / `R-UMASK-PERMIT` | umask `022→077` / `077→022` on an absent destination | no hit; fresh mode `0600` / `0644` |
| `R-TRUNC-MODE` | existing mode changed (`0644→0600`, `0644→0755`) | no hit; fresh preserves the changed mode |
| `R-DELETE-RECREATE` | destination deleted between runs | no hit unless the record's pre-state was absent and the creation context matches |
| `R-EXEC-BIT` | created executable `0755`; umask change to `077` | hit with `0755` unchanged; `0700` after the umask change |
| `R-SETGID-PARENT` | absent creation in a setgid parent; setgid unchanged / cleared | hit with inherited GID / no hit, fresh GID |
| `R-DEFAULT-ACL` | parent with a default ACL (capability-gated) | refused at record or candidate deopt; skip reported as skip |
| `R-ACCESS-ACL` | existing destination with an access ACL | refused; no hit |
| `R-CHMOD` | explicit `chmod 0600` after creation under two umasks | correct final mode; hit only when the creation context matches |
| `R-CHMOD-TARGET` | metadata-write target deleted or replaced before reuse | no hit; the fresh command's own error/state is observed |
| `R-APPEND` | `O_APPEND` on unchanged / changed content | hit with correct content; changed pre-state deopts through the content guard |
| `R-RENAME` | rename over an existing file, source mode unchanged / changed | hit / no hit; mode follows the source |
| `R-CANDIDATES` | two records of the same command under umask `022` and `077` | current `077` reuses only the `077` candidate; the other deopts; both remain stored |
| `R-LEGACY-ARTIFACT` | v2 artifact (no permission record) | refused once with a typed reason, retraced, v3 record hits next run |
| `R-LEGACY-RECORD` | record with no `permission_obligations` | skipped before guard validation; retrace |
| `R-READONLY` | destination becomes `0444` under a non-root user | no hit; restore/fresh fail or succeed consistently |
| `R-HARDLINK` | destination gains a second hard link | no hit; existing precondition already refuses |
| `R-CAPABILITY` | destination/artifact carries `security.capability` | refused; documented limitation, never silently ignored |

### 7.9 Acceptance gates for the later implementation

These gates bind the implementation, not this design. Nothing in this branch has been executed, so
every expected base divergence tabulated above is a **hypothesis** until Phase D reproduces it —
including `R-UMASK-RETURN`, whose base behaviour review 02 correctly noted is described here but not
observed here.

| Gate | Requirement |
| --- | --- |
| Fresh original-base binary | built at `2dd1272`; reproduces all seven accepted counterexamples (`PROC-01`, `PROC-03`, `PROC-04`, `PROC-08`, `FD-06`, `RESTORE-02`, `RESTORE-03`) with the observed divergence recorded per trial; `R-UMASK-RETURN` is reproduced or explicitly reported as not reproduced |
| Fresh corrected binary | passes all 14 mandatory sound acceptance trials (seven cases × two independent trials) under `--expect sound`, with the fresh-execution mode recorded per trial |
| Expanded semantic regressions | every row in §7.2–§7.7 and §7.10 passes, with zero unexplained supported-contract incorrect hits |
| Unsupported cases | each refuses explicitly, or is skipped with the missing capability named; a skip is never counted as a pass |
| Legacy and incomplete records | rejected before restoration, before stream load and before any destination mutation, with one retrace and a typed reason |
| Positive controls | useful reuse remains possible: unchanged-state fixtures hit, and the hit is the intended candidate |
| Existing correctness suite | `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets --all-features -- -D warnings`, `cargo test --workspace`, `cargo test -p tracejit-cli --test linux_integration -- --nocapture` all pass; mode assertions use `07777` |
| Controls | every planted mismatch is still detected; the 43/54 verified demonstrated invalidations at audit time must not regress |
| Invariants | no weakening of content dependencies, sandbox enforcement, contract isolation, existing guard semantics or the authoritative output-metadata contract |
| Evidence | committed with source SHA, binary SHA-256, fixture hash, execution IDs, decisions, guard counts, postcondition results and observations |

Deferred performance work stays deferred: guard fusion, metadata-probe deduplication, syscall
reduction, candidate ordering, symbolic-guard optimization and recovery of conservatively refused
eligibility. Performance **measurement** remains mandatory (§8); optimization is not part of this
correctness patch.

### 7.10 Review 02 regression specifications

Review 02 required nine additional specifications before approval. Eight are new rows above and one
corrects a row that could not have passed. This index is the traceability record; the binding text
is the row itself.

| # | Specification | Row | Section | Required outcome |
| --- | --- | --- | --- | --- |
| 1 | Shared filesystem context cannot bypass refusal through a fork event | `R-CLONE-FS-SIGCHLD` | §7.2 | `clone(CLONE_FS\|SIGCHLD)` and `clone3` with `CLONE_FS` are refused from parsed flags, not from the ptrace event class; the sharing-free control still hits |
| 2 | Mask arguments are normalized correctly | `R-UMASK-MASK-BITS` | §7.2 | `umask(07777)` records `0777`, `umask(07111)` records `0111`, and creation modes follow the normalized value |
| 3 | Ownership-changing semantics are modelled or refused | `R-CHOWN-AUTHORITY` | §7.3 | no-op and owner+member group change supported; uid change and foreign-group change refused; `CAP_CHOWN` cases skipped with the capability named |
| 4 | Parent ACL-bearing states cannot enter reuse | `R-PARENT-ACCESS-ACL` | §7.5 | refused at record or by the guard at reuse; never a hit |
| 5 | Unsupported parent restrictions cause refusal | `R-PARENT-INODE-FLAGS` | §7.5 | immutable parent refuses create/delete/rename; append-only parent refuses delete/rename and permits the creation control |
| 6 | Sticky-directory replacement authorization is established | `R-RENAME-DEST-OWNER` | §7.5 | destination uid is an obligation; foreign-owned destination in a sticky parent refuses |
| 7 | Distinct lifetimes and operation obligations remain distinct | `R-REPEATED-CREATION` | §7.4 | three creations of one path are three obligations, and the artifact names the third |
| 8 | An omitted observation plus an omitted guard cannot bypass completeness | `R-COMPLETE-MISSING-EFFECT` | §7.7 | refused through set A (ordinary effects) and the artifact anchor |
| 9 | Correct full-mode artifacts pass normalized verification | `R-STAGE-FULL-MODE` | §7.6 | `st_mode == 0o100644` records as `unix_mode == 0o644` plus `S_IFREG`, and the staged comparison passes |

## 8. Performance and eligibility

No number here is measured yet; these are hypotheses for the implementation phase.

- **Hit path**: one extra `lstat` per file output (the restore precondition already stats the
  destination; fusion is deferred), one `/proc/self/status` read for the umask guard, and one
  permission-digest read per candidate. No content reads, no rewrites.
- **Cold path**: one `fstat` and one `/proc/<pid>/status` read per creation-capable open, parent
  `lstat` for absent destinations and for delete/rename, and one pre/post credential read at exec.
  No additional ptrace stops beyond the existing syscall-entry/exit handling.
- **Eligibility**: commands that create or write outputs without ACLs, credential changes or
  untrackable inode lifetimes keep their hits; commands whose umask, destination pre-state, parent
  or credentials changed retrace, which is the intended correctness cost. Thread-creating commands
  remain ineligible (existing rule). Legacy records retrace once.
- **Deferred optimizations** (explicitly not part of this correctness patch): guard fusion,
  syscall-count reduction, metadata-probe deduplication, relaxing conservative refusal rules,
  candidate-order optimization and eligibility recovery. Baseline-versus-corrected performance
  measurement remains mandatory, but optimization does not.
- **Measurement plan**: same workload protocol and environment as the audit, base binary vs
  corrected binary; report hit eligibility, actual reuse frequency, guard-validation and restore
  latency, cold overhead, cumulative cost, and the list of workloads newly refused. Any regression
  is reported, not hidden by dropping workloads. A performance loss never justifies an incorrect
  hit.

## 9. Review decisions incorporated and remaining questions

Review 01 answered the previous six open questions; revision 2 recorded them. Review 02 answered the
questions revision 2 left open and rejected six enforcement rules; revision 3 records both rather
than re-asking them.

| Review 01 question | Decision carried into D3 |
| --- | --- |
| `/proc/<pid>/status` vs `SYS_umask` tracking | Non-mutating status observation **and** a typed, observable `SYS_umask` operation with entry/exit cross-check. D3 corrects *why* entry-time reading is sound: parsed `clone`/`clone3` flags, not the ptrace event class (§5.2) |
| Refuse ACL-bearing states? | Yes, at record and reuse; ACL digests deferred (§3, O15/O16) |
| Exact pre-mode equality despite a later chmod? | Yes; no guard weakening in this patch (O8) |
| Supplementary groups in identity? | Not in the global key; they are in the enforced per-obligation credential digest (O9/O10) |
| Other xattrs and capabilities? | Permission-affecting metadata (capabilities, ACLs, immutable/append-only) is refused, never ignored (O26/O29) |
| Special handling for root? | No unconditional bypass; same obligations with `CapEff` in the digest (O9/O12) |

| Review 02 directive | Decision now in the design |
| --- | --- |
| Inspect clone/clone3 flags; refuse unsupported shared filesystem contexts regardless of event class | Yes. Flag decode for `clone` and `clone3`; `CLONE_FS` refuses; unparsed flags refuse; the event-class refusal is a backstop only (§5.2, O6, O30) |
| Normalize umask arguments to `0777` | Yes. `set = arg & 0o777`, `previous` normalized before comparison, no refusal for high bits (§2.1, §5.2) |
| Define parent-child inheritance from the actual fork event | Yes. Child `inherited` must equal the parent's mask at `fork_sequence`; a mismatch is a capture refusal (§5.2) |
| Separate chmod from chown and correct `CAP_FOWNER`/`CAP_CHOWN` | Yes. `Chmod` supported; gid change only for owner + member; uid change and `CAP_CHOWN`-dependent change refused (§5.3, O19) |
| Make the supported credential configuration enforceable | Yes. Predicate over `ns/user`, `uid_map`/`gid_map`, LSM label and the digest; securebits excluded by argument because no transition is admitted (§5.3, O34) |
| Capability-gated exec tests must prove the transition occurred | Yes. The fixture asserts digest movement and the expected field changes; a suppressed transition is a fixture failure, not a pass (§2.3, `R-CRED-EXEC-EVIDENCE`) |
| Occurrence-specific obligation identities and logical inode lifetimes | Yes. `ObligationId { effect_sequence, process, lifetime, operation }`; `LifetimeId` replaces raw `(dev, ino)` as identity (§5.1, §5.6, O22, O36) |
| Reconcile ordinary effects against observations and guards, including joint omission | Yes. Three independent sets A, B, C with artifact anchors (§5.6) |
| Do not require a full symbolic permission interpreter | Yes. Unsupported multi-transition sequences refuse; they are not approximated (D9, §5.1) |
| Complete the operation matrix and probe-failure handling; correct the default-ACL description | Yes. Parent access ACL, parent inode flags, rename destination owner, access mode, filesystem/mount context, and the confirmed-absence vs unresolved taxonomy (§2.2, §5.4, O31–O33, O35) |
| Normalize both modes to `07777`; verify type separately; specify inspection sites | Yes. v3 stores `st_mode & 0o7777` plus `unix_file_type`; the comparison normalizes both sides; inspection points are tabulated (§5.5, O24) |

Remaining questions are implementation-level, not architectural:

1. Should `PermissionCredential` add `CapBnd:`/`NoNewPrivs:` to the existing digest or keep a second
   digest, so existing `DirectoryOpened`/`AccessCheck` records are not mass-deoptimised? The design
   recommends the second digest, used only by the new obligations.
2. Which descriptor should the guard use for `FS_IOC_GETFLAGS` — an `O_RDONLY|O_DIRECTORY` open, with
   a permission failure treated as refusal? Revision 3 assumes this, and treats `ENOTTY`/
   `EOPNOTSUPP` as confirmed absence (§5.4.5).
3. Should the timeline track `(dev, ino)` for every opened regular file, or only for files that later
   receive a descriptor metadata operation? The design recommends the former for a simple, uniform
   invariant; the cost is one `fstat` per open, and the lifetime assignment needs it anyway.
4. The exact reason strings and `ObligationKind` names are implementation details to be fixed in
   the first patch, not design gates.

## 10. Implementation plan after approval (no code now)

1. `tracejit-effects`: `PermissionTimeline`, `PermissionOccurrence`, `PermissionOp`, `LifetimeId`,
   `InodeId`, `CreationContext`, `ParentContext`, `DestinationClass`, `AccessMode`,
   `ObligationManifest`, `ObligationId`, `ProcessIdentity`; occurrence-preserving reconstruction
   from all permission-relevant effects; content dependencies unchanged.
2. `tracejit-trace`: decode `clone`/`clone3` flags and refuse `CLONE_FS` or unparsed flags; capture
   initial/inherited umask with the fork-event check, normalized `SYS_umask` changes with entry/exit
   cross-check, per-creation mask, parent context including both ACL flags and both inode flags,
   destination class with the replaced uid for rename, access mode and open flags, `(dev, ino)` at
   open to assign lifetimes, pre/post credential digest and domain state at exec, metadata-write
   target identity, and the `statfs` identity of each output filesystem.
3. `tracejit-guards`: `Guard::Permission`, `Guard::ProcessUmask`, `Guard::CredentialDomain` and
   `Guard::FilesystemContext`, with the §5.7 validation order, mode arithmetic for the recorded
   access mode, ACL and inode-flag refusal, sticky and rename-destination rules, the probe taxonomy,
   and credential/umask equality.
4. `tracejit-cache`: artifact v3 with normalized `unix_mode`, separate `unix_file_type`, lifetime and
   obligation origin; `validate_artifact_shape` rejecting unnormalized modes; the staged postcondition
   with normalized comparison; the inspection points of §5.5; no restore recomputation.
5. `tracejit-core`: occurrence-keyed manifest construction, the A == B == C reconciliation with
   artifact anchors, admission before stream load, legacy/unknown-schema refusal, eligibility reasons
   for every refused state, and refusals for credential-domain, exec-transition and lifetime
   ambiguity.
6. Tests: the seven mandatory cases, every §7.2–§7.7 row and all nine §7.10 specifications, two
   trials each; capability-gated rows skip with the capability named; existing workspace suite
   unchanged; `07777` comparators.
7. Evidence, Phase D gate report and performance measurement per §7.9 and §8, committed with
   provenance. Optimization remains out of scope.

This branch contains only the design document and a `PROJECT_STATE.md` note; no `crates/` file is
modified.

## 11. Reproduction of this design revision

```bash
git switch fix/output-prestate-permission-soundness
git rev-parse HEAD                       # branch head after this revision
git show --stat f8c858b                  # review-01 design commit
rg -n "OutputPrestate|OutputCreation" crates
rg -n "SYS_umask|is_known_internal_syscall" crates/tracejit-trace/src/linux.rs
rg -n "SYS_clone|SYS_clone3|SYS_fork|SYS_vfork|PTRACE_EVENT_CLONE|PTRACE_EVENT_EXEC" crates/tracejit-trace/src/linux.rs
rg -n "credential_identity|CapEff|Groups" crates/tracejit-guards/src/lib.rs
rg -n "first_writes|precedes_first_write|output_paths" crates/tracejit-effects/src/lib.rs crates/tracejit-core/src/lib.rs
rg -n "permissions\(\)\.mode\(\)|unix_mode|chown|set_permissions|OUTPUT_ARTIFACT_VERSION" crates/tracejit-cache/src/lib.rs
rg -n "0o7777|0o777" crates/tracejit-cli/tests benchmarks/phase_w1/audit.py
git diff --stat 2dd1272...HEAD           # docs only
```
