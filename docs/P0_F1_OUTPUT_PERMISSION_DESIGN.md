# P0-F1 design gate: sound output-permission reuse

Status: **design investigation only. No production code changed.** Implementation is gated on
independent review of this document.

| | |
| --- | --- |
| Reviewed base | `2dd1272711e09fea79c8fa3d803bc32425c66acb` (merge of PR #78; base `8718b9a466ac75d673c86a820af9726843d595ed`; `main` tree `c487a7cceaede8ff7c7237b0370c3e705ae6bd4a`) |
| Branch | `fix/output-prestate-permission-soundness` |
| Audit evidence | PR #78 at `b9d3b7eba78ef3ac87f55c85c1fa530e1f9360f9`, merged normally; `docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md` |
| Mandatory regressions | the seven permission counterexamples `PROC-01`, `PROC-03`, `PROC-04`, `PROC-08`, `FD-06`, `RESTORE-02`, `RESTORE-03` |
| Production diff in this branch | none |

The audit established one mechanism: cached output restoration replays the recorded permission
bits even when a fresh execution from the same declared pre-state would produce different ones.
This document maps the required Linux permission semantics onto the production pipeline, states
where each obligation lives, proposes one corrective architecture with alternatives and refusal
policy, and preregisters the regression matrix. It does not implement anything.

## 1. Causal analysis of the seven counterexamples

The pipeline that matters, in order:

| Stage | Location |
| --- | --- |
| syscall decode | `crates/tracejit-trace/src/linux.rs:1194` (`decode_entry`), open handling `:2391`–`:2432`, `creat` `:1228`–`:1235` |
| pre-state capture | `crates/tracejit-trace/src/linux.rs:2399`–`:2420` (only when `O_TRUNC` is clear) |
| write effects | `crates/tracejit-trace/src/linux.rs:2425`, `:2585`, `:2592`–`:2599`, rename `:2647`–`:2661` |
| identity | `crates/tracejit-core/src/lib.rs:1391`–`:1420`; runtime fields `crates/tracejit-effects/src/lib.rs:1260`–`:1292` |
| dependency reconstruction | `crates/tracejit-effects/src/lib.rs:1333`–`:1533` |
| guard compilation | `crates/tracejit-guards/src/lib.rs:2060`–`:2202` |
| guard validation | `crates/tracejit-guards/src/lib.rs:674`–`:700`; hit path `crates/tracejit-core/src/lib.rs:596`–`:610` |
| output artifact capture | `crates/tracejit-cache/src/lib.rs:1237`–`:1285` (`output_from_path`) |
| restore | `crates/tracejit-cache/src/lib.rs:852`–`:960` (`stage_output`), preconditions `:1347`–`:1400`, parent check `:2224`–`:2250` |

Three facts explain all seven reproductions.

1. **A truncating write records no destination pre-state.** In
   `crates/tracejit-trace/src/linux.rs:2399`, the pre-state read is emitted only when
   `flags & O_TRUNC == 0`. `O_TRUNC` is treated as "old bytes are not an input", which is true for
   content but not for mode: `truncate(2)` and `O_TRUNC` preserve the existing inode's mode and
   ownership. `FileWrite` (`crates/tracejit-effects/src/lib.rs:1009`–`:1014`) carries only path,
   operation and `allows_create`; it carries no mode, owner, umask or destination class.
2. **umask is not observed at all.** `crates/tracejit-trace/src/linux.rs:4460` lists
   `SYS_umask` among the "known internal" syscalls that are ignored. No production crate mentions
   umask (`rg -n 'umask' crates/tracejit-{core,cache,guards,effects}/src` returns nothing). It is
   not in `RuntimeIdentity` (`crates/tracejit-effects/src/lib.rs:1260`–`:1292`) and therefore not
   in the lookup key (`crates/tracejit-core/src/lib.rs:1391`–`:1420`).
3. **Restoration writes the recorded post-state mode.** `output_from_path` records
   `st_mode`/`st_uid`/`st_gid`/atime/mtime (`crates/tracejit-cache/src/lib.rs:1253`–`:1279`);
   `stage_output` applies ownership and then mode to the staging inode (`:922`–`:947`). The
   `OutputPrestate` guard (`crates/tracejit-guards/src/lib.rs:79`–`:91`, validation `:674`–`:700`)
   compares only "absent or writable regular file", and only the compiler contract synthesizes it
   at all (`crates/tracejit-core/src/lib.rs:1085`–`:1130`). Nothing checks that the *current*
   destination mode or the current umask would make a fresh execution leave the recorded mode.

| Case | What was observed at record time | Recorded artifact | Reuse-time pre-state | Why every guard passed | Restored vs fresh |
| --- | --- | --- | --- | --- | --- |
| `PROC-01` | `open(O_CREAT\|O_WRONLY\|O_TRUNC, 0666)` on an absent path under umask `022`; no read effect | mode `0644` | path absent, umask `077` | write has no pre-state guard; absence is allowed by `allows_create` (`cache:1371`–`:1375`); no umask anywhere | `0644` vs `0600` |
| `PROC-03` | same under umask `022` | `0644` | absent, umask `002` | same | `0644` vs `0664` |
| `PROC-04` | same under umask `077` | `0600` | absent, umask `022` | same | `0600` vs `0644` |
| `PROC-08` | `O_CREAT\|O_APPEND` creates `log.txt` under `022`; absence *is* recorded as a negative metadata read | `0644` | absent again (deleted), umask `077`; decision reuses the cold record, not the warm one | the negative metadata guard passes on absence; nothing binds the creation to umask `022` | `0644` vs `0600` |
| `FD-06` | `O_TRUNC` over an existing `out.bin` mode `0644`; pre-state not read | `0644` | exists, mode `0600` | no destination guard; precondition only opens for write (`cache:1364`–`:1399`) | `0644` vs `0600` (truncate preserves `0600`) |
| `RESTORE-02` | truncating open over an existing mode `0600` file | `0600` | path deleted; creation under umask `022` | absence allowed; recorded mode replayed | `0600` vs `0644` |
| `RESTORE-03` | truncating open over existing mode `0644` | `0644` | mode changed to `0755` | no destination guard | `0644` vs `0755` |

`PROC-08` is the same mechanism with two candidates: the warm run deoptimised, the mutation
removed the output, and the decision matched the earlier cold candidate whose only pre-state
observation was the negative metadata read. The audit recorded 20/20 guards passed; the guards were
correct about what they were asked and silent about creation mode.

## 2. Linux permission semantics in scope

What a fresh execution actually leaves on disk is not a function of ordinary mode bits alone:

- **creation**: `mode & ~umask`, then masked by a default ACL if the parent has one, with ACL
  entries inherited from the parent; ownership is the effective UID and, for a setgid parent
  directory, the parent's GID. `O_EXCL` changes failure semantics when the path exists.
- **truncating write on an existing inode**: mode, owner and group are preserved; only size/
  timestamps/content change. umask is irrelevant here.
- **append on an existing inode**: same metadata preservation, but the pre-state *content* is an
  input (already recorded as `FileRead` when `O_TRUNC` is clear).
- **rename**: the destination receives the source inode, so mode/owner travel with the source; the
  destination's previous metadata is irrelevant, but its type (directory vs non-directory) decides
  success. `unlink`/recreation ends with a fresh inode, hence creation semantics again.
- **explicit `chmod`/`fchmod`/`fchown`**: override earlier metadata; TraceJIT already records these
  as `MetadataWrite` → `FileWrite` (`linux.rs:1245`–`:1255`, `:2592`–`:2599`), and the final mode is
  captured in the artifact.
- **credentials**: `RuntimeIdentity` already carries uid/euid/gid/egid
  (`tracejit-effects/src/lib.rs:1262`–`:1266`) and is hashed into the lookup key. Supplementary
  groups are **not** represented.
- **ACLs and capabilities**: access ACLs can grant or deny write permission independently of mode;
  `CAP_DAC_OVERRIDE`/root bypasses DAC checks. Extended attributes such as `security.capability`
  are not captured by the artifact at all.

## 3. Permission obligation matrix

Mechanisms: **ID** = execution identity; **G** = synchronous guard; **E** = captured effect;
**R** = conservative refusal. "Observed today" is what the current production code records.

| # | Obligation | Linux semantics | Production location today | Observed today | Proposed |
| --- | --- | --- | --- | --- | --- |
| O1 | Initial process umask | creation mode = `open.mode & ~umask` | `linux.rs:4460` ignores `SYS_umask`; no field in identity/effects | not observed | **E**: capture effective umask at each creation-capable open from `/proc/<pid>/status` (`Umask:`); **G**: recorded umask must equal the current supervisor umask for absent-at-open outputs |
| O2 | umask changed during the run | affects later creations | ignored like O1 | not observed | **E**: per-open captured value; **R**: a record whose creation output used a umask different from the initial one is refused unless the creation is unaffected (effective == initial at every cached creation), because replay cannot re-run the change |
| O3 | Child umask inheritance | children copy the parent's fs umask and may change it | `linux.rs:4460`; `fs_struct` is copied at `fork` | not observed | same capture, keyed by the creating `pid`/tid read while stopped; **R** if a child's creation context differs from its inherited value |
| O4 | Existing vs absent destination, and `O_EXCL` | `O_TRUNC` preserves an existing inode; `O_CREAT` on absent creates; `O_EXCL` fails if present | only absence for `O_CREAT` without `O_TRUNC` (`linux.rs:2401`–`:2420`); restore precondition `cache:1371`–`:1399` | partial (writable regular file vs absent) | **E**: record `Absent`/`Existing{mode,uid,gid,type}` at the *first* write per path plus the open flags; **G**: current class must equal recorded class; `O_EXCL` + existing fails |
| O5 | Existing permission bits incl. special bits | truncate/append preserve `07777`; chown clears setuid/setgid | `FileWrite` has no mode | not observed | **E/G**: recorded pre-mode compared exactly, `07777` included; restore already reapplies mode after chown (`cache:923`) |
| O6 | EUID/EGID and credential changes | owner of new inode = EUID; permission checks use EUID/EGID + supplementary groups | identity fields `effects:1262`–`:1266`, hashed at `core:1412` | recorded, but supplementary groups absent; mid-run credential syscalls are not typed | **ID**: keep; **R**: refuse records whose trace contains an unmodelled credential change; **G**: ACL-aware write check via `faccessat2(AT_EACCESS)` and `R` whenever ACL presence is detected |
| O7 | Parent directory ownership and setgid inheritance | new file GID = parent GID if parent setgid, else EGID | none | not observed | **E**: parent `(dev, ino, gid, setgid, mode bits)` captured for absent-destination creations; **G**: equality before reuse |
| O8 | Default ACL on the parent | masks creation mode and inherits ACL entries | none | not observed | **R** when a default ACL is present at record or reuse time (unsupported state); **G** of "no default ACL" otherwise (`getxattr system.posix_acl_default`) |
| O9 | Access ACL on an existing destination | grants/denies write independently of mode | none | not observed | **R** when present at record or reuse; guard absence otherwise (`system.posix_acl_access`) |
| O10 | Explicit `chmod`/`fchmod`/`fchown` | final mode is fixed by the call; target must exist and be owned (or privileged) | recorded as metadata writes (`linux.rs:1245`–`:1255`, `:2592`–`:2599`); artifact mode captures the result | effect recorded; target existence only via restore precondition | **G**: a metadata-target prestate (type, mode, uid) guard, so a missing/replaced/foreign-owned target deopts instead of being chmodded by the restorer |
| O11 | Truncating writes | mode preserved; bytes intentionally discarded | no pre-state read (`linux.rs:2399`) | deliberately unobserved | **E/G** O4+O5 for the destination; no content obligation |
| O12 | Append writes | pre-state content is an input; metadata preserved | content + fingerprint recorded when `O_TRUNC` clear (`linux.rs:2401`–`:2414`) | content guarded; mode/owner not | **E/G** O4+O5; keep the existing content guard |
| O13 | Rename / unlink / recreation | destination gets the source inode; directory destination is an error; recreated path has fresh inode | rename destination write `linux.rs:2655`–`:2661`, delete `:2647`; source is a normal read with fingerprint | destination type not recorded; source mode guarded through `FileMetadata` if a fingerprint was recorded (`guards:2085`–`:2095`) | **E**: destination class `Absent/Existing(non-directory)`; **G**: source metadata (existing), destination class (new); **R** for directory destinations |
| O14 | Multiple retained candidates | candidates may have been recorded under different umasks/prestates | newest-first validation of each candidate (`core:500`–`:610`) | each candidate's own guards decide | **G** per candidate; no selection change. A candidate recorded under another umask deopts; the matching one still hits |
| O15 | Legacy records lacking obligations | an old record cannot prove creation permission semantics | `artifact_version` check `cache:854`; no record-level gate | v2 artifacts accepted and replayed | **R + versioning**: `permission_obligations` field on the record (default 0) and artifact v3; candidates without them are skipped with a reason and retraced |
| O16 | Other inode metadata (xattrs, SELinux labels, file capabilities) | not reproduced by writing content + mode | not captured | not observed | **R**: out of scope for this patch; if a recorded output carries ACLs the case is refused (O8/O9). Other xattrs remain a documented limitation and are called out for the reviewer rather than silently widened |

## 4. Proposed corrective architecture

### 4.1 Capture (trace + effects)

Replace the current "class only for the compiler contract" model with a per-output creation
context captured by the tracer, independent of any contract:

```rust
// tracejit-effects
pub enum OutputPrestate {
    Absent,
    Existing { mode: u32, uid: u32, gid: u32 },   // mode carries 0o7777
}

pub struct OutputParentContext {
    pub dev: u64,
    pub ino: u64,
    pub gid: u32,
    pub setgid: bool,
    pub default_acl: bool,     // default ACL present at record time
}

pub struct OutputCreationRead {
    pub path: PathBuf,
    pub operation: OutputOperation,   // Created | TruncatedExisting | AppendedExisting | MetadataOnly | RenameDestination
    pub prestate: OutputPrestate,
    pub requested_mode: Option<u32>,  // open(2) mode argument / creat mode
    pub effective_mode: Option<u32>,  // final mode this creation produced
    pub open_flags: i32,
    pub umask: Option<u32>,           // effective umask at this syscall
    pub parent: Option<OutputParentContext>,
    pub access_acl: bool,
}
```

Capture points:

- `open_pending` gains the `mode` argument (`open`/`openat` arg 2, `openat2` `open_how.mode`,
  `creat` arg 1) and records a pre-state snapshot for **every** write-capable open, including
  `O_TRUNC` (`linux.rs:2399`); the snapshot is the first write to that path in the run.
- On successful creation (`O_CREAT`/`O_EXCL`/rename destination), the tracer `fstat`s the new
  inode and reads `/proc/<pid>/status` `Umask:` while the tracee is stopped. A missing `Umask:`
  field, an unreadable status file, or an ACL xattr makes the record ineligible (`Unknown`) rather
  than guessing.
- `umask()` remains an internal syscall, but its effect is captured per creation; if any cached
  creation's effective umask differs from the initial one, the record is refused (O2/O3), because
  replay cannot reproduce a dynamic umask change.
- `MetadataWrite` targets get their pre-state recorded too (type, mode, uid) for O10.

`reconstruct_dependencies` turns the first `OutputCreationRead` per output path into
`InputDependency::OutputCreation { .. }`; it does not enter the content dependency map, and it is
emitted even when the path was later deleted and recreated.

### 4.2 Guard

A **new guard variant** rather than new optional fields on `Guard::OutputPrestate`, so a binary
that predates this design fails closed when decoding a record instead of silently ignoring the new
obligation (`Guard` is an externally tagged serde enum; an unknown variant fails the whole
`CandidateBytes::decode`):

```rust
Guard::OutputCreation {
    path: PathBuf,
    expected: OutputCreationExpectation,
}
```

Validation algorithm, in order, all read-only (no destination mutation):

1. `lstat` the path. Compare the class (`Absent` vs `Existing`) and, when existing, type, mode
   (`0o7777`), uid and gid against the record. A mismatch is a guard failure.
2. If the recorded prestate is `Absent`: read the supervisor's current umask (the tracee inherits
   it; `umask(2)` is never called) and require it to equal the recorded umask; then check the
   parent context (dev, ino, gid, setgid, no default ACL) and that the destination has no access
   ACL.
