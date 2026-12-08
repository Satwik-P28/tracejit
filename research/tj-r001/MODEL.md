# TJ-R001: bounded operational model of permission state

This is the model `model/perm_model.py` executes. It is deliberately small, explicit and
executable: every rule below is a line of Python, and every claim about it in `REPORT.md` is
computed, not asserted.

## 1. Why a model at all

PR #79 and the P0 audit both reason about permission soundness as a **field list**: "guard the
destination's exact mode, the parent context, the umask, the credential". A field list cannot answer
the reviewer's question, because a field list gives no way to say that a field is *redundant*.
Minimality is a property of an equivalence relation: a contract is a function `κ` from states to
keys, and it is sound when `κ(s) = κ(s')` implies equal observations for every operation sequence
in scope. Minimality is then the standard coarsest-sound-quotient question, and redundancy becomes
a witness of two states in different `κ` classes with equal observations.

That reframing is the nontrivial distinction this study establishes against PR #79 and against the
build-system prior art (see `PRIOR_ART.md`).

## 2. State space

### 2.1 External state

A bounded state is a tuple

```
s = (pm, um, dest, tree, fd)
```

| Field | Domain | Meaning |
| --- | --- | --- |
| `pm` | `0755`, `0775`, `0555` | mode of the destination's parent directory, owned by the caller |
| `um` | `0000`, `0022`, `0077` | file-creation mask inherited by the traced process |
| `dest` | absent, `0600`, `0644`, `0664`, `0755` | destination path: no entry, or a regular file with that mode |
| `tree` | `parent`, `fork_same`, `fork_new` | invocation forks no child; forks a child with the inherited mask; forks a child that sets `077` |
| `fd` | `none`, `inh`, `inh_dup`, `inh_closed` | no inherited descriptor on the destination; one inherited; one inherited and duplicated; one inherited then closed before use |

Fixed: caller uid = gid = directory owner uid = destination owner uid, no capabilities, one
`ext2/3` volume, no ACL, no special bits. `fd != none` with `dest = absent` is not a reachable
state (a descriptor needs an inode), leaving **351** states out of 720.

### 2.2 Derivation

`can_dir(pm)` is `(pm >> 6) & 3 == 3`: the caller owns the directory, so only its owner write and
search bits decide create/unlink/rename. `can_write(m) = m & 0200`, `can_read(m) = m & 0400`.
Creation mode is `literal & ~um & 0777`. These are the kernel's own rules for a single-credential,
no-capability, non-sticky case.

### 2.3 Operations and sequences

Primitives (each returns a new state and an event `(ret, errno, token)`):

| Primitive | Rule |
| --- | --- |
| `create(l)` | `EACCES` if `!can_dir`; absent → mode `l & ~um`; present → mode unchanged (no `O_TRUNC`) |
| `create_trunc(l)` | `EACCES` if `!can_dir`; absent → mode `l & ~um`; present → mode unchanged, content truncated |
| `create_excl(l)` | `EACCES` if `!can_dir`; present → `EEXIST`; absent → mode `l & ~um` |
| `open_w` / `open_r` | `ENOENT` if absent; else `EACCES` unless `can_write` / `can_read` |
| `stat` | `ENOENT` if absent; else the mode is reported as an observation |
| `chmod(m)` | `ENOENT` if absent; else mode becomes `m` (caller owns the file) |
| `unlink` | `EACCES` if `!can_dir`; `ENOENT` if absent; else absent |
| `rename_over(l)` | `EACCES` if `!can_dir`; else the destination becomes a new inode of mode `l & ~um` |
| `fchmod_fd(m)` / `write_fd` | `EBADF` unless `fd ∈ {inh, inh_dup}` and present; else success |
| `close_fd` | `fd → none` |
| `child_create(l)` | inapplicable when `tree = parent`; else as `create` with `um` replaced by `077` when `tree = fork_new` |

The **observation** of a sequence is
`(events, final existence, final mode)`: the permitted native observation, restricted to the
permission-relevant part. Content, timing and stderr are out of scope by §2 of the protocol.

The 26 sequences are fixed: `create(0666)`, `create(0664)`, `open_w`, `create_trunc(0666)`,
`chmod(0600)`, `unlink`, `rename_over(0666)`, `stat`, `open_r`, `create_excl(0666)`,
`create→chmod(0600)`, `create→stat`, `unlink→create`, `rename→chmod`, `chmod→create_trunc`,
`create→open_r`, `unlink→write_fd`, `write_fd→fchmod_fd(0600)`, `close_fd→create`,
`child_create(0666)`, `create→rename_over`, `chmod→unlink`, `create_excl→stat`,
`chmod→rename_over`, `open_w→unlink`, `child_create→chmod(0600)`.

