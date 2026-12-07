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
| `campaign/matrix.json` | 109 frozen v1 paired-state cases, seed 20261207 (unchanged) |
| `campaign/matrix_v2.json` | Amendment 2: 111 records / 109 distinct specifications |
| `campaign/make_matrix.py` | Deterministic generator; regenerating `matrix.json` must be byte-identical |
| `campaign/amend_matrix.py` | Publishes the v2 amendment and `raw/matrix-report.json` |
| `campaign/p0_harness.py` | Observation model, comparator, independent verdict fields |
| `campaign/run_campaign.py` | Harness: native-only oracle reconstruction, comparison, verdicts |
| `campaign/recompute_amended.py` | Reclassifies the earlier amended runs under the corrected rules |
| `campaign/recompute_r3.py` | Recomputes verified/partial control populations without re-execution |
| `campaign/recompute_original.py` | Re-classifies the v1 records without re-executing them |
| `campaign/test_p0_harness.py` | Comparator tests and the warm×decision verdict matrix |
| `campaign/p0_driver.c` | Synthetic fixture driver (one deterministic operation per call) |
| `campaign/minimal_repro.py` | Seven counterexamples, precondition assertions, `--expect sound` |
| `campaign/raw/results.jsonl` | v1 per-case evidence (preserved unchanged) |
| `campaign/raw/summary.json` | v1 counts by verdict and family (preserved unchanged) |
| `campaign/raw/environment.json` | v1 provenance (preserved unchanged) |
| `campaign/raw/minimal_repro.txt` | v1 captured output (preserved unchanged) |
| `campaign/raw/recomputed-original/` | Corrected accounting of the v1 records, no re-execution |
| `campaign/raw/run-a/`, `raw/run-b/` | Two complete version-2 runs (historical; dirty-tree provenance) |
| `campaign/raw/recomputed-amended/` | Version-2 records reclassified under the corrected rules |
| `campaign/raw/run-c/`, `raw/run-d/` | Two complete corrected runs from the clean `ea5683f` tree |
| `campaign/raw/recomputed-r3/` | R3 control populations for all four committed campaigns |
| `campaign/raw/matrix-report.json` | Schema validation, duplicates and amendments |
| `campaign/raw/minimal-repro/` | Version-2 reproduction log and acceptance-mode log |
| `campaign/raw/minimal-repro-v2/` | Machine-readable trials with execution IDs, plus acceptance log |

`campaign/work/`, `campaign/cache/`, `campaign/snapshot/` and `campaign/bin/` are scratch and
git-ignored.

## Requirements

Linux x86_64, `cc`, Python 3.9+, a TraceJIT release build at `target/release/tracejit`, and
ptrace permitted for child tracing (`yama.ptrace_scope=1` is sufficient; the harness runs the
same uid). No network access, no paid compute, no privileged kernel configuration.

## Run

```bash
cargo build --release -p tracejit-cli
python3 research/p0/campaign/amend_matrix.py              # matrix_v2.json + schema report
python3 research/p0/campaign/run_campaign.py --selftest   # 63 harness tests
python3 research/p0/campaign/recompute_original.py        # recounts the v1 records
python3 research/p0/campaign/recompute_amended.py         # reclassifies runs A and B
python3 research/p0/campaign/recompute_r3.py              # splits verified/partial control populations
python3 research/p0/campaign/run_campaign.py --out-dir raw/run-c
python3 research/p0/campaign/run_campaign.py --out-dir raw/run-d
python3 research/p0/campaign/minimal_repro.py --trials 2 --out raw/minimal-repro-v2/results.json
```

Useful flags: `--only CASE_ID …`, `--keep` (preserve workspace for inspection), `--list`.

## Method in one paragraph

For each case the harness builds pre-state A, records a candidate, runs the warm control, applies
the preregistered mutation to obtain B, measures B, runs one decision invocation in B, then removes
the cached workspace and rebuilds B at the same absolute path using harness filesystem operations and
native fixture executions only. It verifies the reconstruction on type, content, size, mode, uid,
gid, nlink, hardlink topology and nanosecond timestamps, runs the same command natively from it, and
diffs `(stdout, stderr, exit, whole-workspace manifest)` including canonical hardlink groups and
nanosecond timestamps. Verdicts are independent fields; a case whose warm run does not hit is
recorded as a control failure and its decision-stage outcome is still reported. Timestamp
differences are classified as written-path (documented boundary), unwritten atime-only
(measurement-induced) or unwritten mtime/combined (unexplained). A reconstruction with unreadable
content is partial, never valid.

## Interpreting the evidence

`false_hit_boundary` covers the four `HIDDEN-*` planted RDTSC/`AT_RANDOM` controls. Those are
documented userspace-only boundaries (contract §11.4), excluded from the supported-contract
denominator, and exist to prove the oracle can detect a real divergence. The seven
supported-contract false hits are `PROC-01`, `PROC-03`, `PROC-04`, `PROC-08`, `FD-06`, `RESTORE-02`
and `RESTORE-03`; each is reproduced twice by `minimal_repro.py`, whose `--expect sound` branch is
the acceptance test for a future correction. It accepts a matching hit or correct conservative
execution, including a correction that refuses admission from the cold invocation onward, and
requires the expected output to be present with the recipe's fresh-execution mode.
