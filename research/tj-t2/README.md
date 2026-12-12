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
| `test-plans.md` | One differential test per ranked risk: setup, two arms, observation, and what counts as a gap and as no gap. Carries the run status of each plan. |
| `appendix.md` | Appendix A: writes through an inherited regular-file descriptor (Q1), proven by code reading. Appendix B: merged-stream ordering, proven by execution outside the repository (Q6). |

## Method

Every claim below is either (a) read from the code at the base commit, with file and line, (b)
taken from merged evidence in this repository and named, or (c) labelled *suspected* and given the
observation that would settle it.

**Executed for this document:** one small C ordering experiment outside the repository
(`appendix.md` Appendix B). Nothing was executed against TraceJIT: this host has no Rust toolchain
and no prebuilt binary, so all three test plans are specified but unrun. See `test-plans.md`
"Results" for the commands and the reason.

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

Follow-up read (`Q1`, inherited descriptors): `crates/tracejit-trace/src/linux.rs` 868-949,
1835-1842, 3449-3479, 4393-4410, 4923-4943; `crates/tracejit-effects/src/lib.rs` 1771-1783;
`crates/tracejit-core/src/lib.rs` 1399-1445, 1784-1810.

Follow-up executed (outside the repository, `/tmp/tj-t2-q6`):

```bash
cargo --version; rustc --version; ls target/release/tracejit   # all absent: no toolchain, no binary
cc --version                                                   # cc 13.3.0 present
cd /tmp && mkdir -p tj-t2-q6 && cd tj-t2-q6
cc -O2 -Wall -Wextra -Werror duo.c -o duo
: > merged.log && ./duo > merged.log 2>&1 && od -c merged.log   # A1 B1 A2 B2
find / -name tracejit -type f -not -path '*/chats/*' 2>/dev/null # no output
```

Documents read for merged evidence: `docs/TOCTOU_CORRECTNESS_BOUNDARY.md`,
`docs/CONCURRENT_CACHE_SAFETY.md`, `docs/OUTPUT_RESTORE_SEMANTICS.md`, `docs/LIMITATIONS.md`,
`docs/research/EXECUTION_EQUIVALENCE.md`, `research/tj-r001/REPORT.md`,
`research/tj-q001/qualification-report.md`, `research/tj-q002/decision.md`, and the P0-F1 sections
of `PROJECT_STATE.md`.

## What this document does not do

- It does not run any of the three tests in `test-plans.md` against TraceJIT. Plan 3 was measured
  only on its native side, without TraceJIT.
- It does not propose a production change. Each test is designed to be runnable with the current
  binary and the current hooks.
- It does not rename, weaken or extend any existing claim.
