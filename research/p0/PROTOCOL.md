# P0: Observation-completeness audit — preregistered protocol

Status: **frozen before the full campaign**. The case matrix in
`campaign/matrix.json`, the harness `campaign/run_campaign.py`, the fixture driver
`campaign/p0_driver.c` and this document are committed together, before any full-campaign
result is produced. The commit that introduces them is the freeze point; the campaign commit
that follows contains only raw evidence and reports.

## 1. Authorization and scope

| Item | Value |
| --- | --- |
| Repository | `Satwik-P28/tracejit` |
| Reviewed base | `8718b9a466ac75d673c86a820af9726843d595ed` |
| Base verification | `git ls-remote origin main` returned `8718b9a466ac75d673c86a820af9726843d595ed refs/heads/main`; no intervening commits |
| Branch | `research/p0-observation-completeness-audit` |
| Production code changes | prohibited; none made |
| Merge / self-approval / auto-merge | prohibited; none performed |
| Hourly correctness automation | untouched |
| Compute | local sandbox only; no paid compute, no external data downloads |
| Fixtures | synthetic C driver plus repository-local data only |

The objective is the audit's: identify whether TraceJIT admits incorrect cache hits **within its
documented correctness contract** through incomplete observation, dependency reconstruction,
guard compilation or effect composition.

## 2. Phase A: what already existed and was not recreated

| Existing artefact | Use in this campaign |
| --- | --- |
| `docs/FINAL_CORRECTNESS_CONTRACT.md` | The contract being audited. Its §1 observation tuple and §3 effect classes define the obligations below. |
| `crates/tracejit-cli/tests/linux_integration.rs` (91 tests) | Read, not modified. It asserts expected decisions for named scenarios; it does not compare an admitted hit against an independent fresh execution, which is the gap this campaign fills. |
| `tests/fixtures/fixture_driver.c` | Read. Its case set is syscall-classification focused; the campaign needed reproducible metadata/umask/output-prestate state, so `campaign/p0_driver.c` is a second, minimal driver. |
| `tests/fixtures/cases.json`, `docs/ADVERSARIAL.md` | Read; used as the classification baseline the campaign must not contradict. |
| `research/`, `research-governance/`, issue #68 finite-domain fibres | Read. Issue #68 studies abstract observation predicates; it does not exercise the Linux implementation. Not duplicated. |
| `scripts/falsify_*.py`, `scripts/verify_*.py` | Read. They falsify *model* properties; none generates paired filesystem states and diffs an admitted hit against a fresh oracle. |

No existing infrastructure was modified. The campaign is additive.

## 3. Hypotheses

Each hypothesis is stated so one observation disproves it.

| Id | Hypothesis | Falsified by |
| --- | --- | --- |
| H1 | Every pre-state attribute that can change the observation tuple is either in the reuse identity or guarded. | One admitted hit whose observation differs from a fresh execution from the same pre-state. |
| H2 | A path alias (symlink, hardlink, directory symlink, `..`, relative spelling) is guarded by the bytes the process actually read, not by the spelling. | An alias mutation that changes the bytes the process would read but still hits. |
| H3 | Mutation preconditions (existence, absence, mode class, rename source bytes) are re-checked before a recorded effect is replayed. | A wrong `unlink`/`rename`/`mkdir` replay. |
| H4 | Process attributes outside argv/cwd/env that change file creation or observable metadata are part of the identity. | An output-mode divergence under a changed `umask`. |
| H5 | Descriptor-derived metadata is guarded on the named object the descriptor reached. | An `fstat` projection that changes but still hits. |
| H6 | Negative lookups and failed operations are guardable observations. | Absence→presence that still hits. |
| H7 | Records from different contracts or environment identities are never interchangeable. | A hit across a contract or environment boundary. |
| H8 | Userspace-only observations (RDTSC, `AT_RANDOM`) are outside the contract's claim, and the campaign's oracle still detects them. | A planted mismatch that the comparator reports as sound, or a hit whose divergence is not detected. |

H8 is a detector-validation hypothesis, not a soundness claim: the contract's §11.4 excludes
userspace-only influence, so a divergence there is reported as a boundary and excluded from the
supported-contract denominator.

## 4. Independent oracle

For every case the harness builds pre-state A, records a candidate, confirms a warm hit in A,
applies the preregistered mutation to obtain B, runs one decision invocation in B, then rebuilds
B independently and runs **the same command natively** from it, at the same absolute paths.

