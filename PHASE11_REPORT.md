# Phase 11 report

Contract-qualified execution reuse, measured against a serious declared-input baseline, and manifest
representations measured before any structural-sharing subsystem was written.

Scope discipline: this phase did **not** add engine features. It verified the corrective release,
implemented the one mandatory baseline, ran the mandatory ablations, and recorded what could not be
established. Every number below is in `benchmarks/results/generations11/`.

## 1. Exact state

| ref | commit |
| --- | --- |
| `origin/main` | `abc3198` |
| `origin/research/immutable-generations` | `f6b8462` |
| `origin/fix/public-hidden-channels` | `ec607ab` |
| tag `v0.3.0-beta.1` | `9f07f7b` (published) |

`main` and the corrective branch are **siblings** off the published tag (merge-base `9f07f7b`);
research descends from `main`. Nothing was merged, tagged, pushed or published.

Binaries built for the comparison (Rust 1.100.1, Ubuntu 24.04, glibc 2.39):

| build | digest |
| --- | --- |
| `9f07f7b` published | `0da008dd…a026dd89` |
| `ec607ab` corrective | `0865a2d6…c9dde39c` |
| `f6b8462` research | `7c013978…c251078a0` |
| declared-input baseline | `171a8c89…66250831` |

## 2. Corrective release

Reproduced on the published binary: an ordinary `tracejit run` serves stale output for `RDTSC`,
`AT_RANDOM` and an observed code address (3/3 channels, all three runs after the first were
`Reused`). On the corrective binary all three are `Skipped` ×3, and explicit `--admission always`
still reaches them — the documented condition.

Of the seven review properties, four pass (1, 2, 4 and the part of 5 that does not exist on this
line) and **three fail**: explicit reuse does not disclose its conditional nature (P3), and ordinary
execution still requires an openable, trusted cache, so an unusable or corrupt cache root aborts a
run that would never read it (P6, P7). Exact evidence and the minimal fixes are in
`CORRECTIVE_RELEASE_FINAL_REVIEW.md` §4.

Release eligibility: **conditional**. Fix 3, 6, 7; publish `v0.3.0-beta.2` from
`release/v0.3.0-beta.1` + `fix/public-hidden-channels`. `v0.3.0-beta.1` must not be rewritten.

## 3. Hosted CI

Not executed: no runner and no credentials in this environment. `.github/workflows/phase11-matrix.yml`
was added for Ubuntu 22.04/24.04 × stable/1.85 (MSRV) × debug/release, recording seccomp, Landlock,
user-namespace and ptrace settings per image so refusals can be attributed to an image rather than
guessed. The existing `ci.yml` was left intact: it asserts a full lifecycle on one capable image and
should not become image-matrix-dependent. Commands for independent execution are in the corrective
review §8.

## 4. Descriptor cases, restore faults, frozen contracts

**NOT ATTEMPTED in this phase.** The brief lists these as WP-B work packages; they need engine
changes and their own test round, and this phase's budget went to the corrective review and the two
mandatory baselines. The seven-case restore matrix, the `CLONE_FILES`/`close_range` descriptor
matrix, and the frozen-contract adversarial matrix therefore remain exactly where Phase 10 left
them, and no claim about them is made or implied here. This is a stated blocker, not a silent gap:
`DESCRIPTOR_AND_RESTORE_RESULTS.md` and `FROZEN_CONTRACT_ADVERSARIAL_RESULTS.md` were **not**
written, because a report for an experiment that was not run is a placeholder.

## 5. Declared-input baseline (mandatory, complete)

`benchmarks/declared_input/` — action key over argv, cwd, resolved executable, declared env and exact
content digests; CAS with digest re-verified on every read; exact output restoration; persistent
JSON-lines session; no artificial inefficiency. Full detail: `DECLARED_ACTION_BASELINE.md`.

The baseline **wins on latency**, and that is reported as such:

| 1 MiB `gzip -c` | native | declared CLI | declared session | TraceJIT CLI | TraceJIT batch |
| --- | ---: | ---: | ---: | ---: | ---: |
| warm hit, ms | 27.31 | 3.33 | **1.36** | 4.93 | 9.35 end-to-end / 1.92 engine |

Its advantage is bought with declarations the caller must get right: changing an undeclared `GZIP`
variable produced a **measured stale hit** in the baseline while TraceJIT missed and produced correct
bytes. Discovery is TraceJIT's real differentiator here, not hit latency.

## 6. Realistic session performance

`REALISTIC_SESSION_BENCHMARKS.md`. `gzip -c` is the only eligible realistic command on this host;
`gzip -k`, `bzip2`, `cat`, `wc`, `sed`, `sha256sum`, `/bin/echo` all refuse as `Nondeterministic`
(`getrandom`), `xz` refuses as `Unknown`. Families B (compilation) and C (scientific) are not
attempted because no member was shown eligible — recorded as a result, not replaced.

Secure facts: 13.2× over native at 16 MiB (34.90 vs 459.47 ms); engine-level session amortisation
2.4–2.6×; net loss at 64 KiB (3.49 vs 2.36 ms native); engine-level session cost (1.92 ms) is within
1.4× of the declared baseline's full round trip (1.36 ms) at 1 MiB.

## 7. Manifest compression and the structural-sharing decision

