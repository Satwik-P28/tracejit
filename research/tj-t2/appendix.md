# TJ-T2 appendices

Two results added after the survey. Neither changed a production file. Both were produced with the
repository at `d0ffd96`.

- **Appendix A** settles the open Q1 question: can a traced command write through an inherited
  regular-file descriptor? **Proven by code reading.**
- **Appendix B** settles the Q6 ordering consequence: does a replay differ from a direct execution in
  the merged stdout/stderr byte sequence? **Proven by execution plus code reading.**

A third result — plan 2, the statistical race — was **not run**. The reason is recorded in
`test-plans.md` §"Plan 2 result": this host has no Rust toolchain and no prebuilt binary.

---

## Appendix A — writes through an inherited regular-file descriptor (Q1)

### Answer

Three cases, three different answers. The owner's scenario — *open a file, fork or exec, then write
through the inherited descriptor* — is case 2, and it is **permitted and captured**.

| # | How the descriptor was inherited | Write permitted? | What the guard sees | Established by |
| --- | --- | --- | --- | --- |
| 1 | From the supervisor, across the trace boundary (fd ≥ 3 already open at `exec`) | The execution is refused before any write matters | an `Unknown` effect raised at start-up; if a write happened it would also be an `Ipc` effect | code reading |
| 2 | From a `fork`/`clone`/`exec` **inside** the traced tree | **Yes** | an ordinary file write, captured as an output artifact for that path | code reading |
| 3 | stdin (`fd 0`) is a regular file and the command writes to it | Refused as an input the record cannot replay | `WriteEffect::Ipc`, class `NONDETERMINISTIC` | code reading |

### Case 1 — inherited from the supervisor

`crates/tracejit-trace/src/linux.rs:4923-4943` — `fn initial_descriptor_table` enumerates
`/proc/<pid>/fd` and classifies every entry with `inherited_fd_state`
(`crates/tracejit-trace/src/linux.rs:4393-4405`): a live absolute path becomes
`FdState::InheritedFile(path)`, a socket becomes `FdState::Network`, anything else `FdState::Other`.

`crates/tracejit-trace/src/linux.rs:880-884` collects every initial descriptor above 2, and
`:929-939` pushes an `UnknownEffect` for each:

> `"inherited descriptor {fd} beyond stdin is not modelled; its identity, offset, flags and shared open description cannot be guarded"`

The comment at `:876-879` states the intent: "Descriptors above stderr are inherited state, not
effects created by this execution. … no record containing one may become reusable. Core refuses these
invocations before lookup; this effect is a second line of defence."

So this case cannot produce a replayed write: the record is `UNKNOWN` from the first effect onward.

### Case 2 — inherited inside the traced tree (the owner's scenario)

`crates/tracejit-trace/src/linux.rs:585-620` — `adopt_child` installs the child's state as
`..inherited`, a copy of the parent's `ProcessState`. The descriptor table is therefore copied, and an
entry the parent created stays `FdState::File(path)` in the child.

`write`, `pwrite64` and `writev` are mapped to `PendingSyscall::Write`
(`crates/tracejit-trace/src/linux.rs:1835-1842`). On success the handler matches the descriptor:

- `crates/tracejit-trace/src/linux.rs:3450-3458` — `Some(FdState::File(path)) => Effect::Write(WriteEffect::File(FileWrite { path, operation: CreateOrModify, semantic: ExistingWrite }))`.

That effect enters the output set: `crates/tracejit-core/src/lib.rs:1784` `fn output_paths` gathers
write paths, and `crates/tracejit-core/src/lib.rs:1399-1445` hashes the final content into an
`OutputArtifact`. At reuse the guard set carries the path's pre-state obligation and the restore
writes the recorded final bytes.

`exec` does not undo this. `crates/tracejit-trace/src/linux.rs:1112-1113` drops only close-on-exec
entries and keeps the rest, with the comment "execve unshares CLONE_FILES and replaces the address
space. Do not reset `descriptor_sharing`: inherited open descriptions remain shared."

**What this means for completeness.** The write *is* observed, but as a captured artifact, not as a
guarded input (survey §1: `crates/tracejit-effects/src/lib.rs:187` gives `Write(File)` `guardable:
false`). Two consequences the survey already lists apply here unchanged: the child's write is
replayed by the supervisor, not by a child, and a program that observes that file's metadata inside
the same execution has that observation guarded separately.

### Case 3 — stdin is a regular file

