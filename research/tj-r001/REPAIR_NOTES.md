# TJ-R001: review finding → change → evidence

Two reviews returned CHANGES REQUIRED on PR #80. Revision 2 answers the first eight findings (B1–B8);
revision 3 answers the six findings of the second review (R2-B1 to R2-B6), five of which were blocking.
Nothing in PR #79, production code or the correctness guards was touched; no TraceJIT binary was built
or run.

## Revision 3 (second review)

| # | Finding | Change | Evidence |
| --- | --- | --- | --- |
| R2-B1 | The native harness did not execute the declared creation literal; it hardcoded `0666` and a `create600` row silently created with `0666` | Every creating operation executes `op[1]` (`create`, `create_trunc`, `create_excl`, `rename_over`, `child_create`), and all three literals are exercised on an absent destination under all three umasks | `model/native_probe.py`; the nine `absent dest, literal ..., umask ...` rows of `evidence/native_sample.json` |
| R2-B2 | Descriptor *numbers* were conflated with open file descriptions: one abstract descriptor with `refs` could not express `close(fd1); write(fd1)` = `EBADF` while `write(fd2)` succeeds, and the harness switched to `first_fd()` | Descriptor state is two slots plus one shared open file description. Operations name a fixed slot (fd1 = descriptor 3, fd2 = descriptor 4). Closing a slot never changes another slot's validity, so no reference count is needed. `PCX1` is a control that must **not** be merged | `MODEL.md` §2.2; `evidence/model_evidence.json → counterexample_controls` (`PCX1` refused); the slot rows of `native_sample.json`, including `close_fd1_write_fd1` (`EBADF`) and `close_fd1_write_fd2` (ok) |
| R2-B3 | The harness asserted that only bound descriptors were reachable, so initially orphaned descriptors were excluded, and the stability witness was asserted rather than run | Orphaned descriptions are instantiated (open, unlink, re-create the path). Descriptor and destination identity is checked with `fstat` and `stat`. Both sides of the witness run natively, and the program exits non-zero unless the separation appears | `evidence/native_sample.json → witness_check`: different inodes `531328`/`531329` for the orphan, one inode `531328` for the bound side, final modes `0o644`/`0o600`, `separated: true` |
| R2-B4 | The gate accepted incomplete or stale evidence: it only read declared counters, never recomputed them, and did not bind artifacts to the model | Both artifacts record the model version, the model source SHA-256 and an analysis digest over states, sequences, probes and primitives. The gate enforces the run count and run identities, recomputes every prediction and every aggregate, requires complete coverage, all positive controls and the counterexample control, and rejects anything stale | `evidence/gate_selftest.json`: 18 cases, the 2 committed artifacts accepted, 16 mutated copies rejected with named failed checks; `evidence/model_evidence.json → gates` |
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
  extracted unchanged from the revision-2 commit. They are not regenerated, and no revision-3 number
  is taken from them. `REPORT.md` §9 uses them only to state what they misdescribed.
- The revision-1 positive control `PC4` fails under the corrected semantics. It stays in
  `evidence/model_evidence.json → positive_controls` with `status: "fail"`, is listed in
  `evidence/witnesses.json → positive_control_failures`, and is excluded from the decision gate.
- No failed measurement is deleted, and no revision-2 number is presented as a revision-3 result.

## What is still not claimed

Production correctness for PR #79; implementation-level minimality; a key-size reduction; superiority
over Riker; real-world cache improvement. The corrected binary remains blocked by instruction until
PR #79 is independently approved. PR #80 cannot establish PR #79's production correctness, and PR #79
cannot establish PR #80's minimality; the #79 permission-state guards stand as corrections of the
reproduced production defects under their stated operating assumptions.
