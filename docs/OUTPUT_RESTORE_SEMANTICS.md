# Output restoration semantics

This document answers one question precisely: what does TraceJIT promise about
the *metadata* of the files it restores, and is the current behaviour defensible
once a downstream build system reads that metadata?

## 1. What is promised today

`SAFETY.md` says restoration may fail closed (`Restoration failure also stops
reuse`), that outputs are validated before any destination is mutated, and that
TraceJIT does not claim inode-preserving restore. It says nothing about
timestamps. The observable-equivalence surface the benchmark oracle scores is
exit status, stdout, stderr, path set, file type, content, permission bits,
symlink targets and hard-link grouping - with timestamps, ownership and inode
numbers explicitly **advisory**.

The implementation is more specific than either statement. In
`crates/tracejit-cache/src/lib.rs`, `stage_output` replays, per regular-file
output: ownership (`chown`, before mode, so setuid bits are not cleared), mode,
and both `unix_accessed_ns` and `unix_modified_ns` via `FileTimes`. A file
artifact that is missing either timestamp fails closed as an invalid artifact
(`legacy_or_incomplete_file_artifacts_fail_closed`).

So: **restoring the recorded mtime is an implementation choice, not a documented
promise.** It is also observable, which is why it matters. The rest of this
document decides whether to keep it, and what to tell users.

## 2. The stale-archive counterexample, reproduced

Phase AB reported that a restored object could be older than an archive built
later, so `make` would skip the archive update. That is reproduced deterministically
on two independent upstream projects by `benchmarks/phase_ac/stale_archive.py`.

The experiment uses the realistic cache shape a compiler cache serves: one
translation unit compiled with two different flag sets over an unchanged source
tree, the archive rebuilt after each, then the object deleted and the first flag
set compiled again. A source *rewrite* would change `ctime` and correctly
deoptimise the hit, so it is not the reachable shape.

| Step | Traced arm | Native arm |
|---|---|---|
| compile, flags A | cold, cached (record R) | gcc |
| `ar rcs lib…a obj` | archive holds A-object | archive holds A-object |
| compile, flags B | cold, cached (second record) | gcc |
| `ar rcs lib…a obj` | archive holds B-object, newer | archive holds B-object, newer |
| delete object | - | - |
| compile, flags A | **`Reused`** (R), object restored with A-object bytes and R's mtime | gcc, object stamped *now* |
| `make` (archive: object) | **`make: 'liblua.a' is up to date.`** - `ar` not run | `ar rcs liblua.a lapi.o` - `ar` runs |
| archive member vs object | **differs** (first differing byte 40) | identical |
| object bytes vs native | identical | - |

Same outcome on zlib 1.3.1 (`libz.a`, `deflate.o`). Evidence:
`benchmarks/results/phaseac/stale_archive.json`; the harness exits non-zero if
this documented behaviour ever changes.

Interpretation, stated carefully:

* the restored **content** is exactly the native content, so this is not a
  content or replay defect;
* the restored **mtime** is exactly the mtime the original execution produced,
  which is what the current contract-free replay means by "reproduce the
  observation";
* the archive is stale only because GNU make's decision rule compares mtimes,
  and the restored object is older than an archive that was built after it;
* a tool that stamps fresh times (ccache, sccache, a native recompile) makes the
  archive update, at the cost of not reproducing the recorded metadata.

## 3. Is timestamp-exact restoration observable? Yes - measured

`benchmarks/phase_ac/metadata_observation.py` compiles a fixture that copies its
input to `out.txt` and prints `stat("out.txt").st_mtime`. Under
`allocator-entropy-v1` the warm run is a genuine HIT:

```
cold_decision                  Executed
warm_reused                    true
warm_match                     true          (oracle: full observation equal)
warm_stdout                    1795557277    (replayed)
restored_mtime_s               1795557277
stdout_names_restored_mtime    true
```

The replayed stdout names the restored file's timestamp, so the observation and
the workspace agree. Simulating policy B on the same hit (restore content, stamp
a fresh mtime - here by touching the file after the reuse):

```
stdout_still_says   1795557277
file_now_says       1795557279
divergence_s        2
```

That is the argument against a silent switch to fresh timestamps: TraceJIT
replays cached stdout, so a program that printed its output's mtime would then
describe a workspace state that no longer exists. The oracle in the corpus would
not catch it, because it treats timestamps as advisory - which is exactly why
this decision must not be made inside the restore path.

## 4. The policies, evaluated

