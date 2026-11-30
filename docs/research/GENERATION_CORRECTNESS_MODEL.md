# Correctness model for generation-bound reuse

This document states what must be true for generation-bound reuse to be *correct*, what each
candidate mechanism does and does not establish, and where the argument stops being an argument and
starts being an assumption. It is a model, not a proof: nothing here is machine-checked.

Companion documents: [`GENERATION_BOUND_EXECUTION_SPEC.md`](GENERATION_BOUND_EXECUTION_SPEC.md)
(semantics), [`IMMUTABLE_GENERATIONS_PRIOR_ART.md`](IMMUTABLE_GENERATIONS_PRIOR_ART.md) (prior art),
[`GENERATION_FEASIBILITY_REPORT.md`](GENERATION_FEASIBILITY_REPORT.md) (measurements).

---

## 1. The claim to be established

For a command `C`, a generation `G`, and an observation function `Obs`:

> **G-claim.** If `G` is intact, `C` is executed with `G` as its view of the workspace, and `C`
> writes nothing inside `G`, then the exposed observation equals `Obs(C, S_G)`, where `S_G` is the
> filesystem state that `G` describes.

The G-claim is *not* the interesting part: it is close to a tautology once "executed with `G` as its
view" is defined. The research interest is in the four premises, each of which can fail independently:

| premise | what must be true | how it fails |
| --- | --- | --- |
| **P1 Intactness** | the bytes read from `G` are the bytes `G`'s digest names | corruption, partial construction, an in-place write through an alias |
| **P2 Isolation** | no process can modify `G` while `C` (or the replay) executes | hard links, writable generation, shared inode, output written inside `G` |
| **P3 Completeness** | everything `C` reads is either in `G` or part of identity | an undeclared read, a new path, a directory entry that appeared |
| **P4 Fidelity** | `G` reproduces every observed property of the original state | metadata, aliasing, symlink target, absence of a path |

A candidate that satisfies P1–P4 for a command produces the same observation as executing that
command against `G` natively. A candidate that fails any premise must **refuse**, not approximate.

## 2. Obligations

Each obligation is a testable property. "Enforced" means the mechanism makes violation impossible;
"checked" means violation is detected before exposure; "assumed" means the design relies on a
condition it cannot observe.

| id | obligation | correct handling | failure if ignored |
| --- | --- | --- | --- |
| O1 | file content | content-addressed object, re-hashed or kernel-verified before use | stale or corrupted bytes replayed |
| O2 | file metadata (mode, size, mtime, atime) | recorded in the manifest and reproduced by construction | guards keyed on metadata disagree with the generation |
| O3 | directory entries | record the sorted entry set, not just the files that were opened | a new file in an enumerated directory is invisible, or a removed one |
| O4 | negative dependencies (`ENOENT`) | record the absence explicitly; a later appearance invalidates identity | a file appearing later satisfies a record that assumed it absent |
| O5 | symbolic links | record the target string; resolve inside the generation only | an absolute target escapes the generation and reads the live tree |
| O6 | hard links | preserve inode aliasing within the generation, or refuse the observation | `st_nlink` and write-through-either-name are misrepresented |
| O7 | path resolution | the generation replaces the workspace root; no lexical rewriting | `..`, symlinks and bind mounts resolve to objects the trace never saw |
| O8 | executable and loader identity | part of identity, never generation content | "same command" is decided while running a different binary |
| O9 | environment identity | full environment in the key (as released) | a variable changes a branch and the record is wrongly reused |
| O10 | unexpected dependency | detect a read outside `G`, refuse the record | completeness silently violated |
| O11 | input/output overlap | detect a write into `G` and invalidate; or stage outputs outside | the generation is mutated by its own replay |
| O12 | interrupted construction | commit the manifest last / rename atomically; never adopt a partial tree | a half-built generation is used |
| O13 | cache corruption | re-hash the generation, or verify with fs-verity before use | corrupted content presented as verified |
| O14 | concurrent construction | build in a private name, publish by rename; verify before adopting | two builders observe each other's partial state |
| O15 | coherent state | the generation must match *one* manifest, and construction must not capture a mixture | a state that never existed is treated as an input |
| O16 | unsupported observations | refuse (xattrs, ACLs, device nodes, escaping symlinks, `st_nlink` relations that cannot be preserved) | an approximation is presented as immutability |

O15 is the obligation the naive design fails, and it is the one this initiative measures.

## 3. Candidates

Six candidates were evaluated. The letters follow the research brief.

