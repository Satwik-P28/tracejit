# Safety model

TraceJIT is conservative. It does not claim that arbitrary programs are safe to
memoize.

## What `PROVEN` means

`PROVEN` means the required enforcement policy (seccomp plus a Landlock ruleset) was installed and
the execution was observed under it. It is **not** a proof of observational equivalence between
cached and fresh execution, and it does not make a reuse race-free. A record classified `PROVEN`
still depends on the guard contract, on the input-mutation assumption, and on the runtime contract.

The single authoritative statement of these rules is
[`docs/FINAL_CORRECTNESS_CONTRACT.md`](docs/FINAL_CORRECTNESS_CONTRACT.md). This file summarizes it;
if the two ever disagree, the contract wins.

## Observable and hidden dependencies

ptrace observes kernel crossings, not arbitrary userspace memory reads. V1
therefore preserves the entire inherited environment in the pre-execution identity
instead of pretending to know which getenv calls occurred. It adds executable,
runtime, cwd, file-content, and file-metadata guards from observed behavior.

The one exception is the supervisor's own fault-injection knobs
(`SUPERVISOR_INSTRUMENTATION` in `tracejit-core`): those names are removed from the
traced command's environment, so the child cannot inherit or read them and they are
therefore not part of the identity either. Nothing else is exempt by name or prefix:
a variable that only looks like a harness control is ordinary application
environment and is hashed, guarded and forwarded unchanged.

Standard input is part of that identity when it can be fingerprinted: the content
of a regular file, or the null device. A pipe, FIFO, socket or terminal cannot be
read without consuming it, so it carries no identity and no record is adopted
under one. The content of an inherited descriptor is never substituted for the
missing stdin identity.

Before the first userspace instruction of each exec, TraceJIT redirects the vDSO
`clock_gettime`, `gettimeofday`, and `time` entry points to real syscalls and
clears `AT_SYSINFO_EHDR`. If that cannot be completed, the trace is `UNKNOWN`
and is not reused. A missing clock syscall is not treated as proof that time
was unused. Other hidden userspace state can still exist. The adversarial suite
targets known effect paths, but it is not a proof over every Linux program.

## Nondeterminism and irreversible effects

Observed clocks, random devices, getrandom, process identifiers, mutable system
information, network reads or writes, signals, and unresolved IPC produce
NONDETERMINISTIC. Effect attempts that have no safe model, including failed
attempts that can influence control flow, produce UNKNOWN. Both disable reuse.
Missing-path filesystem results use explicit absence guards.

Filesystem writes are reusable only when the final regular file or deletion is
captured. Network mutation, device access, privilege changes, external databases,
and unknown kernel interfaces are not replayed.

## Guards and time-of-check/time-of-use

Guards check metadata before hashing. Strict mode always validates file contents
with BLAKE3. Fast mode is experimental and may accept an unchanged fingerprint
without hashing. Fingerprints contain device and inode identity, size and block
information, access/change/modification times, mode, link count, ownership, and
special-device identity. When ordinary identity metadata changes but mode and
ownership do not, a matching content hash can validate the file. Permission or
ownership changes still fail. Metadata is not equivalent to content, so strict
remains the default.

There is an unavoidable TOCTOU interval between guard validation and output
restoration. A candidate's guards are validated exactly once, immediately before
any output is restored, so the last observation sits directly against that window;
re-validating the whole guard set a second time was measured to double the work
without changing the window. The restore transaction does add two narrow checks at
publication: after the backups and before the destination rename it verifies that
the destination is still the inode it backed up and that the destination's
permission state did not change in place. A mismatch refuses the reuse. Those
checks cover the output being published, not any other input, so the interval
above remains for every other dependency.
GUARDED does not prevent another process from mutating an input afterward.
PROVEN narrows the executing process's effect surface, but current Landlock
policy does not freeze external processes or the filesystem. Use TraceJIT only
where concurrent mutation is controlled.

A warm-HIT fast path that skipped restore when destinations already matched was
evaluated and rejected for V1: Obs includes v2 atime, full restore resets atime,
and under `relatime` any consumer read between runs defeats the skip. Skipping
would also leave the same residual verify→return window as post-restore exposure;
that is not race elimination. See `benchmarks/results/final_stab_pr3/compare.md`.

Multi-output restore uses atomic single-path `rename` plus soft rollback. Hard
kill mid-apply may leave a mixed workspace; a durable per-pid restore-intent then
forces the next run to refuse HIT and re-execute, and it names the hard-link
backups so recovery removes them instead of leaving a destination that can never
be restored again. TraceJIT does not claim
multi-file atomic visibility or inode-preserving restore
(`docs/final/P0_RESTORE_DURABILITY.md`).

