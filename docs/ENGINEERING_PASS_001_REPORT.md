# TraceJIT engineering pass 001

Baseline SHA: `6657b399f332f2d63a0da39ceeea5d87a46fa305`. This pass changes no Rust file, so
the candidate tree differs from the baseline only in benchmarks, docs and one workflow; the exact
candidate commit is the head of the pass branch, listed by

```bash
git log --oneline 6657b399..engineering/freebuff-major-pass-001
```

Branch: `engineering/freebuff-major-pass-001`, created from that revision of `main`.
PR URL: none. Not pushed (no GitHub credentials in this environment), so **no CI workflow ran**.
Version: `0.3.0-beta.1`; nothing is tagged, published or released.

Environment: Linux `7.0.0-38-generic` x86_64, glibc 2.39 (`2.39-0ubuntu8.12`), 2 vCPU,
overlayfs for `/tmp`, ext4 for `/workspace`. Rust 1.100.1 (`rust-toolchain.toml` asks for
`stable`; 1.89.0, the MSRV, was installed as well). `tracejit doctor`: `ptrace yes`,
`seccomp yes`, `landlock abi 8`, `proven yes`, `runtime allocator-entropy-v1 audited
(8cebda42d140fc2b09639f8b13a5d5f2e617ef09)`.

Exercised: ptrace tracing, `allocator-entropy-v1`, BLAKE3 CAS, SQLite, guard validation,
transactional restore, recovery from an interrupted restore. **Not exercised:** `--enforce` /
`PROVEN` lifecycle, and the controlled `compiler-runtime-v1` contract.

## 1. Production implementations

### 1.1 `benchmarks/differential/fuzz.py`: the harness could pass vacuously (reproduced, fixed)

On this host every workload in that corpus is refused as `Nondeterministic` (`getpid`), and the
harness reported:

```
$ python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/baseline/differential
{"cases": 108, "statuses": {"ok": 108}, "incorrect_hits": 0}
RESULT differential PASS                # exit 0
observed_reuse_cases: 0
```

108 cases, zero hits, every refusal labelled `ok`. A run that never observes a hit cannot
validate a hit, so `PASS` there claimed nothing.

Fix of the cause: a refusal is now `refused-or-retraced` and `ok` requires `Reused`; a refusal
whose bytes differ from the fresh native execution is `INCORRECT_RUN` and fails the run; the
artifact records `observed_reuse_cases` and `vacuous`; the run prints `VACUOUS`; and
`--require-reuse` makes it exit 1.

Verified: default → `PASS`, `"vacuous": true`, `VACUOUS` on stderr, exit 0; with
`--require-reuse` → `RESULT differential FAIL`, exit 1.

CI: `.github/workflows/research-differential.yml` now passes `--require-reuse` to the shell
corpus and runs the C corpus below for seeds 7 and 29. On a runner that refuses the shell
corpus the differential job therefore fails instead of passing vacuously; the C corpus carries
the correctness validation there. That has **not** been observed on a hosted runner.

### 1.2 `benchmarks/pass001/adversarial.py`: new non-vacuous adversarial corpus

Every workload is a `cc -O0` C fixture that reaches `Guarded` and reuses under
`allocator-entropy-v1`; the oracle is a **fresh native twin workspace**, never TraceJIT's own
report; `Obs` is stdout bytes, stderr bytes, exit status, output-file content, existence,
**kind** (`file`/`directory`/`symlink`/`absent`) — a digest alone cannot tell a file from a
directory. The positive control must reuse (`--require-reuse`).

Result on three seeds (7, 29, 20261203), each re-run after the review's corrections:
**0 incorrect hits, 0 incorrect runs, 0 harness errors, 3 observed reuses per run.** A refusal
is still compared against the native twin, so a refusal that served stale bytes would be
`INCORRECT_RUN`, not a pass.

Provenance is recorded and checkable: all three committed artifacts show `tree_dirty: false`
and `commit: a41e92b`, and `own_evidence_uncommitted` separately lists the earlier seeds'
artifacts that were still being written when the later seeds ran. Treating those as source
drift was a defect in the harness, not in the evidence, and is why the two lists are now
separate.

