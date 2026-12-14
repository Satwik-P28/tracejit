# RV94 — independent review of PR #94 (B31–B34 record corrections)

Review file. This is not part of the record under review. It does not edit `REPORT.md`.

## Binding

| item | value |
| --- | --- |
| PR | Satwik-P28/tracejit#94, draft, base `main` `082cc980f2c5b3e8840a7f6a1176cb06ec8552ff` |
| head read through the API | `7eec096d8a88584d84ce49ea148841c03105ab4a` |
| head commit | single parent `082cc98`; "Record the B31–B34 boundaries in TJ-ADMIT-001" |
| files changed | 1 (`research/tj-admit-001/REPORT.md`), +102 / −16 |
| blob at that head | `61e5a5e008a275f63f3400f300dcc5347f882c95`, 90,872 bytes |
| sha256 of the file at that head | `2b2df2c2567256b81bcdba8522b150df6337bc38e7b33eaabf26375310a6c3cd` |

The blob sha and the sha256 were recomputed from the git object at `7eec096`, after the API read;
the working copy at `7eec096` hashes to the same sha256. Every check below is bound to that commit.

## 1. Scope

The diff changes one file. `git diff --name-status 082cc98 7eec096` prints
`M research/tj-admit-001/REPORT.md` and nothing else. The tree at `7eec096` differs from `main` in
that file only.

I read all five hunks:

* the §0 row "Can a bad bootstrap be undone?" — prose only, no number;
* §8.9 — the read-only cases, prose only;
* §13.3 — the read-only cases, prose only;
* §14.1 — `always` added as a non-reader of the stamp and the pending row;
* §15.1 — one added paragraph on the recovery window;
* §15.3 — the `not replayable` paragraph replaced;
* §15.8 — the B29 row's proof text corrected;
* the new §16.

No code, test, assertion, threshold, benchmark, evidence file or measured number moved. The numbers
in the changed hunks (289.38, 1,492.60, 670.62, 191.11, 35.61, 25 %) are byte-identical before and
after. The only finding whose text moved is B29, whose state stays CLOSED; the correction is the one
B32 requires. No frozen file, no earlier record, no `PROJECT_STATE.md`, and no negative result was
edited. **I found nothing that moved and should not have.**

## 2. B31 — the two read-only cases

Checked against the code, not against the record.

* `Cache::open` (`crates/tracejit-cache/src/lib.rs:444`) calls `prepare_root`, creates `objects` and
  `executions`, opens `db.sqlite3` read-write, and needs a writable database and directory for the
  schema stamp and WAL. A read-only **directory** stops it there, before any command. The run path in
  `crates/tracejit-core/src/lib.rs:369` opens the cache with `?`, so the CLI prints
  `tracejit: <error>` and exits 1 (`main.rs:255–258`).
* A read-only **database file** in a writable directory is a different failure: reads work, the
  claim insert (`begin_admission_evaluation`) fails, and the adaptive loop calls `run_direct`. That is
  the fail-closed fallback the record describes.

§8.9, §13.3 and §15.1 now state both cases. §8.9 says the boundary is the directory, not the file.
§13.3 and §15.1 say a read-only directory stops `always`, `auto` and `adaptive` at `Cache::open` with
no report and no output, and that `--admission never` is the only policy that runs. I found no
sentence that claims a native run where no command starts, and no claim of a capability the code does
not have.

Two notes, neither blocking:

* **§16.1, §8.9, §13.3, §15.1 — "no report and no output".** `main.rs` prints `tracejit: <error>` to
  stderr and exits 1. The record means no run report and no child output. That is true, but a reader
  can take "no output" as "silent". Say "no run report and no command output; the error is on stderr".
* **§16.1 — "Measured, there are two cases."** The record names no measurement. No test in the tree
  chmods a real database file or cache directory; the tests use `TRACEJIT_TEST_PENDING_FAIL` and
  `PRAGMA query_only=ON` (`cache/src/lib.rs:3519`). The two-case measurement is in the fifth review,
  not in a committed script. Name that source, or drop the word "measured".

## 3. B32 and B33

**B32.** `PHASE2D` and `not replayable` now occur only inside the two withdrawal sentences (§15.3 and
§16.2). No live sentence uses either. The §15.8 B29 row now says "reachable and untested", which is
the correction B32 asks for. The tracer still has a `not replayable` message
(`crates/tracejit-trace/src/linux.rs:3390`) for an inherited descriptor **other than 0**, or fd 0 with
no recorded stream; that is code, not a record claim, and the new §15.3 does not confuse the two.

