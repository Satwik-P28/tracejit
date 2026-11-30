# Phase 9 evidence

Everything here was produced on this host (Ubuntu 24.04, glibc 2.39, 2 vCPU) and is referenced by
`docs/research/PHASE9_REPORT.md`. Tables in the reports are generated from these files.

| file | what it contains | how to reproduce |
| --- | --- | --- |
| `published-audit/hidden-channels.json` | the three incorrect replays on the published tag, per case | `TRACEJIT_BINARY=<binary from 9f07f7b> TRACEJIT_RESULTS=… python3 benchmarks/research/generations7/hidden/reproduce.py` |
| `storage-sqlite/storage-arms.json` | 11 arms over 30 sqlite `src/` revisions | `P8_REPO=<clone> P8_PATH=src P8_RESULTS=… python3 benchmarks/research/generations8/storage/holdout.py 30` |
| `storage-flask/storage-arms.json` | same, 30 flask `src/` revisions | as above with `P8_PATH=src` |
| `storage-django/storage-arms.json` | same, 30 django `docs/` revisions | as above with `P8_PATH=docs` |
| `git-construction.json` | `git gc` and `git gc --aggressive` wall time per corpus | re-clone and time `git gc` |
| `math-{sqlite,flask,django}.json` | spectra, forward-only precision@k, model cost | `python3 benchmarks/research/generations9/math/lowrank.py <repo> <path> 30 <out>` |

Binaries audited:

| build | commit | SHA-256 |
| --- | --- | --- |
| published tag | `9f07f7b` | `5af3330cc48f78c3651564ff540a2128639d3ffc0c5f4e2911b4fb6fe67f4064` |
| research base | `ad52284` | `aad8716ea1adac9fb8663867f7010f442ff00c58f5c8c1f04a31bc6e16516fad` |

Limits that apply to every storage number here: Class A only (file contents and revision trees; no
certificates, mode/ownership metadata, symlinks or directory entries); Git's revision metadata is not
charged against the pack; `git gc` timings are a re-gc of an already packed repository. The math
corpora are 30 revisions each, which is short enough that the negative result should not be extended
to long histories without re-running it.

Corpora were cloned once at a fixed depth after the codec was frozen; commits are recorded in each
`storage-arms.json` under `corpus`. The Phase 8 BIP subset is not reused as a holdout.
