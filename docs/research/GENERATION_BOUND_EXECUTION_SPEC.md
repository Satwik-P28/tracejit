# Generation-bound execution: semantics specification

Status: research specification for the `research/immutable-generations` initiative. It describes a
*proposed* execution contract. **Nothing in this document is implemented in, or promised by, the
released `v0.3.0-beta.1` binary.** The released product executes only the live-workspace contract
described in [`../FINAL_CORRECTNESS_CONTRACT.md`](../FINAL_CORRECTNESS_CONTRACT.md).

The specification exists to make the research question falsifiable: if "generation-bound reuse" is
to mean anything, the state it is bound to, the moment it is bound, and the failures it still
permits must be stated before it is measured.

---

## 1. Two contracts, never equivalent

### 1.1 Live-workspace execution (`L`)

The released contract. A command runs against the workspace as it is. Reuse is guarded: every
recorded observation is re-checked once, immediately before cached bytes are exposed
([`../TOCTOU_CORRECTNESS_BOUNDARY.md`](../TOCTOU_CORRECTNESS_BOUNDARY.md)).

`L` is only well defined when the inputs do not change during the reuse window. The released
product states that as an operating assumption, not a guarantee, and the residual race is measured:
a mutation after the surviving guard pass yields a hit computed from the previous state.
Formally, `L` is a *best-effort* contract: the observation is the one a fresh execution from the
pre-state would have produced, provided no writer interleaves; otherwise the result is undefined
and, in the measured case, wrong.

### 1.2 Immutable-generation execution (`G`)

A command runs against a *generation*: a content-addressed, materialised set of exactly the
filesystem objects that a previous traced execution observed, plus the metadata the trace recorded.
The generation is fixed before the command runs and is never written by it.

`G` is a *conditional* contract with a precise meaning:

> If the generation materialises state `S` and the command is executed against it, the exposed
> observation must equal the observation of a native execution of the same command against `S`.

`S` need not be the current live workspace, and it need not ever have existed simultaneously in the
live workspace: a copy-based generation can capture a mixture of two writer states (§6). That is
why `G` must be stated as a property of the *generation*, not of "the workspace at some time".

`G` is **not** equivalent to `L`, and the difference is not a defect to be papered over:

| | `L` (live) | `G` (generation) |
| --- | --- | --- |
| what the result describes | the workspace at invocation time, provided nothing intervenes | the generation, always |
| behaviour under concurrent mutation | undefined; measured stale hit | defined; the generation cannot change |
| freshness | the caller sees current files | the caller may see bytes older than the live tree |
| cost | one guard pass | construction + validation + storage |
| failure mode | stale bytes presented as current | a successful result for an obsolete state, *labelled as such* |

A user who needs the second to behave like the first needs a freshness check *outside* the cache,
not a weaker generation.

## 2. Vocabulary

* **Observation** `Obs = (stdout, stderr, exit status, declared outputs with content and metadata)`.
  This is the released definition and it is not widened here.
* **Discovery** — the set `D` of filesystem objects a traced execution actually observed: content
  reads, metadata reads, directory enumerations, symlink resolutions, and negative lookups (a
  recorded `ENOENT`), plus the executable and loader inputs.
* **Generation** `Gen(S)` — a materialised tree containing exactly `D` at the same relative paths,
  with recorded metadata and the recorded alias structure, addressed by a Merkle digest over that
  description.
* **Generation-bound identity** — the cache key includes the generation digest, so a record made
  against one generation is never served for another.

## 3. Dependency discovery

Discovery is a *trace* of one execution, so it is necessarily incomplete: a path not read cannot
appear in `D`. Three consequences are part of the contract.

1. **Unexpected dependency.** If a later execution of the same identity reads a path outside `D`,
   the record is invalid. The implementation must detect this (the trace reports the new read) and
   refuse the record rather than replay it. The released classifier already fails closed on
   unmodelled effects; the generation design inherits this.
2. **Negative dependencies are first-class.** A recorded "this path did not exist" must be copied
   into the generation as an *absence*. A file appearing at that path in the live tree must not
   silently satisfy the record: the generation says absent, and the generation is what is executed.
3. **Directory enumeration is a dependency on a set, not on a list of files.** A generation must
   record the entry set (names and types) of every enumerated directory, and a change of that set
   must produce a different generation digest.

Discovery also fixes what a generation *cannot* include: values obtained from the clock, entropy,
process identity, the network, or any unmodelled syscall. Those are not filesystem state; a
generation says nothing about them, and the existing classification rules continue to apply
unchanged. A generation is not a determinism contract.

## 4. What a generation must contain

For every object in `D`:

| aspect | recorded | why it matters |
| --- | --- | --- |
| file content | digest over bytes | the primary observation |
| metadata | mode, size, mtime, atime as recorded, uid/gid where meaningful | guards are metadata-sensitive; restored outputs carry recorded mtimes |
| directory entries | the sorted entry set, with types | enumeration and negative lookups |
| symlinks | the target *string*, not the resolved file | path resolution is part of the observation |
| hard links | inode aliasing within the set (two paths, one inode) | a command can observe `st_nlink` or write through either name |
| absence | paths recorded as `ENOENT` | a negative dependency |
| executable and loader | content digest, outside the generation, in identity | "which binary ran" is not workspace state |

Not recorded, and therefore not protected: extended attributes, POSIX ACLs, SELinux labels,
file capabilities, mount options, and ownership where the builder cannot reproduce it. A candidate
that cannot represent one of these must **refuse** to build a generation for an observation that
depends on it, rather than silently approximate it.

## 5. Generation-bound cache identity

The key for a generation-bound record is

