# Phase 10 evidence

All files are produced by scripts in `benchmarks/research/generations10/`; none are hand-edited.

| file | produced by | contents |
|---|---|---|
| `corrective/published-tag.json` | `corrective/reproduce.py` | v0.3.0-beta.1 (`9f07f7b`), binary `5af3330c…`: three channels, Executed→Reused→Reused, incorrect reuse |
| `corrective/v020.json` | same | v0.2.0-beta.1, binary `4572b6a6…`: same defect on all channels |
| `corrective/corrective-branch.json` | same | `8eab2c2`, binary `8ebce550…`: all channels Skipped, no incorrect reuse |
| `session-true.json` | `session/measure.py --command /bin/true` | native/CLI/frozen/session per-request latency at 1,10,100,1000 requests; all hits |
| `session.json` | `session/measure.py` (default sha256sum workload) | miss-path only: the workload is classified Nondeterministic |
| `fair-construction-A.json` | `storage/fair_construction.py --corpus crates` | cold Git vs generation construction, 20 revisions, 20/20 restores exact, corruption refused |
| `fair-construction-B.json` | same, `--corpus docs` | as above for the later segment |

Binary digests in this directory are SHA-256 of the exact executable used. Host: Ubuntu 24.04,
x86_64, 2 vCPU, glibc 2.39. Timings are single-host wall-clock observations, not confidence
intervals; repeated samples are preserved per arm so dispersion can be recomputed.

Reproduce with the commands in `docs/research/PHASE10_REPORT.md` §9.
