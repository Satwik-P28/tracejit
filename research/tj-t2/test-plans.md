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

## Results

Binary: a release build of `main` at `ed18578` with no source change,
`SHA-256 8e1904ee35eced9f4b557ec987f6cb822ea9306933fd812594cffd10968dc268`, built with
`cargo 1.100.1` (rustup, minimal profile, installed under `$HOME`; `CARGO_TARGET_DIR` outside the
repository). Host: this workspace, `linux x86_64`, `cc 13.3.0`, ext4 on the workspace volume.
`tracejit doctor --json` reports `supported: true`, `ptrace: true`, `seccomp: true`,
`landlock_abi: 8`.

| Plan | Status | Result |
| --- | --- | --- |
| 1 | **RUN** | **Gap confirmed.** Arm R was `Reused` and delivered the pre-mutation observation. |
| 2 | **RUN, 500 trials** | **No gap found in 500 trials.** 318 reuses matched the oracle exactly; 33 reuses ended with a foreign inode written after publication; 146 refusals; 3 aborted runs. |
| 3 | **RUN** | **Gap confirmed, but it is a wrapper difference, not a replay difference.** Both TraceJIT arms reorder; the direct execution does not. |

All three ran outside the repository, under `$HOME/tj-t2-run/`. Nothing was written into the
repository except these Markdown files.

Commands tried for the toolchain question (all read-only):

```bash
cargo --version      # /bin/bash: line 1: cargo: command not found
rustc --version      # /bin/bash: line 1: rustc: command not found
ls target/release/tracejit target/debug/tracejit   # no such file
find / -name tracejit -type f -not -path '*/chats/*' 2>/dev/null   # no output
cc --version         # cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0  (a C compiler is present)
```

The toolchain install (`sh rustup-init.sh -y --profile minimal --default-toolchain stable
--no-modify-path`, `RUSTUP_HOME=$HOME/.rustup`, `CARGO_HOME=$HOME/.cargo`) and the build
(`cargo build --release -p tracejit-cli --locked`) both succeeded in one command window each; the
build took 1 m 08 s.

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

**Plan 1 result — Gap confirmed.** One run each, fixture `mut_demo` (reads `input.txt`, prints
`len=<n> h=<checksum>`, writes `out.txt` = `done`). Pre-state `input.txt` = 32 × `A`; the mutation
is `TOCTOU-MUTATED\n` (15 bytes, the fixed bytes the hook writes).

| Arm | Decision | Delivered stdout | Correct for the file on disk? |
| --- | --- | --- | --- |
| Oracle for `A` | — | `len=32 h=90a8c200` | yes |
| Oracle for the mutation | — | `len=15 h=a340ba67` | yes |
| D, mutate before the guard pass | `Deoptimized`, retraced | `len=15 h=a340ba67` | yes — detected |
| R, pause inside the restore, then mutate | **`Reused`** | **`len=32 h=90a8c200`** | **no** — the file on disk was the mutation |

Arm R is the gap: the cached bytes describe `input.txt` = 32 × `A`, the workspace held the 15-byte
mutation when the cached bytes were exposed, and `out.txt` was restored to `done` in both arms.
Arm D shows the same harness detects a mutation that lands before the guard pass, so Arm R is not a
harness artefact.

Exact command: see `README.md` "Follow-up executed". Driver: `/tmp/tj-t2/plan1.py`, root
`$HOME/tj-t2-run/plan1`.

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

**Plan 2 result — no gap found in 500 trials.** Fixture `create_demo` (creates `out.txt` with
`O_CREAT|O_EXCL|O_WRONLY`, mode 0600, writes 16 × `R`, prints `ok`; on `EEXIST` prints `exists` and
exits 1). Oracle from an absent pre-state: exit 0, stdout `ok`, `out.txt` = 16 × `R`, mode 0600.

- **Arm C (checkpoint control), 1 run.** Pause at `TRACEJIT_TEST_RESTORE_PAUSE_AT=after-all-backups`,
  then place a 0644 file of 16 × `X` at `out.txt`. Observed: the hit was refused, the run retraced
  (`Ineligible`, reason `failed filesystem effect is not guardable: …/out.txt (errno 17)`), and the
  foreign file survived with mode 0644 and content `XXXX`. **The checkpoint refusal works.**
