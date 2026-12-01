# TraceJIT v0.3.0-beta.1 — public research beta

This is the release body for the qualified beta. The artifact, its digests and the gate results are
recorded in `docs/RELEASE_QUALIFICATION_V03.md` §11; the tag and release are created at the revision
that section names. The previous release, `v0.2.0-beta.1`, is unchanged and is not withdrawn.

TraceJIT reuses an unmodified Linux x86_64 command only when the dependencies it observed on an
earlier run still pass synchronous guards. Anything it cannot re-check — the clock, entropy,
process identity, the network, an unmodelled syscall — makes it run the command again.

## Why beta, and what beta does not mean

The alpha candidate carried one known release blocker: recovery of an interrupted restore decided
which files to delete from a generated *name shape*, so a pre-existing file at a planned backup
path could have been named as cleanup. That defect is fixed in this revision, and the fix is
pinned by a real `SIGKILL` experiment. Beta means: the known correctness defects that were open
against the candidate are closed, the evidence is in the repository, and an independent person can
reproduce the measurements.

Beta does **not** mean production-ready, race-free, or equivalent to fresh execution. Three
limitations remain and are part of the contract, not footnotes:

1. **Validate-to-restore TOCTOU.** Guards pass once, then outputs are restored. A process that
   changes an input in that window causes stale output to be served. This is reproduced, not
   theoretical, and it is not fixed. The operating assumption of this prerelease is that no
   external process modifies an input during the reuse window.
2. **Multi-output restore is not crash-atomic.** A single file is replaced atomically. A hard kill
   between two output renames leaves a mixed workspace until the next run refuses the hit and
   re-executes. The durable restore intent makes the next run refuse; it does not undo the mixture.
3. **Native eligibility is low.** Ordinary programs read entropy or the clock through libc, so
   reuse usually requires an explicit controlled contract. Native eligibility measured 2 of 49
   attempted workloads (4.1 %); under `allocator-entropy-v1` it was 12 of 49 (24.5 %).

Two more statements belong in the release, not in a footnote: `PROVEN` means the seccomp and
Landlock policy was installed and the execution was observed under it — never equivalence; and
competing systems win on several measured workloads (see "Measured outcomes" below).

## What is in this release, since v0.2.0-beta.1

Correctness:

- **Environment identity is sound.** The old lookup key skipped every variable whose name started
  with `TRACEJIT_TEST_` while still handing it to the child, so a program that read one could be
  served the previous value's output. The exclusion is now a closed list of supervisor-only
  fault-injection knobs, removed from the child's environment before the identity is hashed; any
  other variable is ordinary application environment and is hashed, recorded and forwarded.
- **Restore intent is write-ahead.** The durable intent is persisted before the first backup link
  exists and names every link the restore will create, so a killed restore cannot orphan an
  unnamed second link.
- **Backup ownership is established, not inferred.** Backups live in an exclusively created, `0700`
  per-transaction directory inside the destination's own directory. The intent records each link's
  `(device, inode)` identity and, per directory, an unguessable 128-bit ownership token written
  inside that directory. Recovery unlinks a recorded path only when it is that identity inside a
  namespace whose token matches, and removes a namespace only when it holds nothing but its own
  token: a pre-existing file, a file that merely looks like a backup, a namespace from another
  writer, and an empty `0700` directory that happens to carry the generated name and owner are all
  left in place. A real `SIGKILL` at the `after-intent` boundary with a planted file at one
  recorded namespace path and a planted empty directory at the other confirms it.
- Recovery and restoration share one exclusive lock, scoped to the cache root
  (`<root>/restore.lock`), not to the host.

Reproducibility and evidence:

- The pinned benchmark input is acquired through a verified fallback chain with bounded timeouts,
  digest-checked before atomic promotion; a corrupt cached archive is repaired.
- Enforcement is qualified end to end on a Landlock ABI 8 host, including enforced reuse with the
  full lifecycle asserted (11/11).
