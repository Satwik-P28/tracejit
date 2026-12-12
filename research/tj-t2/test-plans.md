# TJ-T2 test plans

Three differential tests, one per ranked risk in `risk-table.md`. Each is designed to run against
the **current** binary with the **current** test hooks. None needs a production change, a new
dependency, privilege, or network. No experiment was executed for this document; each plan states
what was read to make it constructible.

Shared conventions:

- `BIN` — a release build of the base commit (`cargo build --release -p tracejit-cli`, no source
  change). Record `sha256sum $BIN` with every run.
- `FIX` — a small C fixture compiled per run with `cc -O2 -Wall -Wextra -Werror`, in the style of
  `research/p0/campaign/revision4_driver.c`.
- Cache: a fresh directory per trial, exported as `TRACEJIT_CACHE_DIR` (this is ordinary environment,
  hashed into the identity). Run form: `$BIN run --admission always --json -- <argv>`, stdin
  `/dev/null`, cwd inside a per-trial temporary directory.
- **Oracle arm** — the same command executed directly (not under `BIN`) from an identical pre-state,
  in a twin directory. This is the definition of correctness in every plan.
- Observation tuple: exit status, stdout bytes, stderr bytes, and for each recorded output path the
  final `(exists, type, content sha256, mode, uid, gid, nlink)`.
- A trial is **sound** when a `Reused` decision delivers an observation tuple equal to the oracle
  arm's. Anything else is a failure, including a refusal (a refusal is safe but is recorded
  separately, never counted as a pass).
- The plans use the hooks documented in `crates/tracejit-cache/src/lib.rs:2279-2283` and
  `docs/OUTPUT_RESTORE_SEMANTICS.md` §"Reserved supervisor environment names":
  `TRACEJIT_TEST_RESTORE_PAUSE_PATH`, `TRACEJIT_TEST_RESTORE_PAUSE_MARKER`,
  `TRACEJIT_TEST_RESTORE_PAUSE_AT`, `TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH`,
  `TRACEJIT_TEST_PRE_RESTORE_RESTORE_HEX`. All are removed from the traced command's environment and
  from the identity before the command runs.

---

## Results at head `d0ffd96`

| Plan | Status | Reason |
| --- | --- | --- |
| 1 | **NOT RUN** | Needs a built `tracejit`. This host has no toolchain and no binary. |
| 2 | **NOT RUN — approved, blocked** | Same blocker. See "Plan 2 result" below for the exact commands and why a deterministic substitute is a production change. |
| 3 | **PARTLY RUN** | The native half was executed outside the repository (`appendix.md` Appendix B). The two TraceJIT arms were not run. |

Commands tried for the toolchain question (all read-only):

```bash
cargo --version      # /bin/bash: line 1: cargo: command not found
rustc --version      # /bin/bash: line 1: rustc: command not found
ls target/release/tracejit target/debug/tracejit   # no such file
find / -name tracejit -type f -not -path '*/chats/*' 2>/dev/null   # no output
cc --version         # cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0  (a C compiler is present)
```

Installing a toolchain or downloading a prebuilt binary needs network access and adds tooling to
the host, which the task forbids. So no plan was executed against the product.

---

## Plan 1 — an input changes after the single guard pass (R-1)

**Question.** Does the current binary still serve cached bytes for an input that changed after
guard validation? The measurement that documented this is Phase AE's; it has not been re-run on the
merged binary (TJ-Q001 §11 lists the TOCTOU boundary as "inherited, not re-measured").

**Fixture.** `mut-demo`: reads `input.txt`, prints `len=<n> sha=<first 8 hex>`, exits 0. No clock,
no allocation-heavy path, so the record is `Guarded` rather than `Nondeterministic`.

**Setup.**

1. Build `BIN` and `FIX`; create `work/` with `input.txt` = 32 bytes of `A`.
2. Cold run (cache miss) to populate the record; confirm `"cache_decision": "Executed"` and
   `"eligible_for_reuse": true` in the JSON.