## Sandbox limitations

PROVEN requires Linux x86_64, successful seccomp-BPF installation, and Landlock ABI
3 or newer so file truncation is enforceable. seccomp denies V1 networking and
dangerous syscall classes. Landlock restricts path access. seccomp alone is not
path confinement, and Landlock alone does not classify all syscalls.

The first enforcement request is a discovery run unless a guarded profile already
exists. It is never labeled PROVEN. A compiled policy that cannot be installed
returns an error or a non-proven discovery result. A denied unexpected effect is
recorded and prevents promotion.

Landlock availability depends on kernel configuration and ABI. Capability-dependent
tests print an explicit skip reason when seccomp or the required Landlock ABI is
unavailable, or when policy installation is blocked by the execution environment.

## Cache and output security

The cache contains command stdout, stderr, exit codes, input metadata, inherited
environment values, and copies of output files. It can therefore contain secrets.
The default location inherits the user's filesystem permissions; V1 does not add
encryption or multi-user isolation. Do not share ~/.cache/tracejit across trust
boundaries.

Objects are rehashed on every read. Corruption stops reuse. Guard failure prevents
restoration. Before mutation, restoration validates every object and the output
open preconditions captured during tracing. Symlink substitutions, hard-linked
outputs, missing files that the original open could not create, non-writable
existing outputs, a destination replaced after the backup and an in-place
permission change all fail closed. Restoration failure also stops reuse rather
than continuing with a partially trusted result.

## Classification rules

- UNKNOWN means no reuse.
- Guard failure means no reuse.
- Irreversible external effects mean no reuse.
- Observation alone never produces PROVEN.
- No cached stdout, stderr, exit code, or output file is exposed before every guard
  succeeds.
- Unsupported enforcement never produces PROVEN.

## What is proved, what is observed, and what is assumed

Observed: syscall entries and exits that the ptrace loop models, plus metadata
TraceJIT reads itself for paths those syscalls name. That includes file content
hashes taken when an input is acquired, and the process tree events the tracer
follows for fork, vfork, and exec.

Proved, and only for a run labeled `PROVEN`: seccomp-BPF was installed and
Landlock ABI 3 or newer was installed for that process, after the recorded
effects were already `GUARDED`. seccomp is what blocks the syscall classes the
policy denies. Landlock is what confines the declared paths, including truncate.
Both have to succeed. If policy installation fails, the run is not `PROVEN`.
A failed sandbox spawn can fall back to an unenforced discovery trace; that
result is not promoted.

Not proved:

- That every influence on the process was a syscall. Ordinary memory reads are
  outside the trace.
- That a libc clock read was observed unless the vDSO time entry points were
  redirected. On success, `clock_gettime`, `gettimeofday`, and `time` in the
  vDSO become real syscalls before the program runs, and an observed clock is
  `NONDETERMINISTIC`. If the redirect cannot be completed, the trace is
  `UNKNOWN`. The `vdso_clock` fixture calls those libc functions, not
  `syscall(SYS_clock_gettime)`. A missing clock syscall is not evidence that
  time was unused.
- That no other process changes an input after guards pass and before restore
  finishes.
- That `Guard::NoUnexpectedEffects` checked anything. The variant always
  succeeds. The check that matters already happened at classification.
- That every kernel or libc behavior change is visible. Runtime identity
  guards the kernel release string, hostname, uid, gid, and related fields.
  It does not notice a behavior change that keeps those strings the same.
  Dynamic linker files are guarded only when the trace recorded them as inputs.
- That the cache is confidential. It is a directory of command outputs and
  environment values under the user's permissions.

Supervisor instrumentation: a closed list of `TRACEJIT_TEST_*` fault-injection
names is removed from the traced command's environment before the cache identity
is computed, so the excluded set and the child's environment are the same set.
Nothing is matched by prefix, and every other variable — including other
`TRACEJIT_TEST_*` names — is application environment that is hashed, recorded and
forwarded. The exact list and what each name does are in
`docs/OUTPUT_RESTORE_SEMANTICS.md` §10.

Assumed: the kernel's ptrace, seccomp, and Landlock behavior matches the
interfaces this code calls; the BLAKE3 implementation and SQLite store do not
silently corrupt a record that later rehashes successfully; and the operator
does not point TraceJIT at a command whose correctness depends on an unmodeled
channel. Those are engineering assumptions, not a verified computing base.
