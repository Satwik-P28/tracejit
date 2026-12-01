# Corrective release: final review

Phase 11, work package A. Everything below was measured on this host from the actual remote
revisions; no claim is inherited from an earlier phase report.

## 1. Verified remote state

| ref | commit | note |
| --- | --- | --- |
| `origin/main` | `abc3198` | 2 commits ahead of the published tag |
| `origin/research/immutable-generations` | `f6b8462` | descended from `main` (`abc3198`) |
| `origin/fix/public-hidden-channels` | `ec607ab` | branched from the **published tag**, not from `main` |
| tag `v0.3.0-beta.1` | `9f07f7b` | published |
| tag `v0.2.0-beta.1` | `e107bb8` (release branch) | published |

Ancestry, established with `git merge-base --is-ancestor`:

```
merge-base(main, fix)      = 9f07f7b  (the published tag)
merge-base(main, research) = abc3198  (main is an ancestor of research)
merge-base(fix, research)  = 9f07f7b
```

**`main` and the corrective branch are siblings, not parent and child.** `main` contains two
documentation commits (`2cc78fa`, `abc3198`); the corrective branch contains three commits
(`8eab2c2`, `afa84e3`, `ec607ab`) that touch `crates/tracejit-cli/src/main.rs`, three test files,
the oracle, and `docs/`. The two sets are disjoint: `git diff --stat v0.3.0-beta.1..ec607ab` is 11
files, none of which `main` touched.

Consequence: the corrective release **cannot be derived from `main` by a fast-forward**, and it must
not be merged silently. Two independent options exist and both are defensible:

- **Base on the published tag `9f07f7b`** (what the branch already does). Smallest possible patch,
  no unreviewed documentation changes, and the release notes can say exactly what changed relative to
  what users have. This is the recommended base.
- **Base on `main`** only if the two documentation commits are themselves part of the corrective
  release. They are not: they record a release audit and open research proposals.

Recommended maintenance line: `release/v0.3.0-beta.1` ← `fix/public-hidden-channels`, tagged as
`v0.3.0-beta.2`. `main` then fast-forwards to the corrective commit later, or receives the same
patch, at the maintainer's discretion. **Nothing was merged, tagged or published in this phase.**

## 2. Binaries under test

Built with `cargo build --release -p tracejit-cli`, Rust 1.100.1, Ubuntu 24.04, glibc 2.39.
Reproduce with `bash benchmarks/results/generations11/scripts/build_variants.sh`.

| build | commit | binary SHA-256 |
| --- | --- | --- |
| published beta | `9f07f7b` | `0da008dd4109f36cc9017ab8ed907ed006d96cf4e9f91b39d451412ea026dd89` |
| corrective | `ec607ab` | `0865a2d61faa806c9fcabb0281f5801ce3238bb0a6f76a12972bf8a1c9dde39c` |
| research head | `f6b8462` | `7c013978d5373046c72ab9f727bc3f924381da2a6949352bb0ff08bc251078a0` |

These digests differ from the ones recorded in `docs/research/PUBLISHED_RELEASE_CORRECTNESS_AUDIT.md`
(`5af3330c…` / `aad8716e…`) because that audit was produced with a different Rust toolchain. Same
sources, different compiler output: the digest identifies a *build*, not a commit, and a release
manifest must therefore pin the toolchain too.

## 3. The defect, reproduced

`benchmarks/results/generations11/scripts/hidden_channels_probe.py` (fixture
`benchmarks/results/generations11/fixtures/hidden.c`). Three runs per channel, no policy flags.

Published `v0.3.0-beta.1` (`hidden-tag.json`):

| channel | distinct native outputs | ordinary decisions | served stale bytes |
| --- | --- | --- | --- |
| `rdtsc` | 3 | Executed, Reused, Reused | **yes** |
| `auxv` (`AT_RANDOM`) | 3 | Executed, Reused, Reused | **yes** |
| `addr` (code address) | 3 | Executed, Reused, Reused | **yes** |
| `getcpu` | 1 | Executed, Reused, Reused | no (stable by accident) |