**B33.** The record does not claim a hit. §15.1 says the first invocation after a killed restore
"does trace once ... It serves no hit and the record stays retired", and §16.3 repeats it. The code
agrees: `core:423` consumes the interrupted-restore flag and returns `execute_and_store` before
`find_candidates` and before the admission block. `always` never reads the stamp or the pending row:
the whole block sits inside `if options.admission != Admission::Always` (`core:471`), and `record_hit`
is skipped for `always` (`core:897`). §0, §14.1, §15.2 and §16.3 now agree on that.

One note, not blocking: **§15.1 and §16.3 say "then decides".** The code takes no admission decision
on that invocation. The recovery branch returns to `execute_and_store` before the admission block.
Say "then re-executes", not "then decides". As written, a reader can think the rule judged and
possibly stamped the record there.

## 4. B34 — what a green `ubuntu-22.04` leg means

The gate is the admission predicate: `output_filesystem_is_verifiable_for`
(`crates/tracejit-cli/tests/adaptive_admission.rs:376`) tests `supported_filesystem(&identity)` and
`idmap == MountIdMapping::Absent`, the same two conditions the classifier uses (`core:1636–1676`) and
`validate_filesystem` enforces at replay (`guards:1408–1426`). The file holds ten tests; exactly five
call `require_verifiable_output_filesystem` (lines 406, 499, 662, 731, 821), so "five skip" matches the
test file. A skipped test does return early and counts as passed, and §16.4 says so plainly. The
record does not use the skip as evidence of a pass on a capable host; it argues that a host which
could fail the assertion has a true gate. I accept that argument, with the test-filesystem risk the
record names.

**Blocker — §16.4 says the five skips are in the `ubuntu-22.04` log. They cannot be.** The
`ubuntu-22.04` legs are:

| workflow | job | workspace test command |
| --- | --- | --- |
| `phase11-matrix.yml:81` | `ubuntu-22.04 / … / debug` | `cargo test --locked --workspace --no-fail-fast` — **no `--nocapture`** |
| `phase11-matrix.yml:101` | `… / release` | `cargo test --locked --workspace --release --no-fail-fast` — no `--nocapture` |
| `research-reproduction.yml:45` | `verify (ubuntu-22.04)` | `cargo test --locked --workspace 2>&1 \| tee` — no `--nocapture` |

The only workspace step with `--nocapture` is `ci.yml:52`, and that job runs on **ubuntu-24.04**.
Cargo captures the stderr of a passing test, so the `RESULT … SKIP` lines do not appear in any
`ubuntu-22.04` log. The leg prints `test result: ok. 10 passed; 0 failed` and nothing about skips.
Therefore:

* "The `ubuntu-22.04` leg now reports five skips" is not true of a public step;
* "the workspace step runs with `--nocapture`, so they are in the log" is false for every 22.04 leg;
* the second bullet's "the five `SKIP` lines are the only difference" is the opposite of what CI
  shows: on 22.04 there is no visible difference at all.

Fix the claim. Either add a skip count or an annotation to the workflow (the repository already does
this for `RESULT sandbox SKIP` in `ci.yml:114`), or state that the legs give the same green summary
as a capable host and that the skip count is not in the log. Do not attribute the five-skip reading
to the 22.04 run.

