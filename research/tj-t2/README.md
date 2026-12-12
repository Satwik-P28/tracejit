# TJ-T2: boundary survey of safe execution reuse

**Status:** draft survey and plan. No experiment was executed for this document. No production
file, protocol file, guard, runner or admission rule was changed.

**Scope:** observation completeness and correctness. Where the reuse decision is provably sound,
where it is suspected to be weak, and where it is simply unsupported.

**Base:** `ed18578deda93217b4bb9794b97a0a903f4eb31a` (merge of PR #82), branch
`research/tj-t2-boundary-survey`.

**Non-interference:** this branch does not read, write, rebase or push
`research/tj-e001-eligibility-weighted-economics`, PR #83, or any file under `research/tj-e001/`.
It starts from `main` at the commit above, which is not the TJ-E001 head.

## Files

| File | Contents |
| --- | --- |
| `survey.md` | The seven questions. For each: what the code does, what is proven, what is suspected, what is unsupported. |
| `risk-table.md` | The three highest-value risks with the file and line that grounds each, plus the coverage table for TJ-R001, TJ-Q001, TJ-Q002 and P0-F1. |
| `test-plans.md` | One differential test per ranked risk: setup, two arms, observation, pass/fail. |

## Method

Every claim below is either (a) read from the code at the base commit, with file and line, (b)
taken from merged evidence in this repository and named, or (c) labelled *suspected* and given the
observation that would settle it. Nothing was executed against the product.

## Read-only commands used

All commands were run from the repository root at the base commit. Output is summarised, not
pasted in full.

```bash
git log -1 --format='%H %s'          # base commit ed18578
git status -sb                       # clean tree before the branch was created
find crates -name '*.rs' | xargs wc -l | sort -n | tail -40
grep -n "write_all(&report.stdout)\|write_all(&report.stderr)\|stderr().write_all(text" \
  crates/tracejit-cli/src/main.rs
grep -n "let guards = validate_all\|let restore = cache.restore_outputs\|let admitted = match reuse_hit" \
  crates/tracejit-core/src/lib.rs
grep -n "let owned = matches!" crates/tracejit-guards/src/permission.rs
grep -n "Write(WriteEffect::File(_)) => EffectProperties" crates/tracejit-effects/src/lib.rs
grep -n "pub fn classify" crates/tracejit-effects/src/lib.rs
grep -in "non-file output cannot be restored" crates/tracejit-core/src/lib.rs
grep -n "fn is_restorable_regular_file\|fn output_paths" crates/tracejit-core/src/lib.rs
grep -n "if has_symlink_ancestor" crates/tracejit-core/src/lib.rs
grep -n "fn validate_output_precondition\|fn validate_destination_inspection" crates/tracejit-cache/src/lib.rs
grep -n "PTRACE_EVENT_CLONE" -A8 crates/tracejit-trace/src/linux.rs
```

Line-numbered reads (`read_files` with an explicit offset) covered: `crates/tracejit-effects/src/lib.rs`
60-289, 1020-1169, 1690-1829; `crates/tracejit-guards/src/lib.rs` 55-234, 1780-2050, 2233-2472;
`crates/tracejit-guards/src/permission.rs` region 539-567 and 1022-1039; `crates/tracejit-core/src/lib.rs`
580-799, 1180-1519; `crates/tracejit-cache/src/lib.rs` 699-760, 943-1065; `crates/tracejit-trace/src/linux.rs`
550-624, 1040-1169, 1960-2249, 2960-3039, 3345-3399, 3750-3899, 5085-5214, 6140-6229.

Documents read for merged evidence: `docs/TOCTOU_CORRECTNESS_BOUNDARY.md`,
`docs/CONCURRENT_CACHE_SAFETY.md`, `docs/OUTPUT_RESTORE_SEMANTICS.md`, `docs/LIMITATIONS.md`,
`docs/research/EXECUTION_EQUIVALENCE.md`, `research/tj-r001/REPORT.md`,
`research/tj-q001/qualification-report.md`, `research/tj-q002/decision.md`, and the P0-F1 sections
of `PROJECT_STATE.md`.

## What this document does not do

- It does not measure anything. The three tests in `test-plans.md` are specified, not run.
- It does not propose a production change. Each test is designed to be runnable with the current
  binary and the current hooks.
- It does not rename, weaken or extend any existing claim.