```
(exe digest, argv, cwd, environment, runtime identity, contract, generation digest)
```

`argv` and `cwd` still matter: the command may reference paths the trace never saw. The generation
digest is what makes the record bound: two invocations with identical `argv` but different
generations must not share a record, even if the live workspace happens to look the same.

Implementation note from this experiment: TraceJIT already includes `cwd` in identity, so executing
in a content-addressed directory (`<store>/<digest>/`) yields generation binding without changing
the product. That is a property of the prototype, not a design requirement; a production
implementation should put the digest in the key explicitly, because relying on a path is fragile.

## 6. Construction: the boundary the naive design gets wrong

Copying `D` from a live tree is **not atomic**. A writer that changes two files while they are being
copied can be captured halfway: file one from state `A`, file two from state `B`. The resulting
generation is internally consistent (every file exists with a plausible digest) but describes a
state that never existed. This is the generation analogue of a torn read, and it is measured in
[`GENERATION_FEASIBILITY_REPORT.md`](GENERATION_FEASIBILITY_REPORT.md).

Required behaviour:

* construction never publishes a partial generation: materialise into a temporary name and rename
  the completed tree into its digest path (or write the manifest, which is the commit record, last);
* a generation whose materialised content does not match its own manifest is **discarded and
  rebuilt**, never adopted;
* if a stable capture cannot be obtained within a bounded number of attempts, the invocation falls
  back to live execution — it does not invent a generation.

Two protocols are distinguishable and must not be conflated:

* **Verify-and-retry** (possible on any filesystem): re-hash the materialised tree against the
  manifest; if it differs, rebuild. It detects torn construction but cannot bound how often it
  happens under a continuous writer.
* **Snapshot construction** (filesystem-dependent): take a COW snapshot or an atomic reflink of the
  set. This is coherent by construction, but only where the filesystem provides it — and the
  measurement shows it is unavailable on the ext4 and overlay filesystems used here.

## 7. Validation and execution

Validation is a full re-hash of the generation against its manifest, or a kernel-verified read
(fs-verity) where available. It answers "is this generation intact", never "is it current"; the
latter question has no meaning for `G`.

Execution against the generation has one hard rule: **the command must not be able to write the
generation.** A read-only directory mode is advisory (the owner can restore write bits). A
hard-link generation is not immutable at all: it shares inodes with the live tree, so an in-place
write to the live file changes the generation under the executing command. The isolation matrix in
[`generated/GENERATION_CAPABILITY_TABLES.md`](generated/GENERATION_CAPABILITY_TABLES.md) measures
exactly this per mechanism.

If a command writes to a path that is part of `D`, the generation is invalidated by that write.
This is *input/output overlap*, and it must be detected (the generation digest no longer matches) or
prevented (copy-on-write output staging), not ignored.

## 8. Output publication

Outputs are staged outside the generation and published by atomic rename, exactly as the released
restore path does. The generation therefore never contains an output, and a published output cannot
be mistaken for an input of the next generation.

If an output path is also an input path of the same command, publication changes `D` for the next
invocation. That is correct — the next invocation discovers the new state — but it means the
generation must be rebuilt rather than reused, and the implementation must not paper over it.

## 9. Behaviour at every boundary

The contract is only as good as its behaviour at each moment a writer can interleave.

| boundary | live-workspace contract `L` | generation contract `G` |
| --- | --- | --- |
| during discovery | trace may mix states; the record is unsound unless the trace detects it | generation does not exist yet; discovery must be followed by construction, and the generation captures whatever state it captures |
| during construction | not applicable | **torn generation possible**; must be detected by verify-and-retry or prevented by a snapshot |
| between construction and validation | input mutates; guards catch it | generation already fixed; live mutation is irrelevant to `G` |
| during validation | guard pass may see a mixed state; a later mutation is invisible | validation is over the generation; a live writer cannot affect it |
| during execution | not applicable (the command is the execution) | the command runs against the generation; no live writer is visible |
| after validation, before exposure | **measured stale hit** (the released residual race) | no live dependency remains; the exposure is the generation's observation |
| during output publication | a concurrent writer can race the rename | outputs are staged and renamed; the generation is untouched |
| after publication | the workspace is the new state | the generation is unchanged; the next invocation may build a new one |

Rows 1 and 2 are where `G` pays for its guarantee: the guarantee is about the generation, and the
generation itself can be wrong if construction is not coherent.

## 10. Explicitly unsupported observations

A generation-bound implementation must refuse, not approximate, when the observation depends on:

* any file outside the workspace that the builder cannot reproduce (system libraries are identity,
  not generation content);
* an absolute symlink whose target escapes the generation root;
* mount points, device nodes, sockets, or FIFOs inside `D`;
* extended attributes, ACLs, SELinux labels, or file capabilities;
* `st_nlink` relationships that the materialisation strategy cannot preserve;
* a directory whose entry set cannot be captured atomically together with its children;
* anything the released classifier already refuses (`UNKNOWN`, `NONDETERMINISTIC`,
  `EMPIRICALLY_STABLE`).

Refusal is a correct outcome. A generation that approximates any of the above is a false claim of
immutability.

## 11. What this specification deliberately does not claim

* That generation-bound reuse makes results current with respect to a live workspace. It does not.
* That a generation is a point-in-time snapshot of the workspace. A copy-based generation is
  coherent-or-rejected, not time-travelling (§6).
* That immutability is enforceable without kernel or filesystem support. §7 and the capability
  matrix say exactly which mechanisms enforce it on which filesystem.
* That any of this is novel as a mechanism. See
  [`IMMUTABLE_GENERATIONS_PRIOR_ART.md`](IMMUTABLE_GENERATIONS_PRIOR_ART.md).
