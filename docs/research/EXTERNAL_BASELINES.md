# External baselines (Research 04, Phase J)

## Availability on this host (VERIFIED FACT)

| tool | status |
|---|---|
| `zstd` 1.5.5 | present, used |
| `git` 2.43.0 | present, used (`gc --aggressive` as a pack/delta baseline) |
| `strace`, `perf`, `b3sum`, `xdelta3`, `fio` | absent |
| `ccache`, `sccache`, `firebuild`, `samtools`, `minimap2`, `seqkit` | absent |
| `rustc`/`cargo` | absent |
| btrfs / reflink / fs-verity | unsupported (`EOPNOTSUPP`, `ENOTTY`, no `CAP_SYS_ADMIN`) |

## What was actually compared

| baseline | workload | metric | result |
|---|---|---|---|
| native execution | IR, genomics, CPython subset | warm latency | 2088 / 339 / 1454 ms |
| published TraceJIT `0.3.0-beta.1` | same | warm latency, decision | 1889 / 38 / 1646 ms; MISS, HIT/DEOPT/MISS, MISS |
| verified closure (ours) | same | warm latency | 33 / 7.4 / 30 ms |
| plain snapshots S0 | IR, CPython | retained bytes | 6.18 MB / 2.39 MB |
| per-file zstd `-19` S1 | IR, CPython | retained bytes | 1.99 MB (0.32×) / 0.58 MB (0.24×) |
| git pack S13 | IR, CPython | retained bytes | 1.47 MB (0.24×) / 0.36 MB (0.15×) |
| whole-file CAS S2 | IR, CPython | retained bytes | 15.5 MiB / 7.7 MiB (includes a double-charged tree snapshot) |

The closure-arm numbers are `CONDITIONAL RESULT`: the workloads are `Unknown` and the engine does
not certify replay (see `SEMANTIC_REFUSAL_CENSUS.md`). They are not "TraceJIT beats Firebuild".

## What could not be compared

* **Firebuild** — not installed, no Rust/C++ toolchain, build not attempted within budget. Its
  model (intercept libc calls, no ptrace, per-command cache) is the closest architectural
  competitor; a fair comparison needs a built binary and identical workloads. `UNAVAILABLE`.
* **Riker/LaForge** — research prototype; not built. `UNAVAILABLE`.
* **ccache/sccache** — compiler caches; they would require a compiled workload. Compiling was not
  possible (`rustc` absent; `cc` presence not established). `UNAVAILABLE`.
* **Bazel remote CAS / Nix** — remote-execution and derivation stores; no daemon, no network
  service, and they solve a different problem (build graphs, not arbitrary process reuse).
  `UNAVAILABLE`.
* **Borg/restic** — chunk-dedup backup stores; relevant to S4 only. Could be installed from source
  but not within budget. `UNAVAILABLE`.

## Fairness rules applied

Only arms that completed are counted. Unsupported arms are marked, never treated as infinite
speedup. Every arm ran the same workloads, the same oracle checks, and paid its own cold cost,
verification and storage. The published engine ran with its default contract; no competitor was
deliberately misconfigured.

## Honest summary

This round has **one** genuine external comparison (zstd and git for storage) and **one** strong
endogenous comparison (published engine vs verified closure on identical workloads). It has **no**
comparison against Firebuild, Riker or a compiler cache, so any claim of superiority over those
systems would be unsupported.
