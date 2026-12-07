# P0: Independent observation-completeness audit (v0.3.0-beta.1)

Status: **blocking correctness finding raised; audit methodology corrected after review; investigation
PR; no production change made.**

| | |
| --- | --- |
| Reviewed base | `8718b9a466ac75d673c86a820af9726843d595ed` (verified equal to GitHub `main` with `git ls-remote`) |
| Branch | `research/p0-observation-completeness-audit` |
| Previous reviewed head | `bc1d1418d9be96e1cce66b7fbac3c72000c4804a` (this revision replaces it on the same branch) |
| Protocol (frozen before the campaign) | [`research/p0/PROTOCOL.md`](../research/p0/PROTOCOL.md), amendment in §12 |
| Original evidence (unchanged) | `research/p0/campaign/raw/results.jsonl`, `raw/summary.json`, `raw/environment.json`, `raw/minimal_repro.txt` |
| Recomputed original evidence | `research/p0/campaign/raw/recomputed-original/recomputed.json` |
| Amended campaign evidence | `research/p0/campaign/raw/run-a/`, `raw/run-b/` (complete records, both runs) |
| Matrix reports | `research/p0/campaign/raw/matrix-report.json` (schema, duplicates, amendments) |
| Reproductions | `research/p0/campaign/raw/minimal-repro/trials.txt`, `acceptance-mode.txt` |
| Production code changed | none |
| Existing tests changed | none |

This revision answers review `chatgpt-review-01.md` (CHANGES REQUIRED). The original raw evidence,
matrix and protocol are preserved byte-for-byte; corrected and additional cases live in a separately
hashed matrix amendment; the corrected campaign is in new evidence directories, never written over
the original.

## 1. Corrections applied

| Review finding | Change | Where the evidence is |
| --- | --- | --- |
| **B1** verdict precedence concealed a false hit | Verdicts are independent fields (`warm_result`, `decision_result`, `decision_correctness`, `outcome`, `observational_status`, `equivalence_scope`, `prediction`). A failed warm control never suppresses a decision-stage divergence. The five-row warm×decision×observation matrix is a unit test. | `campaign/p0_harness.py::classify`, `campaign/test_p0_harness.py::VerdictTests`, `raw/recomputed-original/recomputed.json` |
| **B2** oracle reconstruction used TraceJIT | The oracle pre-state is measured after the mutation, the cached workspace is removed, and B is rebuilt at the **same absolute path** with harness filesystem operations and **native fixture executions only** — no TraceJIT, no candidate cache. Every pre-state dimension is re-compared; a residual difference (including any timestamp) marks the case `reconstruction_inconclusive` instead of weakening the relation. | `campaign/run_campaign.py::replay_native`, `raw/run-a/results.jsonl` (`pre_decision_state`, `reconstructed_state`, `verdict.equivalence`) |
| **B3** comparator incomplete / unreadable files equal | Compares type, content, size, mode, uid, gid, nlink, in-workspace hardlink topology and nanosecond atime/mtime; `ctime` is the only excluded field, stated in every result. Unreadable content is `unverified` and never equality (`matches_unverified_content`, counted separately). Restored-output-mtime differences are distinguished from atime differences caused by two independent runs. | `campaign/p0_harness.py::measure`, `compare_states`, `compare_observations`; comparator self-tests |
| **B4** native oracle cannot certify controlled semantics | `equivalence_scope` per case: `native`, `controlled_unverified` (`CONTRACT-01`), `identity_isolation` (`CONTRACT-02`, `CONTRACT-06`). Actual activation of the requested contract is read from the decision report. | `matrix_v2.json`, `raw/run-a/results.jsonl` (`contract_requested`, `decision_contract`, `contract_activated`) |
| **B5** predictions, matrix schema, controls | Schema validation and deduplication report; malformed `RENAME-11` repaired in the amendment, duplicates annotated; every prediction evaluated per stage and per case; control satisfaction tracked separately from prediction accuracy; per-family control coverage published; restoration-state family gained two forced-invalidation controls after a successful warm hit. | `campaign/amend_matrix.py`, `raw/matrix-report.json`, `raw/run-a/summary.json`, `raw/recomputed-original/recomputed.json` |
| **B6** reproducer only compared modes | Every recipe asserts the recorded cold execution, the warm control, the decision-stage hit, guard success, reuse of a retained record, oracle success, identical content, and the exact modes; fixture/binary hashes printed. `--expect sound` is the acceptance mode for a future fix; `--trials 2` runs two independent trials. | `campaign/minimal_repro.py`, `raw/minimal-repro/trials.txt`, `acceptance-mode.txt` |
| Report L227 | Binary digest is SHA-256, not BLAKE3. | §7 |
| Report L158–160 | The suggestion to remove atime from metadata guards is **withdrawn** (see §4, F2). | §4 |
| Report L260–263 | "28 exact matches" corrected to the recomputed breakdown. | §2, §3 |
| Harness L628–634 | Evidence directories are immutable: `--out-dir` is required and an existing `results.jsonl` is refused. | `campaign/run_campaign.py::main` |
| Both campaign runs | `raw/run-a/` and `raw/run-b/` each contain all 111 complete records plus summary, environment and predictions. | §3 |
| Regression suite | Reported here as **complete**, not interrupted: 332 tests passed, 0 failed across 28 test binaries. | §7 |

