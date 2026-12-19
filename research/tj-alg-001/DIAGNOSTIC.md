# TJ-ALG-001 — hierarchical child-stage reuse diagnostic

Status: one local mechanism diagnostic, one run. Branch `research/tj-alg-001`, base
`7e752ac9ea4960043131505177c896fd433ade2b`; the screen was committed first as `b7c76f6`.

Zero spend. No TraceJIT engine code, no frozen record, threshold or protocol was changed. This is
not a benchmark of TJ-E001 and it is not a TraceJIT engine measurement. It tests whether
hierarchical reuse can move end-to-end cost under a strict full-content guard on a benign local
workload.

## Decision

**WORTH A BOUNDED PILOT**, for a restricted child-stage mechanism only.

The pre-set criterion in `SCREEN.md` §4 was met: every correctness check passed, and the
hierarchical arm reduced steady-state end-to-end median cost by at least 20 % at 4 MiB or 32 MiB
with the paired bootstrap 95 % interval above zero. It passed at both sizes and at 256 KiB.

The result does not validate a general TraceJIT implementation. It measures one clean two-stage
pipeline where the child producer dominates and its stream can be replayed after validation.
Section 5 states the work a bounded pilot must still do.

## 1. Files and provenance

| item | value |
| --- | --- |
| screen | `research/tj-alg-001/SCREEN.md`, commit `b7c76f6` |
| harness | `research/tj-alg-001/diagnose.py`, sha256 `daeea0595fdc8e72f00c2be6ff1ad66790ec0e1086d6213076ba8d1da4378327` |
| consumer source | `research/tj-alg-001/consumer.c`, sha256 `f7f495cfeada0b1c0d24af859253934ac08d568e47541e117d51909252bcc556` |
| raw evidence | `research/tj-alg-001/evidence/diagnostic.json`, sha256 `e274e9428cff72ea7938d7e56b63b3b3569bd8ba45ae419d564b589ea174089e` |
| evidence generated | `2026-12-15T08:07:29Z` |
| host | Linux 7.0.0-38-generic x86_64, 2 vCPU, glibc 2.39 |
| tools | Python 3.12.3, gcc 13.3.0, gzip 1.12 |
| input generation | `random.Random(SEED + size).randbytes(size)`, `SEED = 20261215` |
| producer | `/usr/bin/gzip -n -6 -c <input>` |
| producer digest | sha256 `3fefac55d8380ac276b624bc97e768defb14f25512353050e9af8bd6daeab593`, 93,424 bytes |
| consumer digest | sha256 `55f313f64aced5d730efbe6c3269fc8fcc62fdd52f86f5c562368f2588c58430`, 16,320 bytes |
| environment | `{PATH=/usr/bin:/bin, LC_ALL=C, TZ=UTC}` |
| run | `python3 research/tj-alg-001/diagnose.py`, exit 0 |

The input sizes were 256 KiB, 4 MiB and 32 MiB. The input is generated from a fixed seed and is
not compressible by design; the evidence records the input sha256 for each size.

## 2. What was measured

Two arms, both producing the same final output:

- **direct**: start `gzip -n -6 -c input` and the C consumer connected by a pipe; both run every
  invocation.
- **hierarchical**: validate the child stage's full input digest, executable digests, argv and
  environment; locate the child output by that identity; read it and verify its recorded full
  output digest before writing a byte to the consumer; only then run the consumer. On a miss,
  run the producer, verify and store its output atomically, then run the consumer. All
  validation, reading, storing, replay and consumer time is inside the timed region.

The consumer reads the whole intermediate stream, mixes every byte with a parameter, and writes a
short line. The parameter changes on every invocation (`p00` … `p11`), so the whole-command
identity changes every time. This was checked per size: the 12 warm whole-command keys were all
distinct (`whole_command_unique_keys = 12`). A whole-command cache could not hit this workload.

Timing is `perf_counter_ns` from immediately before the producer or cache operation to after the
consumer exits. The harness process and this Python script are outside the timed region; process
startup of the producer and consumer is inside it. The independent output oracle is run outside
the timed region. Output comparison and status checks are outside the timed region. The timed
region is the same for both arms.

