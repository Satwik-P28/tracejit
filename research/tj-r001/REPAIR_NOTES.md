# TJ-R001 revision 2: review finding → change → evidence

The PR #80 review returned CHANGES REQUIRED with eight blocking findings. Each is listed here with
the change that answers it and the artifact that shows the result. Nothing in PR #79, production
code or the correctness guards was touched; no TraceJIT binary was built or run.

| # | Finding | Change | Evidence |
| --- | --- | --- | --- |
| B1 | Existing destinations were opened on parent-directory permission; `O_EXCL` mishandled; child creation had the same defect | `step()` checks the *file's* write permission for an existing entry and the directory only when a new entry is created; `create_excl` reports `EEXIST` first; `child_create` uses the same split | `model/semantics_probe.py` `open` rows (direct kernel); `evidence/native_sample.json` rows labelled `existing dest, parent 0555`, `absent dest, parent 0555` and `read-only dest`; `MODEL.md` §3 |
| B2 | State space not closed under its own transitions; unenumerated successors were `None` | Destination-mode domain is the transition closure (`0666` added, `0444` kept as an initial value); closure is verified for all 28,512 state × primitive transitions, and an out-of-domain successor is a hard failure, not `None` | `evidence/model_evidence.json → closure` (`closed: true`, `out_of_domain_successors: 0`); `MODEL.md` §2.1 |
| B3 | Descriptor model: `close_fd` succeeded on invalid descriptors; no inode binding | Descriptor = `absent`, `closed`, `open(access, binding, refs)`; `close_fd` on invalid is `EBADF`; `write_fd` needs `rw`; `fchmod_fd` through an orphaned descriptor leaves the path unchanged; PC4 corrected | `evidence/semantics_probe.json` (close invalid → `EBADF`, fchmod via `O_RDONLY` → ok, fchmod via orphaned fd → path unchanged, duplicate survives one close); `model_evidence.json → fd_facets`, `positive_controls` (`PC4` fail kept, `PC4b`/`PC4c` pass); the descriptor rows of `evidence/native_sample.json` |
| B4 | The conditional contract read the observation matrix (oracle production would not have); controls did not check key equality | New `model/contract_compiler.py`: keys from recorded operations plus permitted pre-state observations only, evaluated against `model/oracle_model.py`, a second independent implementation. Reports accepted pairs, false acceptances, false refusals, and control admission. The revision-1 `Kcond` is removed and the removal is stated | `evidence/compiler_evidence.json`: 49,896 oracle evaluations, 0 disagreements; `C_dep` 0 false acceptances of 9,391,842 accepted pairs, 1,447,902 false refusals; 6/6 gate controls admitted |
| B5 | The pass-through proposition was false: `stat` then `chmod` observes the pre-state mode while the final modes agree | Proposition replaced by the dependency-and-observability rule; intermediate `stat` modelled; the counterexample is recorded and is a decision gate input in `MODEL.md` §6 | `evidence/model_evidence.json → intermediate_observation_summary` (`final_modes ["0o600"]`, `stat_saw ["0o644","0o664","0o666"]`); `REPORT.md` §6 |
| B6 | Session validation applied the wrong transitions | Observation, then transition, then successor-class check; six trajectories, three with mutating second and third invocations | `evidence/model_evidence.json → sessions`: `Kstar_stable` sound on 6/6 with 2,669 pairs per trajectory; `K3` fails `close_then_write_then_close` (7 pairs) |
| B7 | Gates not enforced: H8 asserted, native exit 0 on mismatch, child errors mapped to `EACCES`, hardcoded out-of-domain predictions, no unprivileged precondition | `native_probe.py` refuses euid 0, compares every run, reports the child's real errno through a pipe, has no out-of-domain rows and exits non-zero on mismatch. `perm_model.py` computes the decision from the model, native and compiler artifacts and exits non-zero unless every condition holds | `evidence/native_sample.json` (`unprivileged: true`, `runs: 58`, `comparisons: 58`, `mismatches: []`); `model_evidence.json → gates`, `decision`; both programs exit 0 |
| B8 | Documents contradicted the executable model (351 vs 540 states, 26 vs 18 sequences, and more) | `MODEL.md`, `PROTOCOL.md`, `REPORT.md` and `PRIOR_ART.md` are rewritten against the generated evidence: 1,782 states, 28 sequences, 7 path values, 10 descriptor values, 49,896 evaluations, 450/590 classes. `PROTOCOL.md` §0 records the amendment and the superseded values | this file, `REPORT.md` §12, `PROTOCOL.md` §0 and §3 |

## Kept, not removed

- The revision-1 native sample (40 runs) is `evidence/native_sample_v1_original_40.json`. It was
  taken against rules that the review showed to be wrong, so it is evidence about revision 1, not
  validation of revision 2.
- The revision-1 positive control `PC4` fails under the corrected semantics. It stays in
  `evidence/model_evidence.json → positive_controls` with `status: "fail"`, is listed in
  `evidence/witnesses.json → positive_control_failures`, and is excluded from the decision gate.
- No revision-1 measurement is reused or presented as a revision-2 result.

## What is still not claimed

Production correctness, implementation-level minimality, a key-size reduction, superiority over
Riker, and real-world cache improvement. The corrected binary remains blocked by instruction until
PR #79 is independently approved.
