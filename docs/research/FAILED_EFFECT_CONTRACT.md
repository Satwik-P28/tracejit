# Failed-effect contract: discretionary denial of `open`

Status: implemented in `tracejit-trace`, `tracejit-effects`, `tracejit-guards`. Supersedes the
blanket refusal "failed filesystem effect is not guardable" for exactly one class.

## The problem

A failed syscall is an observation. Before this contract, every failed `open`/`stat`/`chdir`/
`unlink` produced `Effect::Unknown`, which makes the whole execution `UNKNOWN` and ineligible. That
is correct but coarse: CPython's bytecode-cache writer probes `/usr/lib/python3.12/**/__pycache__`,
cannot write there, and falls back to interpreting source. Those 22 directories produced 44
refusals and were the largest single block in the census.

An `errno` is not an explanation. Reproducing the failure means proving that the *reason* still
holds at replay. The obvious shortcut — call `open` again and check that it still fails — is
rejected: the probe can create the file, change an `atime`, trigger an audit record, or race a
concurrent writer and then report the observation it caused. The contract therefore admits only
failures that follow from state it can re-read without performing the operation.

## Admitted class

Two shapes, both ordinary discretionary access control:

**`DenialBasis::ParentDirectory`** — the target is absent and its parent directory's mode bits give
the process neither write **nor** search permission. Creating an entry needs both.

**`DenialBasis::TargetObject`** — the target exists as a regular file whose mode bits deny the
access requested (`read` for a read-only open, `write` for anything with
`O_WRONLY|O_RDWR|O_CREAT|O_TRUNC`).

Both are recorded only when every precondition below holds at record time. Anything else stays
`UNKNOWN`.

## Sufficiency argument

The record claims *"this call fails"*, not *"this call failed because of DAC"*. Sufficiency is what
makes that claim safe:

1. **An ACL can only replace the mode bits.** The kernel evaluates `system.posix_acl_access` before
   the mode bits. The record requires that attribute to be absent, so the mode bits are the whole
   discretionary answer. Re-checked at replay: a present or unreadable ACL refuses.
2. **A capability can bypass the mode bits.** `CAP_DAC_OVERRIDE`/`CAP_DAC_READ_SEARCH` would make
   the call succeed. Admission requires an empty `CapEff` and replay re-reads it; a non-empty set
   refuses the record. The credential digest (uid/gid/groups/`Cap*` from `/proc/<pid>/status`) is
   pinned too, so a replay under different identities refuses rather than trusting the coincidence.
3. **Everything else can only add failures.** A read-only mount, an immutable inode (`chattr +i`), a
   Landlock ruleset, a seccomp filter, a POSIX ACL that is more restrictive than the mode bits, a
   missing ancestor: each is an independent reason the call can fail. None of them can make a denied
   create succeed. So a satisfied predicate is sufficient, and the replay does not need to know
   which additional mechanism is present.
4. **The path still resolves to the same object.** The parent directory's permission identity
   (device, inode, mode, uid, gid) must match the record exactly, so a replaced directory or a
   different resolution target is detected. For `TargetObject`, the target's permission identity
   must match as well.
5. **The absence is still an absence.** For `ParentDirectory`, `lstat` of the target must fail with
   `ENOENT` at replay. A target that appeared is a withdrawal — unless it appeared *and* is itself
   unwritable, in which case the next execution records that shape instead.

The predicate is derived by one function (`tracejit-trace::denial::derive`) and re-derived by one
function (`tracejit_guards::Guard::FailedOpen::validate`), both using the same pure permission
helper in `tracejit-effects` (`dac_permission_bits`, `dac_denies_create`, `dac_denies_read`,
`dac_denies_write`). A record cannot be admitted under one rule and validated under another.

## Recorded state

```text
FailedOpenRead {
    path, parent, flags, errno,
    basis: ParentDirectory | TargetObject,
    parent_fingerprint: FileFingerprint,
    target_fingerprint: Option<FileFingerprint>,
    credential: Option<Hash>,
}
```

