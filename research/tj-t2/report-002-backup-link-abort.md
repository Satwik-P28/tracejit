# TJ-T2-002 — the abort at the backup link: a `link(2)` versus `rename(2)` race

Status: characterised. Documentation only. No production file is changed on this branch.
Revision 2, after independent review. All raw material is in [`tj-t2-002/`](tj-t2-002/README.md).
Base: `460b6c9` (PR #84 head at the time of the run; untouched by this branch).
Binary: `tracejit 0.3.0-beta.1`, release build from `ed18578`, SHA-256 `8e1904ee…68dc268`.

## 1. Short answer

The abort is **not** in the backup-cleanup path. It is in the step that **creates** the backup:
`fs::hard_link(destination, backup)` inside `Cache::restore_outputs`. Another process that renames a
file over the destination while the restore resolves its name makes `linkat(2)` return `ENOENT`.

That error is expected kernel behaviour, not a TraceJIT bug:

* `vfs_link()` refuses an inode whose link count reached zero:
  `if (inode->i_nlink == 0 && !(inode->i_state & I_LINKABLE)) error = -ENOENT;`
  ([fs/namei.c](https://github.com/torvalds/linux/blob/master/fs/namei.c)).
* `rename(2)` over an existing target unlinks that target. A concurrent `link(2)` that already
  resolved the old inode then finds `i_nlink == 0` and fails, although the name is still there. The
  same race is reported upstream as "vfs: fix link vs. rename race"
  ([linux-fsdevel, 2022-02-18](https://www.spinics.net/lists/linux-fsdevel/msg212378.html)).

The **defect in TraceJIT is the classification of the error**: the race becomes a fatal
`CacheError::Io`, which aborts the user's command with exit 1 and no report. The core already holds
the rule for this class of failure — a refused cache entry must retrace, not abort
(`crates/tracejit-core/src/lib.rs:783-804`) — and the restore already classifies a failed
reinspection of a backed-up destination as a refusal (`crates/tracejit-cache/src/lib.rs:4001-4007`,
which maps **any** error from that reinspection, not only `NotFound`, to `OutputPrecondition`). The
hard-link step is the one place that does not use that policy.

This is an availability and error-handling defect. It is not an established observation-equivalence
violation: in every observed abort the workspace kept the foreign writer's file and the restore
published nothing.

## 2. Reproduction

Harness outside the repository, same schedule as plan 2. The driver is retained at
[`tj-t2-002/reproducers/probe_abort.py`](tj-t2-002/reproducers/probe_abort.py): plan2.py plus a
0.5 ms sampler of the workspace, a full on-disk dump at the moment of failure, and an optional
external syscall trace. The fixture is
[`tj-t2-002/reproducers/create_demo.c`](tj-t2-002/reproducers/create_demo.c) (creates `out.txt`,
mode 0600, 16 bytes), run with `--admission always --json` from a scratch directory on the ext4
workspace under `$HOME`.

Run from the repository root; the exact commands are in
[`tj-t2-002/README.md`](tj-t2-002/README.md#reproduction), which builds every helper from a committed
source into a scratch directory outside the checkout. One sweep:

```bash
T2ROOT=$HOME/tj-t2-run/p2ev BIN=$HOME/tj-t2-build/release/tracejit TRIALS=500 \
  python3 research/tj-t2/tj-t2-002/reproducers/probe_abort.py
```

Four sweeps of 500 trials. The harness has **no seed**: the trial index only sets the delay of the
competing writer, `(i % 20)` ms.

| Sweep | reused clean | foreign inode at exit | refused | aborted | abort trial indices |
| --- | --- | --- | --- | --- | --- |
| original (PR #84 run, no dumps kept) | 318 | 33 | 146 | 3 | not recorded |
| A | 233 | 49 | 215 | 3 | 44, 86, 304 |
| B | 284 | 37 | 176 | 3 | 4, 211, 445 |
| C (full transcript: `tj-t2-002/sweep-c.out`) | 214 | 65 | 217 | 4 | 70, 165, 185, 407 |

Ten aborts in three sweeps with dumps, 1500 trials. Across all four sweeps the total is 13 aborts in
2000 trials; the original sweep's three aborts are not in the 10-in-1500 subset because its dumps
were not kept. The abort indices differ in every sweep with identical parameters and identical trial
count.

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

The dump at the moment of failure is the same in all eleven retained records
([`tj-t2-002/dumps/`](tj-t2-002/dumps/)): one `out.txt`, no `.tracejit-restore-backup.*` entry, no
restore intent.

### Syscall trace

`LD_PRELOAD` shim ([`tj-t2-002/reproducers/linkspy.c`](tj-t2-002/reproducers/linkspy.c)), built with
the system `cc`, logging `linkat`/`unlink`/`rename` for paths that contain `restore-backup` or
`out.txt`, in the supervisor only. One abort in 20 trials at index 4
([`tj-t2-002/traces/syscall-trace-abort.txt`](tj-t2-002/traces/syscall-trace-abort.txt)):

```
[19495/19495] linkat(<work>/out.txt -> <work>/.tracejit-restore-backup.19495.0.d/0) = -1 errno=2 No such file or directory
[19495/19495] unlink(<work>/.tracejit-restore-backup.19495.0.d/0) = -1 errno=2 No such file or directory
[19495/19495] unlink(<work>/.tracejit-restore-backup.19495.0.d/.tracejit-restore-backup-owner) = 0 errno=0 ok
```

Line 1 is the failure. Lines 2 and 3 are the cleanup that follows it. The namespace directory
existed throughout: line 3 unlinks the ownership token inside it and succeeds.

What this trace establishes: the failing operation is
`linkat(<destination>, <namespace>/0)` and it returned `ENOENT` before any destination was changed.
It does not show the kernel's inode state; see §3.

### The kernel side, measured without TraceJIT

Two programs with two threads each — one renames `tmp` onto `out.txt` in a loop, the other calls
`linkat("out.txt", backup)` in a loop
([`renlink.c`](tj-t2-002/reproducers/renlink.c), and
[`renlink2.c`](tj-t2-002/reproducers/renlink2.c), which also `stat`s the source before each link):

| Program | renames | successful links | `ENOENT` | of successful links | of all attempts | `stat` misses |
| --- | --- | --- | --- | --- | --- | --- |
| `renlink` (8 s) | 153,880 | 319,960 | 92,812 | **29.01 %** | 22.48 % of 412,772 | — |
| `renlink2` (5 s) | 76,379 | 204,199 | 44,641 | **21.86 %** | 17.94 % of 248,840 | 23 (0.009 %) |

So `linkat` fails on roughly a quarter of attempts while `stat` on the same name fails in about one
attempt in ten thousand. The name is present to `stat` almost always; `linkat` is the call that
fails. That is consistent with the `i_nlink == 0` check in `vfs_link` being reached through a dentry
resolved just before the rename replaced it. The exact kernel state during each abort was **not**
observed; the race is the strongly supported explanation, not a measurement of the abort itself.

## 3. Determinism

**Not deterministic under a fixed seed.** The harness has no random seed: the delay of the competing
writer is fixed by the trial index. The abort depends on the interleaving between that writer's
`rename` and the supervisor's `linkat`, which the harness cannot control.

Observed frequency, in the three sweeps whose dumps were kept: **10 aborts in 1500 trials,
0.67 %**. Across **all four** historical full sweeps the total is **13 aborts in 2000 trials
(0.65 %)**: the original PR #84 sweep contributed 3 aborts but kept no dumps, so it is reported
separately and is not part of the 10-in-1500 subset. A Wilson 95 % interval for the retained count
is about **0.36 % to 1.22 %**, but the interval assumes independent trials and that has not been
established for this repeated schedule: the same suite, the same fixture and the same writer run
again and again on one host. Treat the figure as a description of these runs, not as a validated
real-world rate. Three aborts per sweep (four in the last one) is the same observed count, not a
stable underlying rate. The shim run (1 abort in 20 trials) is a separate observation with extra
tracing overhead and is not part of either figure.

## 4. Classification

**A tool defect** — availability and error handling. Not a harness artefact, and not an
observation-boundary gap.

Evidence for "tool defect":

* The failing call is in the tool: `fs::hard_link` at `crates/tracejit-cache/src/lib.rs:748`, whose
  error is returned unchanged as a fatal I/O error at `:751`.
* The tool already has the correct handling for this situation and does not use it:
  `crates/tracejit-core/src/lib.rs:783-804` consumes `CacheError::OutputPrecondition` by recording
  a refusal and retracing, with the comment *"Refusing the cache entry is correct, but aborting the
  command is not, because the identical command line succeeds when simply executed again."*
* The same restore already treats a destination that changed under it as a refusal:
  `crates/tracejit-cache/src/lib.rs:4001-4007` maps **any** reinspection error for a destination that
  was backed up to `OutputPrecondition`.
* The abort protects nothing (nothing was mutated) and it costs the user their command. Every other
  refusal in the same sweeps let the command run.

Evidence against "harness artefact": the tool's own test harness is the only writer here, but the
condition — some process renaming a file over a destination while a hit restores it — is what a
build system does to its own outputs. The tool documents a concurrent writer as a handled case
(`crates/tracejit-cache/src/lib.rs:818-821`, "a writer racing the restore can still change the
published inode's mode or replace the name"). The harness triggers the race; it does not cause the
defect.

Evidence against "observation-boundary gap": in every observed abort the run exited 1 with no
report, the workspace kept the writer's file, and no backup link or intent survived. Nothing was
published and nothing was leaked.

Scope of that safety statement, and its limit: it covers the aborts observed here and the verified
prepublication control flow of this function. It does **not** establish that the whole restore path
is free of externally observable state changes. Creating a backup is itself observable — the
destination's link count rises while the link exists — and a cleanup that fails leaves the namespace
and a link behind, which is why the repair keeps that case fatal.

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
   `fs::symlink_metadata(&output.path)` and finds the destination. It records `(dev, ino)` and plans
   one link at `<namespace>/<index>`.
2. `:733` — `write_restore_intent`, then `:738` — `install_backup_namespace` creates the `0700`
   directory and its ownership token.
3. `:748` — `fs::hard_link`. A foreign `rename` lands on the destination in between. `linkat`
   returns `ENOENT`, because the inode the kernel resolved has `i_nlink == 0`.
4. `:749-750` — cleanup removes the (empty) namespace and clears the intent. This is why nothing is
   left behind and why the failure looks like a cleanup failure from the outside.
5. `:751` — `io_error(&backup.path, source)` builds `CacheError::Io { path: <namespace>/0 }`. The
   CLI prints it and exits 1. No refusal, no retrace.

## 6. The repair (implemented separately, not on this branch)

A production repair is authorised and is on `fix/backup-link-enoent-refusal` with its own draft PR.
It is confined to the backup-link failure branch and it maps `NotFound` to
`CacheError::OutputPrecondition` carrying the **destination** path, because the core reads that path
to tell a refused replacement from a refused deletion. `PermissionDenied`, `EMLINK` and every other
link error stay fatal `CacheError::Io`. Because the refusal now reports a harmless outcome, the
cleanup before it is checked rather than best-effort: every planned link is attempted, the first
failure is kept, a namespace that still holds a link keeps its ownership token, and the restore
intent is cleared only after the cleanup is complete. Any incomplete cleanup keeps the outcome fatal
(`CacheError::RestorationRollback`) instead of reporting a refusal over a transaction that is still
on disk, and it keeps the intent so recovery can still name the surviving links. A deterministic
test-only fault at the link operation, a test-only fault at the cleanup removal, and the regression
matrix are part of that PR, not of this document.

### Post-repair observation

The repaired build was swept once with the same harness: **500 trials, no tool abort**
([`tj-t2-002/patched-sweep/`](tj-t2-002/patched-sweep/), binary SHA-256 `219dd14e…9356f`, source
commit `59dc47b`, branch head `dd6b3e37`).

What that one sweep does and does not say:

* It is **one observation of no abort in 500 trials**. Assuming independence, which is *not*
established here, the one-sided 95 % upper bound is about **0.60 %**. It is not proof that aborts
are eliminated, and it says nothing about a rate on another host or another workload.
* Refusals in that sweep (255) are higher than in the historical sweeps (146 to 217), but the runs
differ in environment and timing, no controlled comparison was made, and the rise is **not
established as caused** by the repair. The mechanical reason a refusal should now appear where an
abort did is the mapping itself, not this count.
* The deterministic regression matrix in the repair PR is the principal evidence for the mapping
correction. This sweep supplements it.

## 7. Bounds of this task

* Eleven abort records are retained (ten from the three full sweeps that kept dumps, one from the
  shim run). All have the same signature. The original sweep's three aborts were recorded as counts
  only. Nothing else was run against the unpatched build.
* The competing writer is a Python thread doing `os.replace`, i.e. `rename(2)`. No other trigger
  was tested.
* The shim imposes its own timing overhead; the shim run's abort rate is therefore not comparable
  with the sweeps.
* No admission rule, guard, or guarantee was changed or weakened. No test was made to pass.
