# TJ-T2-002 evidence: the backup-link abort

Reproducible material for [`../report-002-backup-link-abort.md`](../report-002-backup-link-abort.md).
Everything here was produced outside the repository and is copied in unchanged. Nothing in this
directory is production code.

## What is here

| Path | What it is |
| --- | --- |
| `reproducers/probe_abort.py` | The trial driver: `plan2.py` plus a 0.5 ms sampler of the workspace, a full on-disk dump at the moment of failure, and an optional external syscall trace. |
| `reproducers/create_demo.c` | The traced fixture: `open("out.txt", O_CREAT\|O_EXCL\|O_WRONLY, 0600)`, write 16 × `R`, close. |
| `reproducers/linkspy.c` | `LD_PRELOAD` shim that logs `linkat`/`link`/`unlink`/`unlinkat`/`rename`/`renameat`/`renameat2` for paths containing `restore-backup`, `out.txt` or `.w`. It logs only in the supervisor (it checks `/proc/self/exe`), because a write by the traced child becomes an observed output of the program under test. |
| `reproducers/renlink.c` | Two threads, no TraceJIT: one renames `tmp` onto `out.txt` in a loop, the other calls `linkat("out.txt", backup)` in a loop. Counts `ENOENT`. |
| `reproducers/renlink2.c` | The same, plus a `stat` of the source before each `linkat`, to separate "the name is absent" from "only `linkat` fails". |
| `traces/syscall-trace-abort.txt` | The three syscalls of one abort, in order, from the shim. |
| `dumps/*.json` | One record per observed abort: exit status, full stderr, the work-directory listing with inode numbers and modes, restore-intent files, the sampler's event list, and how many inodes the competing writer created. |
| `sweep-c.out` | One complete 500-trial sweep, unfiltered: oracle, cold record, every abort line, `STATS`, `ABORT_TRIALS` and the full per-trial `SCHEDULE`. |
| `patched-sweep/` | One complete 500-trial sweep of the repaired build, with its binary SHA-256 and source commit. Zero aborts; it is one observation, not a rate. |
| `environment.txt` | Kernel, distribution, toolchain, compiler, Python, filesystem type, CPU count, `pid_max`, and the SHA-256 of every input and of the binary under test. |

Sweeps A and B were run before the full-output capture was added: only their printed `STATS` line,
their `ABORT_TRIALS` line and the per-abort dumps were retained, and those are reproduced in the
report. Sweep C is the one with a complete transcript. All three used the same driver and the same
parameters.

`patched-sweep/` is a fourth and separate run: the same driver and parameters against the **repaired**
build, not the build described just below. Its binary SHA-256 and source commit are recorded in that
directory.

## The binary under test

```
tracejit 0.3.0-beta.1
SHA-256 8e1904ee35eced9f4b557ec987f6cb822ea9306933fd812594cffd10968dc268
built from ed18578 with rustc 1.100.1 (20ddd0171 2026-11-25), release profile,
CARGO_TARGET_DIR outside the repository
```

## Reproduction

Work from the **root of a checkout of this repository** (the directory that contains `crates/`). Every
helper is built from a committed source in `reproducers/`. Build products go to scratch paths outside
the checkout; the commands below use `/tmp/tj-t2` for the traced fixture and
`$HOME/tj-t2-artifacts` for the shim and the link-race program.

The fixture path is not free: the preserved historical driver
`reproducers/probe_abort.py` has `FIX = "/tmp/tj-t2/create_demo"` on line 2, and its digest is
recorded in `environment.txt`. That file is kept unchanged on purpose, so the sequence below builds
the fixture at exactly that path. Only the fixture lives on `/tmp`; the harness root (`T2ROOT`) must
stay on a filesystem the tool accepts for outputs, as the note at the end of this section says.

```bash
cd "$(git rev-parse --show-toplevel)"          # working directory for every command below
export TJ_T2_ARTIFACTS=$HOME/tj-t2-artifacts
mkdir -p "$TJ_T2_ARTIFACTS"

# the traced fixture, at the path probe_abort.py expects
mkdir -p /tmp/tj-t2
cc -O2 -Wall -Wextra -o /tmp/tj-t2/create_demo \
  research/tj-t2/tj-t2-002/reproducers/create_demo.c

# one 500-trial sweep
T2ROOT=$HOME/tj-t2-run/p2ev BIN=$HOME/tj-t2-build/release/tracejit TRIALS=500 \
  python3 research/tj-t2/tj-t2-002/reproducers/probe_abort.py

# one run with the syscall trace
cc -O1 -shared -fPIC -o "$TJ_T2_ARTIFACTS/linkspy.so" \
  research/tj-t2/tj-t2-002/reproducers/linkspy.c -ldl
LINKSPY_LOG=$HOME/spy.log LD_PRELOAD="$TJ_T2_ARTIFACTS/linkspy.so" \
  T2ROOT=$HOME/tj-t2-run/p2spy BIN=$HOME/tj-t2-build/release/tracejit TRIALS=20 \
  python3 research/tj-t2/tj-t2-002/reproducers/probe_abort.py

# the kernel side, without TraceJIT
cc -O2 -pthread -o "$TJ_T2_ARTIFACTS/renlink" \
  research/tj-t2/tj-t2-002/reproducers/renlink.c
mkdir -p "$TJ_T2_ARTIFACTS/rl" && "$TJ_T2_ARTIFACTS/renlink" "$TJ_T2_ARTIFACTS/rl" 8
```

`BIN` is the release binary you want to sweep. The historical sweeps used the unpatched build
recorded above; `patched-sweep/` used the repaired build recorded there.

Observed counts are history, not an expected yield. The retained sweeps produced 3 aborts (sweeps A
and B) and 4 (sweep C) in 500 trials, and the original sweep produced 3; the shim run produced 1
abort in 20 trials. A new run may produce none, and a run with no abort has not failed. The abort is
an interleaving, not a seeded outcome: the harness sets the writer's delay from the trial index and
nothing else, so the same command on the same host can differ.

The harness root must be a filesystem the tool accepts for outputs. `/tmp` is overlayfs here and
outputs are refused there (`output filesystem type 0x794c7630 is outside the supported allowlist`);
the workspace volume under `$HOME` is ext4 (magic `0xef53`).

## What the material does and does not establish

* The syscall trace establishes the failing operation: `linkat(destination, <namespace>/0)` returned
  `ENOENT` before any destination was mutated.
* The two standalone programs establish that `linkat` on a name that another thread keeps replacing
  by `rename` returns `ENOENT` at a high rate while `stat` on the same name almost always succeeds.
* Neither establishes the exact kernel inode state during each observed abort. That explanation is
  supported by the kernel check in `vfs_link` and by the measurement, not observed directly.
