# Hidden nondeterminism audit

The transparent contract claims that a reused execution matches a native one. This audit asks what
a process can observe **without a syscall TraceJIT can intercept**. Raw data and fixtures:
`benchmarks/research/generations6/fixtures/hidden.c`,
`benchmarks/results/generations6/` (reproduced below in full).

## Result — VERIFIED FACT, and a correctness defect of the disclosed contract

Four fixtures, each run twice in one fresh cache, then once natively:

| observation | first run | second run | fresh native | agrees? |
| --- | --- | --- | --- | --- |
| `RDTSC` (`__rdtsc()` low 16 bits) | `Executed Guarded tsc 13515` | **`Reused Guarded tsc 13515`** | `tsc 10657` | **no** |
| `AT_RANDOM` (`getauxval`, 4 bytes) | `Executed Guarded rand a37f3509` | **`Reused Guarded rand a37f3509`** | `rand b46f6d13` | **no** |
| address of `main` | `Executed Guarded addr 5a1f9f5741e9` | **`Reused Guarded addr 5a1f9f5741e9`** | `addr 5d6b2dc4e1e9` | **no** |
| `sched_getcpu` | `Executed Guarded cpu 1` | `Reused Guarded cpu 1` | `cpu 1` | by luck |

All four classify as `Guarded` and are reused. Three of the four observables differ from what a
native execution of the same command would print. By the engine's own definition of a safe hit
("guarded reuse matches native execution"), these are **incorrect hits**, and they are not
hypothetical: each is a six-line C program.

Classification of each channel in the brief's terms:

| channel | engine behaviour |
| --- | --- |
| vDSO `clock_gettime`/`gettimeofday`/`time` | **B — controlled.** The tracer patches the vDSO time entry points to syscalls at exec, and re-arms after every exec, so the read becomes interceptable (`disarm_vdso_time`, `ensure_vdso_disarmed`). |
| `RDTSC` / `RDTSCP` | **D — missed.** No instruction is intercepted; `Guarded` release the record. |
| `RDRAND` / `RDSEED` | **D — missed by construction** (same class; not separately measured). |
| `AT_RANDOM` | **D — missed.** The auxiliary vector is written by the kernel at exec and read from memory. |
| ASLR / address observation | **D — missed.** |
| `getrandom`/`getentropy`, `clock_gettime` via syscall, `gettid` | **A — observed and refused** (`Nondeterministic`, see the CPython arms). |
| mapped mutable files, shared memory | handled elsewhere (existing contract) |
| CPUID-dependent behaviour | **untested** |

## Why this is not patchable in the tracer

`ptrace` interposes on syscalls. `RDTSC`, an auxv read and an address observation are memory or
instruction operations with no kernel transition. Detecting them requires disassembly (rejected:
self-modifying code, JIT output, `dlopen`ed objects make a static scan advisory at best),
single-stepping everything (rejected: two orders of magnitude cost), or a deterministic runtime
that owns the address space (Hermit/DetTrace-style rewriting — the D-mode of the brief, which this
round did not build).

## What the contract must therefore say

The transparent contract is sound **only for programs whose nondeterministic observations are
syscall-mediated**. Everything the project measured as supported (compilers, `gzip`, the denied-
create fixtures) is in that class; nothing in the release notes said so, and this audit is the
correction.

An honest revision of the claim, in one sentence: *reuse matches native execution for programs
that do not read the timestamp counter, the auxiliary vector, or their own addresses, and do not
use other instruction-level entropy sources.*

## Cheap narrowing that was NOT implemented

A static scan of the executable's `PF_X` segments for `0F 31` (`RDTSC`), `0F 33` (`RDPID`),
`0F C7 /6` and `0F C7 /7` (`RDRAND`/`RDSEED`), refusing classification when found, would catch the
common case at the cost of false refusals for code that contains the bytes but never executes them.
It does **not** help `AT_RANDOM` or address observation, so it would narrow the exposure without
closing it. It was left out rather than half-done: a mitigation that leaves the contract's central
claim false is worse than a precise statement of the boundary.

## Consequence for prior evidence

Every certified workload in previous rounds is a Unix tool or a build step; none prints TSC, auxv
or addresses (that would be visible in its output). The existing results are therefore not
invalidated, but they were never a test of this boundary either. The honest statement is: **the
audit adds a limit to the claim; it does not retract a measurement.**

## Reproduction

```bash
gcc -O1 -o /tmp/hidden benchmarks/research/generations6/fixtures/hidden.c
for w in rdtsc auxv getcpu addr; do
  rm -rf /tmp/h1; TRACEJIT_CACHE_DIR=/tmp/h1 target/release/tracejit run --json -- /tmp/hidden $w
  TRACEJIT_CACHE_DIR=/tmp/h1 target/release/tracejit run --json -- /tmp/hidden $w
  /tmp/hidden $w
done
```

The second line should report `Ineligible`/`Nondeterministic`, or reproduce the first value; today
it does neither.

## Verdict

H3: **FALSIFIED**. Hidden channels are neither detected nor excluded by the declared contract, and
the declared contract does not disclose the exclusion. Transparent-mode reuse should not be
described as matching native execution without this qualification.
