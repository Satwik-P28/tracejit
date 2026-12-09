# TJ-Q001: claim ledger

Each row binds one statement in the permitted PASS wording to the evidence that supports it. A claim
without an evidence pointer is not made.

| # | Claim | Evidence | Status |
| --- | --- | --- | --- |
| 1 | The measured implementation is commit `3fe2d399`, tree `29b426e9` | `environment.json` `source`; clean detached worktree, 0 modified and 0 untracked entries; campaign and all four differential corpora record the same commit; `verify.py` gates `environment_source_is_the_pinned_commit`, `differential_ran_on_the_qualified_binary` | supported |
| 2 | The measured binary has SHA-256 `9d5282e0…` | `environment.json` `binary_sha256`; `evidence/environment/binary.sha256`; campaign, trial suites, differential corpora and `evidence/regressions/focused/provenance.json` record the same digest; `verify.py` gates `binary_sha256_declared`, `campaign_ran_on_the_qualified_binary`, `*_trials_ran_on_the_qualified_binary`, `local_binary_matches_recorded_sha256` (local run) | supported |
| 3 | The original 111-record campaign ran unchanged | `inputs_sha256` for `matrix_v2.json`, `run_campaign.py`, `p0_harness.py`, `p0_driver.c`; `verify.py` gate `frozen_inputs_unchanged`; 111 records, 3 named partials | supported |
| 4 | Zero supported-contract incorrect hits in the verified population | independent recomputation: `supported_contract_incorrect_hits = 0` over 108 verified records; the four diverged hits are the planted controls; gates `zero_supported_contract_incorrect_hits`, `stored_verdicts_are_reproducible_from_raw_records` | supported |
| 5 | All four planted boundary mismatches detected | `HIDDEN-01…04`, each `control_status = planted_detected`; gate `all_four_planted_mismatches_detected` | supported |
| 6 | All fourteen minimal and six umask trials are sound, and the count cannot be satisfied by duplicates | exact case-and-trial inventories (`mandatory_minimal_inventory_exact`, `mandatory_umask_inventory_exact`); soundness recomputed from the stored observations with the original predicates and required to agree with the stored label (`minimal_permission_trials_14_sound`, `umask_trials_6_sound`) | supported |
| 7 | The four original differential corpora are sound on the qualified binary | `evidence/differential/revision{2,3,4,5}.json`: 30 trials, 28 sound, 2 capability skips (`R2-B1-OWNER`, `CAP_CHOWN`), 0 failures; exact inventories; gates `differential_evidence_present`, `differential_inventories_exact`, `differential_trials_sound`, `differential_ran_on_the_qualified_binary` | supported |
| 8 | Every named production test for the four required areas passes by original identity | 15 identities, each 1 passed and exit 0, in `evidence/regressions/focused/`; gates `mandatory_focused_inventory_present`, `focused_exit_codes_recorded`, `focused_logs_nonempty_and_parse`, `focused_tests_executed`, `focused_identities_recorded`, `mandatory_focused_regressions_sound` | supported |
| 9 | The earlier focused permission, restoration, descriptor, stdin and credential groups pass | 39 tests in 7 groups, all exit 0, 0 failed, 0 ignored, 0 `SKIP`: `evidence/regressions/focused-groups/`; supplementary, not used as coverage for the four required areas | supported |
| 10 | Genuine positive reuse controls exist on this host | 26 verified positives, 15 with no output written on either side; `RESTORE-10` is the output-producing positive whose cached restore writes `scratch.txt`; gates `read_only_positive_control`, `output_producing_positive_control`, `genuine_positive_controls_demonstrated` | supported |
| 11 | Every observed change from the historical campaign is reconciled to a named mechanism | `decision-delta.json`: 5 changed records, all non-hit to non-hit, all `ineligibility_reporting`, with historical and current eligibility, warm status, decision, reason, environment comparability and the source location; `RENAME-04` resolved; 0 unexplained; gates `every_historical_change_explained`, `no_eligibility_recovered_from_earlier_sacrifices`, `historical_reconciliation_complete`, `historical_environments_comparable` | supported |
| 12 | The evidence verifier rejects each named bypass | 54 gates pass; `evidence/verifier-tamper-tests.json`: 12 scratch copies, unmodified evidence accepted and 11 tampered copies rejected, each with the expected gate named | supported |
| 13 | Public correctness documentation agrees with the implementation | `contract-reconciliation.md`: 15 corrected statements in `README.md`, `docs/FINAL_CORRECTNESS_CONTRACT.md`, `docs/REPRODUCTION_PACKAGE.md`, `docs/INSTALL.md`, `SAFETY.md`, `SPEC.md` and `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`, each mapped to code; `PROJECT_STATE.md` and `docs/PAPER_CLAIMS_LEDGER.md` checked and unchanged | supported |
| 14 | Formatting and strict Clippy pass on the pinned tree | `evidence/gates/fmt.log` exit 0; `clippy.log` exit 0; `clippy-1.89.log` exit 0 | supported |
| 15 | No production Rust source or admission rule changed by this study | `git diff --stat 3fe2d399..HEAD` limited to `research/tj-q001/` and the documentation corrections; no `crates/**` change | supported |
| 16 | The committed binary hash is authenticated only when the bytes are present | `verify.py --binary` records `local_binary_matches_recorded_sha256`; portable mode records `performed: false` and never claims authentication | supported |

## Claims explicitly not made

| Claim | Why not |
| --- | --- |
| Formally verified production correctness | the campaign is empirical and bounded; no proof is attempted |
| General execution equivalence | the contract is a bounded output-permission contract, not a semantics equivalence |
| Race-free or universally atomic restoration | the validate-to-restore TOCTOU and multi-output non-atomicity remain documented limitations; the publication checks cover only the published output |
| Independent external human reproduction | this run is the author's execution; no second operator reproduced it |
| Newly established guard minimality | TJ-R001 bounded-model minimality is not re-tested |
| Performance improvement | no timing is measured or claimed; a change from deoptimised to refused execution is not faster |
| Every supported command is safe | absence from this population is not universal safety |
| The 111-record campaign is exhaustive | 109 distinct specifications in 11 families; it is the original acceptance population |
| The committed hash authenticates an absent executable | a hash in a file is a declaration, not an authentication of bytes nobody has |
