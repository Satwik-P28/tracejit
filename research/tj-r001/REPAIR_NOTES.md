# TJ-R001: review finding → change → evidence

Three reviews returned CHANGES REQUIRED on PR #80. Revision 2 answers the first eight findings
(B1–B8); revision 3 answers the six findings of the second review (R2-B1 to R2-B6), five of which were
blocking; revision 4 answers the three blocking findings of the third review (R3-B1 to R3-B3). Nothing
in PR #79, production code or the correctness guards was touched; no TraceJIT binary was built or run.

A fourth review accepted the science and refused the merge on two integrity defects (R4-B1
traceability, R4-B2 residual gate fields). That cleanup is recorded after the revision-4 table. It
re-ran no measurement and changed no reported value.

## Revision 4 (third review)

| # | Finding | Change | Evidence |
| --- | --- | --- | --- |
| R3-B1 | `unlink` checked parent write permission before it checked whether the destination exists, in the model and in the oracle, so an absent destination under parent `0555` was `EACCES` instead of the kernel's `ENOENT`. The identical rule in both implementations is why the oracle had zero disagreements, and the native list covered each condition but not their intersection | Both implementations check existence first. The missing case is native run 48, labeled `R3-B1: unlink absent dest, parent 0555: ENOENT` (absent destination, parent `0555`, `ENOENT`), it is in the syscall probe, and every dependent measurement was regenerated from the corrected matrix | `MODEL.md` §3; `evidence/semantics_probe.json` (four `unlink` rows); `evidence/native_sample.json` run 48, label `R3-B1: unlink absent dest, parent 0555: ENOENT`; `model_evidence.json → native_regressions`; compiler false refusals 8,974,800 → 9,081,072 while the partition, ablations, dimensions and facets are unchanged |
| R3-B2 | Three formal defects: Proposition 2's join was a common refinement (non-empty intersections), so it could not prove coarseness; Proposition 4 turned one safe pair into unconditional redundancy; the witness was described as showing that omitting inode binding is sound across the declared alphabet | Proposition 2 is proved with the equivalence closure of the union, with soundness and stability proved for the closure and uniqueness from coarseness. Proposition 4 is stated as conditional redundancy, with the `create(0666)` pair as the counterexample to the universal reading. The witness is scoped: bounded-equivalent, not compositionally equivalent, and the stable refinement splits it | `MODEL.md` §5 (propositions 2 and 4) and §7; `REPORT.md` §1, §8, §13; `model_evidence.json → stability_witness` (`same_bounded_class: true`, `same_stable_class: false`, classes `9` vs `12` and `9`, successors separated by `fchmod_fd600_1` and `write_fd1_fchmod600_stat1`) |
| R3-B3 | The gate trusted what it could recompute: compiler rows were summed but not derived, the oracle disagreement count was accepted as reported, control outcomes were trusted booleans, and the witness identity was a trusted summary | The gate rebuilds every per-sequence pair count, total, oracle disagreement count and control outcome from the states, the compiler's key rules and the oracle's observations, and it recomputes each descriptor's inode identity from the recorded device and inode numbers and the declared binding. Inconsistency is a hard failure. Both fabricated artifacts are now rejected | `evidence/gate_selftest.json`: 21 cases; bypass A (fabricated `C_dep` rows, 39 accepted pairs, no refusals) fails `per_sequence_recomputed`; bypass B (contradictory inode identity) fails `identity_recomputed`, and with a forged summary fails `witness_identity_recomputed` |

The confirmation experiment is the documented five-program run in `REPORT.md` §14: probe, native
sample, compiler, model and gate self-test, in that order, each exiting 0, with `ARTIFACTS.json`
refreshed afterwards. No measurement outside that run was taken for this round.

## Post-review-4 integrity cleanup (R4-B1, R4-B2)

The fourth review accepted the bounded result and refused the merge on two integrity defects. Both
are fixed here; no measurement was re-run and no reported value changed.

