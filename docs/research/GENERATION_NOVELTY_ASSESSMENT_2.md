# Novelty assessment: what is left after the prior art

This assessment follows Phase G of the second brief. It is deliberately conservative: the
mechanism (automatically discovered dependencies + immutable generations) is **not** novel, and
this document does not claim a literature gap without a primary source.

## 1. Direct overlap, with primary sources

| system | what it already does | source |
| --- | --- | --- |
| ClearCase `clearmake` | configuration records of automatically discovered dependencies; build avoidance by replaying against a recorded configuration | IBM ClearCase documentation, "build avoidance" / configuration records (1990s) |
| BuildXL | fingerprints **observed** inputs, absent-path probes and directory enumerations; cache lookups against that fingerprint | Microsoft BuildXL documentation and the BuildXL cache papers (Microsoft, 2019–) |
| MSBuildCache | observed inputs plus an explicit statement that it does **not** provide an atomic filesystem snapshot | microsoft/MSBuildCache README |
| Nix / Guix | content-addressed store paths; immutable generations of *declared* inputs | Nix thesis (Dolstra, 2006); Guix manual |
| Bazel / REAPI / Buildbarn | content-addressed action cache and CAS; declared inputs, remote execution | Bazel docs; REAPI spec; Buildbarn docs |
| Firebuild | interposes on a process, re-hashes inputs, no frozen tree | Firebuild documentation (proprietary) |
| Rattle | traced dependencies, re-hash on lookup | Rattle (BSD-3/Apache-2.0) |
| Git | Merkle DAG of content-addressed objects, delta chains, atomic ref update | Git documentation; pack-format docs |
| OSTree / casync | content-addressed filesystem trees, chunked transfer, atomic deployment | OSTree and casync documentation |
| btrfs / ZFS | whole-tree snapshots and reflinks | filesystem documentation |
| fs-verity / dm-verity | per-file (fs-verity) and block-device (dm-verity) integrity | kernel documentation |
| FastCDC / Gear / Chonkers | content-defined chunking with locality properties | Xia et al., USENIX ATC 2016; Chonkers, arXiv:2509.11121 (2025) |
| dataset versioning | storage/recreation trade-off over version graphs, deltas | Bhattacherjee et al., VLDB 2015; Guo et al., arXiv:2402.11741 (2024) |
| incremental computation | demand-driven and self-adjusting computation | Adapton (Hammer et al., PLDI 2014); Salsa; Differential Dataflow |

Consequence: any claim of the form "first to combine discovered dependencies with immutable
generations" is false. ClearCase did it in the 1990s and BuildXL does it today.

## 2. On "CDG"

The brief asks whether CDG's bounded reconstruction and compressed versioned storage methods can
improve generation economics, keeping the projects separate. **No public primary source for a
system named CDG with those properties could be identified** (searches for the name plus bounded
reconstruction / compressed versioned storage returned dataset-versioning and delta-compression
literature, not a system called CDG). Nothing was imported, linked or assumed. The *mechanism
classes* the brief names were evaluated directly instead:

* bounded reconstruction — one zstd `--patch-from` delta per changed file, chain depth 1;
* compressed versioned storage — zstd-compressed deltas and content-defined chunk reuse.

Both are measured in the economics experiment. If CDG is an internal or unpublished project, it
cannot be compared without a specification or artifact; this document records that as a gap rather
than inventing an evaluation.

## 3. What this work actually contributes

1. **A four-way consistency semantics with an independent oracle.** Point-in-time, committed
   generation, per-file integrity and cross-file consistency are separated, and the oracle
   reconstructs every state from an fsynced operation log. Deterministic schedules produce
   captures that provably never existed at any instant, and other schedules that existed for an
   instant but were never committed. The first experiment conflated these; the correction is
   documented in [GENERATION_METHODOLOGY_CORRECTION.md](GENERATION_METHODOLOGY_CORRECTION.md).
2. **A measured negative result for construction atomicity.** Copying, one-pass content
   addressing and hard-linking all produce committed-inconsistent captures; hashing before copying
   reduces but does not eliminate it under a continuous writer; a manifest computed from the copy
   is a tautology that detects nothing.
3. **The lookup cost is the binding constraint, not storage.** On authentic revision updates,
   incremental storage maintenance (structural sharing, chunk reuse, deltas) reduces construction
   and storage, but a *transparent* lookup must still re-hash the whole dependency set. The only
   arm with O(1) lookup is the managed workspace with an explicit published root — a different
   semantic contract, not a free optimisation.
4. **A fair-baseline finding.** The published guarded-reuse engine (v0.3.0-beta.1) refuses CPython
   processes on this host: failed bytecode-cache writes and `fcntl` queries on inherited
   descriptors classify the execution `UNKNOWN`, so every Python invocation is a `MISS`. This is
   measured, not assumed, and it constrains what "beats guarded reuse" can mean here.
5. **A publication protocol with a bounded model and tests**, including the observed collector /
   reader race that motivated the store lock and conservative collector.

## 4. Defensible distinction

The defensible contribution is **not** "immutable generations for discovered dependencies". It is:
*explicit consistency semantics for generation construction over a mutable workspace, with
measured construction coherence, lookup economics and storage behaviour on genuine revision
histories, including the negative results.* That is a measurement and specification contribution.
It is not a new mechanism, and the report does not present it as one.

## 5. What would be needed to claim more

A mechanism claim would require a construction protocol that is atomic **without** filesystem
snapshots (for example, a kernel-assisted freeze, a copy-on-write filesystem, or an application
commit marker), demonstrated on a host where such a mechanism exists, with an independent oracle
showing zero non-existent captures under adversarial writers. This host cannot run that experiment
(no btrfs, no reflink, no fs-verity, no `CAP_SYS_ADMIN`).
