# Reproducibility (Research 04)

## Environment frozen for this round

`benchmarks/results/generations4/environment.json`:

| field | value |
|---|---|
| kernel | `7.0.0-38-generic` |
| CPU | Intel Xeon E-2388G @ 3.20 GHz, 2 logical CPUs visible |
| governor | unavailable (no cpufreq interface) |
| uid / capabilities | 206223326 / `CapEff=0000000000000000` |
| filesystem | `overlay` on ext4 (`rw,relatime,lowerdir=/image,upperdir=/write/upper,...`) |
| Python | 3.12.3 (`sha256 e50d468e…`) |
| TraceJIT | `0.3.0-beta.1`, `sha256 bb0afc4a409e74be53cd1dc46775cbc341de2d0b0173f6e72ae27d82a4b38079` |
| zstd / git | 1.5.5 / 2.43.0 |
| Rust toolchain | absent |
| branch / commit | `research/immutable-generations` / `29c1a71` + this round's commit |

## Commands

```bash
# contract regressions (7/7)
python3 benchmarks/research/generations2/regressions.py

# refusal census and eligibility variants (argv-level: -B, -X pycache_prefix)
python3 benchmarks/research/generations2/census.py \
  --output benchmarks/results/generations4/census.json

# warm verification hot path and parallel-hashing comparison
python3 benchmarks/research/generations2/profile_verify.py --workload ir --reps 9 \
  --workers 2,4,8 --output benchmarks/results/generations4/verify-profile-ir.json

# concurrency, leases, CAS, SIGKILL-during-publication, stale temporaries
python3 benchmarks/research/generations2/concurrency.py \
  --output benchmarks/results/generations4/concurrency.json

# storage baselines S0/S1/S13 (zstd, git) — recorded in generations4/storage-baselines.json
```

Previous-round economics (retained, not re-run this round):

```bash
python3 benchmarks/research/generations2/economics3.py --workload ir --series 1 --warm-reps 3 \
  --arms native,live,closure,copy,cas_whole,cas_chunk \
  --output benchmarks/results/generations3/economics-ir.json
```

## Workload acquisition

`workloads.fetch_all()` downloads and pins every corpus by digest; provenance is embedded in each
economics result (`provenance`, `changes`, `change_count`). Cached at `/tmp/wl`; override with
`GENERATION_WORKLOAD_CACHE`. Wikipedia revisions are fetched at a paced rate and pinned by
revision id, so re-running does not change the corpus.

## Split policy

Declared before measurement: development workloads are IR and the predeclared CPython subset
(`asyncio`, `json`, `email`, `unittest`); the genomics pair is the engine-certified control;
adversarial cases are the regression suite. There is **no holdout suite** yet, so no tuned
parameter is validated on held-out data. That is a stated limitation of every performance number in
this round.

## Sample sizes

* Regressions: 7 scenarios, deterministic assertions.
* Census: 1 traced execution per workload×variant (classification is deterministic).
* Verification profile: 9 repetitions per configuration, medians reported, no confidence intervals.
* Concurrency: 6 publishers, 2 CAS racers, 4 readers, 8 SIGKILL attempts.
* Economics: 1 series, 3 warm repetitions per arm (previous round); no confidence intervals.

Independent series, not warm iterations, would be the right unit for between-series uncertainty.
None of the numbers in this round meet that bar; they are labelled accordingly.
