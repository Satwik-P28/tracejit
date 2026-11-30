# Phase 8 raw evidence

Host: kernel 7.0.0-38-generic, glibc 2.39, rustc 1.100.1, 2 vCPU, `CapEff=0`, `NoNewPrivs=1`, no
`perf`/`strace`/`hyperfine`. Baseline commit `58431a3`; every file here was produced by the commands
in `docs/research/REPRODUCIBILITY.md` and is hashed in `provenance.json`.

| file | produced by | contents |
| --- | --- | --- |
| `hotpath-baseline.json` | `hotpath/profile.py --label baseline` | pre-optimization phases, guard counts, bytes hashed, guard kinds |
| `hotpath-optimized.json` | `hotpath/profile.py --label optimized` | same for the optimized tree |
| `ab-startup.json` | `hotpath/compare.py --label startup` | paired 25-observation A/B of the `/proc/self/stat` change |
| `ab-buffer.json` | `hotpath/compare.py --label buffer` | paired A/B of the sized content read buffer |
| `admission-tail.json` | `admission/tail.py` | p50/p90/p95/p99/max/total for `always`, fixed 1-in-16, doubling |
| `storage-arms.json` | `storage/holdout.py 20` | 11 storage arms over 20 BIPs revisions, with corpus commits |
| `provenance.json` | `benchmarks/reproduce.sh` | commit, binary digest, host, seed, artifact digests |

`provenance.json` records `dirty: true` when the run rewrote the tracked artifacts it just hashed;
the `commit` field still identifies the source tree. Two `admission-tail.json` generations exist in
history: the report quotes run 1 and both are summarised in the tail-latency document.

The Phase 7 restore matrix (`benchmarks/results/generations7/restore-faults.json`) and the Phase 7
certificate mutations still pass and were not regenerated this round; the Phase 8 report says so
rather than presenting them as new evidence.