3. If the recorded prestate is `Existing`: require no access ACL and that a write open would
   succeed with the current effective credentials (ACL-aware check via
   `faccessat2(AT_EACCESS, W_OK)`); the pre-mode equality from step 1 is what guarantees the fresh
   final mode.
4. For `MetadataOnly`: require the target exists with the recorded type/uid/mode-relevant fields
   so a fresh `chmod` would be legal.
5. Any inability to evaluate an obligation (missing `/proc` field, `ENOSYS` for `faccessat2`,
   unsupported ACL query) is a guard failure / refusal, never a pass.

The guard does **not** recompute the mode. Restoration still writes the recorded mode
(`cache:922`–`:947`); the guard establishes that a fresh execution would have produced it.

### 4.3 Identity and eligibility

- `RuntimeIdentity` already carries uid/euid/gid/egid; no lookup-key change is proposed, so
  existing records stay addressable and unrelated commands keep their hit rate.
- Supplementary-group changes and mid-run credential changes are not modelled: a trace containing
  an unclassified credential syscall stays `Unknown` (current behaviour) and an ACL-dependent
  state is refused by O8/O9.
- Unsupported states at record time: ACL present, umask unreadable, non-regular/aliased output,
  directory destination, `O_TMPFILE` outputs, an in-run umask change that reaches a cached
  creation. Each adds a typed reason and `DeterminismClass::Unknown`; the record is visible but
  never eligible.
