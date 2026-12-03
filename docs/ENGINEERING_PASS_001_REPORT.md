# TraceJIT engineering pass 001

Baseline and candidate SHA: `6657b399f332f2d63a0da39ceeea5d87a46fa305` (the pass makes no
Rust change, so candidate and baseline are the same revision).
Branch: `engineering/freebuff-major-pass-001`, created from that revision of `main`.
PR URL: none (not pushed; no GitHub credentials in this environment).
Version: `0.3.0-beta.1`. Nothing is tagged, published or released.

Environment: Linux `7.0.0-38-generic` x86_64, glibc 2.39 (`2.39-0ubuntu8.12`), 2 vCPU
overlayfs root, ext4 `/workspace`. Rust 1.100.1 (the workspace pins `rust-toolchain.toml`
to `stable` with a 1.89 MSRV; 1.89.0 was installed and the workspace builds on 1.100.1).
`tracejit doctor`: `ptrace yes`, `seccomp yes`, `landlock abi 8`, `proven yes`,
`runtime allocator-entropy-v1 audited (8cebda42…)`.

Supported capabilities actually exercised: ptrace tracing, the allocator-entropy-v1 contract,
BLAKE3 CAS, SQLite, guard validation, transactional restore, recovery from an interrupted
restore. Not exercised here: `--enforce`/`PROVEN` (doctor reports the capability, but no
enforced lifecycle was run in this pass), controlled compiler-runtime contract.

## 1. Production implementations

### 1.1 `benchmarks/differential/fuzz.py` — the harness could pass vacuously (fixed)

Reproduced defect. On this host every workload in that corpus is refused as
`Nondeterministic` (`getpid`), and the harness reported:

```
$ python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/baseline/differential
{"cases": 108, "statuses": {"ok": 108}, "incorrect_hits": 0}
RESULT differential PASS            # exit 0
observed_reuse_cases: 0
```

108 cases, zero hits, and every refusal was labelled `ok`. A run that never observes a hit
cannot validate a hit, so `PASS` there claimed nothing.

Fix (cause, not the test):

* a refusal is now `refused-or-retraced`, never `ok`; `ok` requires a `Reused` decision;
* a refusal whose bytes differ from the fresh native execution is `INCORRECT_RUN` and fails
  the run (it is a replayed stale result, not a pass);
* the artifact carries `observed_reuse_cases` and `vacuous`; the run prints `VACUOUS` on
  stderr, and `--require-reuse` turns it into a failure.

Verified:

```
$ python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/baseline/differential
..."vacuous": true  →  RESULT differential PASS      # exit 0, now says VACUOUS
$ python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/baseline/differential --require-reuse
...  →  RESULT differential FAIL                     # exit 1
```

### 1.2 `benchmarks/pass001/adversarial.py` — new non-vacuous adversarial campaign

