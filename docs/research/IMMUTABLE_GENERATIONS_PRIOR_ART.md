# Prior art: immutable generations and generation-bound reuse

This document answers one question honestly: **has generation-bound reuse of automatically
discovered dependencies already been built, and what may be reused from the systems that come
closest?** It is written before the experiment was run, so that the result cannot be used to
retro-fit a novelty claim.

Primary sources were read for each system named below. Where a claim rests on a project's own
documentation the URL is given; where it rests on a paper, the paper is cited. Anything that could
not be verified is marked **unverified** and is not used to support a conclusion.

Status: research note for `research/immutable-generations`. It makes no claim about the released
`v0.3.0-beta.1` binary.

---

## 1. The question, stated precisely

"Generation-bound reuse" here means:

> A command's *automatically discovered* dependency set is materialised as an immutable,
> content-addressed generation; the cache record is bound to that generation; and replay is valid
> for that generation regardless of what happens to the live workspace afterwards.

Three separable ingredients:

1. **discovery** — the dependency set is observed, not declared;
2. **freezing** — the set is made immutable, not merely re-hashed;
3. **binding** — the cache key is the generation, not the live tree.

Systems exist for every pair of these. The question is whether any system has all three for an
*arbitrary unmodified command*, and what its consistency model is.

## 2. Systems that freeze inputs by copying or isolating them

### 2.1 Nix and Guix