- At reuse: a failed new guard deoptimises that candidate only and retraces, matching the current
  guard-failure path (`core:700`–`:760`); no fatal error, because re-execution can rewrite the
  output.

### 4.4 Serialization and compatibility

| Item | Change |
| --- | --- |
| `OutputArtifact` | `OUTPUT_ARTIFACT_VERSION` 2 → **3**; add `creation: Option<OutputCreationArtifact>` (`#[serde(default)]`) carrying the recorded prestate, operation, umask, parent context and ACL flags. `validate_artifact_shape` requires it for `OutputKind::File` in v3. |
| `StoredExecution` | add `permission_obligations: u8` with `#[serde(default)]` = 0. Core skips any candidate with `< 1` with the reason "record predates permission obligations; retracing". |
| Guards | new `Guard::OutputCreation` variant. Older binaries fail to decode the record (safe skip); newer binaries decode v2 records but the gate refuses them before validation. |
| SQLite | no schema change; JSON payload only. `CACHE_SCHEMA_VERSION` unchanged. |
| Migration | none. The first run of each existing command after upgrade retraces once and writes a v3 record; subsequent runs hit normally. The one-time cost is measured in Phase E. |
| Downgrade | old binary + new record → artifact version check refuses at `stage_output` (already `!=` based, `cache:854`), so it retraces rather than replaying without the obligation. |

