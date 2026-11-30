# Phase 5: semantic recovery and certified reuse

Scope of this round: Phase 5 sections 1, 2, 3, 4, 5, 7 and 23 — environment recovery, engine
reproduction, a causal refusal census, failed-effect semantics, a typed descriptor model, Python
eligibility, and the validation gate. Storage (sections 9–12), deep corpora and the mathematical
track (13–14), the independent certificate checker (15), crash-boundary injection (17), external
competitors (18) and the holdout campaign (19–20) were **not** attempted in this round; every one
of them is listed as untested in §9 rather than implied.

Baseline: `a57e7c2` (`research/immutable-generations`). `main` is `abc3198` and the published
`v0.3.0-beta.1` is untouched.

---

## 1. Environment recovery (VERIFIED FACT)

The previous round could not compile the product at all. That block is gone.

| item | value |
| --- | --- |
| `rust-toolchain.toml` | `channel = "stable"`, `profile = "minimal"`, components `clippy`, `rustfmt` |
| MSRV | `rust-version = "1.85"` in `Cargo.toml` |
| installed toolchain | `rustc 1.100.1 (20ddd0171 2026-11-25)`, `cargo 1.100.1 (3acc79c0c 2026-11-05)` |
| installation | user-local `rustup` (`--no-modify-path`, `~/.cargo/bin`), no administrative access |
| first build | `cargo build --release --workspace`: success, 2 m 17 s cold |
| compiler | `cc`/`gcc` 13.3.0, GNU Make 4.3, pkg-config 1.8.1 |
| runtime | Python 3.12.3, zstd 1.5.5, git 2.43.0, glibc 2.39 |

Still unavailable, with the exact reason rather than "could not install": the account is uid
`206223326` with `CapEff=0` and `NoNewPrivs: 1`, so `sudo` refuses and `apt-get install` cannot
fetch `firebuild`, `ccache`, `hyperfine`, `strace`, `perf`, `xdelta3`, `samtools`, `minimap2` or
`seqkit`. That is a host limitation, not a repository one; CI runners are the supported path for
those. Evidence: `benchmarks/results/generations5/environment.json`.

## 2. The engine reproduces (VERIFIED FACT)

Built from `a57e7c2`, `tracejit 0.3.0-beta.1`, release profile, sha256
`5af3330cc48f78c3651564ff540a2128639d3ffc0c5f4e2911b4fb6fe67f4064`.

| check | result |
| --- | --- |
| `cargo fmt --all -- --check` | pass |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | pass |
| `cargo test --workspace` | pass (no failures; 46 cache, 21 trace, 23 effects, 39 guards, 59 core, 8 sandbox, …) |
| `cargo test -p tracejit-cli --test linux_integration` | **90/90 pass**, 34.2 s |
| seven generation-contract regressions | covered by that suite (`RESULT … PASS` lines) |
| rename/unlink, descriptor sanitizer, guarded genomics, IR/CPython refusal behaviour | reproduced |

The harness in this round is the product binary itself. No Python prototype binary was used for any
number recorded below, and no stale artefact was reused: every cache directory was created empty
for the arm that measured it.

## 3. Causal refusal census (EMPIRICAL FINDING)

Before any change, on this host:

| workload | class | reasons | composition |
| --- | --- | --- | --- |
| `python3 -I prog.py` | UNKNOWN | 47 | 44 × failed `openat` EACCES on `__pycache__` (22 target names × temp + final), 3 × `fcntl F_GETFD` on fds 0/1/2 |
| `python3 -I -B -c 'import asyncio,email,json,unittest; …'` | UNKNOWN | 43 | same two classes |

Both classes are **independently unsupported semantic classes**, not repeats of one root cause:

* The failed `openat` calls are CPython's bytecode-cache writer probing `/usr/lib/python3.12/**/__pycache__`,
  which the tracee's credentials cannot write. Their `errno` is EACCES; the tracer recorded no
  explanation, so the execution was `UNKNOWN`. Erasing them (the `-B` / `pycache_prefix` variants
  measured last round) removed the *symptom* and left the class.
* The `F_GETFD` calls are descriptor-state queries about the three standard descriptors, which the
  tracer refused because it had no model of where those descriptors come from.

Applying the Phase 5 decision procedure to each class:

| class | effect of removing it |
| --- | --- |
| failed-create EACCES | **B — reveals another independent blocker** (the descriptor queries), and the last remaining blocker is genuine runtime nondeterminism |
| `F_GETFD`/`F_GETFL` on fds 0–2 | **A — restores eligibility for the class**, but CPython still does not become certifiable |
| remaining (getrandom, monotonic/realtime clock, `gettid`) | **D — cannot safely restore eligibility without a control contract**; these are real observations |

