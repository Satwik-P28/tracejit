# TJ-R001: permission-state correctness contract — preregistered protocol

Status: **frozen before any measurement** (revision 1, commit `4c1f80f`), then **amended after the
first PR #80 review** returned CHANGES REQUIRED with eight blocking findings, again after the second
review authorised one targeted repair, and again after the third review authorised one final repair
plus one frozen confirmation experiment. Amendments A-1 (§0), A-2 (§0.1) and A-3 (§0.2) are part of
this document: they record every parameter that changed and why. Measurements taken before an
amendment are superseded, and their failures are retained in the evidence.

## 0. Amendment A-1 (post-review repair)

The review showed that the revision-1 model disagrees with Linux on ordinary operations inside its
own declared domain. The amendment repairs the model instead of enlarging the sample.

| Item | Revision 1 | Revision 2 (this document) | Reason |
| --- | --- | --- | --- |
| Existing-destination access | parent write+search checked first | file write permission decides; directory only for a new entry; `O_EXCL` reports `EEXIST` first | finding B1, kernel rows in `evidence/semantics_probe.json` |
| Destination-mode domain | `0600`, `0644`, `0664`, `0755` | plus `0666` (transition closure) and `0444` (write-denied initial state) | finding B2 |
| Descriptor domain | `none`, `inh`, `inh_dup`, `inh_closed` | `absent`, `closed`, `open(access, binding, refs)` | finding B3 |
| Negative-carrier rule | final-mode pass-through | dependency and observability | finding B5 |
| Session check | transition applied before observation | observation, then transition, then successor class | finding B6 |
| States | 540 | **1,782** | closed domain and descriptor model |
| Sequences | 18 | **28** | successors, intermediate `stat`, descriptor lifetime, invalid descriptor |
| Evaluations | 9,720 | **49,896** | consequence of the above; not a sample increase |
| Evaluation cap | 10,000 | **60,000** | the closed domain needs 49,896; the 2-hour CPU cap is unchanged |
| Native cap | 48 | **96** (58 used) | corrected rows |
| Positive controls | `PC1`–`PC5` | `PC1`, `PC2`, `PC3`, `PC4b`, `PC4c`, `PC5`; `PC4` kept as a **failed** control | finding B3 |
| Decision | stated in prose | computed from the model, native and compiler artifacts; non-zero exit on failure | finding B7 |

No hypothesis was removed and no decision condition was weakened. The corrected conditions are
stricter: transition closure, direct congruence verification and the reference compiler are new
requirements.

This document, `MODEL.md` and the programs in `model/` are committed together at each revision. The
commit that introduces a revision is the freeze point for that revision.

## 0.1 Amendment A-2 (second post-review repair)

The second review accepted the direction, closed B1, B2 and B5 fully, and authorised one further
targeted repair rather than a restart. Its five blocking findings and one evidence correction are
repaired here; no new research direction is started and no hypothesis is removed.

| Item | Revision 2 | Revision 3 (this document) | Reason |
| --- | --- | --- | --- |
| Descriptor state | one abstract descriptor `open(access, binding, refs)` | **two slots plus one shared open file description**; operations name a slot (fd1, fd2) | R2-B2: a descriptor number is not an open file description |
| Reference count | `refs ∈ {1, 2}` | **removed**: closing a slot never changes another slot's validity, so the count is not observable through the declared operations | consequence of R2-B2 |
| Soundness | equal observations on jointly applicable sequences | **equal extended observation on every declared sequence**, with applicability an observed value (`INAPPLICABLE`) | R2-B5: the earlier relation was not transitive and its joins were not sound |
| Proposition 3 | equality on the declared sequences gives a non-singleton stable class | stated **on the stable closure**; the `646 → 850` refinement is recorded as the counterexample to the stronger claim | R2-B5 |
| Creation literals in the native harness | hardcoded `0666` | `op[1]` for every creating operation, all three literals × three umasks | R2-B1 |
| Initially orphaned descriptors | excluded by an assertion | **instantiated**, with `fstat`/`stat` identity checks; both sides of the witness are run natively | R2-B3 |
| Decision gates | declared counters | **digest binding, coverage, recomputation from records, control enforcement** | R2-B4 |
| States | 1,782 | **4,266** | two-slot model |
| Sequences | 28 | **39** declared, plus 1 probe outside the alphabet | slot lifetime, duplicated descriptions; the probe is the witness separator |
| Evaluations | 49,896 | **166,374** | consequence of the above |
| Evaluation cap | 60,000 | **250,000** | the two-slot model needs 166,374; the 2-hour CPU cap is unchanged |
| Native cap | 96 (58 used) | 96 (**76** used) | literal, slot and witness rows |
| Positive controls | `PC1`, `PC2`, `PC3`, `PC4b`, `PC4c`, `PC5` | those six plus `PC6`, and `PCX1` as a control that must be **refused** | R2-B2 |
| Merged vs accepted pairs | one column, described as all sound | separate fields and separate report columns; the gate requires zero false acceptances | R2-B6 |

