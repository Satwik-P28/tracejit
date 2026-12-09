# TJ-Q002 decision

## Decision: INCOMPLETE

Exact reason: **`cross_state_controls` — 6 genuine cross-state verified reuses were measured against
the frozen threshold of 8.** The threshold was not lowered, no pair was added after the results were
known, and every completed observation is retained without being promoted to a conformance result.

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
| Unresolved model-vs-native disagreements | 0 | 0 | pass |
| Frozen pairs accounted for | all | 48/48 | pass |
| Supported-contract incorrect hits | 0 | 0 | pass |
| Genuine read-only reuse control | ≥ 1 | 5 | pass |
| Genuine output-producing reuse control | ≥ 1 | 9 | pass |
| Genuine cross-state verified reuses | ≥ 8 | **6** | **fail** |
| Cross-state operation families | ≥ 3 | 5 | pass |
| Model-distinguishable mutation controls | ≥ 8, ≥ 3 families | 14, 9 families | pass |
| Refusals classified, no unnecessary-conservatism claim | all | 19 conservative + 15 correct non-reuse | pass |
| Verifier integrity and tamper tests | pass | 14/14 rejected, control accepted | pass |
| `cargo fmt --all -- --check` | clean | exit 0 | pass |
| Strict workspace Clippy | clean | exit 0 | pass |
| Production / admission / guard changes | none | none | pass |

The cross-state shortfall is not a safety failure and not a model disagreement: it is insufficient
positive coverage of the frozen kind. The measured cross-state positives are P10 (create), P11 and
P17 (stat), P13 (unlink), P14 (rename) and P15 (open), all verified against a fresh native oracle.

## Why the shortfall happened

A cross-state reuse requires two distinct modeled states whose difference the production record either
does not observe or observes identically. On this host that happened for the latent `tree` dimension
(no fork in the sequence) and for parent-directory modes with equal owner access. Every other
model-equivalent difference in the frozen manifest was refused by a production observation the model
omits: destination metadata (a required `chmod` changes ctime), the initial umask, the parent mode, or
the destination pre-state mode. The model-equivalent pairs that production accepted number exactly 6.
The next campaign would need a separately frozen manifest built around more unobserved dimensions;
that is not this study.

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