Corrective `ec607ab` (`hidden-fix.json`):

| channel | ordinary decisions | served stale bytes |
| --- | --- | --- |
| `rdtsc` | Skipped, Skipped, Skipped | no |
| `auxv` | Skipped, Skipped, Skipped | no |
| `addr` | Skipped, Skipped, Skipped | no |
| `getcpu` | Skipped, Skipped, Skipped | no |

With `--admission always` the corrective binary still serves the recorded bytes for all three
channels (`Executed, Reused, Reused`, stale = true). That is the documented condition, not a fix,
and it is why cache invalidation would not have helped: the record was rewritten by the same
classifier that missed the channel.

**VERIFIED FACT (H1):** the corrective default prevents accidental replay of all three hidden
channels, and explicit reuse still reaches them.

## 4. The seven review properties

`corrective_properties.py`, evidence in `corrective/properties-{tag,fix}.json`.

| # | property | published `9f07f7b` | corrective `ec607ab` | verdict |
| --- | --- | --- | --- | --- |
| 1 | ordinary invocation can reuse stale observations | yes | no | **fixed** |
| 2 | corrective ordinary invocation never serves those records | n/a | yes (`Skipped` ×3) | **fixed** |
| 3 | explicit reuse communicates its conditional nature | **no** | **no** | **FAILS** |
| 4 | unknown admission values fail closed | flag yes / **env no** | flag yes / env yes | **fixed** |
| 5 | explicit native selection overrides environment configuration | unsupported flag | unsupported flag | **N/A on this line** |
| 6 | native execution does not require cache initialisation | **no** (exit 1) | **no** (exit 1) | **FAILS** |
| 7 | corrupt cache cannot break ordinary native execution | **no** (exit 1) | **no** (exit 1) | **FAILS** |

Evidence for the three failures, quoted verbatim from the probe:

```
P3  corrective text report:  "cache          HIT" / "speedup        53.2x"
    -> no word "conditional", no statement of the assumption, no "not certified"
P6  TRACEJIT_CACHE_DIR=/proc/phase11-no-such-directory/cache
    -> exit 1: "tracejit: cache I/O failed at ...: No such file or directory"
P7  cache root containing a junk "index.sqlite"
    -> exit 1: "tracejit: refusing to use unsafe cache root ...: unexpected existing entry"
```

Property 3 is satisfied by the **research** line, not by the corrective line: `f6b8462` prints

```
reuse          conditional (conditional: replay assumes syscall-mediated observations)
```

That single line is the difference between "we made reuse opt-in" and "we made reuse opt-in and told
the user what opting in means". It should be part of the corrective patch; it is a two-line change to
the text report with no behavioural risk.