The decision conditions are unchanged in kind and stricter in degree: transition closure, a sound
stable partition, directly verified congruence, the controls, the native sample and the reference
compiler. No condition was relaxed, and the revision-1 and revision-2 artifacts remain in the
evidence.

## 0.2 Amendment A-3 (third post-review repair, final round)

The third review accepted all six R2 findings as closed and authorised exactly one more round: three
blocking findings plus one frozen confirmation experiment. This amendment records the parameters that
change. It adds no hypothesis, removes no decision condition, and starts no wider campaign.

| Item | Revision 3 | Revision 4 (this document) | Reason |
| --- | --- | --- | --- |
| `unlink` success and failure rule | `EACCES` unless `can_dir`; `ENOENT` if absent | **`ENOENT` first** if absent; then `EACCES` unless `can_dir` | R3-B1: the kernel discovers the missing entry before it needs write permission on the parent. The same wrong rule was in the oracle, so the oracle agreed |
| Native run list | 76 fixed runs | **77**: one `unlink` regression on an absent destination under parent `0555` | R3-B1; the earlier list covered each condition separately but not their intersection |
| Proposition 2 | join by non-empty intersections | **equivalence closure of the union** of the stable sound relations, with soundness and stability proved for the closure | R3-B2: intersections give a common refinement, so the earlier proof did not establish coarseness |
| Proposition 4 | a safe pair makes `d` unnecessary for the command | **conditional** redundancy only, with a counterexample to the universal reading | R3-B2: one safe pair does not make `d` unnecessary for the whole command |
| Separating witness claim | binding is unnecessary on `Σ`, necessary for the probe | bounded-equivalent but **not compositionally equivalent**; the stable refinement splits the pair (class 9 → classes 12 and 9) | R3-B2: the probe is a concatenation of declared primitives, so the earlier wording over-generalised |
| Gate inputs | compiler rows summed, oracle count and control booleans trusted, identity summary trusted | **all four derived by the gate**: per-sequence pair counts from states, keys and observations; the oracle disagreement count recomputed; control outcomes recomputed; inode identity recomputed from device and inode numbers | R3-B3 |
| Gate self-test | 18 cases | **21** (both fabricated artifacts and a forged summary added) | R3-B3 |

Measurements that depend on the corrected `unlink` rule are regenerated, not edited: all five
programs were run again in the documented order, and the revision-3 artifacts are kept unchanged in
`evidence/superseded/` with the `_v3` suffix. The `unlink` correction changes the compiler's false
refusal count (8,974,800 → 9,081,072) and leaves the partition counts, the ablations, the dimension
table and the descriptor facets unchanged.