| Axis | Case | Observed `cache_decision` | Result |
| --- | --- | --- | --- |
| control | `positive_control_unchanged` | `Reused` | bytes equal |
| 1 | `content_same_size_restored_mtime` | `Deoptimized` | correct retrace |
| 4 | `hard_link_alias` (same inode, same size, mtime restored) | `Deoptimized` | correct |
| 5 | `negative_dependency_appears` | `Deoptimized` | correct |
| — | `partial_write_prestate` (tail is an input) | `Deoptimized` | correct |
| 6 | `directory_replaced` | `Deoptimized` | correct |
| — | `output_deleted_before_reuse` | `Reused` | correct |
| — | `output_replaced_by_directory` | `Ineligible` | refused before the record |
| 7 | `read_permission_withdrawn` | `Deoptimized` | correct |
| 11 | `cas_corruption` (largest object = the output artifact) | `Executed` | retraced, correct |
| 9 | `environment_changed` | `Executed` | identity mismatch, correct |
| 8 | `inherited_stdin_5_then_5` | `Reused` | correct |
| 8 | `inherited_stdin_5_then_0` | `Executed` | correct |

Two limits of this corpus, both found by review and not by the corpus itself.

* **The advisory's first correction was itself inverted, and is corrected here.** An earlier
  revision of this section said the metadata guard is decisive and the content hash is never
  reached, because `FileFingerprint` includes `changed_ns`. Reproduced against the binary:
  `pair()` returns a metadata failure when the fingerprint moves, and `validate_all` then
  falls back to the hash when `metadata_change_allows_hash_fallback` holds — mode, uid and gid
  unchanged, which is exactly an in-place content write. The engine reports
  `guards.failure.reason: "file content changed"` with the recorded and actual SHA-256 for
  axis 1. **So the content-hash guard is decisive on this host and the metadata guard is
  not.**
* **The artifact's `decision_reason` cannot attribute a guard failure.** The visible value is
  the engine's top-level summary `"cached execution deoptimized"`; the per-guard failure is
  `guards.failure`. `run_case` now records it as `guard_failure`, and the corpus is re-run
  after the change; artifacts written before it carry the coarse reason only.
* **A separate ad-hoc probe reported `Reused` under `--guard-mode fast` for the same
  mutation.** The repository's
  `fast_guard_mode_still_deoptimizes_on_a_content_change` asserts the opposite and **passes**
  on this build:

  ```bash
  cargo test --locked -p tracejit-cli --test linux_integration -- \
    fast_guard_mode_still_deoptimizes_on_a_content_change --nocapture   # ok
  ```

  So the probe is not reported as a defect. It shared one cache directory across guard
  modes, which is the likely confounder, and the engine's own test is trusted over it.
* `output_replaced_by_directory` is refused **before** the record is considered
  (`run_direct`, `Ineligible`), so it pins the pre-candidate path, not the restore's
  pre-condition. Its `decision_reason` is recorded.

### 1.3 `benchmarks/pass001/decompose.py` and `startup_probe.c`

Three arms per workload, interleaved in randomized order, 30 samples each, on a primed cache:
`native` (direct execution), `hit` (instrumentation off), `profiled` (`TRACEJIT_PHASE_TIMING=1`).
For every profiled sample the phase file and `runtime_ns` of **that same run** are captured, so
the component ratios are per-sample and are reported as median with the sample range.

Two accounting errors were found and fixed in this harness before any number was reported:

1. `runtime_ns` starts at `let started = Instant::now()` in `crates/tracejit-core/src/lib.rs`,
   **after** `find_candidates` and **before** the candidate loop. `sqlite_query_ns` is therefore
   before `runtime_ns`, while `record_decode_ns` is accumulated inside the loop and is **inside**
   it. The first version of the file listed decode as pre-runtime and published a "residual"
   that was exactly the decode, mislabelled.
2. Dividing every sample's component by one common median runtime produced ratios above 100%,
   which is impossible inside one run. The ratios are now per-sample.

## 2. Research-only implementations

None. `crates/tracejit-reuse` and `research/` were not touched or promoted.

## 3. Reproduced bugs and counterexamples

1. **`fuzz.py` vacuous PASS** — reproduced and fixed above.
2. **`process_startup_ns` is a quantized upper bound** (already documented in
   `docs/REAL_WORLD_BENCHMARK_PROTOCOL.md` §4.4 and `docs/PHASE_AA1_AUDIT.md`; this pass
   measured the consequence). Field 22 of `/proc/self/stat` is in clock ticks: at 100 Hz the
   estimate is `true + uniform[0, 10 ms)`. Measured with    the committed
   `benchmarks/pass001/startup_probe.c`: across the three committed runs it reports
   **4.719–5.808 ms** while the whole fork+exec+run wall clock of the same program is
   **0.382–0.457 ms**, and `tracejit --version` is 0.67–0.78 ms. A naive sum of the phase
   struct therefore **exceeded the wall clock** (11.92 ms of phases in a 9.94 ms hit). It is
   reported separately and never summed.
3. **Accounting traps, not product bugs** (above): the `runtime_ns` interval, and per-sample
   ratios.

