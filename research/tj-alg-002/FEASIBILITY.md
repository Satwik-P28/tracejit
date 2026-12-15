# TJ-ALG-002 — feasibility assessment for a restricted child-stage reuse pilot

Status: **design-only feasibility assessment**. No workload, benchmark, pilot, trace, build or
measurement was executed. Zero spend. No paid compute or API. No new dependency. No production
code changed. No engine integration. No frozen file or TJ-E001 record changed. No merge.
Closure: **KILLED_AT_DESIGN_GATE_MECHANISM_NOT_SEPARABLE** — mechanism-specific acceleration not separable from ordinary child-stage memoisation; see [CLOSURE.md](CLOSURE.md).

This record accompanies `research/tj-alg-002/PROTOCOL.md` and answers: what host and toolchain the
pilot needs, what engine integration points it would touch, what it would cost in wall time and
disk on a zero-cost cloud container, what risks are already named, and whether it is runnable at
zero cost today.

Repository records used, only:

- `research/tj-alg-001/SCREEN.md` and `DIAGNOSTIC.md` on branch `research/tj-alg-001`, head
  `194e12597893a46509c8b225b1817db63d966dc6` (PR #115), and
  `research/tj-alg-001/evidence/diagnostic.json`.
- `research/tj-e001/FREEZE.md`, `STATE.md`, `PROTOCOL.md`, `READINESS.md` at frozen head
  `6eaccddc1defdf69c32fa0ff9ae6bbf4ae8e8fe4` on branch
  `research/tj-e001-eligibility-weighted-economics` (PR #83). These records are not present on
  `main` at base `7e752ac9ea4960043131505177c896fd433ade2b`; they were read from the frozen branch.
- `research/tj-host-001/HOST-OPTIONS.md` on branch `research/tj-host-001`.
- `research/tj-alg-002/REVIEW.md` on branch `review/tj-alg-002`, head
  `084ddfab232c0620104d45e5c57f5971aa127cc3` (draft PR #117). Its record is read-only and is not
  modified here.
- `docs/FINAL_CORRECTNESS_CONTRACT.md`, `docs/HIT_OVERHEAD_PROFILE.md`,
  `docs/VALIDATED_REPLAY_PERFORMANCE.md`, `docs/OUTPUT_RESTORE_SEMANTICS.md`,
  `PROJECT_STATE.md`, `Cargo.toml`, `rust-toolchain.toml`, and the source symbols in §4 on `main`
  at base `7e752ac`.

Every unverified statement, estimate or inference is marked **(unverified)**.

---

## 1. Short answer

The pilot is **not runnable at zero cost today**. It waits on host qualification, on a pilot
implementation and on a new independent review.

The immediate blockers, verified read-only on 2026-12-15 and from repository records:

1. **No Rust toolchain on this workspace.** `rustc` and `cargo` are not found. The project
   workspace requires `rust-version = "1.89"` with edition 2021 (`Cargo.toml:18`), keeps a
   committed `Cargo.lock`, and pins `channel = "stable"`, minimal profile, `clippy` and `rustfmt`
   (`rust-toolchain.toml`). The diagnostic avoided this by using a standalone Python prototype
   (`DIAGNOSTIC.md` §1); an engine or pilot harness built on TraceJIT cannot.
2. **This cloud workspace cannot be a pinned host.** It is an ephemeral per-chat KVM container
   (hostname `15yq9sl2mz`, `uid=47703627`, 2 vCPU, 3.8 GiB RAM, `/tmp` on overlay, no visible
   Landlock entry). `HOST-OPTIONS.md` §3.1 records the same class at a different uid
   (`66209299`) and concludes it cannot preserve a fixed hostname, uid, kernel, CPU count, mounts
   or uptime across sessions. It is not a pinnable host.
3. **The restricted child-stage mechanism is not implemented.** `main` has whole-command reuse,
   not child-boundary records or replay; the proposed `--child-stage-reuse` invocation in the
   protocol is a pilot-only mechanism to be built and reviewed separately.
4. **Independent protocol review returned NOT SUPPORTED.** The first independent review at
   branch head `084ddfab232c0620104d45e5c57f5971aa127cc3` (`research/tj-alg-002/REVIEW.md`, draft
   PR #117) did not accept the first design. This repaired design requires a new independent
   review and a pre-run freeze before any run.

`TJ-HOST-001` found no confirmed zero-cost host that qualifies for TJ-E001
(`HOST-OPTIONS.md` §0, §5). TJ-E001 stays frozen at `BLOCKED_ON_HOST_QUALIFICATION`
(`research/tj-e001/FREEZE.md`), and this pilot does not alter it. A zero-cost run is possible only
if the owner provides one already-owned, dedicated Linux x86_64 host that passes its own approved
pilot host qualification and toolchain pin; no such host is confirmed in the repository.

### What "host qualification" means for TJ-ALG-002

TJ-E001 has a specific frozen host qualification: one pinned Linux x86_64 host, seccomp and
Landlock ABI ≥ 3 for `PROVEN`, audited contract builds, exact input ownership
(`uid 263745097`, `gid 1001`), pinned toolchain, reviewer key and clearance grant
(`HOST-OPTIONS.md` §2). TJ-ALG-002 is a separate protocol and does not inherit or relax that pin.
For TJ-ALG-002, the minimal technical host qualification is a stable, owner-controlled,
unprivileged Linux x86_64 host with:

- a fixed hostname, kernel, uid/gid, rlimits, CPU model/count and filesystem mount options for the
  whole run;
- a metadata-preserving workspace filesystem with enough free disk;
- the pinned toolchain and fixture tools;
- a Rust toolchain satisfying `Cargo.toml`/`rust-toolchain.toml` and the committed `Cargo.lock`;
- ptrace permitted;
- seccomp-BPF and Landlock ABI ≥ 3 **if** the pilot exercises the `PROVEN`/enforced tier; a host
  without Landlock can only exercise `GUARDED` reuse, because `--enforce` never reuses and labels
  nothing `PROVEN` (`README.md` §2; `docs/FINAL_CORRECTNESS_CONTRACT.md` §6);
- the audited glibc/GCC runtime pair if the `compiler-runtime-v1` contract is used for the
  compilation workload (`docs/FINAL_CORRECTNESS_CONTRACT.md` §5).

An independent reviewer must approve the pilot host pin, fixtures, harness, analysis script and
protocol before any run. This design order cannot grant that approval.

---

## 2. Host and toolchain requirements

### 2.1 What is present here (read-only checks, 2026-12-15)

| item | observed on current workspace | source |
| --- | --- | --- |
| kernel / arch | Linux `7.0.0-38-generic` x86_64, Ubuntu build | `uname -a` |
| CPUs / RAM | 2 vCPU; 3.8 GiB RAM, no swap | `nproc`, `free -h` |
| disk | `/` overlay 9.8 GiB (9.3 GiB free); `/workspace` ext4 `/dev/vdc` 16 GiB (13 GiB free); `/tmp` on overlay | `df -hT` |
| identity | `uid=47703627`, `gid=1001(freebuff)` | `id` |
| Landlock / LSM | `/sys/kernel/security/lsm` gave no visible Landlock entry; `HOST-OPTIONS.md` §3.1 records no visible Landlock and the frozen protocol records the preparation host has no Landlock | local check; `HOST-OPTIONS.md` §2.3, §3.1 |
| Rust | `rustc` and `cargo` not found | local check |
| C / compression / Python | `gcc` 13.3.0, `gzip` 1.12, Python 3.12.3, glibc `2.39-0ubuntu8.12` | local checks |
| other tools | `xz`, `jq` present | local check |

### 2.2 The qualifying Rust environment the diagnostic lacked

The Rust environment is the main toolchain gap the diagnostic left open:

- The engine workspace builds with Cargo from `Cargo.toml` + `Cargo.lock`; the workspace members
  are `tracejit-cache`, `tracejit-cli`, `tracejit-core`, `tracejit-effects`, `tracejit-guards`,
  `tracejit-reuse`, `tracejit-sandbox`, `tracejit-trace` (`Cargo.toml`).
- Required compiler: Rust **1.89 or newer**, edition 2021 (`Cargo.toml:18`), stable channel with
  `rustfmt` and `clippy` (`rust-toolchain.toml`). The repository's validation commands are
  `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets --all-features -- -D
  warnings`, `cargo test --workspace`, and the `linux_integration` test (`AGENTS.md` / project
  guide).
- The release build used by the pilot is `cargo build --workspace --release` to produce
  `target/release/tracejit` (`README.md` §3). Both the baseline binary (`TJ_MAIN`) and the pilot
  binary (`TJ_PILOT`) must be built and their SHA-256 digests recorded before any run.
- No new crate is needed for this design; the build needs only the existing `Cargo.lock`
  dependencies. Whether those crates are already cached or can be fetched at zero cost on a
  candidate host is **unverified**; an offline host would need a pre-populated cargo cache/vendor
  directory, and adding one would be an environment dependency, not a new library dependency.
- A Rust toolchain is zero-monetary-cost if obtained free, but it was absent on the diagnostic
  host and must be explicitly installed or present on the qualified host. Installing a toolchain
  is an environment change that the pilot's host qualification must approve; this design order
  adds no dependency.

### 2.3 Other toolchain and fixture requirements

- Fixture generation, harness and drift probe: Python 3.12.3 stdlib, `gcc` 13.3.0, GNU `gzip`
  1.12, POSIX shell and coreutils (`sha256sum`, `cat`, `cp`, `mv`, `env`, `wait`). These are
  present here, but they must be pinned by version and digest in the pilot host record; `gzip`
  and `gcc` versions affect fixture output digests. The handwritten cache itself is compiled,
  not a shell script, and uses the same in-process BLAKE3 crate as the candidate.
- If the compilation workload uses `--contract compiler-runtime-v1`, the host must match the
  audited GCC/glibc pair; the project records `gcc 13.3.0` and the audited glibc
  `2.39-0ubuntu8.12` (`README.md` §2; `docs/FINAL_CORRECTNESS_CONTRACT.md` §5; the current host
  reports that glibc string, but a qualifying pin must fix the exact build on the execution host).
- Filesystem: ext4 or another metadata-preserving filesystem; nanosecond mtime, modes, symlinks,
  ownership and `os.utime` restoration are used by the protocol and fixture prestate. `/tmp` on
  overlay here is not a stable host pin; use a fixed workspace mount.
- Resource headroom: current container has 3.8 GiB RAM and 13 GiB free on `/workspace`. The
  largest fixture output is 16 MiB; the project's measured peak child RSS was 110.1 MB for replay
  of a 100 MiB incompressible stdout stream (`docs/VALIDATED_REPLAY_PERFORMANCE.md` §4, on another
  host). The pilot is not memory-bound on this class of host **(unverified for the future
  implementation, because the candidate engine path is not built)**.

### 2.4 Host pin versus TJ-E001

`FREEZE.md` keeps TJ-E001 `BLOCKED_ON_HOST_QUALIFICATION` with host and reviewer key `UNPINNED`,
clearance 0 of 200, no pilot and no measurement. `HOST-OPTIONS.md` §4–§5 finds no confirmed
zero-cost host that meets TJ-E001's pin and says the only qualifying class is one owner-provided
dedicated machine, with the reviewer key and clearance still external. This record does not
change any of that. A host qualified for TJ-ALG-002 would still need its own independent approval
and does not unblock TJ-E001.

---

## 3. Estimated cost on a zero-cost cloud container

All numbers in this section are **estimates (unverified)** unless explicitly labelled as measured
records. No workload was executed to produce this assessment. They exist to show whether the
pilot fits a zero-cost container, not to predict its result.

### 3.1 Reference points from committed records

- Portable prototype diagnostic on the same host class (2 vCPU, Linux 7.0.0-38-generic, gzip
  1.12, gcc 13.3.0), not the engine and not including engine fixed costs
  (`research/tj-alg-001/evidence/diagnostic.json`):
  - 256 KiB: direct median 7.162 ms, hierarchical median 2.137 ms; validate 1.202 ms, consumer
    0.886 ms.
  - 4 MiB: direct median 108.534 ms, hierarchical median 17.419 ms; validate 13.517 ms, consumer
    4.421 ms.
  - 32 MiB: direct median 847.457 ms, hierarchical median 131.408 ms; validate 105.281 ms,
    consumer 30.039 ms.
  - Cold hierarchical call: 9.980 ms (256 KiB), 166.842 ms (4 MiB), 1,014.281 ms (32 MiB).
- Engine fixed-cost records on another host: warm-hit fixed cost about 11 ms plus about 6 ms of
  strict hashing; commands under about 15 ms are net losses (`PROJECT_STATE.md` known
  limitations). `docs/HIT_OVERHEAD_PROFILE.md` records `tracejit --version` floor 2.3–2.9 ms,
  `gzip-6-stdout` wall 6.90 ms (guards 1.09 ms, restore 1.58 ms), and `gcc-cc-small-tu` wall
  63.79 ms with guards 48.44 ms (107 MB hashed). These are single-host records, not constants for
  this pilot.
- File-output restore: `DIAGNOSTIC.md` §5 item 3 cites a 27.902 ms restore for a 16 MiB output
  (5.604 ms with opt-in destination elision) on another host; unverified on the current host.

### 3.2 Fixture disk

| item | size |
| --- | ---: |
| `inputs/compression.bin` | 8 MiB |
| `inputs/transform.bin` | 16 MiB |
| `inputs/unit.c` + `inputs/hidden_config.h` + 12 stubs | 256 KiB + 128 bytes + about 2.4 KiB |
| `inputs/transform.rule` | 64 bytes |
| fixture binaries (`consumer`, `transform`, `pipeline-driver`, compiled `hand-stage-cache`) | about 2–4 MiB (estimate, unverified) |
| producer outputs one copy each (gzip stream about 8 MiB; `stage.o` well under 8 MiB; transformed file 16 MiB) | about 25–35 MiB (estimate, unverified) |
| one session per-arm caches if retained together | about 50–150 MiB (estimate, unverified) |
| retained evidence JSON/digests for all sessions | a few MiB (estimate, unverified) |

Peak disk with one session's four caches at a time is well under 1 GiB. Retaining all 12 session
caches would still be about 1–2 GiB (estimate, unverified), inside the 13 GiB free on
`/workspace` here; the harness should delete session caches after recording digests and timing
evidence to keep the footprint small. Evidence must retain raw timings and digests, not large
output copies beyond what correctness checks require.

### 3.3 Wall-time estimate

| phase | estimate (unverified) | basis |
| --- | ---: | --- |
| fetch/cache existing crates if needed | 1–5 min | existing `Cargo.lock`, no new crate |
| build release TraceJIT (`TJ_MAIN` and `TJ_PILOT`) on 2 vCPU | 3–10 min each, possibly less incrementally | unverified; no Rust toolchain here |
| fixture materialisation + preflight (two native oracle repeats per workload, digest checks) | 5–15 min | depends on gcc compile time |
| compression sessions, all 4 arms × 12 sessions + fresh oracles | about 5–15 min | 8 MiB direct roughly 200–250 ms/invocation interpolated from diagnostic 4/32 MiB (unverified); hand cache and candidate add hashing/engine overhead |
| compilation sessions, all 4 arms × 12 sessions + fresh oracles | about 15–45 min | 256 KiB C at `gcc -O2` estimated 0.5–4 s per compile (unverified); this is the dominant uncertainty; if compilation is slower than 4 s/invocation, the run can grow to several hours |
| file transformation sessions, all 4 arms × 12 sessions + fresh oracles | about 10–30 min | 16 MiB eight-round C transform estimated 0.1–0.5 s/invocation (unverified), plus 16 MiB file restore cost and engine overhead |
| independent oracle and comparison overhead | add roughly 20–40 % to measurement time | fresh oracle per invocation in protocol |

Total: on the order of **1–3 hours** of container wall time on 2 vCPU for a single run of the
pilot, if the compilation stage stays near the low end of its estimate (unverified). This is
affordable on a zero-cost cloud container if sessions can run there, but the pilot still waits on
the host and toolchain gaps in §5. No paid compute or API is required.

---

## 4. Engine integration points it would touch

This is design-only: none of these files is modified by TJ-ALG-002 now. If the pilot mechanism is
later approved for implementation on a separate branch, the affected points on `main` base
`7e752ac` are:

1. **`crates/tracejit-trace`** — tracing and child boundaries.
   - `src/lib.rs:32` `Contract`, `src/lib.rs:59` `TraceRequest`, `src/lib.rs:76` `TraceOutcome`,
     `src/lib.rs:94` `trace_command`.
   - `src/linux.rs:32-36` ptrace options include `PTRACE_O_TRACEFORK`, `TRACEVFORK`, `TRACECLONE`
     and `TRACEEXEC`; the wait/event loop around `src/linux.rs:970-1120` already handles fork,
     vfork, clone and exec events; `src/linux.rs:499` `TraceeGuard` tracks descriptor provenance;
     clone flag sharing checks appear around `src/linux.rs:1553-1588`, shared-memory checks around
     `src/linux.rs:1982`. A child-stage mechanism needs a child-boundary record and strict
     attribution of events to the producer child, plus stream/file capture that preserves
     ordering and fails closed on shared/unmodelled state.
2. **`crates/tracejit-effects`** — closure and classification.
   - `src/lib.rs:110` `Effect`, `src/lib.rs:1120` `EffectRecord`, `src/lib.rs:1132`
     `Termination`, `src/lib.rs:1150` `ExecutionMetadata`, `src/lib.rs:1190` `Trace`,
     `src/lib.rs:1373` `ExecutionIdentity`; `src/registry.rs`, `src/permission.rs`,
     `src/refinement.rs`.
   - A child record needs a closure predicate over child-scoped effects: every observed input,
     metadata read, descriptor, executable, environment, cwd and side effect either guarded or
     explicitly refused. There is no child-record type today. The P0 permission model reduces
     incomplete reuse but does not supply child-record composition.
3. **`crates/tracejit-guards`** — validating child guards.
   - `src/lib.rs:60` `Guard`, `src/lib.rs:741` `Guard::validate`, `src/lib.rs:1948`
     `validate_all`, `src/lib.rs:2254` `compile_guards`; `src/permission.rs` validation helpers.
   - Candidate hits need the child's guards compiled from its observed effects and validated
     synchronously before any replay or restore. Existing rejected shortcuts stay rejected:
     no cached guard results, no metadata-only fast path, no shared digest across guard kinds
     (`SCREEN.md` §2.1, §2.3; `docs/VALIDATED_REPLAY_PERFORMANCE.md` §3).
4. **`crates/tracejit-cache`** — storage, lookup and restore.
   - `src/lib.rs:74` `OutputArtifact`, `src/lib.rs:168` `DecisionRecord`, `src/lib.rs:415`
     `Cache`, `src/lib.rs:816/851` `restore_outputs` / `restore_outputs_authorized`; SQLite schema
     with `PRAGMA user_version` migration inside `Cache::open`; CAS objects under
     `<root>/objects`; restore-intent transaction (`schema 3`, namespace tokens) and decision
     persistence.
   - Needs a child-stage record namespace/schema version with fail-closed refusal of legacy
     records, stream output artifacts for the compression pipeline, file restore for compilation
     and transform, and integrity verification before exposure. The restore-intent transaction is
     currently per command output set; child-stage restore must compose with or remain inside it.
5. **`crates/tracejit-core`** — orchestration and decisions.
   - `src/lib.rs:59` `RunOptions`, `src/lib.rs:76` `Admission`, `src/lib.rs:266` `RunReport`,
     `src/lib.rs:298` `PhaseTimings`, `src/lib.rs:368` `run`; `HIT_COST_FLOOR_NS` and admission
     helpers; `src/admission_adaptive.rs`, `src/admission_research.rs`, `src/certificate.rs`.
   - Needs a child-stage decision point inside the traced execution/replay path: child lookup,
     guard validation, stream wiring or file restore into the parent's execution, parent/child
     status handling, and phase timing that includes capture, lookup, validation, storage and
     replay. Admission must not bypass child guards or closure. Existing whole-command behaviour
     must be unchanged when the pilot flag is absent.
6. **`crates/tracejit-cli`** — opt-in interface.
   - `src/main.rs:34` `Command`, `RunArgs` starting at `src/main.rs:51`, `AdmissionArg`,
     `ContractArg`. The proposed pilot-only flag (`--child-stage-reuse`) is absent on `main` and
     would be added only on a separately reviewed pilot branch; this design order adds no CLI
     change.
7. **`crates/tracejit-sandbox`** — enforcement tier.
   - `src/lib.rs:27-28` and `96-133` `SandboxCapabilities::can_prove` (seccomp plus Landlock ABI
     ≥ 3), `SandboxPolicy`. If the pilot claims `PROVEN` or uses enforcement, child execution and
     replay must preserve the policy contract; a host without Landlock cannot provide it.
8. **Tests and fixtures.**
   - Existing integration surface: `crates/tracejit-cli/tests/linux_integration` and workspace
     tests. The pilot fixtures and harness belong under `research/tj-alg-002/` and must not touch
     `research/tj-e001/` or the frozen TJ-E001 thresholds. No production test or code is changed
     by this design order.

---

## 5. Risks named in the screen

The screen named four pilot risks (`SCREEN.md` §4 item list; `DIAGNOSTIC.md` §5). Each is a real
threat to this protocol's acceptance and is handled explicitly.

### 5.1 Child effect closure

The diagnostic prototype declares a single input file and hashes it. The engine must prove that
every input of the child is recorded and guarded, including cwd, executable identity, environment,
inherited descriptors, metadata the child observes, shared mappings and side effects. The P0
permission fix reduces how often an incomplete record is reused; it does not supply child-record
composition (`DIAGNOSTIC.md` §5 item 1). Current tracing already refuses several dangerous
classes (shared descriptor/file-system contexts, anonymous shared mappings, untracked state), and
the proposal cannot weaken that.

Mitigation in the protocol: closure is a gate (§10.1), S1 forbids a handwritten key, S4 probes a
hidden environment input, S5 probes an unguardable nondeterministic child, and failure closes the
workload. Residual risk: an unmodelled syscall or descriptor could still be missed on a workload
that appears eligible; the pilot is restricted to the three simple pipelines and is not evidence
for general arbitrary processes.

### 5.2 Stream and effect ordering

The prototype replays a complete child stdout to one consumer after validation. A general child
inside a process tree can interleave stdout, stderr, file writes and exit status with siblings; a
sound mechanism must preserve all observable ordering and fail closed on unmodelled descriptors or
shared state (`DIAGNOSTIC.md` §5 item 2).

Mitigation in the protocol: restricted two-stage pipelines only; no cached byte or file before
all guards pass; ordering and failure probes (§9.5); explicit ordering gate (§10.2). Residual
risk: the registered pipelines have one consumer and one producer, so a positive result does not
extend to general sibling interleaving.

### 5.3 File-output restore cost

The compression pipeline uses a stream, which is the favourable representation; the compilation
and file-transformation pipelines restore file outputs. `R_A` then includes the destination
restore. `DIAGNOSTIC.md` §5 item 3 cites a 27.902 ms restore for a 16 MiB output (5.604 ms with
opt-in elision) on another host (unverified here). At small sizes this can erase the margin; the
project also records that restore dominates big outputs and reflink is unavailable on ext4
(`PROJECT_STATE.md` known limitations).

Mitigation in the protocol: both file-output cases are measured with full restore cost inside the
primary metric, and the handwritten baseline also pays a file copy/restore. Both arms must also
pass the exact mtime predicate in `PROTOCOL.md` §9.1: the current project restore path replays
the recorded mtime and would fail it, so the candidate must stamp a fresh mtime during restore.
That staging work is inside `R_A` and inside the timed metric. Residual risk: the candidate's
restore path may still be slower than a simple handwritten copy; this is part of the economic
failure condition and is not hidden.

### 5.4 Real engine fixed costs and trace premium

The diagnostic excludes TraceJIT startup, SQLite open/lookup, record decode, guard validation,
classification, ptrace tracing and storage. The project records on one host a warm-hit fixed cost
of about 11 ms plus about 6 ms of strict hashing, with commands under about 15 ms net losses
(`PROJECT_STATE.md`); `docs/HIT_OVERHEAD_PROFILE.md` records a 2.3–2.9 ms CLI floor, 6.90 ms wall
for `gzip-6-stdout`, and 63.79 ms wall for `gcc-cc-small-tu` of which 48.44 ms was guard
validation over 107 MB hashed. The prototype's 256 KiB hierarchical hit was 2.137 ms; the engine
fixed floor alone can exceed that. The cold trace premium includes ptrace and classification and
is not measured for these workloads.

Mitigation in the protocol: all engine/CLI/capture/validation/storage/replay costs are inside the
primary metric; the handwritten baseline is compiled native code using the same in-process
BLAKE3 crate and version as the candidate (not a shell or `sha256sum`), and is measured on the
same schedules; warm and cold states are included; failure is an allowed outcome. A candidate
win therefore cannot come from a faster hash path or a heavier baseline implementation. Residual
risk: this is the largest economic risk.
The candidate may beat native and whole-command reuse yet fail the 20 % threshold against the
strongest correct baseline on two of three workloads. Under §6 of the protocol that is a
pre-registered negative result, not a reason to weaken thresholds.

### 5.5 Additional risks

- **Native-equivalent mtime and fresh restore.** `PROTOCOL.md` §9.1 compares mtime by an exact
  producing-invocation predicate. Current restore replays recorded `atime`/`mtime`
  (`docs/OUTPUT_RESTORE_SEMANTICS.md` §1; `docs/FINAL_CORRECTNESS_CONTRACT.md` §8, §11.2), so a
  candidate using that path fails compilation and transformation correctness. The candidate must
  stamp a fresh mtime during restore. A command whose replayed stdout reports its own output
  mtime is a declared known limit and is not claimed by this pilot; numeric equality to another
  run's oracle mtime is impossible for native runs too and is explicitly out of scope.
- **Contract/build qualification.** The compilation pipeline uses `compiler-runtime-v1`. The
  controlled tier is not equivalent to arbitrary native execution and its records never mix with
  native records (`docs/FINAL_CORRECTNESS_CONTRACT.md` §5). The candidate correctness comparison
  is still against a fresh native oracle; if the audited GCC/glibc pair or contract build cannot
  be pinned on the chosen host, the compilation workload cannot establish eligibility and closure.
  The reviewer key/grant machinery from TJ-E001 is not adopted here; TJ-ALG-002 needs its own
  independent review, and no reviewer or approval exists now.
- **Host noise and drift.** A shared 2 vCPU KVM container has variable load and no stable
  pin; the protocol adds a 10 % drift probe and sensitivity analysis, but a noisy host can still
  make a small effect uninterpretable. A pinned host reduces this risk.
- **Fixture determinism.** `gcc`, `gzip` and linker behaviour depend on version, locale, paths
  and environment; preflight must confirm two fresh native oracles are identical before any
  session, and freeze input/binary digests. This is unverified until preflight.

---

## 6. Plain statement: runnable at zero cost today?

**No. The pilot is not runnable at zero cost today; it waits on host qualification.**

Reasons, in order:

1. **Toolchain gap:** the current zero-cost cloud workspace has no `rustc`/`cargo`; the Rust
   environment required to build TraceJIT (`rust-version = 1.89`, stable with `rustfmt`/`clippy`,
   existing `Cargo.lock`) is absent. This is the qualifying Rust environment the diagnostic
   lacked.
2. **Host pin gap:** the current workspace is an ephemeral per-chat KVM container with changing
   identity, overlay `/tmp`, no visible Landlock, and no stable host pin; it cannot qualify as a
   pinned execution host. `TJ-HOST-001` confirms no zero-cost host qualifies for the existing
   TJ-E001 pin, and TJ-E001 stays frozen and blocked; this order does not change it.
3. **Implementation gap:** the restricted child-stage mechanism is design-only and is not in the
   engine; a separately reviewed pilot implementation is required before any run.
4. **Review gap:** the first independent protocol review returned NOT SUPPORTED (`REVIEW.md` on
   branch `review/tj-alg-002`, head `084ddfa`); the repaired design awaits a new independent
   review and a pre-run freeze.

What would make a zero-cost run possible later: the owner provides one already-owned, dedicated
Linux x86_64 machine (no new spend) with a pinned Rust ≥ 1.89 toolchain, the fixture toolchain,
ptrace permitted, a stable metadata-preserving workspace, and Landlock/seccomp if the enforced
`PROVEN` tier is exercised; an independent reviewer approves the pilot host pin, protocol,
fixtures, analysis script and implementation. No paid compute, paid API or new library dependency
is required for the pilot itself. Whether the owner has such a machine is **unverified**; no
committed record confirms one.

---

## 7. What was not changed and what was not run

- Only `research/tj-alg-002/PROTOCOL.md` and `research/tj-alg-002/FEASIBILITY.md` are modified
  by this repair on branch `research/tj-alg-002`, with new commits after the reviewed head
  `9096ac4`. The review record on `review/tj-alg-002` was read only and is not changed.
- No production code, test, guard, cache, trace, sandbox or CLI file was changed.
- No frozen file, `FREEZE.md`, TJ-E001 protocol/record/threshold, TJ-ALG-001 record or
  `research/tj-host-001` record was changed.
- No workload, benchmark, pilot, trace, build, input materialisation, measurement or network
  download was executed. Rust is absent; no binaries were built. Read-only checks (`uname`,
  `nproc`, `free`, `df`, `id`, tool version checks) were used for host facts.
- Spend was zero. Nothing was merged.
