# Replay certificate specification v1 (draft, not implemented)

Status: **specification only**. No checker is implemented, and nothing here is claimed as enforced.
This document exists so that the next implementation round has an explicit contract to check
against, and so the current harness's assumptions are written down rather than implied.

## 1. What a certificate asserts

A certificate asserts: *the recorded output was produced by the recorded executable over a
dependency closure that is exactly reproduced by the current filesystem and process environment,
under the named contract version, and the output bytes are the recorded bytes.*

It does **not** assert that the execution is deterministic in the abstract, that the tree was
immutable during execution, or that an unguarded effect did not influence the output. Those are
separate claims (§6).

## 2. Structure

```
Certificate
  contract_version        "tracejit.replay.v1"
  executable
    path, sha256, build_id
  argv[]                  canonical strings
  cwd                     canonical absolute path
  environment[]           (name, value) sorted, exact bytes
  runtime
    kernel_release, arch, uid, euid, gid, egid
    libc{path, sha256}
  descriptors[]           typed fd state, §3
  closure
    files[]               {path, sha256, size, mode}
    metadata[]            {path, exists, errno?, mode?, size?}
    directories_opened[]  {path, exists, mode, dev, ino?}
    directories_read[]    {path, entries[{name, kind, dev, ino}]}
    symlinks[]            {path, resolved}
    executables[]         {path, sha256}
    entropy[]             {library, sha256, build_id}
    failed_effects[]      §4
    negative_probes[]     {path, operation, errno}
  outputs[]
    {path, sha256, size, mode, stdout_sha256, stderr_sha256, exit_status, signal?}
  obligations[]           what a replay must establish, §5
```

Canonical serialization: sorted keys, no duplicate keys, UTF-8 paths, no floats, explicit schema
version. Duplicate or ambiguous keys are a checker error, not a last-writer-wins.

## 3. Typed descriptor state (the `fcntl` gap)

The previous closure recorded that *a* descriptor existed, not what state it carried. That is not
enough: `F_GETFL`/`F_GETFD` results are observable, and `O_NONBLOCK` on an inherited descriptor
changes behaviour.

```
DescriptorState
  fd            integer
  object        {kind: file|pipe|socket|tty|eventfd|other, identity}
  access_mode   O_RDONLY|O_WRONLY|O_RDWR
  status_flags  set of {O_APPEND, O_NONBLOCK, O_SYNC, O_DIRECT, ...}
  fd_flags      set of {FD_CLOEXEC}
  offset        u64 | "shared" (see below)
  ofd           open-file-description identity token
```

Rules:

* Numeric fd stability is **not** evidence of state stability. A descriptor is private only if the
  certificate records its state and the checker re-reads it before replay.
* Two fds sharing one open file description share offset and status flags; the certificate must
  record the `ofd` token so a checker can detect sharing rather than treating each fd as private.
* `F_SETFL`/`F_SETFD` performed by the child are *local* effects; they are recorded as effects and
  are not obligations unless a later syscall's result depends on them (in which case that result is
  a guard).
* Descriptor admission policy for v1: fds 0–2 must be admitted explicitly with their full state;
  any other inherited fd is a refusal unless it is in the closure with a recorded state.

## 4. Failed effects

A failed syscall is an **attempted state transition**, not an absence of one.

```
FailedEffect
  path, operation, errno
  preconditions:
    target_exists       boolean
    parent_mode         mode bits
    credential          {uid, euid, gid, egid, supplementary_groups_hash}
    mount               {read_only: boolean, fs_type}
    symlink_resolved    optional path
  guarantee             "the operation fails while these preconditions hold"
```

`EACCES` on a write inside a read-only directory is guardable this way: if the directory mode, the
credential and the absence of the target all still hold, the write still fails, so the failed write
cannot alter later behaviour. `ENOENT` on a lookup is the negative probe already recorded. Anything
whose failure depends on unmodelled external state (quotas, ACLs, SELinux, network filesystems,
`EPERM` from an LSM) is a refusal.

## 5. Obligations and checker rules

A checker must reject the certificate if any of these holds:

1. Any closure entry differs from the current filesystem/process state (content, metadata,
   enumeration, symlink resolution, executable hash, environment, argv, cwd, runtime, descriptor).
2. Any output digest differs from the recorded output.
3. A failed-effect precondition no longer holds (the operation might now succeed).
4. A required object is missing from storage, or an object's digest does not match its name.
5. The contract version is unknown, or the certificate is malformed, ambiguous or has duplicate
   keys.
6. A referenced dependency, output or base object is absent.
7. Any effect class in the certificate is not recognised by the checker (unknown syscall
   obligation) — fail closed, never "ignore unknown".

The checker must never infer "valid" from a stored Merkle root without recomputing the underlying
inputs, and must never accept early because a model predicts the remainder is likely valid.

## 6. Trusted computing base and limits

Trusted: the kernel's `stat`/`read`/`readlink` results, SHA-256, the checker implementation, the
certificate parser. Not trusted: the workload, the cache contents, any event stream (inotify,
fanotify) used as a hint, any probabilistic scheduler.

Explicitly outside v1: power-loss durability (see `CONCURRENCY_AND_DURABILITY.md`), mmap write
tracking, network and IPC effects, GPU state, and any claim that a small formal model proves the
Linux implementation.

## 7. Formal model (not written)

The publication state machine is small enough for TLA+ (root, generations, leases, GC). A model
would establish, for the abstract protocol: no reader observes a partial generation; no committed
root references an absent object; GC never collects a leased object. That would **not** establish
that the Python implementation or the filesystem behaves that way. No model has been written yet;
this is an `UNTESTED HYPOTHESIS` about feasibility, not a result.