A new harness, because the existing one cannot reach a hit on this host. Every workload is a
`cc -O0` C fixture that reaches `Guarded` and reuses under `allocator-entropy-v1`; the oracle
is a **fresh native twin workspace** (never TraceJIT's own report), and `Obs` is the
contract's tuple: stdout bytes, stderr bytes, exit status, output-file content and existence.

The positive control is required (`--require-reuse`), so the campaign cannot pass by
refusing everything. Axes covered, each mutation applied identically to both twins:

| Axis | Case | Expected | Observed (seed 7 / 29 / 20261203) |
| --- | --- | --- | --- |
| control | `positive_control_unchanged` | reuse | `Reused`, correct bytes |
| 1 | `content_same_size_restored_mtime` | refuse | `Deoptimized`, then correct |
| 4 | `hard_link_alias` (rewrite the inode, restore mtime) | refuse | `Deoptimized`, correct |
| 5 | `negative_dependency_appears` | refuse | `Deoptimized`, correct |
| — | `partial_write_prestate` (tail is an input) | refuse | `Deoptimized`, correct |
| 6 | `directory_replaced` | refuse | `Deoptimized`, correct |
| — | `output_deleted_before_reuse` | either | `Reused`, correct |
| — | `output_replaced_by_directory` | refuse | `Ineligible`, correct |
| 7 | `read_permission_withdrawn` | either | `Deoptimized`, correct |
| 11 | `cas_corruption` | refuse | re-executed, correct |
| 9 | `environment_changed` | either | re-executed (identity mismatch) |
| 8 | `inherited_stdin_5_then_5` | reuse | `Reused`, correct |
| 8 | `inherited_stdin_5_then_0` | refuse | re-executed, correct |

Result on three seeds: **0 incorrect hits, 0 incorrect runs, 0 harness errors, 3 observed
reuses each**. No correctness defect was found. That is reported as a result, not as a pass by
default: each refusal was still compared against the native twin, so a refusal that served
stale bytes would have been `INCORRECT_RUN`, not `ok`.

### 1.3 `benchmarks/pass001/decompose.py` — fresh paired decomposition

Three arms per workload, interleaved in a randomized order, 30 samples each, on a *primed*
cache: `native` (direct execution), `hit` (instrumentation off), `profiled`
(`TRACEJIT_PHASE_TIMING=1`). `profiled − hit` is the measured instrumentation cost.

The phase breakdown and the `runtime_ns` it divides are taken from **one** instrumented run.
Mixing a phase file from one execution with another execution's `runtime_ns` produced a
decomposition larger than the wall clock; that was my first version of this script and it was
wrong, not the product.

## 2. Research-only implementations

None. Nothing in this pass is research-only, and nothing from `crates/tracejit-reuse` or
`research/` was changed or promoted.

## 3. Reproduced bugs and counterexamples

1. **`fuzz.py` vacuous PASS** — reproduced above, fixed above.
2. **`process_startup_ns` is a quantized upper bound, not a measurement** (already documented
   in `docs/REAL_WORLD_BENCHMARK_PROTOCOL.md` §4.4 and `docs/PHASE_AA1_AUDIT.md`; this pass
   measured the consequence). `/proc/self/stat` field 22 is in clock ticks: a 100 Hz tick means
   a 10 ms quantum, and the estimate is `true + uniform[0, 10 ms)`. Measured: a trivial C
   process reports 4.452 ms while its whole fork+exec+run is 0.375 ms, and `tracejit --version`
   is 0.769 ms wall. A naive sum of the phase struct therefore **exceeded the wall clock**
   (11.92 ms of phases in a 9.94 ms hit). It is reported separately and never summed.
3. **`Runtime_ns` is captured after `find_candidates`** (not a bug; an accounting trap). The
   SQLite query and record decode happen *before* `runtime_ns` begins, so summing them into it
   double counts. `decision_persist_ns` is captured *after* `runtime_ns`, so it is additional.
   The interval model in `decompose.py` follows the code, not the field order.

## 4. Fixed bugs and regression tests

* `fuzz.py` vacuity gate and status mislabelling (above). The regression is the harness itself:
  `--require-reuse` exits 1 on a refusal-only host, and the default exits 0 while printing
  `VACUOUS` and recording `"vacuous": true`.
* No engine bug was found, so no engine regression test was added. The new campaign is the
  regression harness for the documented refusal behaviour.

## 5. Baseline versus candidate performance

`copy` fixture, 30 samples per arm, primed cache, interleaved order. Median values.

| Workload | native | hit | profiled | hit/native | instrumentation |
| --- | --- | --- | --- | --- | --- |
| `copy-1KiB` | 0.647 ms | 8.533 ms | 9.432 ms | **13.19× slower** | +0.900 ms (+11%) |
| `copy-1MiB` | 1.097 ms | 13.106 ms | 12.505 ms | **11.95× slower** | −0.601 ms (−5%) |

The negative instrumentation figure is host noise, not a speedup: the `fdatasync` cost on this
overlayfs ranges 0.65–10.9 ms (median 3.36, IQR 3.5). The measured instrumentation cost is
therefore reported as *within host noise* for the 1 MiB workload.

Inside `runtime_ns` (one instrumented run, so the parts sum to it):

| Workload | restore | guards | residual |
| --- | --- | --- | --- |
| `copy-1KiB` | 9.882 ms (92.3%) | 0.666 ms (6.2%) | 0.148 ms (1.4%) |
| `copy-1MiB` | 14.840 ms (92.3%) | 1.043 ms (6.5%) | 0.176 ms (1.1%) |

Pre-runtime (before `runtime_ns`): 0.78/0.96 ms total — identity 0.12, SQLite open 0.10,
schema 0.18/0.25, query 0.22/0.29, decode 0.14/0.17. `present` 0.03/0.05 ms.
`process_startup_ns` 8.37/6.50 ms reported, i.e. a quantized upper bound (real startup <1 ms).

**Conclusion: on this host a warm hit is 12–13× slower than direct execution for these
workloads.** Reuse is a net loss here, which matches the documented `--admission auto`
rationale: the hit's fixed cost dominates a 1 KiB–1 MiB copy.

## 6. Workload eligibility

`python3 benchmarks/realworld/census.py --runs 1 --warmups 1` on this host:

* requested 32, attempted 29, blocked missing tool 3, workload failed 1;
* **eligible 1 of 29 (3.45%), reused 1** (that one is `/bin/true`).

Refusal taxonomy, two aggregates that must not be conflated (`blocker_ranking` counts the
refusal cause per workload; `unmodeled_syscall_ranking` counts refused workloads that
*observed* a syscall, which is not the same denominator):

| Blocker (`blocker_ranking`) | Workloads | Workloads |
| --- | --- | --- |
| `randomness` | 6 | `ar`, `awk`, `cc-lint`, `dd`, `objcopy`, `perl` |
| `clock` | 5 | `ar`, `awk`, `cc-lint`, `dd`, `perl` |
| failed filesystem effect (`__pycache__`) | 4 | `python-csv-json`, `python-csv-json-seeded` |
| short pipe read | 2 | `shell-pipeline` |
| `process_identity` | 1 | `awk-codegen` |
| `system_information` | 1 | `cc-syntax-only-lint` |

| Unmodelled syscall observed (`unmodeled_syscall_ranking`) | Workloads |
| --- | --- |
| `5: fstat` (descriptor metadata on an inherited fd 1) | 16 |
| `72: fcntl` | 5 |
| `98: getrusage` | 4 |

The dominant single cause is `fstat` on an inherited stdout: 16 of 29 attempted workloads
observe it and are refused. Separate measured refusals, not from the census: `wc`,
`gzip -c`, `sed`, `cp` and `md5sum` refuse as `Nondeterministic` (`getpid`), and `cp` also
on `sendfile` (errno 95, unmodelled).
The highest-value blocker that could be addressed without relaxing the contract is the
**inherited anonymous `fstat` on fd 1**: it is an unstable inode, so it is `Nondeterministic`
by the contract, and modelling it would require re-checking a pipe identity TraceJIT cannot
guard. It is therefore *not* proposed. No eligibility extension was implemented.

## 7. Executed test commands and exit codes

```
./target/release/tracejit doctor                                   exit 0
cargo fmt --all -- --check                                         exit 0
cargo clippy --locked --workspace --all-targets --all-features -D warnings   exit 0
cargo test --locked --workspace --no-fail-fast                      exit 0 (332 tests listed, 0 failed, 1 ignored)
cargo build --locked --workspace --release                         exit 0 (1m16s)
python3 benchmarks/differential/fuzz.py --seed 7 …                  exit 0 (VACUOUS, documented)
python3 benchmarks/differential/fuzz.py --seed 7 … --require-reuse   exit 1 (intended: refusal-only host)
python3 benchmarks/pass001/adversarial.py --seed 7 --require-reuse    exit 0 (13 cases, 0 incorrect)
python3 benchmarks/pass001/adversarial.py --seed 29 --require-reuse   exit 0
python3 benchmarks/pass001/adversarial.py --seed 20261203 --require-reuse  exit 0
python3 benchmarks/pass001/decompose.py --samples 30                 exit 0
```

Not run, and why: `cargo test -p tracejit-cli --test linux_integration` was covered by
`cargo test --workspace` (the same binary, reported in the same run);
`TRACEJIT_REQUIRE_PROVEN=1 cargo test -p tracejit-sandbox` was not run because this pass did
not claim an enforced lifecycle; `scripts/check-version-consistency.sh`,
`benchmarks/phase_af/build_tables.py --check` and its test were not run because no version,
publication table or paper table was touched. **No CI workflow was executed**: no push.

## 8. Raw evidence

* `benchmarks/results/pass001/adversarial/adversarial-7.json`
* `benchmarks/results/pass001/adversarial/adversarial-29.json`
* `benchmarks/results/pass001/adversarial/adversarial-20261203.json`
* `benchmarks/results/pass001/decompose/decomposition.json`

Each adversarial file records the commit, the `sha256` of the binary it drove
(`5f6f64b0…`), the contract, the environment, the cc version, every case's native and actual
`Obs` (SHA-256 digests, not bytes), the decision, and the seed. `decomposition.json` records
the per-arm samples, the per-component fractions and Amdahl ceilings, the pre/post-runtime split,
the durability microbenchmark and the process baseline.

## 9. Rejected approaches and negative results

1. **Remove the destination-directory `fsync` before the rename (`sync_staged_parents`).** It is
   provably redundant — the destination's directory entry becomes durable only after an fsync
   *following* the rename, and the staged temp's name is destroyed by the rename — so its
   removal would not weaken the contract. **But it is worth nothing:** measured directory fsync
   on this filesystem is 0.00155 ms median (p95 0.0023), i.e. **0.02% of a warm hit**. Rejected
   on measurement, so no crash-semantics change was made for a 0.02% ceiling.
2. **Remove one of the two `fdatasync` calls in the restore.** They are the dominant cost
   (median 3.36 ms each) and would be a 1.6–2.1× ceiling, but both are load-bearing: the
   staged-bytes fsync makes the restored content durable, and the intent fsync orders the
   write-ahead marker before the first backup link *and* names the backups so recovery can
   unlink them (without the intent, a killed writer leaves `nlink = 2` and the destination is
   refused forever). Rejected by the correctness invariants.
3. **Add phase marks to attribute the residual.** Measured residual is **1.1–1.4%** of
   `runtime_ns` under a correct interval model. Nothing left to attribute; the instrumentation
   was not extended.
4. **Promote an eligibility extension for the inherited anonymous `fstat`.** It is an unstable
   pipe inode; a guarded answer would require re-checking identity TraceJIT cannot observe.
   Refused, and recorded in the taxonomy instead.

## 10. Remaining correctness limitations (unchanged)

The validate-to-restore race (guards run once, a writer after them serves stale bytes); restored
outputs keep their recorded mtime, so a `make`/`ar` chain can skip an archive update;
multi-output restoration is not crash-atomic (the intent forces a refuse-and-retrace);
observation is ptrace-level, so a userspace influence that never crosses a modelled syscall is
invisible; `--enforce` cannot promote a producer that must find an absent output and recreate
it with `O_CREAT|O_EXCL`; `PROVEN` does not narrow the race.

## 11. Environmental blockers

* **No `strace`** (`which strace` empty, `apt-get` unavailable): syscall-level attribution of
  the restore is unavailable; the durability cost was measured directly with a C probe instead.
* The Rust toolchain is not present on a fresh checkout (checkpoints drop toolchains); 1.100.1
  and 1.89.0 were installed for this pass.
* The host is shared (2 vCPU) and overlayfs `fdatasync` varies 0.65–10.9 ms, so a single-run
  phase profile is the only self-consistent decomposition; the medians carry large dispersion.

## 12. Claims that remain unverified

* No `--enforce`/`PROVEN` lifecycle was executed in this pass.
* The adversarial campaign is **one host, deterministic seeds, one contract**: it is not a proof,
  and it does not cover concurrent mutation (the documented §11 boundary).
* "No incorrect hit in these 13 axes" is not "no incorrect hit"; the axes not covered at all
  are `renameat2` exchange (covered elsewhere by the Phase K2 oracle, not re-run here), shared
  writable mappings, and unmodelled failed syscalls other than `EPERM`/`EACCES`.
* The 12–13× hit/native gap is this host's overlayfs; it is not a claim about another
  filesystem, where a directory fsync or `fdatasync` may cost very differently.

## 13. Independent review instructions

```bash
cargo build --locked --workspace --release
./target/release/tracejit doctor

# 1. the vacuity fix: PASS by default (prints VACUOUS), FAIL with the gate
python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/diff
python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/diff --require-reuse   # exit 1

# 2. the adversarial campaign: 13 cases, 3 reuses, 0 incorrect, exit 0
python3 benchmarks/pass001/adversarial.py --seed 7 --require-reuse
python3 benchmarks/pass001/adversarial.py --seed 29 --require-reuse

# 3. the decomposition: prints the per-component table and the durability probe
python3 benchmarks/pass001/decompose.py --samples 30
```

To reproduce the original defect, check out the parent of this pass's commit and run
`python3 benchmarks/differential/fuzz.py --seed 7 --output /tmp/diff`: it prints
`RESULT differential PASS` with `observed_reuse_cases: 0`.

## 14. Highest-value next implementation tasks

1. Make the hit path cheaper for outputs: measure replacing stage-then-rename with
   `renameat2`-free direct writes where the destination is absent and no backup is needed, and
   count the fsyncs saved. This is the only component above the gate.
2. Add a real syscall-level probe (a supported `ptrace`-free mechanism, or `strace` on a host
   that has it) to split `cas_restore_ns` into intent, stage, sync, rename and cleanup without
   reasoning from fsync costs.
3. Extend the adversarial corpus to `renameat2(RENAME_EXCHANGE)` and to a shared writable
   mapping on a host that supports a controlled oracle for it.
4. Re-run `census.py` on a host with a stable anonymous stdout descriptor to separate the
   `fstat` refusal from the real semantic refusals.
