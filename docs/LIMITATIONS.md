# Known limitations

TraceJIT is a research-oriented prototype. It is not a general guarantee of
execution equivalence, has not been peer reviewed, and has no production
adoption. The list below is deliberately explicit; a beta release that hides
these would be dishonest.

## Correctness boundaries

- **Validate-to-restore TOCTOU.** Guards are checked, then cached outputs are
  materialised. Another process can modify an input in the window between the
  two steps. Guards are validated once, immediately before the restore; that is
  the last observation point, not a filesystem freeze. A wrong hit is possible in
  principle; report it with the Break TraceJIT template.
- **No hard-kill atomicity for multi-output restores.** A single output is
  renamed into place atomically. Multiple outputs are staged, recorded with a
  restore intent, and rolled back on a detected soft failure. A hard kill
  (`SIGKILL`, power loss) between renames can leave a partially restored output
  set. Restore intent causes the next attempt to refuse a hit and retrace
  instead of exposing a mixed result.
- **Observation is ptrace-level.** TraceJIT sees modelled kernel crossings, not
  arbitrary userspace influence. Unmodelled syscalls, `io_uring` edge cases, or
  data passed through a helper the tracer does not observe can force a refusal
  or, in an unmodelled case, be missed. Fail-closed refusal is the intended
  behaviour; a missed effect is a bug.
- **`PROVEN` is not a proof.** It means seccomp and Landlock ABI 3+ were
  installed for that execution. Certificates never assert
  `FullEquivalenceProof`.
- **Determinism classes are conservative.** `UNKNOWN`,
  `NONDETERMINISTIC` and `EMPIRICALLY_STABLE` never reuse. That means many
  ordinary commands (Python, most shells, compilers) simply never hit.

## Performance boundaries

- Warm hits have a fixed cost of several milliseconds. Short commands lose.
  Multi-step ETL sessions can lose even when every individual hit is correct.
- Output materialisation and `fsync` dominate warm-hit time for large outputs.
  Hashing inputs is a minority of the cost.
- Eligibility under unmodified defaults is low: Most real-world commands read a
  clock, entropy, or process identity. The census in
  `benchmarks/releases/` records this rather than tuning the classifier to look
  good.
- Measured numbers are per-commit and per-host. They are not a promise about
  other machines or workloads.

## Platform boundaries

- Linux x86_64 GNU only. There is no macOS, Windows, AArch64, or musl build.
  `doctor` refuses other platforms instead of degrading silently.
- `ptrace` must be permitted. Under restrictive `yama.ptrace_scope` settings,
  TraceJIT refuses rather than working around the policy.
- The cache is local, unencrypted, and not isolated between users.

## Research results kept as negatives

- fs-verity as a content witness cannot be validated on the test kernel
  (`EOPNOTSUPP`); the prototype stays off the default path.
- Reflink-based restore (`FICLONE`) is unsupported on the test filesystem.
- Restore-intent elision saved approximately 0 ms and was rejected.
- Persisted success statistics for admission were not justified by measurement.
- Destination-match restore skipping saved nothing once outputs were consumed.

## Restored output metadata (Phase AC)

- Regular-file outputs are restored with their **recorded** ownership, mode, atime
  and mtime. That is an implementation choice, not a documented promise, and it is
  observable: a program that prints its output's mtime sees the recorded value.
- Consequence: a build system that compares mtimes can find a restored object
  older than an archive produced later, skip the archive step, and leave a stale
  member. Reproduced on Lua 5.4.6 and zlib 1.3.1
  (`docs/OUTPUT_RESTORE_SEMANTICS.md`, `benchmarks/phase_ac/stale_archive.py`).
  There is no general fix; the tested workarounds are to touch restored outputs,
  force the dependent step, or cache the whole build instead of the compiler.
- Fresh timestamps were rejected: TraceJIT replays cached stdout, so a fresh mtime
  would make a replayed observation describe a workspace that no longer exists
  (measured divergence of 2 s in `benchmarks/results/phaseac/metadata_observation_allocator_entropy.json`).

## Research results not adopted: generation-bound reuse

- A generation store built by copying the discovered dependency set is correct under its own
  contract but is **not a snapshot**: against a writer alternating two consistent states,
  construction produced a state that never existed in 21 of 30 attempts (2 of 30 with
  re-hash-and-retry), and its hit path cost 4.5–5.7× the released guarded reuse at 100 MiB–1 GiB.
- Hard-linked generations are not immutable: 20 of 45 post-validation interleavings exposed stale
  bytes, because the generation shares the live inode.
- reflink (`FICLONE`) and fs-verity were unavailable on the test host, so snapshot-backed and
  verified-content variants are unmeasured, not refuted.
- Nothing from `research/immutable-generations` is merged or released; the evidence and the
  falsifiable next experiment are in `docs/research/GENERATION_FEASIBILITY_REPORT.md`.

## Research results not adopted: generation consistency (second experiment)

- The four consistency notions (point-in-time, committed generation, per-file, cross-file) differ:
  a copy read in reverse order was point-in-time consistent but never a committed generation in
  6/6 random trials, while a copy in manifest order produced captures that provably never existed.
- Copy-based generation construction is not atomic: no snapshot mechanism is available on this
  host (no btrfs, no reflink, no fs-verity, no `CAP_SYS_ADMIN`), so construction remains
  copy-and-hope. Verification only helps when the expected manifest predates the copy.
- Incremental storage maintenance (structural sharing, CDC, bounded deltas) does not reduce
  transparent lookup cost, which is dominated by re-hashing the dependency set; only an explicit
  managed-workspace root gives O(1) lookup, under a different contract.
- The published v0.3.0-beta.1 refuses reuse for CPython processes on this host (bytecode-cache
  writes and `fcntl` on inherited descriptors), so the Python workloads have no functioning guarded
  reuse baseline. Firebuild, workflow-native caches and filesystem snapshots were unavailable and
  are reported as such, not simulated.
- Concurrent collection and concurrent publication-with-readers are not fully verified; see
  `docs/research/GENERATION_PROTOCOL.md` for the open questions.

## Release-engineering boundaries

- Byte-for-byte reproducible builds are not claimed; the manifest exists so a
  second build can be compared by hand.
- Artifact attestations require GitHub OIDC and are not produced by the local
  packaging script.