One cold invocation per size was timed separately for each arm. Then 12 paired warm repetitions
per size alternated the arm order by repetition parity, with distinct parameters. Direct and
hierarchical were timed against the same input and parameter in each pair. The oracle output for
each parameter was precomputed with a separate direct pipeline.

## 3. Measured numbers

All values are milliseconds. "Saving" is the paired median of `direct − hierarchical` over the 12
warm repetitions; the interval is a 10,000-sample bootstrap 95 % interval of that paired median
(seed fixed in the harness). CV is sample standard deviation divided by mean. Raw values and
components are in `research/tj-alg-001/evidence/diagnostic.json`.

| input | direct median | direct CV | hierarchical median | hierarchical CV | paired saving median | 95 % CI | reduction | warm hits |
| ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| 256 KiB | 7.162 | 32.4 % | 2.137 | 8.1 % | 5.134 | [4.980, 5.361] | 71.7 % | 12/12 |
| 4 MiB | 108.534 | 9.5 % | 17.419 | 13.5 % | 90.864 | [87.103, 101.901] | 83.7 % | 12/12 |
| 32 MiB | 847.457 | 2.6 % | 131.408 | 10.0 % | 711.212 | [704.154, 726.724] | 83.9 % | 12/12 |

### Variance and spread

| input | arm | n | median | mean | sample SD | CV | min | max |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 256 KiB | direct | 12 | 7.162 | 8.243 | 2.669 | 32.4 % | 7.005 | 15.895 |
| 256 KiB | hierarchical | 12 | 2.137 | 2.088 | 0.168 | 8.1 % | 1.830 | 2.336 |
| 4 MiB | direct | 12 | 108.534 | 113.097 | 10.705 | 9.5 % | 100.295 | 134.551 |
| 4 MiB | hierarchical | 12 | 17.419 | 17.939 | 2.420 | 13.5 % | 16.055 | 24.807 |
| 32 MiB | direct | 12 | 847.457 | 851.968 | 22.246 | 2.6 % | 822.369 | 905.518 |
| 32 MiB | hierarchical | 12 | 131.408 | 135.320 | 13.497 | 10.0 % | 126.453 | 176.253 |

The 256 KiB direct arm has two high samples (11.138 and 15.895 ms against a 7.0–7.7 ms cluster).
The median is robust to those two points; the raw range and CV are printed so the spread is not
hidden. The paired medians and their bootstrap intervals stay clearly above zero at all sizes.

### Cost breakdown and cold run

The hierarchical hit components are means over the 12 warm repetitions. On a hit, `produce` and
`store` are zero; `validate` includes reading and hashing the input and cached output and
verifying executable digests; `consumer` includes writing the verified stream and running the
consumer.

| input | validate | produce | store | consumer | total |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 256 KiB | 1.202 | 0 | 0 | 0.886 | 2.088 |
| 4 MiB | 13.517 | 0 | 0 | 4.421 | 17.939 |
| 32 MiB | 105.281 | 0 | 0 | 30.039 | 135.320 |

The separately timed cold calls show the price of a miss and store. A 13-invocation session is
one cold call plus the 12 warm calls.

| input | direct cold | hierarchical cold | direct 13-invocation total | hierarchical 13-invocation total |
| ---: | ---: | ---: | ---: | ---: |
| 256 KiB | 7.106 | 9.980 | 106.023 | 35.041 |
| 4 MiB | 102.267 | 166.842 | 1,459.429 | 382.108 |
| 32 MiB | 838.852 | 1,014.281 | 11,062.471 | 2,638.125 |

In this prototype the hierarchical cold call is more expensive than direct by 2.9, 64.6 and
175.4 ms respectively, and the measured warm saving repays that premium on the next invocation
at every size. This is a prototype cost identity, not an engine claim: the engine's trace premium
and its fixed hit cost are not included in these numbers.

## 4. Correctness checks

