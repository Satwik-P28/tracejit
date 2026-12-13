# TJ-EXP-001 erratum 2: the live-record audit rule

Status: erratum. It corrects the audit rule in `research/tj-exp-001-protocol.md`.
The frozen protocol is not edited.

## Source

The rule and the zero are now cited directly from the record:

- `research/tj-exp-001-protocol.md`, branch `research/tj-exp-001-reuse-audits`,
  head `47f9d38538e9c38d292f21551bfb5abf3c7e1db1` (§3).
- `research/tj-exp-001-reuse-audits.md`, same head (§0, §2.2, §2.3).

The rule as written, quoted verbatim from §3:

> **Pair rule.** Within one group, for every unordered pair of distinct records `(r, s)`:
>
> 1. `fixed(r)` and `fixed(s)` must be equal as multisets of canonical entries. If they differ, the pair
>    is not an opportunity: the difference is one H1 would not convert.
> 2. `demotable(r)` and `demotable(s)` must differ. If they are equal too, the records are duplicates of
>    the same reuse state and are not an opportunity.
> 3. The pair must differ in at least one demotable entry. This is implied by (1)+(2)+record inequality
>    and is checked explicitly.

and the set it fixes, also verbatim:

> **Demotable kinds** = `EnvironmentValue`, `WorkingDirectory`, `RuntimeIdentity`, `FilesystemContext`
> (A2 spells the last one `filesystem statistics <path>`). Everything else is **fixed**.

The zero it produced: H1 is **killed**, with a conversion-opportunity count of **0 over 16
committed records**, 6 groups, 30 same-group pairs, and **0 pairs with equal fixed guards**
(`research/tj-exp-001-reuse-audits.md` §0 and §2.2).

## The defect

Rule 1 requires the whole fixed multiset to be equal. Two guard kinds in that multiset carry
the recording run's pid and start time, and one of them carries a created inode. A second run
has a different pid, a different start time, and a different inode for a file it creates. So
rule 1 can never hold for two live records of the same command, and the rule can never find
an opportunity on a live record.

## The two guard kinds and their fields

1. `Guard::Permission { id: ObligationId, expected: PermissionExpectation }`
   (`crates/tracejit-guards/src/lib.rs:103`-`:106`).
   `ObligationId` carries `process: ProcessIdentity`
   (`crates/tracejit-effects/src/permission.rs:561`). `ProcessIdentity` is
   `{ pid: u32, start_time: u64 }` (`crates/tracejit-effects/src/permission.rs:23`-`:26`).
   `PermissionExpectation::Creation` carries `produced: PathState::Regular { dev, ino, ... }`
   (`crates/tracejit-effects/src/permission.rs:426`-`:450`): the inode the recording run
   created. `transition.final_state` carries the same fields.

2. `Guard::ProcessUmask { expectations, changes, creations }`
   (`crates/tracejit-guards/src/lib.rs:109`-`:113`).
   All three element types carry `process: ProcessIdentity`:
   `UmaskExpectation` (`crates/tracejit-guards/src/permission.rs:56`-`:61`),
   `UmaskChangeRecord` (`:63`-`:68`), `UmaskCreation` (`:71`-`:76`).
   `UmaskExpectation.parent` is also a `ProcessIdentity`.

## Restated rule

A live record satisfies the audit rule when every fixed guard's observable payload matches the
live state, and the guard's occurrence identity is treated as provenance, not as a value the
second run must reproduce. Concretely:

- compare the `PermissionExpectation` fields that validation compares: parent context,
  destination class, produced class, access mode, credential digest
  (`crates/tracejit-guards/src/permission.rs:539`-`:680`);
- do not require `ObligationId.process.pid` or `ObligationId.process.start_time` to reappear;
- do not require the created inode to reappear: compare `PathState` with `same_permissions`,
  which excludes `dev` and `ino` (`crates/tracejit-effects/src/permission.rs:255`-`:259`);
- keep `effect_sequence`, `operation`, `path` and `LifetimeId::Created { sequence }`: they are
  derived from the trace's own order and are reproducible;
- for `ProcessUmask`, replay the mask chain from the live initial mask and compare masks and
  sequences, not pids (`crates/tracejit-guards/src/permission.rs:875`-`:1015`).

## Why this is faithful, not a loosening

The restatement compares exactly the fields that `validate_permission` compares. It adds no
exemption. `validate_permission` never reads `id.process` to compare it with the live pid; it
uses `id.lifetime` only to decide whether the path is owned by the execution
(`crates/tracejit-guards/src/permission.rs:548`). `same_permissions` already excludes inode and
device, and says why: a recreated path is a different inode with the same permissions
(`crates/tracejit-effects/src/permission.rs:255`-`:259`). So the restated rule accepts a live
record only when the real guard pass would also accept it. A rule that demanded pid equality
would be stricter than the code, and would reject every live record.

## Which zero it invalidates

- **Not invalidated: the recorded H1 zero.** That zero is explained by `FileMetadata` (30
  pairs) and `FileHash` (18 pairs), not by pid, start time, or a created inode
  (`research/tj-exp-001-reuse-audits.md` §2.3). The committed corpus is A1 (one record) and
  A2 (15 explain dumps from an older harness), so the defect above is not what produced the
  zero. The kill stands for that corpus.
- **Invalidated: a zero of the class this rule would produce on a live session.** If a live
  audit reports 0 because the only fixed differences are `ObligationId.process` or a created
  inode, that zero measures the rule, not the system. No such zero exists in the record.

## Where the quoted rule differs from the code reconstruction

1. The quoted rule compares whole canonical guard entries. My first reconstruction compared
   only the fields `validate_permission` reads. The quoted rule is stricter: it also requires
   `effect_sequence`, `operation`, `path` and `lifetime` to match. Those are reproducible, so
   the restatement now keeps them.
2. My first draft named `LifetimeId::Created` as the created inode. That is wrong.
   `LifetimeId::Created { sequence }` is a sequence and is reproducible. The created inode is
   `PathState::Regular.dev` and `.ino` inside `PermissionExpectation::Creation.produced`
   (`crates/tracejit-effects/src/permission.rs:426`-`:450`). The restatement now says so.
