# TJ-R001: prior-art comparison

What earlier systems actually observe about permission state, and what this study adds. Claims about
Riker are read from the paper, not inferred: Curtsinger and Barowy, *Riker: Always-Correct and Fast
Incremental Builds from Simple Specifications*, USENIX ATC'22, pp. 885–898
(`usenix.org/system/files/atc22-curtsinger.pdf`). TraceJIT's own prior-art notes
(`research/LITERATURE.md`, `docs/audits/PHASE2C_PIPE_SOUNDNESS.md`,
`docs/audits/PHASE2D_NONINTERFERENCE_RESEARCH.md`) previously marked Riker as *unverified* because
the PDF could not be fetched. It was fetched for this study; the claims below replace that marker
for the parts cited.

## 1. The four systems that matter here

| System | Unit of reuse | Permission state it observes | Where soundness comes from |
| --- | --- | --- | --- |
| **Riker** (ATC'22) | command, whole transcript of syscalls | `MATCHMETADATA(uid, gid, type, perms)` — *exact* metadata; `PATHREF` carries the requested access flags (`r--`, `-w-`, `create`, `truncate`) | every dependency predicate is re-evaluated against a filesystem model before a command is skipped; model deviation from real syscalls raises a warning (assumption A4) |
| **TraceJIT `main`** | whole command observation | none: `OutputPrestate` compares the destination's *class* only; `umask` is absent from identity | guards on content and metadata of read paths; output mode replayed from the record |
| **TraceJIT PR #79** (design + implementation, unmerged) | whole command observation | exact destination pre-state (`07777` mode, uid, gid, nlink), exact parent context, ordered umask replay per process, credential digest, filesystem identity | obligations attach to *occurrences*; internal lifetimes replayed symbolically; inherited-descriptor writes, `CLONE_FS`, ACLs, capabilities and unsupported filesystems are refused |
| **This study (TJ-R001)** | not a system: a contract analysis | necessity per `(dimension, sequence, state)`, derived from a bounded operational model | coarsest *stable* sound contract on a finite state space; native sample validates the arithmetic |

## 2. The distinction that is new

Three distinctions separate this study from all three systems above. None of them is a performance
claim.

**(a) Exact metadata is sound but not minimal, and that is measurable.** Riker's metadata identity
is `uid, gid, type, perms`; PR #79's pre-state obligation is the same idea with `nlink` and dev/ino
added. Both are *flat*: the exact mode is always part of the decision. The model shows that a
destination's exact mode is necessary only when its final mode is **inherited** from the pre-state
(MODEL.md Proposition 5): 12 of 18 sequences need it, 3 do not, and 3 are state-dependent. On the
bounded space, the flat exact-state contract distinguishes 540 permission states; the coarsest
stable sound contract distinguishes 150, and the difference is all sound reuse
(1,065 state pairs merged, 0 unsound). A flat contract is therefore not *wrong*; it is a 3.6×
oversized permission key. Riker's own text shows the same choice made deliberately — metadata
versions are identical "if and only if their permission bits and ownership are the same" — and it
is the right choice for a build system, which must be conservative with one comparison per
predicate. It is not the minimal observation contract for a command cache, and no prior system
states the pass-through rule.

**(b) The observation that makes access decisions sound is not the mode.** Riker records the
requested access flags in `PATHREF` and then checks exact metadata. The model separates the two:
replacing the parent's exact mode by its **access decision** (owner write+search) is sound and
merges 180 state pairs (ablation `A3`, 0 unsound); replacing the destination's exact mode by its
access class is **unsound** (648 unsound pairs, `K6`). So the two filesystem objects need different
observations: the parent needs a decision, the destination needs a mode. Neither Riker nor PR #79
makes this split; both use exact metadata everywhere.

**(c) Necessity is state-dependent, so it cannot be a field list.** Six dimensions were tested
independently. Only two are ever *unconditionally* necessary (destination presence and destination
mode). Parent mode, umask, tree shape and descriptor state are each redundant for between 5 and 17
of the 18 sequences, and necessary for others; some are necessary only in some **states** of the
same sequence (umask for `create` is necessary when the destination is absent, irrelevant when it
exists). A per-command static field set is therefore either unsound or over-refusing. The sound
fine-grained form is a per-occurrence **conditional** obligation, which is exactly the shape PR #79
chose (`PermissionOccurrence` keyed by `(effect_sequence, process, lifetime, operation)`) — the
model independently justifies that architecture while showing that its field set is larger than
necessary.

## 3. Where each prior claim now stands

| Prior claim | Status after TJ-R001 |
| --- | --- |
| PR #79: "guard the exact output pre-state mode, the parent context, umask, and credentials" | Sound (0 unsound pairs when descriptor state is present or refused). Not minimal: parent exact mode is replaceable by its access decision; exact destination mode is needed only for inherited-final-mode lifetimes and for the failure path. |
| PR #79: "inherited-descriptor writes are `Unknown`" | Confirmed necessary *unless* descriptor state is observed: dropping it gives 675 unsound pairs out of 810 merged. The model quantifies the refusal cost as 75 % of its state space — a model prior, not a workload distribution. |
| P0 audit: "umask is not in the reuse identity" | Reproduced as an unsound contract (`K1`, 47,523 unsound pairs). But the model also shows umask is *not* the only sound remedy: recording the derived artifact mode and honouring the pass-through rule is sound without observing the umask, except when the command reads `umask(2)` itself. |
| P0 audit: "`OutputPrestate` compares only the class" | Reproduced as unsound (`K2`, 97,617 unsound pairs; ablation `A4`, 648). |
| Riker: exact metadata identity + replay | Sound in its own setting. The model shows the same contract is 3.6× larger than necessary for permission state and that its `PATHREF` access flags do not by themselves make it minimal; they do make the *parent* decision observable, which this study shows is the correct observation for that object. |
| "TraceIR models the whole POSIX filesystem" (Riker) | Consistent with the model: files, directories, absence and metadata are all needed. This study adds that the *mode* is not needed uniformly, and that descriptor state is a separate axis Riker's transcript does not name. |

## 4. What is not claimed

No claim that Riker is unsound, and none that it should change: its guarantee is per build command
with a model checker over recorded predicates, and exact metadata is a legitimate conservative
choice there. No claim that TJ-R001 supersedes Riker's or PR #79's reasoning — it is a *minimality*
analysis over the same state, on a bounded model, with a 40-run kernel check. No performance claim:
the study deliberately measures no time.

## 5. Citations

1. C. Curtsinger, D. W. Barowy. *Riker: Always-Correct and Fast Incremental Builds from Simple
   Specifications.* USENIX ATC'22, 885–898. TraceIR §4.3–4.4; metadata identity §4.2; assumption A4;
   `PATHREF` flags and `MATCHMETADATA` in the transcript examples.
2. `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md` (PR #79 branch, read-only here): §2.1–2.7, O1–O36,
   `R-*` regression rows.
3. `docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md` and `research/p0/PROTOCOL.md` (P0 campaign).
4. `docs/FINAL_CORRECTNESS_CONTRACT.md` §1 (observation tuple), §4 (guard semantics), §11 (boundaries).
5. `docs/INHERITED_DESCRIPTOR_SEMANTICS.md` (descriptor refusal precedent in this repository).
