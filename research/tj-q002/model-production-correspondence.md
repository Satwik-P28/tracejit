# TJ-Q002: model-to-production correspondence (Phase A, frozen before measurement)

This document fixes the correspondence between TJ-R001's bounded model and the production
implementation **before** any production measurement. It is committed with `PROTOCOL.md` and
`protocol.json`. Nothing here is derived from a TraceJIT run.

## 1. The two objects being related

The model state is the revision-4 tuple

```
s = (parent_mode, umask, dest, tree, descriptor)
descriptor = (slot1, slot2, ofd),  ofd ∈ {None, (access ∈ {ro, rw}, bound ∈ {true, false})}
```

with `parent_mode ∈ {0755, 0775, 0555}`, `umask ∈ {0000, 0022, 0077}`,
`dest ∈ {absent, 0600, 0644, 0664, 0666, 0755, 0444}`, `tree ∈ {parent, fork_same, fork_new}` and
slots in `{absent, closed, open}`. The model observation of a sequence is
`(events, final presence, final mode)`, where an event is `(return, errno-name, mode)` and the mode
is non-null only for `stat`.

The production object is a TraceJIT record of one command execution, its guards, and the decision
made on a later invocation: `Executed` (miss), `Deoptimized`, `Ineligible`/refused, or `Reused` with a
replayed observation. The production observation is stdout, stderr, exit status and the output
pre-state/restored state, not the model's event list.

## 2. Correspondence of the state

| Model dimension | Instantiated as | Observed by TraceJIT while recording | Used as the target pre-state at reuse | Corresponds to the model how |
| --- | --- | --- | --- | --- |
| `parent_mode` | mode of the destination's parent directory, owned by the caller | the parent's identity and the access outcome of each effect; the exact mode only if the implementation reads it | the parent's state in the same workspace, re-established exactly before the decision run | same object; the model asks only for owner write+search, so a mode pair with equal owner access is model-equivalent |
| `umask` | `os.umask` value inherited by the traced process from the launcher | the initial-umask observation when a creation occurs, per the merged contract | the launcher's mask before the decision run | same object; a mask pair that cannot change an observed mode is model-equivalent |
| `dest` | absent, or a regular file with the declared mode (content `payload`, owner = caller) | destination pre-state: presence, type, mode, ownership, link count, and the recorded identity for outputs | re-established exactly, then recorded as the target pre-state | same object; `0444` is the write-denied case, `0755` and `0666` are initial values no modelled transition produces |
| `tree` | the traced command's own process tree: no child (`parent`), child with the inherited mask (`fork_same`), child that sets `077` (`fork_new`) | process count and child effects; with no child nothing about the tree is observed | the same command, so the same tree behaviour | same object; the tree is **latent** when the sequence has no `child_create`, and it is **encoded in the command** when it has one |
| `slot1`, `slot2` | file descriptors 3 and 4 of the traced process | inherited descriptors, their validity and the descriptor-flag queries the command makes | the same two numbers re-established before the decision run | same object; validity belongs to the slot |
| `ofd.access` | `O_RDONLY` (`ro`) or `O_WRONLY` (`rw`) at the `open` that creates the description | the access mode of the recorded descriptor query | same numbers and access | same object; access belongs to the description, not the number |
| `ofd.bound` | `bound`: fd names the inode of `dest`. `orphan`: `dest` was unlinked and re-created, so fd names an unlinked inode | `fstat`/`stat` identity of the descriptor and the path; inode binding where the implementation records it | same construction | same object; binding is separate from slot validity |

`dest` content is fixed at `payload` for every instantiation, so a content difference can never be
mistaken for a permission difference. Ownership is the caller's uid and gid. No ACL, no capability,
no special bit, one volume, one credential — the model's declared fixed fields.

## 3. Correspondence of the observation

| Model layer | Production layer | Relation |
| --- | --- | --- |
| **Intermediate operation observation** — `(return, errno-name, stat mode)` per primitive | the fixture prints the same event list as deterministic stdout; TraceJIT records stdout | the model observation is embedded in the production observation, so a replayed stdout can be compared with a fresh native stdout event by event |
| **Final artifact state** — presence and mode | the destination file's state after the command, recorded as an output | directly comparable |
| **Extended observation** — inapplicability (`⊥`) | the command itself, which fails or does not apply (only `child_create` in a `parent` tree) | a sequence that is inapplicable to the source state is not used as a conformance pair: it has no faithful command. Such a pair is `correspondence_unestablished`, never a pass |
| **Native observation** | a fresh execution of the **same fixture** from the independently rebuilt target pre-state, in a separate workspace | the oracle. A previous cached execution is never substituted |
| **Cached observation** | the bytes and files a `Reused` decision delivers | compared with the fresh native oracle on stdout, stderr, exit status, output presence, content and mode |

The fixture exposes `return` and `errno` through stdout because the production observable does not
otherwise contain them. This is an observation channel, not a change to the operation: the fixture
performs the modelled syscall with the modelled arguments and prints what the kernel returned.

## 4. What the correspondence does **not** assume

- A dimension that is invisible to the production observation is **not** treated as verified by
  production. A parent-mode pair with equal owner access is model-equivalent; if production reuses it,
  the study records that the mode was not separately observed, and makes no claim that it was.
- The model's `stat` mode is part of the fixture's stdout. That makes it observable to the
  comparison; it does not make TraceJIT verify the inode metadata of an input it never reads.
- The model abstraction of "one open file description" is instantiated with a real `dup2` of one
  description to slots 3 and 4. Two independent descriptions are outside the model and are not
  instantiated.
- The model has no timestamps, content, ACLs, capabilities or multiple credentials. A production
  guard that refuses on one of those dimensions is a **stronger production requirement**, not a
  model-to-production disagreement.
- The quantifier of the model is over 4,266 states × 39 sequences. This study executes at most 96
  pairs and claims nothing about the remaining matrix.

## 5. Pair justification rule (frozen)

A pair `(source, target, sequence)` is executable only when all of the following hold; if any fails
the pair is recorded as `correspondence_unestablished` and is not counted as a conformance result.

1. The model state is in the revision-4 enumeration and the sequence is one of the 39 declared
   sequences, applied without a probe.
2. The source and target states are instantiated exactly: parent mode, inherited umask, destination
   presence and mode, and (when the sequence names a slot) slots 3 and 4 with the declared access and
   binding, verified by `stat`/`fstat` identity before the run.
3. The command identity is identical for the source and target runs: same fixture path and argv, same
   working directory, same environment, same stdin (`/dev/null`), same inherited descriptor set.
   The workspace is mutated in place to the target state; the oracle is rebuilt in a separate
   directory and its observation is compared without any stored execution.
4. The sequence applies to both states (`observe` is not `⊥`), so the extended observation has a
   value on both sides.
5. The model observation of the source is what the fixture printed when the source ran; the model
   observation of the target is what the fixture printed in the fresh oracle.

## 6. Axis assignment

- **Model agreement** is decided only from the native oracle against the model prediction; production
  plays no part.
- **Production decision** is read from the record's run summary (`kind`, `cache_decision`) and its
  reason string; it is never inferred from whether stdout happened to match.
- **Correctness** is decided by comparing the delivered observation with the fresh oracle, then
  classified by whether the model says the pair is equivalent **on that sequence**. A refusal of a
  model-equivalent pair is conservative, not incorrect. A hit whose observation differs from the
  fresh oracle is a supported-contract incorrect hit and fails the study.
