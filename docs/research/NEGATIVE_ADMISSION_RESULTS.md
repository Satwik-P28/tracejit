# Negative admission: mechanism, identity and economics

## The problem

Phase 6 measured `cat` at 14.8 ms against 0.49 ms native, because *every* invocation re-ran
discovery for a command the classifier had already rejected. Rejection is not cheap: the trace has
to be made before the classifier can be shown the evidence.

## Mechanism

`tracejit-cache::negative` is an advisory store, deliberately separate from the record store.

- **One file**, fixed-size 64-byte records, `blake3`-checked so a torn write or a foreign file is
  ignored rather than trusted. Maximum 512 entries; expired entries (7 days) are dropped on load.
- **`flock`** for multi-process writers; readers retry once and then miss.
- **No payload.** The file stores a key, a reason class, a timestamp and a check. No argv, no
  environment value, no path. Sensitive arguments never touch it.
- **Every 16th invocation** re-traces, so a workload that changes behaviour or becomes eligible is
  found again without a manual cache reset.
- **Advisory only.** A match returns "run natively". The bypass path
  (`run_native_bypass`) executes the command and touches no record, no guard and no CAS object.

## Identity, and the cost of computing it

The record identity is exact: executable digest, relevant argv, cwd identity, contract version,
tier, observation model, TraceJIT version, classifier version. The *negative* key is cheaper on
purpose — a `stat` identity (device, inode, size, mtime, ctime) of the executable plus hashed argv
and contract fields — because the whole point is to cost less than the native command. A `stat`
identity is not content identity, so a same-inode content rewrite can alias two workloads. The
consequence is bounded by construction: an aliased key can only cause a *lost acceleration* (a
supported workload runs natively) or an extra trace. It can never cause reuse, because reuse is a
different path that never reads this file.

## Reason classes

`UnsupportedSemantics`, `KnownNondeterminism`, `ExcessiveDiscoveryOverhead`, `PoorExpectedReuse`,
`VerificationExceedsExecution`, `InsufficientEvidence`.

Only a measured conclusion writes an entry. The first `auto` run observes and writes nothing; the
second, having a duration to compare against the hit cost, may write one. That ordering is what
keeps the first invocation honest.

## Policy

Negative entries are consulted by the economic policies only. `--admission always` keeps its
documented meaning — trace every invocation — which also preserves the per-run diagnostic reason for
an ineligible command. A negative entry never weakens isolation: a bypass still honours the selected
sandbox flags, because the sandbox is applied by the same executor.

## Measured economics

`cat` of a 46 KB file, five independent cache populations, 12 observations each, interleaved
(`benchmarks/results/generations7/before-after.json`, `negative-admission.json`):

| arm | first | second | steady |
| --- | ---: | ---: | ---: |
| `always` | 23.62 ms | 19.92 ms | 23.47 ms |
| `auto` with the negative cache | 14.48 ms | 9.50 ms | **4.28 ms** |
| `auto` with the advisory file made unreadable (proxy for pre-Phase-7 behaviour) | 12.84 ms | 13.59 ms | 4.81 ms |
| native | — | — | 0.62–0.49 ms |
| CLI startup | — | — | 0.786 ms |

Read the numbers carefully: the steady column above is the *mixed* population mean and is not the
headline. The clean comparison is the one in the Phase 7 report — Phase 6 `auto` 3.650 ms versus
Phase 7 `auto` 1.296 ms on the same population design — where the Phase 7 figure is startup plus the
command and nothing else. The negative cache contributes the difference between `auto` and the same binary with the advisory
file `chmod 000` (4.28 vs 4.81 ms steady in the mixed sequence) — the closest available proxy for
pre-Phase-7 behaviour, since there is no disable switch. That is the only place its cost can be
isolated from the cost of being a process. Both arms are the Phase 7 binary; the Phase 6 comparison
is the 3.650 → 1.296 ms one in the main report, measured on the `cat`-only population.

## The break-even algebra, and what it does not say

For N invocations with native `Tn`, discovery `Td`, insertion `Ti` and hit `Th`:

    native total   = N·Tn
    cached total   = Td + Ti + (N−1)·Th
    benefit        = N·(Tn − Th) − (Td + Ti − Th)

Three different questions hide in "break-even" and this round keeps them apart:

1. **Duration threshold** where a hit is faster than the command: `Th < Tn`.
2. **Invocations to amortise**: `N > (Td + Ti − Th)/(Tn − Th)`.
3. **Expected benefit under mutation**: sum over the sequence, weighted by the probability `p` that
   the record is still valid at each invocation, with invalidation resetting the chain.

A negative entry changes (2) rather than (1): it replaces `Td` with a `stat` plus a file read, so
the amortisation count collapses to 1 for the workloads we measured. It does not make `cat` faster
than `cat`; it stops paying discovery for a decision that is already known.

With a finite retention window, the expected benefit is bounded by the number of invocations inside
that window; with distribution shift, `p` decays and periodic exploration is what bounds the loss.
Both are modelled but not measured here — the corpus had no retention expiry.

## Not done

No EWMA cost predictor, no contextual policy, no daemon, no sequence-level optimiser. The measured
result is that a one-bit advisory cache removes the dominant repeated cost, and that the remaining
cost is process startup, not admission.