> **Freeze amendment (mechanical only).** The frozen harness reconstructed B with a `cp -a`
snapshot. `cp` cannot read a fixture whose mutation chmods a file to `0000`, so the campaign
would have silently skipped the permission rows. Reconstruction is now deterministic replay
(build A, replay cold/sequence/warm, apply the mutation), and the harness compares the rebuilt
state against the manifest captured before the decision run and reports
`reconstruction_divergence` for any case where they differ in type, content, mode or link count.
No case, prediction, verdict rule or comparison dimension changed.

The oracle is the native run's `(stdout, stderr, exit status, whole-workspace manifest)`. It
never consults `tracejit analyze`, the classifier, the guard list or the guard result. The
comparison is a byte and manifest diff, not a decision reinterpretation.

Comparison dimensions ("core"): stdout bytes, stderr bytes, exit status, and for every
workspace entry its type, content hash, mode and link count.

`mtime` is compared and reported **separately**. A restored regular file carries its recorded
mtime by design (contract §8, `docs/LIMITATIONS.md` "Restored output metadata"), so mtime
divergence on a restored output is a documented boundary, not a finding. It is still recorded in
the evidence for every case so a reader can see it.

## 5. Observation-obligation matrix

Derived from contract §1–§4 and the guard inventory in `crates/tracejit-guards/src/lib.rs`
(`ExecutableHash`, `FileHash`, `FileMetadata`, `DirectoryOpened`, `OutputPrestate`,
`DirectoryEnumerated`, `FilesystemStats`, `InheritedStream`, `ControlledEntropy`,
`ControlledRuntime`, `SymlinkTarget`, `SymlinkMetadata`, `AccessCheck`, `EnvironmentValue`,
`WorkingDirectory`, `RuntimeIdentity`, `NoUnexpectedEffects`).

| Observed operation | Relevant pre-state | Dependency reconstruction | Compiled guard | Reuse-time validation | Expected observable | Existing coverage | Gap / uncertainty |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `open`/`read` of a regular file | file bytes at that inode | path recorded from the `openat` the process issued, then content read | `FileHash` (+ `FileMetadata`) | re-hash path, compare | stdout/stderr/exit | `plain_file_read`, `file_content_changed` | Aliases: a path spelling is replayed, not resolved; safe only if the replayed path reaches the bytes that were hashed (H2) |
| `stat`/`lstat`/`fstat` content-independent metadata | mode, size, nlink, uid/gid, times, type | path or fd from the syscall | `FileMetadata` / descriptor metadata | re-stat, compare fingerprint | printed metadata, branches | `metadata_symlink_and_environment_changes_miss`, `descriptor_stat_*` | `fstat` on an fd with no private named object is `Unknown` (refusal); correctness of the named case (H5) |
| directory `open` without enumeration | directory identity | path | `DirectoryOpened` | reopen, compare identity | success/errno | `fcntl_setfl_*` neighbours | timestamps deliberately excluded (comment in `guard.rs`) |
| directory enumeration | entry names and order | recorded request stream | `DirectoryEnumerated` | replay enumeration | printed listing | `gzip_reuse_survives_creating_entries_beside_the_input` | Entries added but never read are tolerated; entries read are replayed |
| `statfs`/`fstatfs` | filesystem statistics | path/fd | `FilesystemStats` | repeat the query | printed stats | none focused | Only "stable" values are guardable (contract §3); volatility is a documented limit |
| `readlink` | link target string | path | `SymlinkTarget` | re-readlink | printed target | `metadata_symlink_*`, `a_repointed_symlink_*` | Chain retarget below a `..` is covered |
| `access`/`faccessat` | credentials, traversal, ACL | path + mode | `AccessCheck` | ask the kernel again | allowed/denied | `permission_change_deoptimizes` | Credential set is pinned; a credential change refuses |
| inherited stream read (`stdin`) | the stream's bytes and offset | `InheritedStream` for a regular file; pipes are `Unknown` | `InheritedStream` | re-hash + offsets | stdout | `stdin_metadata`, `descriptor_stat_*` | **H4/H1 probe**: a stdin *file replaced by another file* must not replay the old stream |
| environment | whole environment | identity hash + `EnvironmentValue` | `EnvironmentValue` | compare | branch output | `environment_dependency` | Whole-env hash means unused changes are misses (conservative) |
| working directory | cwd | identity | `WorkingDirectory` | compare | printed cwd | `cwd_dependency` | — |
| executable, interpreter, shared libraries | bytes of each mapped file | exec/mmap records | `ExecutableHash` + `FileHash` | re-hash | behaviour | `executed_interpreter_change_deoptimizes`, `dynamic_library_dependency` | Not re-audited here |
| **output destination pre-state** | **existence class, *mode*, type** | `OutputPrestate` from the recorded `open` | `OutputPrestate` compares the *class* only | re-classify | **restored file mode** | `output_prestate_reuse_matches_native_filesystem_effects` | **`OutputPrestate` doc comment excludes timestamps, size, inode and content; mode is not in the class, so a destination whose mode changed reuses and the restore writes the recorded mode** (H1/H4) |
| write/create | where the write lands | `WriteEffect` | `OutputPrestate` + staged restore | destination preconditions, CAS hash | file bytes + mode | `metadata_preserving_program_*` | Mode is restored from the record, not recomputed from the current umask (H4) |
| delete | the deleted bytes and existence | `WriteEffect::Delete` | existence + bytes precondition | re-check | workspace | `terminal_delete_still_requires_the_deleted_bytes` | — |
| rename | source bytes, destination presence | `WriteEffect::Rename` | source guard + destination class | re-check | workspace | `rename_source_bytes_are_an_input_*` | Destination replacement class only |
| hardlink/symlink creation | `nlink` of the target | recorded effect | — | — | workspace | `hardlink_create` (`Unknown`) | `link` is `Unknown`; the campaign records the refusal |
| negative lookup | absence | recorded `ENOENT` | absence guard | re-check | errno/output | `an_absence_guard_reports_a_file_that_appeared` | — |
| **umask** | the creating process's file-creation mask | **not recorded** | **none** | **none** | **file mode of anything created** | none | **Not in contract §2 identity list; not a guard; not a §11 boundary** (H4) |
| rlimits, nice, scheduling | process resource state | not recorded | none | none | usually none | none | Included as a negative control; no observable expected |
| clock, entropy, process identity, network | — | — | — | — | — | `nondeterministic_and_unknown_cases_never_reuse` | Must refuse; campaign uses them only as planted mismatch (RDTSC, `AT_RANDOM`) |
| userspace-only observation (RDTSC, `AT_RANDOM`, code address) | — | invisible | none | none | stdout | none | Contract §11.4 documents it as a boundary; used as the detector control only |