### 4.5 Explicit refusal policy

Reuse is refused, with a recorded reason, when any of the following holds:

- the creation umask cannot be read or does not match the recorded one for an absent destination;
- the destination is (or was) a default/access ACL, a directory, a symlink, a special file or
  multi-linked;
- the trace contains a credential change, a dynamic umask change affecting a cached creation, an
  `openat2` resolve flag, or any syscall the tracer classifies as unknown;
- a record predates `permission_obligations = 1` or a v3 artifact;
- restoring the recorded metadata fails (chown/mode), which already deoptimises today.

## 5. Competing designs

| Design | Why not selected |
| --- | --- |
| **D1** Put umask in `ExecutionIdentity` / lookup key | Changes the lookup key for every command, making every existing record unreachable (a global one-time retrace), and deoptimises commands that never create files when the umask changes. It also still cannot see an existing destination's mode change (`FD-06`, `RESTORE-03`), so guards are needed anyway. Simpler only in appearance; narrower correctness. |
| **D2** Recompute the mode at restore under the current umask | Requires reading umask through `umask()` (process-global mutation and race), ignores ACL masking, setgid inheritance and existing-inode preservation, and violates the contract that restored files carry the recorded mode (§8). Rejected by the audit and by this design. |
| **D3** Drop `unix_mode` from the artifact and let the OS pick | Loses explicit `chmod`/`fchmod` results, changes the documented metadata replay, and would break existing metadata tests. Rejected. |
| **D4** Mode-only destination guard | Fixes `FD-06`/`RESTORE-03` but not `PROC-01/03/04/08` (absent destination, umask) and not parent/ACL/ownership inheritance. Insufficient alone. |
| **D5** Intercept at the filesystem layer (FUSE/seccomp user notification) | Broad architectural change, new privilege requirements and latency; far outside a focused permission correction. Rejected. |
| **Selected** | Per-output creation guard capturing umask, prestate and parent context; identity unchanged; new guard variant plus record/artifact version gate; ACL states refused. It is the narrowest mechanism that covers all seven counterexamples and the expanded matrix, preserves hit rates for unchanged states, and fails closed on unmodelled semantics. |

