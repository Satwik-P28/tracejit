# Concurrency and durability (Research 04, Phase H)

Evidence: `benchmarks/results/generations4/concurrency.json`;
`benchmarks/research/generations2/concurrency.py`; store changes in `generations2/cas.py`.

## What was repaired

* `fsync` of the containing directory after every object rename and after every root publication.
  Before this, publication was atomic for observers but not durable: a crash could lose the
  directory entry while the data blocks survived.
* Stale temporaries are collected by `gc()` and are no longer mistaken for unreachable content
  objects (that accounting error is preserved as a fixed regression in the scenario below).
* Compare-and-swap root publication under the store's exclusive lock (`Store.Conflict`).
* Reader leases with expiry, consulted by the collector.

## Scenarios, all in real subprocesses

| scenario | result |
|---|---|
| 6 concurrent publishers of distinct generations | all exit 0; final root loads; zero missing objects |
| 2 racers with the same stale CAS expectation | exactly 1 winner, exactly 1 `Conflict` |
| reader lease held across `gc()` | materialisation of the leased root verifies, objects retained |
| one corrupted blob | `materialise(verify=True)` refuses; restored afterwards |
| SIGKILL 0.15 s into publication, 8 attempts | every observed root loadable, no missing objects |
| planted stale temporary | collected by `gc()`; no `*.tmp*` remains |
| 4 readers during a concurrent publication | all 4 verified their materialised tree |

That is 8/8 checks, up from 7/8 caused by the collector counting a removed temporary as a content
object rather than as a stale temporary.

## What is *not* established

* **No OS crash, no disk crash, no power loss.** SIGKILL is process interruption. `fsync` is
  issued, but the filesystem, page cache and device are never failed. CrashMonkey/ACE-style
  block-level fault injection was not run (no privileged device access, no `CAP_SYS_ADMIN`, uid
  206223326 with `CapEff=0`).
* **No filesystem crash-consistency testing.** The workspace is an overlay filesystem on ext4
  (`overlay / overlay rw,relatime ...`), which has its own durability semantics that were not
  characterised.
* **No systematic interleaving.** Scenarios are real but finite; no Loom model, no exhaustive
  schedule enumeration.
* **Lease-owner death** is handled only by TTL expiry, and no test kills a lease holder and waits
  for expiry.
* **Disk-full** and permission-failure injection were not performed.

## Declared contract (supported assumptions)

For a store on a local filesystem that honours `fsync` on files and directories, with a single
host and no malicious concurrent writer outside the store API:

1. A reader that observes a root digest can load every object that root references, because objects
   are published before the root and the root update is atomic.
2. A collector cannot remove an object reachable from any retained manifest, and cannot remove an
   object referenced by an unexpired lease.
3. An interrupted publisher leaves either the old root or the new root, never a root that
   references a missing object (subject to assumption 1's `fsync` behaviour).
4. Corruption is detected at materialisation and refused; it is never silently served.

## Residual risks

* The CAS window is protected by a store lock; a writer that bypasses the lock can cause
  last-writer-wins.
* `gc()` retains all manifests conservatively, so manifest storage grows without bound; reclamation
  with leases is specified but not implemented.
* A lease that expires while its reader is still working is a real race: TTL is time-based, not
  liveness-based. `pidfd`-based liveness is the obvious repair and is not implemented.
