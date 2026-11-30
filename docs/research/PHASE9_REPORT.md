# Phase 9 report

Base: `ad52284` (research branch head at the start of the phase). Published tag `v0.3.0-beta.1`
(`9f07f7b`), `main` `abc3198`. Every claim is labelled VERIFIED FACT, EMPIRICAL FINDING,
CONDITIONAL RESULT, UNTESTED HYPOTHESIS or UNAVAILABLE EVIDENCE. Nothing was merged or published.

## 1. Published-release audit — the phase's most important result

**VERIFIED FACT:** `v0.3.0-beta.1` serves incorrect output to a user who runs `tracejit run`
without flags. Reproduced on a binary built from the tag (SHA-256 `5af3330c…f4064`) with the three
Phase 6 hidden-channel fixtures: `rdtsc`, `auxv` and `addr` each produce 3 distinct native outputs
and are nevertheless `Reused` on the second run. `getcpu` reuses but is stable.

Cause: the published default is `--admission always`, and the tracer cannot see a channel that is
not a syscall. The guard set is internally consistent; the contract does not cover the channel.

**VERIFIED FACT:** the Phase 8 binary (`ad52284`, `aad8716e…f16fad`) with no flags returns `Skipped`
for the same fixtures, so the defect is absent from the research branch's default and from the
corrective patch.

**Corrective patch**, committed to branch `fix/public-hidden-channels` (not merged, not released):
`--admission` defaults to `never`, `TRACEJIT_ADMISSION` supplies the policy for harnesses, a
regression test pins "default never reuses / opt-in still reuses", and the existing tests and the
Phase K4 restore harness opt in explicitly. Its workspace suite is green (`cargo test --workspace`,
fmt, clippy `-D warnings`). Cache schema is unchanged. The proposed user-facing note is in
`PUBLISHED_RELEASE_CORRECTNESS_AUDIT.md`.

## 2. Descriptor audit

Executed, with matched native oracles rather than refusals (`DESCRIPTOR_SOUNDNESS_RESULTS.md`).

**EMPIRICAL FINDING:** four descriptor classes are admitted and reproduce native execution byte for
byte: `F_SETFL(O_NONBLOCK)` on an owned description, shared offsets through `dup`, descriptor-number
recycling, and a read-only fixture's plain opens. Two are refused: an alias-based status-flag
rewrite (`F_DUPFD_CLOEXEC` then `F_SETFL`) and `close_range`. A same-length content mutation never
survives into a later run for the admitted classes.

**NOT TESTED:** `CLONE_FILES`, parent-side mutation of a shared open file description, `dup3`.
**UNAVAILABLE EVIDENCE:** an external alias moving the shared offset between runs — the most
plausible remaining unguarded channel.

One methodological finding worth keeping: a stdio fixture is classified `Nondeterministic` because
glibc's tcache key calls `getrandom`, so every descriptor case was refused for an unrelated reason
until the fixture was rewritten to avoid `malloc`.

## 3. Discovery to contract

Implemented (`DISCOVERY_TO_CONTRACT.md`): `contract freeze`, `contract verify`, `run --frozen`.

**CONDITIONAL RESULT:** an intact frozen contract yields `Executed` then `Reused` in `conditional`
mode; a same-length content change, an argv mismatch, or a hand-edited body each make the run refuse
with exit 2 and execute nothing. The contract covers the executable and declared inputs only; it
does not verify libraries, and it is explicitly caller-declared, not discovered. Automatic contract
generation from a recorded trace is **NOT TESTED**.

## 4. Storage on independent deep histories

Three projects the codec never saw, 30 chronological revisions each
(`PACKED_STORAGE_DEEP_HISTORIES.md`):

| corpus | adaptive | `git gc` | `git gc --aggressive` | zstd-cas |
| --- | ---: | ---: | ---: | ---: |
| sqlite `src/` | **2.314 MB** | 2.461 | 2.460 | 5.956 |
| flask `src/` | **0.164 MB** | 0.172 | 0.172 | 1.008 |
| django `docs/` | 3.092 MB | 3.152 | **3.082** | 6.984 |

**EMPIRICAL FINDING:** adaptive beats `git gc` on all three (−6.0 %, −4.7 %, −1.9 %) and compressed
CAS by 2.3–6.1×, but loses to `git gc --aggressive` on django by 0.3 %. Adaptive insertion costs
0.56–4.94 s against `git gc`'s 0.02–0.05 s (a re-gc of an already packed repository).