| # | Finding | Change | Evidence |
| --- | --- | --- | --- |
| R4-B1 | The `unlink` regression was cited as native run 26, but run 26 is `create_trunc666` with a `0755` parent, an existing `0664` destination and a success; the regression is run 48 | The report, the source commentary and the PR description identify run 48 and cite its unique run-list label, `R3-B1: unlink absent dest, parent 0555: ENOENT`, instead of an ordinal | `evidence/native_sample.json` run 48, label `R3-B1: unlink absent dest, parent 0555: ENOENT`; `model/perm_model.py` run list and `step()` commentary |
| R4-B2 | Three fields escaped the gate by static inspection: `key_facts_mean` was recomputed but not compared, the separately published `obs_totals` block was never validated, and the duplicated witness inode numbers were not compared with the run records | `key_facts_mean` is in the compared row fields; `obs_totals` is compared field by field with the gate's own totals; the four numeric witness inode fields and the witness run numbers are compared with the records; three self-test cases show each mutation rejected by name | `evidence/gate_selftest.json`: 24 cases, with `per_sequence_recomputed`, `obs_totals_recomputed` and `witness_inode_numbers_recomputed` failing for the three mutations |

## Revision 3 (second review)

| # | Finding | Change | Evidence |
| --- | --- | --- | --- |
| R2-B1 | The native harness did not execute the declared creation literal; it hardcoded `0666` and a `create600` row silently created with `0666` | Every creating operation executes `op[1]` (`create`, `create_trunc`, `create_excl`, `rename_over`, `child_create`), and all three literals are exercised on an absent destination under all three umasks | `model/native_probe.py`; the nine `absent dest, literal ..., umask ...` rows of `evidence/native_sample.json` |
| R2-B2 | Descriptor *numbers* were conflated with open file descriptions: one abstract descriptor with `refs` could not express `close(fd1); write(fd1)` = `EBADF` while `write(fd2)` succeeds, and the harness switched to `first_fd()` | Descriptor state is two slots plus one shared open file description. Operations name a fixed slot (fd1 = descriptor 3, fd2 = descriptor 4). Closing a slot never changes another slot's validity, so no reference count is needed. `PCX1` is a control that must **not** be merged | `MODEL.md` §2.2; `evidence/model_evidence.json → counterexample_controls` (`PCX1` refused); the slot rows of `native_sample.json`, including `close_fd1_write_fd1` (`EBADF`) and `close_fd1_write_fd2` (ok) |
| R2-B3 | The harness asserted that only bound descriptors were reachable, so initially orphaned descriptors were excluded, and the stability witness was asserted rather than run | Orphaned descriptions are instantiated (open, unlink, re-create the path). Descriptor and destination identity is checked with `fstat` and `stat`. Both sides of the witness run natively, and the program exits non-zero unless the separation appears | `evidence/native_sample.json → witness_check`: different inodes `531347`/`531346` for the orphan, one inode `531346` for the bound side, final modes `0o644`/`0o600`, `separated: true` (inode numbers are per run) |
| R2-B4 | The gate accepted incomplete or stale evidence: it only read declared counters, never recomputed them, and did not bind artifacts to the model | Both artifacts record the model version, the model source SHA-256 and an analysis digest over states, sequences, probes and primitives. The gate enforces the run count and run identities, recomputes every prediction and every aggregate, requires complete coverage, all positive controls and the counterexample control, and rejects anything stale | `evidence/gate_selftest.json`: currently 24 cases, the 2 committed artifacts accepted, 22 mutated copies rejected with named failed checks; the case count only grows; `evidence/model_evidence.json → gates` |
| R2-B5 | The propositions were overstated: soundness compared states only on jointly applicable sequences, so compatibility need not be transitive, and Proposition 3 ignored the stable closure | Applicability is an explicit observation (`INAPPLICABLE`) and soundness is equality of the extended observation on every declared sequence; the join proof now works. Proposition 3 is stated on the stable closure, and the report names the `646 → 850` refinement as the counterexample to the stronger claim | `MODEL.md` §4, §5; `evidence/model_evidence.json → contracts` (the applicability-only count is reported separately) |
| R2-B6 | The report described 9,417,303 merged pairs as all sound when 9,391,842 were oracle-confirmed, and called 1,447,902 false refusals "about 15 %" | Merged, accepted and `merged_minus_accepted` are separate fields in the artifact and separate columns in the report; the gate recomputes them from the records and requires zero false acceptances. The revision-2 difference (25,461 pairs) and the corrected proportion (13.36 %) are stated in `REPORT.md` §9 | `evidence/compiler_evidence.json → totals`, `coverage`, `claims.merged_is_not_accepted`; `REPORT.md` §9 |

