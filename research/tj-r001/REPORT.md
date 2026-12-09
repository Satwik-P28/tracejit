# TJ-R001: minimal sufficient permission-state observation contract

Report of the bounded study defined by `PROTOCOL.md`, modelled in `MODEL.md`, and executed by
`model/perm_model.py`, `model/oracle_model.py`, `model/contract_compiler.py`, `model/semantics_probe.py`,
`model/native_probe.py` and `model/gate_selftest.py`.

This is **revision 4**, the final targeted repair authorised after the third review of PR #80 returned
CHANGES REQUIRED with three blocking findings (R3-B1 to R3-B3). It does not defend the revision-3
numbers. The revision-2 and revision-3 artifacts are kept unchanged in `evidence/superseded/`, and §9
states exactly which quantity revision 2 misdescribed. `REPAIR_NOTES.md` maps every finding to its
change and its evidence.

A post-review-4 integrity cleanup fixed one documentation label (R4-B1) and two residual gate fields
(R4-B2); it added no measurement and changed no reported value.

| | |
| --- | --- |
| Branch | `research/tj-r001-permission-contract` |
| PR | #80 (this branch). PR #79 untouched: not built, not modified, not merged |
| Model | revision `4.0.0-post-review-3` |
| States × sequences | **4,266 × 39 = 166,374** evaluations (cap 250,000, amendment A-2) |
| CPU | **26.7 s** of the 2-hour cap, including the gate's own recomputation |
| Transition closure | **81,054** transitions checked, **0** out-of-domain successors |
| Partition | `Kstar_bounded` **646** classes, `Kstar_stable` **850** classes of 4,266 |
| Stability | 2 refinements; congruence **verified** on the final partition (0 violations) |
| Soundness | `Kstar_stable`: 13,264 merges, **0 unsound** |
| Reference compiler | 0 oracle disagreements, **0 false acceptances**, 9,081,072 false refusals |
| Native sample | **77** fixed runs, **77/77** match, kernel `7.0.0-38-generic`, `ext4`, unprivileged |
| Witness | orphaned vs bound description, both **run natively**, identities checked |
| Gate self-test | 24 cases: 2 artifacts accepted, 22 tampered copies **rejected**, including both fabricated artifacts and the three post-review-4 field mutations |
| Superseded evidence | `evidence/native_sample_v1_original_40.json`, `evidence/superseded/*_v2.json`, `evidence/superseded/*_v3.json` |
| Corrected-binary testing | **blocked; not attempted** |

## 1. Answer to the question

For the bounded model, the answer has three parts, and the parts must not be conflated.

**(a) The coarsest stable sound equivalence.** `Kstar_stable` separates 4,266 states into **850**
classes and merges **13,264** state pairs with **0 unsound pairs**, where a pair is sound only when the
two states have the same extended observation on every one of the 39 declared sequences.
`Kstar_bounded`, the coarsest equivalence for a single invocation, has **646** classes and is **not**
stable: 2 refinement rounds split it to 850. Congruence is verified directly on the final partition
(0 violations over all classes and all 19 primitives).

