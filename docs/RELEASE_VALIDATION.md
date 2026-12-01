# Corrective release validation

Base: `9f07f7b` (`v0.3.0-beta.1`).
Branch: `fix/public-hidden-channels`. Independent of every research change, including the persistent
session and generation store.

## Files changed against the tag

```
Cargo.toml                                      clap "env" feature
crates/tracejit-cli/src/main.rs                 --admission default never, TRACEJIT_ADMISSION,
                                                reuse-assumption disclosure (text and --json)
crates/tracejit-core/src/lib.rs                 native path for Admission::Never opens no cache
crates/tracejit-cli/tests/phase9_default_admission.rs      new
crates/tracejit-cli/tests/phase10_admission_precedence.rs  new
crates/tracejit-cli/tests/phase12_native_cache_independence.rs  new (cache-state matrix)
crates/tracejit-cli/tests/linux_integration.rs  harness opt-in
crates/tracejit-cli/tests/phase_d_verification.rs           harness opt-in
scripts/phase_k4_restore_fault.sh               harness opt-in
benchmarks/oracle/independent_obs.py            oracle opts into reuse; binary discovery honours TRACEJIT_BINARY/PATH
docs/CORRECTIVE_RELEASE_NOTES.md                new
docs/CACHE_MIGRATION.md                         new
docs/RELEASE_VALIDATION.md                      this file
```

No safety check was removed and no record format changed.

## Evidence

`benchmarks/research/generations10/corrective/reproduce.py` builds the Phase 6 hidden-channel fixture
and runs three ordinary invocations per channel.

| binary | decisions (`rdtsc`, `auxv`, `addr`) | incorrect reuse |
|---|---|---|
| `9f07f7b` | Executed/Reused/Reused (all) | yes |
| `v0.2.0-beta.1` | Executed/Reused/Reused (all) | yes |
| this branch | Skipped (all) | no |

## Tests

- `phase9_default_admission`: the default never admits; the opt-in path still reuses.
- `phase10_admission_precedence`: flag beats environment both ways; environment supplies the policy
  when no flag is given; unknown values fail closed; default preserves streams and exit status.
- `phase12_native_cache_independence`: an uncreatable, read-only, file-occupied, SQLite-corrupt and
  untrusted cache root all leave native stdout, stderr and exit status unchanged; the default path
  creates no cache; explicit reuse still fails loudly; a hit discloses its conditionality; argv,
  working directory and a signal-terminated child are reported rather than masked.
- The existing integration and restore-fault harnesses pass with an explicit
  `TRACEJIT_ADMISSION=always`.
- The independent Obs oracle now sets `TRACEJIT_ADMISSION=always` itself and resolves the binary
  through `TRACEJIT_BINARY`, then `PATH`, then the repository targets. Before this, the oracle test
  either failed to find a binary built outside the repository or measured a run that never reused.

## Gates

Local only: `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets --all-features --
-D warnings`, `cargo test --workspace`. Results are reported in the phase report; hosted CI was not
executed, and no non-x86_64 platform was tested.

## Not validated

- Hosted CI and MSRV compilation.
- The claim "older releases are affected" for `v0.1.0`/`v0.1.1`: source evidence only.
- Any behaviour on a host with Landlock/seccomp available.

## Reviewing this patch

Read `crates/tracejit-cli/src/main.rs` only: the reviewable surface is one attribute and its
documentation. Everything else is tests and prose.
