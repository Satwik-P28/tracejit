# Open research proposals

Five experiments this project would like to see run, written so that someone who has not read the
code can start one. **Nothing here is implemented, scheduled or promised**, and none of it changes
what the current release does. Each proposal follows
[RESEARCH_GUIDELINES.md](RESEARCH_GUIDELINES.md): a hypothesis that could be false, prior art
including this repository's own negative results, one reproducible experiment, and acceptance
criteria decided before measurement.

To claim one, open a `research: <hypothesis>` issue with the
[research proposal template](https://github.com/Satwik-P28/tracejit/issues/new?template=research-proposal.yml),
work on a `research/<topic>` branch, and commit the raw evidence and a phase report even when the
answer is no. No proposal may relax a safety invariant: `UNKNOWN`, `NONDETERMINISTIC` and
`EMPIRICALLY_STABLE` never reuse, every guard passes before any cached byte is exposed, and `PROVEN`
requires seccomp and Landlock to be installed.

Baseline facts the proposals build on, all measured and recorded in this repository:

- Native eligibility is 2 of 49 attempted workloads (4.1 %); under `allocator-entropy-v1` it is 12
  of 49 (24.5 %) — [FINAL_RESEARCH_REPORT.md](FINAL_RESEARCH_REPORT.md).
- The validate-to-restore window is open: a writer that mutates an input after validation causes a
  stale hit — [TOCTOU_CORRECTNESS_BOUNDARY.md](TOCTOU_CORRECTNESS_BOUNDARY.md).
- A `GUARDED` hit costs ~11 ms plus ~6 ms of hashing; a warm `gzip -6` hit was measured at 6.9 ms
  of which 1.6 ms was the restore intent — [HIT_OVERHEAD_PROFILE.md](HIT_OVERHEAD_PROFILE.md).
- Admission is a pre-trace economic decision only; the measured 24-step session was
  `always` 1229 ms, `auto` 1285 ms, `never` 1663 ms, oracle 653 ms —
  [ECONOMIC_ADMISSION.md](ECONOMIC_ADMISSION.md).

---

## 1. Enforceably immutable execution inputs

**Hypothesis.** A per-execution input seal — a Landlock ruleset that denies writes to every path the
recorded execution read, plus a digest set revalidated at exposure time rather than a stat-based
one — serves zero stale hits across 200 adversarially interleaved mutations inside the
validate-to-restore window, at no more than 15 % additional hit-path cost.

**Falsified if.** Any one of the 200 interleavings produces a hit whose output bytes differ from a
native execution against the sealed inputs, or the added hit-path cost exceeds 15 % on the measured
`gzip -6` workload.

**Prior art.** Landlock ruleset scoping (ABI 1–8) and `openat2(RESOLVE_*)` restrict what the traced
process may do; neither restricts an unrelated writer that already holds a writable description.
`fanotify` and `inotify` are not linearizable with a read. rr and DetTrace attack determinism of the
traced process, not input immutability. Firebuild validates recorded inputs by content hash at reuse
(`docs/COMPETITIVE_EVIDENCE_AUDIT.md`), which narrows but does not close the same window. Nix and
Bazel rely on a declared, hash-addressed input closure — a stronger assumption than an arbitrary
command allows. Already rejected here, with the measurements, in
[TOCTOU_MITIGATION_STUDY.md](TOCTOU_MITIGATION_STUDY.md): read-only bind mounts, snapshotting the
input set, and cooperative locks. The surviving single validation pass and its measured failure are
in [PHASE_AE_REPORT.md](PHASE_AE_REPORT.md) and [TOCTOU_CORRECTNESS_BOUNDARY.md](TOCTOU_CORRECTNESS_BOUNDARY.md).

**Reproducible experiment.** One harness (`scripts/` or `benchmarks/`) that, for each of K input
fixtures, runs a writer against the destination at a named boundary of the restore protocol driven by
`TRACEJIT_TEST_RESTORE_PAUSE_MARKER` (marker handshake, never `sleep`), for N = 200 interleavings
across the window. Every reuse is oracle-checked against native execution in the same interleaving.
Overhead is measured as the median hit-path time with and without the seal on the same host, with
the environment recorded. Raw JSON to `benchmarks/results/<phase>/`.

**Acceptance criteria.** Adopt: 0 stale hits in 200 interleavings, ≤ 15 % median hit-path increase,
no workload reclassified, no new `UNKNOWN` class. Reject: any stale hit, or > 25 % cost. Inconclusive:
fewer than 200 interleavings obtained — reported as such.

**Safety invariant impact.** None. The seal can only refuse a hit more often; it never promotes a
reuse class.

## 2. Generalized runtime determinism

**Hypothesis.** A per-workload replay contract compiled from the nondeterminism actually observed —
rather than a per-libc-build contract — makes at least 8 additional workloads of the 49-workload
corpus reusable with zero oracle mismatches, raising eligible workloads from 12 of 49 (24.5 %) to at
least 20 of 49, without reclassifying any workload that is currently refused.

**Falsified if.** Any newly eligible workload produces an oracle mismatch in 200 samples, or
eligibility rises only by relaxing the classification of a `NONDETERMINISTIC` read.

**Prior art.** rr and DetTrace virtualise the clock and entropy for whole-process replay, at a cost
that changes the workload; Hermit does the same inside a container. Firebuild replays clock-dependent
commands by default (`ignore-time-queries`) and therefore serves output that a fresh execution would
not (`docs/FIREBUILD_CROSS_VERSION_RESULTS.md`). ccache exposes "sloppiness" switches that trade
exactness for hit rate. This repository's own negatives bound the design:
`allocator-entropy-v1` is audited for one glibc build (`2.39-0ubuntu8.12`) and is refused elsewhere
([PHASE_Z_REPORT.md](PHASE_Z_REPORT.md), [PHASE_Z_GLIBC_DIFF.md](PHASE_Z_GLIBC_DIFF.md));
`compiler-entropy` coverage is in [COMPILER_ENTROPY_INVESTIGATION.md](COMPILER_ENTROPY_INVESTIGATION.md);
the census refusals are enumerated in [FINAL_RESEARCH_REPORT.md](FINAL_RESEARCH_REPORT.md).

**Reproducible experiment.** Re-run the committed census harness over the same 49 workloads with the
candidate contract, one oracle comparison per sample, cold cache per workload, the audited host
recorded. Emit the per-workload class table to `benchmarks/results/<phase>/census.json`, and diff it
against the committed baseline table.

**Acceptance criteria.** Adopt: ≥ 8 net newly eligible workloads, 0 oracle mismatches in 200 samples,
0 workloads moved from `GUARDED` to a weaker class. Reject: any mismatch, or any reclassification.
Inconclusive: fewer than 200 samples per newly eligible workload.

**Safety invariant impact.** None permitted. New contracts may only supply values a program reads
through libc at construction time; they may not reclassify a syscall read as harmless.

## 3. Predictive economic admission

**Hypothesis.** A pre-trace admission model fitted on the committed 177-row evidence set predicts,
with at least 80 % accuracy at the break-even decision, whether a single invocation is a net win, and
`--admission auto` then reduces cumulative session time by at least 10 % versus `always` on the
held-out split.

**Falsified if.** Predictive accuracy at break-even is below 80 %, or `auto` is not at least 10 %
faster than `always` on the held-out mixed session.

**Prior art.** The measured 24-step session in [ECONOMIC_ADMISSION.md](ECONOMIC_ADMISSION.md) shows
`auto` currently losing to `always` (1285 ms vs 1229 ms) — the negative result this proposal has to
overturn. ccache uses size and compiler-flag heuristics to skip unprofitable entries; Firebuild
decides per process at trace time rather than before it. The break-even definition used here is
`ceil((C-H)/(D-H))` with a floor of 2 ([PHASE_AE_REPORT.md](PHASE_AE_REPORT.md)); admission is
specified as a pre-trace decision that can never promote a record or bypass a guard
([ECONOMIC_ADMISSION.md](ECONOMIC_ADMISSION.md)).

**Reproducible experiment.** Offline: fit on the `validation` split, evaluate on `heldout`, using
only committed rows ([benchmarks/results/](../benchmarks/results/)). Online: one mixed 24-step
session per policy (`always`, `auto`, `never`, oracle) with the same interleaving, reporting
cumulative time and per-invocation decisions. One command per policy, raw JSON committed.

**Acceptance criteria.** Adopt: ≥ 80 % heldout accuracy at break-even, ≥ 10 % cumulative-time
improvement versus `always`, no correctness metric changed. Reject: accuracy below 80 %, or an
improvement inside the bootstrap 95 % CI that includes 0. Inconclusive: the heldout split cannot
supply the planned sample size.

**Safety invariant impact.** None. Admission selects whether to look for a record; it cannot change a
classification, a guard or a stored record.

## 4. Scientific pipeline integration

**Hypothesis.** Wrapping one pinned pipeline step (for example a FASTA/FASTQ transformation in a
digest-pinned container with its tool versions fixed) in whole-command reuse produces byte-identical
outputs on 30 of 30 reruns and at least 30 % less wall time on a 2 GB input than re-running the step,
while a `make` dependency graph that lacks the file-level dependency re-runs unnecessarily.

**Falsified if.** Any rerun's output checksum differs from the fresh-execution oracle, or the wall-time
saving is below 10 % at the sampled scale.

**Prior art.** Nextflow, Snakemake and Cromwell cache by content-addressed task signatures — a
declared graph. Nix and Guix do the same for packages. Firebuild and ccache are used in build
pipelines with the same declared-input assumption. TraceJIT's contribution would be the opposite
direction: reuse where no graph is declared, which is exactly why its native eligibility is low and
its controlled contracts are libc-build specific — the container must therefore pin the audited glibc
(`2.39-0ubuntu8.12`). Scale results and their limits are in
[NON_COMPILER_WORKLOAD_STUDY.md](NON_COMPILER_WORKLOAD_STUDY.md) and
[ARTIFACT_BENCHMARKS.md](ARTIFACT_BENCHMARKS.md).

**Reproducible experiment.** One script in `benchmarks/`, one pinned container digest, one 2 GB
input with a published checksum, N = 30 reruns, each compared against a fresh native run in the same
container. Report per-rerun wall time, the decision kind, and the output checksum. Environment,
container digest and tool versions recorded in the phase document.

**Acceptance criteria.** Adopt for this pipeline: 30/30 checksums identical and ≥ 30 % wall-time
saving. Reject: any checksum difference, or < 10 % saving. Inconclusive: the input cannot be pinned.
A rejection is published as a phase report; it is not retried until it passes.

**Safety invariant impact.** None. The container narrows the environment; it does not relax a guard.

## 5. Independent benchmark reproduction

**Hypothesis.** An operator who has never worked on this repository reproduces the published
break-even table within ±10 % on comparable hardware using only
[EXTERNAL_BENCHMARK_REPRODUCTION.md](EXTERNAL_BENCHMARK_REPRODUCTION.md), and every deviation beyond
that band is explained by a recorded environment difference.

**Falsified if.** The operator cannot produce a table with the committed script and pinned inputs, or
a row deviates by more than ±10 % with no recorded environmental cause.

**Prior art.** ACM artifact-evaluation practice (Available / Reusable badges) is the closest
precedent: a third party, a documented package, a stated environment. The risks here are known and
measured: one host and one operator produced the current numbers
([MULTI_ENVIRONMENT_VALIDATION.md](MULTI_ENVIRONMENT_VALIDATION.md)), Firebuild results are
version- and configuration-specific ([FIREBUILD_CROSS_VERSION_RESULTS.md](FIREBUILD_CROSS_VERSION_RESULTS.md)),
and re-running a benchmark until noise favours the tool is the failure mode the guidelines forbid.
Inputs are digest-pinned by `benchmarks/realworld_v2/fetch_inputs.py`.

**Reproducible experiment.** Hand the guide and a clean checkout to an external operator with no
further help. The operator commits the raw JSON their harness produced; the maintainer compares
per-workload medians with the committed evidence using the same bootstrap CI and reports every
deviation and its environment.

**Acceptance criteria.** Adopt the guide as validated: every row within ±10 %, or every larger
deviation explained by a recorded environment difference. Reject: any unexplained deviation — the
guide is then corrected and the attempt repeated. Inconclusive: no operator available; recorded as
not attempted, which is the current state.

**Safety invariant impact.** None. This proposal measures, it does not change behaviour.
