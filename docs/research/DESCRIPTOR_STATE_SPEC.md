# Descriptor-state model: typed origins for the standard descriptors

Status: implemented in `tracejit-trace`, `tracejit-effects`, `tracejit-guards`. Covers `fcntl`
queries only; see "Not modelled" for what remains refused.

## Why the three standard descriptors are special

The tracer's process model tracks descriptors it saw created (`File`, `InternalPipe`, `Epoll`,
`NullDevice`, `Network`) and treats a pure query about one of them as process-local: the flags are a
function of the program's own traced calls, so no guard is needed.

Descriptors 0, 1 and 2 are not created by the program. They arrive with the `exec`, and their state
was decided by whoever started TraceJIT. Treating them as process-local is wrong; treating them as
unmodellable refuses every program that asks. The model distinguishes them by **origin**, which is
the only property that makes one answer a constant and the other an input:

| descriptor | origin | who decided its state | at replay |
| --- | --- | --- | --- |
| 0 | `InheritedStdin` | the caller of TraceJIT, via `Stdio::inherit()` | the value is an **input**: re-observed with the same `fcntl` on this process's descriptor 0 |
| 1, 2 | `TracerCapturePipe` | TraceJIT's own `Stdio::piped()` capture pipe | the value is a **constant of the construction**: checked against it, never re-observed |

Measured on this host to confirm the construction is what it is claimed to be: natively,
`F_GETFL(1) == F_GETFL(2) == 32769` (`O_WRONLY|O_LARGEFILE`, because the shell's descriptor is a
file); under TraceJIT they are `1` (`O_WRONLY` only, a pipe). `F_GETFD` is `0` in both cases.

## Recorded state

```text
DescriptorFlagsRead {
    fd, command, value,
    origin: InheritedStdin | TracerCapturePipe,
    credential: Option<Hash>,
}
```

## Admitted commands

| command | fd 0 | fd 1/2 |
| --- | --- | --- |
| `F_GETFD` | recorded, re-observed | recorded, must equal `0` |
| `F_GETFL` | recorded, re-observed | recorded, must equal `O_WRONLY` |
| `F_GETOWN`, `F_GETLEASE`, `F_GETPIPE_SZ` | recorded, re-observed | **refused** (the construction does not fix a value) |

The tracer reads the answer from the tracee's return register, so the record is the value the
program actually observed, not a re-derivation. For `TracerCapturePipe` a value that does not match
the construction refuses the execution at record time — the "no guard needed" case is only sound
because that equality is checked, not assumed.

## Replay validation

* `InheritedStdin`: the credential digest must match (a different caller identity may hold a
  different description), then `fcntl(0, command)` is executed and must return the recorded value.
  A closed descriptor 0 (`EBADF`) refuses.
* `TracerCapturePipe`: `fd` must be 1 or 2, the command must be one whose value the construction
  fixes, and `value` must equal it. No syscall is made: the claim is about TraceJIT's own spawn, not
  about the environment.

## Why the earlier revert does not apply

Phase AD promoted these queries to `PendingSyscall::None` — "process-local, no record, no guard" —
and then reverted the promotion because no frozen-census cell moved. That reasoning no longer holds
in two ways. First, CPython's `F_GETFD` on the standard descriptors was one of the two refusal
classes left after the bytecode-cache work, so a workload needs it. Second, the revert's premise was
wrong for descriptor 0: its open file description belongs to the caller, so a program that branches
on `F_GETFL(stdin)` cannot be replayed from a record taken under different flags. The mechanism
here is deliberately not the reverted one: the value is recorded and re-observed.

## Not modelled

* Descriptors above 2 inherited from an unobserved parent stay `UNKNOWN`. Their identity, offset,
  flags and sharing cannot be established from the trace.
* Mutating commands (`F_SETFL`, `F_SETFD` beyond `FD_CLOEXEC`, locks, seals, owner, pipe size) keep
  their existing treatment; nothing here makes them process-local.
* `fcntl` queries about a *pipe created by the program* were and remain unguarded-but-process-local
  (`InternalPipe`): the pipe is the program's own object. This change does not touch that path.
* `kcmp`-based open-file-description identity is still unavailable on this kernel and is not used.

## Tests

* `tracejit-trace`: `fcntl_flag_queries_refuse_inherited_descriptors` now asserts the recorded
  origin for descriptor 0 and the retained refusal above descriptor 2.
* `tracejit-guards`: `a_capture_descriptor_record_holds_only_its_constructed_values` (accepts the
  two constructed values, refuses a different `F_GETFL` and an unmodelled command);
  `an_inherited_descriptor_record_is_re_observed_on_descriptor_zero` (the live answer passes, a
  one-bit change refuses).
* `tracejit-cli`: `a_stdin_descriptor_query_is_guarded_against_a_different_open_mode` — the same
  pathname opened `O_RDONLY` and `O_RDWR` must not share a record; the second configuration does
  not reuse.

Observed effect on the census: the three `fcntl query 1 on inherited or unclassified fd 0/1/2`
reasons disappear from every CPython arm. That is a resolution of a semantic class, not additional
certified coverage — CPython still refuses for genuine nondeterminism.
