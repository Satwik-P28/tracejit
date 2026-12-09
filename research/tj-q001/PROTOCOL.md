# TJ-Q001: post-merge correctness qualification — preregistered protocol

Status: **frozen before any measurement** (revision 1). This file, `protocol.json` and `README.md`
are committed before the qualification binary is built and before any campaign or regression runs.
If a parameter must change, an amendment is appended to §10 with the reason, and every measurement
taken under the earlier parameter is superseded rather than edited.

| | |
| --- | --- |
| Assignment | TJ-Q001, independent reviewer |
| Repository | `Satwik-P28/tracejit` |
| Pinned base | `3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994` (merge of PR #79) |
| Branch | `research/tj-q001-post-merge-qualification` |
| PR | #79 is merged and closed; this study does not reopen it and does not modify it |
| Unit of work | `research/tj-q001/` only |
| Production Rust source | **not modified**; no admission-rule change, no guard weakening, no optimisation |
| Historical evidence | read only; nothing under `research/p0/campaign/raw/` or `research/tj-r001/` is edited |
| Budget | 2 CPU-hours of execution; no paid compute, no new dependency, no privileged infrastructure |

## 1. Question

Does the merged implementation satisfy its bounded output-permission correctness contract across the
original acceptance population, and can every observed change from the previously qualified
implementation be explained without weakening admission? Does the public documentation describe the
merged implementation accurately?

This is a qualification, not a discovery campaign. No new corpus is built and no eligibility that an
earlier round sacrificed is recovered.

## 2. Falsifiable claim (must not be assumed true before running)

The merged implementation at the pinned commit produces zero supported-contract incorrect hits in the
original 111-record observation-completeness campaign; detects all four original planted boundary
mismatches; passes all fourteen mandatory minimal permission regressions and all six umask
regressions; passes the focused permission, restoration, descriptor, stdin and credential
regressions; retains genuine positive reuse controls on supported environments; accounts for every
observed eligibility and decision change relative to the previously qualified campaign; and has
public correctness documentation consistent with its actual admission rules.

## 3. Frozen population and controls

| Item | Value |
| --- | --- |
| Campaign matrix | `research/p0/campaign/matrix_v2.json` |
| Matrix SHA-256 | `bcf3ef6ee9cca9fca12af1825f53cd7fe85c57fbd0aa963222e6e14f8a83206a` |
| Records / distinct specifications | 111 / 109 (matrix version 2, amending `matrix.json` `5a6beae9…`) |
| Duplicate records | `ORDER-03` (of `ALIAS-01`), `NEG-09` (of `RENAME-08`) |
| Control population | 57 `forced_invalidation`, 41 `positive_hit`, 7 `hypothesis_probe`, 4 `planted_mismatch`, 2 `isolation` |
| Planted boundary mismatches | `HIDDEN-01`, `HIDDEN-02`, `HIDDEN-03`, `HIDDEN-04` |
| Partial reconstructions (never counted as verified) | `META-01`, `META-10`, `NEG-05` |
| Equivalence scopes | 108 `native`, 2 `identity_isolation`, 1 `controlled_unverified` (`CONTRACT-01`) |
| Historical comparison | `research/p0/campaign/raw/revision5/campaign/` (binary `d7a137cb`, source `143a45a`) |
| Historical matrix driver | `research/p0/campaign/run_campaign.py` + `p0_harness.py`, unchanged |

The historical `results.jsonl` (`cf1dffe1…`), `summary.json` (`52a18295…`) and `environment.json`
(`f9cdc038…`) in `raw/revision5/campaign/` are the comparison baseline. They are inherited evidence
from an earlier binary and are labelled as such everywhere they appear.

## 4. Acceptance thresholds (fixed before execution)

| Gate | Threshold |
| --- | --- |
| Clean-source provenance | worktree clean at `3fe2d399`, tree `29b426e9`, binary SHA-256 recorded, no substitution of an older binary |
| Records accounted for | 111 of 111, including failures, refusals, identity misses and partial reconstructions |
| Supported-contract incorrect hits | **0** in the verified population of 108 |
| Planted mismatch detections | **4 of 4** |
| Minimal permission trials | **14 of 14** sound (`--expect sound --trials 2`, 7 recipes) |
| Umask trials | **6 of 6** sound (`--expect sound --trials 2`, 3 cases) |
| Focused regressions | every non-skipped test in the frozen filter sets passes; a skip is never a pass |
| Positive controls | at least one genuine verified read-only reuse and one genuine output-producing reuse on this host; otherwise INCOMPLETE |
| Historical change | every decision or control change from `raw/revision5/campaign` is classified and carries a reason from the current record; no unexplained change |
| Evidence verifier | integrity checks pass and all tampered copies are rejected |
| Documentation | public correctness statements agree with the implementation (or are corrected here) |
| Style gates | `cargo fmt --all -- --check` and strict workspace Clippy, exit 0 |
| Production source | no change to `crates/**`, to an admission rule or to a guard |

Not a pass: a skipped trial counted as a positive, an invalidation with no preceding warm hit, an
incorrect hit concealed by an unrelated control failure, a planted mismatch counted as a native
verified success, or a missing mandatory regression result.

## 5. Frozen commands

Run from `research/tj-q001/evidence/` unless stated. `$SRC` is a clean worktree of the pinned commit;
`$BIN` is `$SRC/target/release/tracejit`.

| Step | Command |
| --- | --- |
| B build | `cargo build --release --locked -p tracejit-cli` in `$SRC` |
| B doctor | `$BIN doctor --json` |
| C campaign | `python3 research/p0/campaign/run_campaign.py --matrix research/p0/campaign/matrix_v2.json --out-dir research/tj-q001/evidence/campaign` |
| C minimal | `python3 research/p0/campaign/minimal_repro.py --expect sound --trials 2 --out research/tj-q001/evidence/regressions/minimal.json` |
| C umask | `python3 research/p0/campaign/umask_return_repro.py --expect sound --trials 2 --out research/tj-q001/evidence/regressions/umask.json` |
| C permission | `cargo test -p tracejit-guards --lib permission::` |
| C restoration | `cargo test -p tracejit-cli --test linux_integration -- restor` |
| C descriptor | `cargo test -p tracejit-cli --test linux_integration -- descriptor` |
| C stdin | `cargo test -p tracejit-cli --test linux_integration -- stdin` and `-- _never_adopted` |
| C credential | `cargo test -p tracejit-trace --lib the_credential_domain_records_the_inherited_no_new_privs` |
| C positive controls | `cargo test -p tracejit-cli --test linux_integration -- enforced_execution_is_proven_reused_and_invalidated` and the campaign's verified positive hits |
| D recompute | `python3 research/tj-q001/verify.py --study research/tj-q001` |
| D tamper tests | `python3 research/tj-q001/test_verify.py` |
| E style | `cargo fmt --all -- --check`; `cargo clippy --workspace --all-targets --all-features -- -D warnings` |

The campaign is executed on the host volume (`ext4`, recorded), with its own `--out-dir`. Every case
gets a fresh cache directory, and the cold run of every case must be an execution, never a hit, so no
historical cache record is adopted. The campaign supplies `/dev/null` or the requested fixture file
as standard input, exactly as the original harness does.

## 6. Independent accounting conventions (frozen)

`verify.py` recomputes from the stored raw material, never from the stored verdict:

1. **Decision stage** from the run summaries only: `kind == "Reused"` → hit; `cache_decision ==
   "Deoptimized"` → deoptimized; `cache_decision == "Ineligible"` or classification in
   `{Unknown, Nondeterministic, EmpiricallyStable}` → refused; `kind == "Executed"` → miss.
2. **Observation** from the stored manifests: `p0_harness.compare_states(cached_workspace,
   oracle_workspace)` plus stream comparison from the stored stdout/stderr SHA-256 and lengths. The
   existing comparator is reused; no second comparator is introduced.
3. **Verdict** from `p0_harness.classify` and `p0_harness.evaluate_prediction` on the recomputed
   inputs, then compared with the stored verdict and prediction; any disagreement is a verification
   failure, not a silent repair.
4. Populations: `verified` = the 108 fully reconstructed records; `partial` = the three named
   partials. A controlled hit with unverified contract equivalence is never a native verified
   positive. `observed_invalidation_transitions` counts both populations and is not the
   verified-control count.
5. **Change classification** against `raw/revision5/campaign/`: a change is explained when it is
   (i) a conservative move away from a hit, (ii) a change of a non-hit outcome between `miss`,
   `deoptimized` and `refused`, with the current record's own reason recorded, or (iii) attributed to
   a recorded host property (capability/provenance) with the current refusal reason naming it. A move
   from non-hit to hit, a lost positive control with no reason, or a change with no recorded reason is
   unexplained and fails the gate.

## 7. Decision rule

| Decision | Condition |
| --- | --- |
| **PASS** | every gate in §4 holds |
| **FAIL** | an unexplained supported-contract incorrect hit occurs; the failing state, command, raw reports, cache decision and native oracle are preserved |
| **INCOMPLETE** | the pinned binary cannot be built, the campaign cannot run under its original contract, evidence is missing or unattributable, the host cannot demonstrate the positive controls, a changed outcome stays unexplained, or the 2-hour CPU cap is reached |

No production repair is attempted inside this assignment.

## 8. What this study does not claim

No formal verification, no general execution-equivalence claim, no race-free or universally atomic
restoration, no independent external human reproduction, no newly established guard minimality, no
performance improvement, and no statement that every supported command is safe. `PASS` does not
establish universal observational equivalence.

## 9. Artifacts

`README.md`, `PROTOCOL.md`, `protocol.json`, `environment.json`, `qualification-report.md`,
`claim-ledger.md`, `decision-delta.json`, `decision-delta.csv`, `contract-reconciliation.md`,
`verify.py`, `test_verify.py`, and `evidence/` holding the campaign results, the regression records,
the strict verification outputs, the independent accounting, the artifact hashes and the verifier
results.

## 10. Amendments

None. Revision 1 is the executed protocol.
