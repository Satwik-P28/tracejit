# generations6: Phase 6 evidence

Produced by the product binary (sha256 `0b79344444b3a52f920759b7ab4d7ce080531c627f60b132af89558c54555936`)
and the research prototype `tracejit-pack` on the host in `environment.json`. The JSON files are
script output; nothing here was hand-edited.

| file | contents |
| --- | --- |
| `environment.json` | kernel, glibc, rustc, CPU, filesystems, capability and ptrace state, available tools, digests |
| `failed-open-audit.json` | 14 mutation cases: record availability, decisions, native vs TraceJIT observables, incorrect-hit count |
| `warm-hit-latency.json` | 30 paired observations per workload, medians, p95, bootstrap CI on the ratio, CLI startup |
| `admission.json` | the ineligible-command penalty, default vs `--admission auto` |
| `storage-arms.json` | 7 storage arms over a 40-revision corpus + the Git baseline, with the corpus manifest |

Scripts: `benchmarks/research/generations6/{audit,profile,storage}/`. Fixtures:
`benchmarks/research/generations6/fixtures/`.

## Headline numbers, with their limits

* Failed-open audit: **3 confirmed hits, 0 incorrect hits, 0 disagreements over 14 cases.** One
  proof-obligation defect found (inode recycling) and repaired with a ctime comparison.
* Hidden channels: `RDTSC`, `AT_RANDOM` and address observation are **reused with stale values**
  that differ from native output. The contract is qualified accordingly; see
  `docs/research/HIDDEN_NONDETERMINISM_AUDIT.md`.
* Warm hit: 3.2–5.5 ms. Native wins below ~4 ms of runtime; reuse wins 1.8×–12× above ~200 KiB of
  `gzip` input. Both arms were confirmed `Reused` before timing.
* Ineligible command: 30× native cost by default, 15.6× with `--admission auto`.
* Storage: packed+delta 1.08 MB vs 1.98 MB per-object CAS vs 0.68 MB for `git gc --aggressive`,
  over 24.49 MB of logical content in 40 revisions.

## What is deliberately absent

No methodology claim is made for anything not in this directory: deterministic execution,
certificate checking, crash injection, guard scheduling, deep corpora, and external competitors
were not run. Timings are two-vCPU container numbers; ratios are the claim, absolute values are
indicative. The storage corpus samples doc commits roughly `len/40` apart, which understates delta
opportunities — the conservative direction.
