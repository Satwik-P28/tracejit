# TJ-R001: minimal sufficient permission-state observation contract

Report of the bounded feasibility study defined by `PROTOCOL.md`, modelled in `MODEL.md` and
executed by `model/perm_model.py` and `model/native_probe.py`.

**Decision: FEASIBLE.** A sound, stable, non-refusing permission-state contract exists strictly
below the flat exact-state contract. It is expressible as conditional per-occurrence obligations.
No production code, guard or PR #79 file was changed, and the corrected binary was not built or run.

| | |
| --- | --- |
| Base | `main` = `2dd1272` (`git ls-remote origin refs/heads/main` at freeze) |
| Branch | `research/tj-r001-permission-contract` |
| PR #79 | read only; not modified, not merged, not approved here |
| Model evaluations | **9,720** of the 10,000 cap |
| CPU | **2.77 s** of the 2-hour cap |
| Native sample | **40** fixed runs, **40/40** match, kernel `7.0.0-38-generic`, `ext4` |
| Corrected-binary testing | **blocked; not attempted** |

## 1. Answer to the question

The minimal sufficient observation contract on permission state, for the bounded model, is:

1. **Destination presence** — necessary for 9 of 18 sequences, and never redundant. Absence is an
   observation, exactly as the P0 audit and Riker both say.
2. **Destination exact mode** — necessary for 12 sequences, redundant for 3, state-dependent for 3.
   It is necessary exactly when the lifetime's final mode is **inherited** from the pre-state
   (`create` over an existing file, `create_trunc`, `open`, `stat`, `O_EXCL` failure) **or** when the
   recorded operation failed and left the pre-state in place (`EACCES` on `unlink`/`rename`). It is
   not necessary when the mode is re-derived by the command (`chmod`, `create` on an absent path,
   `rename_over`) — the recorded final mode is then the postcondition.
3. **Parent access decision** (owner write + search), not the parent's exact mode. `A3` merges 180
   state pairs with 0 unsoundness. Exact parent mode is never necessary.
4. **Umask** — necessary only if the command's own creation arguments can mask a bit that reaches an
   observation, and only for creation events; redundant for 9 sequences. If the artifact mode is
   restored as a postcondition, the umask need not be observed at all, *unless* the command reads
   the `umask(2)` return itself, in which case it is a process-state observation like `getenv`.
5. **Process-tree shape / child mask** — necessary only when a child performs a creation (1 of 18
   sequences); redundant in the other 17.
6. **Inherited descriptor state** — necessary only for sequences that use the descriptor (2 of 18).
   It can be discharged either by observing the inherited descriptor set or by refusing those
   commands; PR #79 chooses refusal, which is sound.
7. **Credential domain** — no witness is possible in this model (single credential). Its necessity
   is *conditional on credential variation* and is carried by the contract's assumption, not by a
   counterexample here.

The form matters more than the list. Necessity is **state-dependent within a sequence** (hypothesis
H6, supported), so no static field list per command is both sound and minimal. The contract must be
a conditional obligation attached to an occurrence, evaluated against the state at that occurrence.
`Kcond`, which guards exactly the dimensions proven necessary at each state, has **0 unsound pairs**
over all 9,720 evaluations. This independently supports PR #79's occurrence-keyed obligation
architecture, while showing its field set is larger than required.

## 2. Contract measurements

`merged` = unordered state pairs the contract treats as interchangeable. `unsound` = merged pairs
with different observations on at least one bound sequence. `safe` = merged pairs with equal
observations on **all** 18.