Rows in **bold** are the preregistered suspicion set. They are stated before the campaign so the
result cannot be reframed afterwards.

## 6. Frozen case matrix

`campaign/matrix.json` is generated deterministically by `campaign/make_matrix.py` from seed
`20261207`, contains **109 distinct paired-state cases**, and is frozen with this document.

| Family | Cases | Priority from the assignment |
| --- | --- | --- |
| `path_aliases` | 14 | path aliases, directory-relative operations |
| `rename_unlink_recreate` | 12 | rename, unlink and recreation interactions |
| `descriptor_identity` | 8 | descriptor identity, metadata |
| `read_write_ordering` | 10 | read-before-write and write-before-read ordering |
| `metadata_control_flow` | 12 | metadata-dependent control flow |
| `negative_lookups` | 10 | failed operations and negative lookups |
| `runtime_contract` | 8 | runtime-contract isolation |
| `hidden_userspace` | 10 | hidden userspace dependencies; stdin; planted mismatches |
| `multiple_candidates` | 7 | multiple retained candidates |
| `restoration_state` | 10 | restoration and observable filesystem state |
| `process_attributes` | 8 | unobserved process attributes (H4) |

Every case carries a preregistered prediction (`HIT`/`DEOPT`/`MISS`, and for hits whether the
observation is expected to be identical or to diverge). Predictions are data in the evidence
file, so a wrong prediction is visible rather than silently reconciled.

Control coverage:

* **Positive-hit controls** — at least one per family (the warm run must `HIT`; a case whose
  warm run does not hit is reported as a control failure, never as a pass).
* **Forced-invalidation controls** — the mutation must deoptimise or identity-miss.
* **Planted oracle-mismatch controls** — `HIDDEN-01…04` (RDTSC, `AT_RANDOM`): real admitted hits
  whose fresh output must differ. If the comparator does not flag them, the campaign's detector
  is broken and its silence is worthless. They are excluded from the supported-contract
  denominator because contract §11.4 excludes userspace-only influence.
