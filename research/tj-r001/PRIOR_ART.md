# TJ-R001: prior-art comparison

What earlier systems observe about permission state, and what this study adds. Claims about Riker are
read from the paper, not inferred: Curtsinger and Barowy, *Riker: Always-Correct and Fast Incremental
Builds from Simple Specifications*, USENIX ATC'22, pp. 885–898
(`usenix.org/system/files/atc22-curtsinger.pdf`). TraceJIT's own prior-art notes
(`research/LITERATURE.md`, `docs/audits/PHASE2C_PIPE_SOUNDNESS.md`,
`docs/audits/PHASE2D_NONINTERFERENCE_RESEARCH.md`) previously marked Riker as *unverified* because the
PDF could not be fetched. It was fetched for this study; the claims below replace that marker for the
parts cited.

Everything in this file is about **observation choice on a bounded model**. It is not a claim about
any system's correctness, speed or design quality, and revision 2 removes the comparative framing
that revision 1 used.

## 1. The four systems that matter here

| System | Unit of reuse | Permission state it observes | Where soundness comes from |
| --- | --- | --- | --- |
| **Riker** (ATC'22) | command, whole transcript of syscalls | `MATCHMETADATA(uid, gid, type, perms)` — exact metadata; `PATHREF` carries the requested access flags (`r--`, `-w-`, `create`, `truncate`) | every dependency predicate is re-evaluated against a filesystem model before a command is skipped; model deviation raises a warning (assumption A4) |
| **TraceJIT `main`** | whole command observation | none for output pre-state: `OutputPrestate` compares the destination's class only; `umask` is absent from identity | guards on content and metadata of read paths; output mode replayed from the record |
| **TraceJIT PR #79** (design + implementation, unmerged) | whole command observation | exact destination pre-state (`07777` mode, uid, gid, nlink), exact parent context, ordered umask replay per process, credential digest, filesystem identity | obligations attach to occurrences; internal lifetimes are replayed symbolically; inherited-descriptor writes, `CLONE_FS`, ACLs, capabilities and unsupported filesystems are refused |
| **This study (TJ-R001)** | not a system: a contract analysis | necessity per (dimension, sequence, state) on a bounded model | coarsest *stable* sound contract on a finite state space, plus a reference compiler over recorded evidence and a fixed native sample |

## 2. Three distinctions, each limited to what was measured

**(a) Exact metadata is sound but not minimal on this model.** Riker's metadata identity is
`uid, gid, type, perms`; PR #79's pre-state obligation is the same idea with `nlink` and dev/ino
added. Both are flat: the exact mode is always part of the decision. On the bounded model the flat
exact-state contract has 4,266 classes and the coarsest stable sound contract has 850, with 13,264
state pairs that the flat contract separates and whose observations are equal on all 39 declared
sequences.
That is a statement about an equivalence relation, not about cache-key size: the study measures no
lookup cost and claims no reduction factor. Riker's own text shows the flat choice made
deliberately, and it is a defensible choice for a build system that compares one predicate at a
time.

**(b) The parent and the destination need different observations.** Riker records the requested
access flags in `PATHREF` and then checks exact metadata. The model separates the two objects:
replacing the parent's exact mode by its access decision (owner write and search) is sound and
merges 594 pairs (`A3`, 0 unsound); replacing the destination's exact mode by its access class is
unsound (2,700 unsound pairs in `K6`). So on this model the parent needs a decision and the
destination needs a mode. This is a measured difference on a bounded space, not a claim that either
system is wrong.

**(c) Necessity is state-dependent, so it cannot be a per-command field list.** Six dimensions were
tested. None is unconditionally necessary for every sequence: destination presence is necessary for
17 of 28 sequences, destination mode for 17, and parent mode, umask, tree shape and descriptor state
for none. Each is redundant or state-dependent elsewhere. A static per-command field set is
therefore either unsound or over-refusing. The sound fine-grained form is a per-occurrence
**conditional** obligation, which is the shape PR #79 chose (`PermissionOccurrence` keyed by
`(effect_sequence, process, lifetime, operation)`). The model is *consistent* with that
architecture; it does not validate it, and revision 2 does not claim it does.

## 3. Where each prior claim now stands

| Prior claim | Status after TJ-R001 revision 2 |
| --- | --- |
| PR #79: "guard the exact output pre-state mode, the parent context, umask, and credentials" | Sound on this model when descriptor state is present or descriptor writes are refused (0 unsound pairs). Not minimal: parent exact mode is replaceable by its access decision, and destination exact mode is unnecessary for some sequences. No statement about the implementation. |
| PR #79: "inherited-descriptor writes are `Unknown`" | Dropping descriptor state gives 44,145 unsound merges out of 47,169 (`A6`), so observing it or refusing it is necessary. The refusal cost as a share of the model's states is a property of this state space, not a workload distribution, and is not quoted as one. |
| P0 audit: "umask is not in the reuse identity" | Reproduced as an unsound contract (`K1`, 3,019,073 unsound pairs). The model does not show that recording umask is the only remedy: recording the emitted mode is sound too, and the compiler's keys use the emitted mode rather than the umask. |
| P0 audit: "`OutputPrestate` compares only the class" | Reproduced as unsound (`K2`, 7,609,931 unsound pairs; `A4`, 9,720). |
| Riker: exact metadata identity + replay | Sound in its own setting. On this model the same choice is coarser than necessary for some sequences, and `PATHREF` access flags make the parent decision observable, which the model shows is the right observation for that object. |
| "TraceIR models the whole POSIX filesystem" (Riker) | Consistent with the model: files, directories, absence and metadata are all needed. The model adds that mode is not needed uniformly, and that descriptor state, including inode binding, is a separate axis. |

## 4. What is not claimed

- No claim that Riker is unsound, oversized or should change.
- No claim that this study supersedes any prior reasoning, validates PR #79's architecture, proves
  production correctness, or measures a performance or size improvement.
- No claim beyond the bounded model: 4,266 states, 39 declared sequences, one privilege level, one
  filesystem family, one kernel (`7.0.0-38-generic`), with ACLs, capabilities, special bits,
  multiple credentials and concurrent mutation excluded.

## 5. Citations

1. C. Curtsinger, D. W. Barowy. *Riker: Always-Correct and Fast Incremental Builds from Simple
   Specifications.* USENIX ATC'22, 885–898. TraceIR §4.3–4.4; metadata identity §4.2; assumption A4;
   `PATHREF` flags and `MATCHMETADATA` in the transcript examples.
2. `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md` (PR #79 branch, read-only here): §2.1–2.7, O1–O36,
   `R-*` regression rows.
3. `docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md` and `research/p0/PROTOCOL.md` (P0 campaign).
4. `docs/FINAL_CORRECTNESS_CONTRACT.md` §1 (observation tuple), §4 (guard semantics), §11 (boundaries).
5. `docs/INHERITED_DESCRIPTOR_SEMANTICS.md` (descriptor refusal precedent in this repository).
