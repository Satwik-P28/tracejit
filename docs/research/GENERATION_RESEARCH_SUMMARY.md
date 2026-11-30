# Research progress: generation-bound execution reuse

Public summary of the first experiment on branch `research/immutable-generations`.
Baseline: published `v0.3.0-beta.1`. **Nothing from this branch is merged into `main`, and no new
release has been published.** The released beta is unchanged.

Reproduce everything: `sh benchmarks/research/generations/run_all.sh <path-to-tracejit>`.
Raw evidence: `benchmarks/results/generations/`. Generated tables: `docs/research/generated/`.

---

## The question

TraceJIT reuses a command only after re-checking the dependencies a previous execution observed.
The check happens once, immediately before cached bytes are exposed. If a writer changes an input
*after* that check, the cached bytes are stale — a residual race the released version documents and
this experiment reproduced from the published binary.

This initiative asked whether binding reuse to an **immutable generation** of the automatically
discovered dependency set can replace "check then replay" with "replay a state that cannot change",
and what that costs.

## What was done

1. Verified the published artifact (three digests matched the published `SHA256SUMS`, `doctor`
   reports Landlock ABI 8, `allocator-entropy-v1` audited) and **reproduced the stale hit with the
   published binary**, not a working-tree build.
2. Wrote a semantics specification, a prior-art and licence review, and a correctness model with an
   obligation-by-obligation candidate matrix.
3. Built a harness that discovers dependencies through `tracejit explain --json`, materialises them
   under six storage strategies, and drives writers at every boundary of the reuse protocol.
4. Ran **222 adversarial interleavings**, a construction-coherence experiment against a racing
   writer, capability probes on the actual host, and an economics sweep at 1/10/100/1000 MiB.

## What was found

**The residual race is not rare.** In 45 of 45 post-validation interleavings, the live-workspace arm
served bytes computed from a state the workspace no longer had.

**A verified copy generation is correct under its own contract** — 55 of 55 interleavings matched
native execution against the generation, including runs raced during construction — **but it is not
a snapshot.** Copying a live tree while a writer alternates between two consistent states produced a
state that never existed in 21 of 30 attempts. Re-hashing the materialised tree and rebuilding cut
that to 2 of 30 at the cost of 51 retries, and it cannot bound the retries under a continuous writer.

**Hard links are not a cheap shortcut.** A hard-linked generation is safe against rename-replacement
and unsafe against in-place writes, because it shares the live inode: 20 of 45 post-validation
interleavings served stale bytes. It reports 1.00× storage amplification precisely because it is
sharing the mutable object.

**The economics are negative on this host.** Generation-bound reuse costs 4.5–5.7× the released
guarded reuse at 100 MiB and 1 GiB; the best case (incremental construction at 100 MiB) is 0.95× of
native but still 4.6× guarded reuse and repays only after 12 invocations. The 15 % acceptance target
is missed everywhere. The reason is structural: finding the generation requires re-hashing the live
dependency set, and verifying it requires hashing the generation, which is more work than one guard
pass.

**The host cannot express the strong variants.** reflink (`FICLONE`) and fs-verity both fail on both
filesystems here (`EOPNOTSUPP` / `ENOTTY`); overlayfs in a user namespace fails with and without
`userxattr`; `chattr +i` is `EPERM`. Unprivileged user namespaces and read-only bind mounts **do**
work, which corrects the earlier claim that a namespace freeze was blocked by capability on this
class of host — though a read-only bind still does not stop a writer holding another mount.

## What this does not show

* It does not show that generation-bound reuse is unsound. It shows that a copy-based store on a
  filesystem without snapshots is correct-but-uneconomical, and that its construction is not atomic.
* Zero failures in 222 interleavings is evidence, not proof.
* One host, one filesystem pair, one workload shape, one operator, 2–5 repetitions per arm. No
  independent reproduction yet.

## What is next

The next experiment is a snapshot-backed hybrid: a btrfs/XFS-reflink or fs-verity-capable host, a
generation store that records directory-entry sets, negative dependencies and hard-link groups
explicitly (candidate F), and the same adversarial suite. It is falsified by a single torn generation
or a single incorrect observation, and its economic acceptance criterion is ≤ 1.15× guarded reuse at
100 MiB and above. It is described in
[`GENERATION_FEASIBILITY_REPORT.md` §11](GENERATION_FEASIBILITY_REPORT.md).

## Prior art, stated plainly

Generation-bound reuse of automatically discovered dependencies is **not a new mechanism**.
ClearCase `clearmake` did it for VCS element versions in the 1990s; Google's content-addressed
filesystem disclosure, BuildXL's observed-access fingerprints and MSBuildCache cover the modern
automatic-discovery form; Nix, Bazel/REAPI and Buildbarn define the content-addressed generation.
What is missing from the literature is a consistency model for generations over an arbitrary mutable
directory — torn construction, negative dependencies, entry sets, hard-link aliasing — and a measured
torn rate. See [`IMMUTABLE_GENERATIONS_PRIOR_ART.md`](IMMUTABLE_GENERATIONS_PRIOR_ART.md).

## Documents

| document | content |
| --- | --- |
| [`GENERATION_BOUND_EXECUTION_SPEC.md`](GENERATION_BOUND_EXECUTION_SPEC.md) | execution semantics, boundaries, refusals |
| [`IMMUTABLE_GENERATIONS_PRIOR_ART.md`](IMMUTABLE_GENERATIONS_PRIOR_ART.md) | prior art, licences, novelty verdict |
| [`GENERATION_CORRECTNESS_MODEL.md`](GENERATION_CORRECTNESS_MODEL.md) | obligations and candidate matrix |
| [`GENERATION_FEASIBILITY_REPORT.md`](GENERATION_FEASIBILITY_REPORT.md) | method, results, threats, decision, next experiment |
| [`generated/`](generated/) | every table, generated from the raw JSON |
| `benchmarks/research/generations/` | harness, probes, workload, one-command runner |
| `benchmarks/results/generations/` | raw evidence |
