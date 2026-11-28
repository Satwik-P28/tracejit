# Research experiment guidelines

TraceJIT is a research project. From `v0.3.0-beta.1` on, every new experiment — including one that
only changes a benchmark script — starts from the four obligations below. A change that cannot
state them is not ready to be measured, and measurement is not ready to be merged.

This document is normative for the `research/*` branches. Changes that only fix a defect in an
already-documented contract are maintenance and follow [CONTRIBUTING.md](../CONTRIBUTING.md).

## 1. A falsifiable hypothesis

State one sentence that could be false, and the observation that would falsify it:

> **H:** strict hashing of only the bytes a guard covers is sufficient to detect an input rewrite
> that keeps the file's size and mtime. **Falsified if:** a rewrite with equal size and mtime is
> served from cache with the old bytes.

A hypothesis that cannot fail ("caching may help some workloads") is not an experiment. Write it
down *before* running the measurement, in the phase document, together with the decision it would
change.

## 2. A prior-art investigation

Before building:

- name the closest existing systems and what they do about this exact problem (Firebuild, ccache,
  Bazel, Nix, `fsspec`/`strace`-based caches, the relevant papers);
- say what already failed and why, including failures recorded in this repository
  (`ROADMAP.md`, `docs/LIMITATIONS.md`, phase reports marked negative);
- if the idea was already measured here, cite the phase and the result instead of re-running it.

A prior-art section that lists only this repository is incomplete.

## 3. A reproducible experiment

- **One command, committed.** The harness lives in `benchmarks/` (or `scripts/`), takes its scale
  from flags, and writes raw samples to `benchmarks/results/<phase>/…`. Numbers in documents must
  be generated from those files, never typed.
- **Paired and interleaved.** A/B measurements alternate per sample; a cold cache is a fresh
  directory; a warm sample must report `kind=Reused` or the run aborts rather than recording a
  fast miss.
- **Oracle-checked.** Every reused result is compared against native execution for that sample.
  A speedup without a correctness oracle is not a result.
- **Environment recorded.** Kernel, CPU, filesystem, glibc, tool versions and every environment
  variable you set. Workload settings are allowed; classifier exceptions are not.
- **Pinned inputs.** Downloaded inputs are digest-pinned and verified; see
  `benchmarks/realworld_v2/fetch_inputs.py`.
- **Deterministic fault injection.** Races are driven by named hooks or marker handshakes, never by
  `sleep`. If an interleaving cannot be produced deterministically, say so and measure it as a
  distribution with a stated sample size.

## 4. Measurable acceptance criteria

Decide, before running, what counts as support and what counts as rejection. Example:

| outcome | criterion |
| --- | --- |
| adopt | ≥ 10 % lower cumulative time than the current default, no oracle mismatch in 200 samples, no new `UNKNOWN` classification for a previously `GUARDED` case |
| reject | any oracle mismatch, or the saving is inside the measured noise band (bootstrap 95 % CI includes 0) |
| inconclusive | fewer than the planned samples were obtainable; reported as such, not as a win |

The criteria are part of the phase document. Moving them after seeing the data is the failure mode
this section exists to prevent.

## 5. Preserve negative results

A rejected idea stays in the repository:

- a phase report with the hypothesis, the measurement and why it was rejected;
- the raw evidence, under `benchmarks/results/<phase>/`;
- one line in `docs/LIMITATIONS.md` when the negative result bounds what the tool can claim.

Deleting a negative result, or re-running until noise produces a favourable number, is not a
correction. Historical evidence is immutable: a new phase supersedes it by adding evidence, not by
editing the old files.

## 6. Safety invariants are not experimental variables

No experiment may trade a safety invariant for a number. Specifically:

- `UNKNOWN`, `NONDETERMINISTIC` and `EMPIRICALLY_STABLE` never reuse;
- every guard passes before any cached byte is exposed;
- `PROVEN` requires seccomp and Landlock to be installed;
- an optimization that would require trusting an unobserved channel is rejected, not shipped behind
  a flag.

If an experiment needs one of these relaxed, it is a different project, and the answer is no.

## 7. Recording the result

Use `docs/PHASE_<NAME>_REPORT.md` with these sections: hypothesis, prior art, method, raw evidence
paths, results (including losses), threats to validity, decision, and what remains unknown. Link it
from `PROJECT_STATE.md`. If the result changes a public claim, update
`docs/PAPER_CLAIMS_LEDGER.md` in the same change.

## Review checklist

- [ ] hypothesis stated before the measurement and could be false
- [ ] prior art named, including this repository's own negatives
- [ ] one command reproduces the numbers from committed raw evidence
- [ ] oracle comparison per sample; no number typed by hand
- [ ] acceptance criteria stated in advance
- [ ] negative or inconclusive outcome preserved and linked
- [ ] no safety invariant weakened; no classifier exception added
- [ ] claims ledger and limitations updated if a public claim moved