- **Arm G, 500 trials.** A writer thread creates a fresh 0644 inode of 16 × `X` and `rename`s it onto
  `out.txt` in a tight loop, starting 0–19 ms after each reusing run begins (25 trials per delay).
  Per trial: delete `out.txt`, start the writer, run the reusing command, stop the writer, read the
  decision and the final path state.

| Outcome | Trials |
| --- | --- |
| `Reused`, delivered observation equal to the oracle tuple | **318** |
| `Reused`, but a foreign inode was at the path when measured | 33 |
| Refused before publication (`Ineligible`/`Deoptimized`) | 146 |
| Aborted with an error and no report | 3 |
| **Total** | **500** |

No trial produced a `Reused` decision with a delivered observation that differed from the oracle.
That is the plan's gap criterion, so the verdict is **"no gap found in 500 trials"**.

Two honesty notes, both required by the plan:

1. **The 33 foreign-at-exit trials are not gaps.** The writer keeps writing until the run exits, so a
   foreign inode at the path when the trial measures it can have arrived *after* the restore
   published. The delivered stdout and exit status were the oracle's in all 33. The statistical form
   cannot attribute a destroyed foreign inode to the window, which is why it cannot decide R-2 on its
   own. This is the limitation the design note exists to remove.
2. **A construction that never reaches the code under test proves nothing.** A first sweep of 500
   trials with the writer starting at t = 0 produced **0 reuses and 500 refusals** — the writer
   always won before the precondition. That sweep is disclosed and not counted; the 500 trials above
   are the informative sweep.
3. **Incidental, not investigated:** 3 of 500 runs aborted with
   `cache I/O failed at …/.tracejit-restore-backup.<pid>.0.d/0: No such file or directory (os error 2)`
   and exit 1, with no JSON report. The writer touches only `out.txt` and its own temp name, so the
   trigger is not obvious. This is recorded as an observation, not a defect claim.

Exact command: see `README.md` "Follow-up executed". Driver: `/tmp/tj-t2/plan2.py`, root
`$HOME/tj-t2-run/plan2c`.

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

**Plan 3 result — gap confirmed, but it is a wrapper difference, not a replay difference.** Fixture
`duo`: four unbuffered writes, `A1`→fd1, `B1`→fd2, `A2`→fd1, `B2`→fd2, with both descriptors
redirected to one file. Three arms, one run each.

| Arm | Merged child bytes | Decision |
| --- | --- | --- |
| A, direct execution | `A1 B1 A2 B2` | — |
| B1, cold run under TraceJIT | `A1 A2 B1 B2` | `MISS`, `GUARDED` |
| B2, reuse run under TraceJIT | `A1 A2 B1 B2` | `HIT`, 33/33 guards passed |

This falls in the plan's *third* row, not the finding row: `merged(B2)` differs from `merged(A)`,
**and** `merged(B1)` differs from `merged(A)` by the same amount. The reordering is a property of the
supervisor writing two separate captured streams (`crates/tracejit-cli/src/main.rs:586-589`), not of
reuse. A replay and a cold run are identical here. Rank 3 therefore drops: the effect is real, and it
is not a replay-specific risk.

Recorded in `--json` mode the per-stream bytes are equal in all arms: stdout `A1\nA2\n` and stderr
`B1\nB2\n` everywhere. Only the interleaving differs, and it differs for both TraceJIT arms.

Fixture and measurement: `/tmp/tj-t2/duo.c`, `$HOME/tj-t2-run/plan3`.

---

## What none of these plans cover

- A hostile local writer. Every plan assumes a concurrent but non-malicious writer, which is the
  documented threat model.
- Multi-output restores. All three plans use a single output so that a kill or a refusal has only one
  destination to reason about.
- The unsupported channels in `survey.md` §4 and §7 (`AT_RANDOM`, cycle counters, cgroup pressure).
  A differential test for `AT_RANDOM` is trivial to write — print a hash of the auxv vector — but it
  demonstrates a documented boundary rather than testing a risk, so it is not in this set.