All checks passed; `all_correctness_checks = true` and `verdict_criterion_met = true` in the
evidence.

- Every warm direct and hierarchical invocation (12 each per size, 72 timed calls) produced
  final stdout bytes and exit status equal to its independently computed direct oracle.
- The cold direct and cold hierarchical invocations matched the oracle; the cold hierarchical
  call was a miss and the warm calls were 12/12 hits at every size.
- **Same-size content mutation:** after the warm runs, the input was changed in place, its
  original `atime`/`mtime` were restored, and the size stayed equal. The input content digest
  changed. The next hierarchical invocation missed, recomputed and matched the direct oracle on
  the mutated input. This shows the full-content guard, not metadata, rejects the stale child
  output.
- **Corrupt cached output:** one byte of the cached child output was flipped. The next
  hierarchical invocation detected the digest mismatch, did not expose it, recomputed and matched
  the oracle. A following invocation hit the repaired cache and matched the oracle.
- The stored full-output digest and the full input digest are both checked before replay; the
  consumer never receives unverified cached bytes on a hit.

These checks cover this restricted harness. They are not a substitute for the engine's guard
surface, process-tree composition or adversarial matrix.

## 5. Reading of the result, and limits

The experiment answers the economic question for the restricted mechanism: when a child
producer dominates the command cost and its input is unchanged while a later stage parameter
changes, validating and replaying the child output is far cheaper than rerunning the producer.
The whole-command cache cannot see that reuse because its identity includes the changing stage.

It does not show that the mechanism is cheap to integrate safely. The following are outside this
diagnostic and are the work of a bounded pilot, not of this record:

1. **Child effect closure.** The engine must prove that every input of the child is recorded and
   guarded, including cwd, executable identity, environment, inherited descriptors, metadata the
   child observes, and any side effects. The prototype declares a single input file and hashes it.
   The P0 permission fix reduces how often an incomplete record is reused; it does not supply
   child-record composition.
2. **Stream and effect ordering.** The prototype replays a complete child stdout to one consumer
   after validation. A general child inside a process tree can interleave stdout, stderr, file
   writes and exit status with siblings. A sound design must preserve all observable ordering and
   fail closed on unmodelled descriptors or shared state.
3. **File-output restore cost.** If the child writes a file instead of a stream, `R_A` includes
   the destination restore. TJ-RESTORE-001 measured a 27.902 ms restore for a 16 MiB output
   (5.604 ms with the opt-in elision) on another host; that cost can erase the margin at small
   sizes. The stream case here is the favourable representation.
4. **Real engine fixed costs.** TraceJIT's startup, SQLite lookup, record decode, guard
   validation and trace premium are not in this harness. The warm fixed cost and the trace
   premium must be measured in an engine build; a 71.7 % saving on a 2.1 ms hierarchical hit
   could disappear under a larger fixed floor.
5. **Cold trace premium.** The cold column here includes capture and a file store, not ptrace
   tracing or classification. The engine's cold traced cost for both the child and the outer
   command must be measured before any break-even claim.
6. **Single host, one run, one workload family.** 2 vCPU shared VM, fixed `gzip` build,
   incompressible synthetic input, one consumer. No compiler, no multi-output command, no
   concurrent writer, no failure injection into the replay path. The hash is BLAKE2b in Python,
   not TraceJIT's BLAKE3; the absolute times do not compare to an engine benchmark.
7. **Non-claims.** No production change, no threshold, no admission rule, no frozen protocol, and
   no claim that TraceJIT currently supports pipeline or child-stage reuse. This record does not
   reopen TJ-CACHE-001 or TJ-RESTORE-001.

## 6. Reproduction

```bash
python3 research/tj-alg-001/diagnose.py
```

The script compiles `consumer.c` into a temporary directory on the workspace filesystem, generates
the three deterministic inputs, runs the oracle and the timed arms, checks every output, and
rewrites `research/tj-alg-001/evidence/diagnostic.json`. It exits 0 only when every correctness
check passes. One rerun changes timings slightly but not the protocol, sizes or repetitions.
