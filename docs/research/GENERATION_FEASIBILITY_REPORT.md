# Generation-bound execution: feasibility report

Research phase: **immutable generations, experiment 1**. Branch `research/immutable-generations`.
Baseline: published `v0.3.0-beta.1` (`9f07f7b`). Nothing here is merged into `main`, and no
production behaviour changed.

Companion documents: [`GENERATION_BOUND_EXECUTION_SPEC.md`](GENERATION_BOUND_EXECUTION_SPEC.md),
[`IMMUTABLE_GENERATIONS_PRIOR_ART.md`](IMMUTABLE_GENERATIONS_PRIOR_ART.md),
[`GENERATION_CORRECTNESS_MODEL.md`](GENERATION_CORRECTNESS_MODEL.md).
All tables are generated: [`generated/`](generated/).

Reproduce with `sh benchmarks/research/generations/run_all.sh <path-to-tracejit>`.
Raw evidence: `benchmarks/results/generations/`.

---

## 1. Hypothesis and falsification, stated before measurement

| id | hypothesis | falsified if |
| --- | --- | --- |
| **H1** | Reuse bound to a verified immutable generation of the automatically discovered dependency set produces no incorrect observation in any adversarial interleaving. | one interleaving exposes an observation that differs from native execution against that generation |
| **H2** | The released live-workspace contract still produces stale observations when a writer mutates an input after the guard pass. | the suite cannot reproduce the documented residual race |
| **H3** | A hard-linked generation is unsafe for in-place writes but survives rename-replacement. | it is unsafe for rename-replacement, or safe for in-place writes |
| **H4** | Copy-based generation construction can capture a state that never existed under a racing writer. | every constructed generation equals one of the writer's states |
| **H5** | Generation-bound reuse is within 15 % of existing guarded reuse on the hit path (the acceptance target). | the generation hit path costs more than 1.15× guarded reuse |

H1–H4 are correctness claims. H5 is the economic acceptance target from the research brief and is
reported as a target, not a guarantee.

## 2. Method

**Baseline.** The published artifact was downloaded, its three digests checked against the published
`SHA256SUMS`, installed in a clean directory, and `tracejit doctor` recorded (Linux x86_64, Landlock
ABI 8, `allocator-entropy-v1` audited). The published binary — not a working-tree build — is the
`live` arm, so the comparison is against what users actually have.

**Workload.** A new deterministic C program (`workload.c`) walks one input tree and writes a digest
report: file content, mode, size, mtime, directory entries, symlink targets, and names. It is
classified `GUARDED` under `--contract allocator-entropy-v1` and reused by the published binary.

**Discovery.** `tracejit explain --json` reports `identity.input_dependencies`, including the
`ENOENT`-style entries and the symlink/hard-link members of the tree. The harness materialises
exactly that list; nothing is declared by hand.

**Arms.** `live` (published guarded reuse), `generation_copy` (candidate A), `generation_link`
(candidate A′, hard links), `manifest_only` (candidate D, re-hash then replay).

**Boundaries.** `before_validation` uses the product's own mutation hook;
`after_validation` blocks the product between the surviving guard pass and output application with
the documented `TRACEJIT_TEST_RESTORE_PAUSE_PATH` + `_MARKER` handshake (a marker file, not a sleep)
and mutates during the pause; `during_run` and `during_construction` race an uncooperative writer.

**Oracle.** For a generation arm the contract is the generation's content *at exposure*, measured by
executing the workload natively against that generation. For a live arm the contract is the live
state at invocation. A hit whose observation differs from its contract is a failure. `stale_bytes`
means: a hit, whose bytes equal the pre-mutation state, exposed while the contract says otherwise.

**Environment.** One host, kernel `7.0.0-38-generic`, Intel Xeon E-2388G, workspace on ext4,
scratch on overlayfs. Single operator, no independent reproduction (that is proposal 5 in
`../RESEARCH_PROPOSALS.md`, still unclaimed).

## 3. Baseline: the published artifact and the residual race

The three published digests matched `SHA256SUMS`, and the installed binary reports
`tracejit 0.3.0-beta.1`. Re-running the committed Phase AE harness against the *published* binary
(`benchmarks/results/generations/baseline_toctou.json`) reproduced the documented boundary exactly:
a mutation injected after the surviving guard pass yields `Reused` with
`undetected_stale_bytes: true`, while mutations before validation and during hashing were detected
(8/8 concurrent-writer trials deoptimised).

