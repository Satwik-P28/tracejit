# TJ-T2-002 — the 3-in-500 abort: a `link(2)` versus `rename(2)` race

Status: characterised. Not fixed. No production file changed.
Base: `460b6c9` (PR #84 head at the time of this run; untouched by this branch).
Binary: `tracejit` release build from `ed18578`, `SHA-256 8e1904ee…68dc268`, toolchain in `$HOME`.

## 1. Short answer

The abort is **not** in the backup-cleanup path. It is in the step that **creates** the backup:
`fs::hard_link(destination, backup)` inside `Cache::restore_outputs`. When another process
renames a file over the destination while the restore resolves its name, `linkat(2)` returns
`ENOENT`. That is a known kernel behaviour, not a TraceJIT bug:

* `vfs_link()` refuses an inode whose link count reached zero:
  `if (inode->i_nlink == 0 && !(inode->i_state & I_LINKABLE)) error = -ENOENT;`
  ([fs/namei.c](https://github.com/torvalds/linux/blob/master/fs/namei.c)).
* `rename(2)` over an existing target unlinks that target. A concurrent `link(2)` that already
  resolved the old inode then sees `i_nlink == 0` and fails, although the name is never absent.
  This race is reported upstream as "vfs: fix link vs. rename race"
  ([linux-fsdevel, 2022-02-18](https://www.spinics.net/lists/linux-fsdevel/msg212378.html)).

The **defect in TraceJIT** is not that the race exists. It is the **classification of the error**:
the race is turned into a fatal `CacheError::Io`, which aborts the user's command with exit 1 and
no report. The same file contains the rule for the harmless case — a refused cache entry must
retrace, not abort (`crates/tracejit-core/src/lib.rs:781-804`) — and every other destination
checkpoint in the same function already maps this condition to `OutputPrecondition`
(`crates/tracejit-cache/src/lib.rs:4001-4008`). The hard-link step is the one place that does not.

## 2. Reproduction

Command (harness outside the repository, same schedule as plan 2):

```bash
T2ROOT=$HOME/tj-t2-run/p2rep BIN=$HOME/tj-t2-build/release/tracejit TRIALS=500 \
  python3 /tmp/tj-t2/probe_abort.py
```

`probe_abort.py` is plan2.py with three additions: a 0.5 ms sampler of the workspace, a full
on-disk dump at the moment of failure, and an optional external syscall trace. The fixture is
`/tmp/tj-t2/create_demo` (creates `out.txt`, mode 0600, 16 bytes), run with `--admission always
--json` from a scratch directory on the ext4 workspace under `$HOME`.

Three sweeps of 500 trials, identical parameters, no seed (the harness has none — the trial index
only sets the delay of the competing writer, `(i % 20)` ms):

| Sweep | reused clean | foreign inode at exit | refused | aborted | abort trial indices |
| --- | --- | --- | --- | --- | --- |
| original (PR #84 run) | 318 | 33 | 146 | 3 | not recorded |
| A | 233 | 49 | 215 | 3 | 44, 86, 304 |
| B | 284 | 37 | 176 | 3 | 4, 211, 445 |

Rate: 9 aborts in 1500 trials, 0.6 % per sweep. The abort indices differ between sweeps with
identical inputs and identical trial count.

### Exact failure record

```
tracejit: cache I/O failed at <work>/.tracejit-restore-backup.19495.0.d/0:
  No such file or directory (os error 2): No such file or directory (os error 2)
```

| Field | Value |
| --- | --- |
| exit status | 1 |
| `errno` | `ENOENT` (2), raised by `linkat`, not by the cleanup unlink |
| stdout | empty — no JSON report was written |
| stderr | the single line above |
| files left behind | none: the private namespace directory is gone, `restore-intent.v3.<pid>.json` is gone |
| workspace | untouched by the restore: `out.txt` is the writer's own inode, mode `0644`, 16 × `X` |

The dump at the moment of failure (`$HOME/tj-t2-run/p2rep/dumps/abort-4.json`) is the same in all
nine cases: one `out.txt`, no `.tracejit-restore-backup.*` entry, no intent.

### Syscall trace

`LD_PRELOAD` shim, built with `cc`, logging `linkat`/`unlink`/`rename` for paths that contain
`restore-backup` or `out.txt`, in the supervisor only. One abort in 20 trials at index 4:

```
[19495/19495] linkat(<work>/out.txt -> <work>/.tracejit-restore-backup.19495.0.d/0) = -1 errno=2 No such file or directory
[19495/19495] unlink(<work>/.tracejit-restore-backup.19495.0.d/0) = -1 errno=2 No such file or directory
[19495/19495] unlink(<work>/.tracejit-restore-backup.19495.0.d/.tracejit-restore-backup-owner) = 0 errno=0 ok
```

Line 1 is the failure. Lines 2 and 3 are the cleanup that follows it. The namespace directory
existed throughout: line 3 unlinks the ownership token inside it and succeeds.

### The kernel side, measured without TraceJIT

A 40-line C program with two threads — one renames `tmp` onto `out.txt` in a loop, the other calls
`linkat("out.txt", backup)` in a loop and counts `ENOENT`:

```
renames=153880 links=319960 enoent=92812 other=0          # 8 s, 22.5 % ENOENT
renames=76379  links=204199 enoent=44641 statmiss=23      # 5 s, 21.9 % ENOENT, 0.01 % stat misses
```

The name is never absent to `stat`; only `linkat` fails. That is the `i_nlink == 0` check in
`vfs_link`, reached through a dentry resolved just before the rename replaced it.

## 3. Determinism

**Not deterministic under a fixed seed.** The harness has no random seed: the delay of the
competing writer is fixed by the trial index. The abort depends on the interleaving between that
writer's `rename` and the supervisor's `linkat`, which the harness cannot control. Evidence:

* two sweeps with identical parameters aborted at different indices (44, 86, 304 versus 4, 211, 445);
* the number of aborts (3 per 500) is the only stable part, and it is a rate, not a schedule;
* the C program above reproduces the same race on demand, without TraceJIT, at ~22 % per attempt.

A deterministic version of the abort would need a fault-injection hook at the link step. None
exists; adding one is a production change and is out of scope for this task.

## 4. Classification

**A tool defect.** Not a harness artefact, and not an observation-boundary gap.

Evidence for "tool defect":

* The failing call is in the tool: `fs::hard_link` at `crates/tracejit-cache/src/lib.rs:748`, whose
  error is returned unchanged as a fatal I/O error at `:751`.
* The tool has a correct, tested handling for exactly this situation and does not use it:
  `crates/tracejit-core/src/lib.rs:783-804` consumes `CacheError::OutputPrecondition` by recording
  a refusal and retracing, with the comment *"Refusing the cache entry is correct, but aborting the
  command is not, because the identical command line succeeds when simply executed again."*
* The same restore already treats a vanished destination as a refusal one checkpoint later:
  `crates/tracejit-cache/src/lib.rs:4001-4008` maps `NotFound` with a planned backup to
  `OutputPrecondition`.
* The abort is not fail-safe in the useful sense: it protects nothing (nothing was mutated) and it
  costs the user their command. Every other refusal in the same sweep let the command run.

Evidence against "harness artefact": the tool's own test harness is the only writer here, but the
condition — some process renaming a file over a destination while a hit restores it — is what a
build system does to its own outputs. The tool documents a concurrent writer as a handled case
(`crates/tracejit-cache/src/lib.rs:818-821`, "a writer racing the restore can still change the
published inode's mode or replace the name"). The harness triggers it; it does not cause the defect.

Evidence against "observation-boundary gap": no observer can see a state the tool should not
expose. The run exits 1 with no report, the workspace keeps the writer's file, and no backup link
or intent survives. Nothing is published and nothing is leaked.

## 5. The code path

```rust
// crates/tracejit-cache/src/lib.rs:738 — the namespace exists; the plan recorded this destination
if let Err(error) = self.install_backup_namespace(outputs, &mut plan) {
    remove_backup_namespace(&plan);
    let _ = self.clear_restore_intent();
    return Err(error);
}
let mut created = 0_usize;
for (index, output) in outputs.iter().enumerate() {
    let Some(backup) = plan.backups[index].as_ref() else { continue };
    if let Err(source) = fs::hard_link(&output.path, &backup.path) {   // :748
        remove_backup_namespace(&plan);
        let _ = self.clear_restore_intent();
        return Err(io_error(&backup.path, source));                    // :751  <- the abort
    }
```

Order of events, with the line that establishes each step:

1. `crates/tracejit-cache/src/lib.rs:1801` — `BackupPlan::plan_with_sequence` calls
   `fs::symlink_metadata(&output.path)` and finds the destination. It records `(dev, ino)` and
   plans one link at `<namespace>/<index>`.
2. `:733` — `write_restore_intent`, then `:738` — `install_backup_namespace` creates the `0700`
   directory and its ownership token.
3. `:748` — `fs::hard_link`. A foreign `rename` lands on the destination in between. `linkat`
   returns `ENOENT`, because the dentry the kernel resolved now points at an inode with
   `i_nlink == 0`.
4. `:749-750` — cleanup removes the (empty) namespace and clears the intent. This is why nothing is
   left behind and why the failure looks like a cleanup failure from the outside.
5. `:751` — `io_error(&backup.path, source)` builds `CacheError::Io { path: <namespace>/0 }`. The
   CLI prints it and exits 1. No refusal, no retrace.

That is the whole mechanism. The message names the backup path, which is why the earlier report
placed the abort in cleanup.

## 6. Suggested patch (not applied, not committed)

Small, and it reuses an existing path. In `crates/tracejit-cache/src/lib.rs:748-752`:

```rust
if let Err(source) = fs::hard_link(&output.path, &backup.path) {
    remove_backup_namespace(&plan);
    let _ = self.clear_restore_intent();
    return Err(if source.kind() == io::ErrorKind::NotFound {
        // `linkat` cannot link an inode whose link count already reached zero. A foreign
        // rename over the destination does exactly that, so the plan's destination is gone
        // even though the name stayed. Refuse the record; do not abort the command.
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "the destination was replaced or removed between planning and the backup link"
                .into(),
        }
    } else {
        io_error(&backup.path, source)
    });
}
```

Why it is safe: the `OutputPrecondition` arm in `crates/tracejit-core/src/lib.rs:783-804` already
refuses the record and retraces, and it keeps a refused *deletion* fatal. The workspace is
untouched at this point, so a retrace starts from the caller's own state. The refusal is
conservative: the record is not reused, the command runs.

What it does not do: it does not make the reuse window smaller, and it does not catch the same
race at the *later* checkpoints — those already map `NotFound` to `OutputPrecondition`
(`:4001-4008`).

Required tests if this is accepted: a unit test that injects `ENOENT` from the link step (a fault
hook would be needed) and asserts `OutputPrecondition` plus an untouched workspace, and a regression
that the existing fatal-`Io` mapping still applies to a non-`NotFound` link error (`EPERM`,
`EMLINK`). Neither exists today; the abort is not covered by any test.

## 7. Bounds of this task

* Nine aborts observed, all with the same signature. Nothing else was run.
* The competing writer is a Python thread doing `os.replace`, i.e. `rename(2)`. No other trigger
  was tested.
* The `LD_PRELOAD` shim, the C race program and the probe live in `/tmp/tj-t2` and are not in the
  repository; the repository holds only Markdown.
* No admission rule, guard, or guarantee was changed or weakened. No test was made to pass.