## 6. Preregistered regression and evaluation matrix

All corrected runs use the audit's `minimal_repro.py --expect sound` acceptance semantics: a
matching hit or a correct conservative execution is a pass; any permission or observation mismatch
is a failure. The original base must reproduce the tabulated divergences on a freshly built
binary. Two independent trials per case per implementation.

### 6.1 Mandatory cases (from the accepted audit)

| Case | Record-time pre-state | Reuse-time change | Original base (must reproduce) | Corrected expectation |
| --- | --- | --- | --- | --- |
| `PROC-01` | absent, umask `022` | absent, umask `077` | hit, `0644` vs fresh `0600` | umask guard fails → execute, `0600` (or a hit with `0600`) |
| `PROC-03` | absent, umask `022` | absent, umask `002` | hit, `0644` vs `0664` | execute, `0664` |
| `PROC-04` | absent, umask `077` | absent, umask `022` | hit, `0600` vs `0644` | execute, `0644` |
| `PROC-08` | append creates absent under `022`; warm deopts | deleted, umask `077`; cold candidate selected | hit, `0644` vs `0600`, 20/20 guards | cold candidate's umask guard fails → execute, `0600`; never reuse the warm record |
| `FD-06` | existing `0644`, truncating open | mode `0600` | hit, `0644` vs `0600` | pre-mode guard fails → execute, `0600` |
| `RESTORE-02` | existing `0600`, truncating open | deleted, umask `022` | hit, `0600` vs `0644` | prestate class mismatch → execute, `0644` |
| `RESTORE-03` | existing `0644` | mode `0755` | hit, `0644` vs `0755` | pre-mode guard fails → execute, `0755` |

