# TJ-Q002 decision

## Decision: INCOMPLETE

Exact reason: **`cross_state_controls` — 6 model-label cross-state verified reuses were measured
against the frozen threshold of 8.** Of those six, five (P10, P11, P13, P14, P15) differ only in the
latent `tree` dimension, which the selected command never instantiates because it does not fork, and
one (P17) is a physically instantiated parent-directory permission difference (0755 against 0775).
Both readings leave the gate unmet. The threshold was not lowered, no pair was added after the
results were known, and every completed observation is retained without being promoted to a
conformance result.

## Identity

| | |
| --- | --- |
| Base commit | `1fb25453a1cdeb3359d0ee04bb4396725132db92` |
| Base tree | `fe50619a560a6cd6681c87e220989e8292f90289` |
| Branch | `research/tj-q002-model-production-conformance` |
| Tested source | clean detached worktree `target/tj-q002-src` at the base commit, status empty |
| Tested binary | `target/release/tracejit`, SHA-256 `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770` |
| Model | TJ-R001 revision `4.0.0-post-review-3`, eight artifacts frozen and re-hashed |
| Manifest | 48 pairs, frozen before the first production run; hash in `evidence/production/manifest.sha256` |
| Head | the branch head that contains this file; the tested source commit is the base above |

## Acceptance gate table

| Gate | Required | Measured | Status |
| --- | --- | --- | --- |
| All 39 sequences classified | 39 | 39 | pass |
| Native cases accounted for | 77 | 77 agree, 0 disagree, 0 skip | pass |
| Unresolved model-vs-native disagreements (final population) | 0 | 0 | pass |
| Frozen pairs accounted for | all | 48/48 | pass |
| Supported-contract incorrect hits | 0 | 0 | pass |
| Genuine read-only reuse control | ≥ 1 | 5 | pass |
| Genuine output-producing reuse control | ≥ 1 | 9 | pass |
| Genuine cross-state verified reuses | ≥ 8 | **6** (5 latent tree, 1 physical parent mode) | **fail** |
| Cross-state operation families | ≥ 3 | 5 | pass |
| Model-distinguishable mutation controls | ≥ 8, ≥ 3 families | 14, 9 families | pass |
| Refusals classified, no unnecessary-conservatism claim | all | 19 conservative + 15 correct non-reuse | pass |
| Verifier integrity and tamper tests | pass | 26/26 rejected, control accepted | pass |
| `cargo fmt --all -- --check` | clean | exit 0 | pass |
| Strict workspace Clippy | clean | exit 0 | pass |
| Production / admission / guard changes | none | none | pass |

The cross-state shortfall is not a safety failure and not a model disagreement: it is insufficient
positive coverage of the frozen kind. The measured cross-state positives are P10 (create), P11 and
P17 (stat), P13 (unlink), P14 (rename) and P15 (open), all verified against a fresh native oracle.

## Why the shortfall happened

A cross-state reuse requires two distinct modeled states whose difference the production record either
does not observe or observes identically. On this host that happened for the latent `tree` dimension
(no fork in the sequence: five pairs) and for parent-directory modes with equal owner access (one
pair). The other model-equivalent differences in the frozen manifest were refused. The record gives
only the generic reason `cached execution deoptimized` for those refusals and does not name the guard
that failed; the study therefore lists the candidate differences (destination metadata, initial umask,
parent mode, destination pre-state mode) and does not attribute a specific check. The
model-equivalent pairs that production accepted number exactly 6. A later campaign would need a
separately frozen manifest built around more unobserved dimensions; that is not this study.

## Protocol status: amended-protocol measurement

A-1 and A-2 were applied after production outcomes had been observed, so this is an **amended-protocol
evaluation**, not an untouched preregistered experiment. No pair, state, sequence, threshold or model
artifact changed in response to a result. The superseded executions are kept as a sensitivity
measurement:

| Execution | Verified reuses | Conservative refusals | Correct non-reuse | Recorded model disagreements |
| --- | --- | --- | --- | --- |
| v1, stdio fixture | 0 | 33 | 15 | **1** |
| v2, inode re-creation | 10 | 23 | 15 | 0 |
| v3, redundant `chmod` | 10 | 23 | 15 | 0 |
| final, amended protocol | 14 | 19 | 15 | 0 |

v1 recorded 47 agreements and one disagreement, on P44 (`fchmod_fd600_1`). That pass could not place
the declared descriptors on fds 3 and 4 because of the Python preexec-hook defect described in A-1;
both the source run and the oracle observed `EBADF`, so the fixture, not the kernel, contradicted the
model. It is a **superseded harness defect**, not a genuine contradiction of TJ-R001, and it does not
belong to the final population. The v2, v3 and final executions recorded zero model disagreements.

The reconstruction policy moves the accepted-reuse count; the safety categories do not change
(0 incorrect hits in every pass). The comparison does not show that TraceJIT reuses when the inode or
ctime changes.

## Resources

| | |
| --- | --- |
| Production pairs | 48 of 96 |
| Native probes | 77 |
| Pair execution time | 2.8 s (cap 2 CPU-hours excluding compilation) |
| New dependencies | none |
| Paid or privileged resources | none |

## Not a FAIL and not a MODEL DISAGREEMENT

No supported-contract incorrect hit was established, so the FAIL condition did not occur. No native
oracle contradicted a TJ-R001 prediction inside its declared domain (48/48 pairs and 77/77 native
cases agree), so the MODEL DISAGREEMENT condition did not occur.

## Next step

An independent reviewer should approve the exact head. The study cannot be merged as a PASS result.
If the reviewer wants a PASS, the only honest route is a new, separately frozen pair campaign that
reaches 8 cross-state positives without changing this manifest or its threshold.
