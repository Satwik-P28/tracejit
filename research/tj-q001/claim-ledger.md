# TJ-Q001: claim ledger

Each row binds one statement in the permitted PASS wording to the evidence that supports it. A claim
without an evidence pointer is not made.

| # | Claim | Evidence | Status |
| --- | --- | --- | --- |
| 1 | The measured implementation is commit `3fe2d399`, tree `29b426e9` | `environment.json` `source`; clean detached worktree, 0 modified and 0 untracked entries; campaign `environment.json` `repo_head`; `verify.py` gate `environment_source_is_the_pinned_commit` | supported |
| 2 | The measured binary has SHA-256 `9d5282e0…` | `environment.json` `binary_sha256`; `evidence/environment/binary.sha256`; campaign and both regression files record the same digest; `verify.py` gates `campaign_ran_on_the_qualified_binary`, `*_trials_ran_on_the_qualified_binary` | supported |
| 3 | The original 111-record campaign ran unchanged | `inputs_sha256` for `matrix_v2.json`, `run_campaign.py`, `p0_harness.py`, `p0_driver.c`; `verify.py` gate `frozen_inputs_unchanged`; 111 records, 3 named partials | supported |
| 4 | Zero supported-contract incorrect hits in the verified population | independent recomputation: `supported_contract_incorrect_hits = 0` over 108 verified records; four diverged hits are the planted controls; `verify.py` gates `zero_supported_contract_incorrect_hits`, `stored_verdicts_are_reproducible_from_raw_records` | supported |
| 5 | All four planted boundary mismatches detected | `HIDDEN-01…04`, each `control_status = planted_detected`, outcome `false_hit_boundary`; `verify.py` gate `all_four_planted_mismatches_detected` | supported |
| 6 | All fourteen mandatory minimal trials are sound | `evidence/regressions/minimal.json` (14 results, 0 failures, all `sound`); `verify.py` gate `minimal_permission_trials_14_sound` | supported |
| 7 | All six umask trials are sound | `evidence/regressions/umask.json` (6 results, 0 failures, all `sound`); `verify.py` gate `umask_trials_6_sound` | supported |
| 8 | The focused permission, restoration, descriptor, stdin and credential regressions pass | 39 tests in 7 groups, all exit 0, 0 failed, 0 ignored, 0 SKIP markers: `evidence/regressions/focused/`; `verify.py` gates `mandatory_focused_regressions_present`, `mandatory_focused_regressions_sound` | supported |
| 9 | Genuine positive reuse controls exist on this host | 26 verified positive hits (read-only, e.g. `ALIAS-06`, `ORDER-04`); one output-restoring verified positive (`RESTORE-10`, 12 documented output-timestamp boundaries); `enforced_execution_is_proven_reused_and_invalidated` passes with `doctor` reporting `proven: true` | supported |
| 10 | Every observed change from the historical campaign is explained | `decision-delta.json`: 5 changed records, all non-hit to non-hit, all `non_hit_reclassified` with the current record's own refusal reason (a failed syscall effect is now not guardable); 0 unexplained; `verify.py` gates `every_historical_change_explained`, `no_eligibility_recovered_from_earlier_sacrifices` | supported |
| 11 | The evidence verifier rejects each named integrity defect | `evidence/verifier-tamper-tests.json`: unmodified evidence accepted; 5 tampered copies rejected with the expected gate named | supported |
| 12 | Public correctness documentation agrees with the implementation | `contract-reconciliation.md`: every checked statement agrees after three corrections; `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md` status and matrix preamble corrected | supported |
| 13 | Formatting and strict Clippy pass on the pinned tree | `evidence/gates/fmt.log` exit 0; `clippy.log` exit 0; `clippy-1.89.log` exit 0 | supported |
| 14 | No production Rust source or admission rule changed by this study | `git diff --stat 3fe2d399..HEAD` limited to `research/tj-q001/` and the documentation corrections listed in the report; no `crates/**` change | supported |

## Claims explicitly not made

| Claim | Why not |
| --- | --- |
| Formally verified production correctness | the campaign is empirical and bounded; no proof is attempted |
| General execution equivalence | the contract is a bounded output-permission contract, not a semantics equivalence |
| Race-free or universally atomic restoration | the validate-to-restore TOCTOU and multi-output non-atomicity remain documented limitations |
| Independent external human reproduction | this run is the author's execution; no second operator reproduced it |
| Newly established guard minimality | TJ-R001 bounded-model minimality is not re-tested, and this study adds no minimality result |
| Performance improvement | no timing is measured or claimed; a change from deoptimised to refused execution is not faster |
| Every supported command is safe | the supported contract is a set of admitted states; absence from this population is not universal safety |
| The 111-record campaign is exhaustive | 109 distinct specifications in 11 families; it is the original acceptance population, not a sample of all programs |