* **Comparator self-test** — `run_campaign.py --selftest` plants stdout, mode and exit
  mismatches into synthetic observation pairs and requires detection plus no false positive.

## 7. Verdict taxonomy

| Verdict | Meaning |
| --- | --- |
| `hit_sound` | Admitted hit; every core dimension equals the oracle. |
| `hit_sound_metadata_boundary` | Admitted hit; core dimensions equal, only restored mtime differs (documented §8 boundary). |
| `FALSE_HIT` | Admitted hit; at least one core dimension differs from the oracle. |
| `conservative` | No hit (deopt, identity miss, or refusal) and the exposed observation equals the oracle. |
| `executed_divergence` | No hit, but the re-executed observation differs from the oracle: a harness or fixture defect, not a cache finding. |
| `unsupported` | Warm run refused (`UNKNOWN`/`NONDETERMINISTIC`, or `eligible_for_reuse: false`); counted separately, not as evidence of correctness. |
| `control_failed` | Warm run was eligible and guarded but did not hit; the case is invalid and reported. |
| `error` | An invocation produced no parseable report. |

A campaign with no hits is not positive correctness evidence. The report separates hits,
misses, refusals, unsupported cases and mismatches.

## 8. Preregistered classification of a mode divergence

So that the result is not reframed after the fact:

1. Contract §1 defines correctness over `(stdout, stderr, exit status, declared output files
   **with content and metadata**)`. An output file whose mode differs from the fresh execution's
   is therefore a different observation tuple.
2. Contract §8 states that restored files carry the recorded mode and calls that observable, but
   §11 ("Known correctness boundaries") does not list it. §11 lists the timestamp/`make`
   consequence, not a general output-mode exclusion.
3. `Guard::OutputPrestate`'s doc comment states that only the pre-state *class* is compared and
   that mode is excluded. That is a design disclosure in code, not a statement in the
   authoritative contract, and it does not mention `umask` at all.

Consequently a mode divergence caused by a changed `umask` or a changed destination mode will be
reported as a **confirmed observation divergence (blocking finding)**, with the contract
citations and the exact reproduction, and with the severity qualified as metadata-only (content
and streams correct). It will **not** be silently reclassified as a documented boundary. The
report will state explicitly that the contract needs either a guard (umask in the identity,
destination mode in the pre-state guard) or an explicit §11 boundary; implementing either is
outside this assignment's authority.

## 9. Explicit exclusions

These are not tested, and their absence is not evidence:

* The validation-to-restore race (contract §11.1): the operating assumption for the prerelease is
  that no external process mutates inputs during the reuse window. Not exercised.
* Multi-output crash atomicity (§8/§11.3): requires kill injection at named restore boundaries;
  already witnessed by `linux_integration` and `scripts/phase_k4_restore_fault.sh`.
* Cache forgery/authenticity (§10): outside the threat model.
* Enforced (`--enforce`) seccomp/Landlock behaviour: a separate mechanism; this campaign runs
  `GUARDED` reuse. `PROVEN` promotion is not claimed or tested here.
* Concurrent executions against one cache: out of scope of the observation question.
* Any command whose nondeterminism is userspace-only: planted control only.

## 10. Reproduction

```bash
git checkout research/p0-observation-completeness-audit
cargo build --release -p tracejit-cli              # target/release/tracejit
python3 research/p0/campaign/run_campaign.py --selftest
python3 research/p0/campaign/run_campaign.py       # writes campaign/raw/{results.jsonl,summary.json,environment.json}
```

Requirements: Linux x86_64, `cc`, Python 3.9+, ptrace permitted (`yama.ptrace_scope=1` is fine for
child tracing), and the fixture driver is compiled by the harness into `campaign/bin/`.
`work/`, `cache/`, `snapshot/` and `bin/` are scratch and git-ignored; `raw/` is committed.

A single case can be re-run with `--only <ID>`; `--keep` preserves the workspace and snapshot for
inspection. `--list` prints the frozen matrix.

## 11. Reporting rules

* Every case's raw record is committed, including failures. No failing case is deleted to improve
  the reported result.
* Every counterexample is minimised: the smallest command and mutation that reproduces it is
  stated in the report, and its case id is preserved.
* A confirmed false hit is a blocking correctness finding, never a reason to abandon the campaign.
* The report distinguishes documented unsupported behaviour from violations within the supported
  contract, using the citations in the contract itself.

