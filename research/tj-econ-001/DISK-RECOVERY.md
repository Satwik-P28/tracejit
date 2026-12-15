# TJ-ECON-001 disk recovery record

Date: 2026-12-15. Branch: `maintenance/tj-econ-001-disk-recovery`.

Scope: disk measurement and safe cleanup only. No measurement, no benchmark, no host
qualification check, no network retrieval, zero spend. No code, threshold, protocol or
evidence changed. `research/tj-e001/` was not touched. TJ-E001 stays frozen at
`BLOCKED_ON_HOST_QUALIFICATION`, freeze record `FREEZE.md` at `6eaccdd`.

## 1. Disk use before

Filesystem `/dev/vdc`, mounted at `/workspace`:

| item | bytes | human |
| --- | ---: | ---: |
| size | 8,350,298,112 | 7.78 GiB |
| used | 915,001,344 | 872 MiB |
| available | 7,418,519,552 | 6.91 GiB |
| inodes used | 20,960 of 524,288 | 4 % |

Largest directories:

| path | bytes | human |
| --- | ---: | ---: |
| `/workspace/chats/99630da511be4748e3fa8f39` (this checkout) | 66,755,209 | 63.7 MiB |
| `benchmarks/` | 37,400,255 | 35.7 MiB |
| `/workspace/repo.git` (shared bare repo, not this chat) | 28,000,000 | 26.7 MiB |
| `research/` | 24,697,064 | 23.6 MiB |
| `~/.cargo` (registry cache) | 21,404,810 | 20.4 MiB |
| `docs/` | 1,835,042 | 1.75 MiB |
| `crates/` | 1,865,505 | 1.78 MiB |
| `/tmp` | 2,896,109 | 2.76 MiB |
| `paper/`, `scripts/`, `.github/`, `tests/` | 556,376 | 0.53 MiB |

Largest files:

| path | bytes | human |
| --- | ---: | ---: |
| `benchmarks/results/phaseae/matrix.json` | 10,362,458 | 9.88 MiB |
| `research/evidence/pass_A.jsonl` | 3,535,678 | 3.37 MiB |
| `benchmarks/results/generations12/campaign/stage-c.json` | 2,863,341 | 2.73 MiB |
| `research/tj-q001/evidence/campaign/results.jsonl` | 1,939,870 | 1.85 MiB |
| `research/p0/campaign/raw/revision5/campaign/results.jsonl` | 1,928,315 | 1.84 MiB |
| `research/p0/campaign/raw/run-d/results.jsonl` | 1,908,131 | 1.82 MiB |
| `research/p0/campaign/raw/run-c/results.jsonl` | 1,908,125 | 1.82 MiB |
| `research/p0/campaign/raw/run-a/results.jsonl` | 1,706,644 | 1.63 MiB |
| `research/p0/campaign/raw/run-b/results.jsonl` | 1,706,603 | 1.63 MiB |
| `research/evidence/pass_B.jsonl` | 1,280,864 | 1.22 MiB |

The used total (872 MiB) is larger than the visible sum (about 119 MiB). The rest is in
other chats' folders, which this chat cannot read, and in filesystem metadata. Those
folders are not this chat's to measure or delete.

## 2. Groups

**(a) Keep — raw evidence and frozen records.** All tracked files under `research/`
(24,697,064 bytes), including `research/tj-e001/` (2,624,973 bytes, 80 files at
`6eaccdd`), `research/tj-econ-001/`, `research/p0/`, `research/tj-q001/`,
`research/tj-q002/`, `research/evidence/`, and all `benchmarks/results/` records
(37,400,255 bytes). These are committed and hashed by frozen records.

**(b) Rebuildable inputs.** `~/.cargo` registry cache (21,404,810 bytes) and the
`/workspace/repo.git` object store (about 28 MB). Both can be rebuilt: the cache from
crates.io, the object store from the remote. Neither is named or hashed by a frozen
record. Both were kept: the cache is needed to rebuild and deleting it gains 20 MiB
while forcing a network download, and `repo.git` is shared with other chats.

**(c) Temporary artefacts.** Only two items exist:
- `/tmp/e001seal` and `/tmp/sealcheck.py` (2,896,109 bytes): the extraction and checker
  this turn made to run the seal check. Deleted.
- `~/agent-output.log` (174,713 bytes): this chat's own agent log. Not evidence. Kept,
  because it is outside the repository and the platform writes it.

There are no build outputs (`target/`), no `node_modules/`, no virtual environments, no
`__pycache__`, and no downloaded archives in the checkout. `git status --ignored` is
empty.

## 3. Deletions

Deleted: `/tmp/e001seal`, `/tmp/sealcheck.py`. Nothing else. No file under
`research/tj-e001/` and no committed evidence was deleted.

## 4. Seal check

`research/tj-e001/corpus/seal.py` records 33 artifact digests in
`research/tj-e001/protocol.json`. The script itself only writes; it has no check mode.
The check was therefore a read-only comparison that imports the script's own `ARTIFACTS`
map and its own `sha256_file` and `tree_digest` functions, and compares each computed
digest with the value recorded in `protocol.json` at `6eaccdd`. It ran on a `git archive`
extraction of `6eaccdd`, so the working tree was not modified.

Result: **33 of 33 recorded digests match, 0 broken.** No digest broke, so the run did not
stop early. Examples: `protocol_md_sha256`
`fe57d3f32cc21b51293ca22f4e1072dfca9273e6b8dd9ec296373c2b212e3d7e`,
`tests_sha256` `7e8f112a69fc477ec7473ec5c2c14ce238fbe5f7471b066da61dc99610334412`,
`verifier_sha256` `7f89373f3a6543014a00a4f1c3af7a55b8ed57b52e7800c8409d3da36b045844`.

## 5. The 5 GB target

The 5 GB free-space target was already satisfied: the filesystem has 6.91 GiB
available. Reclaiming an additional 5 GB was therefore not necessary, and it was not
possible either: the whole filesystem holds 872 MiB of used space, so no deletion can
reach 5 GB. The best safe number is about 21.6 MiB: the 20.4 MiB cargo cache plus the
1.2 MiB of scratch and log. That is not worth taking, and it would not change the free
space in any useful way.

Nothing needs archiving elsewhere. The checkout is 63.7 MiB, and the largest single file
is 9.88 MiB.

The current filesystem has 6.91 GiB available. The previously reported 1.8 GB condition is not present here. The environment and cause of the original stop remain unverified.

## 6. Space after

| item | before | after |
| --- | ---: | ---: |
| used | 915,001,344 bytes (872 MiB) | 915,013,632 bytes (872 MiB) |
| available | 7,418,519,552 bytes (6.91 GiB) | 7,418,507,264 bytes (6.91 GiB) |
| deleted | — | 2,896,109 bytes (2.76 MiB) |

The "after" column was measured after the deletion and after this file was written,
before the commit. The 2.76 MiB deleted was scratch this turn created, so the net change
to the disk is about zero: this record and the git metadata take the space back. Free
space stays at 6.91 GiB.
