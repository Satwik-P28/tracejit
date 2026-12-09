# TJ-R001: minimal sufficient permission-state observation contract

Report of the bounded study defined by `PROTOCOL.md`, modelled in `MODEL.md`, and executed by
`model/perm_model.py`, `model/oracle_model.py`, `model/contract_compiler.py`,
`model/semantics_probe.py` and `model/native_probe.py`.

This is **revision 2**, written after the PR #80 review returned CHANGES REQUIRED with eight blocking
findings. It repairs the model and reports what the repaired artefact supports. It does not defend
the revision-1 numbers: those measurements were taken on an unsound model and are superseded.
`REPAIR_NOTES.md` maps every finding to its change and its evidence.

| | |
| --- | --- |
| Branch | `research/tj-r001-permission-contract` |
| PR | #80 (this branch). PR #79 untouched: not built, not modified, not merged |
| Model | revision `2.0.0-post-review` |
| States × sequences | **1,782 × 28 = 49,896** evaluations (cap 60,000, amendment A-1) |
| CPU | **under 10 s** of the 2-hour cap (9.4 s recorded) |
| Transition closure | **28,512** transitions checked, **0** out-of-domain successors |
| Partition | `Kstar_bounded` **450** classes, `Kstar_stable` **590** classes of 1,782 |
| Stability | 2 refinements; congruence **verified** on the final partition (0 violations) |
| Soundness | `Kstar_stable`: 2,669 merges, **0 unsound** |
| Reference compiler | 0 oracle disagreements, **0 false acceptances**, 1,447,902 false refusals |
| Native sample | **58** fixed runs, **58/58** match, kernel `7.0.0-38-generic`, `ext4`, unprivileged |
| Revision-1 sample | kept as `evidence/native_sample_v1_original_40.json` (40 runs) |
| Corrected-binary testing | **blocked; not attempted** |

## 1. Answer to the question

For the bounded model, the answer has three parts, and the parts must not be conflated.

**(a) The coarsest stable sound equivalence.** `Kstar_stable` separates 1,782 states into **590**
classes and merges **2,669** state pairs with **0 unsound pairs** over all 49,896 evaluations. It is
a congruence: for every state, every primitive operation maps a class into a class (verified
directly, 0 violations). `Kstar_bounded`, the coarsest equivalence for a single invocation, has
**450** classes and is **not** stable; 2 refinement rounds split it to 590.

**(b) What can be computed from recorded pre-state evidence.** A compiler that accepts only the
recorded operation list and the permitted pre-state observations (`stat` of parent and destination,
umask, process tree, inherited descriptor validity/access/binding/reference count) produces keys
with **0 false acceptances** against an independently generated oracle. Its coarsest form that needs
no dependency reasoning (`C_obs`, the exact recorded pre-state) merges 36,652 pairs, all sound, and
refuses 10,803,395 sound merges. The dependency-and-observability rule (`C_dep`) merges 9,417,303
pairs, all sound, and refuses 1,447,902 sound merges.

**(c) What is still not established.** That either key is minimal. `C_dep` is conservative: about
15 % of the pairs the partition proves safe are still refused. No claim is made that PR #79's
architecture is validated, that production correctness follows, or that any key is cheap.

The structural finding survives revision 1 but its statement changes. Necessity is
**state-dependent**: no dimension except destination presence and destination mode is necessary for
every sequence, and even those two are state-dependent on other sequences. A per-command static
field list is therefore either unsound or over-refusing, and an obligation must be attached to an
occurrence. Revision 1 stated this; revision 2 states it on a model that agrees with the kernel.

## 2. Model repair