- Publication tables are generated from committed raw evidence (`benchmarks/phase_af/build_tables.py`,
  8 tables with integrity tests); no benchmark number in the paper is transcribed by hand.
- The research paper, raw evidence, benchmark scripts and reproduction instructions ship in the
  repository, not in a separate bundle that can drift.

## Measured outcomes — wins and losses in the same table

One host, cold cache, 25 invocations, each verified against a native oracle. TraceJIT means
`--contract allocator-entropy-v1`, the only policy under which these workloads reuse.

| workload | native | TraceJIT | Firebuild 0.8.6.2 | verdict |
| --- | ---: | ---: | ---: | --- |
| `bzip2 -9 -k`, 1 MiB | 2846.7 ms | **545.3 ms** | 3119.4 ms (declines to reuse) | TraceJIT only reuse; 5.22× vs native |
| `gzip -9 -n -k`, 1 MiB | 882.7 ms | 425.0 ms | **254.7 ms** | Firebuild faster |
| `gzip -9 -n -c`, 1.2 MiB text | 1856.3 ms | **276.9 ms** | 268.0 ms | roughly equal |
| `sed`, 200k lines | 1824.1 ms | 885.8 ms | 2113.9 ms (**561.4 ms** tuned) | Firebuild faster when configured to cache `sed` |
| `sha256sum`, 1 MiB | **94.5 ms** | 377.2 ms | 247.9 ms | both lose |

`bzip2` is an applicability result: both tested Firebuild versions refuse a command that sets its
output's timestamps. That is not a claim that TraceJIT replays faster than Firebuild in general. In
the wider corpus 4 workloads show positive cumulative savings and 9 are slower than native;
`ccache` 4.10.2 is far faster at compilation (4.54 ms vs 65.18 ms for one cached object).

## Supported environments

Linux x86_64 (GNU libc), `ptrace` permitted. `GUARDED` reuse needs no sandbox. `PROVEN` needs
seccomp-BPF and Landlock ABI ≥ 3; without them `--enforce` never reuses and labels nothing
`PROVEN`. `tracejit doctor` reports what this host can do and refuses the rest. There is no macOS,
Windows, AArch64 or musl build.

## Install (once published)

```bash
version=0.3.0-beta.1
name="tracejit-v${version}-x86_64-unknown-linux-gnu.tar.gz"
base="https://github.com/Satwik-P28/tracejit/releases/download/v${version}"
curl -fsSLO "${base}/${name}" && curl -fsSLO "${base}/SHA256SUMS"
sha256sum -c --ignore-missing SHA256SUMS
tar -xzf "$name"
install -m 755 "tracejit-v${version}-x86_64-unknown-linux-gnu/tracejit" ~/.local/bin/tracejit
tracejit doctor
```

Uninstall: remove the binary and the cache directory `doctor` reports.

## Verification

`docs/RELEASE_QUALIFICATION_V03.md` §9 records the source revision, the artifact digests, the
clean-install run, the installer failure paths and the exact gate commands this artifact passed.
Byte-for-byte reproducible builds are **not** claimed; the provenance manifest records the commit,
toolchain, lockfile digest and every member digest so a second build can be compared by hand.

## Documentation

- [Correctness contract](FINAL_CORRECTNESS_CONTRACT.md) — the authority on behaviour and limits
- [Known limitations](LIMITATIONS.md) · [Safety](../SAFETY.md) · [Security](../SECURITY.md)
- [TOCTOU boundary](TOCTOU_CORRECTNESS_BOUNDARY.md) · [Output restore semantics](OUTPUT_RESTORE_SEMANTICS.md)
- [Research report](FINAL_RESEARCH_REPORT.md) · [Reproduction package](REPRODUCTION_PACKAGE.md)
- [External benchmark reproduction](EXTERNAL_BENCHMARK_REPRODUCTION.md)
- Paper: `paper/main.tex` and `paper/main.pdf`