| Contract | Classes / 540 | Merged pairs | Globally safe | Unsound |
| --- | --- | --- | --- | --- |
| `K0` identity only (current `main`) | 1 | 145,530 | 1,257 | **144,273** |
| `K1` umask only (P0's minimal fix) | 3 | 48,330 | 807 | **47,523** |
| `K2` destination class only (old `OutputPrestate`) | 2 | 98,874 | 1,257 | **97,617** |
| `K3` PR #79 shape without descriptor state | 135 | 810 | 135 | **675** |
| `K4` full exact state | 540 | 0 | 0 | 0 |
| `K5` parent access class (rest exact) | 360 | 180 | 180 | 0 |
| `K6` destination access class | 216 | 648 | 0 | **648** |
| `Kstar_bounded` (coarsest bounded equivalence) | 126 | 1,257 | 1,257 | 0 |
| **`Kstar_stable` (coarsest stable sound)** | **150** | **1,065** | **1,065** | **0** |

Consequences:

- H1, H2, H3 supported: identity, umask and destination class are each unsound alone. This
  reproduces the P0 findings inside an independent model.
- H4 supported: the exact full state is sound (0 unsound), and it merges nothing.
- H5 supported: the flat contract is 3.6× larger than the stable sound contract (540 vs 150
  classes), with 1,065 pairs of sound reuse it refuses.
- `K6` shows the destination cannot be reduced to an access class: 648 unsound pairs. The parent can
  (`K5`, 180 sound merges). Access decisions are the right observation for the parent, and the wrong
  one for the destination.

## 3. Ablations and necessity witnesses

Each ablation removes one class from the exact state. A non-zero unsound count is the necessity
witness. Witnesses are minimised by the deterministic procedure in `PROTOCOL.md` §6. Modes are
octal; `None` is absent.

| Ablation | Merged | Unsound | Minimised witness |
| --- | --- | --- | --- |
| `A1` no umask | 540 | **360** | `(0755, 0000, absent)` vs `(0755, 0022, absent)`, `create(0666)` → final `0666` vs `0644` |
| `A2` no parent mode | 540 | **360** | `(0755, 0000, absent)` vs `(0555, 0000, absent)`, `create(0666)` → success vs `EACCES` |
| `A3` parent **access decision** instead of exact mode | 180 | **0** | sound: exact parent mode is redundant |
| `A4` destination class instead of exact mode | 648 | **648** | `(0755, 0000, 0600)` vs `(0755, 0000, 0644)`, `create(0666)` → final `0600` vs `0644` |
| `A5` no tree shape | 540 | **376** | `(0755, 0022, absent, parent)` vs `(…, fork_same)`, `child_create(0666)` → inapplicable vs `0644` |
| `A6` no descriptor state | 810 | **675** | `(0755, 0000, absent, parent, none)` vs `(…, inh)`, `write_fd` → `EBADF` vs success |
| `A7` no permission state | 145,530 | **144,273** | identity alone is unsound |

`A3` is the one ablation that is sound: the parent's exact mode carries no information beyond its
write+search decision. `A6` is the ablation that contradicts a PR #79-shaped contract without its
refusal rule; PR #79 refuses inherited-descriptor writes instead
(`docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`, construction rule 6), which restores soundness at the cost
of eligibility. The model's uniform prior puts 405 of 540 states (75 %) in that refused class. That
is a property of the model's state space, **not** a workload distribution, and must not be quoted as
one.

Per-dimension necessity over the 18 sequences (pairs tested in brackets):

| Dimension | Necessary | State-dependent | Redundant |
| --- | --- | --- | --- |
| Destination presence [432] | 9 | 9 | 0 |
| Destination exact mode [648] | 12 | 3 | 3 |
| Parent exact mode [540] | 0 | 13 | 5 |
| Umask [540] | 0 | 9 | 9 |
| Tree shape [540] | 0 | 1 | 17 |
| Inherited descriptor [810] | 0 | 2 | 16 |

No dimension except destination presence and mode is ever unconditionally necessary. That is the
evidence for the obligation-locality rule and against a static field list.

## 4. Positive reuse controls (blanket refusal is not a result)

| Control | Pair | Merges on its sequence | Merges on all 18 |
| --- | --- | --- | --- |
| `PC1` | parent `0755` vs `0775` | yes | **yes** |
| `PC2` | destination `0644` vs `0664` under `create → chmod 0600` | yes | no (a `stat` sequence sees the mode) |
| `PC3` | umask `0022` vs `0077` under `create(0600)` | yes | no (`create(0666)` differs) |
| `PC4` | descriptor `inh` vs `none` under `close_fd → create` | yes | no (a descriptor sequence differs) |
| `PC5` | destination `0644` vs `0600` under `rename_over` | yes | no (a `stat` sequence sees the mode) |

5/5 control merges hold. `PC1` is a globally safe merge: the two parent modes are interchangeable
for every sequence. The other four are sequence-local merges, which is the finding, not a
qualification: a correct contract must be per-operation, so a merge that holds for one command need
not hold for another that reads the mode.

Session controls: 4 trajectories × the contract classes; `Kstar_stable` compares 1,065 pairs per
trajectory and stays sound. `K4` compares 0 pairs — it is sound because it refuses everything.

## 5. Stability, and why the naive minimum is not enough

`Kstar_bounded` (126 classes) is the coarsest equivalence for a **single** invocation. It is not
stable: 16 classes split when successors are considered, giving `Kstar_stable` (150 classes).
Minimised witness:

```
a = (0755, 0000, 0644, parent,    none)     b = (0755, 0000, 0644, fork_new, none)
   observations on all 18 sequences: equal      (the destination exists, so
                                                 child_create keeps its mode)
   after unlink:  a' = (…, parent, none)          b' = (…, fork_new, none)
   child_create(0666) observes 0644               observes 0600
```

The two invocations are indistinguishable until the destination is removed, and distinguishable
afterwards. So the reuse state must include a dimension that no single-invocation observation
reveals, exactly as the contract's `PROVEN`/`GUARDED` guards must survive a session, not just one
run. This is the formal reason the contract has to be a *congruence*, and the reason PR #79's
`LifetimeId`/occurrence model is the right shape.

## 6. Native sample

`model/native_probe.py`: 40 fixed native executions as ordinary processes on `ext4`, no TraceJIT
binary, no build. The sample covers creation under three umasks, truncation over four destination
modes under two umasks, rename replacement, chmod-before-truncate, `stat`, `open` for write,
parent-denial (`0555`) on create/unlink/rename, child creation with inherited and reset masks,
descriptor lifetime with and without `dup`, write-after-unlink, and two out-of-domain rows
(`0444`) that check the access rule.

**40/40 match.** The model's arithmetic is right for this kernel: `literal & ~umask & 0777`,
truncation preserving the destination mode, rename replacing it, parent `0555` returning `EACCES`,
a duplicated description surviving `close`, a closed one returning `EBADF`, and `EPERM`-free `chmod`
for the owner. This is a fidelity check on a fixed sample, not a population study.

## 7. Deviations from the frozen protocol

Disclosed because the model and harness were edited after the first execution. No protocol
parameter, hypothesis, contract, ablation, budget or decision rule changed; the final measurement is
the only one reported.

1. **Mode observability.** The first observation function recorded the destination mode on every
   operation. That overstates what a program sees: `open`, `create`, `truncate` and `rename` do not
   return the mode. The function now records a mode only for `stat` (and always the final artifact
   mode). This was a model-fidelity defect, found by reasoning about H8, and it changes the
   necessity of `dest_mode` from "every sequence" to the pass-through pattern of Proposition 5.
2. **`dup` lifetime.** The first `close_fd` primitive cleared the descriptor unconditionally, so a
   duplicated description vanished. Native run 37 (`EBADF` where the model expected success) caught
   it; `close_fd` now steps `inh_dup → inh`.
3. **Harness event shape.** The native probe did not record the `close` event and reported a mode on
   failed operations; corrected to the model's event shape.
4. **Positive-control criterion.** The first implementation compared each control on all 18
   sequences; the protocol defines each control on a designated sequence. Corrected to report both,
   as §4 does.

Defects 2 and 3 were found by the native sample, which is what the sample exists for. Defect 1 is a
model correction and is the largest single change; the reader should treat the pass-through result
as conditional on it, and it is directly checkable in `model/perm_model.py::observe`.

## 8. Decision

**FEASIBLE.** All four conditions of `PROTOCOL.md` §9 hold:

| Condition | Result |
| --- | --- |
| `Kstar_stable` sound on the bounded alphabet | 0 unsound of 1,065 merges, 9,720 evaluations |
| Positive reuse controls | 5/5 designated-sequence merges |
| Each dimension witnessed or assumption-carried | 5 witnessed (incl. parent-access and descriptor, with the shortcut named); credentials assumption-carried and stated |
| Native sample | 40/40 |

What a production change would need, stated as design and **not** performed here (PR #79 must not be
changed by this work):

1. Split the pre-state obligation into an **access decision** for the parent and an **exact mode**
   for the destination, valid only for lifetimes whose final mode is inherited or whose operation
   failed.
2. Attach the exact-mode obligation to the occurrence, not to the artifact: `chmod`-terminated and
   rename-terminated lifetimes do not need it.
3. Keep the inherited-descriptor refusal, or observe the inherited descriptor set; both are sound,
   and the refusal is the cheaper choice for the current design.
4. Keep the umask out of the identity when the artifact mode is postconditioned, unless the command
   itself reads `umask(2)`; that is a process-state observation, not permission state.

The honest limit: 540 states and 18 sequences on one ext2/3 volume and one kernel, with ACLs,
capabilities, special bits, multiple credentials and concurrent mutation excluded. The result is
evidence about the *shape* of a minimal contract, not a proof for arbitrary programs. The next
step, after PR #79 is independently approved, is to test the pass-through rule on the corrected
binary with the P0 harness; that test is blocked here by instruction and was not run.

## 9. Artifact manifest

See `ARTIFACTS.json` for sizes and BLAKE3/SHA-256 digests. Contents:

| Path | Role |
| --- | --- |
| `PROTOCOL.md` | preregistered protocol, budgets, hypotheses, decision rule |
| `MODEL.md` | state space, transitions, contract definitions, Propositions 1–5 |
| `PRIOR_ART.md` | Riker (ATC'22, read), PR #79, P0 audit, and the distinctions |
| `REPORT.md` | this report |
| `model/perm_model.py` | enumerator, contracts, ablations, stability, minimisation |
| `model/native_probe.py` | fixed 40-run kernel fidelity sample |
| `evidence/model_evidence.json` | all contract, ablation, dimension, control, session measurements |
| `evidence/witnesses.json` | counterexamples, including minimised pairs |
| `evidence/native_sample.json` | every native run and its model prediction |

Reproduce with:

```bash
python3 research/tj-r001/model/perm_model.py --out research/tj-r001/evidence
python3 research/tj-r001/model/native_probe.py --out research/tj-r001/evidence
```