| | Policy | Effect on make/ar | Effect on metadata observers | Crash / concurrency | Verdict |
|---|---|---|---|---|---|
| **A** | Preserve recorded metadata exactly (current) | Archive can stay stale when the restored object is older than a later archive | Correct: replayed stdout still names the restored mtime | Unchanged from today (intent, staging, rollback) | **Keep as the default** |
| **B** | Restore content, stamp fresh mtime | Fixes the stale archive for `make`/`ar` | **Breaks** every program whose output depends on its output's metadata (measured above); replayed stdout becomes a lie | Unchanged | Reject silently; it trades a documented limitation for an undocumented inconsistency |
| **C** | Restore content, declare downstream invalidation | Needs every consumer to honour the declaration | Correct if honoured | Adds a protocol nobody consumes today | Reject for now: no consumer exists, and an unhonoured declaration is worse than a documented limitation |
| **D** | Validate the dependency graph before choosing metadata | Correct in principle | Correct | Requires parsing every build system's DAG; unsound when the DAG is unknown or generated | Reject: cannot be made sound for arbitrary commands, and TraceJIT does not know the build graph |
| **E** | Explicit build-integration mode with separate semantics | Would let a user opt into fresh mtimes | Opt-in, so no silent break | A second restore semantics to test | **Reject for V0.3**; documented as the only defensible route if demand appears (see §6) |

Why A is the right default rather than a compromise: TraceJIT's contract is
*fail-closed whole-command reuse with recorded observations*. The recorded
observation of a command includes the metadata its output had. Choosing to
fabricate a different mtime would mean the restored state is not the state that
was observed, which is a semantic change disguised as a build-system fix. The
stale archive is a real limitation of that choice, and it is now measured,
documented and pinned.

## 5. The limitation and the tested workaround

**Limitation.** When a build system decides whether to run an archiving or
copying step by comparing mtimes, a restored output can appear older than a
dependent artifact that was produced later. The dependent step may then be
skipped, leaving an archive or bundle that does not match its members. TraceJIT
does not modify build systems and does not inspect their dependency graphs.

**Tested workaround** (verified in the same experiment, native arm): make the
restored outputs newer than their dependents before the build-system decision, or
invalidate the dependent step explicitly:

* `touch` the restored outputs after a run whose results you are about to feed to
  `make`/`ar` (`make` then re-archives, exactly as the native arm did);
* or force the dependent step (`make -B liblua.a`, `ar rcs` directly);
* or place TraceJIT in front of the *whole build* rather than in front of the
  compiler, so the archive is part of the same cached observation - this is the
  Phase AB whole-build result, where `make` itself is the cached command.

The third option is the only one that keeps the recorded observation intact; the
first two deliberately trade metadata fidelity for downstream freshness, and that
trade is now the user's explicit choice, not a hidden default.

## 6. What would justify a new mode

Only a demonstrated workload where (a) users cannot use whole-build caching,
(b) the stale-dependency step is expensive or silently wrong in practice, and
(c) the semantics can be selected explicitly per command. None of the Phase AC
evidence meets (a)-(c): the non-compiler workloads that reuse
(`NON_COMPILER_WORKLOAD_STUDY.md`) have no downstream mtime-driven step, and the
compiler case already has whole-build reuse. Adding a mode now would be
complexity without a user.

## 7. Regressions added

* `benchmarks/phase_ac/stale_archive.py --expect documented` - exits non-zero
  unless a warm HIT still restores the recorded mtime, `make` still skips `ar`,
  the archive still keeps the other object, and the native control still
  refreshes it. Runs on Lua 5.4.6 and zlib 1.3.1.
* `benchmarks/phase_ac/metadata_observation.py` - a HIT whose stdout names the
  restored mtime must remain consistent, and the policy-B simulation must remain
  contradictory. Both numbers are recorded, not asserted from memory.
* `crates/tracejit-cache`: `metadata_replay_round_trips_mode_owner_and_times`
  already pins exact mtime/atime/mode/owner replay; `legacy_or_incomplete_file_artifacts_fail_closed`
  pins the refusal of a record without timestamps.

## 8. Documentation correction

`SAFETY.md` did not state that output timestamps are restored exactly. Since the
behaviour is observable and now load-bearing for the stale-archive finding, the
limitations section of `docs/LIMITATIONS.md` and `SAFETY.md` should name it. This
phase adds the statement to `docs/LIMITATIONS.md`; no behavioural change was made
to the product.

## 9. Recovery from an interrupted restore (Phase AF1)

