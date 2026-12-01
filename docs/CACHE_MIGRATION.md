# Cache migration for the corrective release

Three different things are easy to conflate. This patch does the first only.

## 1. Preventing default unsafe replay (this patch)

`--admission` defaults to `never`, so an ordinary invocation does not consult an existing record. A
legacy record cannot produce a wrong result on an ordinary invocation because no ordinary invocation
reads it.

Observed behaviour on this branch: an ordinary invocation does not open the cache at all. It does
not trace, store a record, replay, or write an admission-cost row. A cache root that is missing,
read-only, occupied by a regular file, corrupt, or holds entries the cache crate did not create
therefore cannot affect an ordinary run — and the default path stops paying a SQLite open for a
decision the policy already made.

Consequence: `tracejit cache stats` after only ordinary invocations reports an untouched or absent
store. That is expected, not a failure to record.

## 2. Invalidating legacy records (not done)

The schema is deliberately unchanged. Bumping it would delete every record the user has, including
the correct ones, and would make an experiment cache and a production cache incompatible for no
correctness gain — the default already refuses to read them.

Consequence: a record written by `v0.3.0-beta.1` remains readable and remains exactly as unsafe as it
was, if a caller explicitly re-enables admission.

## 3. Establishing sound reuse (not done, and not claimed)

No version of this engine detects every hidden input. Conditional reuse is a caller's declared
assumption, not a verified property.

## Recommended procedure

```bash
# 1. Stop consuming old records.
tracejit cache clear

# 2. Confirm the corrective default is in effect: this must print SKIP and the run must not repeat
#    a previous invocation's bytes.
tracejit run -- /bin/echo hello
tracejit run -- /bin/echo hello

# 3. Opt in only where the workload is understood.
tracejit run --admission always -- ./my-deterministic-tool args
```

## If you must keep an old cache

Do not. The records are cheap to regenerate, and a cache populated before this patch contains
records whose guard sets were built by the same classifier that missed `RDTSC`, `AT_RANDOM` and
address observations. Regenerating them under the corrective default costs one trace per workload and
removes the question.

## Harness note

Scripts that exercise reuse must now state the policy, for example:

```bash
export TRACEJIT_ADMISSION=always
```

An explicit `--admission never` still wins, so a harness cannot accidentally loosen a stricter
caller.

## Directory enumeration records (Phase 13)

A `getdents64` record is now stored as the kernel-initialized prefix of each dirent (inode, offset,
record length, type, name, NUL) plus `returned_bytes`, the syscall's return value. The alignment
padding at the end of a record is not written by the kernel, so it was never directory state; older
records kept whatever the caller's buffer held, which made validation depend on reproducing
unrelated process memory and deoptimized every directory large enough for the buffer to contain
residue. Legacy records (`returned_bytes == 0`) are canonicalized on validation and remain usable.
A program that reads the padding is outside the syscall-mediated contract: its native output is not
reproducible (measured), and no cache can serve it correctly.