| Finding | Repair |
| --- | --- |
| B1 existing destinations | An existing entry is opened on the *file's* write permission; the parent directory is consulted only when a new entry is created. Exclusive create reports `EEXIST` before the directory check. Applied to `child_create` too. Verified by `semantics_probe.py` (11 open cases) and 5 native rows. |
| B2 closure | Destination-mode domain is the transition closure (`0666` added, `0444` kept as an initial value); closure is verified for all 1,782 × 16 primitive transitions, and a successor outside the domain is a hard failure. |
| B3 descriptors | Descriptor = `open(access, binding, refs)`, `closed`, or `absent`. `close_fd` on an invalid descriptor is `EBADF`; `fchmod_fd` through an orphaned descriptor does not touch the path; `write_fd` requires `rw`. Facet necessity is measured separately (§5). |
| B5 pass-through | Replaced by the dependency-and-observability rule; the intermediate-`stat` counterexample to the old rule is recorded (§6). |
| B6 sessions | Observations are compared first, then the transition is applied, then successor classes are compared. Six trajectories, three of them with mutating second and third invocations. |
| B7 gates | The decision is computed from the model artifact, the native artifact and the compiler artifact. `native_probe.py` exits non-zero on any mismatch and refuses to run as root; the child reports its real errno through a pipe; the two hardcoded out-of-domain predictions are gone. |

## 3. Contract measurements

`merged` = unordered state pairs the contract treats as interchangeable. `unsound` = comparable
merged pairs with different observations on at least one shared sequence. Pairs that differ only
where a sequence is inapplicable are counted separately (`not_comparable`).