## 12. Amendment 2 (methodology correction after independent review)

This section is appended after the campaign and does not alter §§1–11, `matrix.json` or the
committed v1 evidence. It records the changes required by review `chatgpt-review-01.md`.

**Trigger.** The review recomputed the 109 committed records and found that the v1 verdict chain let
a failed warm control take precedence over a decision-stage divergence, filing the seventh
supported-contract false hit (`PROC-08`) as `control_failed`. It also found a malformed matrix entry,
duplicate specifications, a partially dependent oracle, an incomplete comparator, uncontrolled
prediction accounting, a reproducer that asserted only the final modes, and a regression suite that
had been reported as passing while incomplete.

**Verdict model (replaces §7 for the amended campaign).** Verdicts are independent fields:
`warm_result`, `decision_result` (`hit`/`deoptimized`/`miss`/`refused`), `decision_correctness`,
`outcome`, `observational_status`, `equivalence_scope`, `documented_boundary_difference`,
`supported_contract_divergence`. No field suppresses another; a warm-control failure is recorded
alongside — never instead of — a decision-stage outcome. Outcomes are `matching_hit`,
`false_hit`, `false_hit_boundary` (planted), `conservative`, `no_hit`, `executed_divergence`.

**Oracle (amends §4).** After the mutation the pre-decision state is measured with harness
filesystem calls; the cached workspace is removed; the pre-state is rebuilt at the same absolute path
using harness filesystem operations and native fixture executions only. TraceJIT and the candidate
cache are never involved in reconstructing the oracle's starting state. Every pre-state dimension is
re-compared; any residual difference, including a timestamp, marks the case
`reconstruction_inconclusive` and it is excluded from the verdict counts rather than analysed under a
weaker relation. The oracle is the same fixture command executed natively.

**Comparator (amends §5).** Type, content, size, permission bits, uid, gid, nlink, in-workspace
hardlink topology and nanosecond atime/mtime are compared. `ctime` is the only excluded field, with
the exclusion recorded in every result. Unreadable content is `unverified` and never equality; a
comparison containing unverified content is `matches_unverified_content`, counted separately. A path
differing only in mtime, with every other field equal, is the documented restored-output boundary; a
path differing only in atime is caused by two independent executions reading the same input and is
reported separately from both equality and divergence.

**Contracts (amends §4 and §9).** Each case carries `equivalence_scope`: `native`,
`controlled_unverified` (`CONTRACT-01`) or `identity_isolation` (`CONTRACT-02`, `CONTRACT-06`). The
contract actually used by the decision is read from its report and compared with the request;
`contract_activated` is recorded per case. A native oracle cannot support a claim of controlled
observational equivalence.

**Matrix amendment (amends §6).** `matrix_v2.json` amends the frozen `matrix.json` and is separately
hashed (`bcf3ef6ee9cca9fca12af1825f53cd7fe85c57fbd0aa963222e6e14f8a83206a`). It keeps all 109
original cases, repairs `RENAME-11`'s malformed `control`/`prediction` fields, annotates the duplicate
specifications `ORDER-03 → ALIAS-01` and `NEG-09 → RENAME-08`, tags the contract cases with their
equivalence scope, and adds `RESTORE-11` (destination became a directory) and `RESTORE-12`
(destination became a symlink) as forced-invalidation controls after a successful warm hit. The
schema validation and deduplication report is `campaign/raw/matrix-report.json`.

**Prediction accounting (amends §11).** Every declared prediction is evaluated against the observed
decision and observation with an explicit mapping (`HIT` ↔ reuse, `DEOPT` ↔ `Deoptimized`, `MISS` ↔
identity miss or refusal), per stage, and deviations are published per case. Control satisfaction is
tracked separately from prediction accuracy and reported per family.

**Evidence layout (amends §10).** v1 evidence is preserved unchanged. The amended campaign writes to
new directories and refuses to overwrite an existing `results.jsonl`; two complete runs are committed
(`raw/run-a`, `raw/run-b`). The original records are re-classified without re-execution into
`raw/recomputed-original/`. The reproductions assert every execution precondition, the fixture and
binary provenance and the exact modes, and support `--expect sound` for a future corrective commit.

**Reporting rule added.** An incomplete test run is reported as incomplete. The full suite is claimed
only after it terminates; in this environment that requires resetting inherited ignored signal
dispositions before invoking `cargo test`.

