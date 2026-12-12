# TJ-T2 risk table

Three risks, ranked. Each has one grounding line in production code, one statement of status
(proven defect, suspected risk, or unsupported boundary), and one plan in `test-plans.md`.

Ranking rule: a risk scores high when it can change an observable result, is reachable without a
hostile actor, and has not already been measured. A risk that is real but already measured and
documented scores lower, because re-measuring it adds nothing.

Status after the executed plans (binary `SHA-256 8e1904ee…`, built from `ed18578`): **R-1 confirmed,
R-2 still suspected, R-3 proven but wrapper-level.**

- R-1 was **re-confirmed by execution**: Arm R was `Reused` and delivered the pre-mutation
  observation while the file on disk held the mutation (plan 1).
- R-2's race **ran 500 trials and found no gap** in the delivered observation. That does not clear it:
  the statistical form cannot attribute a destroyed foreign inode to the window. The design note is
  how that attribution would be obtained.
- R-3's effect is real but belongs to the wrapper, not to reuse: the cold arm reorders exactly as the
  reuse arm does. Its rank drops.

## Ranked risks

### R-1 — An input can change between the single guard pass and the restore

| | |
| --- | --- |
| Status | **Confirmed, proven defect.** Measured by the Phase AE experiment, and **re-confirmed by execution** on a binary built from `ed18578`. |
| Test status | Plan 1 **RUN — gap confirmed.** Arm R (`Reused`) delivered `len=32 h=90a8c200` while `input.txt` held the 15-byte mutation whose oracle is `len=15 h=a340ba67`. Arm D, the same mutation before the guard pass, was `Deoptimized`. See `test-plans.md` "Plan 1 result". |
| Grounding | `crates/tracejit-core/src/lib.rs:663` — `let guards = validate_all(&candidate.guards, options.guard_mode);` and `crates/tracejit-core/src/lib.rs:697` — `let restore = cache.restore_outputs(&candidate.outputs);`. Nothing validates again between those two statements. |
| Reachable without an attacker | Yes. Any concurrent writer — a build job, an editor, a second tool in the same pipeline. |
| Observable consequence | Cached stdout/stderr and restored files describe an input state that no longer exists; the run reports success (`Reused`). |
| Already measured | Yes, for a plain input: `docs/TOCTOU_CORRECTNESS_BOUNDARY.md` §2, row 4, decision `Reused`, old-input output, `undetected_stale_bytes: true`. |
| What is *not* measured | That the same interleaving survives the newer prepublication checks when the changed object is an **output destination** rather than an input, which is R-2's subject. |

R-1 is ranked first because it is the only path in the system that has produced a wrong hit against
a real binary with no attacker present, and because every other guarantee in the project is
conditional on it being described honestly.

### R-2 — The last destination check is not atomic with the rename

| | |
| --- | --- |
| Status | **Still suspected.** Both code facts are proven; the reachable interleaving is not, because the race was not run (no toolchain). Nothing in this follow-up moved it. |
| Test status | Plan 2 **RUN — no gap found in 500 trials.** 318 reuses matched the oracle exactly, 33 ended with a foreign inode written after publication, 146 refused, 3 aborted. Arm C showed the checkpoint refusal works: a foreign destination present at `after-all-backups` was refused and survived. The inode-loss question is still not decided. See `test-plans.md` "Plan 2 result". |
| Grounding 1 | `crates/tracejit-guards/src/permission.rs:543-548` — a created path's permission obligation is **not** validated against its live state (the comment gives the reason: the artifact restore establishes the final metadata, and the pre-state at guard time is whatever the previous run left). So a created output has no guard-level live check. |
| Grounding 2 | `crates/tracejit-cache/src/lib.rs:797` — `verify_destination_before_publication(output, plan.backups[index].as_ref())` is the only live check that looks at that path, and it runs inside the apply loop, after the backups and before the rename (`PROJECT_STATE.md`, P0-F1 R4-B7). Nothing observes the destination between that statement and the `rename`. |
| Grounding 3 | `crates/tracejit-cache/src/lib.rs:2241-2245` — the named pause boundaries are `before-intent`, `after-intent`, `after-first-backup`, `after-all-backups`, `cleanup-after-first-backup`, `before-intent-removal`. There is deliberately no per-output pre-rename point, so the gap cannot be paused in deterministically. |
| Observable consequence if the window is reachable | A foreign inode placed at the destination after the check is replaced by the record's content and the record's mode/ownership. This is the shape of `R5-B7-PREPUBLICATION-PERMISSION`, which Revision 5 refuses — because a check was added at the last checkpoint, not because the window was removed. |
| Already measured | Partly. Revisions 4 and 5 show a paused restore refuses a foreign replacement and an in-place `chmod` **at** a checkpoint. No experiment races the in-loop check itself. |
| Why suspected, not proven | Every existing experiment pauses at a checkpoint. None mutates between the checkpoint and the `rename`, so the residual gap is unmeasured, and it cannot be measured deterministically without a new hook (which would be a production change). |

### R-3 — A replayed run loses the interleaving of stdout and stderr

