# Design note: a deterministic pause for plan 2 (R-2)

**Status:** design only. No code was changed. This note exists so the residual window in
`Cache::restore_outputs` can be tested deterministically instead of statistically. Implementing it is
a **production change** and needs separate approval from the owner.

**Why it is still needed after the 500-trial race.** Plan 2 ran 500 trials and found no gap in the
*delivered observation*, but 33 of those trials ended with a foreign inode at the output path and the
statistical form cannot say whether that inode arrived before or after the restore published. The
race bounds the risk; it cannot attribute the loss. A named pause point is what turns that
attribution into a single deterministic trial.

**Answers question:** can the gap described in `risk-table.md` R-2 be reproduced on demand, rather
than raced?

---

## 1. The exact failure it prevents

A destination file that a **different process** placed at the output path, after the last check and
before the `rename`, is **destroyed**, and the recorded bytes and metadata are published in its
place. Nothing reports it. The caller loses a file it never asked TraceJIT to touch, and the run
reports success.

Two properties make this worse than an ordinary overwrite:

- **It is unrecoverable from the transaction.** The hard-link backup was taken before the apply loop
  (`crates/tracejit-cache/src/lib.rs:755`, `:758`). It names the inode that was at the destination
  *then*. A foreign inode that arrives later has no link in the backup namespace, so the rollback
  path cannot restore it.
- **No later check can notice.** After the rename, the destination names the staged inode with the
  recorded metadata, so the post-publication check
  (`crates/tracejit-cache/src/lib.rs:824-829`, `verify_published_metadata`) passes by construction.
  It verifies that what was *exposed* matches the record; it cannot know that something else was
  thrown away.

A native execution does not have this failure. The command sees the foreign file and does whatever it
does to an existing file: truncate it in place, or fail with `EEXIST`/`EACCES`. Either way the inode
identity is the caller's, not TraceJIT's.

## 2. Where the window is

| Step | Line | What is verified |
| --- | --- | --- |
| plan the backup namespace | `crates/tracejit-cache/src/lib.rs:728` | names only |
| back up every destination (hard link) | `:738`, `:755`, `:758` | identity at link time |
| per output: pause hook | `:780` | test only |
| per output: **last check of the destination** | `:797` | identity, `nlink`, mode, uid, gid, ACL/capability/flag digests |
| per output: `apply_output` (stage rename / unlink) | `:800` | none |
| after the loop: published metadata | `:824-829` | the exposed inode against the staged identity |

The window is between `:797` and `:800`. Its length is one function call plus the `renameat2` or
`unlinkat` inside it. It is short, but it is not zero, and nothing in the code narrows it further.

## 3. The smallest change — for measurement only

**One statement, one place:** call the existing named-boundary hook between line `:797` and line
`:800`, for example:

```rust
fault::boundary("after-prepublication-check");
```

inside the same loop body, after the `verify_destination_before_publication` block returns `Ok(())`.

Why this is the smallest possible edit:

- The hook function already exists and is already called at six places
  (`crates/tracejit-cache/src/lib.rs:732`, `:734`, `:755`, `:758`, `:845`, `:853`), so there is no
  new mechanism, no new module and no new dependency.
- `fault::boundary` has one shared implementation in both builds: the `#[cfg(test)]` module at
  `:2284-2318` and the `#[cfg(not(test))]` module at `:2371-2391` both forward to
  `restore_boundary_hook` (`:2246`), so a release binary honours the pause exactly as a test build
  does.
- The pause is inert unless `TRACEJIT_TEST_RESTORE_PAUSE_AT` names that boundary and a marker path is
  set. With both unset, `restore_boundary_hook` reads one environment variable and returns.

Cost when unused: one `std::env::var_os` call per output per restore. That is on the hit path, which
is the reason this is not free.

## 4. The smallest *fix*, and why it is larger

Measuring the window does not close it. Closing it needs the destination's identity to be re-read as
part of the replace operation, and Linux offers no atomic "rename if the destination is still inode
X". The two candidate shapes:

| Shape | Change | Why it is bigger than a hook |
| --- | --- | --- |
| **A. last-look link** | immediately before the rename, hard-link the *live* destination into the private namespace, verify that link's identity, then rename; if a rollback is needed, restore from that new link instead of the old backup | adds a link and an unlink per output, adds a new failure mode (link fails when the destination is absent or on another filesystem), and changes which inode a rollback restores |
| **B. refuse instead of replace** | publish with `RENAME_NOREPLACE` and treat an occupied destination as a refusal | changes the contract for every output that legitimately already exists, which is most compiler outputs; would need its own design round |

Neither is a one-line change, and both alter restore semantics rather than only observability. That
is why this note separates "make it testable" from "make it safe".

## 5. Regression tests that would have to exist

All six are required before the hook can be considered to have done its job. Each is a differential:
the same construction is run against a binary without the change and must produce the divergent
outcome, and against the changed binary and must produce the sound one.

1. **Unit, replaced destination at the new boundary.** Pause after the check; replace the destination
   with a foreign inode; resume. Required: the restore refuses, the foreign inode survives with its
   own content and mode.
2. **Unit, in-place permission change at the new boundary.** Pause; `chmod` the destination to a
   different mode (same inode, same name, same link count); resume. Required: refusal, mutation
   intact. This is the Revision 5 construction moved one checkpoint later.
3. **Unit, unmodified pause.** Pause at the new boundary with no external change; resume. Required:
   the restore completes and publishes the recorded bytes and metadata. Without this, test 1 could
   pass by refusing everything.
4. **Unit, recorded deletion.** The record says the path must be absent; pause at the new boundary;
   create a file at the path; resume. Required: refusal and the new file survives. The deletion arm
   uses `unlinkat`, not a rename, so it needs its own case.
5. **Integration, end to end on the CLI binary.** The same construction as test 1 using
   `TRACEJIT_TEST_RESTORE_PAUSE_PATH` plus the new boundary name and the `.paused`/`.resume`
   handshake, asserting that the delivered mode equals a fresh native oracle's mode.
6. **Model check.** Add the new boundary to the `restore_crash` state machine in
   `scripts/modelcheck/check_state_machines.py` (14 states today) so an illegal transition out of it
   is caught mechanically, and keep the planted illegal state that the script already checks.

Two further obligations that are not tests:

- The new boundary name must be added to the documented list in
  `docs/OUTPUT_RESTORE_SEMANTICS.md` §"Reserved supervisor environment names" and to the comment at
  `crates/tracejit-cache/src/lib.rs:2241-2245`, because that list is the contract a harness reads.
- `PROJECT_STATE.md` must record that the window is now measurable, not that it is closed.

## 6. Why this needs separate approval

- It adds a branch to the hit path in production code. Every restore executes the call; only the
  environment variable decides whether anything happens.
- It widens the set of supervisor environment names that change product behaviour. That set is
  documented as reserved and is part of the contract (Phase AF2 removed a prefix exclusion precisely
  because of unsound interaction with the identity).
- It creates a new pause point that a harness can use to hold the restore open. The existing six
  points were each reviewed; a seventh deserves the same review, and the review should decide whether
  the deletion arm needs a separate name.
- Nothing in this repository may change under the TJ-T2 task, which is documentation only.

## 7. What this does not fix

- The input-side window (R-1). A new pause point for outputs does not observe inputs.
- Multi-output restores. The new boundary is per output, so a race across two outputs is still a
  sequence of per-output windows.
- The loss itself. Making the window observable is a prerequisite for a fix, not a fix.
