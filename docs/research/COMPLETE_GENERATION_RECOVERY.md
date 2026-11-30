# Complete historical generation recovery (Class B)

## Status of the implementation

This is the first working Class B backend in the project. `tracejit generation save|verify|restore|
list|stats` records a directory tree into an adaptive packed store and reconstructs it after the live
tree is gone. It is a research artifact: the CLI subcommand says so, and nothing in the execution
path depends on it.

## Exact metadata contract

Recorded, and therefore reconstructed:

- directory structure, including empty directories;
- regular file contents (BLAKE3-addressed objects);
- file type and permission bits;
- symbolic link targets;
- hard-link relationships where both names are inside the generation;
- declared output artifacts;
- named certificates, stored as objects;
- the runtime reference: path plus content digest (bytes are not retained);
- every object id a reconstruction needs.

Explicitly **not** recorded, and therefore not reconstructed: owner and group ids, timestamps,
extended attributes, ACLs and security labels, inode numbers and file flags, device nodes, FIFOs,
sockets, sparse layout, and anything absent from the manifest. Each manifest lists this set under
`unsupported`, so a consumer does not have to infer it.

Hard links are resolved inside a generation only: the first lexicographically smallest path becomes
the target, which guarantees a restore in sorted order creates the target before the link.

## Evidence

`benchmarks/research/generations10/storage/fair_construction.py`, raw data in
`benchmarks/results/generations10/fair-construction-{A,B}.json`.

Two corpora, 20 chronological revisions each, exported from this repository with `git archive`:

| corpus | generations | verified | restored | mismatches | restore p50 | retained |
|---|---|---|---|---|---|---|
| `crates` | 20 | 20 | 20 | 0 | 13.2 ms | 0.550 MiB |
| `docs` | 20 | 20 | 20 | 0 | 27.7 ms | 1.586 MiB |

Verification of a restore is independent of the store: each restored directory is compared with a
fresh `git archive` export of the same revision by type, relative path, permission bits, and content
digest (or symlink target). 40/40 matched.

The fixture test (`crates/tracejit-cli/tests/phase10_generations.rs`) additionally covers what the
corpora do not: an empty directory, an executable mode, a symlink, a hard link whose inodes are
compared after restore, and two parented generations where an older generation must not acquire a
file added later.

## Failure behaviour

- Corrupting a byte of the first object: `generation verify` exits 1, `generation restore` exits 1,
  and the destination directory is **not created**. Every object is decoded and digest-checked
  before the first write, so a partial restore cannot start.
- Restoring into a non-empty directory is refused.
- A write is re-hashed after it lands, so a short write is reported rather than accepted.
- A file larger than the packed store's 64 MiB object bound is refused with an explicit message
  rather than stored partially.
- The manifest is written atomically and last, so a generation never names an object that was not
  flushed.

## Storage economics

The packer picks the smallest of raw, zstd, copy/insert delta and zstd delta, and may use the same
path's bytes in the parent generation as the delta base. Delta objects: 111 (`crates`) and 78
(`docs`), maximum depth 16 and 3.

**Negative result.** Git after `git gc` is smaller on both corpora (0.332 vs 0.550 MiB; 0.903 vs
1.586 MiB). Manifests account for 29 % and 45 % of retained bytes respectively — the full entry list
is re-stated per generation. A shared path/metadata representation is the obvious next step and was
not implemented.

## Not claimed

- Not power-loss durable. A hard kill during a restore leaves whatever the filesystem did.
- Not a filesystem snapshot: unsupported metadata is not restored.
- Not integrated with the execution cache; generation identity and cache identity are separate.
- The "git-backed baseline with supplementary metadata" arm is exactly what the comparison script
  builds (a Git repository holding the same revisions), not a hybrid format.