A multi-output restore persists a durable intent, then creates hard-link backups next to each
destination, then runs the apply loop. If the process is killed mid-loop, the next run must refuse a
hit and retrace — but until Phase AF1 the backups survived the kill. Because a backup
is a second link to the same inode, the destination kept `nlink = 2`, so
`validate_output_precondition` refused that path on every later run: the retrace recorded it as a
non-restorable output and no subsequent reuse was possible. The output was stuck forever, and the
user's directory kept a TraceJIT-owned file.

The intent records the backup paths and the namespace ownership token (schema 3, absent in older
intents, which are still accepted as interruptions but never authorise a deletion). Successful restoration drops the backups before
clearing the intent; recovery from an intent whose writer is provably gone (dead pid, or a live pid
with a mismatched start time) unlinks the links it names before the intent is cleared, and a failure
to remove one is reported rather than silently leaving the link count wrong.

**Phase AF2 — write-ahead ordering.** The intent used to be written *after* the backups were
created. A kill in that window left a second hard link that no durable marker named, so recovery
could not find it and the destination stayed permanently unrestorable — the same failure Phase AF1
fixed only for kills that happened after the intent existed. The intent is now persisted *before*
the first link exists and names every link the restore will create, so a backup is never unnamed. A
recorded name that was never created is skipped, and a kill part-way through backup cleanup (after
the outputs are applied, some links already removed) is tolerated the same way.

**Phase AF3 — the backup namespace is private and identity-checked.** Name shape is not ownership.
The AF2 recovery accepted any regular file that carried a generated name in a recorded
destination's directory, so a pre-existing file at a planned name could have been deleted; the
intent also named its backup paths before any directory existed, so a marker could name a path it
did not create. Both are gone:

* Backups live in an **exclusively created** directory per destination directory,
  `.tracejit-restore-backup.<pid>.<sequence>.d`, mode `0700`. `create_dir` fails if *anything*
  occupies the name, and a restore never adopts what it finds: it moves to the next sequence and
  rewrites the intent **before any link exists**.
* The intent (schema 3, marker `restore-intent.v3.<pid>.json`) records every namespace directory
  with the **ownership token** written inside it (128 bits read from `/dev/urandom`, `0600`), and,
  for each planned link, the `(device, inode)` identity of the destination it links to.
* Ownership is *established*, never recognised. Recovery unlinks a recorded link only when the path
is listed in the intent, sits directly inside a namespace the intent records, that namespace is a
real directory (not a symlink) named with this intent's PID and a numeric sequence, owned by the
current effective UID with no group/other permission bits, **and holds exactly the token the intent
recorded**; the file must be a regular file whose `(device, inode)` equals the recorded identity. A
pre-existing file, a file that merely looks like a backup, a namespace from another writer, a
namespace with the wrong mode, a symlink, a directory and the destination itself are all left
exactly where they are.
* A namespace directory is removed only when it passes the same token check **and holds nothing but
its own ownership token file**. An empty pre-existing directory that carries the exact planned
name, the same owner and mode `0700` has no token and is left untouched: name, owner and mode are
not ownership. The cost of leaving an uncertain directory is one hidden name; the cost of deleting
the wrong one is the caller's data.

Pinned by `tests::recovery_removes_only_transaction_owned_backups` (every rejected shape above),
`tests::a_preexisting_empty_namespace_at_a_recorded_path_is_never_removed` (an empty `0700`
directory with the exact generated name survives, as do a directory holding another token's value
and a directory holding the recorded token plus foreign content; only a directory holding nothing
but its own recorded token is removed), `tests::previous_schema_marker_is_consumed_without_deleting_anything`,
`tests::a_preexisting_entry_at_the_planned_namespace_name_is_never_adopted` (a squatter at the next
planned name forces a re-sequence and survives the restore), and
`linux_integration::a_preexisting_file_and_empty_directory_at_recorded_backup_paths_survive_kill_and_recovery`
(a real `SIGKILL` at `after-intent` with a file planted at one recorded namespace path and an empty
private directory at the other).

A `restore-intent.v1.<pid>.json` marker written by an unreleased `0.3.0-alpha.1` development build
and a `restore-intent.v2.<pid>.json` marker written by the unqualified `0.3.0-beta.1` candidate are
treated as interruptions, consumed, and used to delete nothing: neither records a namespace
ownership token, so nothing they name can be proven to be the writer's. If such a build left a
stray link, the next restoration reports the destination as multi-linked instead of guessing; the
remedy is to remove the named link or the cache directory.

