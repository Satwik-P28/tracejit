# Prior-art matrix (Research 04, §1)

## Scope and honesty statement

This matrix records what each line of prior art does, what it assumes, and whether the current
research harness has it. **Inspection status is recorded per row.** Only two things were actually
inspected locally in this research line: the owner's CDG repository (cloned, round-32
`incremental_store.py` and round-131 `budget_archive.py` read) and the published TraceJIT binary
(probed with `explain --json`). Nothing else was built or run, and no version or commit is claimed
for a repository that was not fetched. URLs are given so the next round can pin them.

Legend: `INSPECTED-LOCAL` = code read here; `DOCUMENTED` = characterised from its published
description, not inspected this round; `NOT-BUILT` = could not be built here (no toolchain).

## Matrix

| system | source | core technique | key assumption / limit | TraceJIT status | transferable | license | inspection |
|---|---|---|---|---|---|---|---|
| Firebuild | github.com/firebuild/firebuild | libc interposition, no ptrace; per-command cache; process tree reuse | needs its own intercept library, `LD_PRELOAD`; not all syscalls intercepted; cache keyed on file hashes+shortcuts | not implemented; our engine is ptrace-based | shortcut/dependency model, per-command cache layout, "no daemon" discipline | GPL-3.0 (upstream) | DOCUMENTED / NOT-BUILT |
| Riker / LaForge | usenix.org/conference/atc22/presentation/curtsinger; arXiv 2108.12469 | deterministic record/replay of build actions via syscall interception; container-level | requires replay of effects, not just outputs; build-action granularity | not implemented | reuse-boundary definition, effect replay obligations | research prototype | DOCUMENTED |
| Adapton | matthewhammer.org/adapton | demand-driven incremental computation with dirtying | in-process, language-level; not OS-level effects | not implemented | early cutoff, demand-driven verification (Phase 4 D/E) | MIT/Apache-style | DOCUMENTED |
| Build Systems à la Carte | microsoft.com/en-us/research/publication/build-systems-a-la-carte | taxonomy: scheduling × rebuilder × hashing | abstract model, no syscall layer | partially: whole-command reuse only | vocabulary for "constructive traces" vs "verified traces" | academic paper | DOCUMENTED |
| FastCDC | usenix.org/conference/atc16/.../xia | gear-hash content-defined chunking, normalized chunking | assumes byte-level redundancy across versions; costs per-chunk metadata | implemented (`chunker.c`) | S4; chunk-size tuning | MIT (reference) | IMPLEMENTED HERE (prior round) |
| Xdelta / VCDIFF | jmacd.github.io/xdelta | binary delta with copy/insert instructions | needs a base and a similarity window; chain depth grows reconstruction cost | delta backend exists, not measured this round | S7/S8 | Apache-2.0 | DOCUMENTED |
| Zstandard | github.com/facebook/zstd | LZ77+FSE/Huffman; dictionaries; `--patch-from`; seekable frames | similarity is local; dictionary must be trained per corpus | used via CLI (1.5.5) | S1/S5/S6, dictionaries | BSD-3-Clause | USED |
| BLAKE3 | github.com/BLAKE3-team/BLAKE3 | tree hash, SIMD, parallel | none material; cryptographic identity | engine uses BLAKE3; harness uses SHA-256 | parallel hashing (measured: loses at this size) | CC0/Apache-2.0 | DOCUMENTED (engine) |
| fs-verity | docs.kernel.org/filesystems/fsverity.html | kernel-enforced per-file Merkle root, immutable | needs `CAP_SYS_ADMIN`/privileged setup, fs support | unsupported here (`ENOTTY`) | trusted-object verification (certificate option E) | GPL-2.0 kernel | UNAVAILABLE |
| CrashMonkey / ACE | usenix.org/conference/osdi18/.../mohan | systematic crash-consistency testing via block-level replay | needs a block device / privileged VM | not run | publication state machine tests | academic | UNAVAILABLE |
| Lean / Lake | lean-lang.org | proof checking as many small independent obligations; build graph with hashes | trusted kernel is small; build cache assumes content hashes | not used as workload | certificate checker design; trust separation | Apache-2.0 | DOCUMENTED |
| Bazel remote execution / CAS | bazel.build/remote-execution | action digests, CAS, remote workers | hermetic actions, declared inputs | not implemented | action-key discipline, CAS layout | Apache-2.0 | DOCUMENTED |
| Nix | nixos.org | derivation hashes, content-addressed store, reproducibility | pure builds, explicit deps | not implemented | store immutability, provenance | LGPL-2.1 | DOCUMENTED |
| ccache / sccache | ccache.dev; github.com/mozilla/sccache | compiler-specific memoization keyed on preprocessed source | only compilers; relies on compiler determinism | not applicable to arbitrary processes | admission economics, key design | GPL-3.0 / Apache-2.0 | NOT-BUILT |
| Git packfiles | git-scm.com/docs/pack-format | delta selection by type/size/name, sliding window, pack index | object-graph specific; delta chains bounded by depth | not implemented; used as baseline (2.43.0) | S13; delta candidate ordering | GPL-2.0 | USED (baseline) |
| Borg / restic | borgbackup.readthedocs.io; restic.net | chunk dedup + compression, index, GC | backup semantics, no execution contract | not implemented | S4/S12, GC/index accounting | BSD-3-Clause | DOCUMENTED |
| Salsa | github.com/salsa-rs/salsa | memoized queries with revision-based invalidation | in-process Rust, fine-grained keys | not implemented | revision-stamped dependency validation | MIT/Apache-2.0 | DOCUMENTED |
| Differential Dataflow | github.com/TimelyDataflow/differential-dataflow | incremental computation over changing collections | dataflow model, not syscalls | not implemented | incremental recomputation of metadata | MIT | DOCUMENTED |
| rr | rr-project.org | deterministic record/replay via ptrace, counters | records nondeterminism, does not reuse outputs | engine also ptrace-based | replay determinism model, event ordering | MIT | DOCUMENTED |
| DetTrace | osdi/ATC reproducible execution | container-level determinism via syscall interposition | assumes container isolation, deterministic scheduling | not implemented | controlled-execution contract (Phase C) | academic | DOCUMENTED |
| ReproZip | reprozip.org | provenance capture of files/processes for reproducibility | packaging, not reuse | not implemented | provenance format | BSD-3-Clause | DOCUMENTED |
| Linux `openat2`/`statx`/`pidfd`/`seccomp` UNOTIFY/`fanotify`/`io_uring` | man7.org | race-free path resolution, fd lifetime, syscall mediation, event notification | each has coverage/privilege caveats | `openat2` not used in harness; engine uses seccomp/Landlock for `PROVEN` only | descriptor-relative verification, lease liveness via `pidfd`, event hints | kernel/GPL | PARTIAL (engine) |
| CDG (owner's repo) | github.com/Satwik-P28/cdg-evidence-retrieval | frame CAS with zstd, generation pointer, per-source index segments, read receipts, bounded reconstruction | research prototype; not published third-party system | not integrated | S11, receipts, selective materialisation, provenance | owner's repo | INSPECTED-LOCAL |

## What this establishes about novelty

Any claim that "dependency closure + content-addressed generations + compression" is novel is
**unsupported**: each component exists in the table above, and the combination is close to Nix +
Bazel CAS + Firebuild. The only candidate differentiators this research line can defend are:

1. an **explicit certificate** that separates guarded inputs from unguardable effects, with the
   refusal preserved (Firebuild and ccache assume determinism and do not carry such a contract);
2. **reuse decisions that must recompute the closure**, including negative probes and directory
   enumerations, rather than trusting a shortcut list;
3. measurements that show where that contract costs more than it saves (storage, parallel hashing).

None of these is proven superior, and (1) is currently a specification, not an implementation.