So the baseline is not merely "documented"; it is reproduced from the released artifact.

## 4. What the host can actually enforce

Full matrix: [`generated/GENERATION_CAPABILITY_TABLES.md`](generated/GENERATION_CAPABILITY_TABLES.md).
The decisive rows:

| mechanism | available here | consequence |
| --- | --- | --- |
| private copy + cleared write bits | yes | isolates content from other processes; immutability is **advisory** (owner can restore write bits) |
| hard link into the generation | yes | **not immutable**: an in-place write to the live file is visible in the generation |
| reflink (`FICLONE`) | **no** — `EOPNOTSUPP` on both ext4 and overlay | candidate B could not be exercised on this host |
| fs-verity | **no** — `EOPNOTSUPP` (ext4 without `verity`), `ENOTTY` (overlay) | candidate C could not be exercised |
| unprivileged user namespace + read-only bind | **yes** | contradicts the v0.3.0 note that namespace freeze was "blocked by capability" on this class of host |
| overlayfs in a user namespace | **no** (both default and `userxattr`) | not usable as a freeze mechanism here |
| `chattr +i` | **no** — `EPERM` | not usable unprivileged |

The isolation probe confirms the mechanism-level claim empirically: after an external in-place
write, truncate, and rename-replace of the live file, the copied generation's content is unchanged;
the hard-linked generation's content changes for the in-place write and truncate, and is unchanged
for rename-replace (the inode survives under the generation's name).

The read-only-bind result matters for the wider programme: it means an unprivileged mount namespace
*is* available in this environment, so "no complete userspace freeze is possible" is too strong a
statement for this host. A read-only bind still does not stop a writer holding another mount of the
same superblock, which is why it is not a correctness fix by itself — but it is a usable component.

## 5. Adversarial results

Full tables: [`generated/GENERATION_ADVERSARIAL_TABLES.md`](generated/GENERATION_ADVERSARIAL_TABLES.md).
**222 completed interleavings** (11 mutation classes × 4 arms × 5 repetitions, plus hook cases), 0
errors. Mutation classes: same-size rewrite, same-mtime rewrite, atomic replace, rename swap,
unlink, directory mutation, symlink replacement, hard-link modification, write through an existing
writable descriptor, concurrent writers, interrupted construction.

| arm / boundary | cases | hits | stale bytes | correct under contract |
| --- | --- | --- | --- | --- |
| live / after validation | 45 | 45 | **45** | 0 |
| manifest_only / after validation | 45 | 45 | **44** | 0 |
| generation_copy / after validation | 45 | 45 | **0** | **45** |
| generation_copy / during construction | 5 | 5 | 0 | 5 |
| generation_copy / during run | 5 | 5 | 0 | 5 |
| generation_link / after validation | 45 | 45 | **20** | 25 |
| live / before validation (hook) | 2 | 0 | 0 | 2 (deoptimised) |

Findings:

* **H2 confirmed, and stronger than expected.** Every single post-validation interleaving of the live
  arm served stale bytes, for every mutation class that changes an observed byte. The residual race
  is not a rare window; on this workload it is the normal outcome of that interleaving.
* **H1 supported for the copy candidate.** 55/55 generation-bound cases matched native execution
  against the generation, including the cases where a writer raced construction or the run. Zero
  stale bytes under the generation contract.
* **H3 confirmed with a precise shape.** The hard-link arm failed for exactly the mutation classes
  that write through the shared inode (in-place rewrite, hard-link write, write through a writable
  descriptor, truncate) and passed for the ones that replace the directory entry (atomic replace,
  rename swap). This is the measured basis for rejecting hard-linked generations even though they
  are the cheapest to build.
* **Manifest-only is not a mitigation.** Re-hashing the live tree and then replaying has the same
  window as the released guards; it produced stale bytes in 44/45 post-validation cases.

The one manifest case that did not record `stale_bytes` is an artifact of the classification rule
(observed bytes equalled the contract coincidentally), not a success; the decision was still a hit
with a completed validation.

## 6. Coherence: construction is the weak point

A writer alternated two complete, self-consistent states of a three-file tree while generations were
built by copying. A generation is coherent if its content equals one of those two states.

| protocol | attempts | coherent | torn (matches neither state) |
| --- | --- | --- | --- |
| control, no writer | 1 | 1 | 0 |
| copy, no verification | 30 | 9 | **21** |
| copy, re-hash and rebuild (≤ 8 attempts) | 30 | 28 | **2** |

**H4 confirmed.** Copy-based construction captured a state that never existed in 21 of 30 attempts.
Re-hashing the materialised tree and rebuilding reduced that to 2 of 30, at the cost of 51 retries
across 30 generations, and it cannot bound the retry count under a continuous writer: the two
remaining failures exhausted the retry budget. Verify-and-retry detects torn construction; it does
not make capture atomic.

This is the result that changes the architecture question. A copy-based generation is *not* a
snapshot, and claiming otherwise would be false even though every individual file is intact.

## 7. Economics

Full tables: [`generated/GENERATION_ECONOMICS_TABLES.md`](generated/GENERATION_ECONOMICS_TABLES.md).
Medians over recorded repetitions; every generation cost (hot-hash lookup, construction, replay,
publication) is inside the timer. Sizes 1, 10, 100 and 1000 MiB; storage is unique bytes by inode.

The shape of the result is negative for the generation candidates, with one partial exception that
does not rescue them:

* **Generation-bound reuse loses to native execution at almost every measured size.** Warm hit cost
  relative to native execution: copy 5.12× (1 MiB), 2.50× (10 MiB), 1.17× (100 MiB), 1.11×
  (1 GiB); hard-link 6.83×, 1.94×, 1.27×, 1.39×; incremental 4.71×, 1.75×, **0.95×**, 1.19×. The
  single case where a generation arm is faster than native (incremental at 100 MiB) repays only
  after 12 invocations.
* **The 15 % acceptance target (H5) is missed by a wide margin.** Against the released guarded reuse
  the best generation arm costs 4.6× at 100 MiB (incremental 202 ms vs live 44 ms) and 4.5× at
  1 GiB (copy 2255 ms vs live 504 ms). Nothing is within 1.15×. The warm hit path must re-hash the
  live dependency set to *find* the generation, then verify the generation, then replay — strictly
  more work than the released single guard pass, and that is the whole explanation.
* **Storage amplification is structural.** Copy and incremental generations hold 2.00× the input
  bytes. The hard-link arm shows 1.00× only because it shares the live inode — i.e. it saves space
  by giving up the immutability it was supposed to provide. Structural sharing does not reduce
  amplification here because the store retains the previous generation.
* **`manifest_only` is the cheapest arm** and the fastest warm path at every size (0.36×–0.62× of
  native, break-even 2–3), but §5 shows it is exactly as unsafe as the live contract — cheap and
  wrong is not a candidate.
* **Guarded reuse still wins where reuse pays**: 0.67× at 10 MiB, 0.20× at 100 MiB, 0.25× at 1 GiB,
  break-even 2.

A 1 GiB case needs roughly three times the input in scratch space at once; a first attempt with two
repetitions at that size exhausted this host's 9.8 GiB scratch filesystem (`ENOSPC`). The recorded
run therefore uses one repetition at 1000 MiB. That is a limitation of the environment, not of the
design, and it is why the largest size carries the least statistical weight.

## 8. Is any candidate worth advancing?

Against the acceptance criteria in the research brief:

| criterion | A copy | A′ hardlink | D manifest | E incremental |
| --- | --- | --- | --- | --- |
| enforceable immutability under stated assumptions | **partly** (process isolation, advisory mode) | no | no | partly |
| no incorrect generation-bound hits | **yes** (55/55) | **no** (20 stale) | no | yes (same as A) |
| preserves fail-closed classification | yes | yes | yes | yes |
| meaningful advantage over snapshot / full-copy baselines | **no** (5.7× guarded reuse at 100 MiB) | no | n/a | no (4.6× guarded reuse) |
| manageable storage amplification | 2.00× | 1.00× (by sharing the mutable inode) | ~0 | 2.00× |
| independently reproducible | not yet | not yet | not yet | not yet |

**No candidate meets the bar on this host.** A is correct but uneconomical; A′ is cheap and
incorrect; D is cheap and incorrect; E does not change A's economics enough to matter; B and C could
not be exercised at all because the filesystems here refuse reflink and fs-verity.

The honest conclusion is not "generation-bound reuse does not work". It is narrower and more useful:

> On a filesystem without snapshots or verified immutable files, a generation store has to copy;
> copying is neither atomic nor cheap; and the resulting hit path loses to the existing guarded
> reuse by 4.5–5.7× at the sizes where reuse pays. The architecture only becomes interesting with a
> snapshot or verity backend, and neither is available in this environment.

## 9. Threats to validity

* **One host, one filesystem pair** (ext4 workspace, overlay scratch). Reflink, fs-verity, overlayfs
  in a user namespace and `chattr +i` are all unavailable here, so three of six candidates were
  measured only as capability failures.
* **One workload shape**: a tree walker over three small files. Directory-heavy, mmap-heavy and
  multi-output commands were not exercised.
* **Timing noise**: medians over 2–5 repetitions, no bootstrap CI in this report, and the largest
  size has one repetition. The direction of the economic result is large enough to survive the
  noise; the exact ratios are not precise.
* **The oracle is native execution of the same compiled workload**, not an independent model of the
  command's semantics.
* **Zero failures in 222 interleavings is not a proof.** It is evidence for H1, in the same sense
  the repository's other fault-injection experiments are evidence, and no more.
* **The published binary is the baseline arm**, which means the live arm benefits from any
  optimisation in the release; the comparison is deliberately unfavourable to the prototype.

## 10. What would change the conclusion

1. **A snapshot backend.** On btrfs, XFS with reflink, or an ext4 filesystem with the `verity`
   feature, candidates B and C become measurable. If reflink construction is O(changed bytes) and
   coherent by construction, the economics could invert at large sizes; that is a hypothesis, not a
   prediction.
2. **A namespace manifest (candidate F).** Directory-entry sets, negative dependencies and hard-link
   groups are not expressible in the current manifest shape without care. F is the design that could
   carry them, and it was not built here.
3. **A cheaper generation lookup.** The current warm path hashes the live tree to find the
   generation and then verifies the generation. A kernel-verified digest (fs-verity) would remove the
   second cost; nothing removes the first without a change to how the workspace is written.

## 11. Proposed next experiment

**F+B on a snapshot-capable host, with the same adversarial suite.**

* Hypothesis: on a filesystem with `FICLONE` (or btrfs subvolume snapshots), constructing a
  generation is O(changed bytes), no interleaving produces a torn generation, and the warm hit path
  is within 15 % of guarded reuse at 100 MiB and above.
* Method: unchanged harness, `--strategy reflink`, plus a namespace-manifest arm that records
  directory entry sets, negative dependencies and hard-link groups explicitly.
* Falsified if: any torn generation is observed, any incorrect observation appears under the
  generation contract, or the 15 % target is missed at every size.
* Acceptance: 0 torn, 0 incorrect, and ≤ 1.15× guarded-reuse hit cost at ≥ 100 MiB, on a host whose
  filesystem is recorded.

That experiment is the only one that can distinguish "the idea is uneconomical" from "this host
cannot express the idea".

## 12. Deliverables produced by this phase

| deliverable | path |
| --- | --- |
| execution semantics | [`GENERATION_BOUND_EXECUTION_SPEC.md`](GENERATION_BOUND_EXECUTION_SPEC.md) |
| prior art and licence review | [`IMMUTABLE_GENERATIONS_PRIOR_ART.md`](IMMUTABLE_GENERATIONS_PRIOR_ART.md) |
| correctness model and candidate matrix | [`GENERATION_CORRECTNESS_MODEL.md`](GENERATION_CORRECTNESS_MODEL.md) |
| this report | `GENERATION_FEASIBILITY_REPORT.md` |
| adversarial harness | `benchmarks/research/generations/adversarial_suite.py` |
| capability and isolation probes | `benchmarks/research/generations/capabilities.py` |
| economics harness | `benchmarks/research/generations/economics.py` |
| raw evidence | `benchmarks/results/generations/*.json` |
| candidate comparison matrix | [`GENERATION_CORRECTNESS_MODEL.md` §4](GENERATION_CORRECTNESS_MODEL.md) and [`generated/GENERATION_CAPABILITY_TABLES.md`](generated/GENERATION_CAPABILITY_TABLES.md) |
| progress summary | [`GENERATION_RESEARCH_SUMMARY.md`](GENERATION_RESEARCH_SUMMARY.md) |
| next experiment | §11 above |