**FALSIFIED:** "adaptive packing is competitive with Git once aggressive repacking is allowed" as a
general claim. **SUPPORTED:** it beats compressed CAS on every independent history.

Class A only (contents and revision trees; no certificates, metadata, symlinks or directory
entries). Class B reconstruction after workspace deletion is **NOT TESTED**.

## 5. Mathematics

M1 executed on the same three corpora (`MATHEMATICAL_TRANSFER_RESULTS.md`).

**EMPIRICAL FINDING:** mutation matrices are genuinely low-rank (stable rank 1.27–3.00, effective
rank 2.5–7.5 of 29 transitions), but a forward-only low-rank predictor never meaningfully beats
"what changed recently": it ties frequency on sqlite, loses on django, and its single win (+0.016
precision on a 26-file corpus) is noise.

**FALSIFIED:** H10 — spectral prediction does not improve storage or verification economics here.
Directory grouping, a commonly assumed free heuristic, is far worse than either (0.010–0.026).

## 6. Performance

Session/batch execution, SQLite record-lookup profiling and verification deduplication were **NOT
TESTED**: the phase's budget went to the release-blocking audit and the experiments above, and the
conditional hit path is unchanged from Phase 8 (≈2.6 ms for a 1 MiB gzip hit; 0.854 ms guards,
0.620 ms SQLite, 0.152 ms identity). The frozen contract adds one full re-hash of every declared
input per invocation. **UNTESTED HYPOTHESIS:** at 1 MiB that is comparable to the whole hit, which
would make the frozen path slower than plain conditional reuse for large inputs; it was not
measured and must be before anyone advertises the contract as free.

## 7. External baselines

**UNAVAILABLE EVIDENCE:** still no ccache/sccache/Firebuild/Riker. **NOT TESTED:** the declared-input
action cache baseline that WP6 demanded; without it no like-for-like external claim can be made, and
none is made here.

## 8. Restoration and certificates

Not extended this phase: the Phase 7 seven-case deterministic matrix still passes, and no new fault
injection points or certificate mutation classes were added. **NOT TESTED.**

## 9. Hypotheses

| # | statement | verdict |
| --- | --- | --- |
| H1 | safe default prevents unauthorized replay across tested entrypoints | **SUPPORTED** (default, Phase 8 tests; published tag does not) |
| H2 | descriptor audit reveals or resolves unmodelled dependencies | **SUPPORTED (bounded)**; two classes refused, four verified |
| H3 | a narrow action contract enables useful defensible reuse | **SUPPORTED (conditional only)**, `run --frozen` |
| H4 | immutable runtime identities reduce verification work | **NOT TESTED** |
| H5 | sessions/batch reduce invocation overhead | **NOT TESTED** |
| H6 | SQLite/exact-verification optimizations help | **NOT TESTED** |
| H7 | adaptive packing beats compressed CAS on independent deep histories | **SUPPORTED** (3/3) |
| H8 | adaptive is competitive with Git at matched constraints | **FALSIFIED** (loses django to aggressive) |
| H9 | complete generations reconstruct after workspace deletion | **NOT TESTED** |
| H10 | low-rank/spectral prediction improves economics | **FALSIFIED** |
| H11 | expanded restore/certificate tests establish or expose defects | **NOT TESTED** |
| H12 | a defensible advantage over a meaningful baseline | **NOT ESTABLISHED** (no external baseline) |

## 10. Remaining blockers

Enforced tier (no Landlock/seccomp install, `CapEff=0`), immutable runtime generations (no fs-verity),
Class B generation store, external execution baselines, power-loss durability (no mountable small fs),
session/SQLite work (time), discovery-driven contracts (design only).

## 11. CI

Local only: this host, one glibc, one kernel. **UNAVAILABLE EVIDENCE** for multi-platform claims.

## 12. Promotion eligibility

**Not eligible for `main`.** The published release needs the corrective patch; the research branch's
default is safe but its value proposition is still unproven against a strong baseline. The one thing
that *should* ship independently of the research agenda is the corrective release.

## 13. Strongest defensible contribution

A reproduced, published-release correctness defect with a minimal green corrective patch, plus a
descriptor audit that finally compares admitted replays against native execution instead of counting
refusals, on top of a storage result that survived three independent histories — and a falsified
storage-superiority and prediction story to go with it.

Evidence: `benchmarks/results/generations9/`. Reproduction: `benchmarks/reproduce.sh`,
`benchmarks/research/generations9/math/lowrank.py`,
`benchmarks/research/generations7/hidden/reproduce.py` (with `TRACEJIT_BINARY`).