`STRUCTURAL_MANIFEST_COMPRESSION.md`. Over 40 real revisions:

| subtree | M0 flat | M1 zstd | M2 compact binary | M4 adjacent delta | Git trees |
| --- | ---: | ---: | ---: | ---: | ---: |
| `docs/` | 630,065 | 267,795 (−57.5%) | 417,939 (−33.7%) | 15,952 (−97.5%) | 28,165 |
| `crates/` | 95,253 | 39,397 (−58.6%) | 64,250 (−32.5%) | 6,202 (−93.5%) | 44,474 |

Independent compression alone clears the ≥50% target, so **the Merkle directory DAG was not built**
and `MERKLE_GENERATION_SPEC.md` was deliberately not written. M4 (adjacent deltas) beats Git on
manifest bytes but is a reconstruction chain; its depth cost is unmeasured, which is the stated
condition for re-opening the DAG question.

## 8. Hypothesis ledger

| id | classification | one-line basis |
| --- | --- | --- |
| H1 corrective branch prevents accidental hidden-channel reuse | **SUPPORTED** | 3/3 channels `Skipped` ×3; published tag replays 3/3 |
| H2 remaining descriptor cases correctly modelled or refused | **NOT TESTED** | no descriptor work in this phase |
| H3 frozen-contract boundaries demonstrated adversarially | **NOT TESTED** | no frozen-contract work in this phase |
| H4 discovery reduces manual dependency configuration | **SUPPORTED (this workload)** | 4 declarations → 0; undeclared `GZIP` caused a measured stale hit in the baseline |
| H5 sessions accelerate realistic eligible workloads | **CONDITIONAL** | engine 2.4–2.6× better; end-to-end batch slower than CLI because of per-request output files |
| H6 TraceJIT advantage over declared-input memoisation | **SPLIT** | discovery/semantics supported by counterexample; latency falsified (declared session 1.8–5.7× faster) |
| H7 structural sharing reduces manifest bytes substantially | **SUPPORTED, not necessary** | −93.5/−97.5% for deltas, but M1 already meets the target |
| H8 new representation improves the storage/construction/reconstruction frontier | **INCONCLUSIVE** | reconstruction unmeasured |
| H9 exact recovery survives representation change and corruption | **NOT TESTED** | no recovery work in this phase; Phase 10 guarantee untouched |
| H10 expected-cost guard ordering improves invalidation latency | **NOT TESTED** | no guard instrumentation |
| H11 restoration fault matrix establishes fallback invariants | **NOT TESTED** | matrix unchanged |

## 9. Negative and unfavourable results, kept

1. TraceJIT CLI is **slower than native** for a 64 KiB `gzip -c` hit (3.49 vs 2.36 ms).
2. TraceJIT's **batch interface is slower end-to-end than its own CLI** at every measured size,
   for a harness reason (per-request output materialisation) that is diagnosed but not fixed.
3. The declared-input baseline **beats TraceJIT on hit latency at every size except 16 MiB vs CLI**.
4. A compact binary manifest **without** compression is worse than plain zstd (−33% vs −58%).
5. `gzip -k` — the workload previous phases called a TraceJIT strength — **refuses on this image**.
6. Three of seven corrective-release properties fail, including two that a user experiences as
   "tracejit broke because my cache directory is unusual".

## 10. Blockers, stated exactly

| blocked item | blocker |
| --- | --- |
| hosted CI | no runner, no GitHub credentials; only anonymous read |
| descriptor/restore/frozen-contract matrices | engine-change budget; needs `cargo test --workspace` + `linux_integration` round, not available within this phase |
| compilation and scientific families | no member eligible on this host (census evidence) |
| external baselines (ccache/sccache/Firebuild/Ninja) | not installed; prior phases already recorded Firebuild findings. Not re-attempted here rather than repeating a known-failing install |
| new untouched holdout corpus | not acquired; storage corpus reused from this repository's own history, and that is disclosed as a development corpus, not a holdout |
| reconstruction latency / M4 depth | not measured; the single most important missing measurement for H8 |

## 11. PR structure proposed

| PR | base → head | content | risk |
| --- | --- | --- | --- |
| A | `release/v0.3.0-beta.1` ← `fix/public-hidden-channels` (+3 fixes) | default `never`; disclosure line; cache-free native path | small, policy-only, needs the workspace test round |
| B | `benchmarks/declared_input` + campaign scripts | baseline + harness | none (outside the workspace) |
| C | `benchmarks/results/generations11/` | evidence and reproduction commands | none |
| D | `manifest_baselines.py` + M1/M2 writer change | compression baseline → product change | low, needs schema-migration review |
| E | `.github/workflows/phase11-matrix.yml` | CI matrix | none |

PRs B–E are in this change; PR A is a recommendation, **not applied**, because it changes engine
behaviour and must land with the repository's own gates.

## 12. Strongest defensible contribution

Not "transparent memoisation" and not "beats Git". It is:

> A corrective release whose public defect is reproduced, bounded, and resolved by a policy default
> rather than by invalidating user data — together with a measured demonstration that the cheap
> discovery-free alternative (a declared-input action cache) is faster on hit latency but silently
> serves stale output when a declaration is incomplete.

That is a comparative, reproducible, quantitative result with a counterexample attached, and it is
the one claim in this phase that a hostile reviewer can check in ten minutes.
