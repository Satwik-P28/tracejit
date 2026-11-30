# Failed-open soundness audit

Adversarial audit of the Phase 5 denial contract. Every case below was executed against the
product binary (sha256 `0b793444…`), not reasoned about. Raw data:
`benchmarks/results/generations6/failed-open-audit.json`.

## The two claims, separated

The contract only needs the first:

* **C1 (admitted):** a sufficient discretionary denial predicate proves the operation *fails*.
* **C2 (not admitted, and not claimed):** the predicate determines the *complete* observable
  behaviour of the failed operation.

The observable a program can branch on is the returned `errno` (a failed `open` has no other
side effect: nothing is created, the descriptor table is unchanged). So the audit asks a narrower
question than C2: **can the errno differ while the predicate still holds?**

## Method

1. Build the recorded state, populate a fresh cache, and **confirm the second run is `Reused`**.
   A case whose record cannot be reused is reported as unavailable, never as a pass.
2. Mutate the tree **in place**. An earlier version of this harness rebuilt the tree between
   record and check, which changes the parent's inode and therefore invalidated every record: it
   measured nothing and reported "no incorrect hits". That version is why the check in step 1 is
   mandatory and why this document reports the number of confirmed hits.
3. Run the native oracle, undo anything the oracle created (only what was absent before it ran),
   then run TraceJIT from the same state and compare stdout bytes and exit status.

## Results — EMPIRICAL FINDING

| case | record | variant decision | native / tracejit | verdict |
| --- | --- | --- | --- | --- |
| unchanged | Reused | Reused | `errno 13` / `errno 13` | ok |
| parent becomes writable | Reused | Deoptimized | `ok fd 3` / `ok fd 3` | ok |
| ancestor becomes unsearchable | Reused | Deoptimized | `errno 13` / `errno 13` | ok |
| ancestor removed | Reused | Deoptimized | `errno 2` / `errno 2` | ok |
| parent removed | Reused | Deoptimized | `errno 2` / `errno 2` | ok |
| parent replaced by a file | Reused | Deoptimized | `errno 20` / `errno 20` | ok |
| parent replaced by a same-mode directory | Reused | Deoptimized (after repair) | `errno 13` / `errno 13` | ok |
| parent path replaced by a symlink | Reused | Deoptimized | `errno 13` / `errno 13` | ok |
| target-object record, unchanged | Reused | Reused | `errno 13` / `errno 13` | ok |
| target-object record, target removed | Reused | Deoptimized | `ok fd 3` / `ok fd 3` | ok |
| target-object record, target chmod 0666 | Reused | Deoptimized | `ok fd 3` / `ok fd 3` | ok |
| target-object record, target replaced | Reused | Deoptimized | `errno 13` / `errno 13` | ok |
| target-object record, hardlinked to a writable file | Reused | Deoptimized | `errno 13` / `errno 13` | ok |
| parent-denied with an unwritable target present | Reused | Reused | `errno 13` / `errno 13` | ok |

Confirmed hits: 3. Incorrect hits: **0**. Observable disagreements: **0**. Records unavailable: 0.

## The defect that was found — VERIFIED FACT

`parent replaced by a same-mode directory` was **`Reused`** before this audit's repair. The guard
compared `permission_identity() = (device, inode, mode, uid, gid)`; removing a directory and
recreating it in the same place is routinely handed the freed inode number back, and the recreated
directory had the same mode and owner, so the tuple matched.

The native errno in that case was still 13, so no wrong output was produced. The defect is in the
*proof obligation*, not in this observable: the guard asserted "the same object" and established
"an object with the same numbers". Any future change that makes these diverge — a different object
with the recycled inode and a different answer — would have been an incorrect hit.

**Repair.** `FileFingerprint::denial_identity()` adds the inode change time to the compared tuple
for both the parent and the target. A new inode has a fresh change time; the same inode that was
chmod-ed, chown-ed, written or re-linked also moves. The audit case now deoptimizes.

Residual assumption, stated rather than hidden: two objects created in the same coarse timestamp
tick can still share `(device, inode, ctime)` only if the filesystem also recycles the inode within
that tick. The repair raises the cost of the attack from "trivial" to "requires winning an inode
recycle race inside one clock tick"; it does not prove identity. `statx` generation numbers are
not exposed by this kernel.

**Consequence for Phase 5 evidence.** The Phase 5 adversarial sequence
(`benchmarks/results/generations5/semantic-ab.json`) never replaced a directory, so its numbers are
not invalidated, but its claim "the parent identity is compared exactly" was too strong and is
corrected by `FAILED_EFFECT_CONTRACT.md` §"Identity".

## Error-precedence analysis — analysis, not measurement

Which `errno` differences remain possible while the predicate holds:

| source | ordering vs the DAC check | reachable here? |
| --- | --- | --- |
| `EMFILE` / `ENFILE` | fd allocation happens **before** path resolution in `do_syscall_openat` | no: the replayed process performs the same allocations, and no record was made under exhaustion |
| `ENOMEM` | allocation failures | no: not reproducible without inducing memory pressure, and the replay path does not repeat them |
| `EROFS` | after `inode_permission`, so DAC `EACCES` wins | no: read-only remount needs privilege |
| `EEXIST` (`O_EXCL`), `EISDIR`, `ENOTDIR` | require the target to exist or change type | no: those states are refused by the guard before the record is served |
| `ELOOP` | resolution of a symlink component | no: requires a symlink final component, which `derive` refuses as "not a regular file" |
| `EPERM` from a policy module | `security_inode_permission` runs **after** DAC; immutable inodes are checked in the filesystem's create hook, also after | no: needs a policy or attribute this host cannot change |

The one ordering that genuinely precedes permission checking is descriptor-table exhaustion. It is
not reachable through replay because the process's own allocations are reproduced; it *would* be
reachable if an external process exhausted the system-wide file table between the two runs, which
no per-process guard can detect. That is stated as a boundary of the contract, not as a solved
problem.

## What is refused rather than admitted

* A final-component symlink (`open("link", O_CREAT)` where `link` is a symlink): `derive` refuses
  because the target is not a regular file. The native behaviour depends on where the link points;
  the contract does not attempt it.
* Any `errno` other than `EACCES`/`EPERM`.
* `EPERM` not explained by mode bits (for instance an immutable file with mode 0666).
* A parent whose extended attributes cannot be read, so an ACL cannot be excluded.

## Not tested — UNAVAILABLE EVIDENCE

ACL insertion between record and replay (`setfacl` absent), capability grant (`CapEff` cannot be
changed), user-namespace remapping, a read-only remount, and a second-uid writer creating the
target inside a write-denied directory. Each is asserted by construction in the guard; none was
executed, and none is reported as passing.

## Verdict

H1: **SUPPORTED** for the admitted domain, with the domain now narrowed by the ctime comparison and
by an explicit statement of the exhaustion-ordering boundary. One proof-obligation defect found and
repaired; zero incorrect hits observed.
