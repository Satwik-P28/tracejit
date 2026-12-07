# P0: observation-completeness audit artefacts

This directory holds the investigation required by the P0 assignment: a preregistered paired-state
campaign that diffs admitted cache hits against an independent fresh-execution oracle.

Read `PROTOCOL.md` first: it is the frozen preregistration (obligation matrix, hypotheses, case
matrix, verdict rules, exclusions). The findings are in
[`docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md`](../../docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md).

## Layout

| Path | Role |
| --- | --- |
| `PROTOCOL.md` | Preregistered protocol, frozen before the campaign ran |
| `campaign/matrix.json` | 109 frozen paired-state cases, seed 20261207 |
| `campaign/make_matrix.py` | Deterministic generator; regenerating must be byte-identical |
| `campaign/run_campaign.py` | Harness: independent oracle, comparison, verdicts |
| `campaign/p0_driver.c` | Synthetic fixture driver (one deterministic operation per call) |
| `campaign/minimal_repro.py` | Harness-independent minimal reproduction of P0-F1 |
| `campaign/raw/results.jsonl` | Per-case evidence: invocations, guards, both observations, diffs |
| `campaign/raw/summary.json` | Counts by verdict and family |
| `campaign/raw/environment.json` | Provenance: binary hashes, kernel, libc, matrix hash |
| `campaign/raw/minimal_repro.txt` | Captured output of `minimal_repro.py` |

`campaign/work/`, `campaign/cache/`, `campaign/snapshot/` and `campaign/bin/` are scratch and
git-ignored.

## Requirements

Linux x86_64, `cc`, Python 3.9+, a TraceJIT release build at `target/release/tracejit`, and
ptrace permitted for child tracing (`yama.ptrace_scope=1` is sufficient; the harness runs the
same uid). No network access, no paid compute, no privileged kernel configuration.

## Run

```bash
cargo build --release -p tracejit-cli
python3 research/p0/campaign/run_campaign.py --selftest   # comparator plants and detects mismatches
python3 research/p0/campaign/run_campaign.py              # full campaign, writes raw/
python3 research/p0/campaign/minimal_repro.py             # minimal P0-F1 reproduction
```

Useful flags: `--only CASE_ID …`, `--keep` (preserve workspace for inspection), `--list`.

## Method in one paragraph

For each case the harness builds pre-state A, records a candidate, confirms a warm hit, applies
the preregistered mutation to obtain B, runs one decision invocation in B, rebuilds B
deterministically and runs the same command natively from it, then diffs
`(stdout, stderr, exit, whole-workspace type/content/mode/nlink)` between the two. mtime is
compared and reported separately because a restored file carries its recorded mtime by design
(contract §8). Verdicts: `hit_sound`, `hit_sound_metadata_boundary`, `FALSE_HIT`, `conservative`,
`unsupported`, `control_failed`, `error`, `reconstruction_divergence`. A case whose warm run does
not hit is never counted as passing.

## Interpreting the evidence

`FALSE_HIT` includes the four `HIDDEN-*` planted RDTSC/`AT_RANDOM` controls. Those are documented
userspace-only boundaries (contract §11.4), excluded from the supported-contract denominator, and
exist to prove the oracle can detect a real divergence. The supported-contract false hits are
`PROC-01`, `PROC-03`, `PROC-04`, `FD-06`, `RESTORE-02`, `RESTORE-03`.