## 2. Recomputed original campaign (no re-execution)

The 109 committed records were re-classified from the committed JSONL alone. Nothing was re-run and
nothing was rewritten. The recomputation reproduces the reviewer's counts exactly, including the
seventh counterexample the old verdict logic had filed as `control_failed`.

| Decision-stage outcome | Cases |
| --- | --- |
| Hits matching every measured core dimension | **26** |
| Hits whose only difference is the documented restored-mtime boundary | **2** |
| Supported-contract false hits | **7** |
| Planted userspace-only controls (detected; excluded from the soundness denominator) | **4** |
| Deoptimized | 55 |
| Executed (identity miss) | 12 |
| Ineligible / refused | 3 |
| **Total** | **109** |

- 39 admitted hits; 35 excluding planted controls. **Seven of those 35** show an output-mode
  divergence: 20% of the targeted non-planted hits, not a general TraceJIT error rate.
- 19 warm controls failed; **one** of those cases still reached a decision-stage hit. That case is
  `PROC-08`, the only verdict transition in the recomputation:
  `control_failed → false_hit`.
- `PROC-08`: cold `Executed`, warm `Deoptimized`, mutation deletes `log.txt` and changes the umask to
  `077`, decision **`Reused`** with **20/20 guards**, restored mode **0644**, fresh native mode
  **0600**. The decision reused the original cold record after the intervening warm execution had
  deoptimized — the interaction of an unobserved process attribute with multiple retained
  candidates.