`errno` is retained for the audit trail and must be `EACCES` or `EPERM`; `EROFS` is refused because
a read-only mount can explain a failure whose mode bits do *not* deny, and the sufficiency argument
would not cover it.

## Replay validation

| check | failure |
| --- | --- |
| credential digest equals the record | refuse: "denied-open credentials changed" |
| `CapEff == 0` | refuse: a capability could override the denial |
| parent permission identity equals the record | refuse: different object or permissions |
| parent has no access ACL (`lgetxattr` → `ENODATA`/`ENOTSUP`) | refuse: mode bits no longer decide |
| `ParentDirectory`: target still `ENOENT` | refuse: the target appeared |
| `ParentDirectory`: mode bits still deny create | refuse: the create is permitted now |
| `TargetObject`: target identity equals the record | refuse: different object or permissions |
| `TargetObject`: no access ACL on the target | refuse |
| `TargetObject`: the relevant mode bit still denies | refuse |

Every refusal is a deoptimization: the command runs natively, and the previous record is not served.

## Identity

The guard compares `denial_identity()`: `(device, inode, mode, uid, gid, changed_ns)`.

Phase 6 added the inode change time after the audit found a **reused record for a replaced
directory**: removing a directory and recreating it in the same place is routinely handed the freed
inode number back, and a same-mode same-owner replacement matched `(device, inode, mode, uid, gid)`
exactly. The observable errno happened to agree in that case; the *proof obligation* did not hold,
which is the defect. The change time is fresh for a new inode and moves on any chmod, chown, write
or link-count change, so the replaced case now deoptimizes.

Residual assumption, stated rather than hidden: an object created in the same coarse clock tick
that also wins the inode-recycle race is still indistinguishable. `statx` generation numbers are
not exposed by this kernel. The repair raises the attack cost; it does not prove identity.

Timestamps other than `changed_ns` are still excluded, deliberately. Creating a sibling file moves
a directory's `mtime` and `atime` without changing whether an entry may be created, and a file's
`mtime` changing does not change its permission answer; including them would refuse records for
changes that cannot alter the denial. `changed_ns` is included precisely because it is the one
timestamp an object cannot acquire a *new* inode without.

## Test matrix

Executed (all pass):

| property | test |
| --- | --- |
| certified and reused under an unchanged denial | `a_denied_create_is_certified_and_reused` (integration) |
| withdrawn when the parent becomes writable | `a_denied_create_withdraws_when_the_directory_becomes_writable` (integration) + adversarial sequence in `semantic-ab.json` |
| refused when the target appears | `a_denied_create_guard_refuses_when_the_target_appears` (guard unit) |
| refused under unbound/different credentials | `a_denied_create_guard_refuses_under_different_credentials` (guard unit) |
| refuses a directory recreated in place (same mode, recycled inode) | audit case `parent_replaced` in `benchmarks/results/generations6/failed-open-audit.json`, and the ctime field of `denial_identity` |
| unrestorable output deoptimizes instead of aborting | `restoration_refuses_a_directory_that_no_longer_permits_creating` (cache unit) + integration step 4 |

Not executed on this host, and therefore not claimed: ACL added between record and replay
(`setfacl` unavailable), capability grant (no privilege to change `CapEff`), user-namespace mapping
change (no `CAP_SYS_ADMIN`), Landlock/seccomp-generated `EACCES` (would be refused, since DAC does
not deny; untested end to end), read-only remount of the parent's filesystem (no mount privilege).

## Limits

* A denial caused *only* by a policy mechanism (Landlock, seccomp, LSM) is not admitted: the DAC
  predicate does not hold, so the class remains `UNKNOWN`. That is intentional — the contract does
  not guess.
* A parent directory that exists but cannot be `lstat`ed (an unsearchable ancestor) is refused;
  the derivation fails closed.
* The contract says nothing about the *reason* the program called `open`. A program that would
  create the file under a different credential set is out of scope: the credential digest pins it.