Nix addresses a derivation by a hash of its inputs, and the resulting store path names the whole
input closure. The manual states the property directly: "store objects are immutable: once created,
they do not change nor can any store object they reference be changed"
([Nix store object](https://nix.dev/manual/nix/2.29/store/store-object)); the store path is the
truncated SHA-256 of a fingerprint over the derivation "modulo fixed output derivations", i.e. over
input hashes rather than input paths ([store path specification](https://releases.nixos.org/nix/nix-2.29.1/manual/protocols/store-path.html)).
A *generation* in NixOS/Guix is a different thing: an immutable symlink closure (a profile) that is
switched atomically and can be rolled back ([Nix profiles](https://nix.dev/manual/nix/2.36/package-management/profiles),
[Guix features](https://guix.gnu.org/manual/en/html_node/Features.html)).

What this gives: **freezing and binding for declared inputs**. The dependency set is written by the
derivation author; nothing is discovered by tracing. Guix states the immutability requirement
plainly — users must never modify the store ([The Store](https://guix.gnu.org/manual/en/html_node/The-Store.html)) —
which is a convention enforced by permissions, not a kernel guarantee.

### 2.2 Bazel, the Remote Execution API and Buildbarn

A Bazel action key is "the cache key of an action … computed based on action metadata"
([glossary](https://bazel.build/reference/glossary#action-key)); under REAPI the `Action` carries a
`command_digest` and an `input_root_digest`, where the latter is "the digest of the root `Directory`
for the input files", with every directory and blob present in the CAS
([remote_execution.proto](https://github.com/bazelbuild/remote-apis/blob/main/build/bazel/remote/execution/v2/remote_execution.proto)).
`Directory` nodes are canonically sorted, so equivalent trees hash identically. Buildbarn
materialises exactly that input root in a build directory, and its worker/runner split exists so
"build actions [cannot overwrite] input files" ([bb-remote-execution](https://github.com/buildbarn/bb-remote-execution)).

What this gives: **a Merkle-addressed generation of declared inputs**, materialised read-only. It is
the strongest existing model of generation-bound execution, and it is not automatic: the input root
is the action's declared inputs.

### 2.3 Firebuild

Firebuild is the closest *automatic* system. It intercepts processes and caches outputs of any
deterministic command; the cache entry records each input's "path, type, mode and hash" including
`NOTEXIST` entries, and lookup calls `pio_matches_fs` / `file_info_matches` against the live
filesystem ([`execed_process_cacher.cc`](https://raw.githubusercontent.com/firebuild/firebuild/master/src/firebuild/execed_process_cacher.cc)).
It also refuses to store an entry when a file changed *while the command ran*
(`fu->generation() != filename->generation()`). Directory listings are hashed as inputs; some
locations can be declared read-only.

What this gives: **automatic discovery plus re-hashing**, with a mid-flight change check. What it
does not do: materialise or freeze the inputs. The reuse path re-hashes the live tree, so it has the
same validate-then-replay window this repository measured.

### 2.4 Rattle

Rattle records, per command, the files read and written (via tracing) and reuses outputs when input
hashes are unchanged; dependencies are dynamic, not a maintained graph ("Rattle and other forward
build systems do not construct or use such a dependency graph", [Build Scripts with Perfect
Dependencies, §6.1](https://arxiv.org/html/2007.12737v1)). It detects read-write, write-write and
speculative-write-read hazards and discards traces from inconsistent builds, and it copies
**outputs** into its cache, not inputs.

What this gives: **hazard detection during discovery**, which is the paper-level treatment of the
problem this experiment measures at the filesystem level.

### 2.5 Microsoft BuildXL and MSBuildCache

BuildXL's sandbox reports file reads, absent-path probes and directory enumerations, and those
observations are folded into the cache fingerprint, with a two-phase lookup for dynamically
discovered inputs ([CoreConcepts](https://github.com/microsoft/BuildXL/blob/main/Documentation/Wiki/CoreConcepts.md)).
MSBuildCache states the boundary in its own documentation: "Inputs are expected to remain stable
during a build; hash reuse and observation validation **do not provide an atomic filesystem
snapshot**" ([fingerprinting.md](https://github.com/microsoft/MSBuildCache/blob/main/docs/fingerprinting.md)).

That sentence is the clearest published statement that the automatic-discovery systems lack exactly
the guarantee this research asks about.

## 3. Has generation-bound reuse already been implemented?

**Yes — in substance, for versioned files, since the 1990s.** The claim must be scoped accordingly.

### 3.1 ClearCase `clearmake` (the closest precedent)

In a ClearCase dynamic view, `clearmake` "audits" MVFS accesses to discover a target's dependencies
with no makefile entries, and records them with the *versions* in a Configuration Record. Build
avoidance then reuses a Derived Object from another view only when the detected dependency versions
match the current view's configuration
([automatic dependency detection](https://help.hcl-software.com/devops/code/clearcase/11.0.1/oxy_ex-1/com.ibm.rational.clearcase.books.cc_build_unix.doc/topics/t_build_concepts_tracking_mvfs_non-mvfs_auto_detect-mvfs.html),
[build avoidance](https://help.hcl-software.com/devops/code/clearcase/11.0.1/oxy_ex-1/com.ibm.rational.clearcase.books.cc_build_unix.doc/topics/t_build_concepts_build_avoidance.html)).

That is generation-bound reuse of automatically discovered dependencies. The differences that
remain are real but narrower than "nobody has done this":

* ClearCase binds to VCS element versions inside a view, not to a content-addressed generation of an
  arbitrary working directory;
* view-private (unversioned) files are second-class, whereas a TraceJIT generation would be defined
  by a trace over a plain directory;
* Clearcase snapshot views explicitly disable build auditing/avoidance
  ([snapshot views](https://www.ibm.com/docs/en/clearcase/11.0.0?topic=administration-snapshot-views)),
  so the frozen-view and discovered-dependency modes are not combined there.

### 3.2 Google's content-addressed filesystem disclosure (2024)

A defensive publication describes a Merkle-tree CAS filesystem for builds in which all filesystem
interactions are recorded ("tapping") and replayed ("patching"), and a recorded step is reused only
if the full set of recorded input files matches by content hash, including undeclared ones
([Content-Addressed Filesystem for Fast Software Builds](https://www.tdcommons.org/cgi/viewcontent.cgi?article=8242&context=dpubs_series)).
This is a direct publication of the mechanism: content hashes play the role of generations, and the
dependency set is discovered.

### 3.3 Rewind / genrulify, and the "ca-tracing" proposal

Rewind records a Nix build in a deterministic VM, retaining the full filesystem state at every step,
then emits per-command rules whose inputs are the exact observed file versions
(["Build systems à la trace"](https://fzakaria.com/2026/11/18/build-systems-a-la-trace),
[rewindvm](https://github.com/fzakaria/rewindvm)). The `ca-tracing` proposal argues for
content-addressed reuse keyed on what a build actually read ([jade.fyi](https://jade.fyi/blog/build-systems-ca-tracing)).
Both are recent, public, and close to the idea.

### 3.4 ReproZip

ReproZip traces a run and packages exactly the files, binaries and environment it used, then
re-executes in a container with those files remapped
([USENIX TAPP'13](https://www.usenix.org/system/files/conference/tapp13/tapp13-final16.pdf)).
Automatic discovery plus execution against a frozen exact-input view — but with no cache and no
reuse keyed on a generation.

### 3.5 What is actually missing

Across these systems, this is the gap that survives a skeptical reading:

* **a stated consistency model** for a generation over an arbitrary mutable directory — including
  torn construction, negative dependencies, directory-entry sets, and hard-link aliasing;
* **abort/retry semantics** when a writer races construction (Rattle treats hazards as reasons to
  discard traces; nobody published a copy-based construction protocol with a measured torn rate);
* **a proof obligation** connecting "the generation is intact" to "the observation is the one native
  execution against that generation would produce", with the failure modes enumerated.

Those are model-level contributions, not mechanism-level ones. The mechanism — discovered inputs,
content-addressed generation, bound cache key — is prior art and must be cited as such.

## 4. Filesystem and kernel mechanisms

| mechanism | what it actually guarantees | enforced by | source |
| --- | --- | --- | --- |
| fs-verity | after `FS_IOC_ENABLE_VERITY` the file is made read-only and every read (including mmap) is verified against a Merkle tree; writes fail `EPERM`; metadata and the *path* remain mutable; enablement requires no writable fd or writable mmap to exist (`ETXTBSY`) | kernel (ext4/f2fs/btrfs) | [kernel docs](https://docs.kernel.org/filesystems/fsverity.html) |
| dm-verity | "this target is read-only"; every read verified to a root hash supplied at construction; `ignore_corruption` and `check_at_most_once` weaken it | kernel (device-mapper) | [kernel docs](https://docs.kernel.org/admin-guide/device-mapper/verity.html) |
| btrfs snapshot + `ro` | snapshot content is COW-isolated; the `ro` subvolume flag is kernel-checked but administratively reversible | kernel; reversible by an admin | [btrfs subvolumes](https://btrfs.readthedocs.io/en/latest/Subvolumes.html) |
| ZFS snapshot / clone | snapshot is read-only and atomic; clones are writable by design | kernel/DSL | [OpenZFS snapshots and clones](https://openzfs.github.io/openzfs-docs/Basic%20Concepts/Datasets/Snapshots%20and%20Clones.html) |
| reflink (`FICLONE`), btrfs/XFS/ZFS | "if a file write should occur to a shared region, the filesystem must ensure that the changes remain private to the file being written"; clones are atomic with respect to concurrent writes | kernel COW; no integrity check | [ioctl_clone(2)](https://man7.org/linux/man-pages/man2/ficlonerange.2const.html) |
| OverlayFS | **no immutability**: writes copy up; lower-layer changes while mounted are "not allowed" and behaviour is undefined; `verity=require` can check metacopy lower content | composition only | [overlayfs docs](https://docs.kernel.org/filesystems/overlayfs.html) |
| `chattr +i` | blocks writes, truncation, rename, unlink; clearable by a privileged process | kernel; administrative | [chattr(1)](https://man7.org/linux/man-pages/man1/chattr.1.html) |
| Vesta repository | immutable files and append-only names, enforced by the repository server over NFS, not by the host kernel | repository process | [SRC-RR-172](https://vesta.sourceforge.net/doc/pubs/src-rr-172/SRC-RR-172.pdf) |
| OSTree | content-addressed object store; immutability is a *requirement* because checkouts are hard links; verification via `fsck`/`pull` | convention + read-only mount | [libostree](https://ostreedev.github.io/ostree/repo/) |
| casync / desync | hash-named chunks; "hash-named chunks never change" is a naming convention verified at transfer/extract | convention | [casync](https://github.com/systemd/casync), [desync](https://github.com/folbricht/desync) |
| bees / ZFS dedup | space sharing only; no immutability | none | [btrfs dedup](https://btrfs.readthedocs.io/en/stable/Deduplication.html) |

Two facts follow and shape the experiment:

1. **Only fs-verity and dm-verity make content un-writable in a way the kernel enforces**; reflink
   and snapshots isolate by COW but do not detect corruption, and hard links isolate nothing.
2. **fs-verity requires exclusive read access at enablement** (`ETXTBSY` on any writable fd/mmap), so
   enabling it on a live workspace file is impossible while any writer holds it open; a copy is
   required first. That, plus filesystem support (`-O verity`), is why candidate C is measured as a
   capability before it is measured as a cost.

## 5. Consistency models

* **Snapshot isolation / MVCC** gives each transaction a consistent snapshot, with the well-known
  caveat that SI is not serializability (write skew)
  ([PostgreSQL MVCC](https://www.postgresql.org/docs/current/mvcc-intro.html),
  [Jepsen: snapshot isolation](https://jepsen.io/consistency/models/snapshot-isolation),
  [Analysing Snapshot Isolation](https://dl.acm.org/doi/10.1145/3152396)). No publication was found
  that applies SI *as the consistency model of a build or command cache*; the engineering systems in
  §3 achieve part of the effect without the vocabulary.
* **Self-adjusting computation** proves consistency of change propagation against from-scratch
  evaluation (Acar, [CMU-CS-05-129](http://ra.adm.cs.cmu.edu/anon/2005/CMU-CS-05-129.pdf);
  [Adapton, PLDI 2014](https://dl.acm.org/doi/10.1145/2666356.2594324)). This is the semantic
  template for "reuse is justified by version stamps on exactly what was read", at the level of
  in-process values rather than filesystem objects.
* **Salsa** implements that idea with a single revision counter and red-green validation
  ([algorithm](https://salsa-rs.github.io/salsa/reference/algorithm.html)). It has no notion of an
  external writer or a filesystem.

## 6. TOCTOU in build caches

* Bazel's issue tracker contains an acknowledged race in local caching when a file changes mid-action
  ([bazelbuild/bazel#3360](https://github.com/bazelbuild/bazel/issues/3360)).
* MSBuildCache documents the absence of an atomic snapshot (§2.5).
* Build systems theory names the problem: a running task may become obsolete due to concurrent
  modification of a dependency ([Build Systems à la Carte, §8.9](https://www.microsoft.com/en-us/research/wp-content/uploads/2020/04/build-systems-jfp.pdf));
  Licker found missing dependencies and races across 30 projects
  ([Licker](https://www.cl.cam.ac.uk/~acr31/pubs/licker-buildrules.pdf)); pluto formalises sound,
  optimal incremental builds with dynamic dependencies
  ([OOPSLA 2015](https://dl.acm.org/doi/10.1145/2858965.2814316)).

No academic paper dedicated to TOCTOU in content-addressed build caches was found; the evidence base
is issue trackers, tool documentation and build-system theory. That absence is itself a finding.

## 7. Licence compliance

No code was copied from any of these systems for this experiment; the harness in
`benchmarks/research/generations/` is original, and the workload is a new C program. The table
records licences for anyone who wants to reuse *code*, since mechanisms are not copyrightable but
implementations are.

| system | licence | consequence for reuse |
| --- | --- | --- |
| Nix | LGPL-2.1 ([repo](https://github.com/NixOS/nix)) | linking/deriving requires LGPL terms; independent reimplementation is unaffected |
| Bazel | Apache-2.0 ([LICENSE](https://github.com/bazelbuild/bazel/blob/master/LICENSE)) | compatible with this project's `Apache-2.0 OR MIT` with NOTICE obligations |
| Buildbarn | Apache-2.0 ([project metadata](https://sparkles-docs.pages.dev/research/monorepo-tooling/buildbarn)) | compatible with attribution |
| Rattle | BSD-3-Clause OR Apache-2.0 (`rattle.cabal`, `x-license`) | compatible with attribution |
| libostree | LGPL-2.1+ ([licensing](https://ostreedev.github.io/ostree)) | LGPL terms on the library |
| casync | LGPL-2.1+ ([LICENSE.LGPL2.1](https://github.com/systemd/casync/blob/main/LICENSE.LGPL2.1)) | LGPL terms |
| Firebuild | proprietary: "all rights reserved", free for personal use, commercial use of derivative works requires a licence ([LICENSE.md](https://raw.githubusercontent.com/firebuild/firebuild/master/LICENSE.md)) | **code must not be copied**; only published behaviour is referenced |
| fs-verity, dm-verity, Landlock | kernel GPL-2.0; the ioctl/UAPI surface is usable from userspace | system calls and UAPI constants only |

TraceJIT itself is `Apache-2.0 OR MIT` (`Cargo.toml`, `LICENSE-APACHE`, `LICENSE-MIT`), so any code
actually reused must be Apache-2.0/MIT-compatible; the LGPL systems can be linked only under LGPL
terms, and Firebuild cannot be reused at all.

## 8. Verdict

| question | answer |
| --- | --- |
| Is automatic discovery + content-addressed reuse novel? | **No.** Firebuild, BuildXL, MSBuildCache, Google's MTFS disclosure, Rewind and the `ca-tracing` proposal cover it. |
| Is generation/version-bound reuse of discovered dependencies novel? | **No as a mechanism.** ClearCase `clearmake` did it for VCS element versions; MTFS does it with content hashes. |
| Is a consistency model for generations over an arbitrary mutable directory published? | **Not found.** Torn construction, negative dependencies, directory-entry sets, hard-link aliasing and abort semantics are not treated together anywhere located. |
| Is the torn-construction rate of copy-based generation construction measured anywhere? | **Not found.** This is the experiment's most defensible contribution. |
| Can the mechanism be reused with licence compliance? | Yes for the permissive systems (Bazel, Buildbarn, Rattle), conditionally for LGPL (Nix, OSTree, casync), and **not** for Firebuild. |

The research question therefore changes shape. It is not "can we invent generation-bound reuse" —
that exists. It is: **what does it cost, what does it actually guarantee, and where does the
guarantee break when the generation is built by copying a live tree?**
