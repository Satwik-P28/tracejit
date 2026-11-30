# Restore transactions and certificate validation (Phase 7)

Two adversarial campaigns, both run through the real binary rather than through unit helpers, and
both of which found something the implementation had got wrong.

## 1. Restore fault matrix

`benchmarks/research/generations7/restore/fault_matrix.py` populates a record with the two-output
fixture (`a.txt` and `sub/b.txt`, the second in a subdirectory), confirms a clean hit, mutates
exactly one thing, runs a native oracle from an equivalent state, then runs TraceJIT and compares
exit code, stdout, stderr and both output files.

| case | expected | observed | verdict |
| --- | --- | --- | --- |
| control | hit, bytes equal oracle | `Reused` | pass |
| destination directory read-only | deoptimise, command runs | `Executed`, bytes correct | pass |
| destination replaced by an external hard link | refuse, retrace | `Ineligible`, bytes correct | pass |
| every CAS object truncated | digest failure, retrace | `Executed` (`cached object …`), bytes correct | pass |
| injected failure on first output | rollback, retrace | `Executed` (`output precondition failed`), bytes correct | pass |
| injected failure on second output | rollback of the first, retrace | `Executed`, bytes correct | pass |
| `SIGKILL` at `after-all-backups` | next run refuses, later run reuses | recovery `Executed`, later `Reused` | pass |

**VERIFIED FACT** (`benchmarks/results/generations7/restore-faults.json`).

### The defect this found

The read-only-destination case initially did **not** deoptimise: the command aborted with

```
tracejit: cache I/O failed at <dir>/sub: Permission denied (os error 13) ... .tmpXXXX
```

exit 1 and no output at all. The apply-time precondition checked *creating a missing output*, and
the workaround is subtle: when the output already exists, replacing it needs no write permission on
the directory, so the precondition passed, and the failure appeared later when staging tried to
create its temporary entry in that directory. The hit path treats `OutputPrecondition` as
"retrace" and every other `CacheError` as "give up", so the command never ran.

The repair has three parts:

1. `stage_output` proves create permission for **every** output before creating the temporary, not
   only for one that is absent.
2. A staging temporary that cannot be created is mapped to `CacheError::OutputPrecondition` with the
   directory and cause, so the caller retraces instead of aborting.
3. A regression test,
   `replacing_an_existing_output_in_a_read_only_directory_is_a_precondition`, captures a record
   while the output exists, chmods the directory to 0555, and asserts the precondition — then
   asserts the same record restores once the permission returns.

This is the kind of defect a fault matrix exists to find: it is invisible to the happy path, it
destroys the user's command rather than degrading, and it is not a correctness violation of the
cache payload but of the failure contract around it.

### Not covered

- **Real ENOSPC**: no small loopback filesystem can be mounted without privileges here, so "disk
  full" is only exercised as an injected error.
- **Power-loss durability**: `SIGKILL` at a named point tests process-interruption safety, not
  whether a rename is durable across a power cut. Those are different properties and this round does
  not claim the second.
- **ACL, capability and user-namespace branches**: no `setfacl`, `CapEff=0`, and no second uid, so
  these three branches of the precondition are **UNAVAILABLE EVIDENCE**.

## 2. Certificate mutations

`benchmarks/research/generations7/certificate/mutate.py` issues a real certificate with
`tracejit certify`, verifies it, then corrupts one field at a time and re-verifies with the
standalone `verify-certificate` command.

| mutation class | detected |
| --- | --- |
| unknown schema string | yes |
| contract version bumped | yes |
| tier claims `T3` without the enforcement evidence | yes (decode) |
| tier claims `T2` with no audited contract id | yes (decode) |
| observation model forced to `strict` | yes (decode) |
| assumptions list emptied | yes |
| claim strength inflated to `FullEquivalenceProof` | yes |
| stdout content identity replaced | yes (after repair) |
| a guard marked `passed=false` under a `Reused` decision | yes |
| `execution_id` emptied | yes |
| guard report `checked`/`passed` inconsistent | yes |
| an output CAS reference removed | yes (after repair) |
| required field deleted | yes (decode) |

13 / 13 rejected. **VERIFIED FACT** (`benchmarks/results/generations7/certificate-mutations.json`).

### The two gaps it found

The first checker accepted two mutations:

1. **Identity swap.** It checked that the stdout digest appeared *somewhere* in `cas_objects`. The
   stderr digest is also there, so replacing one with the other passed. Fixed by requiring the
   object with role `Stdout` to carry the stdout identity (and likewise for stderr).
2. **Reference deletion.** It checked only stdout/stderr presence, so deleting an output's CAS
   object passed. Fixed by requiring, for every recorded output with content, an `OutputFile`
   object with that digest **and that path**.

Both repairs are in `crates/tracejit-core/src/certificate.rs`. A third change makes an undecodable
certificate a reported rejection with a reason instead of a silent CLI failure — otherwise the
strongest mutations (bad schema, missing field) looked like "no opinion".

### The limitation that remains

A certificate is the tracer's own testimony. The checker proves that the record is internally
consistent, bound to a known contract version and tier, and that its referenced objects agree with
its claims. It cannot prove that the tracer observed every dependency of the original execution; a
record that omits a dependency is still self-consistent. That limitation is why the tier/observation
model exists: the checker validates the *claim*, and the contract states what the claim covers.

## Reproduction

```bash
cargo build --release -p tracejit-cli
python3 benchmarks/research/generations7/restore/fault_matrix.py
python3 benchmarks/research/generations7/certificate/mutate.py
```