| Contract | Classes / 1,782 | Merged | Safe | Unsound |
| --- | --- | --- | --- | --- |
| `K0` identity only (current `main`) | 1 | 1,586,871 | 7,361 | **1,579,510** |
| `K1` umask only (P0's minimal fix) | 3 | 528,363 | 4,985 | **523,378** |
| `K2` destination class only (old `OutputPrestate`) | 2 | 1,324,431 | 7,361 | **1,317,070** |
| `K3` PR #79 shape without descriptor state | 189 | 7,695 | 297 | **7,398** |
| `K4` full exact state | 1,782 | 0 | 0 | 0 |
| `K5` parent access class (rest exact) | 1,188 | 594 | 594 | 0 |
| `K6` destination access class | 702 | 2,700 | 0 | **2,700** |
| `Kstar_bounded` (coarsest single-invocation equivalence) | 450 | 3,665 | 3,665 | 0 |
| **`Kstar_stable` (coarsest stable sound)** | **590** | **2,669** | **2,669** | **0** |

Consequences, stated only for this model:

- H1, H2, H3 are supported: identity, umask and destination class are each unsound alone. This
  reproduces the P0 findings inside an independent model.
- H4 is supported: the exact full state is sound and merges nothing.
- H5 is supported: 2,669 pairs have equal observations on every sequence and are separated by
  `K4`. This is a statement about classes, not about cache-key size or lookup cost; no reduction
  factor is claimed.
- `K5` is sound (parent exact mode is redundant, 594 merges, 0 unsound).
- `K6` is unsound (2,700 of 2,700 merges): the destination cannot be reduced to an access class.

## 4. Ablations and necessity witnesses

Modes are octal; `None` is absent; descriptors are `access:binding:refs`.

| Ablation | Merged | Unsound | Minimised witness |
| --- | --- | --- | --- |
| `A1` no umask | 1,782 | **1,188** | `(0755, 0000, absent)` vs `(0755, 0022, absent)`, `create(0666)` → final `0666` vs `0644` |
| `A2` no parent mode | 1,782 | **1,188** | `(0755, 0000, absent)` vs `(0555, 0000, absent)`, `create(0666)` → success vs `EACCES` |
| `A3` parent **access decision** | 594 | **0** | sound: exact parent mode is redundant |
| `A4` destination class only | 4,050 | **4,050** | `(0755, 0000, 0600)` vs `(0755, 0000, 0644)`, `create(0666)` → final `0600` vs `0644` |
| `A5` no tree shape | 1,782 | **24** | `fork_same` vs `fork_new`, absent destination, `child_create(0666)` → `0666` vs `0600` |
| `A6` no descriptor state | 7,695 | **7,398** | `absent` vs `open:ro:orphan:refs1`, `fchmod_fd(0600)` → `EBADF` vs success |
| `A7` no permission state | 1,586,871 | **1,579,510** | identity alone is unsound |

`A3` is the only sound ablation: the parent's exact mode carries no information beyond its
write+search decision. `A5`'s count is small because only `fork_same`/`fork_new` pairs are
comparable on `child_create`; a `parent`-tree state has no child and the sequence does not apply.

## 5. Dimension and descriptor-facet necessity (28 sequences)

| Dimension | Pairs tested | Necessary | State-dependent | Redundant |
| --- | --- | --- | --- | --- |
| Destination presence | 972 | 17 | 11 | 0 |
| Destination exact mode | 4,050 | 17 | 8 | 3 |
| Parent exact mode | 1,782 | 0 | 16 | 12 |
| Umask | 1,782 | 0 | 11 | 17 |
| Tree shape | 1,782 | 0 | 1 | 27 |
| Descriptor state | 7,695 | 0 | 9 | 19 |

No dimension is unconditionally necessary for every sequence. Destination presence and mode are
necessary for the most sequences; parent mode, umask, tree and descriptor are necessary for none.

Descriptor facets, measured on pairs that differ in one facet only:

| Facet | Pairs | Sequences where it is observable |
| --- | --- | --- |
| Validity (`open` vs `closed`/`absent`) | 2,997 | 9 (`write_fd`, `fchmod_fd600`, all `close_fd` sequences) |
| Access mode (`ro` vs `rw`) | 2,700 | 7 (descriptor writes and `fchmod`) |
| Inode binding (`bound` vs orphaned) | 1,296 | 5 (`fchmod` after a path replacement) |
| Reference count (1 vs 2) | 702 | 2 (`close_fd_write_fd`, `close_fd_close_fd_write_fd`) |

The binding facet is why revision 1's descriptor model was incomplete: a descriptor that keeps
working after the path is replaced points at an inode the path no longer names, and `fchmod` through
it must not change the artifact.

## 6. The intermediate-observation counterexample (finding B5)

```
state A = (0755, 0022, 0644, parent, absent)     state B = (0755, 0022, 0664, parent, absent)
session: stat(dest); chmod(dest, 0600)
  A: stat reports 0644, then final mode 0600
  B: stat reports 0664, then final mode 0600
```

Final modes are equal; the recorded observation is not. A rule that makes the pre-state mode
unnecessary whenever the final mode is re-derived is therefore unsound, and the same counterexample
applies to the revision-1 claim about the umask. The dependency-and-observability rule of
`MODEL.md` §6 is the replacement; `model/contract_compiler.py` implements and measures it.

## 7. Positive reuse controls, including the failed one

Revision 1's `PC4` claimed that closing the inherited descriptor makes its presence irrelevant. Under
the corrected semantics, `close_fd` on an invalid descriptor is `EBADF` and on a valid one is
success, so the control fails. It is kept, with its failure, as evidence.

| Control | Pair | Sequence | Merges | Merge on all 28 |
| --- | --- | --- | --- | --- |
| `PC1` | parent `0755` vs `0775` | `create666_stat` | yes | **yes** |
| `PC2` | destination `0644` vs `0664` | `create666_chmod600` | yes | no (10/28) |
| `PC3` | umask `0022` vs `0077`, literal `0600` | `create600` | yes | no (18/28) |
| `PC4` (revision 1) | descriptor `open` vs `absent` | `close_fd_create666` | **no** | **no (19/28)** — control invalidated, kept |
| `PC4b` | descriptor `closed` vs `absent` | `write_fd` | yes | **yes** |
| `PC4c` | descriptor `rw` vs `ro`, same binding | `close_fd_create666` | yes | no (24/28) |
| `PC5` | destination `0644` vs `0600` | `rename_over666` | yes | no (10/28) |

The decision gate requires `PC1`, `PC2`, `PC3`, `PC4b`, `PC4c`, `PC5`: 6/6 pass. `PC4` is excluded
from the gate and retained in the evidence as a failed control. `PC4b` and `PC4c` replace it: a
closed and a never-opened descriptor are indistinguishable (`EBADF` for every descriptor
operation), and the access mode is invisible to path operations.

## 8. Stability and sessions (finding B6)

`Kstar_bounded` (450 classes) is not stable; 2 refinements give `Kstar_stable` (590). Congruence is
verified on the final partition: for every pair in a class and every primitive, the successor
classes agree (or both are inapplicable). 0 violations.

Witness pair, which is equal on all 28 single-invocation sequences:

```
a = (0755, 0000, 0600, parent, open:ro:orphan:refs1)
b = (0755, 0000, 0600, parent, open:ro:bound:refs1)
   a is observationally equal to b for one invocation
   after chmod:  a' and b' are in different classes
   separating sequence: fchmod_fd600
     a' → event success, final mode 0644        (orphan: the path keeps its mode)
     b' → event success, final mode 0600        (bound: the path inode changes)
```

This is the formal reason the reuse state must be a congruence and must track inode binding, not
just descriptor validity: the two invocations cannot be told apart until the path is rewritten.

Session validation (observations first, then transition, then successor class):

| Contract | Trajectories | Pairs per trajectory | Sound |
| --- | --- | --- | --- |
| `K3` PR #79 shape without descriptors | 6 | 7,695 | **no** — fails `close_then_write_then_close` (7 pairs) |
| `K4` full state | 6 | 0 | vacuous (refuses every merge) |
| `Kstar_stable` | 6 | 2,669 | **yes, 6/6** |

The failing `K3` trajectory is the point: a contract that ignores descriptors is sound for
single invocations that never touch a descriptor and unsound once a descriptor is closed and used.

## 9. Reference contract compiler (finding B4)

`model/contract_compiler.py` implements two compilers, both restricted to recorded operations and
permitted pre-state observations. It is evaluated against `model/oracle_model.py`, a second
implementation of the same rules in a different representation. The oracle agrees with the model on
all **49,896** evaluations (0 disagreements).

| Compiler | Classes (range) | Merged | Accepted (sound) | False acceptances | False refusals |
| --- | --- | --- | --- | --- | --- |
| `C_obs` exact recorded pre-state | 944 (constant) | 36,652 | 36,349 | **0** | 10,803,395 |
| `C_dep` dependency and observability | 2–30 per sequence | 9,417,303 | 9,391,842 | **0** | 1,447,902 |

`C_dep` keys carry 1–6 recorded facts (mean 1.0–5.1 by sequence). All six gate controls are admitted
by `C_dep`; `PC4` is correctly refused because the pair really is distinguishable.

What this demonstrates: keys computed only from recorded evidence can be sound and materially
coarser than the exact pre-state, and the conservative rule refuses about 15 % of the merges the
partition proves safe. What it does not demonstrate: minimality, or that any key is cheap to
compute, or that PR #79's architecture is validated. The first column of the table above is a
*compiler*, not a proof.

## 10. Native validation (finding B7)

`model/native_probe.py` runs 58 fixed native executions as ordinary unprivileged processes in a
directory on the workspace volume (`ext4`, recorded). It refuses to run with effective uid 0, it
compares every run against the model, it reports a child's real errno through a pipe, and it exits
non-zero on any mismatch. It builds, loads and runs no TraceJIT binary.

Coverage: creation under three umasks; an existing destination with a non-writable parent
(`create`, `trunc`, `excl`, `open_w`); an absent destination under a denied parent; a read-only
destination (`create`, `trunc`, `excl`, `open_w`, `open_r`); truncation over three destination modes; rename
under three umasks and under a denied parent; `stat` over four modes; `stat` before `chmod` over
three modes; `chmod` before truncation; descriptor writes through `rw`, `ro`, `closed` and absent
descriptors; `fchmod` through `rw`, `ro` and absent descriptors; close of a valid and a closed
descriptor; one of two duplicated references; double close; write and `fchmod` after the path is
replaced; child creation with inherited and reset masks, with a denied parent, and over an existing
destination.

**58/58 match**, 0 mismatches, kernel `7.0.0-38-generic`, `ext4`, unprivileged.

The revision-1 sample is kept at `evidence/native_sample_v1_original_40.json` (40 runs, 40/40
match). It was taken against the revision-1 rules, one of which the review showed to be wrong, so it
is evidence about revision 1 only. It is not counted as validation of revision 2.

The syscall rules themselves are checked separately by `model/semantics_probe.py`
(`evidence/semantics_probe.json`, 22 rows), which reproduces every contested case directly against
the kernel: existing destination under a denied parent succeeds, exclusive create over an existing
entry is `EEXIST`, a read-only destination denies `create` with `EACCES`, closing an invalid
descriptor is `EBADF`, `fchmod` through a read-only descriptor succeeds, `fchmod` through an
orphaned descriptor leaves the path unchanged, and `stat` before `chmod` sees the pre-state mode.

## 11. Decision

**FEASIBLE**, for the bounded model only. The decision is computed by `perm_model.py` from the
artifacts; every condition must hold or the program exits non-zero.

| Gate | Value | Required |
| --- | --- | --- |
| Domain closed under transitions | 0 out-of-domain successors | 0 |
| `Kstar_stable` sound | 0 unsound of 2,669 merges | 0 |
| Congruence verified directly | 0 violations | 0 |
| Positive controls | 6/6 (`PC1`, `PC2`, `PC3`, `PC4b`, `PC4c`, `PC5`) | all |
| Native sample | 58/58, unprivileged | all match |
| Reference compiler | 0 false acceptances, 0 oracle disagreements | 0 |

What the work may claim: a computed equivalence partition with verified transition closure; native
confirmation across the environment actually tested; and evidence that motivates per-occurrence
permission guards, with a dependency-and-observability rule that a compiler can follow.

What it may not claim: production correctness; implementation-level minimality; a key-size
reduction; superiority over Riker; real-world cache improvement. None of those is measured here.

Conditions that remain open: credentials are a single value (no witness possible); ACLs,
capabilities, special bits, multiple filesystems and concurrent mutation are excluded; the model is
1,782 states on one kernel; and the corrected binary is still blocked by instruction until PR #79 is
independently approved.

## 12. Deviations from the frozen protocol

The protocol was frozen before revision 1. Revision 2 is an amendment, not a silent change:
`PROTOCOL.md` §0 records amendment A-1 (corrected semantics, closed domain, descriptor model,
28 sequences, 60,000-evaluation cap, corrected control set, enforced gates). The evaluation count
rose from 9,720 to 49,896 because the domain is closed and the required sequences were added; the
2-hour CPU cap is unchanged and 7.4 s were used. No hypothesis was removed, and the revision-1
failed control and failed sample are kept.

## 13. Artifacts and reproduction

| Path | Role |
| --- | --- |
| `PROTOCOL.md` | preregistered protocol plus amendment A-1 |
| `MODEL.md` | state space, rules, propositions, dependency rule, limits |
| `REPAIR_NOTES.md` | review finding → change → evidence |
| `PRIOR_ART.md` | Riker (ATC'22, read), PR #79, P0 audit, qualified distinctions |
| `REPORT.md` | this report |
| `model/perm_model.py` | enumeration, contracts, ablations, stability, gates |
| `model/oracle_model.py` | independent second implementation of the same rules |
| `model/contract_compiler.py` | reference compiler and its evaluation |
| `model/semantics_probe.py` | direct kernel check of the contested syscall rules |
| `model/native_probe.py` | 58-run native fidelity sample |
| `evidence/model_evidence.json` | contracts, ablations, dimensions, facets, controls, sessions, gates |
| `evidence/witnesses.json` | counterexamples, including the failed control |
| `evidence/compiler_evidence.json` | compiler keys, oracle check, false acceptances and refusals |
| `evidence/semantics_probe.json` | kernel rows for the corrected rules |
| `evidence/native_sample.json` | every revision-2 native run and its prediction |
| `evidence/native_sample_v1_original_40.json` | the revision-1 sample, kept unchanged |

```bash
python3 research/tj-r001/model/semantics_probe.py --out research/tj-r001/evidence
python3 research/tj-r001/model/native_probe.py    --out research/tj-r001/evidence
python3 research/tj-r001/model/contract_compiler.py --out research/tj-r001/evidence
python3 research/tj-r001/model/perm_model.py      --out research/tj-r001/evidence
```

Each program exits non-zero on a failed validation. `ARTIFACTS.json` records sizes and SHA-256
digests.