**(b) What can be computed from recorded pre-state evidence.** A compiler that accepts only the
recorded operation list and the permitted pre-state observations (`stat` of parent and destination,
umask, process tree, and the inherited slots' validity, access mode and inode binding) produces keys
with **0 false acceptances** against an independently written oracle that agrees on all 166,374
evaluations. `C_obs` (the exact recorded pre-state) merges 287,898 pairs and refuses 71,502,321 sound
ones. The dependency-and-observability rule (`C_dep`) merges 62,709,147 pairs and refuses 9,081,072
sound ones, which is **12.65 %** of the pairs the partition proves safe.

Oracle agreement is a coding check, not kernel evidence. Revision 3 had one rule wrong in the model and
in the oracle at the same time (the `unlink` check order), so the oracle agreed perfectly on a rule
Linux does not implement. The kernel evidence is `semantics_probe.py` and the native sample, and both
now contain that case.

**(c) What is still not established.** That either key is minimal, that any key is cheap, or that
PR #79's architecture is validated. `C_dep` is conservative by construction, and §9 states what the
revision-2 numbers got wrong.

The structural finding survives all four revisions but its statement changes again. Necessity is
**occurrence-specific and state-dependent**: no dimension is necessary for every sequence, and
destination presence and destination mode are necessary for 27 and 22 of 39 sequences respectively.
A per-command static field list is therefore either unsound or over-refusing.

## 2. Repair of the six second-review findings

| Finding | Repair | Evidence |
| --- | --- | --- |
| **R2-B1** native literal | Every creating operation executes `op[1]`, the literal the model declares. All three literals (`0666`, `0664`, `0600`) are exercised on an absent destination under all three umasks. | `native_probe.py` `create`/`create_trunc`/`create_excl`/`rename_over`/`child_create`; 9 creation rows in `native_sample.json` |
| **R2-B2** slots vs descriptions | The descriptor is two slots plus one shared open file description. Operations name a fixed slot (fd1 = descriptor 3, fd2 = descriptor 4). No reference count. `PCX1` is a control the old model cannot pass. | `MODEL.md` §2.2, §7; 25 descriptor rows; `witness_check`; `counterexample_controls` |
| **R2-B3** orphaned descriptions | Initially orphaned descriptions are instantiated (open, unlink, re-create the path), and identity is checked with `fstat` and `stat`. Both sides of the separating witness are run natively and the separation is required, not assumed. | `native_sample.json → witness_check`: inodes `531346` vs `531347`, `same_inode` false/true, final modes `0o644`/`0o600` |
| **R2-B4** stale evidence | Both artifacts record the model version, the model source digest and the analysis digest (states, sequences, probes, primitives). The gate enforces the prescribed run count and run identities, recomputes every prediction and every aggregate, requires complete coverage and every control, and rejects stale artifacts. | `evidence/gate_selftest.json`: 24 cases, 22 rejections with named failed checks |
| **R2-B5** overstated propositions | Applicability is an explicit observation (`INAPPLICABLE`), soundness compares extended observations on all declared sequences, and Proposition 3 is stated on the stable closure. | `MODEL.md` §4, §5; `Kstar_bounded` 646 vs `Kstar_stable` 850 is the counterexample to the stronger claim |
| **R2-B6** merged vs accepted | The artifact reports `merged_pairs`, `accepted_pairs` and `merged_minus_accepted` separately, and the gate requires the aggregates to agree with the records. §9 states the revision-2 error and the corrected proportion. | `compiler_evidence.json → totals`, `coverage`; `claims.merged_is_not_accepted` |

## 2.1 Repair of the three third-review findings

| Finding | Repair | Evidence |
| --- | --- | --- |
| **R3-B1** `unlink` check order | The kernel reports `ENOENT` for an absent destination before it needs write permission on the parent. The model and the oracle both had the opposite order, which is why the oracle agreed on a wrong rule. Both are corrected, the case is native run 48, labeled `R3-B1: unlink absent dest, parent 0555: ENOENT`, and every dependent measurement is regenerated from the corrected matrix. | `MODEL.md` §3; `semantics_probe.json` (4 `unlink` rows); `native_sample.json` run 48, label `R3-B1: unlink absent dest, parent 0555: ENOENT` (`unlink`, state `(0555, 0022, absent)`, `ENOENT`); `model_evidence.json → native_regressions` |
| **R3-B2** propositions and witness scope | Proposition 2 is proved with the equivalence closure of the union, not with intersections (a join by non-empty intersections is a common refinement). Proposition 4 claims conditional redundancy only, with a counterexample to the universal reading. The witness is scoped to the bounded set: the stable refinement splits it, so bounded equality is not compositional. | `MODEL.md` §5 propositions 2 and 4, §7; `model_evidence.json → stability_witness` (`same_bounded_class: true`, `same_stable_class: false`, classes 9 → 12 and 9) |
| **R3-B3** gate integrity | The gate recomputes the compiler's per-sequence pair counts, totals, oracle disagreements and control outcomes from the states, the keys and the oracle's observations; it recomputes each descriptor's inode identity from the recorded device and inode numbers and from the declared binding, and it rebuilds the witness summary from the records. Fabricated rows, forged controls and contradictory identities are hard failures. | `evidence/gate_selftest.json`: 24 cases, including bypass A (fabricated `C_dep` rows) rejected by `per_sequence_recomputed` and bypass B (contradictory inode identity) rejected by `identity_recomputed` |

## 2.2 Cleanup of the two integrity defects (R4-B1, R4-B2)

The fourth review accepted the science and refused the merge on two integrity defects. Neither
touches a measurement.

| Finding | Repair | Evidence |
| --- | --- | --- |
| **R4-B1** regression traceability | The `unlink` regression was cited as "native run 26", which is a different run (`create_trunc666`, success). The regression is native run 48. It now carries a unique label in the run list, `R3-B1: unlink absent dest, parent 0555: ENOENT`; the report, the source commentary and the PR description cite that label and use the ordinal only as a locator. | `native_sample.json` run 48, label `R3-B1: unlink absent dest, parent 0555: ENOENT` (`unlink`, state `(0555, 0022, absent)`, `ENOENT`); the run list and the `step()` commentary in `model/perm_model.py` |
| **R4-B2** residual gate fields | The gate compared per-sequence counts without `key_facts_mean`, summed the per-compiler totals without the separately published `obs_totals`, and checked the witness identity without the duplicated inode numbers and run numbers. It now compares each of these with the value it derives or the record it summarizes. Three self-test cases show each mutation rejected by name. | `evidence/gate_selftest.json`: 24 cases; `per_sequence_recomputed`, `obs_totals_recomputed`, `witness_inode_numbers_recomputed` |

## 3. Contract measurements

`merged` = unordered state pairs the contract treats as interchangeable. `unsound` = merged pairs with
different extended observations on at least one declared sequence. `applicability-only` = pairs equal
on every sequence that applies to both but not on the full extended observation; revision 2 excluded
these from unsoundness; revision 4 counts them as unsound *and* reports them separately.

| Contract | Classes / 4,266 | Merged | Sound | Unsound | Applicability-only |
| --- | --- | --- | --- | --- | --- |
| `K0` identity only (current `main`) | 1 | 9,097,245 | 17,650 | **9,079,595** | 16,044 |
| `K1` umask only (P0's minimal fix) | 3 | 3,030,993 | 11,920 | **3,019,073** | 11,460 |
| `K2` destination class only (old `OutputPrestate`) | 2 | 7,627,581 | 17,650 | **7,609,931** | 16,044 |
| `K3` PR #79 shape without descriptor state | 189 | 47,169 | 3,024 | **44,145** | 0 |
| `K4` full exact state | 4,266 | 0 | 0 | 0 | 0 |
| `K5` parent access class (rest exact) | 2,844 | 1,422 | 1,422 | 0 | 0 |
| `K6` destination access class | 1,674 | 6,480 | 0 | **6,480** | 0 |
| `Kstar_bounded` (coarsest single-invocation equivalence) | 646 | 17,650 | 17,650 | 0 | 0 |
| **`Kstar_stable` (coarsest stable sound)** | **850** | **13,264** | **13,264** | **0** | 0 |

Consequences, stated only for this model:

- H1, H2, H3 are supported: identity, umask and destination class are each unsound alone. This
  reproduces the P0 findings inside an independent model.
- H4 is supported: the exact full state is sound and merges nothing.
- H5 is supported: 13,264 pairs are merged by `Kstar_stable` and separated by `K4`. This is a
  statement about classes, not about cache-key size or lookup cost; no reduction factor is claimed.
- `K5` is sound: the parent's exact mode carries no information beyond its write+search decision.
- `K6` is unsound: the destination cannot be reduced to an access class.

## 4. Ablations and necessity witnesses

Modes are octal; `None` is absent; a descriptor is `(slot1, slot2, ofd)`.

| Ablation | Merged | Sound | Unsound | Minimised witness |
| --- | --- | --- | --- | --- |
| `A1` no umask | 4,266 | 1,422 | **2,844** | `(0755, 0000, 0444)` vs `(0755, 0022, 0444)`, `rename_over(0666)` → final `0o666` vs `0o644` |
| `A2` no parent mode | 4,266 | 1,422 | **2,844** | `(0755, 0000, 0444)` vs `(0555, 0000, 0444)`, `unlink` → success vs `EACCES` |
| `A3` parent **access decision** | 1,422 | 1,422 | **0** | sound: exact parent mode is redundant |
| `A4` destination class only | 9,720 | 0 | **9,720** | `(0555, 0000, 0600)` vs `(0555, 0000, 0644)`, `create(0666)` → final `0600` vs `0644` |
| `A5` no tree shape | 4,266 | 1,366 | **2,900** | `fork_same` vs `parent`, `child_create(0666)` → defined vs inapplicable |
| `A6` no descriptor state | 47,169 | 3,024 | **44,145** | slot 1 `absent` vs `open:ro:bound`, `fchmod_fd600_1` → `EBADF` vs success, final `0444` vs `0600` |
| `A7` no permission state | 9,097,245 | 17,650 | **9,079,595** | absent destination vs `0600`, `create(0666)` → `EACCES` vs success |

`A3` is the only sound ablation: the parent's exact mode is redundant once its write+search decision
is kept. `A1` and `A2` keep 1,422 sound merges because some pairs differ in a field the command cannot
reach.

## 5. Dimension and descriptor-facet necessity (39 sequences)

`pairs tested` counts pair-sequence comparisons for pairs that differ in exactly the named field.

| Dimension | Pairs tested | Necessary | State-dependent | Redundant |
| --- | --- | --- | --- | --- |
| Destination presence | 88,452 | 27 | 12 | 0 |
| Destination exact mode | 379,080 | 22 | 14 | 3 |
| Parent exact mode | 166,374 | 0 | 19 | 20 |
| Umask | 166,374 | 0 | 12 | 27 |
| Tree shape | 166,374 | 0 | 1 | 38 |
| Descriptor state | 1,839,591 | 0 | 20 | 19 |

No dimension is unconditionally necessary for every sequence. Destination presence and mode are
necessary for the most sequences; parent mode, umask, tree and descriptor state are necessary for
none. The descriptor result is the R2-B2 correction: descriptor state is observable only through
operations that name a slot, so its necessity is determined per occurrence.

Descriptor facets, on pairs that differ in one facet only:

| Facet | Pairs | Sequences where it is observable |
| --- | --- | --- |
| Slot 1 validity (`open` vs not) | 54,756 | 13 |
| Slot 2 validity | 54,756 | 11 |
| Slot 1 `closed` vs `absent` | 42,120 | **0** |
| Slot 2 `closed` vs `absent` | 42,120 | **0** |
| Slot count (one open vs two) | 109,512 | 20 |
| Access mode (`ro` vs `rw`) | 131,625 | 13 |
| Inode binding (`bound` vs orphaned) | 126,360 | 13 |

`closed` and `absent` are indistinguishable, which is why `PC4b` holds. Slot count matters: whether a
second slot exists is observable through `close_fd1_write_fd2`, and revision 2's single-descriptor
model could not express it.

## 6. The intermediate-observation counterexample (finding B5)

```
state A = (0755, 0022, 0644, parent, absent)     state B = (0755, 0022, 0664, parent, absent)
session: stat(dest); chmod(dest, 0600)
  A: stat reports 0644, then final mode 0600
  B: stat reports 0664, then final mode 0600
```

Final modes are equal; the recorded observation is not. A rule that makes the pre-state mode
unnecessary whenever the final mode is re-derived is therefore unsound, and the same counterexample
applies to the revision-1 claim about the umask. The dependency-and-observability rule of `MODEL.md`
§6 is the replacement; `model/contract_compiler.py` implements and measures it.

## 7. Controls, including the failed one

Revision 1's `PC4` claimed that closing the inherited descriptor makes its presence irrelevant. Under
the corrected semantics, `close_fd` on an invalid slot is `EBADF` and on a valid one is success, so the
control fails. It is kept, with its failure, as evidence.

| Control | Pair | Sequence | Merges | Equal on / 39 |
| --- | --- | --- | --- | --- |
| `PC1` | parent `0755` vs `0775` | `create666_stat` | yes | **39** |
| `PC2` | destination `0644` vs `0664` | `create666_chmod600` | yes | 12 |
| `PC3` | umask `0022` vs `0077`, literal `0600` | `create600` | yes | 28 |
| `PC4` (revision 1) | slot 1 `open` vs `absent` | `close_fd1_create666` | **no** | 26 — control invalidated, kept |
| `PC4b` | slot 1 `closed` vs `absent` | `write_fd1` | yes | **39** |
| `PC4c` | access `rw` vs `ro`, same binding | `close_fd1_create666` | yes | 35 |
| `PC5` | destination `0644` vs `0600` | `rename_over666` | yes | 12 |
| `PC6` | slot 2 `absent` vs `closed`, operation on slot 1 | `write_fd1` | yes | **39** |
| `PCX1` (must **not** merge) | slot 2 `open` vs `closed` | `close_fd1_write_fd2` | **no** | observations differ |

The decision gate requires the seven positive controls to pass and `PCX1` to differ. `PCX1` is the
reviewer's counterexample: with a shared description, closing fd1 makes fd1 `EBADF` while fd2 must
still work. Revision 2's model could not separate those two states, and the gate fails if the model
cannot either. `PC4` stays out of the gate and in the evidence, failed.

## 8. Stability, sessions and the separating witness

`Kstar_bounded` (646) is not stable; 2 refinements give `Kstar_stable` (850). Congruence is verified
on the final partition: for every pair in a class and every primitive, the successor classes agree or
both successors are inapplicable. 0 violations.

Session validation (extended observations first, then the transition, then the successor class):

| Contract | Trajectories | Pairs per trajectory | Sound |
| --- | --- | --- | --- |
| `K3` PR #79 shape without descriptor state | 7 | 47,169 (13 and 9 for the two descriptor trajectories) | **no** — fails `close_then_write_then_close` (13 pairs) and `dup_then_close_then_write_other` (9 pairs) |
| `K4` full state | 7 | 0 | vacuous (refuses every merge) |
| `Kstar_stable` | 7 | 13,264 | **yes, 7/7** |

The failing `K3` trajectories are the point: a contract that ignores descriptor state is sound for
single invocations that never touch a descriptor and unsound once a slot is closed and used, or once
one slot of a duplicated description is closed and the other is used.

The separating witness, run natively:

```
A = (0755, 0000, 0600, parent, (open, absent, (ro, orphan)))
B = (0755, 0000, 0600, parent, (open, absent, (ro, bound)))
   A and B agree on 39 of 39 declared sequences
   probe (outside the declared alphabet): chmod(dest, 0644); fchmod(fd1, 0600)
     A: path keeps 0644, and its inode is not the description's inode (531347 vs 531346)
     B: path becomes 0600, and its inode is the description's inode (531346)
```

The gate requires both runs to match the model, the inode identities to differ in the required
direction, and the final modes to be `0o644` and `0o600`.

The scope is the finding, and revision 3 stated it too broadly. The pair is equal on all 39 declared
sequences and lies in one `Kstar_bounded` class (class 9), but the stable refinement splits it
(classes 12 and 9), because `chmod644` maps the two states to a pair that the declared sequences
`fchmod_fd600_1` and `write_fd1_fchmod600_stat1` separate. The correct claim is therefore:

- equality on the bounded set `Σ` is not preserved by composition, so a session built from the
declared primitives can leave a `Kstar_bounded` class; only the stable closure is reusable across
invocations;
- inode binding is observable, and a contract that omits it merges a pair that composition separates.

The earlier wording — that omitting inode binding is sound for the declared alphabet — reads as a claim
about every program built from the declared primitives, and that is false: the probe is the
concatenation of two of them. The obligation is conditional on the command, which is the strongest
claim this evidence supports.

## 9. Reference contract compiler (findings B4, R2-B4, R2-B6)

`model/contract_compiler.py` implements two compilers, both restricted to recorded operations and
permitted pre-state observations. It is evaluated against `model/oracle_model.py`, a second
implementation of the same rules in a different representation. The oracle agrees with the model on
all **166,374** evaluations (0 disagreements), and the artifact states its coverage explicitly.

| Compiler | Classes (range) | Merged | Accepted (oracle-confirmed) | False acceptances | False refusals |
| --- | --- | --- | --- | --- | --- |
| `C_obs` exact recorded pre-state | 1,360 | 287,898 | 287,898 | **0** | 71,502,321 |
| `C_dep` dependency and observability | 2–42 per sequence | 62,709,147 | 62,709,147 | **0** | 9,081,072 |

`C_dep` keys carry 1–6 recorded facts (mean 1.0–4.8 by sequence). All seven gate controls are admitted;
`PCX1` is refused because the pair really is distinguishable. The refusal share is
`9,081,072 / (62,709,147 + 9,081,072) = 12.65 %`.

**The revision-2 evidence correction (R2-B6).** Revision 2 reported 9,417,303 merged pairs and
described them as all sound, while its own artifact recorded 9,391,842 accepted pairs. Merged pairs and
oracle-confirmed accepted pairs are different quantities, and the difference was **25,461** pairs. In
that revision the soundness definition compared states only on sequences applicable to both, so those
pairs were never tested; they are the applicability-only pairs. The same error produced the wrong
proportion: 1,447,902 false refusals were described as "about 15 %" of safe pairs, while
`1,447,902 / (9,391,842 + 1,447,902) = 13.36 %`. Revision 3 defines applicability as an observed value,
counts those pairs as unsound, and enforces `false_acceptances = 0` in the gate, so `merged =
accepted` holds by construction rather than by assertion.

What this demonstrates: keys computed only from recorded evidence can be sound and materially coarser
than the exact pre-state, and the conservative rule refuses about one safe merge in eight. What it does
not demonstrate: minimality, or that any key is cheap to compute, or that PR #79's architecture is
validated.

## 10. Native validation (findings B1, B7, R2-B1, R2-B2, R2-B3)

`model/native_probe.py` runs 77 fixed native executions as ordinary unprivileged processes in a
directory on the workspace volume (`ext4`, recorded). It refuses to run with effective uid 0, it
compares every run against the model, it reports a child's real errno through a pipe, and it exits
non-zero on any mismatch or a missing witness. It builds, loads and runs no TraceJIT binary.

Coverage: all three creation literals on an absent destination under all three umasks; an existing
destination with a non-writable parent (`create`, `trunc`, `excl`, `open_w`); an absent destination
under a denied parent for all three literals; a read-only destination (`create`, `trunc`, `excl`,
`open_w`, `open_r`); truncation over three destination modes; rename under three umasks and under a
denied parent; `stat` over four modes; `stat` before `chmod` over three modes; `chmod` before
truncation; slot writes through `rw`, `ro`, `closed` and absent slots; `fchmod` through `rw`, `ro`,
absent and duplicated slots; close of a valid and a closed slot; the duplicated-description lifetime
cases (`close_fd1_write_fd1` `EBADF`, `close_fd1_write_fd2` ok, `close_fd2_write_fd1` ok, both closed
then `EBADF`); write and `fchmod` after the path is unlinked; child creation with inherited and reset
masks, with a denied parent, and over an existing destination; `unlink` on an absent destination under
parent `0555` (the R3-B1 regression, native run 48, labeled `R3-B1: unlink absent dest, parent 0555:
ENOENT`, `ENOENT`); and both sides of the separating witness with
inode identity checks.

**77/77 match**, 0 mismatches, kernel `7.0.0-38-generic`, `ext4`, unprivileged.

The superseded samples are kept: `evidence/native_sample_v1_original_40.json` (40 runs, revision 1),
`evidence/superseded/native_sample_v2.json` (58 runs, revision 2) and
`evidence/superseded/native_sample_v3.json` (76 runs, revision 3). None validates revision 4.

The regression run, native run 48, is the case the third review found missing: revision 3 covered an absent destination under a
writable parent, and an existing destination under a non-writable parent, but not both at once. Its
native record is a real `unlink` call that returns `ENOENT`.

The syscall rules themselves are checked separately by `model/semantics_probe.py`
(`evidence/semantics_probe.json`, 26 rows, including four `unlink` rows), which reproduces every
contested case directly against the kernel.

## 11. Evidence gates (findings B7, R2-B4)

The artifacts are bound to the model by three digests: the model version, the SHA-256 of
`model/perm_model.py`, and an analysis digest over the enumerated states, the declared sequences, the
probes and the primitives. A change to any of them invalidates the artifacts.

The gate then enforces, for the native artifact: the prescribed run count and run identities, the
sequence and state of every run, a fresh recomputation of every prediction from the current model,
recomputed match flags, the unprivileged precondition, the absence of a binary under test, and the
witness separation. For the compiler artifact: complete coverage of all 166,374 evaluations, zero
oracle disagreements, and every pair measurement, total and control outcome recomputed from the
states, the keys and the oracle's observations.

Revision 3 trusted three things it could have recomputed, and the third review showed two ways past it.
Revision 4 derives them instead:

- **compiler pair counts.** Every per-sequence `merged_pairs`, `accepted_pairs`, `false_acceptances`,
  `false_refusals`, class count and key-fact minimum, maximum and mean is rebuilt by the gate with its
  own counting loops,
  from the compiler's key rules and the oracle's observation matrix. A row that claims one pair per
  sequence with 39 accepted pairs and no refusals is now rejected.
- **published observation totals.** The `obs_totals` block is compared field by field with the gate's
  own totals for the observation compiler (R4-B2), so a zeroed false-refusal count cannot stand.
- **oracle disagreements.** The gate recomputes all 166,374 comparisons between the model and the
  oracle and compares its own count with the reported one, so a claimed zero cannot stand on its own.
- **control outcomes.** Each control's `admitted_by_dependency_compiler` and `observed_differ` are
  recomputed, and the required admit/refuse set is checked against the recomputed values.
- **inode identity.** For every run with a descriptor, the gate recomputes `same_inode` from the
  recorded device and inode numbers and requires it to equal both the record's own flag and the
  binding declared by the model state. It rebuilds the witness summary from the two witness records.
  Contradictory identity numbers are a hard failure even when the summary booleans still look right.
  The repeated inode numbers and run numbers in `witness_check` are compared with the records they
  summarize (R4-B2), so a duplicated number cannot drift from its source.

`model/gate_selftest.py` checks that the gate accepts the committed artifacts and rejects mutated
copies. All 24 cases behave as required: the 2 committed artifacts are accepted and 22 tampered copies
are rejected, each with the named check that must fail (missing run, missing middle run, every second
run, stale model version, stale source digest, stale analysis digest, a prediction the model does not
produce, a forged match flag, a missing witness check, a missing sequence, totals inconsistent with the
records, a missing gate control, a missing counterexample control, a stale compiler version, a stale
compiler source digest, a minimality overclaim, fabricated `C_dep` rows, contradictory inode identity,
a contradictory identity with a forged summary, a forged `key_facts_mean`, a zeroed `obs_totals`
false-refusal count, and a forged witness inode number). `evidence/gate_selftest.json` records each case.

The same gate rejected the revision-2 artifacts as soon as the model source changed, before they were
regenerated: the first revision-3 run exited non-zero with `model_source_sha256` failed on both
artifacts. That rejection is the behaviour R2-B4 requires, and it was observed, not asserted. The
revision-3 artifacts themselves were moved to `evidence/superseded/` unchanged before this round's
regeneration, so they are kept but were not re-offered to the gate.

## 12. Decision

**FEASIBLE**, for the bounded model only. The decision is computed by `perm_model.py` from the
artifacts; every condition must hold or the program exits non-zero.

| Gate | Value | Required |
| --- | --- | --- |
| Domain closed under transitions | 0 out-of-domain successors of 81,054 | 0 |
| `Kstar_stable` sound | 0 unsound of 13,264 merges | 0 |
| Congruence verified directly | 0 violations | 0 |
| Positive controls | 7/7 (`PC1`, `PC2`, `PC3`, `PC4b`, `PC4c`, `PC5`, `PC6`) | all |
| Counterexample control | `PCX1` refused | refused |
| Native sample | 77/77, unprivileged, R3-B1 regression present, witness separated | all match |
| Reference compiler | 0 false acceptances, 0 oracle disagreements, complete coverage, all measurements recomputed by the gate | 0 |

What the work may claim: a computed transition-stable permission-state equivalence with verified
closure; descriptor and inode-binding counterexamples, including one reproduced natively with inode
identities; occurrence-specific observation obligations; and a conservative reference compiler
evaluated against a separately implemented oracle. It also supports evidence that motivates
conditional permission guards.

What it may not claim: production correctness for PR #79 (PR #80 cannot establish it); minimality for
PR #80 (PR #80 cannot establish it from its own evaluation); generic cache-key compression; a key-size
reduction; superiority over Riker; real-world cache improvement. None of those is measured here.

Conditions that remain open: credentials are a single value (no witness possible); at most one open
file description is modelled, so two independent opens are excluded; ACLs, capabilities, special bits,
multiple filesystems and concurrent mutation are excluded; the model is 4,266 states on one kernel;
and the corrected binary is still blocked by instruction until PR #79 is independently approved.

## 13. Deviations from the frozen protocol

The protocol was frozen before revision 1. Revisions 2, 3 and 4 are amendments, not silent changes:
`PROTOCOL.md` §0 records amendment A-1, §0.1 records amendment A-2 and §0.2 records amendment A-3.

| Item | Revision 3 | Revision 4 | Reason |
| --- | --- | --- | --- |
| `unlink` rule | `EACCES` unless `can_dir`, then `ENOENT` | `ENOENT` first, then `EACCES` | R3-B1, kernel rows and native run 48, label `R3-B1: unlink absent dest, parent 0555: ENOENT` |
| Native runs | 76 | **77** (cap 96) | the R3-B1 regression case |
| Propositions 2 and 4 | join by intersections; unconditional redundancy | equivalence closure of the union; conditional redundancy | R3-B2 |
| Witness claim | sound for `Σ`, unsound for the probe | bounded-equivalent, not compositionally equivalent; the stable refinement splits it | R3-B2 |
| Compiler evidence in the gate | reported rows trusted, then summed | per-sequence counts, totals, oracle disagreements and controls recomputed from states, keys and observations | R3-B3 |
| Inode identity in the gate | summary booleans trusted | recomputed from device and inode numbers and from the declared binding | R3-B3 |
| Gate cases | 18 | **21** | two fabricated artifacts plus one forged summary |

The post-review-4 cleanup raised the gate case count from 21 to 24 and changed no other value in this
table; see §2.2.

For reference, the revision-2 to revision-3 changes:

| Item | Revision 2 | Revision 3 | Reason |
| --- | --- | --- | --- |
| Descriptor domain | `absent`/`closed`/`open(access, binding, refs)` | two slots plus one shared description | R2-B2 |
| Soundness | equal on jointly applicable sequences | equal extended observation on every sequence | R2-B5 |
| States | 1,782 | **4,266** | slot model |
| Sequences | 28 | **39** (+1 probe) | slot lifetime and duplicated descriptions |
| Evaluations | 49,896 | **166,374** | consequence of the above |
| Evaluation cap | 60,000 | **250,000** | the slot model needs 166,374; the 2-hour CPU cap is unchanged |
| Native cap | 96 (58 used) | 96 (**76** used) | literal, slot and witness rows |
| Positive controls | 6 gate controls | **7** gate controls + `PCX1` | slot independence and slot lifetime |
| Gates | field checks | digest binding, coverage, recomputation, control enforcement | R2-B4 |

No hypothesis was removed and no decision condition was weakened. `H7` is now reported as not
supported (the bounded equivalence is not stable: 646 → 850), which is a result, not a gate; the
revision-2 document already reported the same for 450 → 590.

## 14. Artifacts and reproduction

| Path | Role |
| --- | --- |
| `PROTOCOL.md` | preregistered protocol plus amendments A-1, A-2 and A-3 |
| `MODEL.md` | state space, rules, extended observation, propositions, dependency rule, limits |
| `REPAIR_NOTES.md` | review finding → change → evidence |
| `PRIOR_ART.md` | Riker (ATC'22, read), PR #79, P0 audit, qualified distinctions |
| `REPORT.md` | this report |
| `model/perm_model.py` | enumeration, contracts, ablations, stability, witness, gates |
| `model/oracle_model.py` | independent second implementation of the same rules |
| `model/contract_compiler.py` | reference compiler and its evaluation |
| `model/semantics_probe.py` | direct kernel check of the contested syscall rules |
| `model/native_probe.py` | 77-run native fidelity sample with the witness and the R3-B1 regression |
| `model/gate_selftest.py` | tampering test of the evidence gate |
| `evidence/model_evidence.json` | contracts, ablations, dimensions, facets, controls, sessions, gates |
| `evidence/witnesses.json` | counterexamples, including the failed control and the witness |
| `evidence/compiler_evidence.json` | compiler totals, coverage, oracle check, controls |
| `evidence/semantics_probe.json` | kernel rows for the corrected rules |
| `evidence/native_sample.json` | every revision-4 native run, its prediction and identity data |
| `evidence/gate_selftest.json` | 24 gate cases |
| `evidence/native_sample_v1_original_40.json` | the revision-1 sample, kept unchanged |
| `evidence/superseded/*_v2.json` | the revision-2 model, compiler, native and witness artifacts |
| `evidence/superseded/*_v3.json` | the revision-3 model, compiler, native, witness, probe and gate artifacts |

```bash
python3 research/tj-r001/model/semantics_probe.py --out research/tj-r001/evidence
python3 research/tj-r001/model/native_probe.py    --out research/tj-r001/evidence
python3 research/tj-r001/model/contract_compiler.py --out research/tj-r001/evidence
python3 research/tj-r001/model/perm_model.py      --out research/tj-r001/evidence
python3 research/tj-r001/model/gate_selftest.py   --out research/tj-r001/evidence
```

Each program exits non-zero on a failed validation. Run them in that order: the native and compiler
artifacts must be regenerated whenever the model or its source digest changes, and `perm_model.py`
rejects them stale. `ARTIFACTS.json` records sizes and SHA-256 digests.
