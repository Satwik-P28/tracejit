# Phase 6: adversarial semantics, measurements, and packed storage

Base `9fe572e` on `research/immutable-generations`; `main` and `v0.3.0-beta.1` untouched.
What was actually done this round: the Phase 5 contracts were attacked with real fixtures, one
soundness gap was found and repaired, an undisclosed boundary of the transparent contract was
measured, the Rust warm-hit path was measured properly for the first time, and a packed
content-addressed store was implemented and benchmarked against six alternatives including Git.

Sections 8, 9, 12, 15, 17, 18, 19, 20, 21 of the brief were **not** attempted. They are listed
as not tested in §12; nothing in this report depends on them.

## 1. Environment — VERIFIED FACT

| | |
| --- | --- |
| kernel | `7.0.0-38-generic`, x86_64 |
| glibc | 2.39 (Ubuntu 2.39-0ubuntu8.12) |
| rustc / cargo | 1.100.1, from `rust-toolchain.toml` (stable, minimal + clippy + rustfmt) |
| CPU | Intel Xeon E-2388G @ 3.20 GHz, **2 vCPU** |
| filesystem | `/tmp` overlayfs; workspace ext2/ext3 |
| credentials | uid 206223326, `CapEff=0`, `NoNewPrivs=1`, `Seccomp=0` |
| ptrace | yama `ptrace_scope=1` (parent may trace its own children; this is how TraceJIT runs) |
| namespaces | user namespaces enabled (`max_user_namespaces=13033`) |
| available | `gcc`, `git`, `zstd`, `chattr` |
| unavailable | `strace`, `perf`, `hyperfine`, `firebuild`, `ccache`, `sccache`, `setfacl` |

`setfacl` being absent is why no ACL counterexample was executed; `CapEff=0` is why no capability
counterexample was executed. Both remain untested, not passed. Manifest:
`benchmarks/results/generations6/environment.json`. Product binary for every measurement below:
sha256 `0b79344444b3a52f920759b7ab4d7ce080531c627f60b132af89558c54555936`.

## 2. Gates — VERIFIED FACT

`cargo fmt --all -- --check` pass; `cargo clippy --workspace --all-targets --all-features -D
warnings` pass; `cargo test --workspace` pass (22 suites, includes the new `tracejit-pack` crate's
9 tests); `cargo test -p tracejit-cli --test linux_integration` **93/93 pass**.

## 3. Failed-open audit — see `FAILED_EFFECT_SOUNDNESS_AUDIT.md`

Fourteen mutations, driven through the product binary, each starting from a confirmed `Reused`
record. **Zero incorrect hits, zero observable disagreements.** One real gap found: replacing a
directory in place can hand back the *same inode number*, and the record was accepted because the
permission identity `(device, inode, mode, uid, gid)` matched. The denial guard now also compares
the inode change time, and the replaced-directory case deoptimizes. The observable happened to
agree in that case, so this is a proof-obligation repair rather than a demonstrated wrong output.

## 4. Hidden nondeterminism — see `HIDDEN_NONDETERMINISM_AUDIT.md`

The vDSO clock is already disarmed (patched to syscalls) by the tracer. The channels that need no
syscall at all are **not** handled: a program that reads `RDTSC`, `AT_RANDOM` or its own addresses
is classified `Guarded` and **reused with stale values that differ from a native execution**.
Four fixtures, three disagreements. This is the round's most important negative result: it bounds
the transparent contract, and no part of the engine's documentation previously said so.

## 5. Warm-hit economics — see `RUST_VERIFIER_PROFILE.md`

First real measurement of the Rust hit path:

| workload | native | warm hit | ratio |
| --- | --- | --- | --- |
| denied-create (tiny) | 1.00 ms | 5.51 ms | 5.5× slower |
| gzip 64 KiB | 1.03 ms | 3.24 ms | 3.1× slower |
| gzip 256 KiB | 7.94 ms | 4.43 ms | **1.8× faster** |
| gzip 1 MiB | 39.1 ms | 5.71 ms | 6.9× faster |
| gzip 4 MiB | 125.8 ms | 10.5 ms | 12× faster |

CLI startup alone is 1.60 ms of the 3–5 ms hit. **For commands that run in a few milliseconds,
reuse is a net loss**, and that is the regime most build-system invocations not already cached live
in. Break-even on this host is roughly 200 KiB of gzip input, i.e. a native runtime of ~4 ms.

A second finding, worse: a command the engine cannot certify (`cat`, `Classification::Ineligible`)
pays the full discovery cost **on every invocation** — 14.8 ms against 0.49 ms native, a 30×
penalty. `--admission auto` reduced it to 7.6 ms (15.6×), not to native. Admission is therefore
not currently protecting the ineligible case at all.

## 6. Packed storage — see `PACKED_GENERATION_RESULTS.md`

New crate `tracejit-pack`: append-only pack, BLAKE3 object identity, copy/insert deltas with a
bounded chain (16), a text index validated on open (bounds, decoded-size cap, depth, base
existence, cycle), and digest verification on every reconstruction. Nine tests, including four
corruption/refusal cases. It is **not** wired into `tracejit-cache`; nothing in the product's
storage changed.

40 real revisions of this repository's `docs/` tree, 24.49 MB logical, allocated bytes:

