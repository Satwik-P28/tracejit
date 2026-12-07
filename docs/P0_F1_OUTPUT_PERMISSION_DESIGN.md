# P0-F1-D2: sound output-permission reuse

Status: **design revision only. No production code changed.** Production implementation remains
gated on independent approval of this revision.

| | |
| --- | --- |
| Base | `2dd1272711e09fea79c8fa3d803bc32425c66acb` (merge of PR #78; `main` tree `c487a7cceaede8ff7c7237b0370c3e705ae6bd4a`) |
| Branch | `fix/output-prestate-permission-soundness` |
| Review 01 head | `f8c858b88386553459d9256be296f3ab8a5a2d4c` |
| Review 01 disposition | **CHANGES REQUIRED**: retain the architecture; close blocking findings B1–B6 |
| This revision | closes B1–B6; adds the supported/refused/limitation contract, ordered permission effects, operation-specific authorization, restoration postconditions, structural completeness, and the amended regression matrix |
| Audit evidence | PR #78 at `b9d3b7eba78ef3ac87f55c85c1fa530e1f9360f9`; `docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md` |
| Mandatory counterexamples | `PROC-01`, `PROC-03`, `PROC-04`, `PROC-08`, `FD-06`, `RESTORE-02`, `RESTORE-03` |
| Production diff in this branch | none |

The architecture from review 01 is retained: guard the permission-relevant pre-state and creation
context, replay the recorded metadata, refuse ACL-bearing states, and version the record. Review 01
correctly found that this was still a collection of independent metadata checks rather than an
ordered state-transition model, and that several of its assumptions were incomplete. This revision
supplies the missing semantics. Section 3 states exactly what is supported, what is conservatively
refused, and what remains a documented limitation; no requirement is satisfied by silence.

| Review 01 finding | Where this revision closes it |
| --- | --- |
| B1 observable umask, inherited state, shared context | §2.1, §5.2, O1–O6, §7.2 |
| B2 complete filesystem credential context | §2.3, §5.3, O9–O12, §7.3 (`R-CRED-*`) |
| B3 ordered permission effects and inode lifetimes | §2.6, §5.1, O22–O23, §7.4 |
| B4 operation-specific parent and destination authorization | §2.4, §5.4, O13–O21, §7.5 |
| B5 special bits and staged-metadata postconditions | §2.5, §5.5, O24–O26, §7.6 |
| B6 structural completeness of permission guards | §2.7, §5.6, O27–O28, §7.7 |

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
- The mask lives in the process's `fs_struct`, is copied by `fork(2)`, preserved by `execve(2)`, and
  **shared** by tasks created with `CLONE_FS`. A sibling sharing the structure can change the mask
  concurrently; a value read at syscall exit is not necessarily the value the kernel used for an
  earlier creation.
- The mask used for a creation is the one in effect when the creating syscall executes. With a
  single-threaded tracee, reading `/proc/<pid>/status` `Umask:` at the syscall-entry stop observes
  the value that the syscall will use, because only that thread is stopped and no other task shares
  its `fs_struct`.
- A child inherits the parent's mask at `fork`; a child may change its own copy without affecting
  the parent. Each process's timeline is therefore separate after the fork.

### 2.2 creation, existing inode, rename and unlink are different operations

- **Creation** (`O_CREAT` on an absent name): mode is `open.mode & ~umask`, then masked by the
  parent's default ACL if one exists; ownership is the effective UID and, for a setgid parent, the
  parent's GID; `O_EXCL` turns an existing destination into `EEXIST`.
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
- **chmod/fchmod/fchown**: override earlier metadata. `chmod` is permitted for the owner or
  `CAP_FOWNER`; setting set-group-ID additionally requires membership in the file's group or
  `CAP_FSETID`, otherwise the kernel silently clears the bit. `chown` by an unprivileged caller
  clears set-user-ID/set-group-ID.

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

### 2.4 authorization depends on the operation and the parent

Creating, writing, deleting, renaming and chmod-ing ask the kernel different questions:

- Creation needs write and search permission on the resolved parent, absence of a conflicting
  entry (or `O_EXCL` semantics), no default-ACL masking, and the parent's ownership/setgid state.
- Writing an existing file needs the inode's identity, mode/owner/group, no access-ACL denial, no
  immutable/append-only flag where the operation would fail, and a successful writable open.
- Deletion needs write and search on the parent, the target's identity and type, and, in a
  sticky parent, that the caller owns the target, owns the directory, or has `CAP_FOWNER`.
- Rename needs both parents, both sticky rules, source inode identity and the destination's type.
- chmod/fchown need the target's identity and ownership/authority, not the parent's.

Absence must also be distinguished from an unresolved path: `ENOENT` for the final component under
a fully resolved, non-symlink parent is absence; `EACCES`, `ENOTDIR`, `ELOOP`, `ENAMETOOLONG`, `EIO`
or an unresolvable ancestor is *not* absence and must fail closed. The cache already refuses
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
  everywhere.

Immutable (`FS_IMMUTABLE_FL`) and append-only (`FS_APPEND_FL`) inode flags make writes fail
regardless of mode, and cannot be reproduced by writing a staging file and renaming it. They are
detected and refused.

### 2.6 permission effects are ordered, and pathnames are not inode identities

A pathname can name different inodes during one execution: an existing file can be truncated,
unlinked, recreated, renamed, or replaced while a descriptor still refers to the old inode. The
first pre-state per path therefore cannot describe the final permission state. The model must keep
an ordered timeline per path and an inode identity (`st_dev`, `st_ino`) for descriptor operations.
A descriptor metadata operation after its pathname was replaced must be attached to the inode the
descriptor actually refers to, or refused.

### 2.7 record version alone is not completeness

`artifact_version` and a record-level marker say which schema was intended, not that every required
obligation was actually captured, compiled and attached. A version-3 record missing one creation
guard would pass a version check. The record must carry an explicit obligation set, and admission
must re-derive the required set from the record's own effects and outputs and require an exact
bijection with the compiled guard obligations.

## 3. Supported contract, conservative refusal, documented limitation

Every new requirement in this design falls into exactly one class. "Refused" means the record is
made ineligible (`DeterminismClass::Unknown`) or the candidate is rejected before any destination
mutation; it is never a silent pass.

| Area | Supported | Conservatively refused | Documented limitation |
| --- | --- | --- | --- |
| umask | single-threaded tracee; initial mask read before exec; every `SYS_umask` observed; fork children; exec preserving the mask; dynamic changes fully replayed from the guarded initial mask | unreadable `Umask:` field; entry/exit mask disagreement; `CLONE_FS` sharing (already `Unknown`) | a future relaxation of clone eligibility requires a new shared-`fs_struct` model |
| credentials | inherited credentials; `Uid`/`Gid` (including fsuid/fsgid), `Groups`, `CapInh/Prm/Eff/Amb/Bnd`, `NoNewPrivs`; non-root and root alike | explicit credential-changing syscalls (already `Unknown`); credentials that differ between effects; an exec that changes the digest | securebits and LSM labels are not captured; refusal covers states that depend on them |
| output creation | absent or existing regular file, exact `07777` mode/uid/gid, parent identity/mode/setgid, `O_EXCL`, `O_TRUNC`, `O_APPEND`, explicit chmod/chown | ACL-bearing parents or destinations; symlinked or non-directory ancestors; special files; multi-link destinations; `O_TMPFILE` | file capabilities and other permission-affecting xattrs |
| ordered effects | truncate → unlink → recreate; create → rename → chmod; multiple writes; descriptor metadata with tracked inode identity | rename exchange/noreplace flags; descriptor metadata on an inode whose lifetime cannot be tracked; writes through inherited descriptors | mmap writes are already outside the accepted contract |
| parent authorization | exact parent `(dev, ino, uid, gid, mode 07777, setgid, sticky)` for creation/deletion/rename | parent changed, inaccessible, or resolution ambiguous | mount-option changes are covered by the existing mount-namespace guard where recorded |
| restoration | chown → chmod → timestamps, then verified staged metadata before publication | staged mode/uid/gid differ from the artifact; immutable/append-only destination | multi-output restoration is still not crash-atomic (existing limitation) |
| completeness | exact obligation manifest, bijection with guards and outputs | version-3 record missing or duplicating an obligation; unknown obligation schema; legacy record | none: a record that fails the invariant is never admitted |

## 4. Permission obligation matrix

Mechanisms: **ID** = execution identity; **E** = captured effect/timeline; **G** = synchronous
guard; **R** = conservative refusal. "Observed today" is what the current production code records
or enforces.

| # | Obligation | Linux semantics | Production location today | Observed today | Proposed enforcement |
| --- | --- | --- | --- | --- | --- |
| O1 | Initial inherited umask | process `fs_struct` mask, inherited across fork and preserved by exec | `linux.rs:4460` ignores `SYS_umask`; `linux.rs:1911` decodes it to `None`; no field in identity or effects | not observed | **E**: read `/proc/<pid>/status` `Umask:` at the first pre-exec stop; store per process. **G**: new `ProcessUmask` obligation requires the supervisor's current mask to equal it. **R** if unreadable |
| O2 | `SYS_umask` return value | returns the previous mask; observable even with no creation | ignored like O1; stdout is replayed on a hit | return not recorded; an observable `umask()` return can diverge | **E**: typed `UmaskChange { previous, set }` at syscall entry, cross-checked against the exit return; **G** initial-mask equality plus timeline replay. **R** on disagreement |
| O3 | umask used by each creation | creation mode is `mode & ~umask` at syscall execution | no per-open mask; pre-state only when `O_TRUNC` is clear (`linux.rs:2399`) | not observed | **E**: mask read at open entry, verified unchanged at exit; per-creation timeline. **G**: initial mask + replayed change sequence must reproduce it |
| O4 | dynamic umask changes and their order | later creations use later masks; returned values depend on the sequence | ignored | not observed | **E**: ordered per-process timeline; **G**: derive each creation mask from the guarded initial mask and the recorded `set` sequence. **R** if any step is missing |
| O5 | child umask inheritance | `fork` copies the mask; the child may then diverge | ignored; `fork` children are adopted (`linux.rs:879`–`:903`) | not observed | **E**: child's inherited mask read at its first stop; separate timeline; **G**: same simulation, keyed by pid |
| O6 | shared filesystem context | `CLONE_FS` shares the mask; a sibling can change it concurrently | every `PTRACE_EVENT_CLONE` pushes an ineligibility `Unknown` (`linux.rs:888`–`:899`) | ineligible | **R**: retained unchanged. If clone eligibility is ever relaxed, this obligation must be re-modelled before reuse is allowed |
| O7 | destination class and `O_EXCL` | `O_TRUNC` preserves an existing inode; `O_CREAT` creates only when absent; `O_EXCL` fails when present | class only for `O_CREAT` without `O_TRUNC` (`linux.rs:2399`–`:2420`); restore precondition `cache:1371`–`:1399` | partial: writable regular file vs absent | **E**: `Absent`/`Existing{type, mode 07777, uid, gid}` at the first permission-relevant operation on the inode, including `O_TRUNC`, plus the open flags. **G**: exact class comparison; `O_EXCL` + existing fails |
| O8 | existing mode/owner/group | truncate/append preserve `07777`, uid and gid | `FileWrite` has no metadata (`effects:1009`–`:1014`); artifact records the post-state (`cache:1260`) | not observed at the destination | **E/G**: exact pre-mode `07777`, uid, gid, type and link count |
| O9 | credential digest for permission operations | checks use EUID/EGID, fsuid/fsgid, groups, capabilities | `credential_identity` hashes seven `/proc/status` keys (`guards:1710`–`:1728`); enforced for directory/statfs/access guards (`:879`, `:947`, `:1013`, `:1271`) but not for outputs | observed but not enforced for writes/creation | **E**: digest on every permission obligation; **G**: equality with `credential_identity(0)` before any mutation. **R** if absent |
| O10 | fsuid/fsgid, supplementary groups, capabilities | all participate in DAC and ownership outcomes | included in the seven-key digest; credential-changing syscalls have no arm and fall to `Unknown` (`linux.rs:1912`) | digest available; syscalls already ineligible | **G**: digest equality; **R** retains ineligibility for `setuid`/`setgid`/`setfsuid`/`setgroups`/`capset` and friends |
| O11 | credential transition through exec | setuid/setgid executables and file capabilities change effective credentials without a credential syscall | `PTRACE_EVENT_EXEC` emits only `ControlEffect::Exec` (`linux.rs:905`–`:944`) | not observed as a credential change | **E**: pre/post digest at exec; **R** if the digest changes. A future guarded model may admit it; this patch does not |
| O12 | supervisor represents the tracee | permission probes and restoration run as the supervisor | guards compare `credential_identity(0)` to the tracee's recorded digest (`guards:879`–`:893`, `:1314`–`:1334`) | true for inherited credentials; false after a setuid exec | **G**: every permission obligation carries a digest equal to the supervisor's at validation; **R** if the record contains more than one permission digest or the initial digest differs |
| O13 | parent identity for creation | new inode's GID and visibility depend on the parent; setgid/sticky change outcomes | none; cache checks only that ancestors are real directories (`cache:2224`–`:2250`) | not observed | **E**: parent `(dev, ino, uid, gid, mode 07777, setgid, sticky, acl flags)`; **G**: exact equality |
| O14 | creation authorization | write + search on the parent, ACL absence, `O_EXCL` semantics | none | not observed | **G**: parent metadata equality plus credential equality determines the answer; `faccessat2(AT_EACCESS, W_OK\|X_OK)` on the resolved parent is a cross-check, not the proof. **R** on any probe error |
| O15 | default ACL on the parent | masks the creation mode and inherits ACL entries | none | not observed | **R** if present at record or reuse; **G** requires absence otherwise (`system.posix_acl_default`) |
| O16 | access ACL on a destination | grants/denies access independently of mode | none | not observed | **R** if present at record or reuse; **G** requires absence (`system.posix_acl_access`) |
| O17 | existing write/truncate authorization | needs a successful writable open; mode/owner/ACL/flags decide | restore opens write-only and requires one link (`cache:1364`–`:1399`) | access checked, permission context not | **G**: O7/O8/O9 plus immutable/append-only refusal; `faccessat2` cross-check |
| O18 | append | content is an input; metadata preserved | content/fingerprint recorded when `O_TRUNC` is clear (`linux.rs:2401`–`:2414`) | content guarded; metadata not | **E/G**: existing-write obligations plus the retained content guard |
| O19 | chmod/fchmod/fchown authority | owner or `CAP_FOWNER`; setgid needs group membership or `CAP_FSETID`; chown clears special bits | `MetadataWrite` (`linux.rs:1245`–`:1255`, `:2592`–`:2599`), final mode captured in the artifact | effect recorded; target identity/authority not guarded | **E**: target inode identity and operation; **G**: target type/uid/mode at the recorded path, credential equality; **R** if the target is missing/replaced/foreign-owned |
| O20 | deletion authorization | parent write+search; sticky parent restricts deletion to the target owner, directory owner or `CAP_FOWNER` | delete effect (`linux.rs:2647`–`:2653`); restore requires absent or one-link regular file (`cache:1362`–`:1370`) | target type checked at restore; parent/sticky not | **E**: parent context, target inode identity/type/uid/nlink; **G**: parent equality, sticky rule, target state. **R** if unresolvable |
| O21 | rename authorization | source inode moves; both parents authorize; destination type decides success; exchange/noreplace differ | rename effects (`linux.rs:2655`–`:2661`); source fingerprint recorded as a read | source metadata partially guarded; parents and destination type not | **E**: source inode metadata, both parent contexts, destination class, flags; **G**: all of them. **R** for directory destinations and non-zero `renameat2` flags (already `Unknown` today) |
| O22 | ordered effects and inode lifetime | truncate/unlink/recreate and rename/chmod change which context determines the final mode | dependencies collapse to the first write per path (`effects:1333`–`:1369`); outputs keep only the last operation (`core:1523`–`:1536`) | order lost for permissions | **E**: ordered `PermissionTimeline` per path with `(dev, ino)` lifetimes; external pre-state separated from internal transitions; **R** for sequences the model cannot represent |
| O23 | descriptor metadata after pathname replacement | an fd refers to an inode, not to the current name | fd effects resolve through the recorded path (`linux.rs:1236`–`:1255`) | may attribute a metadata write to a replaced path | **E**: `(dev, ino)` captured at open, rename/unlink tracked; **G** attaches the operation to the inode. **R** if identity is unknown or the inode has multiple links |
| O24 | staged metadata postcondition | `chmod`/`chown` may silently clear special bits; success does not prove the requested metadata | `stage_output` chowns then chmods (`cache:919`–`:947`) and does not verify | not checked | **G/postcondition**: after metadata application, `fstat` the staging inode and require type regular, one link, mode `07777`, uid and gid equal to the artifact; **R** the candidate before publication on mismatch |
| O25 | special bits in tests and artifacts | write/chown/chmod can clear setuid/setgid; final state is execution-dependent | artifact stores `st_mode`; one integration assertion masks `0777` (`tests/linux_integration.rs:2386`) | artifact correct; some comparisons lose bits | **E/G**: pre-mode equal; artifact is the authority; regression expectations from fresh native execution; all comparisons use `07777` |
| O26 | immutable / append-only inode flags | `FS_IMMUTABLE_FL`/`FS_APPEND_FL` make writes fail irrespective of mode | none | not observed | **R** if either flag is set on a destination or metadata target (`FS_IOC_GETFLAGS`) |
| O27 | structural completeness of obligations | a version marker does not prove guards exist | artifact version checked at `cache:854`; no record-level obligation manifest | version only | **E**: obligation manifest on the record; **G/admission**: re-derive the required set and require a bijection with guards and outputs (O28) |
| O28 | legacy/version handling | old records lack the new semantics | `OUTPUT_ARTIFACT_VERSION = 2` (`cache:48`); `StoredExecution` has no obligation marker (`cache:93`–`:113`) | v2 artifacts are accepted and replayed | **R**: artifact v3, record `permission_obligations` schema marker, new guard variant; legacy records retrace once |
| O29 | other permission-affecting metadata | file capabilities, SELinux labels and other xattrs are not reproduced by content+mode | not captured | not observed | **R** when present on a destination; documented limitation otherwise. ACLs are covered by O15/O16 |

## 5. Architecture

### 5.1 Ordered permission effects (closes B3)

The permission model is a timeline, not a first-write snapshot. Both are derived from the same
ordered `EffectRecord` list, but they answer different questions:

- the **content** dependency keeps the existing "first read before the first write" rule, because
  bytes observed before the first write are the input;
- the **permission** model keeps every permission-relevant transition, in sequence, with inode
  identity.

```rust
// tracejit-effects
pub struct InodeId { pub dev: u64, pub ino: u64 }

pub enum PermissionOrigin {
    External,                 // inode existed, or name was absent, before the run
    Internal(InodeId),        // inode created by this execution
}

pub enum PermissionOp {
    Observe { prestate: OutputPrestate, origin: PermissionOrigin, parent: ParentContext },
    Create { inode: InodeId, context: CreationContext },
    Truncate { inode: InodeId },
    Append { inode: InodeId },
    Write { inode: InodeId },
    Chmod { inode: InodeId, mode: u32 },
    Chown { inode: InodeId, uid: u32, gid: u32 },
    Rename { from: PathBuf, to: PathBuf, inode: InodeId,
             source_parent: ParentContext, destination_parent: ParentContext,
             destination_class: DestinationClass },
    Unlink { inode: InodeId, parent: ParentContext },
}

pub struct PermissionTimeline {
    pub path: PathBuf,
    pub ops: Vec<(u64 /* sequence */, PermissionOp)>, // ordered, never collapsed
}
```

Construction rules:

1. The first operation on an inode not created by the run is an **external** obligation: exact
   prestate (class, `07777` mode, uid, gid, link count) plus the operation-specific parent context.
2. Operations on an inode created earlier in the same run are **internal**. They are not guarded
   against the current filesystem; they are replayed symbolically from the creation context so the
   final state is derived, not assumed.
3. A creation is an obligation in its own right: umask, requested mode, parent context, credential
   digest, flags. This is why "truncate → unlink → recreate" needs the creation context even though
   its first pre-state is an existing file.
4. Rename moves an inode's lifetime from one path to another; subsequent operations on either path
   are attached to the inode, not the name.
5. If an operation cannot be attached to a known inode (descriptor metadata after the path was
   replaced without `(dev, ino)` tracking, writes through inherited descriptors, an inode with
   multiple hard links, `renameat2` exchange/noreplace, `O_TMPFILE`), the record is `Unknown`.
6. The final artifact is still the recorded post-state. Admission validates that the guarded initial
   state plus the fixed operation sequence and guarded contexts produce it; it does not recompute
   or rewrite the artifact.

Supported multi-transition sequences (explicitly in the regression matrix): truncate → unlink →
recreate; create → rename → chmod; multiple writes; truncate → chmod; unlink → create; descriptor
metadata after a rename **when the descriptor's inode identity was captured**. Sequences whose
inode lifetime cannot be followed are refused rather than reduced to one guard.

`reconstruct_dependencies` gains `InputDependency::PermissionTimeline`; the existing first-write
folding at `effects:1333`–`:1369` remains for content and is no longer used to derive permission
obligations. `output_paths` (`core:1523`) still identifies which paths need artifacts; the timeline
determines which obligations each artifact requires.

### 5.2 umask model (closes B1)

`SYS_umask` becomes a modelled operation, not an ignored internal call:

```rust
pub struct UmaskChange { pub previous: u32, pub set: u32 }

pub struct ProcessUmaskContext {
    pub pid: u32,
    pub inherited: u32,                  // read before exec can change it
    pub changes: Vec<(u64, UmaskChange)> // sequence-ordered
}
```

Capture:

- **Initial mask.** At the first pre-exec stop, read `/proc/<pid>/status` `Umask:` for the root
  tracee and for every forked/adopted child at its first stop. This is the mask inherited from the
  parent; `fork` copies it and `exec` preserves it.
- **`umask(2)` calls.** At syscall entry, read the mask in effect from `/proc/<pid>/status` and
  record it as `previous`. At syscall exit, compare the return register with `previous`; a
  disagreement (impossible for a single-threaded tracee) makes the record `Unknown`. Also record
  the `set` argument.
- **Creations.** At every creation-capable open entry, read the creating process's mask and store
  it in `CreationContext.umask`; at exit, re-read and require the same value. This is the mask the
  kernel used, not one inferred after the fact.
- **Shared contexts.** Any `PTRACE_EVENT_CLONE` already produces an ineligibility `Unknown`
  (`linux.rs:888`–`:899`), so a reusable record cannot contain a `CLONE_FS` sibling. This is the
  justification for reading at entry; it is stated as a dependency, not assumed silently.
- **Unreadable status.** A missing `Umask:` field, an unreadable `/proc/<pid>/status`, or a
  non-single-threaded creating process makes the record `Unknown`.

Guard:

```rust
Guard::ProcessUmask { expected_inherited: u32 }
```

Validation reads the supervisor's mask non-mutating from `/proc/self/status` and requires it to
equal `expected_inherited` for any record that has a permission obligation or an observable
`umask()` return. It then replays the recorded `set` sequence and requires every recorded creation
mask to match. No `umask(2)` call is made by the guard (calling it would mutate the supervisor and
race with other threads). A program that only calls `umask()` and prints the previous value is
guarded by the same equality: the returned value is the inherited mask, which is compared. A
program that changes the mask and creates nothing is also supported, because the change sequence is
deterministic and the initial mask is guarded.

### 5.3 credential context (closes B2)

```rust
pub struct PermissionCredential {
    pub digest: Hash,      // Uid/Gid (incl. fsuid/fsgid), Groups,
                           // CapInh/Prm/Eff/Amb/Bnd, NoNewPrivs
    pub pid: u32,
}
```

- The existing `credential_identity` hashing (`guards:1710`–`:1728`) is retained. A second,
  permission-specific digest adds `CapBnd:` and `NoNewPrivs:` so that exec-time privilege gain is
  represented. Existing guards keep their current digest; the new digest is used only by the new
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
- The supported credential configuration is therefore: a single inherited filesystem identity, no
  credential-changing syscall, no credential-changing exec, no ACL, and capability sets that are
  captured and compared exactly. Everything else is refused before reuse.

### 5.4 operation-specific authorization (closes B4)

`ParentContext` is expanded and used per operation:

```rust
pub struct ParentContext {
    pub dev: u64,
    pub ino: u64,
    pub uid: u32,
    pub gid: u32,
    pub mode: u32,          // 0o7777
    pub setgid: bool,
    pub sticky: bool,
    pub default_acl: bool,  // system.posix_acl_default present
}
```

| Operation | Obligations |
| --- | --- |
| creation | destination class (absent, or existing + `O_EXCL` failure); exact parent context; no default/access ACL; creation umask and requested mode; credential digest; open flags |
| existing write / truncate | resolved regular file, one link, exact `07777` mode/uid/gid; no access ACL; no immutable/append-only flag; credential digest; writable-open cross-check |
| append | existing-write obligations plus the already-recorded content guard |
| deletion | parent context, target inode/type/one link, no ACL, sticky rule (target uid == EUID, parent uid == EUID, or `CAP_FOWNER`), credential digest |
| rename | source inode metadata and one link; source and destination parent contexts; both sticky rules; destination class (absent or non-directory) and type compatibility; no ACL; credential digest; flags must be zero (nonzero `renameat2` flags are already `Unknown`) |
| chmod/fchmod/fchown | target inode identity; target exists and is the recorded inode; owner/EUID or `CAP_FOWNER`; for setgid, group membership or `CAP_FSETID`; requested mode; credential digest |

Pathname resolution for every operation:

1. Resolve each ancestor and require it to be a real directory (no symlink), matching the cache's
   existing invariant (`cache:2224`–`:2250`) and the record-time rejection of symlink ancestors
   (`core:1219`–`:1225`).
2. `fstatat(parent_fd, final_name, AT_SYMLINK_NOFOLLOW)`. `ENOENT` under a fully resolved parent is
   **absence**. `EACCES`, `ENOTDIR`, `ELOOP`, `ENAMETOOLONG`, `EIO`, or an unresolvable ancestor is
   **unresolved** and fails the guard; it is never treated as absent.
3. A final component that is a symlink is not a regular-file destination and fails closed.
4. `faccessat2(AT_EACCESS, W_OK|X_OK)` on the resolved parent is a cross-check, not the proof:
   the proof is exact parent metadata equality plus exact credential-digest equality. Probe errors
   fail closed.
5. Existing pathname/descriptor invariants (no lexical `..` collapse, replay the pathname the
   process passed, uncertainty fails closed) are unchanged.

### 5.5 metadata restoration postconditions (closes B5)

`stage_output` keeps its order — chown, then chmod, then timestamps (`cache:923`–`:947`) — and gains
a verification step before the staging file can be published:

1. `fstat` the staging file after metadata application.
2. Require regular file, `nlink == 1`, `st_mode & 0o7777 == artifact.unix_mode`,
   `st_uid == artifact.unix_uid`, `st_gid == artifact.unix_gid`.
3. For a deletion artifact, there is nothing to stage; the existing destination preconditions
   (`cache:1362`–`:1370`) remain.
4. If any value differs, return `CacheError::OutputPrecondition` and never rename the staging file
   over the destination. Every output in a multi-output restore is staged and verified this way
   before the first destination is replaced. The candidate deoptimises and the command is
   re-executed.
5. On the destination, read `FS_IOC_GETFLAGS` and refuse before staging if `FS_IMMUTABLE_FL` or
   `FS_APPEND_FL` is set; refuse if a `security.capability` xattr or an ACL is present.

This is a verification, not a recomputation: the artifact remains the authority, and a failed
postcondition means the record cannot be replayed under the current state, not that the mode should
be recalculated. Special-bit expectations in tests are taken from fresh native execution under the
same credentials, and every mode comparison includes `07777`.

### 5.6 structural completeness (closes B6)

The record carries an explicit obligation manifest, and both construction and admission enforce it:

```rust
pub struct ObligationId { pub path: PathBuf, pub operation: ObligationKind }

pub struct PermissionObligations {
    pub schema: u16,                  // 1 for this design; unknown values refused
    pub ids: Vec<ObligationId>,       // sorted, unique
}
```

**Record construction** (before `put_execution`, `core:1216`–`:1232`):

1. Derive the required obligation set from the permission timelines and the output artifacts:
   one creation/existing-write/rename obligation per `OutputKind::File`, one deletion obligation per
   `OutputKind::Deleted`, one metadata obligation per metadata target, and one `ProcessUmask`
   obligation whenever any timeline contains a creation or the trace contains any `SYS_umask` call
   (no dataflow analysis is needed; guarding every such record is conservative and cheap).
2. Compile guards; every permission obligation must produce exactly one guard carrying its
   `ObligationId`.
3. Require a bijection: `ids` == required set == guard obligation ids, with no duplicates and no
   extras. A mismatch is `DeterminismClass::Unknown` with a typed reason; the record may be stored
   for diagnosis but its marker says "not admissible".
4. A record is only written with an admissible marker if steps 1–3 succeeded and every artifact is
   v3 with a non-`None` creation record consistent with its guard.

**Candidate admission** (`core:596`–`:620`, before any stream load or destination mutation):

1. Reject `permission_obligations.schema` values other than the supported one.
2. Reject `permission_obligations` absent or `< 1` (legacy) with a typed reason and retrace.
3. Re-derive the required set from the candidate's own `effects` and `outputs`; do not trust the
   stored `ids` alone.
4. Require exact equality of the derived set, the stored `ids`, and the guard obligation ids, and
   require every `OutputArtifact` to be v3 with a creation record matching its guard.
5. Only then proceed to the existing guard validation and restore. Any failure skips the candidate
   before stdout/stderr are exposed and before any destination is touched.

This invariant is what makes the version gate meaningful: a v3 record with one omitted creation
guard is refused even though its version number looks current.

### 5.7 guard variant and validation order

The new guard remains a separate variant so old binaries fail closed on decode:

```rust
Guard::Permission {
    id: ObligationId,
    expected: PermissionExpectation, // prestate, creation context, parent, credential, umask
}
Guard::ProcessUmask { expected_inherited: u32, expected_changes: Vec<UmaskChange> }
```

Validation runs in this order, all read-only, before the restore:

1. Obstruction checks: obligation schema, marker, manifest bijection, artifact v3 coherence.
2. Credential digest equality for every permission obligation (a record with two digests cannot
   reach a single-supervisor pass).
3. Umask equality and timeline replay.
4. Per operation, the obligations of §5.4, including parent context, ACL absence, sticky rules,
   inode identity and immutable/append-only refusal.
5. Only after all guards pass: stage outputs, apply metadata, verify the §5.5 postcondition, then
   publish. A failure at any step deoptimises the candidate and retraces; it is never a fatal error
   and never a partial publish.

The guard does not recompute a mode. Restoration still writes the recorded mode, and the guard
establishes that a fresh execution would produce it.

### 5.8 identity, eligibility and refusal policy

- `RuntimeIdentity` is unchanged; no lookup-key change, so existing records stay addressable and
  commands that never touch permissions keep their hit rate. umask and permission credentials are
  guard obligations, not identity fields.
- Unsupported states at record time become `DeterminismClass::Unknown` with a typed reason: ACL
  present, umask unreadable, entry/exit mask disagreement, credential change at exec, multiple
  permission digests, untrackable inode lifetime, non-regular or multi-link output, directory
  destination, immutable/append-only target, `O_TMPFILE`, capability xattr.
- At reuse, a failed permission guard deoptimises that candidate only and retraces (`core:700`–
  `:760`); no fatal error, because re-execution can rewrite the output.

### 5.9 serialization and compatibility

| Item | Change |
| --- | --- |
| `OutputArtifact` | `OUTPUT_ARTIFACT_VERSION` 2 → **3** (`cache:48`); add `permission: Option<PermissionArtifact>` carrying prestate, creation context, parent context, operation and obligation id. `validate_artifact_shape` (`cache:1295`) requires it for `OutputKind::File` in v3. |
| `StoredExecution` | add `permission_obligations: PermissionObligations` with `#[serde(default)]` = absent/0. Default-constructed legacy records are never admitted. |
| Guards | new `Guard::Permission` and `Guard::ProcessUmask` variants. Older binaries fail to decode (safe skip); newer binaries decode v2 records but the marker gate refuses them. |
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

### 7.7 B6 — structural completeness

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-COMPLETE-MISSING-GUARD` | hand-built v3 record with the marker present but one creation guard removed | refused at admission before stream load or destination mutation |
| `R-COMPLETE-INCONSISTENT` | artifact creation record and guard expect different prestate/umask | refused; reason names the inconsistent obligation |
| `R-COMPLETE-MULTI-OUTPUT` | two outputs, only one has a permission obligation | refused; the unguarded output is never restored |
| `R-COMPLETE-LEGACY-GUARDS` | legacy record whose existing guards all pass | still refused by the marker gate; retrace |
| `R-COMPLETE-DELETE-ONLY` | deletion-only record | one deletion obligation, exact manifest; hit allowed when the destination is still the recorded one-link file |
| `R-COMPLETE-METADATA-ONLY` | chmod-only record | metadata obligation present; hit allowed only with the target identity/authority guards |
| `R-COMPLETE-UNKNOWN-VERSION` | obligation schema `2` or `0` | refused with a typed reason; never treated as current |
| `R-COMPLETE-DUPLICATE` | duplicate obligation ids | refused; bijection requires uniqueness |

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

1. Zero supported-contract false hits across the seven mandatory cases; 14/14 corrected trials pass
   the sound acceptance check, with fresh-execution mode recorded per trial.
2. B1–B6 gates: every row in §7.2–§7.7 passes, including at least one forced-invalidation control
   per structural and postcondition row. No unexplained core-observation divergence in the corrected
   campaign.
3. Every planted mismatch is still detected; positive-hit and forced-invalidation controls remain
   meaningful (43/54 verified demonstrated invalidations at audit time must not regress).
4. Legacy records and incomplete v3 records cannot bypass the obligation: `R-LEGACY-*` and
   `R-COMPLETE-*` prove refusal and one retrace.
5. No guard, sandbox or classification invariant is weakened; `cargo fmt`, clippy `-D warnings`,
   full workspace tests and `linux_integration` pass. Mode assertions use `07777`.
6. Evidence committed with source SHA, binary SHA-256, fixture hash, execution IDs, decisions,
   guard counts, staged-metadata postcondition results and observations.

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

Review 01 answered the previous six open questions; this revision records the answers rather than
re-asking them:

| Previous question | Decision now in the design |
| --- | --- |
| `/proc/<pid>/status` vs `SYS_umask` tracking | Use non-mutating status observation **and** model `SYS_umask` as a typed, observable operation; entry/exit cross-check; shared contexts already ineligible (§5.2) |
| Refuse ACL-bearing states? | Yes, at record and reuse; ACL digests deferred (§3, O15/O16) |
| Exact pre-mode equality despite a later chmod? | Yes; no guard weakening in this patch (O8) |
| Supplementary groups in identity? | Not needed in the global key; they are in the enforced per-obligation credential digest (O9/O10) |
| Other xattrs and capabilities? | Existing documented exclusions retained; permission-affecting metadata (capabilities, ACLs, immutable/append-only) is refused, never ignored (O26/O29) |
| Special handling for root? | No unconditional bypass; same obligations with `CapEff` in the digest (O9/O12) |

Remaining questions are implementation-level, not architectural:

1. Should `PermissionCredential` add `CapBnd:`/`NoNewPrivs:` to the existing digest or keep a second
   digest, so existing `DirectoryOpened`/`AccessCheck` records are not mass-deoptimised? The design
   recommends the second digest, used only by the new obligations.
2. Is `FS_IOC_GETFLAGS` on an `O_PATH` descriptor acceptable on the target kernels, or should the
   guard open read-only and treat permission failure as refusal? The design recommends the latter
   with an explicit refusal reason.
3. Should the timeline track `(dev, ino)` for every opened regular file, or only for files that later
   receive a descriptor metadata operation? The design recommends the former for a simple,
   uniform invariant; the cost is one `fstat` per open.
4. The exact reason strings and `ObligationKind` names are implementation details to be fixed in
   the first patch, not design gates.

## 10. Implementation plan after approval (no code now)

1. `tracejit-effects`: `PermissionTimeline`, `PermissionOp`, `InodeId`, `CreationContext`,
   `ParentContext`, `PermissionObligations`; reconstruction from all permission-relevant effects;
   content dependencies unchanged.
2. `tracejit-trace`: capture initial/inherited umask, typed `SYS_umask` changes with entry/exit
   cross-check, per-creation mask, parent context for create/delete/rename, destination class for
   every write-capable open, open flags/mode, `(dev, ino)` at open, pre/post credential digest at
   exec, and metadata-write target identity.
3. `tracejit-guards`: `Guard::Permission` and `Guard::ProcessUmask` with the per-operation
   validation order, ACL absence, sticky/authority checks, immutable/append-only refusal and
   credential/umask equality.
4. `tracejit-cache`: artifact v3 with the permission record; `validate_artifact_shape`; staged
   metadata postcondition verification; no restore recomputation.
5. `tracejit-core`: obligation manifest construction and admission bijection, legacy/unknown-schema
   refusal, eligibility reasons for every refused state, credential-divergence and exec-transition
   refusal.
6. Tests: the seven mandatory cases and every §7.2–§7.7 row at two trials; existing workspace suite
   unchanged; `07777` comparators.
7. Evidence and performance report per §8, committed with provenance.

This branch contains only the design document and a `PROJECT_STATE.md` note; no `crates/` file is
modified.

## 11. Reproduction of this design revision

```bash
git switch fix/output-prestate-permission-soundness
git rev-parse HEAD                       # branch head after this revision
git show --stat f8c858b                  # review-01 design commit
rg -n "OutputPrestate|OutputCreation" crates
rg -n "SYS_umask|is_known_internal_syscall" crates/tracejit-trace/src/linux.rs
rg -n "PTRACE_EVENT_CLONE|PTRACE_EVENT_EXEC" crates/tracejit-trace/src/linux.rs
rg -n "credential_identity|CapEff|Groups" crates/tracejit-guards/src/lib.rs
rg -n "first_writes|precedes_first_write|output_paths" crates/tracejit-effects/src/lib.rs crates/tracejit-core/src/lib.rs
rg -n "chown|set_permissions|OUTPUT_ARTIFACT_VERSION" crates/tracejit-cache/src/lib.rs
rg -n "0o7777|0o777" crates/tracejit-cli/tests benchmarks/phase_w1/audit.py
git diff --stat 2dd1272...HEAD           # docs only
```
