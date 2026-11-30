# Hardware nondeterminism: what the kernel will trap, and what that is worth

Phase 6 found three fixtures that produce different output on every run and are still classified
`Guarded`: `RDTSC`, `AT_RANDOM`, and a program that derives its output from an address. Phase 6 also
stated that instruction-level nondeterminism "cannot be addressed through ptrace". That claim was too
broad, so this round probed the kernel mechanism directly.

## Probe

`benchmarks/research/generations7/fixtures/tsc_probe.c` (plus `tsc_probe_dso.c`) arms
`prctl(PR_SET_TSC, PR_TSC_SIGSEGV)` and then executes `RDTSC`, reporting whether the instruction
faulted, whether the process survived, and whether `PR_TSC_ENABLE` restores normal operation.

| mode | trap installed | `RDTSC` faulted | restored after `PR_TSC_ENABLE` |
| --- | --- | --- | --- |
| main executable | yes | yes | yes |
| `fork` (child and parent) | yes | yes | yes |
| thread | yes | yes | yes |
| `dlopen`ed shared library | yes | yes | yes |
| static binary | yes | yes | yes |
| after `execve` | yes | yes — process dies with `SIGSEGV` | n/a |

**VERIFIED FACT.** No privileges were needed: `CapEff` is 0 and `NoNewPrivs` is 1 on this host.
(`benchmarks/results/generations7/environment.json` → `tsc_probe`.)

Three details matter for a real design:

1. The trap is per-thread state on Linux, and it survives `execve` — so a launcher stub could arm it
   for a target program without ptrace register surgery or a single-step loop.
2. The trap is inherited by `fork` and by new threads, so a multithreaded target does not need
   per-thread arming by the tracer.
3. `PR_TSC_ENABLE` restores correct behavior, which is what a supervisor needs to run its own
   timing code while the target is trapped.

## Why detection is not handling

`PR_TSC_SIGSEGV` converts `RDTSC` into a signal. For the program to continue, something must supply
a value. Whatever value is supplied is *not* the hardware counter, and the program can observe the
difference — so emulation changes semantics. Emulating with a monotonic synthetic counter is a
defensible design for a *deterministic* contract (it makes the replay defined), but it is not
transparent, and a transparent contract cannot claim it.

In the current architecture the tracer sees the fault as a `SIGSEGV` that did not come from the
program's own memory access. Two honest options:

- **Refuse** — treat a trapped instruction as an unsupported observation and decline reuse. That is
  strictly better than the current situation, where the record is reused and the bytes differ.
- **Restrict** — declare an explicit contract in which counters are virtualised, and accept that
  semantics changed. This is a deterministic-execution feature, not a cache feature.

Neither is implemented. What is implemented is the contract label that says the assumption is not
enforced, and a `strict` mode that refuses everything rather than guessing.

## What is still unhandled

- `RDTSCP` (same trap via `PR_SET_TSC`), `CPUID` leaves that report timing or topology,
  `RDRAND`/`RDSEED` (no per-thread trap; seccomp can refuse the syscall form only).
- `AT_RANDOM`, stack/heap/PIE addresses, thread identity: these are set by the kernel and the loader
  *before* the program runs, so trapping instructions cannot help; they need controlled process
  initialisation, which this round did not build because it would weaken ASLR and stack protection
  for ordinary native execution.
- Instruction scanning (I2/I3) is unsound as a negative: a static scan cannot see JIT code,
  `dlopen`ed objects, or self-modifying code, so "no `RDTSC` bytes found" proves nothing. A positive
  hit may justify refusal; a miss justifies nothing.
- DynamoRIO, Valgrind, QEMU, Hermit: not installed and not installable without network or
  privileges here. **UNAVAILABLE EVIDENCE.**

## Reproduction

```
gcc -O1 -o /tmp/p7/tsc_probe benchmarks/research/generations7/fixtures/tsc_probe.c
gcc -O1 -shared -fPIC -o /tmp/p7/libtsc_probe.so benchmarks/research/generations7/fixtures/tsc_probe_dso.c
gcc -O1 -static -o /tmp/p7/tsc_probe_static benchmarks/research/generations7/fixtures/tsc_probe.c
/tmp/p7/tsc_probe --fork --thread --dso /tmp/p7/libtsc_probe.so --exec
python3 benchmarks/research/generations7/hidden/reproduce.py
```