### 6.2 Expanded coverage

| ID | Scenario | Expected corrected behaviour |
| --- | --- | --- |
| `R-UMASK-SAME` | absent destination, same umask and parent at reuse | **hit**, mode identical to fresh |
| `R-TRUNC-SAME` | existing `0644`, unchanged | **hit**, mode `0644` |
| `R-UMASK-RESTRICT` / `R-UMASK-PERMIT` | umask `022→077` / `077→022` on an absent destination | no hit; fresh mode `0600` / `0644` |
| `R-TRUNC-MODE` | existing destination mode changed (`0644→0600`, `0644→0755`) | no hit; fresh preserves the changed mode |
| `R-DELETE-RECREATE` | destination deleted between runs | no hit unless the record's prestate was absent and umask matches |
| `R-EXEC-BIT` | created executable `0755`; umask change to `077` | hit with `0755` unchanged; `0700` after the umask change |
| `R-SPECIAL-BITS` | existing `04755` truncating write; unchanged / changed to `0755` | hit `04755` / no hit, `0755` |
| `R-SETGID-PARENT` | absent creation in a setgid parent; setgid unchanged / cleared | hit with inherited GID / no hit, fresh GID |
| `R-DEFAULT-ACL` | parent with a default ACL (capability-gated) | refused: record ineligible or candidate deopt; **skip reported as skip, never as pass** |
| `R-ACCESS-ACL` | existing destination with an access ACL | refused; no hit |
| `R-CHMOD` | explicit `chmod 0600` after creation under two umasks | correct final mode; hit allowed only if the guard's obligations hold, otherwise execute |
| `R-CHMOD-TARGET` | metadata-write target deleted or replaced before reuse | no hit; fresh command's own error/state is observed |
| `R-APPEND` | `O_APPEND` on unchanged / changed content | hit with correct content; changed pre-state deopts through the content guard |
| `R-RENAME` | rename over an existing file, source mode unchanged / changed | hit / no hit, mode follows the source |
| `R-CANDIDATES` | two records of the same command under umask `022` and `077` | current `077` reuses only the `077` candidate; the other deopts; both remain stored |
| `R-LEGACY-ARTIFACT` | v2 artifact (no creation obligation) | refused once with a typed reason, retraced, v3 record hits on the next run |
| `R-LEGACY-RECORD` | record with `permission_obligations = 0` | skipped before guard validation; retrace |
| `R-READONLY` | destination becomes `0444` under a non-root user | no hit; restore/fresh both fail or both succeed consistently |
| `R-HARDLINK` | destination gains a second hard link | no hit (existing precondition already refuses) |