Reads are special-cased and either guarded or refused:
`crates/tracejit-trace/src/linux.rs:3382-3391` refuses a read from an inherited regular descriptor
that is not the modelled stdin stream (`"read from inherited descriptor {fd} is not replayable"`).

Writes have no such arm. `FdState::InheritedFile` falls through to the catch-all at
`crates/tracejit-trace/src/linux.rs:3473-3478`:

> `Effect::Write(WriteEffect::Ipc(IpcWrite { operation: format!("write to unclassified fd {fd}") }))`

and `crates/tracejit-effects/src/lib.rs:1777` turns a `WriteEffect::Ipc` into `Nondeterministic`, so
the record is ineligible. A write to an inherited regular descriptor is therefore refused, but as an
unclassified-descriptor effect, not as a typed refusal.

### Why fd 1 and fd 2 are not a fourth case

The supervisor starts the tracee with piped stdout and stderr
(`crates/tracejit-trace/src/linux.rs:810-815`, `.stdout(Stdio::piped())`,
`.stderr(Stdio::piped())`). The tracee's fd 1 and fd 2 are pipe write ends, so
`inherited_fd_state` returns `FdState::Other` for them, and
`crates/tracejit-trace/src/linux.rs:3472` (`Some(FdState::Other) if fd == 1 || fd == 2 => {}`)
deliberately records nothing: those writes are the captured streams. A caller's `> out.txt`
redirection therefore does not become a file effect of the command; it becomes the supervisor's own
file descriptor, which the supervisor writes the recorded stream to.

### Method and limits

This answer is **proven by code reading**, not by execution. I did not run the synthetic
fork-and-write program: this host has no Rust toolchain (`cargo: command not found`) and no prebuilt
`tracejit` binary, and installing one needs network access, which the task forbids. The code path is
straight-line and unambiguous for all three cases, so an execution would confirm rather than decide.

Still open, and not decided here: whether a *typed* `Ipc` refusal for case 3 is the intended reading
(the message says "unclassified fd", which does not name the inherited identity the start-up refusal
cares about). That is a labelling question, not a safety one.

---

## Appendix B — merged-stream ordering: direct execution vs replay (Q6)

### Answer

A direct execution writes the two streams in **program order**. A TraceJIT replay writes **all of
stdout, then all of stderr**. For a command that alternates the two streams and whose consumer merges
them, the replayed byte sequence differs from the real one. This is **proven by execution** for the
native side and **proven by code reading** for the replay side.

### The measurement (native side, executed)

Run in `/tmp/tj-t2-q6`, outside the repository. Nothing in the repository changed.

```c
/* duo.c — four unbuffered writes, alternating fd 1 and fd 2 */
#include <unistd.h>
#include <string.h>
static void w(int fd, const char *s){ (void)!write(fd, s, strlen(s)); }
int main(void){ w(1,"A1\n"); w(2,"B1\n"); w(1,"A2\n"); w(2,"B2\n"); return 0; }
```

```bash
cd /tmp && mkdir -p tj-t2-q6 && cd tj-t2-q6
cc -O2 -Wall -Wextra -Werror duo.c -o duo
: > merged.log && ./duo > merged.log 2>&1
od -c merged.log
```

Observed (cc 13.3.0, Ubuntu 24.04, one host):

```
0000000   A   1  \n   B   1  \n   A   2  \n   B   2  \n
0000014
```

Program order is preserved when both descriptors name the same regular file.

### The replay side (read from code)

`crates/tracejit-cli/src/main.rs:586-589`:

```rust
io::stdout().write_all(&report.stdout)?;
io::stdout().flush()?;
io::stderr().write_all(&report.stderr)?;
io::stderr().flush()?;
```

There is no branch between the two writes. `report.stdout` is the complete recorded stdout and
`report.stderr` the complete recorded stderr, so the merged sequence is necessarily
`A1 A2 B1 B2` for this fixture.

### Scope of the claim

- The reordering applies to the **executed** arm under TraceJIT as well, because `present_report` is
  the same for both arms. It is a difference against a *direct* execution, not against a cold
  TraceJIT run. The contract defines `Obs(E)` per stream, so this is a documented-boundary
  consequence rather than a broken promise — but it is now measured, not assumed.
- It matters only when a consumer merges the streams and depends on order: `> log 2>&1`, `|&`, a
  single-pipe log collector, or a test harness that greps one merged log.
- Per-stream bytes are unaffected. The fixture's stdout alone is `A1\nA2\n` and stderr alone is
  `B1\nB2\n` in both arms.