| arm | physical | ratio | note |
| --- | --- | --- | --- |
| plain snapshots | 24.72 MB | 1.010 | |
| zstd-3 snapshots | 9.99 MB | 0.408 | |
| per-object files (CAS) | 1.98 MB | 0.081 | |
| zstd-3 per-object files | 1.25 MB | 0.051 | 5.9 s to compress 3 788 objects |
| packed raw | 1.56 MB | 0.064 | in-pack compression **not** implemented |
| **packed + deltas** | **1.08 MB** | **0.044** | 67 deltas, 0.09 s insert |
| `git gc --aggressive` | **0.68 MB** | **0.028** | same 40 commits, `.git` blocks |

Packed+delta is 45 % below per-object CAS and 14 % below zstd-per-object, but **Git is 37 %
smaller than the prototype**. There is no claim of approaching Git here; the honest reading is
that a 16-deep copy/insert delta chain with no entropy coding loses to Git's window-plus-zstd.

## 7. Implementation changes (Rust)

1. `FileFingerprint::denial_identity()` — permission identity plus `changed_ns`; used by the
   failed-open guard for both the parent and the target. Closes the inode-recycling gap.
2. New crate `tracejit-pack` (library + `packbench` binary) with 9 tests.
3. Guard unit test for the appeared-target branch rewritten: with ctime compared, a target cannot
   appear without moving the parent's change time, so the test now asserts the stricter refusal
   *and* exercises the absence branch directly by re-recording the directory.
4. Bug found by the corpus run: the delta encoder indexed 8-byte windows but compared 16 bytes at
   each candidate, reading past the end of the base. Fixed, with a regression test over that
   exact shape.

## 8. Hypothesis ledger

| id | hypothesis | status |
| --- | --- | --- |
| H1 | failed-open preserves exact observable failure semantics in its domain | **SUPPORTED** (14 cases, 0 incorrect hits) with a stated residual: kernel error precedence under resource exhaustion and policy-generated `EPERM` is not modelled |
| H2 | descriptor model handles all admitted origins | **INCONCLUSIVE** — no new adversarial descriptor suite this round; Phase 5 tests still pass |
| H3 | hidden channels are detected, controlled, or excluded by the contract | **FALSIFIED** — RDTSC, AT_RANDOM and addresses are reused with stale outputs |
| H4 | an audited runtime contract expands Python reuse soundly | **NOT TESTED** |
| H5 | explicit deterministic execution enables profitable Python reuse | **NOT TESTED** (no D-mode implemented) |
| H6 | the Rust verifier improves warm-hit economics | **CONDITIONAL**: 1.8×–12× faster above ~200 KiB, 3–5.5× *slower* below ~4 ms native |
| H7 | packed compressed generations improve storage over whole-file CAS | **SUPPORTED for delta** (45 % below CAS); in-pack compression not implemented |
| H8 | bounded adaptive deltas improve the storage frontier | **MIXED**: −31 % vs packed raw, −14 % vs zstd-CAS, but still 37 % worse than Git |
| H9 | low-rank/spectral models beat simple heuristics | **NOT TESTED** |
| H10 | an independent checker detects certificate inconsistencies | **NOT TESTED** (no checker) |
| H11 | deterministic fault injection establishes interruption invariants | **NOT TESTED** (no injection points added) |
| H12 | adaptive admission reduces short-command overhead | **FALSIFIED as shipped**: ineligible commands pay 15–30× native; `--admission auto` does not reach native cost |

## 9. Negative results worth keeping

* Reuse is a **pessimization** for short commands, by a wide margin. The brief's target "sub-
  millisecond hits" is not reachable at 1.6 ms of process startup, let alone guard and restore.
* Ineligible commands paying full discovery cost forever is an economic defect of the *default*
  path, not of any workload.
* The delta prototype does not approach Git. Any claim otherwise would need entropy coding and a
  much larger candidate window first.
* The `ctime` repair makes one previously-reusing case deoptimize. Hit rate went **down**; the
  proof obligation got stronger. That trade is the intended direction and is stated as such.

## 10. Blockers

* No `setfacl`, no capability changes: the ACL and capability branches of the denial predicate
  remain asserted by construction, not by executed counterexample.
* `strace`/`perf` unavailable: the verifier profile is wall-clock and black-box only; no per-syscall
  attribution of the remaining ~2 ms hit path.
* No second uid and no `CAP_DAC_OVERRIDE`: "a target appears inside a write-denied directory"
  cannot be constructed on this host, so that branch is tested at the guard level only.

## 11. Promotion position

The `ctime` guard change and the pack crate are reviewable in isolation. Neither is merged. The
guard change **narrows** the contract (fewer records can be reused) and is the one I would propose
first, as PR A with the audit as its justification. `tracejit-pack` is research-only and should
stay out of the product until it beats what the product already does.

## 12. Not attempted

Noninterference experiments, deterministic execution mode, guard scheduling, adaptive
checkpointing, deep-corpus statistics, the mathematical tracks, the independent certificate
checker, the formal model, deterministic crash injection, external competitors, and the holdout
campaign. No numbers in this report come from any of them.

## 13. Reproduce

```bash
cargo build --release --workspace
python3 benchmarks/research/generations6/audit/enumerate_denials.py
python3 benchmarks/research/generations6/profile/warm_hit.py --obs 30
python3 benchmarks/research/generations6/storage/corpus.py 40
```

Fixtures: `benchmarks/research/generations6/fixtures/{errno_probe.c,hidden.c}`. Raw evidence:
`benchmarks/results/generations6/`.
