# TJ-Q002: representability audit of the 39 modeled sequences (Phase B)

This audit classifies all **39** declared TJ-R001 sequences before any test case is chosen. The probe
`chmod644_fchmod600_1` is outside the declared alphabet (`Σ`) and is not audited as a conformance
sequence; it is the separating witness from TJ-R001 §7 and is used only as a witness pair.

Source: `research/tj-r001/model/perm_model.py` revision `4.0.0-post-review-3`
(`8578173f…`), `research/tj-r001/MODEL.md` §2–§4, the correspondence in
`model-production-correspondence.md`, and the merged production source at `1fb2545`.
Counts in `representability.json` are computed with `perm_model.observe` over all 4,266 states.

## 1. Classification rule (fixed before measurement)

| Rule | Consequence |
| --- | --- |
| A **path-only** sequence (no `write_fd`, `fchmod_fd`, `close_fd`) is instantiated on a state whose slots are all absent or closed, so no descriptor is inherited. The command is constant and the state is built outside the traced command. | `faithfully_representable_potentially_reusable` |
| A sequence that **names a descriptor slot** needs descriptors 3 and 4 inherited for any faithful state with an open slot. The merged contract refuses reuse for every inherited descriptor above stderr, before candidate lookup (`crates/tracejit-core/src/lib.rs:396-406`; test `crates/tracejit-cli/tests/linux_integration.rs:4796 inherited_descriptor_beyond_stdin_is_never_reused`). | `faithfully_representable_conservatively_refused` |
| `child_create666` is representable with a forking fixture. The child mask is part of the program, so `fork_same` and `fork_new` are different command identities: a cross-tree pair can only be a miss, not a conformance reuse. Same-state pairs only. | `faithfully_representable_potentially_reusable` |
| A creation under a `0555` parent that fails with `EACCES` is still representable: the fixture observes and prints the failure. | no exclusion |
| A sequence needs an unavailable native privilege | **none**: the model has one unprivileged credential, owner uid = gid = directory owner, and no sequence performs `chown`, mount, ACL or capability work |
| `environment_dependent` | **none**. It is not used as a dustbin. The only environment properties are the kernel and the one `ext4` volume, which are recorded but do not make a sequence unavailable |
| `not_representable` | **none at sequence level**. The one not-representable object is a *pair*: a cross-tree `child_create666` pair, because the command identity would change |

A conservative refusal is a valid observation, not a positive reuse demonstration. The 19 potentially
reusable sequences are candidates only; the chosen pairs are frozen separately in
`pair-manifest.json`.

## 2. Summary

| Classification | Count |
| --- | --- |
| `faithfully_representable_potentially_reusable` | **19** (13 single-operation path sequences + 6 path-only multi-operation sequences) |
| `faithfully_representable_conservatively_refused` | **20** (6 single-slot sequences + 14 sequences with descriptor operations) |
| `environment_dependent` | 0 |
| `not_representable` | 0 |
| Total | **39** |

| Question | Answer |
| --- | --- |
| Sequences needing inherited descriptors 3/4 | **20** (every sequence that names a slot) |
| Sequences needing a child | **1** (`child_create666`) |
| Sequences needing an unavailable privilege | **0** |
| Sequences whose initial state and result are independently checkable | **39 of 39** (`stat`/`fstat` for the state; fixture stdout event list + destination mode for the result) |
| Sequences with a read-only observation | 3 (`open_w`, `open_r`, `stat`) |
| Total applicable instantiations audited | 166,374 model evaluations are not claimed; the audit counts applicability only |

## 3. Per-family table

| Operation family | Sequences | Classification |
| --- | --- | --- |
| `creation` (`create`) | 8 | path-only ones reusable; those combined with a slot refused |
| `creation_exclusive` (`create_excl`) | 1 | reusable |
| `creation_truncating` (`create_trunc`) | 2 | reusable |
| `open` (`open_w`, `open_r`) | 3 | reusable |
| `stat` | 9 | reusable |
| `chmod` | 5 | reusable |
| `unlink` | 5 | reusable |
| `rename` (`rename_over`) | 2 | reusable |
| `fork_child` (`child_create`) | 1 | reusable for same-state pairs only |
| `descriptor_write` (`write_fd`) | 11 | conservatively refused (inherited descriptors) |
| `descriptor_fchmod` (`fchmod_fd`) | 7 | conservatively refused (inherited descriptors) |
| `descriptor_close` (`close_fd`) | 10 | conservatively refused (inherited descriptors) |

Facets `descriptor_lifetime` and `duplicated_description` occur only inside the 20 refused sequences;
they are recorded per sequence in `representability.json`.

## 4. The 19 potentially reusable sequences

`create666`, `create664`, `create600`, `create_excl666`, `create_trunc666`, `open_w`, `open_r`,
`stat`, `chmod600`, `chmod644`, `unlink`, `rename_over666`, `child_create666` (same-state only),
`create666_chmod600`, `stat_chmod600`, `create666_stat`, `chmod600_create_trunc666`,
`rename_over666_stat`, `create666_open_w`.

Each applies to all 4,266 states except `child_create666`, which applies to 2,844 (the two forked
trees). Instantiation must use a state with no open slot; an open-slot state would introduce an
inherited descriptor and the merged contract would refuse it.

## 5. The 20 conservatively refused sequences

`write_fd1`, `write_fd2`, `fchmod_fd600_1`, `fchmod_fd600_2`, `close_fd1`, `close_fd2`,
`unlink_write_fd1`, `unlink_write_fd2`, `unlink_fchmod600_stat_1`, `unlink_fchmod600_stat_2`,
`close_fd1_write_fd1`, `close_fd1_write_fd2`, `close_fd2_write_fd1`, `close_fd1_create666`,
`close_fd2_create666`, `close_fd1_close_fd2_write_fd2`, `close_fd1_close_fd1_write_fd1`,
`close_fd1_fchmod600_stat2`, `write_fd1_fchmod600_stat1`, `write_fd2_fchmod600_stat2`.

A faithful state with an open slot needs the description on descriptors 3 and 4, and the merged
contract refuses the whole invocation when any non-CLOEXEC descriptor above stderr survives
(`crates/tracejit-core/src/lib.rs:396-406`). The record is therefore not written and cannot be
replayed. For states whose slots are all absent or closed, the slot operation observes `EBADF` and no
descriptor is inherited; those instances are representable, but they are not used as positive
controls because they do not exercise the slot behaviour the sequence exists to test. The 14
multi-operation sequences additionally exercise slot lifetime and one duplicated description
(`dup2` of one description to both slots), which the production contract does not model.

The descriptor-identity guard tests (`crates/tracejit-guards/src/lib.rs:2437`, `:2456`) are recorded
as supporting locations: a record without a recorded identity refuses, and an access check replays
only for the recorded identity. They are not the reason for this classification; the inherited
descriptor refusal is.

## 6. What this audit does not say

It does not say that a refusal is unnecessary, that the guard could be removed, or that the model's
equivalence implies production reuse. It says which sequences can be instantiated faithfully and what
the production contract does with them. The 20 refusals are a production restriction that the bounded
model does not contain, and they are reported as such, not as model-to-production disagreement.