| Item | Value |
| --- | --- |
| Assignment | TJ-R001, independent reviewer |
| Repository | `Satwik-P28/tracejit` |
| Base | `main` at `2dd1272` (PR #79 base) |
| Branch | `research/tj-r001-permission-contract` |
| PR #79 | read only. Not modified, not merged, not approved by this work |
| Production code | not touched; no crate built, no `tracejit` binary run |
| Corrected binary | **blocked** until PR #79 is independently approved; no build attempted |
| Unit of work | `research/tj-r001/` only |

## 1. Question

What is the **minimal sufficient observation contract** on permission state such that reuse of a
Linux command's recorded observation is sound and deterministic, given an explicit quiescent-state
assumption?

The question is not "which fields does PR #79 guard". It is: for the bounded operational model in
`MODEL.md`, which permission-state observations are *necessary* (a pair of states that the contract
cannot separate produces different native observations) and which are *sufficient* (no such pair
exists)? A contract is minimal when it is the coarsest sound contract, and it is *sound for a
session* only when it is also stable under the modelled operations.

## 2. Scope and exclusions

Included (reviewer framing): file modes `0600`, `0644`, `0664`, `0755`; umasks `0000`, `0022`,
`0077`; destination states missing / existing / replaced; parent process and forked child; the
operations create, open, chmod, rename, unlink; descriptor states open / duplicated / closed;
one supported local filesystem; one stable credential.

Excluded by declaration, not by silence:

| Exclusion | Consequence in this study |
| --- | --- |
| External concurrent mutation | The quiescent assumption of contract §11.1; the model has no writer other than the command |
| ACLs, capabilities, inode flags, SELinux labels | Not modelled. Their refusal obligations are outside the bounded model; no claim is made about them |
| Multiple credentials / ownership change | Credential variation is not in the state space, so no witness for `CredentialDomain` can exist here (see `REPORT.md` §5) |
| Multiple filesystems, overlayfs copy-up | The model's parent and destination are on one `ext2/3` volume; the native sample records `f_type` |
| Timing, atime/mtime, content bytes | Not observations in this model; only mode, existence and syscall outcome are |
| Special bits (`setuid`, `setgid`, sticky, setuid-clearing on write) | Not varied. Excluded from the state space; not claimed |

## 3. Bounded model and evaluation budget

Defined in `MODEL.md` §2. Concrete bounds, frozen here:

| Quantity | Value |
| --- | --- |
| Parent mode values | `0755`, `0775`, `0555` |
| Umask values | `0000`, `0022`, `0077` |
| Destination values | absent, `0600`, `0644`, `0664`, `0666`, `0755`, `0444` (transition closure; amendment A-1) |
| Process tree shapes | `parent`, `fork_same`, `fork_new` (child sets `077` after fork) |
| Descriptor states | `absent`, `closed`, `open(access ∈ {ro, rw}, binding ∈ {bound, orphan}, refs ∈ {1, 2})` |
| States | **1,782** = 3 × 3 × 3 × 66 valid (path, descriptor) pairs |
| Sequences | **28** (16 single operations, 12 multi-operation sequences; `MODEL.md` §4) |
| Model evaluations | `1,782 × 28 = 49,896` |
| Evaluation cap | **60,000** — the program aborts if the matrix would exceed it |
| CPU cap | **2 hours** — measured wall clock of the programs |
| Native sample | at most **96** fixed runs; the exact list is frozen in `model/native_probe.py` before it runs |

Budget accounting rule, fixed in advance: one **model-state/sequence evaluation** is one execution
of the native model for one `(state, sequence)` pair. Contract projections, equivalence-class
comparisons, ablation comparisons, stability checks and witness minimisation are pure functions of
that matrix; they consume no further evaluation budget. The native sample is counted separately and
is not a model evaluation.

## 4. Hypotheses (stated so one observation disproves each)

| Id | Hypothesis | Disproved by |
| --- | --- | --- |
| H1 | A contract on *identity alone* is unsound for permission state | One pair of identity-equal states, differing only in permission state, with different observations |
| H2 | Recording the inherited umask alone makes the contract sound | An unsound pair after adding `umask` |
| H3 | Recording the destination's existence class alone makes the contract sound | An unsound pair after adding the class |
| H4 | A flat contract over the exact full permission state is sound | An unsound pair that survives the full state |
| H5 | A flat contract over the exact full permission state is **not minimal** | At least one pair it separates that has equal observations for every bounded sequence (positive reuse control) |
| H6 | Necessity of an observation class is a property of the class alone (a static field list per command) | A class whose necessity changes with the state but not the sequence |
| H7 | The coarsest bounded observation equivalence is stable under the modelled operations | A pair in one class whose successors after one modelled operation land in different classes |
| H8 | The model's mode and access arithmetic matches this kernel | A native run in the fixed sample whose outcome differs from the model's prediction |

Each hypothesis is reported as `supported` or `refuted` with the evidence that decided it. A
refuted hypothesis is a result, not a defect: H5 and H6 refutations are the intended contribution.

## 5. Contracts evaluated

`MODEL.md` §3 gives the definitions. The fixed candidate list, frozen before measurement:

| Id | Key (what must be equal for reuse) | Purpose |
| --- | --- | --- |
| `K0_identity_only` | no permission field | current `main` identity; H1 |
| `K1_umask_only` | inherited umask | P0-H4 minimal fix; H2 |
| `K2_dest_class` | destination absent/present | old `OutputPrestate`; H3 |
| `K3_pr79_flat_no_fd` | parent mode, umask, tree, exact destination state | PR #79 shape, without descriptor state |
| `K4_full_state` | `K3` plus inherited descriptor state | H4, H5 |
| `K5_parent_access_class` | parent **access decision** + umask + tree + exact destination + descriptor | tests whether exact parent mode is needed |
| `K6_dest_access_class` | exact parent + umask + tree + destination **access class** + descriptor | tests whether exact destination mode is needed |
| `Kstar_bounded` | signature of all 28 observations | computed; coarsest single-invocation equivalence |
| `Kstar_stable` | fixed point of `Kstar_bounded` under the operation transitions | H7; the contract a session needs |
| `A1`–`A7` | `K4` with one class ablated | necessity witnesses per class |
| `C_obs`, `C_dep` | reference compilers over recorded evidence only (`model/contract_compiler.py`) | finding B4; replaces revision 1's `Kcond`, which read the observation matrix |

## 6. Ablations and necessity witnesses

For each external dimension `d ∈ {umask, parent_mode, destination_mode, destination_presence,
tree_shape, descriptor_state}` and each ablation `A1`–`A7`, the program:

1. counts unordered state pairs that the ablated key merges and whose observations differ for at
   least one sequence. A non-zero count is an **unsoundness witness**; the pair is a counterexample.
2. minimises the witness: greedily move `s1` toward `s2` one field at a time while the key stays
   equal and an observation difference remains; then delete operations from the front and the back
   of the sequence while the difference remains. The recorded witness is the minimal pair and the
   shortest sequence found by that deterministic procedure.
3. records, for every dimension and sequence, whether the dimension is necessary (some pair
   differing only in that dimension differs on that sequence) and whether that necessity is uniform
   over the whole state space. A dimension necessary for some states and not others, on one
   sequence, refutes H6.

Ablation `A4` (destination mode replaced by presence class) and `A2` (parent mode removed) are
expected to be unsound. `A3` (exact parent mode replaced by its access decision) is expected to be
sound, because the modelled operations ask the kernel only for write+search on the parent.
`A6` (descriptor state removed) is expected to be unsound and is the ablation that contradicts
`K3_pr79_flat_no_fd`.

## 7. Positive reuse controls

A negative-only result ("refuse everything") cannot pass. The program reports, for every contract
and every sequence, the number of state pairs it merges whose observations are equal on **every**
bounded sequence (globally safe merges) and on **that** sequence (locally safe merges). A contract
that merges nothing has zero over-refusal and is reported as maximally refusing, not as minimal.
The following positive controls are fixed in advance and must merge:

| Control | Pair that must merge | Why it is sound |
| --- | --- | --- |
| `PC1` | parent `0755` vs `0775`, all else equal | the command runs as the directory owner; owner bits decide, so every access outcome is identical |
| `PC2` | destination `0644` vs `0664` under a sequence that `chmod`s to `0600` | the pre-state mode is overwritten before any observation |
| `PC3` | umask `0022` vs `0077` under a sequence whose creations use a `0600` literal | no literal bit is masked away; the emitted mode is `0600` in both |
| `PC4` | descriptor `open` vs `absent` under `close_then_create` | **invalidated by finding B3 and kept as a failed control**: closing an invalid descriptor is `EBADF` |
| `PC4b` | descriptor `closed` vs `absent` under `write_fd` | both are invalid, so every descriptor operation returns `EBADF` |
| `PC4c` | descriptor `rw` vs `ro`, same binding, under `close_then_create` | the access mode is invisible to path operations |
| `PC5` | destination `0644` vs `0600` under `rename_over` | the destination inode is replaced; its mode never reaches an observation |

Each control is verified by direct evaluation, not by assumption. A control that fails to merge is
reported as a contract defect, never silently dropped.

## 8. Native sample

`model/native_probe.py` runs at most 48 fixed native executions as ordinary child processes in a directory
on the workspace volume (`ext2/3`, recorded). It does not load, build or invoke TraceJIT. Each run
sets the umask, creates the destination state, performs one of five fixed sequences and records
`(ret, errno, final mode, final existence, filesystem type, kernel release)`. The model's
predictions are compared to those records. Any mismatch is a model-fidelity failure and is reported
with the run.

The sample is deliberately small and fixed: it validates arithmetic (mode masking, access
decisions, truncation preserving mode, rename replacing mode), not a population. It is not a
benchmark and no performance number is produced or claimed.

## 9. Decision rule (fixed before measurement)

TJ-R001 returns exactly one of:

| Decision | Condition |
| --- | --- |
| **FEASIBLE** | the transition domain is closed (0 out-of-domain successors); `Kstar_stable` is sound (0 unsound pairs over 49,896 evaluations) and its congruence is verified directly (0 violations); the gate controls (`PC1`, `PC2`, `PC3`, `PC4b`, `PC4c`, `PC5`) all merge; each of the six dimensions has either a necessity witness or an explicit assumption-carried justification; the native sample matches every run and records unprivileged execution; and the reference compiler has 0 false acceptances and 0 oracle disagreements |
| **FEASIBLE, NARROWED** | the above, except one or more dimensions has no witness and cannot be justified from the contract; the decision names the narrowed scope |
| **NOT FEASIBLE** | no stable sound contract below the full state exists, or the native sample disagrees with the model, or the corrected-binary gate cannot be honoured |

The decision must also name what a production implementation would have to change to use the
minimal contract, **without** changing PR #79 and without touching production code here. That is a
design statement, not a patch.

## 10. What this study does not do

No performance measurement. No optimisation. No production or guard change. No corrected-binary
test (blocked). No merge, no self-approval, no modification of PR #79. The study stops after the
feasibility decision.