### A. Private content-addressed copies

Materialise `D` into `<store>/<merkle-digest>/` with `copy`, clear write bits, record a manifest.

* P1: checked — re-hash against the manifest (O13).
* P2: **partial**. Clearing write bits is advisory; the owner can restore them (O2/O11 need
  detection, not prevention). An external writer cannot reach the copy, so P2 holds against *other*
  processes, which is the threat model here.
* P3: relies on the trace's discovery and the classifier's fail-closed rule (O10).
* P4: complete only for what the manifest records; unsupported metadata must be refused (O16).
* O15: **fails under a racing writer** — copying is not atomic. Verify-and-retry detects a torn
  tree, but cannot bound the retry count under continuous mutation.

Verdict from the measurements: correct in every interleaving once built, but construction is the
weak point, and it costs a full copy.

### A′. Hard links into the generation

Same layout, but entries are `link(2)`ed rather than copied.

* P2: **fails**. The generation shares the live inode: an in-place write to the live file changes the
  generation. A rename-replacement of the live file does *not* (the inode survives under the
  generation's name), which is why the measured result is mixed rather than uniformly bad.
* Cheap — and therefore a tempting optimisation that must be rejected on correctness grounds.

### B. Copy-on-write snapshots / reflink

`FICLONE` a file into the generation, or snapshot a subvolume.

* P2: **enforced by the filesystem** for content: "if a file write should occur to a shared region,
  the filesystem must ensure that the changes remain private to the file being written"
  ([ioctl_clone(2)](https://man7.org/linux/man-pages/man2/ficlonerange.2const.html)).
* P1: **not** checked — COW gives isolation, not integrity. Silent corruption is invisible.
* O15: coherent by construction, because the snapshot is atomic with respect to concurrent writes.
* Availability: measured, not assumed. On this host both the workspace ext4 and the overlay
  scratch filesystem refuse `FICLONE` (`EOPNOTSUPP`), so the candidate is *unavailable* here.

### C. fs-verity-backed immutable content

Copy, then `FS_IOC_ENABLE_VERITY`.

* P1: **enforced by the kernel** — reads are verified against a Merkle tree, mmap mismatches raise
  `SIGBUS`, `read` returns `EIO`, and the file cannot be opened for writing afterwards
  ([fs-verity docs](https://docs.kernel.org/filesystems/fsverity.html)).
* P2: enforced for content; metadata and the path remain mutable, so O2/O5/O6 are unchanged.
* Enablement requires no writable fd or writable mmap to exist (`ETXTBSY`), so the copy is
  mandatory: verity cannot be enabled on a live, writable input in place.
* Availability: measured here as **unavailable** — `EOPNOTSUPP` on ext4 without the `verity`
  feature, `ENOTTY` on overlay. Recorded with errno rather than assumed.

### D. Merkle-addressed dependency closures without materialisation

Re-hash the live dependency set; reuse when the Merkle root matches.

* P1: checked at validation time.
* P2: **absent**. Validation finishes, then the cached output is exposed; a writer in between wins.
  This is exactly the released live-workspace race, reproduced in the suite (45/45 stale).
* O15: cannot be coherent — there is no constructed state, only a sequence of reads from a live tree
  that a writer may change between them.

### E. Incremental construction with structural sharing

Like A, but entries whose digest already exists in a previous generation are shared.

* P1–P4: identical to A for newly copied entries; shared entries are read-only copies from an earlier
  generation, so they are as immutable as that generation is.
* O15: same torn-construction exposure as A, plus a new obligation: a shared entry must never come
  from a generation that is itself mutable (which rules out sharing from A′).
* Benefit: construction cost proportional to *changed* bytes, not to input size.

### F. Hybrid: metadata and namespace manifests plus generation storage

Record the filesystem *namespace* (entries, types, aliases, absence, symlink targets) as a separate,
small object from file content, and reference content-addressed blobs.

* This is the only candidate that can satisfy O3–O6 and O16 honestly: the namespace object is where
  directory-entry sets, negative dependencies and hard-link groups live.
* It does not by itself fix O15; construction still copies (or snapshots) content, and a raced
  namespace scan can describe a state that never existed.
* It is also the cheapest to validate: verify the namespace object and the blobs actually referenced.

## 4. Candidate matrix

| obligation | A copy | A′ hardlink | B reflink | C verity | D manifest | E incremental | F hybrid |
| --- | --- | --- | --- | --- | --- | --- | --- |
| O1 content | checked | shared (unchecked) | isolated, unchecked | **enforced** | checked | checked | checked |
| O2 metadata | recorded | live inode | recorded | recorded | live | recorded | recorded |
| O3 directory entries | if recorded | if recorded | if recorded | if recorded | live | if recorded | **explicit** |
| O4 negative deps | if recorded | if recorded | if recorded | if recorded | live | if recorded | **explicit** |
| O5 symlinks | inside root only | inside root only | inside root only | inside root only | live | inside root only | **explicit** |
| O6 hard links | preserve or refuse | preserved *by sharing live inode* | preserve or refuse | preserve or refuse | live | preserve or refuse | **explicit** |
| O10 unexpected read | classifier | classifier | classifier | classifier | classifier | classifier | classifier |
| O11 write into generation | detect | **fails** | detect | **enforced** (write fails) | n/a | detect | detect |
| O12 interrupted build | rename/manifest last | rename/manifest last | atomic | rename/manifest last | n/a | rename/manifest last | rename/manifest last |
| O13 corruption | re-hash | re-hash | **not detected** | **enforced** | re-hash | re-hash | re-hash |
| O14 concurrent build | private name + rename | same | atomic | same | n/a | same | same |
| O15 coherent capture | **fails under writer** (measured) | fails | **enforced** if snapshot | fails | n/a | fails | fails unless snapshot |
| O16 unsupported | refuse | refuse | refuse | refuse | refuse | refuse | refuse |
| availability here | yes | yes | **no** | **no** | yes | yes | yes (metadata only) |

Bold entries are the ones that change the correctness argument rather than the cost.

## 5. What "the generation is a coherent state" means

A generation is coherent if its materialised objects and its manifest describe one state `S`. Three
distinct properties are often conflated:

1. **Internal consistency** — every file in the generation matches its recorded digest. A torn
   generation from copying two writer states is internally consistent: it is a real tree, just one
   that never existed.
2. **Correspondence with a writer state** — the generation equals one of the states the writer
   actually produced. This is what the coherence experiment measures, and it cannot be established by
   hashing the generation alone: it requires knowing the set of states the writer could produce.
3. **Atomicity of capture** — no writer can interleave with construction. Only a filesystem snapshot
   (B) or an external freeze provides this.

Verify-and-retry gives (1) and, probabilistically, (2): under a continuous writer it may never
terminate, and the measurement shows exactly that. It never gives (3).

Therefore a copy-based generation may be described as *"a generation that was verified consistent"*,
never as *"a snapshot of the workspace"*.

## 6. The completeness problem cannot be solved by the generation

P3 (completeness) is a property of *discovery*, not of storage. A command that reads a path outside
`D` at execution time is reading a different world; no materialisation strategy can fix that. The
only sound responses are:

* detect the read (the trace sees it) and refuse the record — this is the released fail-closed rule;
* or make the generation the complete view (a mount namespace, a container root), which turns the
  problem into "the environment is declared", i.e. Nix/Bazel's assumption, not an arbitrary command's.

A generation is therefore always relative to a trace. It is not a hermetic sandbox.

## 7. What would falsify the model

The model predicts:

* **H1**: generation-bound reuse against candidate A produces zero incorrect observations across
  adversarial interleavings — *provided* the generation was verified before use.
* **H2**: the live-workspace contract produces incorrect (stale) observations whenever a writer
  mutates an input after the guard pass.
* **H3**: A′ (hard links) produces incorrect observations for in-place writes but not for
  rename-replacement.
* **H4**: copy-based construction can capture an incoherent state under a racing writer.

All four are measured in [`GENERATION_FEASIBILITY_REPORT.md`](GENERATION_FEASIBILITY_REPORT.md). A
single counterexample to H1 in the recorded suite would falsify the model's central claim; zero
counterexamples in a finite suite does not prove it.

## 8. Deliberate limits of this model

* It assumes the kernel's `open`/`read`/`stat` semantics and does not model `io_uring`, `mmap` of
  writable shared file mappings, or device-level reordering. Those remain `UNKNOWN` under the
  released classifier.
* It assumes the generation store is not writable by an adversary who wishes to forge a generation;
  a forged manifest with valid digests would pass verification, exactly as a forged cache record
  passes the released CAS check.
* It says nothing about whether the *dependency set* is the right one for the user's intent; it only
  says the observation is the one native execution against `G` would produce.
* It is not a security boundary. A hostile command inside a generation can still do everything the
  released sandbox permits.