- Prediction accounting for the original matrix: `RENAME-11` is uninterpretable in v1 (its
  `prediction` field holds prose), leaving 108 predictions. **18 decision-stage deviations** (the
  reviewer's count), 9 warm-only deviations and 1 observation-only deviation, 28 rows with any
  deviation. All are listed per case in `raw/recomputed-original/recomputed.json`.
- Two duplicate specifications were confirmed: `ALIAS-01`/`ORDER-03`, `RENAME-08`/`NEG-09`
  (107 distinct specifications).

## 3. Amended campaign

The amendment adds two restoration-state forced-invalidation controls after a successful warm hit
and tags the contract cases with the scope their conclusion may have. It keeps all 109 original
cases; the duplicates are annotated, not deleted.

| | |
| --- | --- |
| Records | **111** |
| Distinct specifications | **109** |
| Matrix | `matrix_v2.json`, amends `matrix.json` (`5a6b…e681c`), schema problems: **0** |
| Runs | `raw/run-a`, `raw/run-b`; verdicts, observations and prediction outcomes identical |
| Cases with an inconclusive reconstruction | **0** |
| `RESTORE-11` / `RESTORE-12` | warm `Reused`, decision `Ineligible` (refused): no reuse of a record whose destination became a directory / a symlink; control satisfied 2/2 |

Outcome counts (both runs):

| Outcome | Cases |
| --- | --- |
| Hits matching every measured core dimension | **27** |
| — of which also differing only in the documented restored output mtime | 7 |
| Controlled-execution hits: observation matches natively, **contract semantics unverified** | **1** |
| Supported-contract false hits | **7** |
| Planted userspace-only controls detected | **4** |
| Deoptimized | 55 |
| Executed (identity miss) | 12 |
| Refused (`Ineligible`/`UNKNOWN`/`NONDETERMINISTIC`) | 5 |
| **Total** | **111** |

Of the 39 hits, 20 match every compared field exactly, 7 match on core dimensions with only the
documented restored output-mtime difference, 1 is the controlled case whose observational
correctness a native oracle cannot certify, 7 are supported false hits and 4 are planted controls.
The 8 hits with a restored-output-mtime difference are `RENAME-12`, `FD-07`, `ORDER-07`,
`CONTRACT-01`, `CANDIDATE-04`, `CANDIDATE-05`, `RESTORE-01`, `PROC-05`. The two mtime-boundary cases
of the original run (`FD-07`, `CANDIDATE-06`) do not reproduce as differences under nanosecond
comparison and a faithful oracle: `FD-07` now shows the restored-output-mtime boundary on `out.bin`,
`CANDIDATE-06` matches exactly. The original second-truncated comparison had hidden seven further
restored-mtime differences, which this run now reports.

Prediction accounting across all three prediction fields: **30** rows with any deviation — 20 at the
decision stage (the 18 from the original 109 plus `RESTORE-11`/`RESTORE-12`, which predicted `DEOPT`
and were refused), 19 at the warm stage and 1 at the observation stage. Deviations are prediction
errors, reported per case; they are not product defects.

Per-family outcomes and control coverage:

| Family | Cases | Matching | False | Planted | No hit | Conservative | Positive hit | Forced invalidation | Isolation | Planted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `path_aliases` | 14 | 4 | 0 | 0 | 0 | 10 | 4/4 | 10/10 | — | — |
| `rename_unlink_recreate` | 12 | 2 | 0 | 0 | 1 | 9 | 2/3 | 9/9 | — | — |
| `descriptor_identity` | 8 | 2 | 1 | 0 | 0 | 5 | 2/3 | 4/4 | — | — |
| `read_write_ordering` | 10 | 3 | 0 | 0 | 1 | 6 | 3/4 | 6/6 | — | — |
| `metadata_control_flow` | 12 | 1 | 0 | 0 | 0 | 11 | 1/4 | 8/8 | — | — |
| `negative_lookups` | 10 | 1 | 0 | 0 | 1 | 8 | 1/1 | 9/9 | — | — |
| `runtime_contract` | 8 | 2 | 0 | 0 | 4 | 2 | 2/3 | 3/3 | 2/2 | — |
| `hidden_userspace` | 10 | 2 | 0 | 4 | 4 | 0 | 2/2 | 4/4 | — | 4/4 |
| `multiple_candidates` | 7 | 7 | 0 | 0 | 0 | 0 | 7/7 | — | — | — |
| `restoration_state` | 12 | 3 | 2 | 0 | 4 | 3 | 3/7 | 4/4 | — | — |
| `process_attributes` | 8 | 1 | 4 | 0 | 2 | 1 | 1/3 | — | — | — |
| **Total** | **111** | **28** | **7** | **4** | **17** | **55** | **28/41** | **57/57** | **2/2** | **4/4** |

Control satisfaction is **not** universal: 13 positive-hit controls were not satisfied, because the
preregistered prediction said the warm run would hit and it did not (`RENAME-07`, `FD-03`,
`ORDER-09`, `META-03`, `META-05`, `META-12`, `CONTRACT-05`, `RESTORE-02`, `RESTORE-04`, `RESTORE-05`,
`RESTORE-07`, `PROC-06`, `PROC-07`). All 57 forced-invalidation controls, both isolation controls and
all four planted controls were satisfied. `RESTORE-02` is a positive-hit control that failed *and* is
a supported false hit; both facts are reported.

## 4. Findings

### P0-F1 (blocking): the restored mode of an output is replayed from the record, not derived from the reuse-time pre-state

**Exact location.** `crates/tracejit-guards/src/lib.rs`, `Guard::OutputPrestate` (doc comment:
"timestamps, size, inode and content are not compared … an absent path and a writable regular file
are one class"); `crates/tracejit-cache/src/lib.rs` restoration applies the recorded
`OutputArtifact` metadata; execution identity in `crates/tracejit-core/src/lib.rs` lists executable,
argv, cwd, environment, runtime identity and contract, and has no `umask`.

**Failure mechanism.** Two inputs decide the mode a fresh execution leaves on a newly created
output: the creating process's `umask`, and — when the destination already exists — the
destination's own mode (`O_TRUNC` keeps it). Neither is observed:

* `umask` is not part of the recorded identity and has no guard, so a record made under one mask is
  reused under another;
* `OutputPrestate` compares only the pre-state *class* (absent/writable-regular vs other), so a
  destination whose mode changed still reuses;
* restoration then writes the **recorded** mode, which need not be the mode a fresh execution would
  produce.

**Seven independent reproductions** (identical stdout, stderr, exit status and output *content*;
the divergence is the output file's mode), each run twice with every precondition asserted
(`raw/minimal-repro/trials.txt`):

| Case | Paired pre-state | Restored mode | Fresh mode | Guards |
| --- | --- | --- | --- | --- |
| `PROC-01` | output deleted; `umask 022 → 077` | `0644` | `0600` | 17/17 |
| `PROC-03` | output deleted; `umask 022 → 002` | `0644` | `0664` | 17/17 |
| `PROC-04` | recorded under `umask 077`, reused under `022` | `0600` | `0644` | 17/17 |
| `PROC-08` | append creates the file; warm deoptimises; `umask 022 → 077` | `0644` | `0600` | 20/20 |
| `FD-06` | destination mode `0644 → 0600` | `0644` | `0600` | 19/19 |
| `RESTORE-02` | destination `0600` deleted before reuse | `0600` | `0644` | 19/19 |
| `RESTORE-03` | destination mode `0644 → 0755` | `0644` | `0755` | 19/19 |

`PROC-08` also verifies the intervening deoptimisation and that the decision reused a retained
earlier record rather than the warm invocation's execution.

Reproducer, harness-independent:

```
$ python3 research/p0/campaign/minimal_repro.py --trials 2
FD-06 trial 1: restored=0644 fresh=0600 guards=17/17 reused=913bc8e9926feef7 -> reproduced
PROC-08 trial 1: restored=0644 fresh=0600 guards=18/18 reused=92ea1df198dd9fc7 -> reproduced
RESTORE-03 trial 1: restored=0644 fresh=0755 guards=17/17 reused=eec37e2a1c1b7fa8 -> reproduced
…
14 trials passed with expectation=divergence
$ python3 research/p0/campaign/minimal_repro.py --expect sound --case PROC-01
PROC-01 trial 1: FAILED - modes disagree (0644 vs 0600); correction absent
```

The second command is the acceptance test a corrective commit must make pass; on this base it fails
by construction, which is what makes it a regression oracle rather than a printout.

**Why this is within the supported contract, not a documented exclusion.** Contract §1 defines a
correct reuse as exposing the observation a fresh execution "from the same pre-state" would have
produced, and defines the observation as `(stdout, stderr, exit status, declared output files with
content and metadata)`. §8 says a restored file carries its recorded mode and calls that
"observable", but the enumerated "Known correctness boundaries" in §11 do not include output mode;
§11.2 is about timestamps and build systems. `Guard::OutputPrestate`'s doc comment excludes mode as
a design decision in code, not in the authoritative contract, and says nothing about `umask`. The
contract is therefore internally inconsistent about this dimension, and the observed behaviour is an
incorrect hit under the definition in §1.

**Impact.** Metadata-only: content, stdout, stderr and exit status match the oracle in all seven
cases. The direction is not benign in either direction:

* **widening** — a file recorded under a permissive mask (or recorded from a pre-existing
  world-readable destination) is restored world-readable under a restrictive mask, so a producer of
  secret material can publish a wider mode than the caller's `umask` allows;
* **narrowing** — recorded `0600` restored where the caller expects `0644` breaks downstream
  readers; recorded `0644` restored where the caller had `0755` clears an executable bit
  (`RESTORE-03` is the inverse experiment, and `RESTORE-02` shows the record imposing a mode taken
  from a destination that no longer exists);
* build systems that consult mode are affected the same way as the documented mtime boundary.

**Required correction (not implemented; outside this assignment's authority).** Either:

1. add the file-creation mask to the execution identity (contract §2) **and** guard the
   destination's mode, so a divergent pre-state deoptimises; or
2. stop restoring mode: create/truncate with the recorded *request* mode under the current `umask`,
   which reproduces what the fresh execution would do.

Narrowing the correctness contract to exclude output permissions is **not** an acceptable
correction. A corrective change must also account for destination existence, ownership, directory
inheritance, applicable ACL behaviour and records retained from before the correction; adding
`umask` to the lookup key alone does not resolve the existing-destination counterexamples. Either
option needs a regression test with exactly the paired states above; `PROC-01`, `PROC-03`,
`PROC-04`, `PROC-08`, `FD-06`, `RESTORE-02`, `RESTORE-03` are ready to be adapted, and
`minimal_repro.py --expect sound` is the acceptance check.

### P0-F2 (non-blocking, withdrawn suggestion): atime in a metadata guard deoptimises after the command reads the file

`NEG-02` (`lstat` + `read` of an existing file) never reaches a warm hit:

```
guard    SymlinkMetadata
expected accessed_ns 1577836800000000000
actual   accessed_ns 1796670380849574129   (the cold run's own read updated atime)
reason   "file metadata changed"
```

Conservative, so not a correctness defect. **The earlier suggestion to remove atime from metadata
fingerprints is withdrawn**: a program can legitimately observe atime (`stat`), so excluding it
would be an unproven optimization. The behaviour is recorded as a conservatism, not as a defect and
not as a proposed change.

### P0-F3 (non-blocking): directory outputs are never reusable, and the contract does not say so

`RESTORE-04` and `PROC-02` (`mkdir` as the only effect) never produce a hit:

```
reason  "non-file output cannot be restored: …/outdir"
```

Fail-closed and correct, but this is a supported effect class in §3 ("write / create") whose
observable consequence cannot be replayed. It should be a stated boundary, not discovered by a user
or an audit. `RESTORE-11` now covers the adjacent case where a recorded file destination has become
a directory: the decision refuses (forced-invalidation control satisfied).

### P0-F4 (non-blocking, invalidated preregistered prediction): `append` and self-overwrite are read-modify-write

Five cases (`RENAME-10`, `FD-05`, `ORDER-09`, `CONTRACT-05`, `RESTORE-09`) predicted a warm hit for
`O_APPEND` and did not get one: the recorded output's bytes are also the next run's input, so the
second append correctly deoptimises. `ORDER-02` (`copy_in input.txt input.txt`) truncates its own
input and deoptimises on the `FileHash` guard. Together with the other warm-control failures and
`RESTORE-11`/`RESTORE-12` these are the campaign's prediction errors, not product defects, and they
are reported as such.

## 5. What the campaign did not falsify

No supported-contract false hit arose from any of the following, and each has at least one positive
hit and one forced-invalidation case in the evidence:

* **Path aliases** — symlink retarget onto identical bytes hits, onto different bytes deopts;
  hardlink surviving a rename or a path recreation hits (`ALIAS-07`, `ALIAS-08`) while a replaced
  alias deopts; `..` and directory-symlink spellings behave consistently.
* **Rename / unlink / recreate** — source bytes and preconditions are re-checked; a vanished source
  or a refused deletion deoptimises (`RENAME-01…09`).
* **Descriptor identity** — `fstat` projections of mode, size and `nlink` deoptimise when they change
  (`FD-01`, `FD-02`, `META-08`) and hit when they do not (`FD-03`, `FD-04`).
* **Read/write ordering** — write-before-read makes the pre-state irrelevant (`ORDER-04`), and a
  read-only destination makes the record non-reusable (`ORDER-05`, refused).
* **Metadata-dependent control flow** — executable-bit and size gates, directory mode, access checks
  and mtime printing all deoptimise on change (11 of 12 cases conservative, by design).
* **Negative lookups** — absence→presence deoptimises (`NEG-01`, `NEG-04`, `NEG-08`), stable absence
  hits (`NEG-03`).
* **Runtime-contract isolation** — native↔controlled records never match (`CONTRACT-02`,
  `CONTRACT-06`, both recorded as identity-isolation conclusions only), environment and
  TraceJIT-namespaced variables are identity (`CONTRACT-03`, `CONTRACT-07`, `HIDDEN-05`,
  `HIDDEN-10`), `--guard-mode fast` still re-checks content (`CONTRACT-04`). `CONTRACT-01`'s
  observation matches the native oracle but is reported as `unverified_contract_semantics`: a native
  oracle cannot certify controlled execution.
* **Hidden userspace** — `read` of an inherited stdin *file* is guarded/refused (`HIDDEN-07`); the
  only divergences are the planted RDTSC/`AT_RANDOM` controls, which §11.4 documents.
* **Multiple retained candidates** — 7 of 7 return-to-A sequences hit with the correct bytes,
  including environment and multi-dependency variants (`CANDIDATE-01…07`).

## 6. Acceptance criteria

| Criterion | Result |
| --- | --- |
| Zero unexplained incorrect hits within the supported contract | **Not met.** Seven incorrect hits, all explained by one mechanism and each reproduced twice; P0-F1 is blocking. |
| Every planted mismatch detected | Met: 4/4 end-to-end plants detected, plus the comparator self-tests. |
| Every required positive and invalidation control exercised | **Partially met, reported explicitly.** 57/57 forced-invalidation, 2/2 isolation and 4/4 planted controls satisfied; 28/41 positive-hit controls satisfied, the 13 failures listed in §3. |
| Oracle reconstruction independent of the system under test | Met: native-only reconstruction at the measured pre-state's absolute path; 0 inconclusive cases. |
| Contract-specific conclusions justified | Met: one controlled case carries `unverified_contract_semantics`; two are identity-isolation only. |
| No unsupported observation presented as verified equality | Met: unreadable content is `unverified`, atime and restored-mtime differences are reported separately from core equality. |
| No correctness mechanism weakened | Met: no production behaviour changed. |
| No production code changes | Met: the diff touches only `research/p0/`, this report and `PROJECT_STATE.md`. |
| Reproducible raw evidence committed | Met: both complete campaign runs, the recomputation, the amended matrix, the schema report and the reproduction logs. |
| Existing regression tests preserved and run to completion | Met: no test file modified; `cargo test --workspace` → 332 passed, 0 failed, 28 test binaries. |

## 7. Environment and provenance

Recorded with every case and once per run in `raw/run-a/environment.json` and
`raw/run-b/environment.json`:

| | |
| --- | --- |
| TraceJIT | `tracejit 0.3.0-beta.1`, release build, binary SHA-256 `988a872e435467a0e1c37a7f3bb5ee6d2af55b282d48c83894a62702927734aa` |
| Fixture driver | binary SHA-256 `c2b338a2c75c9af19a796cc8cf24774cc3623abc4b19505539e5eda9321507a7`, from `p0_driver.c` SHA-256 `f3f32802f77a035133f876a8a87865255684403dd89852ff241b9a39bdfaccb1` |
| Original case matrix | `5a6beae96d590ac2b806579b286f853e45262b8dfa413a933e7daada605e681c` (unchanged) |
| Amended case matrix | `bcf3ef6ee9cca9fca12af1825f53cd7fe85c57fbd0aa963222e6e14f8a83206a` |
| Harness | `run_campaign.py` `47f349903ddf1e29adb2f45e3d86d792ea291d7cbde4721dbce57b14cffb7f8d`; `p0_harness.py` `40ef6447e7c092da3ae7bccbae51b0cc8d9ea2d656be6ea4cbae9958aa77f1be` |
| Recomputed original evidence | `recomputed.json` `3d9738214be993ef48c0bd7444478dc4acc9bda15d6a522c22209cda95db8a44` |
| Run A records | `results.jsonl` `3d1830279de06d0e2ab60b9954cddab0c488d9eef30b8613074656f4819bf418` |
| Kernel | `7.0.0-38-generic`, `x86_64`, `yama.ptrace_scope=1` |
| libc | `755a371e86cc9f564ab54f66140747700fb0a103f698f659f2060f707897e09a` |
| Compiler | `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0` |
| Python | 3.12.3, 2 CPUs, local sandbox only |
| Regression suite | `cargo test --workspace` → 332 passed, 0 failed, 28 binaries, including `phase13_signal_semantics`. The suite inherits ignored signal dispositions in this environment; it was run with `SIGHUP/SIGINT/SIGQUIT/SIGTERM/SIGPIPE` reset to `SIG_DFL`. Without that reset it does not terminate; the earlier partial report of 158 passing tests was **incomplete**, not a pass. |

`--admission always` was used for every invocation; reuse is otherwise opt-in and no case would have
produced a hit. `GUARDED` reuse only: `--enforce`/`PROVEN` behaviour is out of scope.

## 8. Reproduction

```bash
git checkout research/p0-observation-completeness-audit
cargo build --release -p tracejit-cli
python3 research/p0/campaign/amend_matrix.py                     # matrix_v2.json + raw/matrix-report.json
python3 research/p0/campaign/run_campaign.py --selftest          # 26 harness tests
python3 research/p0/campaign/recompute_original.py               # recounts the 109 v1 records
python3 research/p0/campaign/run_campaign.py --out-dir raw/run-a # 111 records, ~7 s
python3 research/p0/campaign/run_campaign.py --out-dir raw/run-b # second complete run
python3 research/p0/campaign/minimal_repro.py --trials 2         # 7 counterexamples × 2 trials
python3 research/p0/campaign/minimal_repro.py --expect sound --case PROC-01  # acceptance mode
python3 /tmp/reset_signals.py cargo test --workspace              # full suite, 332 passed
```

`raw/results.jsonl` (v1) holds, per case: fixture id and seed, both pre-states, exact invocation,
classification, decision and reason, guard report with any failure, fresh oracle and cached
observation with hashes, every difference, and the environment block. `raw/run-a` and `raw/run-b`
hold the same for the amended campaign, plus the measured pre-decision state, the reconstructed
state, the equivalence result and the prediction evaluation. Evidence directories are never
overwritten: `run_campaign.py` refuses an existing `results.jsonl`.

## 9. What this does not establish

* It does not establish general execution equivalence, and it does not test the
  validation-to-restore race (contract §11.1), multi-output crash atomicity (§11.3), cache
  authenticity (§10) or `--enforce`/`PROVEN` promotion.
* The 55 conservative outcomes and 5 refusals are evidence of fail-closed behaviour *for these
  fixtures*, not a proof that no other missing obligation exists.
* The seven false hits are metadata-only; the campaign found no divergence in stream bytes, exit
  status or output content. Positive soundness evidence is limited to the 39 admitted hits described
  in §3 (20 exact, 7 with only the documented restored-mtime difference, 1 controlled but
  unverified, 4 planted detectors, 7 false).
* No fix is proposed as implemented. Corrective implementation requires the reviewer's authorisation
  after this PR.