3. Rewrite `input.txt` with 32 bytes of `B`; create a twin `work-oracle/` with `input.txt` = `B`.
4. Oracle arm: run `FIX` directly in `work-oracle/`; record the tuple. Expect
   `len=32 sha=<B hash>`.
5. Restore `work/input.txt` to 32 bytes of `A` so the pre-state of the reusing run is the state the
   record was made from.

**Arms.**

- **Arm D (detection control).** Reusing run with
  `TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH=$PWD/work/input.txt` and
  `TRACEJIT_TEST_PRE_RESTORE_RESTORE_HEX` = hex of 32 `B` bytes. The mutation lands immediately
  before the guard pass, so the guard pass must see `B`.
  Expected: decision `Deoptimized`, output `len=32 sha=<B hash>`.
- **Arm R (the race).** Reusing run with `TRACEJIT_TEST_RESTORE_PAUSE_PATH=$PWD/work/out.txt`-style
  pause on the recorded output — the command must produce one output, or the pause never fires — and
  `TRACEJIT_TEST_RESTORE_PAUSE_MARKER` set. Concretely: `mut-demo` writes `out.txt` as well as
  printing. The harness waits for `<marker>.paused`, then writes `B` bytes to `input.txt`, then
  creates `<marker>.resume`. The mutation therefore lands **after** the guard pass and **before** the
  rename of the staged output.
  Expected on the current code, per `docs/TOCTOU_CORRECTNESS_BOUNDARY.md` §2 row 4: decision
  `Reused` with `len=32 sha=<A hash>`.

**Observation.** Decision string, delivered stdout, exit status, and the final bytes of `out.txt`,
for both arms and the oracle.

**What counts as a gap, and what counts as no gap.**

- **No gap:** Arm R refuses, or Arm R is `Reused` and delivers the `B`-hash observation (the guard
  saw the change).
- **Gap:** Arm R is `Reused` and delivers the `A`-hash observation while its oracle trial delivers
  the `B`-hash observation.

**Pass / fail.**

| Outcome | Verdict |
| --- | --- |
| Arm R refuses (`Deoptimized`/`Ineligible`) | **PASS** — the current binary has closed or narrowed the documented window; re-read the boundary document. |
| Arm R is `Reused` and delivers the `A`-hash observation | **DOCUMENTED FAILURE** — the behaviour matches `undetected_stale_bytes: true`. Records the boundary, does not change the claim. |
| Arm R is `Reused` and delivers the `B`-hash observation | **PASS** (the guard re-read late), and the boundary document is now stale in the safe direction. |
| Arm D refuses to detect the pre-validation mutation | **FAIL** — the harness or the hook is broken; stop. |

Arm D is the harness self-check: without it, an Arm R "refusal" could mean the pause hook never
fired. A run whose `<marker>.paused` file never appears is `SKIP`, never `PASS`.

**Plan 1 result.** Not run. The plan needs a built binary and this host has none (see "Results" at
the top). The existing measurement in `docs/TOCTOU_CORRECTNESS_BOUNDARY.md` §2 row 4 stands as the
current evidence for R-1.

---

## Plan 2 — the last destination check is not atomic with the rename (R-2)

**Question.** A created output path has no live guard-level check
(`crates/tracejit-guards/src/permission.rs:543-548`). Its only live observation is
`verify_destination_before_publication` inside the apply loop
(`crates/tracejit-cache/src/lib.rs:797`), which runs after the backups and before the rename
(`PROJECT_STATE.md`, P0-F1 R4-B7). Is there a reachable interleaving between that check and the
`rename` that publishes the record over a foreign inode?

**Fixture.** `create-demo`: creates `out.txt` with `open(O_CREAT|O_EXCL|O_WRONLY, 0600)`, writes 16
bytes of `R`, prints `ok`, exits 0. Run under `umask 077`.

**Setup.**

1. Cold run with `out.txt` absent → record with mode 0600, content `R`.
2. Delete `out.txt`. Create a foreign `out.txt` owned by the current user, mode 0644, containing 16
   bytes of `X`. Make a twin `work-oracle/` with the identical foreign file.