## Revision 2 (first review)

| # | Finding | Change | Evidence |
| --- | --- | --- | --- |
| B1 | Existing destinations were opened on parent-directory permission; `O_EXCL` mishandled; child creation had the same defect | `step()` checks the *file's* write permission for an existing entry and the directory only when a new entry is created; `create_excl` reports `EEXIST` first; `child_create` uses the same split | `model/semantics_probe.py` `open` rows; native rows labelled `existing dest, parent 0555`, `absent dest, parent 0555`, `read-only dest`; `MODEL.md` §3 |
| B2 | State space not closed under its own transitions | Destination-mode domain is the transition closure (`0666` added, `0444` kept); closure is verified for every state × primitive and an out-of-domain successor is a hard failure | `evidence/model_evidence.json → closure` (`closed: true`, `out_of_domain_successors: 0`) |
| B3 | Descriptor model: `close_fd` succeeded on invalid descriptors; no inode binding | Invalid slots are `EBADF`; `write_fd` needs `rw`; `fchmod` through an orphaned description leaves the path unchanged; `PC4` corrected | `evidence/semantics_probe.json`; `fd_facets`; `positive_controls` (`PC4` fail kept) |
| B4 | The conditional contract read the observation matrix, and controls did not check key equality | `model/contract_compiler.py` keys come from recorded operations plus permitted pre-state observations, evaluated against `model/oracle_model.py` | `evidence/compiler_evidence.json`: 0 oracle disagreements, controls admitted |
| B5 | The pass-through proposition was false (`stat` then `chmod`) | Replaced by the dependency-and-observability rule; intermediate `stat` modelled; counterexample recorded | `evidence/model_evidence.json → intermediate_observation_summary` |
| B6 | Session validation applied the wrong transitions | Observation, then transition, then successor class; seven trajectories | `evidence/model_evidence.json → sessions` |
| B7 | Gates not enforced | `native_probe.py` refuses euid 0, compares every run, reports the real child errno, exits non-zero on mismatch; `perm_model.py` computes the decision from the artifacts | `gates`, `decision`; both programs exit 0 |
| B8 | Documents contradicted the executable model | `MODEL.md`, `PROTOCOL.md`, `REPORT.md`, `PRIOR_ART.md` are generated against the artifacts; `PROTOCOL.md` §0 and §0.1 record the amendments and the superseded values | this file, `REPORT.md` §13 |

## Kept, not removed

- The revision-1 native sample (40 runs) is `evidence/native_sample_v1_original_40.json`. It was taken
  against rules the first review showed to be wrong, so it is evidence about revision 1 only.
- The revision-2 artifacts are `evidence/superseded/{model_evidence,compiler_evidence,native_sample,witnesses}_v2.json`,
  extracted unchanged from the revision-2 commit. They are not regenerated, and no later number is
  taken from them. `REPORT.md` §9 uses them only to state what they misdescribed.
- The revision-3 artifacts are `evidence/superseded/{model_evidence,compiler_evidence,native_sample,witnesses,gate_selftest,semantics_probe}_v3.json`,
  moved unchanged at the start of this round. They contain the wrong `unlink` rule and are evidence
  about revision 3 only. No revision-4 number is taken from them.
- The revision-1 positive control `PC4` fails under the corrected semantics. It stays in
  `evidence/model_evidence.json → positive_controls` with `status: "fail"`, is listed in
  `evidence/witnesses.json → positive_control_failures`, and is excluded from the decision gate.
- No failed measurement is deleted, and no earlier number is presented as a revision-4 result.

## What is still not claimed

Production correctness for PR #79; implementation-level minimality; a key-size reduction; superiority
over Riker; real-world cache improvement. The corrected binary remains blocked by instruction until
PR #79 is independently approved. PR #80 cannot establish PR #79's production correctness, and PR #79
cannot establish PR #80's minimality; the #79 permission-state guards stand as corrections of the
reproduced production defects under their stated operating assumptions.
