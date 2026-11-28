# TraceJIT v0.3.0-beta.1 — public research beta (prepared; publication needs explicit approval)

Status: **prepared and qualified, not published.** The previous release, `v0.2.0-beta.1`, is
unchanged and is not withdrawn.

TraceJIT reuses an unmodified Linux x86_64 command only when the dependencies it observed on an
earlier run still pass synchronous guards. Anything it cannot re-check — the clock, entropy,
process identity, the network, an unmodelled syscall — makes it run the command again.

## Why beta, and what beta does not mean

The alpha candidate carried one known release blocker: recovery of an interrupted restore decided
which files to delete from a generated *name shape*, so a pre-existing file at a planned backup
path could have been named as cleanup. That is fixed here and pinned by a real `SIGKILL`
experiment. Beta means the known correctness defects against the candidate are closed and the
evidence is reproducible by someone else.

Beta does **not** mean production-ready, race-free, or equivalent to fresh execution:

1. **Validate-to-restore TOCTOU.** Guards pass once, then outputs are restored. A process that
   changes an input in that window causes stale output to be served. Reproduced, not theoretical,
   and not fixed. This prerelease assumes no external process modifies an input during the reuse
   window.
2. **Multi-output restore is not crash-atomic.** A hard kill between two renames leaves a mixed
   workspace until the next run refuses the hit and re-executes. The intent makes the next run
   refuse; it does not undo the mixture.
3. **Native eligibility is low** (2 of 49 attempted workloads; 12 of 49 under
   `allocator-entropy-v1`).

`PROVEN` means the seccomp and Landlock policy was installed and the execution was observed under
it — never equivalence. Firebuild is faster on `gzip` file output and tuned `sed`, and `ccache` is
far faster at compilation; the full table, losses included, is in the README.

## What changed since v0.2.0-beta.1

- **Sound environment identity.** The lookup key no longer skips `TRACEJIT_TEST_*` names while
  forwarding them to the child. A closed list of supervisor-only knobs is removed from the child's
  environment before the identity is hashed; every other variable is application environment.
- **Write-ahead restore intent.** The durable intent is persisted before the first backup link and
  names every link the restore will create.
- **Backup ownership is proven, not inferred.** Backups live in an exclusively created `0700`
  directory per destination directory; the intent records each link's `(device, inode)` identity;
  recovery deletes only a recorded identity inside a namespace it can prove it owns. A pre-existing
  file is never adopted and never deleted.
- **Recovery and restoration share one lock, scoped to the cache root.**
- **Verified benchmark input acquisition**, and an enforcement lifecycle qualified end to end on a
  Landlock ABI 8 host (11/11).
- **Publication tables generated from committed raw evidence**, with the paper rebuilt from them.

## Install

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

The archive is not published yet. Until it is, build from source:
`cargo build --workspace --release`.

## Verification

```bash
tracejit --version   # tracejit 0.3.0-beta.1
sha256sum -c --ignore-missing SHA256SUMS
python3 -c 'import json; m=json.load(open("RELEASE_MANIFEST.json")); print(m["release"]["commit"], m["build"]["binary_sha256"])'
```

Byte-for-byte reproducible builds are not claimed; the manifest records the commit, toolchain,
lockfile digest and every member digest so a second build can be compared by hand. Qualification
evidence: `docs/RELEASE_QUALIFICATION_V03.md` §9.

## Known limitations

Validate-to-restore TOCTOU; non-atomic multi-output restore under a hard kill; ptrace-level
observation; low native eligibility; warm hits cost several milliseconds; output timestamps are
restored exactly, which can make a downstream archive step skip. See
[docs/LIMITATIONS.md](docs/LIMITATIONS.md) for the full list and the retained negative results.

## License

Apache-2.0 or MIT, at your option.