### 6.3 Acceptance gates for the later implementation

1. Zero supported-contract false hits across the seven mandatory cases; 14/14 corrected trials pass
   the sound acceptance check, with fresh-execution mode recorded per trial.
2. No unexplained core-observation divergence across the corrected campaign (same comparator and
   rebuild protocol as the audit).
3. Every planted mismatch still detected; positive-hit and forced-invalidation controls still
   meaningful (43/54 verified demonstrated invalidations at audit time; these must not regress).
4. Legacy records cannot bypass the obligation: `R-LEGACY-*` prove refusal and one retrace.
5. No guard, sandbox or classification invariant weakened; `cargo fmt`, clippy `-D warnings`, full
   workspace tests and `linux_integration` pass.
6. Evidence committed with source SHA, binary SHA-256, fixture hash, execution IDs, decisions,
   guard counts and observations.

## 7. Expected performance and eligibility consequences

No number here is measured yet; these are the hypotheses to evaluate after approval.

- **Hit path**: one extra `lstat` per file output (the restore precondition already stats the
  destination, so the design can later fuse the two, but correctness comes first), plus one read of
  `/proc/self/status` per guard pass only when an absent-destination creation obligation exists.
  No content reads, no rewrites.
- **Cold path**: one `fstat` and one `/proc/<pid>/status` read per creation-capable open, plus
  parent `lstat` for absent destinations. No additional ptrace stops beyond the existing
  syscall-exit handling.