## 4. Fixed bugs and regression tests

* `fuzz.py` vacuity gate, status separation and `INCORRECT_RUN`. The regression is the
  harness: `--require-reuse` exits 1 on a refusal-only host, and the default exits 0 while
  printing `VACUOUS` and recording `"vacuous": true`.
* No engine bug was found, so no engine regression test was added and no engine file changed.

## 5. Baseline versus candidate performance

`copy` fixture, 30 samples per arm, primed cache, interleaved. Median, with dispersion.

Three runs of the same 30-sample code are committed verbatim under
`benchmarks/results/pass001/decompose/run-{1,2}` and `decompose/` (run 3, the headline). Each
records `tree_dirty: false` and the commit it ran on, so every number below can be checked
from the repo rather than taken on trust. `samples.json` holds every raw sample.

| Run | Workload | native | hit (IQR, p95) | hit/native |
| --- | --- | --- | --- | --- |
| 1 | `copy-1KiB` | 0.568 ms | 5.945 ms (2.233, 9.661) | **10.47× slower** |
| 1 | `copy-1MiB` | 0.903 ms | 9.436 ms (2.438, 15.950) | **10.45× slower** |
| 2 | `copy-1KiB` | 0.593 ms | 8.106 ms (4.544, 14.867) | **13.68× slower** |
| 2 | `copy-1MiB` | 1.060 ms | 10.355 ms (2.942, 24.256) | **9.77× slower** |
| 3 | `copy-1KiB` | 0.630 ms | 5.789 ms (0.930, 13.574) | **9.18× slower** |
| 3 | `copy-1MiB` | 0.960 ms | 12.284 ms (6.048, 22.224) | **12.79× slower** |

So the ratio is **9.18–13.68×** across six measurements of unmodified code, and the
conclusion below holds in every one, including the fastest: even the best run is ~9× slower
than direct execution, and nothing removable reaches the gate. Quoting one run as *the* result
would be cherry-picking, so the range is the result.

Instrumentation cost (`profiled − hit`, paired medians): **+4.4%, +9.7%, +3.6%, −1.1%, +5.3%,
+1.2%**. The sign is not stable, so the phase clock is noise at this scale rather than a
speedup or a cost; `PHASE_AA1_AUDIT` already says the instrumentation is not measurable that
way.

Inside `runtime_ns`, per-sample ratio, median with the sample range:

| Run | Workload | restore | guard validation | record decode | residual |
| --- | --- | --- | --- | --- | --- |
| 1 | `copy-1KiB` | 3.330 ms, **79.9%** [73.0–86.7] | 0.681 ms, 16.3% | 3.4% | 0.1% |
| 1 | `copy-1MiB` | 6.280 ms, **83.0%** [59.1–90.9] | 0.980 ms, 14.5% | 2.1% | 0.0% |
| 2 | `copy-1KiB` | 5.512 ms, **85.4%** [69.3–93.8] | 0.651 ms, 11.2% | 2.5% | 0.1% |
| 2 | `copy-1MiB` | 6.017 ms, **82.5%** [54.3–93.7] | 1.081 ms, 15.0% | 2.1% | 0.0% |
| 3 | `copy-1KiB` | 3.057 ms, **79.1%** [76.8–88.7] | 0.670 ms, 16.8% | 3.5% | 0.1% |
| 3 | `copy-1MiB` | 9.201 ms, **88.8%** [60.2–94.8] | 0.931 ms, 9.6% | 1.5% | 0.0% |

