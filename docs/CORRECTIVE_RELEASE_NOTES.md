# Corrective release: v0.3.0-beta.1 replayed results it could not justify

## Affected versions

| version | how established | result |
|---|---|---|
| `v0.3.0-beta.1` (`9f07f7b`) | built from the tag, binary SHA-256 `5af3330c…`, three ordinary invocations per fixture | affected: `RDTSC`, `AT_RANDOM` and observed-address fixtures are Executed then Reused with the first run's bytes |
| `v0.2.0-beta.1` | built from the tag, binary SHA-256 `4572b6a6…`, same script | affected on all three fixtures |
| `v0.1.0`, `v0.1.1` | source inspection only: both call `run` with no admission or reuse selector, and the cache crate contains the `Reused` decision | **not tested.** Source evidence of exposure, not a measured result |

## The issue

`tracejit run` admitted a workload and stored a record, then served that record on a later
invocation, for workloads whose behaviour depends on inputs the tracer cannot observe: the timestamp
counter, the auxiliary-vector `AT_RANDOM` bytes, and observed code addresses. Two ordinary
invocations are enough: the second one can print the first one's value.

The tool reported `Reused`, and the guards it did check all passed. The guard set was simply
incomplete for these programs, and the default policy paid for a trace and served the record anyway.

This is a correctness issue, not a security vulnerability: it does not cross a privilege boundary
and it does not expose data to another user. It produces wrong output for the same user's workload.

## What this patch changes

- `--admission` defaults to `never`. An ordinary invocation runs the command natively: no trace, no
  record, no replay. Its stdout, stderr and exit status are exactly native execution's.
- An ordinary invocation opens no cache at all. A cache root that cannot be created, is read-only,
  is occupied by a regular file, holds a corrupt database, or contains entries TraceJIT did not
  write can no longer abort a run that would never read it.
- A reused result now states what it establishes: `reuse conditional (assumes syscall-mediated
  observations; not certified)`, or `reuse certified` for a `PROVEN` record. `--json` carries the
  same statement as `reuse_assumption`.
- `TRACEJIT_ADMISSION` states the same policy when no flag is present (for harnesses).
- An explicit `--admission` always wins over the environment, in both directions.
- An unparseable policy value is refused before the command runs.
- The cache schema is unchanged, so existing caches keep working.

## What this patch does not change

- It does not make conditional reuse sound. `--admission always` restores the previous behaviour,
  including this exposure.
- It does not detect hidden nondeterminism at replay time.
- It does not invalidate existing records (see `CACHE_MIGRATION.md`).
- It does not change the restore path: restoration is still not multi-file atomic and not
  power-loss durable.

## Migration

1. Upgrade. Ordinary invocations stop replaying immediately.
2. Clear the cache once if it was populated by a previous version:
   `tracejit cache clear`.
3. If you relied on reuse, opt in deliberately:
   `tracejit run --admission always -- <command>`, and treat the result as conditional.
4. Verify: two ordinary invocations must report `Skipped` and must not repeat each other's bytes.

## Known remaining limitations

Hidden nondeterminism in general is unsolved; the engine avoids the known cases by refusing, not by
detecting them. Reuse stays opt-in, reads remain conditional on the caller's syscall-mediated
assumption, and only Linux x86_64 is supported. Hosted CI was not run for this branch; the gates are
local.