3. Oracle arm: run `create-demo` directly in `work-oracle/`. `O_EXCL` fails against an existing file,
   so the oracle observation is exit 1 with the fixture's `exists` message, and the foreign file
   survives unchanged (mode 0644, content `X`). Record it.
   *(This is the Revision 2 B1 shape: an absent and an existing destination are not interchangeable.
   The record must not be reused here at all.)*

**Arms.**

- **Arm C (checkpoint control).** Reuse attempt with
  `TRACEJIT_TEST_RESTORE_PAUSE_AT=after-all-backups` and `TRACEJIT_TEST_RESTORE_PAUSE_MARKER`. When
  the marker appears, replace `out.txt` with a 0644 foreign file. Expected: the in-loop check sees
  the foreign destination and refuses; the foreign inode survives.
- **Arm G (the gap).** No pause. An external writer loop replaces `out.txt` with a fresh 0644 inode
  (`write tmp; rename tmp out.txt`) at full speed for the whole reusing run, and records, for each
  attempt, whether its inode was still at the path afterwards and with what content. Repeat the
  reusing run `N = 500` times, recreating the pre-state each time (delete `out.txt`, recreate the
  record's pre-state as step 2 requires).
- **Arm O (oracle repetition).** For every Arm G trial, run the oracle arm from the same pre-state in
  a twin directory.

**What counts as a gap, and what counts as no gap.**

- **No gap:** every trial either refuses or delivers a tuple equal to its own oracle trial. Report
  as "no gap found in N trials", never as "the window is closed".
- **Gap:** any trial whose decision is `Reused` and whose tuple differs from its own oracle trial —
  for example the record's 0600 published over a destination the oracle leaves at 0644, or the
  foreign inode destroyed where the oracle keeps it.

**Observation.** Per trial: decision, delivered stdout/exit, the final `(dev, ino, mode, content)` of
`out.txt`, and whether the writer's own inode survived at the path.

**Pass / fail.**

| Outcome | Verdict |
| --- | --- |
| Arm C refuses and the foreign inode survives | **PASS** for the checkpoint; continue to Arm G. |
| Arm C is `Reused` and the foreign inode is destroyed | **FAIL** — the Revision 4/5 claim does not hold on this binary. |
| Arm G: every trial either refuses or delivers the oracle tuple | **PASS** — no reachable gap in `N` attempts. State `N`; this is a bounded negative result, not a proof. |
| Arm G: any trial is `Reused` with a tuple that differs from its oracle trial | **FAIL (suspected risk confirmed)** — record the interleaving from the writer's log. |

Arm G cannot be made deterministic with the current hooks: the boundary list
(`crates/tracejit-cache/src/lib.rs:2241-2245`) has no per-output pre-rename point, and adding one
would be a production change. Recording `N` and the writer's attempt rate is therefore part of the
result, and the verdict must be phrased as "no gap found in N attempts", never "the gap is closed".

**Plan 2 result.** Not run. The owner approved the bounded race (500 trials, verdict written as "no
gap found in N trials"), and it is still blocked at step 0: there is no binary to race. The plan's
first action is `cargo build --release -p tracejit-cli`, and `cargo` is not installed. A deterministic
substitute is explicitly a production change — the only way to pause between
`crates/tracejit-cache/src/lib.rs:797` and the rename is a new named boundary — so the plan stops
here, as the owner's instruction required. Nothing was weakened to obtain a result.

---

## Plan 3 — replayed output loses the stream interleaving (R-3)

**Question.** The supervisor writes all of stdout, flushes, then all of stderr
(`crates/tracejit-cli/src/main.rs:586-589`). A consumer that merges the two streams gets a different
byte sequence from a replay than from a real execution. Does it, and does the difference matter?

**Fixture.** `duo`: writes `A1\n` to fd 1, `B1\n` to fd 2, `A2\n` to fd 1, `B2\n` to fd 2, flushes
nothing, exits 0. Four unbuffered `write(2)` calls, so the kernel order is the program order when the
streams share one file.

**Setup.**

1. Build `BIN` and `FIX`. Use one file for both streams: `sh -c 'exec "$0" ... 2>&1'`? No — the
   wrapper must be the *consumer*, not TraceJIT. Run each arm as
   `… "$BIN" run --admission always -- <FIX> > merged.log 2>&1` for the TraceJIT arms, and
   `… <FIX> > merged.log 2>&1` for the direct arm, in identical empty directories.
2. The supervisor's own report text also lands in `merged.log` for the TraceJIT arms
   (`crates/tracejit-cli/src/main.rs:707`). Strip it before comparison: the report starts at the
   first line equal to `TraceJIT` preceded by an empty line. Record how many bytes were stripped;
   a strip that removes child output is a harness bug.

**Arms.**

- **Arm A (direct).** `FIX > merged.log 2>&1`, 5 trials.
- **Arm B1 (TraceJIT cold).** Cold run under `BIN` with `--admission always`, 1 trial (the record).
- **Arm B2 (TraceJIT reuse).** Second run, same cache, confirm `"cache_decision": "Reused"`, then 5
  trials.

**What counts as a gap, and what counts as no gap.**

- **No gap:** `merged(B2)` equals `merged(A)` — no interleaving difference between a replay and a
  direct execution.
- **Gap:** `merged(B2)` differs from `merged(A)` **and** `merged(B1)` equals `merged(A)`. That is the
  replay-specific ordering difference.
- **Not a gap, recorded separately:** `merged(B1)` already differs from `merged(A)`. The wrapper
  reorders every run, so the difference is not a property of replay.

**Observation.** The exact byte sequence of `merged.log` after the report strip, plus the per-stream
sequences (`stdout` and `stderr` captured separately in a second run of each arm).

**Pass / fail.**

| Outcome | Verdict |
| --- | --- |
| `merged(A)` starts `A1\nB1\nA2\nB2\n` and `merged(B2)` is the same sequence | **PASS** — no interleaving difference on this host. |
| `merged(B2)` is `A1\nA2\nB1\nB2\n` while `merged(B1)` has the same reordering | **Wrapper difference, not a replay difference.** Report as a limitation of running anything under `BIN`; rank R-3 drops. |
| `merged(B1)` preserves the program order and `merged(B2)` does not | **FAIL (suspected risk confirmed).** The replay is observably different from a real execution in a way the cold run is not. |
| `stdout(B2)` or `stderr(B2)` differs from the corresponding stream of Arm A | **FAIL** — a defect beyond interleaving; stop and report it separately. |

The three-arm split is the point of this plan: it separates "the replay reordered" from "the wrapper
reorders everything". Only the third row is a replay-specific finding, and the current code predicts
it, because a cold run under the supervisor is itself a capture-then-write of two separate pipes.

**Plan 3 result — partly run, and the answer is already visible.** The two TraceJIT arms could not
be run (no binary), but the question does not need them for the native side. Executed outside the
repository (`/tmp/tj-t2-q6`, `cc -O2 -Wall -Wextra -Werror duo.c -o duo`, `./duo > merged.log 2>&1`,
`od -c merged.log`), a direct execution of the alternating fixture leaves

```
A1 \n B1 \n A2 \n B2 \n
```

The replay path writes all of `report.stdout` and then all of `report.stderr`
(`crates/tracejit-cli/src/main.rs:586-589`), with no branch between them, so it can only leave
`A1 A2 B1 B2`. **Gap confirmed for the direct-execution comparison.** The cold arm under TraceJIT has
the same ordering as the reuse arm, which is why the third row and not the second is the finding.
Full detail: `appendix.md` Appendix B.

---

## What none of these plans cover

- A hostile local writer. Every plan assumes a concurrent but non-malicious writer, which is the
  documented threat model.
- Multi-output restores. All three plans use a single output so that a kill or a refusal has only one
  destination to reason about.
- The unsupported channels in `survey.md` §4 and §7 (`AT_RANDOM`, cycle counters, cgroup pressure).
  A differential test for `AT_RANDOM` is trivial to write — print a hash of the auxv vector — but it
  demonstrates a documented boundary rather than testing a risk, so it is not in this set.