`runtime_ns` median 3.881–6.324 ms (1 KiB) and 7.902–10.314 ms (1 MiB). The residual never
exceeds 0.1%, so the additive model is complete on the intervals the code uses. The
dispersion is real (restore's p95 fraction reaches 93–95% while its low sample is 54–77%) and
is why no single number is quoted as the breakdown.
Pre-runtime: 0.677/0.625 ms total (identity 0.12, SQLite open 0.10, schema 0.19, query 0.21,
lookup key 0.003). `present`: 0.046/0.036 ms. `process_startup_ns` reported 8.849/4.508 ms
— an upper bound, never summed.

Amdahl: `1 / (1 - f)`, so the 1.10× threshold means `f >= 0.0909`. Above the gate in every
run: `cas_restore_ns` (4.78×/8.93× ceiling in run 3; 4.2–8.9× across runs) and
`guard_validation_ns` (1.20×/1.11× in run 3). **Both are the contract's own verification and
restoration and neither may be eliminated**, so no component above the gate is removable;
every other component is below it (decode 1.04×, stdio 1.00×, residual 1.00×, pre-runtime
0.63–0.68 ms total). **Conclusion: a warm hit is 9–14× slower than direct execution for
these workloads on this host, and this pass ships no performance optimisation because the
measurement rejects every candidate.**

## 6. Workload eligibility

`python3 benchmarks/realworld/census.py --runs 1 --warmups 1`: requested 32, attempted 29,
blocked missing tool 3, workload failed 1, **eligible 1 of 29 (3.45%), reused 1** (`/bin/true`).

Two aggregates that must not be conflated:

| Blocker (`blocker_ranking`) | Workloads | Workloads |
| --- | --- | --- |
| `randomness` | 6 | `ar`, `awk`, `cc-lint`, `dd`, `objcopy`, `perl` |
| `clock` | 5 | `ar`, `awk`, `cc-lint`, `dd`, `perl` |
| failed filesystem effect (`__pycache__`) | 4 | `python-csv-json`, `python-csv-json-seeded` |
| short pipe read | 2 | `shell-pipeline` |
| `process_identity` | 1 | `awk-codegen` |
| `system_information` | 1 | `cc-syntax-only-lint` |

| Unmodelled syscall observed | Workloads |
| --- | --- |
| `5: fstat` (descriptor metadata on an inherited fd 1) | 16 |
| `72: fcntl` | 5 |
| `98: getrusage` | 4 |

The dominant cause is `fstat` on an inherited stdout (16 of 29). Separately measured:
`wc`, `gzip -c`, `sed`, `cp` and `md5sum` refuse as `Nondeterministic` (`getpid`), and `cp`
also on `sendfile` (errno 95, unmodelled).

**No eligibility extension is implemented.** The highest-value blocker is the inherited
anonymous `fstat`: its inode is not stable, so a guarded answer would require re-checking an
identity TraceJIT cannot observe. Proposing it would relax the contract, so it is recorded in
the taxonomy instead.

## 7. Executed test commands and exit codes

```
./target/release/tracejit doctor                                    exit 0
cargo fmt --all -- --check                                          exit 0
cargo clippy --locked --workspace --all-targets --all-features -- -D warnings   exit 0
cargo test --locked --workspace --no-fail-fast                       exit 0 (332 test lines, 0 failed, 1 ignored)
cargo build --locked --workspace --release                          exit 0 (1m16s)
python3 benchmarks/differential/fuzz.py --seed 7 …                   exit 0 (PASS, VACUOUS, documented)
python3 benchmarks/differential/fuzz.py --seed 7 … --require-reuse    exit 1 (intended)
python3 benchmarks/pass001/adversarial.py --seed 7 --require-reuse     exit 0 (13 cases)
python3 benchmarks/pass001/adversarial.py --seed 29 --require-reuse    exit 0
python3 benchmarks/pass001/adversarial.py --seed 20261203 --require-reuse  exit 0
python3 benchmarks/pass001/decompose.py --samples 30                  exit 0
```

Not run, and why: `cargo test -p tracejit-cli --test linux_integration` alone (the same test
binary ran inside `cargo test --workspace`); `TRACEJIT_REQUIRE_PROVEN=1 cargo test -p
tracejit-sandbox` (no enforced lifecycle is claimed here); `scripts/check-version-consistency.sh`,
`benchmarks/phase_af/build_tables.py --check` (no version, publication or paper table touched).
**No CI workflow executed or passed.** No test was weakened, deleted or skipped.

## 8. Raw evidence

* `benchmarks/results/pass001/adversarial/adversarial-{7,29,20261203}.json`
* `benchmarks/results/pass001/decompose/decomposition.json` (run 3, the headline)
* `benchmarks/results/pass001/decompose/run-{1,2}/{decomposition,samples}.json`
* `benchmarks/results/pass001/decompose/samples.json` (every raw sample)
* `benchmarks/results/pass001/census/census-native.json`
* `benchmarks/results/pass001/baseline-gates.log`

Each adversarial artifact records the commit, the `sha256` of the binary it drove
(`5f6f64b0…`), the contract, the environment, the cc version, every case's native and actual
`Obs` as SHA-256 digests with kinds, the decision and its reason, and the seed. The
decomposition records every arm's samples, the per-sample ratios, the pre/post-runtime split,
the durability probe and the startup-quantization probe. Both scripts are deterministic from
their seeds.

## 9. Rejected approaches and negative results

1. **Remove the destination-directory `fsync` before the rename (`sync_staged_parents`).** It is
   provably redundant — a destination's directory entry becomes durable only after an fsync
   *following* the rename, and the staged temp's name is destroyed by the rename — but it is
   worth **0.0005 ms** (p95 0.002), i.e. ~0.01% of a hit. Rejected on measurement, so no
   crash-semantics change was made.
2. **Remove one of the restore's two `fdatasync` calls.** They are the dominant cost
   (0.51–3.36 ms median across runs, p95 0.58–8.21) and would be a 4–9× ceiling, but both
   are load-bearing: the
   staged-bytes sync makes the restored content durable, and the intent sync orders the
   write-ahead marker before the first backup link *and* names the backups so recovery can
   unlink them (without it, a killed writer leaves `nlink = 2` and the destination is refused
   permanently). Rejected by the correctness invariants.
3. **Add phase marks to attribute a residual.** The residual is 0.0–0.1% under the correct
   interval model. Nothing to attribute; no instrumentation was added.
4. **Support the inherited anonymous `fstat`.** Unstable identity; refused, and recorded in the
   taxonomy.
5. **Use one shared harness library instead of two scripts.** ~1,000 lines of new Python
   duplicate `COPY_C` and the env helpers, and `benchmarks/oracle/independent_obs.py` already
   has the fixtures. Not done in this pass (a refactor of a working oracle is a separate,
   reviewable change); it is the top quality follow-up.

## 10. Remaining correctness limitations (unchanged)

The validate-to-restore race (guards run once; a writer after them can serve stale bytes);
restored outputs keep their recorded mtime, so a `make`/`ar` chain can skip an archive update;
multi-output restoration is not crash-atomic (the intent forces refuse-and-retrace); observation
is ptrace-level, so a userspace influence that never crosses a modelled syscall is invisible;
`--enforce` cannot promote a producer that must find an absent output and recreate it with
`O_CREAT|O_EXCL`; `PROVEN` does not narrow the race. `--guard-mode fast` skips content hashing
by design.

## 11. Environmental blockers

* **No `strace`** (not installed, `apt-get` unavailable): the restore's own syscall split is
  unavailable, so its division between data movement and durability is an inference from a
  separate microbenchmark — not a measurement of the restore.
* The Rust toolchain is absent on a fresh checkout (checkpoints drop toolchains); 1.100.1 and
  1.89.0 were installed for this pass.
* Shared 2 vCPU host: overlayfs `fdatasync` varies by ~6× between runs, so the hit's own IQR is
  larger than most components. Single-run profiles are only usable as per-sample ratios.
* `output_replaced_by_directory` cannot reach the restore path on this build.
* No hosted CI run; the workflow change is unverified.

## 12. Claims that remain unverified

* No `--enforce`/`PROVEN` lifecycle was executed.
* The corpus is one host, deterministic seeds, one contract; it is not a proof and excludes
  concurrent mutation (the documented §11 boundary).
* Axes not covered at all: `renameat2(RENAME_EXCHANGE)` (covered by the Phase K2 oracle, not
  re-run here), shared writable mappings, and unmodelled failed syscalls other than
  `EPERM`/`EACCES`.
* "No incorrect hit on these 13 axes" is not "no incorrect hit".
* The 10–12× gap is this host's overlayfs; another filesystem may cost an fsync very
  differently, and the ratio is not a claim about other workloads.
* The CI change is not observed to run.

## 13. Independent review

```bash
cargo build --locked --workspace --release
./target/release/tracejit doctor

# 1. the vacuity fix (PASS by default but says VACUOUS; FAIL with the gate)
python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/diff
python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/diff --require-reuse   # exit 1

# 2. the adversarial corpus (13 cases, 3 reuses, 0 incorrect, exit 0)
python3 benchmarks/pass001/adversarial.py --seed 7 --require-reuse

# 3. the decomposition (per-component table, durability probe, startup probe)
python3 benchmarks/pass001/decompose.py --samples 30
```

To reproduce the original defect, check out `6657b399` and run
`python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/diff`: it prints
`RESULT differential PASS` with `observed_reuse_cases: 0` and every case `ok`.

## 14. Highest-value next implementation tasks

1. Have `PhaseTimings` own the interval model (one exported helper for which phases are inside
   `runtime_ns`), so a Python list cannot drift again.
2. Make the restore cheaper for an absent or overwritten destination, then measure it: this is
   the only component above the gate, and it is 78–87% of the hit.
3. Add a real syscall-level probe for the restore on a host with `strace` or an equivalent, to
   replace the durability inference with a measurement.
4. Add `renameat2(RENAME_EXCHANGE)` and a shared writable mapping case to the adversarial
   corpus, with a controlled oracle for the latter.
5. Collapse `pass001/adversarial.py` and `decompose.py` onto a shared fixture module that reuses
   `benchmarks/oracle/independent_obs.py`, halving the new Python.
