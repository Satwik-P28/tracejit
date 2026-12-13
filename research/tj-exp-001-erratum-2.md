# TJ-EXP-001 erratum 2: the live-record audit rule

Status: erratum. It corrects the audit rule in `research/tj-exp-001-protocol.md`.
The frozen protocol is not edited.

## Source status

The three records this erratum was asked to build on are not in the repository:

- `research/tj-exp-001-protocol.md`
- `research/tj-exp-001-reuse-audits.md` (head `47f9d38538e9c38d292f21551bfb5abf3c7e1db1`)
- `research/tj-exp-002-live-session.md` (head `231580313b52d62623b32391ce35f8f3043fccc2`)

I fetched every remote head and searched every local ref. No path matching `*tj-exp*`
exists in any commit. `git cat-file` reports both head commits as missing objects. The
branch `research/tj-h1-001-soundness` does not exist on the remote.

So this document cannot quote the frozen rule verbatim, and cannot name the earlier zero
by its record. It does the rest of the erratum against the code, which is present. The
restatement below is not a quotation.

## The defect

The rule requires a live record to reproduce fields that identify the recording run. Two
guard kinds carry the recording run's pid and start time. One of them also carries a
created inode. A second run has a different pid, a different start time, and a different
inode for a file it creates. So the rule can never find an opportunity on a live record.

## The rule as written

Unavailable. See Source status. The admission rule the code enforces is:

- a hit requires exact lookup-key equality: `cache.find_candidates(lookup_key)`
  (`crates/tracejit-core/src/lib.rs:420`), SQL `WHERE lookup_key = ?1`
  (`crates/tracejit-cache/src/lib.rs:601`-`:620`);
- then every guard must pass: `validate_all(&candidate.guards, ...)`
  (`crates/tracejit-core/src/lib.rs:684`), and no output is restored before that
  (`:706`);
- `compile_guards` (`crates/tracejit-guards/src/lib.rs:2233`) emits the two kinds below.

## The two guard kinds and their fields

1. `Guard::Permission { id: ObligationId, expected: PermissionExpectation }`
   (`crates/tracejit-guards/src/lib.rs:103`-`:106`).
   `ObligationId` carries `process: ProcessIdentity`
   (`crates/tracejit-effects/src/permission.rs:561`). `ProcessIdentity` is
   `{ pid: u32, start_time: u64 }` (`crates/tracejit-effects/src/permission.rs:23`-`:26`).
   `ObligationId.lifetime` may be `LifetimeId::Created { sequence }`
   (`crates/tracejit-effects/src/permission.rs:37`-`:40`).
   `PermissionExpectation::Creation` carries `produced: PathState::Regular { dev, ino, ... }`
   (`crates/tracejit-effects/src/permission.rs:426`-`:450`): the inode the recording run
   created.

2. `Guard::ProcessUmask { expectations, changes, creations }`
   (`crates/tracejit-guards/src/lib.rs:109`-`:113`).
   All three element types carry `process: ProcessIdentity`:
   `UmaskExpectation` (`crates/tracejit-guards/src/permission.rs:56`-`:61`),
   `UmaskChangeRecord` (`:63`-`:68`), `UmaskCreation` (`:71`-`:76`).
   `UmaskExpectation.parent` is also a `ProcessIdentity`.

## Restated rule

A live record satisfies the audit rule when every guard's observable payload matches the
live state, and the guard's occurrence identity is treated as provenance, not as a value
the second run must reproduce. Concretely:

- compare the `PermissionExpectation` fields that validation compares: parent context,
  destination class, produced class, access mode, credential digest
  (`crates/tracejit-guards/src/permission.rs:539`-`:680`);
- do not require `ObligationId.process.pid`, `ObligationId.process.start_time`, or
  `LifetimeId::Created` to reappear;
- for `ProcessUmask`, replay the mask chain from the live initial mask and compare masks
  and sequences, not pids (`crates/tracejit-guards/src/permission.rs:875`-`:1015`);
- for `PathState`, compare with `same_permissions`, which excludes inode and device
  (`crates/tracejit-effects/src/permission.rs:255`-`:259`).

## Why this is faithful, not a loosening

The restatement compares exactly the fields that `validate_permission` compares. It adds
no exemption. `validate_permission` never reads `id.process` to compare it with the live
pid; it uses `id.lifetime` only to decide whether the path is owned by the execution
(`crates/tracejit-guards/src/permission.rs:548`). `same_permissions` already
excludes inode and device, and says why: a recreated path is a different inode with the
same permissions (`crates/tracejit-effects/src/permission.rs:255`-`:259`). So the
restated rule accepts a live record only when the real guard pass would also accept it. A
rule that demanded pid equality would be stricter than the code, and would reject every
live record.

## Which zero it invalidates

- Invalidated: any zero that the old rule produced by requiring the recording run's pid,
  start time, or created inode to reappear on a live record. Such a zero measures the
  rule, not the system.
- Not invalidated: a zero produced by a guard that compares a re-observable field and
  fails, such as a changed file hash, a changed environment value, or a changed working
  directory. Those failures are real, and the restated rule still reports them.

The specific record cannot be named here because it is absent (see Source status).
