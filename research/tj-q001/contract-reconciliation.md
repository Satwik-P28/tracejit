# TJ-Q001: contract reconciliation

Every statement below was checked against the merged source at `3fe2d399` (tree `29b426e9`), not
against a design intent. The left column quotes the public documentation; the middle column gives the
implementing code; the right column gives the verdict. A divergence is either corrected in the
documentation (and marked **corrected**) or recorded as an open limitation (**limitation**).

Checked documents: `README.md`, `docs/FINAL_CORRECTNESS_CONTRACT.md`, `docs/REPRODUCTION_PACKAGE.md`,
`docs/INSTALL.md`, `SAFETY.md`, `SPEC.md`, `PROJECT_STATE.md`, `docs/PAPER_CLAIMS_LEDGER.md`,
`docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md` (the contract), `docs/P0_F1_PHASE_D_EVIDENCE.md` (the round-6
evidence and its measurement boundary), `docs/LIMITATIONS.md`.

## 1. Statements that disagreed and were corrected

| Statement | As written | What the merged code does | Verdict |
| --- | --- | --- | --- |
| Design status, `P0_F1_OUTPUT_PERMISSION_DESIGN.md:3-4` | "design revision only. No production code changed. Production implementation remains gated on independent approval of this revision." | The contract is implemented and PR #79 merged at `3fe2d399`. | **corrected**: the status records the merge commit and tree and names this study. The design-time table is kept as history. |
| Obligation matrix preamble, `:348-349` | "'Observed today' is what the current production code records or enforces." | The column describes the base **before** PR #79 (`linux.rs` ignored `SYS_umask`, ignored `clone` flags, had no ACL probe, recorded a full `st_mode`). | **corrected**: the preamble now says both columns describe the pre-PR base. |
| Header table, `:7-16` | no implementation row; "Production diff in this branch \| none" | The branch was merged as PR #79. | **corrected**: an `Implementation` row is added. |
| `README.md:71-74` | a second `run --admission always -- echo hello` line printed "Reused" | `echo` refuses reuse: its stdin here is a pipe, `StdinIdentity::Unfingerprintable`, and the CLI runs it directly (`crates/tracejit-core/src/lib.rs:514`). `/bin/true` with `--admission always` and `< /dev/null` reuses. | **corrected** |
| `README.md:105` | the `gzip -k -f` demo promised a hit that restores `corpus.txt.gz` | `gzip -k -f` unlinks and recreates its destination; the recorded failed/retired inode history cannot be revalidated, so the record is refused at reuse (`crates/tracejit-trace/src/linux.rs:3772`, `:3792`). The verified demo is `gzip -9 -n -c … < /dev/null`. | **corrected** |
| `README.md:147-169` | "every guard passes, once, immediately before any cached byte is exposed", with no publication check | After the backups and before the destination rename the restore re-checks the destination identity and its in-place permission state (`crates/tracejit-cache/src/lib.rs:4356`, `:4400`, `:4449`). | **corrected**: the two checks and their scope are stated. |
| `README.md` host table | reuse implied with `ptrace` alone | A fingerprintable standard input is required, and an output needs a supported writable, non-id-mapped mount (`crates/tracejit-guards/src/permission.rs:1883-1935`). | **corrected**: two requirement rows added. |
| `docs/FINAL_CORRECTNESS_CONTRACT.md` §2 | identity list omitted standard input | Stdin identity is the content of a regular file or `/dev/null`; anything else is refused (`crates/tracejit-guards/src/lib.rs:494-540`, `crates/tracejit-core/src/lib.rs:514`). | **corrected** |
| `docs/FINAL_CORRECTNESS_CONTRACT.md` §4 | no inherited-descriptor rule | An access check replays only for the recorded credential domain; a record without one fails closed; a descriptor-flag query replays only for a descriptor this execution created (`crates/tracejit-guards/src/lib.rs:2437-2478`; credential domain `crates/tracejit-trace/src/linux.rs:6160-6185`, `crates/tracejit-guards/src/permission.rs:140-152`, `:1022`). | **corrected** |
| `docs/FINAL_CORRECTNESS_CONTRACT.md` §4 | no mount-verification rule | The output filesystem must be a supported writable mount with an agreed mount id and a kernel-verified absent id-mapping; otherwise the record is refused (`crates/tracejit-guards/src/permission.rs:1883-1935`). | **corrected** |
| `docs/FINAL_CORRECTNESS_CONTRACT.md` §8-§9 | no output pre-state or transition-history rule | The recorded output pre-state is re-verified inside the transaction; the destination identity and permission state are re-checked before publication; a creation and its final state must be connected by a recorded, ordered, complete metadata-transition chain; retired inodes are refused (`crates/tracejit-cache/src/lib.rs:4356`, `:4400`, `:4449`; `crates/tracejit-core/src/lib.rs:3313`, `:3505-3639`, `:4499-4593`; `crates/tracejit-trace/src/linux.rs:7383`). | **corrected** |
| `docs/REPRODUCTION_PACKAGE.md:42-43` | `tracejit run -- gzip -6 -c in.bin` promised guarded reuse | Without `--admission always` the run is native and nothing is reused; without a contract ordinary gzip is `UNKNOWN`; a pipe stdin is refused. | **corrected**: both steps state `--admission always --contract allocator-entropy-v1` and `< /dev/null`, and export `TRACEJIT_CACHE_DIR`. |
| `docs/INSTALL.md` | host requirements named `ptrace` and advisory locking only | Output files also need a supported writable, non-id-mapped mount. | **corrected** |
| `SAFETY.md` "validating twice" | "validating twice was measured to double the work without changing the window" | Re-validating the whole guard set a second time doubles the work; the restore transaction adds two narrow publication checks that cover only the published output. | **corrected** |
| `SAFETY.md` fail-closed list | destination replacement and in-place permission change were absent | Both refuse the reuse (`crates/tracejit-cache/src/lib.rs:4400`, `:4449`). | **corrected** |
| `SPEC.md` §14 reuse step 2 | rename without a recheck | The rename happens after the destination identity and permission state are re-checked. | **corrected** |

