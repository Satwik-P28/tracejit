# P0: Independent observation-completeness audit (v0.3.0-beta.1)

Status: **blocking correctness finding raised; audit precision corrected after two reviews;
investigation PR; no production change made.**

| | |
| --- | --- |
| Reviewed base | `8718b9a466ac75d673c86a820af9726843d595ed` (verified equal to GitHub `main` with `git ls-remote`) |
| Branch | `research/p0-observation-completeness-audit` |
| Prior reviewed heads | `bc1d1418d9be96e1cce66b7fbac3c72000c4804a`, `576d784d98d237331497bead9b8487cac5a450bc` (this revision replaces the second on the same branch) |
| Tested source tree for the corrected runs | `ea5683fda998aab1849aa811af3bb65dfd9b503f`, tracked worktree clean at run time |
| Protocol | [`research/p0/PROTOCOL.md`](../research/p0/PROTOCOL.md), amendments in §12 and §13 |
| Original evidence (unchanged) | `research/p0/campaign/raw/results.jsonl`, `raw/summary.json`, `raw/environment.json`, `raw/minimal_repro.txt` |
| Recomputed original campaign | `research/p0/campaign/raw/recomputed-original/recomputed.json` |
| Amended campaign, version 2 (preserved) | `research/p0/campaign/raw/run-a/`, `raw/run-b/`; reclassified in `raw/recomputed-amended/` |
| Corrected campaign, version 3 | `research/p0/campaign/raw/run-c/`, `raw/run-d/` |
| R3 control-population recomputation | `research/p0/campaign/raw/recomputed-r3/` |
| Reproductions | `research/p0/campaign/raw/minimal-repro-v2/results.json`, `trials.txt`, `acceptance-mode.txt` |
| Matrix reports | `research/p0/campaign/raw/matrix-report.json` |
| Production code changed | none |
| Existing tests changed | none |

This revision answers review `chatgpt-review-02.md` (CHANGES REQUIRED) without repeating the
investigation. All historical evidence is preserved byte-for-byte; the corrected campaign is stored
in new directories and the earlier amended runs are reclassified, not rewritten.

## 1. Corrections applied in this revision

