# TJ-Q001: contract reconciliation

Every statement below was checked against the merged source at `3fe2d399` (tree `29b426e9`), not
against a design intent. The left column quotes the public documentation; the middle column gives
the implementing code; the right column gives the verdict. A divergence is either corrected in the
documentation (and marked **corrected**) or recorded as an open limitation (**limitation**).

Checked documents: `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md` (the contract),
`docs/P0_F1_PHASE_D_EVIDENCE.md` (the round-6 evidence and its measurement boundary),
`docs/LIMITATIONS.md`, `docs/REPRODUCTION_PACKAGE.md`.

## 1. Statements that disagree with the merged implementation

| Statement | As written | What the merged code does | Verdict |
| --- | --- | --- | --- |
| Design status, `P0_F1_OUTPUT_PERMISSION_DESIGN.md:3-4` | "design revision only. No production code changed. Production implementation remains gated on independent approval of this revision." | The contract is implemented and PR #79 merged at `3fe2d399`. | **corrected**: the status now records the merge commit and tree, and names this study as the qualification. The design-time table is kept as history. |
| Obligation matrix preamble, `:348-349` | "'Observed today' is what the current production code records or enforces." | The column describes the base **before** PR #79 (`linux.rs` ignored `SYS_umask`, ignored `clone` flags, had no ACL probe, recorded a full `st_mode`). Read against the merged tree the sentence is false. | **corrected**: the preamble now says both location and observation columns describe the pre-PR base, not the merged implementation. |
| Header table, `:7-16` | no implementation row; "Production diff in this branch \| none" | The branch was merged as PR #79. | **corrected**: an `Implementation` row is added. The remaining design-time rows are unchanged history. |

No other divergence was found. In particular, no supported/refused/limitation row was made more
permissive by the merge, and no documented obligation is missing from the merged code.

## 2. Statements that agree with the merged implementation

| Contract statement | Implementing code (verified) | Verdict |
| --- | --- | --- |
| An observed `umask` argument is normalized to `0777` | `crates/tracejit-trace/src/linux.rs:1544` (`args[0] as u32 & 0o777`) | agrees |
| The `umask` return value is normalized the same way | `crates/tracejit-trace/src/linux.rs:3057` (`result as u32 & 0o777`) | agrees |
| `CLONE_FS` is refused from the parsed flags, not from the ptrace event class | `linux.rs:1554-1562` (`clone`), `:1580-1583` (`clone3`) | agrees |
| Validation reads the supervisor mask without calling `umask(2)` | `crates/tracejit-guards/src/permission.rs:877` (`validate_process_umask`), `:83` (`self_umask`) | agrees |
| `NoNewPrivs` is the value the command inherited: capture reads the supervisor | `crates/tracejit-trace/src/linux.rs:6160-6185` (`credential_domain`: `CapBnd` from the tracee, `NoNewPrivs` from `/proc/self/status`) | agrees |
| The domain's `extra` field carries `CapBnd:` and `NoNewPrivs:` and validation compares the supervisor's keys | `crates/tracejit-guards/src/permission.rs:140-152` (`credential_domain_self`), `:1022` (`validate_credential_domain`) | agrees |
| The output artifact stores a normalized `07777` mode and a separate file type, and rejects out-of-domain bits | `crates/tracejit-cache/src/lib.rs:57-60` (fields), `:1452-1461` (decode checks): mode must satisfy `mode & !0o7777 == 0`, version-3 type must be `S_IFREG` | agrees |
| ACL-bearing parents and destinations are refused | `linux.rs:6362-6363` (parent default/access ACL), `:6491` (destination access ACL); `permission.rs:252-253`, `:362`; cache preconditions `lib.rs:1388`, `:4236` | agrees |
| A restored object is checked for an ACL before publication | `crates/tracejit-cache/src/lib.rs:3959` (staging inode), `:4236` (destination) | agrees |
| Standard input identity is the content of a regular file; `/dev/null` is `Empty` by file type; anything else is `Unfingerprintable` and refuses reuse | `crates/tracejit-guards/src/lib.rs:494-540` (content digest; `/dev/null` matched by `rdev`; no byte-count fallback), refusal at `crates/tracejit-core/src/lib.rs:514` | agrees |
| The `PROVEN` tier requires seccomp and Landlock to be installed | `tracejit doctor` on this host: `"seccomp": true`, `"landlock_abi": 8`, `"proven": true`; the positive control `enforced_execution_is_proven_reused_and_invalidated` reuses and then invalidates | agrees |

## 3. Reproduction instructions

| Instruction | Check | Verdict |
| --- | --- | --- |
| `cargo build --release -p tracejit-cli` (`REPRODUCTION_PACKAGE.md`) | executed with `--locked` on a clean worktree of `3fe2d399`; binary `9d5282e0…` | agrees |
| `minimal_repro.py --expect sound --trials 2`, `umask_return_repro.py --expect sound --trials 2` | executed unchanged; 14/14 and 6/6 sound | agrees |
| `run_campaign.py --matrix matrix_v2.json --out-dir …` | executed unchanged with the merged binary; 111 records | agrees |
| Paths named in `P0_F1_PHASE_D_EVIDENCE.md` §13.8 (`scripts/phase_k4_restore_fault.sh`, `scripts/demo.sh`, `benchmarks/phase_w1/audit.py`, `benchmarks/phase_af/enforcement_lifecycle.py`, `benchmarks/realworld/census.py`, `research/p0/campaign/raw/revision6-regression/`) | all present at `3fe2d399` | agrees |
| `REPRODUCTION_PACKAGE.md` step 3–4 exports | unchanged; not re-run in this qualification (out of scope) | not checked here |

## 4. Measurement boundary in `P0_F1_PHASE_D_EVIDENCE.md` §11.3 and §13.9

Those sections state, correctly for their own round, that the 111-record campaign figures belong to
binary `d7a137cb` from `143a45a` and are not a measurement of the PR #79 head. This study does not
edit that document: its boundary statement is true about the evidence it reports. TJ-Q001 adds a
separate measurement of the merged binary and labels it as such in
`qualification-report.md` and `decision-delta.json`. The two must not be merged into one figure.

## 5. Limitations that remain, and are correctly documented

| Limitation | Documentation | Verdict |
| --- | --- | --- |
| Validate-to-restore TOCTOU; no filesystem freeze | `LIMITATIONS.md` "Correctness boundaries" | unchanged, still true |
| Multi-output restore is not crash-atomic (single output is atomic by rename) | `LIMITATIONS.md` | unchanged, still true; not re-tested here |
| Restored outputs carry recorded atime/mtime, which is observable | `LIMITATIONS.md` "Restored output metadata" | observed in this campaign as `documented_output_timestamp_boundary` on 12 hits |
| Unmodeled syscalls and userspace influence force refusal or, in an unmodeled case, can be missed | `LIMITATIONS.md` | unchanged, still true |
| Securebits are not captured; the argument is that no credential transition is admitted | `P0_F1_OUTPUT_PERMISSION_DESIGN.md` §5.3 | agrees with the merged code: credential-changing syscalls have no decode arm and an exec digest change is refused |

## 6. What the reconciliation does not claim

That the design document is a complete description of the implementation, that every obligation row
is exercised by the campaign, or that a documented limitation is closed. It establishes only that the
public statements checked above describe the merged code, and that the three statements which did not
were corrected in the documentation rather than left standing.