`PROJECT_STATE.md` and `docs/PAPER_CLAIMS_LEDGER.md` were inspected and left unchanged: no statement in
them is contradicted by the merged code. The ledger already retracts the concurrent-writer claim and
qualifies the "never produces an incorrect HIT" claim; `PROJECT_STATE.md` is a log whose safety
invariants remain true, and an omission from a log is not a false claim.

## 2. Statements that agree with the merged implementation

| Contract statement | Implementing code (verified) | Verdict |
| --- | --- | --- |
| An observed `umask` argument is normalized to `0777` | `crates/tracejit-trace/src/linux.rs:1544` | agrees |
| The `umask` return value is normalized the same way | `crates/tracejit-trace/src/linux.rs:3057` | agrees |
| `CLONE_FS` is refused from the parsed flags | `linux.rs:1554-1562`, `:1580-1583` | agrees |
| Validation reads the supervisor mask without calling `umask(2)` | `permission.rs:877`, `:83` | agrees |
| `NoNewPrivs` is the value the command inherited | `linux.rs:6160-6185`; `permission.rs:140-152`, `:1022` | agrees |
| The output artifact stores a normalized `07777` mode and a separate file type | `crates/tracejit-cache/src/lib.rs:57-60`, `:1452-1461` | agrees |
| ACL-bearing parents and destinations are refused | `linux.rs:6362-6363`, `:6491`; `permission.rs:252-253`, `:362`; `cache/lib.rs:3959`, `:4236` | agrees |
| Standard input identity is the content of a regular file; `/dev/null` is `Empty`; anything else refuses reuse | `guards/lib.rs:494-540`; `core/lib.rs:514` | agrees |
| The `PROVEN` tier requires seccomp and Landlock to be installed | `tracejit doctor` on this host: `seccomp: true`, `landlock_abi: 8`, `proven: true`; the proven-reuse control passes | agrees |

## 3. Reproduction instructions

| Instruction | Check | Verdict |
| --- | --- | --- |
| `cargo build --release -p tracejit-cli` | executed with `--locked` on a clean worktree of `3fe2d399`; binary `9d5282e0…` | agrees |
| `minimal_repro.py --expect sound --trials 2`, `umask_return_repro.py --expect sound --trials 2` | executed unchanged; 14/14 and 6/6 sound | agrees |
| `run_campaign.py --matrix matrix_v2.json --out-dir …` | executed unchanged with the merged binary; 111 records | agrees |
| `revision2_repro.py` … `revision5_repro.py --expect sound` | executed unchanged; 28 sound, 2 capability skips, 0 failures | agrees |
| `REPRODUCTION_PACKAGE.md` steps 3–4 | corrected to state the admission flag, the contract and the stdin redirect; step 4 was re-run on the qualified binary and reported `Executed`, not `Reused` | agrees |
| Paths named in `P0_F1_PHASE_D_EVIDENCE.md` §13.8 | all present at `3fe2d399` | agrees |

## 4. Measurement boundary in `P0_F1_PHASE_D_EVIDENCE.md` §11.3 and §13.9

Those sections state, correctly for their own round, that the 111-record campaign figures belong to
binary `d7a137cb` from `143a45a` and are not a measurement of the PR #79 head. This study does not edit
that document. TJ-Q001 adds a separate measurement of the merged binary and labels it as such in
`qualification-report.md` and `decision-delta.json`.

## 5. Limitations that remain, and are correctly documented

| Limitation | Documentation | Verdict |
| --- | --- | --- |
| Validate-to-restore TOCTOU for inputs other than the published output | `LIMITATIONS.md`, `SAFETY.md`, `README.md` §8 | unchanged, still true; the publication checks narrow it to the published output only |
| Multi-output restore is not crash-atomic | `LIMITATIONS.md` | unchanged, still true |
| Restored outputs carry recorded atime/mtime | `LIMITATIONS.md` | observed as `documented_output_timestamp_boundary` on 12 hits |
| Unmodelled syscalls force refusal or can be missed | `LIMITATIONS.md` | unchanged, still true |
| Securebits are not captured; no credential transition is admitted | `P0_F1_OUTPUT_PERMISSION_DESIGN.md` §5.3 | agrees with the merged code |

## 6. What the reconciliation does not claim

That the design document is a complete description of the implementation, that every obligation row is
exercised by the campaign, or that a documented limitation is closed. It establishes only that the
public statements checked above describe the merged code, and that the statements which did not were
corrected in the documentation rather than left standing.