| Review item | Change | Evidence |
| --- | --- | --- |
| **R2-1** unverified reconstruction accepted as valid | `reconstruction_status()` now returns `reconstruction_partial_unverified_content` when content equality is unknown. A partial case is excluded from verdict counts, never presented as verified. Regression test: an otherwise matching reconstruction with unreadable content must not be `valid`. The three affected cases are accounted for explicitly (§3). | `p0_harness.py::reconstruction_status`, `test_p0_harness.py::ReconstructionTests`, `raw/run-c/results.jsonl` |
| **R2-2a** hardlink cardinality is not topology | Every manifest entry records `dev`, `ino` and a canonical sorted `link_group`; the comparator compares the group, so `{a,b},{c,d} → {a,c},{b,d}` is detected even though every count is 2. Regression test plants exactly that permutation. | `p0_harness.py::measure`, `HardlinkTopologyTests` |
| **R2-2b** timestamp classification too broad | Timestamps are compared at ns and classified by whether the path was written by the decision or the fresh execution: `output_timestamp_differences` (documented restored-output boundary), `measurement_induced_atime_differences` (two independent runs read the same input), `unexplained_timestamp_differences` (reported, never claimed as equality). Core-dimension equality and full observational equality are separate fields (`decision_correctness` vs `observational_equality`). Tests cover output mtime-only, output combined, input atime-only, input mtime-only and input combined. | `p0_harness.py::modified_paths`, `compare_observations`; `TimestampAccountingTests`, `ModifiedPathTests` |
| **R2-3** inflated control satisfaction | A forced-invalidation control is `demonstrated_invalidation` only when a warm hit preceded non-reuse; otherwise it is `non_reuse_without_warm_hit` and does **not** count as satisfied. Positive hits are `verified_positive_hit` only when the observation is verified on every dimension; unverified ones are reported separately. Tests cover all statuses. Recomputed A/B show 11 forced-invalidation cases that the previous rule counted but that never had a warm hit — exactly the review's finding. | `p0_harness.py::evaluate_prediction`, `ControlStatusTests`, `raw/recomputed-amended/` |
| **R2-4** acceptance mode rejected a correct fix | `--expect divergence` and `--expect sound` are separate predicates. Divergence requires an actual incorrect hit (`Reused`), a permissions-only difference and the tabulated modes; `PROC-08` must reuse the cold record and not the intervening warm record. Sound accepts a matching hit **or** a matching conservative re-execution/deopt/refusal, and rejects errors, failed commands, observation mismatches and permission mismatches. The fixture is rebuilt from source on every invocation; results are machine-readable with execution IDs and provenance. Unit tests reject an incorrect hit and accept correct re-execution. | `minimal_repro.py::divergence_accepts/sound_accepts`, `AcceptanceTests`, `raw/minimal-repro-v2/` |
| **R3-1** verified and partial control populations merged | `control_accounting()` aggregates control statuses separately for fully verified and partially reconstructed cases, and reports the 46 observed warm-hit-to-non-hit transitions as a labelled total, not as a verified-control count. Family buckets carry both populations. Regression test: a partial demonstrated invalidation cannot enter the verified aggregate. | `p0_harness.py::control_accounting`, `ControlAccountingTests`, `raw/recomputed-r3/` |
| **R3-2** controlled hit credited as a verified positive | `evaluate_prediction` now takes the equivalence scope; a positive-hit control with matching core dimensions under `controlled_unverified` is `positive_hit_unverified_equivalence`, not `verified_positive_hit`, and is reported apart from native positives. Regression test covers exactly that combination. | `p0_harness.py::evaluate_prediction`, `ControlStatusTests`, `ControlAccountingTests` |
| **R3-3** acceptance still required cold eligibility | Cold-admission assertions (`Executed`, reusable classification, eligible) moved inside the defect branch. Acceptance uses an integrated per-trial path that permits a correction to refuse admission from the cold invocation onward, requires a successful oracle, an actually present expected output, matching streams/exit/content/permissions, and the recipe's expected fresh mode. Missing outputs cannot compare as two `None`s. Integrated tests simulate a conservative cold refusal followed by correct execution, and reject incorrect reuse, missing output and wrong mode. | `minimal_repro.py::sound_trial_accepts`, `IntegratedAcceptanceTests` |
| Provenance qualification | Runs record `repo_head`, `worktree_clean` and the changed tracked files. `run-c`/`run-d` were produced from the clean `ea5683f` tree; `run-a`/`run-b` were produced from `576d784` **plus** four modified harness files, and are described that way everywhere in this report — never as clean exact-head runs. | `raw/run-c/environment.json`, `raw/run-a/environment.json` |

## 2. Recomputed original campaign (unchanged, no re-execution)

The 109 committed v1 records re-classified from the JSONL alone; nothing re-run, nothing rewritten:

| Decision-stage outcome | Cases |
| --- | --- |
| Hits matching every measured core dimension | **26** |
| Hits whose only difference is the then-recorded mtime boundary (second-truncated comparator) | **2** |
| Supported-contract false hits | **7** |
| Planted userspace-only controls (detected) | **4** |
| Deoptimized | 55 |
| Executed (identity miss) | 12 |
| Ineligible / refused | 3 |
| **Total** | **109** |

- 39 admitted hits; 35 excluding planted. **Seven of 35** show an output-mode divergence: 20% of the
  targeted non-planted hits, not a general TraceJIT error rate.
- 19 warm controls failed; one of those still reached a decision-stage hit — `PROC-08`, the only
  verdict transition: `control_failed → false_hit` (cold `Executed`, warm `Deoptimized`, mutation
  deletes `log.txt` and sets umask `077`, decision `Reused` with **20/20 guards**, restored `0644`
  against a fresh `0600`).