- **Eligibility**: commands that create outputs under an unchanged umask keep their hits. Commands
  whose umask, destination mode or parent context changed retrace, which is the intended
  correctness cost. Commands with ACLs are refused. Existing records retrace once at upgrade.
- **Measurement plan**: same workload protocol and environment as the audit, base binary vs
  corrected binary; report hit eligibility, actual reuse frequency, guard-validation and restore
  latency, cold overhead, cumulative cost, and the list of workloads newly refused. Any regression
  is reported, not hidden by dropping workloads. A performance loss never justifies accepting an
  incorrect hit.

## 8. Open questions for the reviewer

1. **umask source.** `/proc/<pid>/status` `Umask:` (Linux ≥ 4.7, read while the tracee is stopped at
   syscall exit) avoids the `umask(2)` race. Is that the preferred source, or should a ptrace-level
   `SYS_umask` record be added as a cross-check? Both are proposed: read the field, and if a traced
   `umask()` call changed it since the previous creation, treat the record as dynamic-umask
   (refuse).
2. **ACL policy.** Refusing any ACL-bearing state (rather than capturing ACL digests and replaying
   them) is the conservative choice. Acceptable for the first correction?
3. **Existing-destination conservatism.** Requiring exact pre-mode equality even when an explicit
   `chmod` later fixes the mode deoptimises some reusable states. Keep the conservative rule for
   this patch, with a possible later refinement?
4. **Supplementary groups.** Not in the identity today. Is a `RuntimeIdentity` addition required in
   this patch, or is ACL refusal plus `faccessat2(AT_EACCESS)` sufficient for the supported subset?
5. **Xattrs / file capabilities.** Outside the current contract. Confirm they stay an explicitly
   documented limitation rather than being silently treated as satisfied.
6. **Root.** With `euid = 0`, DAC checks are bypassed; the mode/umask obligations still hold (root
   creation is also umask-masked). No special case is proposed beyond ACL refusal. Confirm.

## 9. Implementation plan after approval (no code now)

1. `tracejit-effects`: new `OutputCreationRead`, `OutputPrestate`, `OutputParentContext`,
   `OutputOperation`; `InputDependency::OutputCreation`; reconstruction from the first write.
2. `tracejit-trace`: capture open mode argument, pre-state for every write open, creation fstat and
   effective umask, parent context, ACL presence; type metadata-write pre-states.
3. `tracejit-guards`: `Guard::OutputCreation` plus validation algorithm and unit tests for each
   obligation (permission bits, special bits, umask, absence, parent setgid, ACL refusal, ACL-aware
   write check).
4. `tracejit-cache`: artifact v3 with `creation`, shape validation, version bump; no restore
   recomputation.
5. `tracejit-core`: eligibility reasons for unsupported states, `permission_obligations` gate,
   candidate-level deopt reasons.
6. Tests: the seven mandatory cases through `minimal_repro.py --expect sound` at two trials each,
   the expanded matrix, legacy-record tests, and the existing workspace suite unchanged.
7. Evidence and performance report per §7, committed with provenance.

This branch contains only this design document and a `PROJECT_STATE.md` note; no `crates/` file is
modified.

## 10. Reproduction of the design investigation

```bash
git switch fix/output-prestate-permission-soundness
git rev-parse HEAD                       # 2dd1272711e09fea79c8fa3d803bc32425c66acb at branch creation
rg -n "OutputPrestate" crates             # guard, effect, compiler-contract synthesis
rg -n "O_TRUNC" crates/tracejit-trace/src/linux.rs
rg -n "umask" crates/tracejit-{core,cache,guards,effects,trace}/src
rg -n "unix_mode|OUTPUT_ARTIFACT_VERSION" crates/tracejit-cache/src/lib.rs
git diff --stat main...HEAD              # docs only
```