Properties 6 and 7 are one defect with two symptoms: the default (`--admission never`) still opens
the cache, so a cache that cannot be opened or is not trusted aborts an invocation that was never
going to read it. `docs/CACHE_MIGRATION.md` on the branch states this deliberately ("an ordinary
invocation still opens the cache and records one admission-cost row"). The cost is not only a
failed invocation: it is also why the default path pays a SQLite open and an admission write.

**Minimal patch that satisfies 6 and 7** (recommended for the corrective release, not implemented
here because it touches `tracejit-core`'s run entry point and needs its own test round): when the
resolved admission policy is `Never` and no contract or enforcement tier is requested, execute
without opening a cache at all. Reuse is disabled, so cache integrity and writability are
irrelevant; the native path then cannot fail because of cache state, and the default also gets
faster. The behaviour change is observable only in that no admission-cost row is written for a run
the user explicitly asked not to admit.

## 5. Legacy-cache decision

The four candidate options, judged against compatibility, safety and operational cost:

| option | prevents accidental replay | removes the unsafe records | cost | verdict |
| --- | --- | --- | --- | --- |
| **A. default-only correction** | yes | no | none | **chosen** (already implemented) |
| B. cache-version invalidation | yes | yes | deletes every correct record too; breaks experiment/production caches | rejected |
| C. explicit legacy migration | yes | no | a migration tool that must re-verify unobservable history — impossible in principle | rejected |
| D. separate legacy namespace | yes | no | a second code path and a second lookup for zero additional safety over A | rejected |

**A is the smallest justified solution.** B does not buy correctness: a user who sets
`--admission always` after B will populate a fresh cache with exactly the same class of unsafe
record, because the classifier still cannot see `RDTSC`, `AT_RANDOM` or an observed address. This is
the distinction the brief demands:

- *Preventing accidental replay* — achieved by A, and it is a property of the **default policy**.
- *Invalidating old records* — a storage operation that changes nothing about what can be recorded.
- *Establishing supported execution semantics* — not achieved by any of A–D. That needs an enforced
  tier or a determinising sandbox; neither is available on this host (`PROVEN` requires seccomp plus
  Landlock ABI 3+, and Landlock is absent here).

Recommended additional measure, cheap and honest: keep the schema, and have `tracejit cache stats`
report the number of records written by a pre-corrective build (the cache already stamps
`OUTPUT_ARTIFACT_VERSION` and payload-schema markers), so an operator can see what they would be
reusing before opting in. Not implemented.

## 6. Public entry points reviewed

| entry point | behaviour under the corrective default | status |
| --- | --- | --- |
| `tracejit run -- cmd` | `Skipped`, no record read | verified |
| `--admission` / `--admission=never` | same | verified |
| `TRACEJIT_ADMISSION=always` | reuse reachable (harness opt-in) | verified |
| `TRACEJIT_ADMISSION=<unknown>` | exit 2, message names the value | verified (fixed on this branch) |
| `tracejit run --json` | `cache_decision: "Skipped"` | verified |
| `tracejit analyze` | untraced path, unaffected | inspected only |
| `tracejit explain` | requires a recorded execution; nothing recorded by default | inspected only |
| `tracejit cache stats` / `clear` | open the cache explicitly | inspected only |
| `.tracejit.json` project policy | **not present on this line** (research only) | N/A |
| library interface | `tracejit_core::run` still takes `Admission` from the caller; the CLI default is the fix | inspected |

The corrective change is a CLI default plus an environment binding. A library caller that passes
`Admission::Always` is unaffected and unhelped: the correction is at the process boundary, which is
where the published defect was reachable.

## 7. Release verdict

The corrective branch is **not release-ready as it stands**: three of the seven named properties
fail, two of them (6, 7) in a way a user will notice as "tracejit broke because my cache directory
is odd". The patch that fixes them is small and local; property 3's fix is smaller still. Neither was
applied here because both need the repository's own test round (`cargo test --workspace`, plus the
`linux_integration` lifecycle) and this review must not hand over an untested engine change.

Release eligibility: **conditional** — fix 3, 6, 7; keep the tag `v0.3.0-beta.1` untouched; publish
`v0.3.0-beta.2` from `fix/public-hidden-channels` merged onto `release/v0.3.0-beta.1`.

## 8. Hosted CI

Not executed. This environment has no GitHub credentials and no runner; the only network access is
anonymous read. The exact workflow that should run is `.github/workflows/phase11-matrix.yml`, added
in this phase, on `push`/`pull_request`/`workflow_dispatch`, across
`ubuntu-22.04` and `ubuntu-24.04` × `stable` and `1.85` (the declared MSRV in `Cargo.toml`) ×
`debug` and `release`. It records seccomp, Landlock, user-namespace and ptrace settings per image so
a refusal can be attributed to the image instead of guessed at.

To execute independently:

```bash
git checkout fix/public-hidden-channels
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features -- -D warnings
cargo test --workspace
cargo test -p tracejit-cli --test linux_integration -- --test-threads=1 --nocapture
```

Local status of the gates on this host: `cargo build --workspace --release` passes at `abc3198`
(1 m 24 s). `cargo fmt --all -- --check` passes on the review tree. `cargo clippy --workspace` and
`cargo test --workspace` were **not** run in this phase — they are unchanged by this phase's work
(the workspace crates are untouched) but their prior status is inherited, not re-established here.