The kernel string `6.8.0-1073-azure` is also the implementer's reading of a step log. I cannot see
that log (HTTP 403), and the fifth review states it could not see it either. The 6.15 mechanism does
match the code (`guards:1108–1270`: `STATMOUNT_SUPPORTED_MASK` and the two map bits, "before 6.15 …
yields `Unverified`"), but that is a code comment, not a run on 6.8.

## 5. Consistency of the whole report at this head

**Blocker — §9, last bullet.** "**A stamp that cannot be written is not durable.** The process
refuses the record from then on, but the next process can serve it once more; this record says so
instead of claiming a bound the storage cannot hold (§14.1)." This is now false. Under revision 5 the
stamp is not what bounds reuse: the pending claim is. If the stamp write fails, the claim was taken
and is not cleared, and the next process gets `PendingEvaluation` and runs natively (§13.3, §15.1,
`core:471–500`). §15.8 marks B19 CLOSED on exactly that. The bullet contradicts §13.3, §15.1, §15.8
and §16.3, and it cites a section its own header calls superseded. Keep the revision-4 result, but
mark it historical: "superseded by §15.1 — the next process is refused by the pending claim".

**Non-blocking — line 3.** "Status: research record, revision 5." §16 is titled "Revision 6". The
document's own status line does not name the revision it now contains.

**Non-blocking — §16.1.** "Measured" with no named command, file or review section (see §2 above).

Everything else is consistent with §16 and with B31–B34 that I checked: the §0 row, §3.4's stamp row,
§6's test names, §8.9, §13.3, §14.1, §15.1, §15.8 and §16. No claim in the report is marked with a
state outside LOCAL, PUBLISHED, REVIEWED or ACCEPTED; the record uses no state markers at all, and
"accepted head `e66aa11`" matches the fifth review's own verdict table for that head.

## 6. What I could not verify

* The CI step logs. The jobs API returns HTTP 403 without admin rights, and the check-run
  annotations at `e66aa11` hold only a Node.js deprecation warning. So I did not see the
  `ubuntu-22.04` run, the `6.8.0-1073-azure` kernel line, or a skip count. My finding in §4 comes from
  the workflow files at this head, not from the log.
* A kernel-6.8 or kernel-6.15 experiment. The 6.15 claim rests on the code's own comment and the
  man-pages reference the fifth review cites; I did not run either kernel.
* The chmod measurements for B31. I did not build the workspace or rerun them; I checked the code
  paths and the fifth review's report of them.
* The fifth review's overlayfs lab run (five SKIP lines, exit 0). I read its text, not a log.

## 7. What I need from the owner

1. §16.4: correct the "reports five skips" and `--nocapture` sentences, or add a skip count to the
   `ubuntu-22.04` job. Also mark the kernel string as the implementer's reading.
2. §9: mark the "not durable" bullet as superseded by §15.1.
3. Line 3: state revision 6.
4. Optional: name the measurement behind the two read-only cases in §16.1, and say "re-executes"
   instead of "decides" in §15.1 and §16.3.

## Verdict

**ACCEPT WITH CHANGES.** The four findings are recorded, the scope is clean, and B31, B32 and B33
match the code. Two text corrections block: §16.4's CI-log claim is false against the workflow files,
and §9 still states the revision-4 limit as current, against §13.3, §15.1 and §15.8. Both are record
text only; neither changes a code path, a number or a closed finding.

---

# RV94 follow-up — head `7d36fe7`

## Binding

| item | value |
| --- | --- |
| PR | Satwik-P28/tracejit#94, draft, base `main` `082cc980f2c5b3e8840a7f6a1176cb06ec8552ff` |
| head read through the API | `7d36fe7a448b8a404a45d0b4dcaf398ef17ff023` |
| head commit | parent `7eec096d8a88584d84ce49ea148841c03105ab4a`; "Correct the B34 log claim and mark the revision-4 limit superseded" |
| PR state | 2 commits, 1 file, +119 / −20, draft, 9 check runs, all `success` |
| this round | `REPORT.md` only, +32 / −19 |
| blob at that head | `23889a90d6bf40c1666586199e812c3bb8fa5801`, 92,248 bytes |
| sha256 of the file at that head | `b0ae14069440c500705675f9514a1a8ba7a7c98628c0c11a1560a99d299fb347` |

The blob and the sha256 were recomputed from the git object at `7d36fe7`, after the API read. The
working copy at that head hashes to the same sha256.

## 1. Scope of this round

`git diff --name-status 7eec096 7d36fe7` prints one file: `research/tj-admit-001/REPORT.md`. The
whole PR against `main` still touches that file only.

The round edits prose in ten places: the status line, §8.9, the §9 bullet, §13.3, §15.1 (two
sentences), §16.1 (opening and one bullet), §16.3 (one sentence) and §16.4 (two bullets). No code, no
test, no assertion, no threshold, no benchmark, no evidence file, no `PROJECT_STATE.md` and no earlier
record moved. Every number in the touched hunks is unchanged; the only numerals are the same 6.15,
6.8.0-1073-azure, "10 passed" and "five" that the record already carried. No closed finding changed
state, and the B29 row in §15.8 is untouched by this round.

## 2. Blocker 1 — §16.4 log claim: CLOSED

The settling sentence: "So no `ubuntu-22.04` log holds a `RESULT … SKIP` line, and the five-skip
reading comes from the fifth review's overlay file system lab run (§47), not from a 22.04 CI log."
The second bullet adds: "The only workspace step that passes `--nocapture` is `ci.yml`, and it runs on
`ubuntu-24.04`."

I checked both against the workflow files at this head:

* `phase11-matrix.yml:81` and `:101` — `ubuntu-22.04` debug and release, no `--nocapture`;
* `research-reproduction.yml:45` — `verify (ubuntu-22.04)`, no `--nocapture`;
* `ci.yml:52` — the only workspace step with `--nocapture`, on `ubuntu-24.04`.

The record now names those three 22.04 steps, says cargo captures the stderr of a passing test, and
attributes the five-skip reading to the lab run. The kernel string is labelled as the implementer's
reading. I could not read the CI log (HTTP 403), so I cannot add an observation of my own.

**Is the correction enough, without a skip count?** Yes, for this record. No artefact in the repository
or in the public run data shows the 22.04 `SKIP` lines; there is nothing to cite. Adding a count or an
annotation is a `.github/workflows` change, which this PR is not allowed to make. The record now states
the limit instead of inventing evidence, which is the standard the rest of the document holds.

One residual note, not blocking: the bullet still says "so five tests take the skip branch and five
execute" about the 22.04 runner. That is an inference — kernel reading, then the 6.15 requirement, then
five skips — not an observation on that runner. "Would take" is stricter than "take". The record gives
the reader every piece of the inference and says the kernel string is unobserved, so I do not block on
it.

## 3. Blocker 2 — §9 bullet: CLOSED

The settling sentences: "**Superseded by §15.1:** under revision 5 the pending claim, not the stamp,
bounds reuse, so with the claim taken and not cleared the next process answers `PendingEvaluation` and
runs natively (§13.3, §15.1, §16.3). The revision-4 result is kept as a result, not as the current
bound."

The revision-4 result is kept and marked historical. The §14.1 citation is gone. The claim matches
`core:471–500`: `admission_block` returns `PendingEvaluation` and the loop calls `run_direct`. §9 no
longer contradicts §13.3, §15.1, §15.8 or §16.3.

## 4. Non-blocking notes

| note | state | settling text |
| --- | --- | --- |
| §15.1, §16.3 "then decides" | **CLOSED** | both now say "then re-executes", which matches `core:423` returning `execute_and_store` before the admission block |
| §16.1 "Measured, there are two cases" | **CLOSED** | "There are two cases. This section reasons from the code, not from a committed measurement … The fifth review (`research/tj-admit-001-review.md` §44) reports both cases; no test in this tree chmods a real database file or cache directory." I checked the tree: no test chmods `db.sqlite3` or a cache root; the tests use `TRACEJIT_TEST_PENDING_FAIL` and `PRAGMA query_only=ON` |
| "no report and no output" | **CLOSED** | §8.9, §13.3, §15.1 and §16.1 now say "no run report and no command output" and name `tracejit: <error>` on stderr; `main.rs:255–258` does print that line and exits 1 |
| line 3 "revision 5" | **CLOSED** | line 3 says revision 6, and the §16 heading agrees |

## 5. Consistency of the whole report at `7d36fe7`

I read all 1,163 lines. The edited sentences agree with each other, with §13.3, §15.1, §15.8 and §16.3,
and with the code paths I checked before. I found no new contradiction, no stale cross-reference and no
section number that does not exist. The review's §44 and §47, cited by §16.1 and §16.4, exist in
`research/tj-admit-001-review.md` at `906d2c2`.

One claim is marked with a provenance outside the four states: §16.4, "The `6.8.0-1073-azure` kernel
string is the implementer's reading of the runner, not an observation in this record." The label is
honest, but it is not LOCAL, PUBLISHED, REVIEWED or ACCEPTED. If the convention is strict, write
"LOCAL (implementer's reading of the runner)" or "unverified in this record". Not blocking: the sentence
already tells the reader exactly what the claim rests on.

## 6. What I could not verify

* The CI step logs (HTTP 403). My workflow conclusions come from the files at this head, not from a run.
* Kernel 6.8 and kernel 6.15 behaviour.
* The chmod cases for B31 and the fifth review's overlayfs lab run. I read their text, not a log.
* I did not build or run the workspace; this PR changes documentation only.

## 7. Verdict for `7d36fe7`

**ACCEPT.** Both blockers are closed by the text that settles them, every non-blocking note is closed,
and the round stays inside one documentation file. The record at `7d36fe7a448b8a404a45d0b4dcaf398ef17ff023`
is clear for the owner's merge decision. I make no merge decision myself and I did not merge or push to
the reviewed branch.
