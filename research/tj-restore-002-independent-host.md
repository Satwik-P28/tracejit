# TJ-RESTORE-002 — independent-host check of the restore elision

**This is a repeat, not an independent host: the host label `7qtrjvknsy`, kernel and CPU count are the same as TJ-RESTORE-001's, and what is new is only a fresh checkout, a fresh build on a newer compiler and a rerun of the harness — and they reproduce the effect with the same sign.**

| field | value |
| --- | --- |
| branch | `research/tj-restore-002-independent-host` |
| base | `a17c4121822d0b46edb16f66b5407427a454224c` (`feature/tj-restore-001-elide-identical-restore`; nothing on `main` touched, nothing merged) |
| change under test | `--elide-identical-restore`, opt-in, default off (TJ-RESTORE-001) |
| product change here | none. Only `research/tj-restore-002/` (two scripts, evidence) and one `.gitignore` line |
| spend | zero; rustup stable, local build, local sessions |
| build time | 1 min 50 s (`cargo build --release --workspace`) |

## 1. Host, toolchain and disk

| field | value |
| --- | --- |
| host label | `7qtrjvknsy` |
| workspace | `/workspace/chats/98bbd9e48317a8ac8117295d` (this chat's folder) |
| kernel | `Linux 7.0.0-38-generic x86_64` |
| CPUs | 2 (`nproc`), AMD Ryzen 7 3800X (virtualized) |
| workspace filesystem | ext4 on `/dev/vdc`, 16 GB, mounted at `/workspace` |
| `/tmp` filesystem | overlayfs (not used for the session; see §2) |
| rustc | `rustc 1.100.1 (20ddd0171 2026-11-25)` |
| cargo | `cargo 1.100.1 (3acc79c0c 2026-11-05)` |
| C compiler | `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0` |
| python | 3.12.3, plus `blake3` 1.0.12 for the independent digest check |
| release binary | `target/release/tracejit`, sha256 `baaba278aeef637da3055fcea289eeb1f480ccde488e42e84110ebc07f2b9269` |

**The host label is the same as TJ-RESTORE-001's.** `research/tj-restore-001/session.json`
records `"host": "7qtrjvknsy"`, `"kernel": "7.0.0-38-generic"`, 2 vCPU, ext4. This workspace is a
fresh container and a fresh build with a newer compiler, but it is not a different machine by any
label I can read. That limits the verdict in §7 and is not hidden in the numbers.

The VM had no Rust toolchain at the start (`rustc: command not found`). I installed stable with
`rustup-init` into this chat's `$HOME/.cargo` and `$HOME/.rustup`; no system package was changed.

### Disk cleanup, done first

* Before cleanup `df -h /workspace`: `16G total, 5.5G used, 11G available (35 %)`.
* `find . -maxdepth 3 -type d -name target` and a deeper `find . -name target -type d` both
  returned nothing. There was **no `target/` directory and no temp build output in this workspace
  to delete**; the whole tree was 69 MB. Nothing was removed, so nothing of another chat's was
  touched either (`/tmp` holds other chats' files and was left alone).
* Free space was above 6 GB, so **`CARGO_TARGET_DIR` was not needed**; the build used
  `target/` in the workspace.
* After the build and both runs: `16G total, 6.5G used, 9.2G available (42 %)`.

## 2. Commands

```bash
# toolchain (no Rust on the VM)
curl -sSfL https://sh.rustup.rs -o $HOME/rustup-init.sh
RUSTUP_HOME=$HOME/.rustup CARGO_HOME=$HOME/.cargo \
  sh $HOME/rustup-init.sh -y --profile minimal --default-toolchain stable --no-modify-path

# build the branch
export PATH=$HOME/.cargo/bin:$PATH
time timeout 1200 cargo build --release --workspace    # Finished in 1m50s

# TJ-RESTORE-001's script, unmodified, twice, 40 hits per session (80 per arm per run)
python3 research/tj-restore-001/measure.py --hits 40 --output research/tj-restore-002/session-run1.json
python3 research/tj-restore-001/measure.py --hits 40 --output research/tj-restore-002/session-run2.json

# paired analysis across the two runs
python3 research/tj-restore-002/analyze.py \
  research/tj-restore-002/session-run1.json research/tj-restore-002/session-run2.json

# independent correctness checks (does not read the branch's tests)
python3 research/tj-restore-002/verify.py
```

`measure.py` **ran unmodified and without error**. Only `--hits` and `--output` were passed; no
line of it was edited. Its scratch stays under `.tjrestore001/` on the ext4 workspace volume,
because `/tmp` here is overlayfs and the output-filesystem allowlist refuses it.

One change of mine, in my own tool rather than the branch: `verify.py` first assumed the
phase-timing file exists after the cold run. It does not — the binary writes that file on the
reuse path only. The first run of my script died with `FileNotFoundError:
.tjrestore002/verify/phases.json`; I made the cold-run read tolerate a missing file and re-ran.
No product code and no test was changed.

## 3. Results — two whole runs, 160 hits per arm

Each run is four sessions in the order `off, on, on, off`, each with a fresh cache and workspace,
one cold invocation and 40 hits in the benign repeated-run regime. Every hit reported `Reused`,
every hit's output digest equalled the expected bytes, and every on-arm hit reported
`elided_outputs = 1` with the inode preserved 40/40.

| run | session | arm | n | median hit ms | min ms | max ms | median restore ms | elided | inode kept |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 1 | `off-1` | off | 40 | 31.955 | 26.230 | 324.904 | 30.424 | 0/40 | 0/40 |
| 1 | `on-1` | on | 40 | 6.843 | 5.903 | 13.826 | 5.310 | 40/40 | 40/40 |
| 1 | `on-2` | on | 40 | 7.996 | 5.999 | 13.550 | 6.548 | 40/40 | 40/40 |
| 1 | `off-2` | off | 40 | 34.763 | 28.259 | 54.421 | 33.372 | 0/40 | 0/40 |
| 2 | `off-1` | off | 40 | 33.878 | 27.394 | 47.087 | 32.472 | 0/40 | 0/40 |
| 2 | `on-1` | on | 40 | 7.902 | 6.100 | 10.150 | 6.640 | 40/40 | 40/40 |
| 2 | `on-2` | on | 40 | 6.991 | 6.017 | 8.395 | 5.329 | 40/40 | 40/40 |
| 2 | `off-2` | off | 40 | 32.186 | 28.660 | 69.903 | 30.817 | 0/40 | 0/40 |

Pooled over both runs (160 hits per arm, every sample):

| arm | n | median hit ms | p10 ms | p90 ms | median restore ms | CV |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| off | 160 | **33.431** | 29.315 | 39.646 | 31.893 | 0.656 |
| on | 160 | **7.268** | 6.280 | 9.853 | 5.664 | 0.188 |

The off-arm CV of 0.656 is one sample: `off-1` of run 1 has a 324.904 ms first hit against a
26–54 ms range everywhere else. The median is used for that reason. The on arm has no such
excursion (max 13.826 ms).

**Paired difference and ratio, alternating order** (each pairing compares the two arms in the
order they were run, so a monotone drift would flip the sign):

| run | pairing | off ms | on ms | off − on ms | ratio off/on |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | `off-1` → `on-1` | 31.955 | 6.843 | +25.113 | 4.670 |
| 1 | `on-2` → `off-2` | 34.763 | 7.996 | +26.767 | 4.348 |
| 2 | `off-1` → `on-1` | 33.878 | 7.902 | +25.976 | 4.287 |
| 2 | `on-2` → `off-2` | 32.186 | 6.991 | +25.196 | 4.604 |

Pooled: off 33.431 ms, on 7.268 ms, **difference +26.162 ms, ratio 4.599, a fall of 78.3 % of the
off value.** The ratio of the four pairings spans **4.287–4.670, median 4.476**.

**The sign held in both orderings, and in both whole runs.** The off arm is slower by 25.1–26.8 ms
in all four pairings; the ordering `off → on` and the ordering `on → off` agree. There is no
sign of drift between the run-1 `off-2` (34.763 ms) and run-2 `off-1` (33.878 ms) readings.

## 4. Run-to-run and within-run noise

| quantity | observed spread |
| --- | --- |
| same session name, run 1 vs run 2 — `off-1` | 1.923 ms (6.0 %) |
| same session name, run 1 vs run 2 — `off-2` | 2.576 ms (8.0 %) |
| same session name, run 1 vs run 2 — `on-1` | 1.060 ms (15.5 %) |
| same session name, run 1 vs run 2 — `on-2` | 1.005 ms (14.4 %) |
| two sessions of one arm inside a run — off | 2.807 ms (run 1), 1.692 ms (run 2) |
| two sessions of one arm inside a run — on | 1.153 ms (run 1), 0.912 ms (run 2) |
| four off session medians | 31.955–34.763 ms, range 2.807 ms |
| four on session medians | 6.843–7.996 ms, range 1.153 ms |

The paired difference (25.1–26.8 ms) is **about nine times** the largest session-median spread I
measured here (2.807 ms). On a 2-vCPU shared container the on arm's relative noise is larger
(15 % run-to-run) because its total is small, but its absolute noise is 1 ms and it never comes
near the off arm.

## 5. Correctness, checked directly

`research/tj-restore-002/verify.py` drives the release binary with `--elide-identical-restore`,
then reads `cache/db.sqlite3` and `cache/objects/` itself and compares them with the file on disk
using an independently computed BLAKE3 digest (Python `blake3`, not the binary's code). It does
not read or run the branch's tests.

| check | result |
| --- | --- |
| C1 — a hit reports `elided_outputs` above zero | **pass**: hit 1 and hit 2 both report `elided_outputs = 1`, `kind = Reused` |
| C2 — a following identical run still hits | **pass**: second invocation `Reused`, inode `527790` unchanged from hit 1 to hit 2 |
| C3 — the output file matches its recorded content digest | **pass**: record digest `ac56ccb9…52e5d` = independent BLAKE3 of the expected 16 777 216 bytes = BLAKE3 of the destination file = BLAKE3 of the CAS object; the object's bytes equal the destination's bytes |
| C3 — recorded metadata | **pass**: mode 0644 recorded and on disk; recorded `mtime_ns` 1797198282807996980 equals the file's |

The independent BLAKE3 of the destination, the digest the record stores, and the digest of the
content-addressed object are all the same value, and the cold run and both hits produced the same
bytes as the expected `input × 256`.

The phase-timing JSON has no `compared_outputs` or `materialized_outputs` field (TJ-RESTORE-001
timed those inside the cache instead). My script records them as `null`; it does not claim them.

## 6. What these numbers do and do not say

* The effect **reappears on this host with the sign expected**: a hit is ~4.6× faster with the
  flag, and the hit total falls by 26 ms.
* I do **not** compare 33.431 / 7.268 ms with TJ-RESTORE-001's 31.739 / 7.867 ms as evidence. The
  build differs (binary sha256 `baaba2…` here, `c1618…` there) and absolute times belong to a
  host. Only the within-host paired contrast is used.
* One workload family, one output size (16 MiB), one filesystem (ext4), page-cached destination,
  2 vCPU, one session shape. That is all it covers.

## 7. Verdict

**Effect reproduces — with one limit on the word "independent".**

The paired effect is large, consistent, and holds in both orderings and in two whole runs: off
33.431 ms → on 7.268 ms, ratio 4.599 (spread 4.287–4.670), difference ~9× the measured noise. All
correctness checks pass.

**The limit:** the host label, kernel, CPU count and filesystem type are the same as
TJ-RESTORE-001's. This run therefore shows that the result survives a fresh checkout, a fresh
build on a newer compiler, a new chat container and a rerun of the harness. It does not show that
the result survives a *different machine*. So it is not evidence that the effect is host-specific,
and it is not yet proof that the effect is host-independent.

**What would settle it:** run `research/tj-restore-001/measure.py` unchanged (`--hits 40`) on a
machine whose `hostname`, kernel or CPU count differ, and compare the paired ratio there. If the
sign and a ratio well above 1 reappear, the effect is host-independent; if the paired ratio
collapses toward 1 while the hit totals stay similar, the effect is tied to this host's write and
page-cache behaviour.

## 8. A second filesystem: only one is usable on this host

The question is whether the effect depends on keeping the fixture (input, output and cache) on the
ext4 workspace volume. `df -h`, `mount` and `stat -f` show these mounts here:

| mount | type (`stat -f` magic) | writable | executable | free |
| --- | --- | --- | --- | --- |
| `/workspace` | ext4 (`0xef53`) on `/dev/vdc` | yes | yes | 9.2 GB |
| `/tmp` | overlayfs (`0x794c7630`) | yes | yes | — |
| `/dev/shm` | tmpfs (`0x01021994`) | yes | **no** (`noexec`) | 2.0 GB |
| `/run` | tmpfs (`0x01021994`) | **no** (not root) | — | 2.0 GB |
| `/.agent37` | ext4 (`0xef53`) | **no** (read-only) | — | 36 MB |

`measure.py` does not take the fixture path from `TMPDIR`: it gives the traced child a fixed
seven-entry environment with no `TMPDIR` in it, and it puts `input.bin`, `output.bin` and the
cache under `<checkout>/.tjrestore001/`. To put the fixture on another filesystem without editing
the script, I copied the committed tree there with `git archive HEAD | tar -x -C <dir>` and
symlinked `target/` to the one built binary. That moves `ROOT`, and with it the fixture; the
script file itself is byte-identical to the one the ext4 runs used.

| fixture filesystem | outcome |
| --- | --- |
| ext4 `/workspace` (two runs, §3) | runs; off 33.431 ms → on 7.268 ms, ratio 4.599, spread 4.287–4.670 |
| overlayfs `/tmp` (with `TMPDIR=/tmp`) | **refused at the first hit**, exit 1 |
| tmpfs `/dev/shm` (with `TMPDIR=/dev/shm`) | **cannot start the workload**, exit 1 |
| tmpfs `/run` | **cannot write the fixture**, `mkdir: Permission denied` |

* **Overlayfs.** The cold run executes, but the hit is `Ineligible` / `Unknown` with
  `output filesystem type 0x794c7630 is outside the supported allowlist` (the allowlist is
  ext2/3/4, XFS, btrfs and tmpfs). `measure.py` stops with `off-1: hit 0 was not reused`.
  Fail-closed, not a slow path: the off arm needs the same reuse.
* **tmpfs `/dev/shm`.** `tracejit: could not start target: Permission denied (os error 13)`,
  because that mount is `noexec`. tmpfs *is* allowlisted; the mount option blocks it here.
* **tmpfs `/run`** is allowlisted and executable but root-only; this user cannot create the
  fixture there.

**So there is no second usable filesystem on this host, and no side-by-side ratio to report.** All
numbers above still come from ext4 only. What this does show is that the harness cannot run on
overlayfs or on a `noexec` tmpfs, so the effect's dependence on the fixture filesystem is not
measured here, and cannot be measured on this host without a writable, executable tmpfs or an XFS
or btrfs mount. Logs: `research/tj-restore-002/second-fs-overlay.log` and `second-fs-shm.log`.

## 9. Reproduce

```bash
rustup toolchain install stable --profile minimal      # if the VM has no Rust
export PATH=$HOME/.cargo/bin:$PATH
cargo build --release --workspace
python3 research/tj-restore-001/measure.py --hits 40 --output research/tj-restore-002/session-run1.json
python3 research/tj-restore-002/analyze.py research/tj-restore-002/session-run1.json
python3 research/tj-restore-002/verify.py
```

Evidence in this branch: `research/tj-restore-002/session-run1.json`,
`session-run2.json`, `correctness.json`, and the two failed second-filesystem attempts
`second-fs-overlay.log` and `second-fs-shm.log`.