- Prediction accounting: `RENAME-11` is uninterpretable in v1 (prose in `prediction`), leaving 108
  predictions; **18 decision-stage deviations** (the reviewer's count), 9 warm-only, 1
  observation-only, 28 rows with any deviation.
- Duplicate specifications confirmed: `ALIAS-01`/`ORDER-03`, `RENAME-08`/`NEG-09` (107 distinct).

## 3. Corrected campaign (version 3)

| | |
| --- | --- |
| Records | **111** (109 distinct specifications) |
| Matrix | `matrix_v2.json` (amends `matrix.json`, `5a6b…e681c`), hash `bcf3ef6e…83206a`, 0 schema problems |
| Runs | `run-c`, `run-d`; identical counts, equality buckets and verdicts on all 111 records |
| Fully reconstructed and counted | **108** |
| Partially reconstructed (content unverified), excluded from counts | **3**: `META-01`, `META-10`, `NEG-05` |
| Reconstruction differences / timestamp differences / hardlink-topology differences | 0 / 0 / 0 |
| Tested source tree | `ea5683fda998aab1849aa811af3bb65dfd9b503f`, tracked worktree clean |
| Control accounting | recomputed without re-execution under the R3 rules: `raw/recomputed-r3/run-c.json`, `run-d.json` (and `run-a.json`, `run-b.json`) |

### 3.1 Outcomes on the 108 fully reconstructed cases

| Outcome | Cases |
| --- | --- |
| Hits matching every measured core dimension | **27** |
| Controlled-execution hit: observation matches natively, **contract semantics unverified** | **1** (`CONTRACT-01`) |
| Supported-contract false hits | **7** |
| Planted userspace-only controls detected | **4** |
| Deoptimized | 52 |
| Executed (identity miss) | 12 |
| Refused (`Ineligible`/`UNKNOWN`/`NONDETERMINISTIC`) | 5 |
| **Total** | **108** |

The three excluded cases were all conservative (warm hit, decision `Deoptimized`) and are in the
raw evidence with `reconstruction_partial_unverified_content`; excluding them cannot hide a hit.

### 3.2 Timestamp accounting for the 39 hits

| Category | Cases |
| --- | --- |
| Diverged (7 supported false hits + 4 planted controls) | 11 |
| Differ only in documented restored-output timestamps (mtime and/or atime on a written path) | **13** |
| Differ only in measurement-induced input atime (both runs read the same file) | **15** |
| Bit-equal on every compared field, including timestamps | **0** |
| Unexplained timestamp difference | **0** |
| Unverified content | 0 |

The 13 output-boundary hits: `CANDIDATE-04`, `CANDIDATE-05`, `CONTRACT-01`, `FD-04`, `FD-07`,
`ORDER-04`, `ORDER-07`, `PROC-05`, `RENAME-11`, `RENAME-12`, `RESTORE-01`, `RESTORE-06`,
`RESTORE-10`. The review named five of these (`RENAME-11`, `FD-04`, `ORDER-04`, `RESTORE-06`,
`RESTORE-10`); each is a written-path mtime+atime difference, now classified as a documented
boundary rather than left unaccounted. `CANDIDATE-06` differs only by input atime and is
`measurement_induced_atime_only`; the earlier statement that it "matches exactly" is withdrawn.

### 3.3 Control accounting

Control populations are reported separately for fully verified and partially reconstructed cases
(review R3-1), and a controlled-execution hit is not counted as a verified native positive
(review R3-2). These counts come from `raw/recomputed-r3/` and require no re-execution.

**Verified reconstruction population (108 cases)**

| Control | Recorded | Total |
| --- | --- | --- |
| Positive hit, native core match verified on every dimension | **27** | 41 |
| Positive hit, controlled execution, observational equivalence **unverified** (`CONTRACT-01`) | **1** | 41 |
| Positive hit, failed (preregistered prediction that did not hit) | **13** | 41 |
| Forced invalidation, demonstrated (warm hit then decision-stage non-reuse) | **43** | 54 |
| Forced invalidation, non-reuse without a warm hit (not an invalidation) | **11** | 54 |
| Contract isolation | **2** | 2 |
| Planted mismatch detected | **4** | 4 |

**Partial reconstruction population (3 cases: `META-01`, `META-10`, `NEG-05`)**

| Control | Recorded | Total |
| --- | --- | --- |
| Forced invalidation, observed warm-hit-to-non-hit transition | **3** | 3 |

The **46** observed invalidation transitions are 43 verified + 3 partial. They are the cases where
a warm hit was followed by decision-stage non-reuse; they are not 46 verified controls, and the
3 partial cases are excluded from every verified aggregate. `CONTRACT-01` is genuine evidence that
reuse occurred, but the native oracle cannot certify a controlled execution's observation, so it is
not evidence of controlled observational equivalence.
Per family (verified `+partial` cases; `P` = native verified + controlled-unverified / positive-hit
controls, with failures; `I` = demonstrated invalidations / forced-invalidation cases in the
verified population):

| Family | Cases | Matching | False | Planted | No hit | Conservative | P | I |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `path_aliases` | 14 | 4 | 0 | 0 | 0 | 10 | 4/4 | 10/10 |
| `rename_unlink_recreate` | 12 | 2 | 0 | 0 | 1 | 9 | 2/3 (1 failed) | 5/9 |
| `descriptor_identity` | 8 | 2 | 1 | 0 | 0 | 5 | 2/3 (1 failed) | 3/4 |
| `read_write_ordering` | 10 | 3 | 0 | 0 | 1 | 6 | 3/4 (1 failed) | 4/6 |
| `metadata_control_flow` | 10+2 | 1 | 0 | 0 | 0 | 9 | 1/4 (3 failed) | 6/6 (+2/2 partial) |
| `negative_lookups` | 9+1 | 1 | 0 | 0 | 1 | 7 | 1/1 | 6/8 (+1/1 partial) |
| `runtime_contract` | 8 | 2 | 0 | 0 | 4 | 2 | 1+1u/3 (1 failed) | 3/3 |
| `hidden_userspace` | 10 | 2 | 0 | 4 | 4 | 0 | 2/2 | 4/4 |
| `multiple_candidates` | 7 | 7 | 0 | 0 | 0 | 0 | 7/7 | — |
| `restoration_state` | 12 | 3 | 2 | 0 | 4 | 3 | 3/7 (4 failed) | 2/4 |
| `process_attributes` | 8 | 1 | 4 | 0 | 2 | 1 | 1/3 (2 failed) | — |
| **Total** | **111** | **28** | **7** | **4** | **17** | **52** | **27+1u/41 (13 failed)** | **43/54** |

The 13 unsatisfied positive controls are `RENAME-07`, `FD-03`, `ORDER-09`, `META-03`, `META-05`,
`META-12`, `CONTRACT-05`, `RESTORE-02`, `RESTORE-04`, `RESTORE-05`, `RESTORE-07`, `PROC-06`,
`PROC-07`. `RESTORE-02` is both a failed positive-hit control and a supported false hit; both facts
are reported.

Prediction accounting is unchanged: **30** rows with a deviation — 20 decision-stage, 19 warm-stage
and 1 observation-stage. Deviations are prediction errors, reported per case, not product defects.

### 3.4 Claims from the previous revision that are withdrawn

| Previous claim | Corrected statement |
| --- | --- |
| "all 111 reconstructions established" | 108 fully reconstructed; 3 partial because input content was unreadable, excluded from counts and listed |
| "8 mtime-boundary hits" | 13 hits differ only in documented restored-output timestamps under output-aware classification; 8 was a narrower detector that missed combined atime+mtime and misattributed unwritten paths |
| "20 hits match every compared field exactly" | 0 hits are timestamp-identical; 15 differ only in measurement-induced input atime, 13 only in documented output timestamps |
| "57/57 forced-invalidation controls satisfied" | 46 demonstrated; 11 are non-reuse without a warm hit and are not invalidation |
| "`CANDIDATE-06` matches exactly" | core dimensions match; input atime differs because both runs read the file (measurement-induced) |
| "46 forced-invalidation controls demonstrated" | 43 verified + 3 partial; the 46 is an observed-transition total, not a verified control count |
| "28/41 verified positive-hit controls" | 27 native verified + 1 controlled hit with unverified equivalence; 13 failed |
| hardlink topology compared by count | topology compared as canonical inode groups; the `{a,b},{c,d}→{a,c},{b,d}` permutation is detected by test |

## 4. Findings

### P0-F1 (blocking): the restored mode of an output is replayed from the record

**Exact location.** `crates/tracejit-guards/src/lib.rs`, `Guard::OutputPrestate` (doc comment:
"timestamps, size, inode and content are not compared … an absent path and a writable regular file
are one class"); `crates/tracejit-cache/src/lib.rs` restoration applies the recorded
`OutputArtifact` metadata; execution identity in `crates/tracejit-core/src/lib.rs` lists executable,
argv, cwd, environment, runtime identity and contract, and has no `umask`.

**Failure mechanism.** The mode a fresh execution leaves on a newly created output is decided by the
creating process's `umask` and, when the destination exists, the destination's own mode (`O_TRUNC`
keeps it). Neither is observed: `umask` is not in the identity and has no guard; `OutputPrestate`
compares only the pre-state class; restoration writes the recorded mode.

**Seven independent reproductions**, each verified twice with every precondition asserted
(`raw/minimal-repro-v2/trials.txt`, `results.json`):

| Case | Paired pre-state | Restored | Fresh | Guards |
| --- | --- | --- | --- | --- |
| `PROC-01` | output deleted; `umask 022 → 077` | `0644` | `0600` | 17/17 |
| `PROC-03` | output deleted; `umask 022 → 002` | `0644` | `0664` | 17/17 |
| `PROC-04` | recorded under `umask 077`, reused under `022` | `0600` | `0644` | 17/17 |
| `PROC-08` | append creates the file; warm deoptimises; `umask 022 → 077` | `0644` | `0600` | 20/20 |
| `FD-06` | destination mode `0644 → 0600` | `0644` | `0600` | 19/19 |
| `RESTORE-02` | destination `0600` deleted before reuse | `0600` | `0644` | 19/19 |
| `RESTORE-03` | destination mode `0644 → 0755` | `0644` | `0755` | 19/19 |

`PROC-08` also asserts that the decision reused the cold execution ID and not the intervening warm
one. All seven have identical stdout, stderr, exit status and output content; only permissions
differ.

```
$ python3 research/p0/campaign/minimal_repro.py --trials 2
provenance tracejit_sha256=988a…34aa driver_sha256=c2b3…07a7 …
PROC-01 trial 1: kind=Reused restored=0644 fresh=0600 content_equal=True execution_id=362e…7888 -> reproduced
PROC-08 trial 1: kind=Reused restored=0644 fresh=0600 content_equal=True execution_id=328c…84df -> reproduced
…
14 trials passed with expectation=divergence
$ python3 research/p0/campaign/minimal_repro.py --expect sound --trials 1   # acceptance check
FD-06 trial 1: FAILED - not sound: kind=Reused, matches=True, modes 0644/0600, exit 0/0
…
7 trial(s) failed    # expected on this base; a fix that refuses reuse would pass
```

The acceptance predicate itself is unit-tested both ways: it rejects a hit whose mode differs and a
failed or unverified observation, and accepts a matching hit or a matching conservative
re-execution (`AcceptanceTests`).

**Contract reading.** §1 defines correctness over output files *with content and metadata*; §8 says
restored files carry the recorded mode and calls it observable; §11 does not list output mode as a
boundary. Either `umask` must enter the identity and the destination mode be guarded, or restoration
must recompute the mode under the current `umask`. Narrowing the contract is not proposed. A
correction must also account for destination existence, ownership, directory inheritance, ACLs and
records retained before the correction.

### P0-F2 (non-blocking, withdrawn suggestion): atime in a metadata guard deoptimises after the command reads the file

`NEG-02` (`lstat` + `read`) never reaches a warm hit because the cold run's own read updates atime.
Conservative, not a correctness defect. **The earlier suggestion to remove atime from metadata
fingerprints is withdrawn**: a program can legitimately observe atime.

### P0-F3 (non-blocking): directory outputs are never reusable, and the contract does not say so

`RESTORE-04` and `PROC-02` (`mkdir` as the only effect) never hit (`non-file output cannot be
restored`). Fail-closed and correct, but a supported effect class (§3 "write / create") whose
observable consequence cannot be replayed should be a stated boundary. `RESTORE-11` covers a
recorded file destination that became a directory: the decision refuses.

### P0-F4 (non-blocking): `append` and self-overwrite are read-modify-write

Five cases (`RENAME-10`, `FD-05`, `ORDER-09`, `CONTRACT-05`, `RESTORE-09`) predicted a warm hit for
`O_APPEND` and did not get one; `ORDER-02` truncates its own input. These are the campaign's
prediction errors, reported as such.

## 5. What the campaign did not falsify

No supported-contract false hit arose from path aliases, rename/unlink/recreate preconditions,
descriptor metadata, read/write ordering, metadata-dependent control flow, negative lookups,
runtime-contract or environment isolation, or multiple retained candidates. Each family has
verified positive hits and demonstrated invalidations in the evidence. The hardlink topology
comparison is now structural, and no case produced a topology difference between the reconstruction
and the measured pre-state.

## 6. Acceptance criteria

| Criterion | Result |
| --- | --- |
| Zero unexplained incorrect hits within the supported contract | **Not met.** Seven incorrect hits, one mechanism, each reproduced twice; P0-F1 is blocking. |
| Every planted mismatch detected | Met: 4/4 end-to-end, plus comparator self-tests. |
| Reconstruction validity never reported as verified when content is unknown | Met: 3 partial cases, explicitly excluded and listed. |
| Metadata comparator covers content, size, type, permissions, ownership, ns timestamps and hardlink topology | Met, with tests for the alias-permutation case and for output/input/combined timestamp differences. |
| Controls separated by what they demonstrate, and by reconstruction validity | Met: 43 demonstrated invalidations of 54 in the verified population, 3 observed transitions in the partial population, 11 non-reuse without a warm hit; 27 native verified positive hits, 1 controlled hit with unverified equivalence, 13 failures. |
| Controlled hits never counted as verified native positives | Met: `CONTRACT-01` is `positive_hit_unverified_equivalence` and is reported apart. |
| Acceptance test accepts a correct conservative fix, including cold refusal | Met in integrated tests, including a simulated conservative cold refusal followed by correct execution; the defect branch fails on this base as designed. |
| No unsupported observation presented as verified equality | Met: 0 exact, 13 output-boundary, 15 measurement-induced atime, 0 unexplained. |
| No production code or test changed | Met: no file under `crates/`, `tests/`, `.github/`, `scripts/` changed. |
| Full regression suite | Met: `cargo fmt --all -- --check` clean, `cargo clippy --workspace --all-targets --all-features -- -D warnings` clean, `cargo test --workspace` 332 passed / 0 failed across 28 binaries (with inherited ignored signal dispositions reset). |
| Harness self-tests | Met: 63 tests, 0 failures (including the committed R3 population fixture). |

## 7. Environment and provenance

| | |
| --- | --- |
| TraceJIT | `tracejit 0.3.0-beta.1`, release build, binary SHA-256 `988a872e435467a0e1c37a7f3bb5ee6d2af55b282d48c83894a62702927734aa` |
| Fixture driver | binary `c2b338a2c75c9af19a796cc8cf24774cc3623abc4b19505539e5eda9321507a7`, source `f3f32802f77a035133f876a8a87865255684403dd89852ff241b9a39bdfaccb1` |
| Original matrix | `5a6beae96d590ac2b806579b286f853e45262b8dfa413a933e7daada605e681c` (unchanged) |
| Amended matrix | `bcf3ef6ee9cca9fca12af1825f53cd7fe85c57fbd0aa963222e6e14f8a83206a` |
| Harness | `run_campaign.py` `58729d4b461ec007adaf9ba5f9b633884def8fba56174d9f16384d4b114ead71`; `p0_harness.py` `030b5abc5fa955c014398fa3b78062a418a641a8f391c13907faae74d3c50195` (v3 run-time hashes; the current harness adds R3 accounting only) |
| Run C | `results.jsonl` `689d6240ae7df2e208726eb19e1da32e2b80a213b0784ba4b33a1b8314fb38d4` |
| Run D | `results.jsonl` `1412fe71f6342e9a673abd7e221e0a00486cdfad3fb1986880bcf30d5bec42a0` |
| Reclassified A | `recomputed-amended/run-a.json` `43ee779347402d1de75b6bedfcea79a87773f0718675a2b0c9703a2dee65356b` |
| Reproduction results | `minimal-repro-v2/results.json` `ec7ed8d02eccf93ff60299cb6d03196844003810ad27365b57467a154505760a` |
| R3 recomputation script | `recompute_r3.py` `7f6888f1ce27b56e7097c81ed7c3ab0e80d2fd3b84c9274abcba170a6437580a` |
| R3 population documents | `run-c.json` `035e4e75f62901b4bc0dae7acea4a9a6840debc008ccb19e3e0bcab3f1beb5a4`; `run-d.json` `f22edf7d22dcad1e6abbc867d415ed5e7ec40b99b8d49e47b456646e7cffd06b`; `run-a.json` `9b37c8a129ac54fc84dbee0f81e4a6639f9c673f08e78d7ce94e9d575be18f42`; `run-b.json` `48f6bcbeec6522512e8ee91f31be25fc695b604201b2551c19c6b7b51befc6bc` |
| Kernel | `7.0.0-38-generic`, `x86_64`, `yama.ptrace_scope=1` |
| libc | `755a371e86cc9f564ab54f66140747700fb0a103f698f659f2060f707897e09a` |
| Compiler / Python | `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`; Python 3.12.3, 2 CPUs |

`--admission always` was used for every invocation; reuse is otherwise opt-in. `GUARDED` reuse only:
`--enforce`/`PROVEN` behaviour is out of scope.

**Provenance qualification.** `run-c` and `run-d` were produced from `ea5683f` with a clean tracked
worktree (`worktree_clean: true`). `run-a` and `run-b` were produced from `576d784` **plus four
modified harness files**; their `environment.json` records the head and the changed files, and they
are used only as historical evidence and as the object of the reclassification in
`raw/recomputed-amended/`. They are not described as clean exact-head runs.

## 8. Reproduction

```bash
git checkout research/p0-observation-completeness-audit
cargo build --release -p tracejit-cli
python3 research/p0/campaign/amend_matrix.py                      # matrix_v2.json + schema report
python3 research/p0/campaign/run_campaign.py --selftest           # 63 harness tests
python3 research/p0/campaign/recompute_original.py                # v1 records, no re-execution
python3 research/p0/campaign/recompute_amended.py                 # A/B under the corrected rules
python3 research/p0/campaign/recompute_r3.py                      # R3 control populations, no re-execution
python3 research/p0/campaign/run_campaign.py --out-dir raw/run-c  # 111 records
python3 research/p0/campaign/run_campaign.py --out-dir raw/run-d
python3 research/p0/campaign/minimal_repro.py --trials 2 --out raw/minimal-repro-v2/results.json
python3 research/p0/campaign/minimal_repro.py --expect sound --trials 1   # must fail on this base
python3 /tmp/reset_signals.py cargo test --workspace               # full suite, 332 passed
```

Evidence directories are never overwritten: `run_campaign.py` refuses an existing `results.jsonl`.

## 9. What this does not establish

* It does not establish general execution equivalence, and it does not test the
  validation-to-restore race (§11.1), multi-output crash atomicity (§11.3), cache authenticity (§10)
  or `--enforce`/`PROVEN` promotion.
* The 52 conservative outcomes and 5 refusals are fail-closed evidence *for these fixtures*, not a
  proof that no other missing obligation exists.
* The seven false hits are metadata-only: no divergence in stream bytes, exit status or output
  content was found. Positive soundness evidence is limited to the 39 hits described in §3.2
  (27 native core matches and 1 controlled case whose contract semantics remain unverified, none
  timestamp-identical; 11 are divergences, 7 of them supported false hits).
* Three cases are only partially reconstructed; they cannot support a claim either way and are
  excluded rather than reinterpreted.
* No fix is proposed as implemented. Corrective implementation requires review after this PR.