## 4. What was implemented

Two engine changes and one newly discovered defect repair. Details in
`FAILED_EFFECT_CONTRACT.md`, `DESCRIPTOR_STATE_SPEC.md` and `SEMANTIC_RECOVERY.md`.

1. **`Guard::FailedOpen` / `ReadEffect::FailedOpen`** — a failed `open` is admitted only when
   discretionary access control explains the failure and can be re-established without repeating the
   call. Recorded state: parent fingerprint, target fingerprint or absence, flags, `errno`, credential
   digest, denial basis. Re-validated from live metadata, ACL absence, capability set and the DAC
   predicate; never by retrying the `open`.
2. **`Guard::DescriptorFlags` / `ReadEffect::DescriptorFlags`** — `fcntl` queries about the three
   standard descriptors are recorded with their *origin*. Descriptor 0 is inherited from whoever
   started TraceJIT: the observed value is an input, re-observed with the same `fcntl` at replay.
   Descriptors 1 and 2 are the capture pipe TraceJIT constructs: the value must equal what that
   construction produces (`F_GETFD → 0`, `F_GETFL → O_WRONLY`) or the execution is refused.
   Descriptors above 2 remain `UNKNOWN`.
3. **Output precondition (newly discovered defect, pre-existing)** — when a HIT needed to restore an
   output whose destination was absent, the restore staged its temporary file in the destination
   directory. If that directory had since become read-only, the failure surfaced as
   `CacheError::Io` and **aborted the user's command** instead of deoptimizing. The precondition now
   proves the directory still permits creating an entry (`faccessat2` with `AT_EACCESS`), so the
   failure becomes a deoptimization and the command runs. Reproduced and repaired; regression test
   `restoration_refuses_a_directory_that_no_longer_permits_creating`.

## 5. Measurements (EMPIRICAL FINDING)

Baseline arm: worktree of `a57e7c2`, rebuilt to sha256 `5af3330c…`. Phase 5 arm: working tree,
sha256 `1d966952a6939a7f16cce08c86dbf3360d08921ea6c447bcd820a7b1ac442ab7`. Same host, same argv,
fresh cache per arm; every arm is executed twice and the second run is the reuse attempt.

| workload | arm | class | reasons | cold | warm |
| --- | --- | --- | --- | --- | --- |
| `python3 -I prog.py` | baseline | UNKNOWN | 47 | Ineligible | Executed |
| | phase 5 | NONDETERMINISTIC | **4** | Ineligible | Executed |
| `python3 -I -B -c 'import asyncio,email,json,unittest; …'` | baseline | UNKNOWN | 43 | Ineligible | Executed |
| | phase 5 | NONDETERMINISTIC | **4** | Ineligible | Executed |
| denied-create fixture (C, contract `allocator-entropy-v1`) | baseline | UNKNOWN | 2 | Ineligible | Executed |
| | phase 5 | **GUARDED** | 2 | Executed | **Reused** |
| `gzip -6 -c prog.py` (control) | baseline | GUARDED | 2 | Executed | Reused |
| | phase 5 | GUARDED | 2 | Executed | Reused |

Adversarial sequence over one cache (child stdout and the cache decision a user sees):

| step | cache | child stdout |
| --- | --- | --- |
| cold, parent directory mode 0555 | MISS | `denied 13` |
| immediate repeat | **HIT** | `denied 13` |
| parent becomes 0755 | **DEOPT** (executed) | `created` |
| parent 0555 again, target removed | HIT | `denied 13` |
| immediate repeat | HIT | `denied 13` |

Interpretation, stated as narrowly as the data supports:

* **CONDITIONAL RESULT.** A denied create is now certifiable and reused, *within* the recorded
  discretionary state. The record is withdrawn the moment the parent permits creating again, and the
  re-execution observes the new outcome. This is one newly certified workload, and it is a purpose
  built fixture, not a benchmark workload.
* **VERIFIED FACT.** CPython's refusal composition changed from an unmodelled-effect list to four
  genuine runtime observations. No CPython workload became eligible; that is a *correct refusal*
  improvement, and it must not be reported as coverage.
* **VERIFIED FACT (control).** `gzip` behaviour is unchanged in either arm, so the change did not
  buy eligibility by widening what is admitted.

## 6. Correctness work

New tests (all passing):

* `tracejit-guards`: five unit tests over the two new guards — holds while the parent still denies;
  refuses when the target appears; refuses under unbound credentials; a capture descriptor holds
  only its constructed values and refuses an unmodelled query; an inherited descriptor record is
  re-observed against the live `fcntl` answer rather than trusted.