## 3. Contracts

A contract is `κ : S → K`. Soundness on the bounded alphabet:

```
sound(κ)  ⟺  ∀ s, s' ∈ S.  κ(s) = κ(s')  ⟹  ∀ σ ∈ Σ.  O(s, σ) = O(s', σ)
```

Stability (what a *session* of successive invocations needs, because the successor state is the
next invocation's pre-state):

```
stable(κ) ⟺  ∀ s, s'. κ(s) = κ(s') ⟹ ∀ a ∈ Σ₁. κ(δ(s,a)) = κ(δ(s',a))
```

`Kstar_bounded` is the signature quotient `s ↦ (O(s,σ))_{σ∈Σ}`. `Kstar_stable` is the fixed point
of splitting `Kstar_bounded` classes whose successors are not in one class.

**Proposition 1 (soundness of stable sound contracts).** If `κ` is sound and stable, then for any
finite sequence of invocations `σ₁, …, σₙ` of commands whose observation contracts are `κ`,
`κ(s₁) = κ(s₂)` implies equality of the concatenated observations.

*Proof.* Induction on `n`. For `n = 1` it is soundness. For the step, stability gives
`κ(δ(s₁,σ₁)) = κ(δ(s₂,σ₁))` and soundness gives equal observations at step 1; the induction
hypothesis applies to the successor states. ∎

**Proposition 2 (existence and coarseness).** On a finite `S`, the coarsest stable sound contract
exists and is unique; it is the greatest fixed point of "sound and closed under `δ`".

*Proof.* The discrete partition is stable and sound. Refinements of a stable sound partition form a
lattice under intersection of classes; the join of two stable sound partitions is stable (a
`δ`-image of a joined class is contained in the join of the images) and sound (its classes are
unions of classes of a sound partition with equal observations). The join of all stable sound
partitions is therefore the coarsest one, and it is unique. ∎

**Proposition 3 (flat contracts are sound but not minimal).** Let `κ_full` be the full-state
contract and `κ*` the coarsest stable sound contract. If some external dimension is unobservable
for some state, then `κ*` is strictly coarser than `κ_full`, so `κ_full` refuses reuse that `κ*`
admits.

*Proof.* A dimension whose two values yield equal observations for every sequence produces a
non-singleton `κ*` class, while `κ_full` keeps those states apart. ∎

**Proposition 4 (no universally necessary class).** For each dimension `d`, if there exists a
sequence `σ` and a pair differing only in `d` with equal observations on `σ`, then `d` is not
necessary for every command, so a contract that always guards `d` is not minimal. The corollary is
the **obligation-locality rule**: necessity must be decided per (lifetime, operation), not per
program and not per field list.

**Proposition 5 (pass-through rule for the destination mode).** The destination's exact mode is a
necessary observation for a sequence iff the final mode of that lifetime is *inherited* from the
pre-state. If the sequence overwrites or re-derives the mode (`create` on an absent path,
`rename_over`, `chmod`), the exact pre-state mode never reaches an observation and can be replaced
by the recorded final mode as a postcondition. If the sequence truncates or opens an existing file
without changing its mode, the pre-state mode is the final mode and must be guarded exactly.

*Proof.* If the mode is inherited, two pre-states differing in mode yield different final modes
(and, for `open_w`/`open_r`, different access outcomes); so the dimension is necessary. If the mode
is overwritten, every observation of the mode is a function of the recorded creation or `chmod`
argument, not of the pre-state. The only remaining channel is an access decision, which depends on
the pre-state mode only through `can_write`/`can_read`, a strictly coarser observation than the
mode itself. ∎

Proposition 5 is the practical content of the study: it converts "guard the exact destination mode"
into a **conditional** obligation with a decidable predicate (is this lifetime's final mode
inherited?), and it says what to observe instead (`can_write`, `can_read`, or the recorded final
mode).

## 4. What the model cannot decide

- **Credential necessity.** The state space holds one credential. `κ*` therefore cannot contain a
  witness for or against `CredentialDomain`; its necessity is inherited from the assumption "stable
  credentials" and from the excluded ownership-change case. The correct statement is conditional,
  not universal, and `REPORT.md` says so.
- **ACL, capability and inode-flag reasoning**, special-bit clearing, multiple filesystems,
  `O_TMPFILE`, `renameat2` exchange: not modelled, therefore no claim.
- **Content and timestamp observations.** A model that ignored content would not be a correctness
  model for a real cache; content and timestamps are covered by other guards, and the permission
  contract is claimed only for the observation subset it models.
- **Exhaustiveness.** 351 states × 26 sequences is a bounded substrate. A soundness result on it
  is evidence about the contract shape, not a proof for arbitrary programs. The report states this
  as the study's main external-validity limit.
