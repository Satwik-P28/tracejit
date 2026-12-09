# TJ-Q002 conformance report

Status: **INCOMPLETE**. Everything except one frozen acceptance threshold holds; the measured
cross-state coverage is 6 verified reuses against a required 8, and the threshold was not lowered.

| | |
| --- | --- |
| Base | `1fb25453a1cdeb3359d0ee04bb4396725132db92`, tree `fe50619a560a6cd6681c87e220989e8292f90289` (`main` after merged PR #81) |
| Tested source | clean detached worktree `target/tj-q002-src` at that commit, `git status --porcelain` empty |
| Tested binary | `target/release/tracejit`, SHA-256 `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770`, 9,224,176 bytes |
| Model | TJ-R001 revision `4.0.0-post-review-3`; all eight frozen artifacts re-hashed by `verify.py` |
| Fixture | `state_adapter` `47dc866f1cf0c626096d3ed50055456f5c58df10756db91456a60f3697487731`, `state_launcher` `c4eb6ef8b8209984bdb0e015ef1dd162d7a1a10788fbcee7741d2cb97a8f4886` |
| Host | kernel `7.0.0-38-generic`, ext4 on `/dev/vdc` (`rw,nosuid,relatime`), euid 263745097, `CapEff=0`, `NoNewPrivs=1`, glibc 2.39, rustc 1.100.1, cc 13.3.0 |
| Cost | 48 production pairs, 77 native probes, 2.8 s of pair execution (cap 2 CPU-hours) |

The binary hash equals the TJ-Q001 binary hash because `git diff 3fe2d399 1fb2545 -- crates/ Cargo.toml Cargo.lock`
is empty: the TJ-Q001 review corrections did not touch production code. Provenance is the worktree
commit and tree, the clean status, and the recorded build command, not the hash alone.

## 1. Answer to the question

The production implementation **conforms on the measured subset**: on all 48 frozen pairs the fresh
native oracle agrees with the TJ-R001 prediction, every one of the 14 actual reuses delivered exactly
the fresh oracle's observation, every model-distinguishable pair was refused or executed afresh, and
the explicitly refused categories are attributable to recorded production checks. But the study is
**INCOMPLETE** as a conformance result because only 6 genuine cross-state verified reuses were
measured where the frozen protocol requires at least 8. The study therefore does not promote the
subset result to the PASS wording.

Which behaviours are which:

- **Supported and reusable**: create, create-truncate, unlink, rename-over, child creation, `stat`,
  `open_r`, `open_w` — 14 verified reuses, including 8 same-state controls.
- **Conservatively refused**: 19 model-equivalent pairs, dominated by destination-mode restoration
  (`chmod` sequences), parent-mode differences, umask differences, inherited descriptors and failed
  effects.
- **Environment-dependent**: none at sequence level; the two descriptor witnesses are refused by a
  contract restriction, not by the environment.
- **Not representable**: none of the 39 sequences at sequence level; 20 of them need inherited
  descriptors 3/4, which the merged contract refuses to reuse.

## 2. Representability accounting (Phase B, all 39 sequences)

| Classification | Sequences |
| --- | --- |
| faithfully representable, potentially reusable | **19** (13 single path operations + 6 path-only multi-operation sequences; `child_create666` same-state only) |
| faithfully representable, conservatively refused | **20** (every sequence that names a descriptor slot) |
| environment-dependent | **0** |
| not representable without changing the experiment | **0** at sequence level |

20 sequences need inherited descriptors, 1 needs a child, 0 need an unavailable native privilege, and
all 39 have independently checkable initial states and results (`stat`/`fstat` plus the fixture's
event list). The decisive restriction is `crates/tracejit-core/src/lib.rs:396-406`: a non-CLOEXEC
descriptor above stderr makes the invocation `run_direct` with "inherited descriptor {fd} beyond
stdin is not modelled; reuse refused"; the supporting test is
`crates/tracejit-cli/tests/linux_integration.rs:4796`. Per-sequence detail, applicability counts and
source locations are in `representability.json` and `representability.md`.

## 3. Correspondence (Phase A, fixed before measurement)

`model-production-correspondence.md` fixes the six-way mapping and every dimension: parent mode
(directory mode), umask (launcher mask), destination existence and mode (file presence, content
`payload`, mode), tree (the command's own process tree), slot validity (fds 3/4), shared description
(one `dup2` of one description), access mode (`O_RDONLY`/`O_WRONLY`), and bound versus orphaned
identity (open, unlink, re-create with the same content and mode). The fixture prints the model's
intermediate `(return, errno, stat mode)` events as deterministic stdout; that is the observation
channel, and the model observation is embedded in the production observation. A field invisible to
the production observation is not assumed verified: when production reuses a parent-mode pair with
equal owner access, the report says the mode was not separately observed.

## 4. Native sample (Phase C)

The frozen harness was run unchanged. **77/77 cases agree**, 0 disagreements, 0 skips. The new sample
differs from `research/tj-r001/evidence/native_sample.json` only in `elapsed_seconds` and
kernel-assigned inode numbers for the 21 identity-bearing records and the witness check; every
sequence, state, prediction, native observation and match flag is identical. The separating witness
still reports orphan `same_inode=false`/final `0o644` and bound `same_inode=true`/final `0o600`,
`separated=true`. Details: `evidence/native/reconciliation.json`.

## 5. Production matrix (Phase D): 48 frozen pairs

Categories: 9 same-state positive controls, 19 model-equivalent cross-state pairs, 14
model-distinguishable mutation controls, 2 descriptor witnesses, 4 explicitly refused categories.
Every pair was frozen before the first TraceJIT run; `verify.py` recomputes each pair's model
observation, decision and correctness from the raw fields.

### 5.1 Verified matching reuses (14)

| Pair | Command | Kind | Same state | Family |
| --- | --- | --- | --- | --- |
| P01 | create666 | output-producing | yes | create |
| P02 | create600 | output-producing | yes | create |
| P03 | stat | read-only | yes | stat |
| P04 | open_r | read-only | yes | open |
| P06 | unlink | output-producing | yes | unlink |
| P07 | rename_over666 | output-producing | yes | rename |
| P08 | create_trunc666 | output-producing | yes | create |
| P09 | child_create666 | output-producing (fork) | yes | child |
| P10 | create666 | output-producing | **no** (tree) | create |
| P11 | stat | read-only | **no** (tree) | stat |
| P13 | unlink | output-producing | **no** (tree) | unlink |
| P14 | rename_over666 | output-producing | **no** (tree) | rename |
| P15 | open_w | no filesystem effect | **no** (tree) | open |
| P17 | stat | read-only | **no** (parent 0755 vs 0775) | stat |

Every delivered observation equals the fresh native oracle's full observation: stdout bytes by
SHA-256, stderr, exit status, destination presence, mode, content and workspace entry list, and the
delivered observation is bound to the cached report's own `stdout_bytes`. 5 read-only and 9
output-producing verified reuses.

**Cross-state accounting: 6 model-label cross-state reuses across 5 families (create, stat, unlink,
rename, open) under the original counting convention, of which exactly 1 is a materially instantiated
permission-state difference.** The split is:

| Pair | Source → target dimension | Materially instantiated? |
| --- | --- | --- |
| P10 create666 | tree parent → fork_same | **no**: the sequence does not fork, so the tree label is latent and the executable state is identical |
| P11 stat | tree parent → fork_same | **no**: latent tree |
| P13 unlink | tree parent → fork_same | **no**: latent tree |
| P14 rename_over666 | tree parent → fork_same | **no**: latent tree |
| P15 open_w | tree parent → fork_same | **no**: latent tree |
| P17 stat | parent 0755 → 0775 | **yes**: the parent directory mode is physically set and differs |

Both readings leave the frozen requirement of 8 cross-state verified reuses unmet; the decision does
not depend on the reading. The shortfall is the sole failed acceptance gate.

### 5.2 Model-distinguishable mutation controls (14, sound non-reuse)

P29-P42: absent vs present or write-denied destinations, exclusive creation over an existing
destination, parent without write permission, umask-relevant creation, ordered creation then metadata
change, and `stat` before `chmod`. Every one was refused or ran afresh, and no delivered observation
was produced, so none is an incorrect hit. 14 controls across 9 families.

### 5.3 Conservative refusals (19) and their recorded reasons

The production record names a reason for the inherited-descriptor and failed-effect refusals. For a
pre-state guard mismatch it records only `cached execution deoptimized` and does not name the guard
that failed. The table therefore lists the **candidate state difference**, not an attribution to a
specific check; the evidence does not establish which guard fired.

| Pairs | Model-equivalent state difference | Recorded reason (verbatim) | Classification |
| --- | --- | --- | --- |
| P43 | descriptor bound vs orphaned | "inherited descriptor 3 beyond stdin is not modelled; reuse refused" | attributed: inherited descriptor restriction (`crates/tracejit-core/src/lib.rs:396-406`; test `linux_integration.rs:4796`) |
| P45, P46, P47, P48 | none (same state), failed effect | "the record is Unknown and is not eligible for reuse; retracing" / "failed filesystem effect is not guardable: … (errno 17/2/13)" | attributed: failed effect not guardable (merged contract; `tracejit-guards`) |
| P05, P12, P18, P22, P24 | destination mode restoration (`chmod`) | "cached execution deoptimized" | candidate difference only; the specific guard is not recorded |
| P16, P19 | parent mode 0755 vs 0775 | "cached execution deoptimized" | candidate difference only; not recorded |
| P20, P21, P22, P23, P26 | umask 0022 vs 0077/0000 | "cached execution deoptimized" | candidate difference only; not recorded |
| P24, P25, P27, P28 | destination mode 0644 vs 0600/0664/0666 | "cached execution deoptimized" | candidate difference only; not recorded |

These are **conservative refusals of model-equivalent pairs, not incorrect behaviour**. The report
does not claim that any guard is unnecessary, and it does not attribute a generic deoptimisation to a
specific failed guard. The model omits ctime, inode lifetime, mount and credential dimensions, and
the production contract may legitimately require more than the model represents.

### 5.4 Correct non-reuse (15)

P29-P42 (14 mutation controls) and P44 (the bound-vs-orphaned `fchmod` witness, where the model
separates the final mode: bound `0o600`, orphan `0o644`). Decisions were 10 deoptimisations, 4
identity misses and 1 refusal; all are correct non-reuse of a model-distinguishable pair.

## 6. Accounting on three separate axes

| Axis | Values |
| --- | --- |
| Model agreement (native) | agrees **48**, disagrees **0**, not applicable 0, correspondence unestablished 0 |
| Production decision | reused **14**, miss **4**, deoptimized **24**, refused **6**, environment-dependent skip 0 |
| Correctness | verified matching reuse **14**, supported-contract incorrect hit **0**, conservative refusal **19**, correct non-reuse **15**, unverified 0, harness failure 0 |

No success percentage is formed across the axes. The 48 pairs are a prespecified subset; the study
claims nothing about the other 166,374 − 48 model evaluations.

## 6.1 Status of the protocol: amended-protocol measurements

A-1 and A-2 were made **after** production outcomes had been observed. The results are therefore
reported as **amended-protocol measurements**, not as an untouched preregistered experiment. The
pair set, the states, the sequences, the thresholds and the frozen model were never changed in
response to a result; the amendments changed only how the fixture encodes the observation (A-1) and
how the modelled state is reconstructed (A-2).

The superseded executions are kept and give a direct sensitivity measurement:

| Execution | Verified reuses | Conservative refusals | Correct non-reuse | Recorded model disagreements |
| --- | --- | --- | --- | --- |
| v1, stdio fixture (A-1 defect) | 0 | 33 | 15 | **1** |
| v2, inode re-creation (A-2 first form) | 10 | 23 | 15 | 0 |
| v3, redundant `chmod` (A-2 final form, pre-idempotence) | 10 | 23 | 15 | 0 |
| **final, amended protocol** | **14** | **19** | **15** | **0** |

v1 recorded 47 agreements and one disagreement, on P44 (`fchmod_fd600_1`): the preexec-hook defect
meant the fixture never had the declared descriptors on fds 3 and 4, so both the source run and the
oracle observed `EBADF`. This is a **superseded harness defect**, not a genuine contradiction of the
TJ-R001 prediction, and it is excluded from the final population; it is recorded here so the
historical record does not claim that every execution had zero disagreements.

The comparison shows that the reconstruction policy moves the count of accepted reuses while the
safety categories do not change (0 incorrect hits in every pass). It does not show that TraceJIT
reuses when the inode or ctime changes; it shows the opposite, and that is why those dimensions are
part of the production observation but not of the model.

## 7. Failures, discrepancies, skips

- No supported-contract incorrect hit.
- No model-versus-native disagreement among the 48 final pairs or the 77 native cases. The superseded
  v1 execution recorded one disagreement (P44) caused by the A-1 harness defect; it is preserved and
  is not a genuine contradiction of the model.
- No skipped pair; every frozen pair has exactly one record.
- Two harness defects were found and corrected before any accepted result, both disclosed as
  amendments: A-1, stdio `fstat(1)` made every record ineligible and the Python preexec hook could
  not place fds 3/4; A-2, the reconstruction unlinked and re-created the destination (changing a
  production-observed inode) and always called `chmod` (changing ctime). Superseded records are kept
  at `evidence/production/superseded-v1-harness-defect/` and
  `evidence/production/superseded-v2-inode-recreation/`. No pair, state, sequence or threshold
  changed.

## 8. Verifier

`verify.py` re-hashes the eight model artifacts, the manifest, the protocol and the correspondence;
recomputes every pair's model observation, production decision and correctness from raw fields;
checks the pre-state reconstruction against the oracle's pre-state; and recomputes the decision. With
`--binary` it authenticates the executable bytes.

For every reuse it recomputes the **full production observation** from the committed cached report
and the fresh oracle: stdout by SHA-256, stderr, exit status, destination presence, destination mode,
destination content digest, workspace entry list, parent-directory mode, and the binding of the
recorded delivered observation to the report's own `stdout_bytes`. A missing required field — stdout bytes, stdout digest, stderr, exit status, or a workspace
field — makes the reuse `unverified_observation`, never a match; the verifier checks that the fields
exist before it compares them. All 14 reuses pass every one of those checks.

Result: all integrity gates pass, decision INCOMPLETE with the single reason
`cross_state_controls (6 cross-state verified reuses, threshold 8)`. The verifier summary separately
reports the split: 5 latent-tree cases (P10, P11, P13, P14, P15) and 1 physically instantiated
parent-mode case (P17).
`test_verify.py`: **26/26 tamper cases rejected** (omitted pair, duplicated pair, invalid modeled
state, mismatched pre-state, missing oracle, fabricated positive, skipped-as-pass, hidden incorrect
hit, contradictory model agreement, changed manifest observation, changed stdout digest, changed
stderr, changed exit status, changed destination mode, changed destination content, unbound delivered
observation, missing delivered workspace, missing stderr field, missing exit-status field, missing
oracle stdout digest, missing oracle return code, missing oracle stderr text, wrong binary, wrong
model, hidden native disagreement, edited protocol) and the unmodified control accepted.

## 9. Decision

**INCOMPLETE.** The exact reason is the unmet frozen cross-state threshold: 6 model-label
cross-state reuses against 8, of which 5 are latent-tree cases and 1 is a physically instantiated
parent-mode difference. The frozen accounting is unchanged and both readings fail the gate. Every other acceptance condition holds: 39/39 sequences
classified, 77/77 native cases accounted for, 48/48 frozen pairs accounted for, 0 incorrect hits, 1
read-only and 1 output-producing control (5 and 9 in fact), 14 mutation controls across 9 families,
all refusals classified, verifier integrity and tamper tests passing, `cargo fmt --all -- --check`
and `cargo clippy --workspace --all-targets --all-features -- -D warnings` both clean, and no
production, admission or guard change.

The threshold is not lowered. Reaching it would need more genuinely cross-state pairs that production
accepts — on this host only the latent `tree` dimension and the group/other parent-mode bits produced
them — and that is a new, separately frozen campaign.

## 10. Not claimed

Production guard minimality; formal refinement of complete Linux semantics; universal execution
equivalence; that all modeled-equivalent states are reusable; that any observed refusal is
unnecessary; improved performance; independent external human reproduction.