* `tracejit-cache`: `restoration_refuses_a_directory_that_no_longer_permits_creating`.
* `tracejit-cli` integration: `a_denied_create_is_certified_and_reused`,
  `a_denied_create_withdraws_when_the_directory_becomes_writable`,
  `a_stdin_descriptor_query_is_guarded_against_a_different_open_mode`.
* `tracejit-trace`: the pre-existing `fcntl_flag_queries_refuse_inherited_descriptors` was updated.
  It pinned a *reverted* promotion to `PendingSyscall::None` (no record, no guard). The replacement
  is a different mechanism — a recorded value with a replay re-observation — and the test now pins
  that, plus the retained refusal for descriptors above 2.

Counterexample accepted as a limitation: the parent's *timestamps* are deliberately not compared
(only device, inode, mode, uid, gid). Creating a sibling file moves the directory's `mtime` without
changing whether an entry can be created, so comparing it would deoptimize for an irrelevant change.
The target's absence is checked directly instead.

## 7. Negative and inconvenient findings

* Removing the two semantic classes did **not** make CPython reusable. The remaining reasons are
  entropy and clocks. Anyone reporting "Python now works" from the reason-count drop alone would be
  wrong; the classification stayed `cache_eligible() == false` in every Python arm.
* `GLIBC_TUNABLES=glibc.malloc.tcache_count=0` does not suppress glibc's 8-byte `tcache_key`
  `getrandom` probe on this build. The fixtures that must classify natively therefore avoid
  `malloc` entirely (`write(2)` only). This contradicts a comment carried in the integration suite
  and should be corrected where it matters.
* The output-precondition defect is reachable in ordinary use (any output directory that later
  becomes read-only) and was not previously reported.

## 8. Promotion position

Both semantic changes exist in the Rust implementation, are documented, pass
`cargo fmt --check`, `cargo clippy -D warnings`, `cargo test --workspace` and the 93-test
integration suite, and add their own counterexample regressions. No incorrect hit was observed in
any arm. They are **eligible to be proposed** for promotion. Nothing was merged into `main`, no
release was made, and `v0.3.0-beta.1` is unchanged.

## 9. Hypothesis ledger

| id | hypothesis | status |
| --- | --- | --- |
| H1 | a typed descriptor model resolves previously unsupported Python refusal classes without weakening the contract | **SUPPORTED** (class resolved, guarded, tested) |
| H2 | a narrow failed-effect model or controlled runtime enables safe admission of previously refused workloads | **SUPPORTED for the narrow DAC class**; does not reach CPython |
| H3 | a Rust-native exact verifier reduces the 29.5 ms verification latency | **NOT TESTED** this round |
| H4 | eliminating redundant physical representations reduces retained storage | **NOT TESTED** |
| H5 | bounded adaptive delta storage beats whole-file CAS | **NOT TESTED** |
| H6 | adaptive checkpoints improve the storage/reconstruction frontier | **NOT TESTED** |
| H7 | low-rank/spectral mutation models improve candidate selection after maintenance costs | **NOT TESTED** (still blocked: no deep corpora) |
| H8 | an independent certificate checker catches malformed or inconsistent certificates | **NOT TESTED** |
| H9 | deterministic crash-boundary tests reveal additional process-interruption defects | **NOT TESTED** |

## 10. Outstanding blockers

* CPython still cannot be certified: `getrandom`, `CLOCK_MONOTONIC`, `CLOCK_REALTIME`, `gettid` are
  genuine observations. A controlled-runtime contract for a pinned CPython build is the only honest
  route, and it is a new contract, not an exception to this one.
* ACL-specific counterexamples (`setfacl`), capability changes, and user-namespace tests were not
  executed: no `setfacl`, no privilege to change capabilities. The guard refuses when an ACL is
  present or unreadable, which is asserted by construction, not by an executed ACL test.
* Storage, packed generations, the certificate checker, crash injection and external competitors
  remain where the previous round left them.

## 11. Reproduce

```bash
# toolchain (user-local, matches rust-toolchain.toml)
sh /tmp/rustup-init.sh -y --no-modify-path --profile minimal --default-toolchain stable \
  --component clippy,rustfmt

cargo build --release --workspace
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features -- -D warnings
cargo test --workspace
cargo test -p tracejit-cli --test linux_integration

# baseline arm for the A/B numbers above
git worktree add /tmp/base5 a57e7c2
(cd /tmp/base5 && cargo build --release -p tracejit-cli)
```

The measuring script and its raw output are `benchmarks/results/generations5/semantic-ab.json`;
the host and toolchain manifest is `benchmarks/results/generations5/environment.json`.