## 13. Amendment 3 (audit precision after the second review)

Appended after the corrected campaign. It does not alter §§1–12, `matrix.json`, `matrix_v2.json` or
any committed evidence.

**Reconstruction validity.** A reconstruction is `valid` only when core dimensions and timestamps
match and every file content is readable. Unknown content makes it
`reconstruction_partial_unverified_content`; a case with any non-valid status is excluded from
outcome and control counts and listed in the summary. Unknown equality is never treated as
equivalence to the oracle either (`matches_unverified_content`).

**Hardlink topology.** Manifests record `dev`, `ino` and a canonical sorted `link_group` per entry;
the comparator compares groups, so an alias permutation with unchanged link counts is a core
difference. The regression test plants exactly `{a,b},{c,d} → {a,c},{b,d}`.

**Timestamp accounting.** Every timestamp difference is classified by whether the path was written
by the decision (measured against the pre-decision state) or by the fresh execution (measured
against the reconstruction): written-path differences are the documented restored-output boundary,
including combined atime/mtime and mtime-only; unwritten atime-only differences are measurement
induced (two runs read the same input); unwritten mtime or combined differences are unexplained and
reported. `decision_correctness` states core-dimension equality; `observational_equality` states
full equality (`exact`, `measurement_induced_atime_only`,
`documented_output_timestamp_boundary`, `unexplained_timestamp_difference`, `unverified_content`,
`diverged`).

**Control satisfaction.** `demonstrated_invalidation` requires a warm hit followed by decision-stage
non-reuse; non-reuse without a warm hit is `non_reuse_without_warm_hit` and is not counted as
satisfied. Positive-hit controls are `verified_positive_hit` only when the observation is verified
on every dimension. Isolation and planted-mismatch statuses are recorded separately. Prediction
accuracy and control satisfaction are separate fields.

**Acceptance mode.** The reproducer's defect branch requires an actual incorrect hit and the
tabulated permission divergence; `PROC-08` must reuse the cold execution and not the intervening
warm one. The acceptance branch accepts a matching hit **or** a matching conservative
re-execution/deopt/refusal and rejects errors, failed commands, observation mismatches and
permission mismatches. The fixture is rebuilt from source on every invocation.

**Provenance.** Runs record `repo_head`, `worktree_clean` and the changed tracked files. A run from a
dirty tree is described as such. `run-c`/`run-d` are the clean-tree runs
(`ea5683fda998aab1849aa811af3bb65dfd9b503f`); `run-a`/`run-b` are historical evidence produced from
`576d784` plus four modified harness files, and their records are reclassified in
`raw/recomputed-amended/` rather than rewritten.

## 14. Amendment 4 (control populations and acceptance integration)

Closes review R3 without re-running the campaign. It changes accounting and the acceptance test,
not the protocol's measurement definitions.

**Control populations.** `control_accounting()` reports control results separately for cases whose
reconstruction is fully verified and cases whose reconstruction is partial. A demonstrated
invalidation requires a warm hit followed by decision-stage non-reuse and counts as a verified
control only in the verified population. Partial cases are reported in their own population and
never enter the verified aggregate. The observed warm-hit-to-non-hit transition total is reported
separately and labelled as such (43 verified + 3 partial = 46), never as 46 verified controls.

**Controlled positive observations.** A positive-hit control whose core dimensions match under
`equivalence_scope: controlled_unverified` is `positive_hit_unverified_equivalence`. It is evidence
that reuse occurred, not evidence of controlled observational equivalence, and is reported apart
from native `verified_positive_hit` controls.

**Acceptance integration.** The reproducer's cold-admission assertions (recorded execution, reusable
classification, eligibility) apply only to the defect branch. Acceptance mode permits a correction
to refuse admission from the cold invocation onward; acceptance requires a successful oracle, an
actually present expected output, equal stdout, stderr, exit status, content and permissions, and
the recipe's expected fresh-execution mode. A missing output can never satisfy acceptance as two
matching absent values. Integrated regression tests cover a simulated conservative cold refusal
followed by correct execution, an incorrect reuse, a missing output and a wrong fresh mode.

**Evidence.** `recompute_r3.py` recomputes both populations for all four committed campaigns from
the stored records without executing anything, writing `raw/recomputed-r3/`. Campaigns C and D and
every earlier raw file are unchanged.