Net behaviour after a hard kill: the workspace really is mixed, the next run refuses the hit with
the interrupted-restore reason, the retrace produces the correct bytes, no TraceJIT-owned file
remains in the workspace, and the following run reuses again. This is refuse-and-retrace, **not**
atomicity: a reader of the workspace between the kill and the next run can still observe the mixed
state. Pinned by `linux_integration::hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit`,
by `linux_integration::restore_boundary_kills_leave_no_orphaned_backup_and_a_usable_record` (a real
`SIGKILL` at each named boundary), and by `scripts/phase_k4_restore_fault.sh`.

## 10. Trust assumptions of the restore protocol

Two assumptions are stated rather than enforced, and must not be read as guarantees:

- **The cache is private to the user and trusted.** Cache directories, the intent files and the
  CAS objects are ordinary user-owned files. A hostile writer inside your own cache can already
  control what is restored; the identity checks above protect against *accident and stale state*,
  not against an attacker who can write your cache.
- **No external process mutates the workspace during the restore.** This is the same
  validate-to-restore TOCTOU assumption as `docs/TOCTOU_CORRECTNESS_BOUNDARY.md`: a process that
  changes a destination or an input while a restore runs is outside what the protocol observes.
  The namespace ownership check makes TraceJIT's *own* cleanup safe against a pre-existing file; it
  does not make the workspace safe against a concurrent writer.

### Reserved supervisor environment names

TraceJIT's own fault-injection knobs are the only variables excluded from the cache identity, and
they are excluded because `PreparedExecution::new` **removes them from the traced command's
environment first**. The list is closed and matched by exact name; nothing is matched by prefix.
These names are reserved: do not use them for application configuration.

| variable | what it does |
| --- | --- |
| `TRACEJIT_TEST_RESTORE_FAIL_PATH` | makes the restore of that path fail before apply |
| `TRACEJIT_TEST_RESTORE_PAUSE_PATH` | pauses before applying that path, for a kill experiment |
| `TRACEJIT_TEST_RESTORE_PAUSE_MARKER` | replaces the pause's sleep with a `.paused`/`.resume` handshake |
| `TRACEJIT_TEST_RESTORE_PAUSE_AT` | selects a named restore boundary to pause at |
| `TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH` | mutates a path just before guard validation |
| `TRACEJIT_TEST_PRE_RESTORE_RESTORE_HEX` | content to write back after that mutation |
| `TRACEJIT_TEST_PRE_LOAD_MUTATE_PATH` | mutates a path before cached streams are loaded |
| `TRACEJIT_TEST_PRE_LOAD_RESTORE_HEX` | content to write back after that mutation |
| `TRACEJIT_TEST_CAS_PATH` | the CAS object a mutation applies to |
| `TRACEJIT_TEST_CAS_ACTION` | `delete`, `truncate` or `replace` for that object |

Every other `TRACEJIT_*` variable — `TRACEJIT_CACHE_DIR`, `TRACEJIT_CERTIFICATE_PATH`,
`TRACEJIT_GUARD_PROFILE`, `TRACEJIT_PHASE_TIMING`, `TRACEJIT_AUDIT_LIBC`, `TRACEJIT_DIAG_DEPS` — is
ordinary application environment: the child receives it, the identity hashes it, and changing it
produces a miss rather than a stale hit. `TRACEJIT_BINARY` and `TRACEJIT_REQUIRE_PROVEN` are used by
scripts and tests, not by the product, and are likewise not excluded.

The full list lives in `SUPERVISOR_INSTRUMENTATION` in `crates/tracejit-core/src/lib.rs`; the
regression `linux_integration::an_application_visible_tracejit_test_variable_is_part_of_cache_identity`
pins both halves of the rule for an application-visible `TRACEJIT_TEST_*` name.

## 11. Concurrent restorations are serialized (Phase AF1)

Restoration takes an exclusive `flock` on `<cache root>/restore.lock` for the duration of
validate-intent-namespace-links-apply-cleanup. Recovery of a dead writer's backups takes the same
lock (Phase AF2), so cleanup and restoration can never change one destination's link count
concurrently.

The scope is **the cache root, not the host**. Two processes that share a cache root serialise
their restores; two processes with different cache roots do not, and nothing outside TraceJIT takes
the lock. That is sufficient because the precondition it protects — a destination with one link —
is only at risk from another restore of the same record, and two restores of one record necessarily
share the cache that holds it. A different cache restoring into the same directory is outside the
trusted-cache assumption stated in §11.

The reason is the backup link itself: an in-flight restore makes its destination multi-linked, and
`validate_output_precondition` refuses a multi-linked destination, so two concurrent restores that
share a destination could each refuse the other's backup. `flock` is released by the kernel when
the process dies, so a hard kill cannot leave a stale lock.
