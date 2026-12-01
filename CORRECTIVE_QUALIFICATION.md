# Corrective release qualification

Phase 12, section 2. Three property failures from the Phase 11 review were fixed on a branch taken
from the corrective line, and the release gate was re-run. Nothing was tagged, published or merged.

## 1. Lineage

| ref | commit | note |
| --- | --- | --- |
| tag `v0.3.0-beta.1` | `9f07f7b` | published |
| `fix/public-hidden-channels` | `ec607ab` | corrective line, branched from the tag |
| `phase12/corrective-gate` | this branch | `ec607ab` + the three fixes |
| `origin/main` | `abc3198` | sibling of the corrective line (merge-base `9f07f7b`) |
| Phase 11 evidence | `1a84497` | recovered locally; never pushed, so absent from the remote |

The corrective branch was created in a separate worktree (`git worktree`, not a shared checkout), so
the Phase 11 evidence on `main` and the release patch never share a tree. `git merge-base --is-ancestor`
confirms `ec607ab` is an ancestor of this branch and `1a84497` is not.

## 2. The three fixes

| # | property | fix | file |
| --- | --- | --- | --- |
| P3 | explicit reuse discloses its conditional nature | a served hit now prints `reuse          conditional (assumes syscall-mediated observations; not certified)`, or `reuse certified (...)` for a `PROVEN` record; `--json` carries `reuse_assumption` | `crates/tracejit-cli/src/main.rs` (`present_report`) |
| P6 | native execution does not require cache initialisation | when the resolved policy is `never` with no enforcement tier and no contract, `run` executes without opening a cache at all | `crates/tracejit-core/src/lib.rs` (`run`) |
| P7 | corrupt cache cannot break native execution | same change: no cache is opened, so a corrupt, read-only, file-occupied or untrusted root cannot abort the run | same |

`run_direct` now takes `Option<&Cache>` and `Option<Hash>`; with no cache open there is no admission
row to write and the report is byte-identical apart from the disclosure line. The cache schema and
the migration policy are unchanged: old records remain readable and remain exactly as unsafe as they
were if a caller explicitly re-enables admission.

## 3. Measured gate

`benchmarks/results/generations12/corrective/properties.json`, produced by the Phase 11 probe against
the patched binary (`sha256 cc15f85a…1ab5952b`):

| # | property | published `9f07f7b` | corrective `ec607ab` | this branch |
| --- | --- | --- | --- | --- |
| 3 | explicit reuse discloses its conditional nature | fail | fail | **pass** |
| 4 | unknown admission values fail closed | flag pass / env fail | pass | **pass** (flag `exit 2`, env `exit 2`) |
| 5 | explicit native selection overrides the environment | n/a on this line | n/a | **n/a** (no `--reuse` on this line) |
| 6 | native execution needs no usable cache | fail (`exit 1`) | fail (`exit 1`) | **pass** (`exit 0`, `Skipped`) |
| 7 | corrupt cache cannot break native execution | fail (`exit 1`) | fail (`exit 1`) | **pass** (`exit 0`, `Skipped`) |

Verbatim from the probe, hit path:

```
cache          HIT
reuse          conditional (assumes syscall-mediated observations; not certified)
runtime        930.93us
```

Ordinary execution with `TRACEJIT_CACHE_DIR=/proc/…/cache` and with a junk-populated root both report
`Skipped` and exit `0`.

## 4. Repository test matrix

`crates/tracejit-cli/tests/phase12_native_cache_independence.rs`, 11 cases, all passing:

| case | assertion |
| --- | --- |
| uncreatable cache root | `Skipped`, stdout `out`, stderr `err`, status 7 |
| read-only cache root | same |
| cache path occupied by a regular file | same, and the file is untouched |
| corrupt SQLite database + junk objects | same |
| unexpected entry in the cache root | same |
| default path creates no cache root | the directory does not exist afterwards |
| explicit opt-in on an unusable root | fails loudly and names the cache |
| a hit discloses its assumption | text contains `conditional`, `assumes`, `not certified`; JSON has `reuse_assumption` |
| a native run claims nothing | `reuse_assumption` is `null` |
| argv and working directory | forwarded exactly (`pwd` plus `alpha|beta|`) |
| signal-terminated child | JSON `exit_code` is `-1` |

## 5. Findings the gate produced

1. **A signal-terminated child is reported correctly but its shell status is masked.** The report says
   `exit_code: -1` (Rust's `ExitStatus::code()` for a signal), and `main` clamps that to `0`, so a
   caller shelling out to TraceJIT sees success for a killed child. This is **pre-existing on every
   path** — the traced path uses the same convention — and is **not** introduced by this patch. It is
   pinned by a test so the report cannot claim otherwise, and it is left unfixed because changing it
   alters engine-wide exit-status semantics and belongs with the next release's compatibility review.
2. **The README examples described the old default.** `tracejit run -- echo hello` was documented as
   "Executed … then Reused"; on this line it is `Skipped`. The genuine-compression demo relied on
   `--contract allocator-entropy-v1` alone, which is now also `Skipped`. Corrected: the demo and the
   tool summary now state `--admission always` where reuse is intended, and the quick-start says
   "Skipped: run natively, nothing admitted".
3. **`docs/CACHE_MIGRATION.md` described behaviour this patch changes.** It stated that an ordinary
   invocation "still opens the cache and records one admission-cost row". It now states the opposite
   and explains that an untouched store is expected.

## 6. Gates: run and not run

| gate | status |
| --- | --- |
| `cargo fmt --all -- --check` | pass |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | pass |
| `cargo test --workspace --no-fail-fast` | **pass** (`WORKSPACE_EXIT=0`, 22 suites) |
| `cargo test -p tracejit-cli --test linux_integration -- --test-threads=1` | **pass** (90 tests, `INTEGRATION_EXIT=0`) |
| `cargo build --workspace --release` | pass (1 m 33 s) |
| property probe P3–P7 | pass (P5 n/a) |
| hosted CI | **not executed** — no runner, no credentials |
| enforcement (`--enforce`, seccomp + Landlock) | **not exercised** — Landlock is absent on this host |
| descriptor/`CLONE_FILES` matrix, restore-fault matrix | **not run** — engine-change budget |
| MSRV 1.85 build | **not run** — only Rust 1.100.1 installed |

## 7. Verdict

The corrective branch is **release-ready on the measured properties**, with the unexecuted gates
listed above. Recommended: publish `v0.3.0-beta.2` from `release/v0.3.0-beta.1` ← `phase12/corrective-gate`
after the integration suite and hosted CI both report green. **Not published here** — publication
requires explicit authorization that has not been given.

Residual risk: the fix is a policy default and a cache-free native path, not sound conditional reuse.
`--admission always` still serves the same class of record, and the disclosure line now says so on
every hit.
