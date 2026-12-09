# TJ-Q002 claim ledger

Every claim the study makes, with its status and where it is supported. A claim is "established"
only within the prespecified 48-pair subset and the recorded host; nothing here is a general
statement about Linux or about the whole model.

| # | Claim | Status | Evidence |
| --- | --- | --- | --- |
| C1 | The 39 modeled sequences are all classified for representability, with the questions the assignment asks answered per sequence. | established | `representability.json`, `representability.md`, verifier gate `representability_complete` |
| C2 | The original 77-case native sample is reproduced unchanged, and every case agrees with the model. | established | `evidence/native/native_sample.json`, `evidence/native/reconciliation.json` (77/77, 0 disagreements, 0 skips) |
| C3 | All 48 frozen pairs are accounted for, each with exactly one record. | established | `pair-manifest.json`, `evidence/production/pairs.json`, verifier gate `pairs_accounted` |
| C4 | On every one of the 48 pairs the fresh native oracle agrees with the applicable TJ-R001 prediction. | established | `pairs.json` (`model_agreement: agrees` 48/48), recomputed by `verify.py` |
| C5 | The production binary made 14 reuses, and every delivered observation equals the fresh native execution from the independently rebuilt target pre-state on the full observation: stdout digest, stderr, exit status, destination presence, mode and content, workspace entries and parent mode, with the delivered observation bound to the cached report. | established | `pairs.json`, recomputed by `verify.py` (`observation_scope`: 14/14 full matches, 0 unverified) |
| C6 | No supported-contract incorrect hit was observed in the subset. | established | 0 `supported_contract_incorrect_hit`; gate `no_incorrect_hit` |
| C7 | Every model-distinguishable pair was refused or executed afresh. | established | 15/15 `correct_non_reuse` (P29-P42, P44) |
| C8 | At least one genuine read-only and one genuine output-producing reuse control exist. | established | 5 read-only (P03, P04, P11, P15, P17) and 9 output-producing verified reuses |
| C9 | At least 8 genuine cross-state verified reuses exist. | **NOT established: 6** (P10, P11, P13, P14, P15, P17) | the sole failed acceptance gate |
| C9a | Of the 6 model-label cross-state reuses, 5 are latent-tree cases where the command does not fork (P10, P11, P13, P14, P15) and 1 is a physically instantiated parent-mode difference (P17). | established | `verify.py` summary (`cross_state_latent_tree`, `cross_state_physically_instantiated`, `cross_state_dimensions`); §5.1 of the report |
| C9b | The final result is an amended-protocol measurement, not an untouched preregistered experiment. | established | A-1 and A-2 above; superseded executions kept at `evidence/production/superseded-*`; §6.1 of the report |
| C9c | The superseded v1 execution recorded one model disagreement (P44), caused by the A-1 harness defect; the final population recorded zero. | established | `evidence/production/superseded-v1-harness-defect/pairs.json` (47 agrees, 1 disagree); final `pairs.json` (48 agrees) |
| C10 | At least 8 modeled-distinguishable mutation controls across 3 families show sound non-reuse. | established | 14 controls across 9 families |
| C11 | Every refusal is classified without claiming that any guard is unnecessary. | established, with the caveat that pre-state guard mismatches carry only the generic reason "cached execution deoptimized" | `conformance-report.md` §5.3, `pairs.json` `decision_run.*` |
| C12 | Descriptor-slot states need inherited descriptors 3/4, and the production contract refuses to reuse them. | established | P43, P44; reason "inherited descriptor 3 beyond stdin is not modelled; reuse refused"; `crates/tracejit-core/src/lib.rs:396-406` |
| C13 | The evidence verifier recomputes the categories and rejects tampered evidence, including tampering with the delivered stdout digest, stderr, exit status, destination mode, destination content, the binding of the delivered observation to the cached report, a missing workspace record, and every missing required observation field. | established | `evidence/verification/verification.json`; 26/26 tamper cases rejected, unmodified control accepted |
| C13a | A reuse whose full observation cannot be recomputed from the committed evidence is classified `unverified_observation`, never a match. | established | `observation_class` in `verify.py`; `observation_scope_complete` gate |
| C14 | Formatting and strict workspace Clippy pass on the tested tree. | established | `evidence/verification/fmt.log`, `evidence/verification/clippy.log` (both exit 0) |
| C15 | No production, admission or guard code was changed. | established | `git diff 1fb2545 -- crates/` empty; the study touches only `research/tj-q002/` |
| C16 | The model was not modified to agree with production. | established | eight frozen artifact hashes re-checked by `verify.py`; working tree has no changes under `research/tj-r001/` |
| C17 | All model-equivalent states are reusable. | **not claimed and not established**; 19 model-equivalent pairs were conservatively refused | §5.3 |
| C18 | Production guard minimality. | **not claimed and not established** | no guard removal or reordering was attempted |
| C19 | Refinement of complete Linux permission semantics. | **not claimed and not established** | bounded model only |
| C20 | Improved performance. | **not measured** | no timing comparison was made |
| C21 | Independent external human reproduction. | **not performed** | single-machine study |

## Permitted wording

**INCOMPLETE.** "The model-to-production conformance investigation remains incomplete because only 6
cross-state verified reuses were measured against the frozen threshold of 8. Completed observations
are retained without promoting them to a full conformance result."

The study does **not** use the PASS wording, does not claim an incorrect hit, and does not claim a
model disagreement.