| | |
| --- | --- |
| Status | **Proven, wrapper-level.** All three arms were executed on a built binary: the direct run leaves `A1 B1 A2 B2`, and **both** TraceJIT arms (cold and reuse) leave `A1 A2 B1 B2`. The reordering is not replay-specific, so its rank drops below R-2. |
| Grounding | `crates/tracejit-cli/src/main.rs:586-589` — `io::stdout().write_all(&report.stdout)?; io::stdout().flush()?; io::stderr().write_all(&report.stderr)?; io::stderr().flush()?;`. All of stdout is emitted before any of stderr, in both arms. Native side: a direct execution of an alternating fixture leaves `A1 B1 A2 B2`; the replay can only leave `A1 A2 B1 B2`. |
| Observable consequence | A consumer that merges the streams (`> log 2>&1`, `|&`, a log collector that reads one pipe) receives a different byte sequence from a replay than from the real execution, even though each stream is byte-identical. Tools that parse such a log can then differ. |
| Why it is still not a broken promise | The same ordering applies to the `Executed` arm of the supervisor, so a run *under TraceJIT* has the same reordering. The divergence is against a direct execution, and `Obs(E)` is defined per stream, not across streams. |
| Already measured | Yes: `appendix.md` Appendix B and plan 3. No test **inside** the repository compares a merged-stream byte sequence; plan 3 would add one. |
| Why it ranks third | The blast radius is log content, not workspace state, the contract never promised cross-stream order, and plan 3 showed the cold arm is affected identically. |

Deliberately not in the top three: recorded-mtime replay (proven, reproduced, documented in
`docs/OUTPUT_RESTORE_SEMANTICS.md` §2 — already answered); inode identity of restored files
(explicitly excluded from `Obs(E)`, so it is a boundary, not a risk); cgroup pressure (unsupported,
and not constructible in the current harness without a delegated cgroup).

## Coverage of the merged studies

Question key:

1. Filesystem observation completeness
2. Permission and credential state
3. File lifetime and identity
4. Fork and exec behaviour
5. Concurrent mutation
6. Output replay
7. Cache invalidation and unsupported system effects

`●` answered · `◐` partly answered · `○` not addressed

| Study | Q1 | Q2 | Q3 | Q4 | Q5 | Q6 | Q7 | What it settled |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **TJ-R001** (`research/tj-r001/REPORT.md`) | ○ | ● | ● | ◐ | ○ | ○ | ○ | The permission-state contract over 39 declared sequences: umask (A1) and parent mode (A2) are each unsound alone; destination presence/mode are necessary for 27/22 sequences; `Kstar_stable` merges 13,264 pairs with 0 unsound; inode binding is observable, proved natively by the orphaned-vs-bound witness (inodes 531346/531347). Q4 is only the "tree shape" dimension (ablation A5: `fork_same` vs `parent`), not process semantics. |
| **TJ-Q001** (`research/tj-q001/qualification-report.md`) | ● | ● | ● | ◐ | ○ | ◐ | ◐ | Re-ran the 111-record observation-completeness campaign on the merged binary: 108 fully verified, 0 supported-contract incorrect hits, 4/4 planted mismatches, 26 verified positive hits. 14 minimal and 6 umask trials sound. Retired-inode and delete-recreate behaviours pass by identity. Q5 is explicitly *not* re-measured ("validate-to-restore TOCTOU for inputs … retained"); Q6 covers stdout/stderr/exit/content/permissions equality but not interleaving; Q7 is a list of retained boundaries, not a measurement. |
| **TJ-Q002** (`research/tj-q002/decision.md`) | ◐ | ● | ● | ◐ | ○ | ◐ | ○ | Model-to-production conformance on 48 frozen pairs: 77/77 native cases agree, 0 supported-contract incorrect hits, 14 verified reuses (5 read-only, 9 output-producing), cross-state positives 6 (5 latent `tree` dimension, 1 parent mode 0755 vs 0775) against a frozen threshold of 8 — decision **INCOMPLETE**, not a safety failure. Inode re-creation and redundant `chmod` reconstruction variants are sensitivity measurements only. |
| **P0-F1** (`docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`, `docs/P0_F1_PHASE_D_EVIDENCE.md`, `PROJECT_STATE.md`) | ◐ | ● | ● | ◐ | ◐ | ● | ◐ | Found and closed the mode-replay defect (7 counterexamples, restored 0644 vs fresh 0600). Added the ordered `PermissionTimeline`, typed `umask`, credential domain, per-obligation authorization, inode lifetimes with retired numbers, staged-metadata verification, and the prepublication recheck. Q1 is output-path only. Q4 is credential state at fork/exec (`clone`/`clone3` shared `fs_struct` from parsed flags), not child behaviour. Q5 is "window narrowed, not closed". Q7 is mount and filesystem identity only. |

### What the four studies therefore leave open

- **Q5** is measured for an input (TJ-Q001 inherits the Phase AE measurement) and for a destination
  mutated at a checkpoint (P0-F1 revisions 4 and 5). It is **not** measured for the gap between an
  in-restore check and the `rename`. That is R-2.
- **Q6** is measured per stream (TJ-Q001, P0-F1) and **not** across streams. That is R-3.
- **Q1** is measured on a fixed 111-specification population and on output paths. Writable
  `MAP_SHARED` and `io_uring` are refused by construction, not measured. Inherited-descriptor writes
  were settled by code reading in this follow-up (`appendix.md` Appendix A): supervisor-inherited
  fds are refused at start-up, in-tree inherited fds are captured as outputs, and a write to a
  regular-file stdin is classed as `Ipc` → `NONDETERMINISTIC`.
- **Q4** and **Q7** have no experiment of their own. Both rest on refusal: what the tracer cannot
  model becomes `Unknown`.
