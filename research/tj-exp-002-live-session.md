# TJ-EXP-002 — one live session: key equivalence (H1) and restore elision (H2)

| field | value |
| --- | --- |
| repo | `Satwik-P28/tracejit` |
| branch | `research/tj-exp-002-live-session` |
| base | `ed18578` (`main` is untouched; nothing merged, nothing pushed) |
| protocol | `research/tj-exp-002-protocol.md`, frozen at `c6fb26f` **before** any recorded run |
| harness | `research/tj-exp-002/run_session.py`, workload `research/tj-exp-002/workload.c` |
| raw output | `research/tj-exp-002/session.json` (one run of the harness wrote every number below) |
| product code | none changed. No PR |
| spend | zero. Local toolchain install, local build, local runs. No external service |
| session | `2026-12-13T20:47:25Z` → `20:47:30Z` (5.5 s of shell wall); builds before that |

Every number below was printed by `research/tj-exp-002/session.json`, which the command in §6 wrote
in this session. The earlier record `research/tj-exp-001-reuse-audits.md` (`47f9d38`) is unchanged.

## 0. Verdicts

| hypothesis | TJ-EXP-001 | TJ-EXP-002 | changes the earlier verdict? |
| --- | --- | --- | --- |
| **H1 key equivalence** | killed, kill marked corpus-limited | **survives to a prototype gate**: one conversion opportunity per repetition (3/3), `p* = 0.34–0.38 %`, measured miss cost 242–255 ms | **yes** — the kill was an artifact of the corpus, exactly as the earlier record said |
| **H2 restore elision** | not decidable: 0/29, every case preceded by an output mutation | **survives on this population**: `e = 39/39 = 1.00` under `content_owner`, restore is 95.5 % of the hit, 23.3–29.9 ms | **yes** — the missing benign population now exists and its `e` is not near zero |

One caveat belongs in this table and not in a footnote: under the **literal** frozen H1 rule the count
is 0, not 1. The rule's comparison fails on two guard fields that no guard checks (the child's
pid/start time and the created inode). §2.5 reports both counts and the exact difference, and
Amendment 1 declares the normalization. The substantive answer — the guards all pass — is measured
directly, not inferred.

## 1. Setup

### 1.1 Commands, in order

```bash
# toolchain (none was present)
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o /tmp/rustup-init.sh
sh /tmp/rustup-init.sh -y --profile minimal --default-toolchain stable

# build (started 20:36:19Z, finished 20:38:06Z, exit 0)
cargo build --release --workspace

# the session
python3 research/tj-exp-002/run_session.py
```

Build wall time: **107 s**, `EXIT=0`. Well inside the 20-minute bound.

### 1.2 Toolchain and host label

| item | value |
| --- | --- |
| rustc | `rustc 1.100.1 (20ddd0171 2026-11-25)`, host `x86_64-unknown-linux-gnu` |
| cargo | `cargo 1.100.1 (3acc79c0c 2026-11-05)` |
| gcc | `gcc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0` |
| python | `Python 3.12.3` |
| binary | `tracejit 0.3.0-beta.1`, sha256 `6852c70415cbe38894f2321797650e6857ab4d1ec5ab9ff9892a8883a06d4008` |
| host label | `7qtrjvknsy`, `Linux 7.0.0-38-generic #38-Ubuntu SMP PREEMPT_DYNAMIC ... x86_64`, Ubuntu 24.04.5 LTS, 2 vCPU |
| identity | `uid=194422715 gid=1001` |
| workspace fs | `ext2/ext3` magic `0xef53` (ext4), mount options `rw,nosuid,relatime` |
| `/tmp` fs | `overlayfs` `0x794c7630` — **refused** by the output-filesystem allowlist, so no session directory is there |

`tracejit doctor` on this host: `ptrace yes`, `seccomp yes`, `landlock abi 8`, `proven yes`,
`runtime allocator-entropy-v1 audited`.

### 1.3 What the session controls

Two workload shapes from one allocation-free C source (`open`/`read`/`write`/`close` only — the
malloc path on this glibc probes `getrandom` and would refuse reuse; the program never calls
`getenv`):

| shape | build | output | direct runtime (measured) |
| --- | --- | ---: | ---: |
| `w-small` | `gcc -O2 -DTJEXP2_BLOCKS=1 -DTJEXP2_ROUNDS=16000` | 64 KiB | 249.3–255.6 ms |
| `w-big` | `gcc -O2 -DTJEXP2_BLOCKS=256 -DTJEXP2_ROUNDS=1` | 16 MiB | 13.7–14.2 ms |

Repetitions: 3, each with a **fresh cache and a fresh workspace**. Every run is
`tracejit run --admission always --json -- <binary> input.bin output.bin` with stdin `/dev/null`
(a pipe cannot be fingerprinted and disables reuse), from a fixed 7-entry environment:
`HOME`, `LC_ALL=C`, `PATH`, `TRACEJIT_CACHE_DIR`, `TRACEJIT_PHASE_TIMING=1`,
`TRACEJIT_PHASE_TIMING_PATH`, `TRACEJIT_DEBUG_LOOKUP=1`. The last one is supervisor instrumentation
that is removed from the child and filtered out of the identity, so it cannot change the key it
prints.

**Runs behind each outcome:** experiment 1 has **18 runs** (3 repetitions × 6), of which 9 are hits
(`H1`, `X3`, `X4` × 3), 3 are the probe miss, 3 are plain cold misses and 3 are direct runs.
Experiment 2 has **45 runs** (3 × (1 direct + 1 cold + 13 hits)), giving **39 hits** in the measured
population.

## 2. Experiment 1 — one unread inherited variable added to an identical run

The workspace is reset before every run: `input.bin` unchanged, `output.bin` absent. So every run
starts from the same state and the only difference between `M1` and `X2` is one environment
variable, `TJ_EXP002_LIVE_PROBE=live-session-probe`, which was absent when `M1`'s record was written.

### 2.1 Raw runs

`ms`, from the product's own `runtime_ns`; `wall` is the shell's view of the whole process.

| rep | `D` direct | `M1` cold | `H1` hit | `X2` probe added | `X3` probe, 2nd | `X4` probe removed |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 250.32 | 252.40 | 5.30 | **252.61 miss** | 6.57 hit | 6.69 hit |
| 2 | 249.28 | 251.86 | 12.19 | **260.86 miss** | 6.09 hit | 9.00 hit |
| 3 | 255.57 | 253.27 | 6.23 | **248.40 miss** | 6.40 hit | 7.25 hit |

| rep | key `M1` (first 16) | key `X2` (first 16) | key changed | candidates at `X2` | guards `H1` | guards `X3` | guards `X4` |
| ---: | --- | --- | --- | ---: | --- | --- | --- |
| 1 | `deeb00f3d59c76a1` | `58f960d1a2ef5a20` | yes | 0 | 26/26 | 27/27 | 26/26 |
| 2 | `74fe450fb111092b` | `fa8b03e988e94238` | yes | 0 | 26/26 | 27/27 | 26/26 |
| 3 | `a63bd42cd1d6ff1e` | `4ca552b458aa3410` | yes | 0 | 26/26 | 27/27 | 26/26 |

### 2.2 The result

**The second run misses, 3 of 3, and the miss is a key miss.** `X2` reported
`"no eligible cached execution matched the pre-execution identity"` with **0 candidates**: the
lookup key changed because the environment is hashed into it, so no guard was consulted at all. The
same environment on the next run (`X3`) hits 27 of 27 guards. Removing the variable again (`X4`)
hits the first record, 26 of 26.

Control: `H1` (identical environment, same workspace) hits 26/26 in all three repetitions, so the
workspace itself was reusable and the only changed input at `X2` is the added variable.

Evidence that the program never reads the variable: the workload source has no `getenv`; both
records have the same seven dependency kinds (`File`×3, `Executable`, `Metadata`×3) and the same
effect sequence; and the second record has exactly one extra guard, an `EnvironmentValue` for the
probe itself. So the tracer records every inherited variable as a guard, whether the program reads
it or not.

### 2.3 The guard comparison

Records `R1` (probe absent, 26 guards) and `R2` (probe present, 27 guards) from repetition 1;
repetitions 2 and 3 give the same picture with different pids and inodes.

| compared | result |
| --- | --- |
| `executable_hash`, `argv`, `cwd`, `runtime_identity` | equal |
| `environment` | differs by exactly **one** entry: `TJ_EXP002_LIVE_PROBE=live-session-probe` |
| demotable guard entries (multiset) | differs by exactly that one `EnvironmentValue`; nothing else added or removed |
| fixed guard entries (multiset) | **24 of 26 byte-identical**, 2 differ |
| records' output list | same path, kind, mode, uid, gid, atime, mtime, `allows_create`; content digest equal |

The two differing fixed guards, field by field (repetition 1):

| guard | differing leaf | `R1` | `R2` |
| --- | --- | --- | --- |
| `Permission` | `/id/process/pid` | 8546 | 8551 |
| `Permission` | `/id/process/start_time` | 265074 | 265102 |
| `Permission` | `/expected/Creation/produced/Regular/ino` | 420688 | 420693 |
| `ProcessUmask` | `/creations[0]/process/{pid,start_time}` | 8546 / 265074 | 8551 / 265102 |
| `ProcessUmask` | `/expectations[0]/process/{pid,start_time}` | 8546 / 265074 | 8551 / 265102 |

Every field those two guards *check* is identical: access `Write`, the credential digest, flags
`577`, destination `Absent`, the parent `(dev, ino, mode, uid, gid)`, `requested_mode 420`,
`umask 18`, produced `Regular(mode 420, nlink 1, uid, gid)`.

### 2.4 Cost of the miss and the pass rate it implies

| rep | `V` guard validation ms | `H` hit ms | `M` direct ms | `R = H − V` ms | `p* = V/(M − R)` | miss − hit ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.919 | 6.57 | 250.32 | 5.65 | **0.00376** | 246.04 |
| 2 | 0.854 | 6.09 | 249.28 | 5.23 | **0.00350** | 254.77 |
| 3 | 0.848 | 6.40 | 255.57 | 5.55 | **0.00339** | 242.00 |

* **Cost of the miss:** the run that missed did 242–255 ms of work that a hit would have done in
  6.1–6.6 ms. That is the price of one conversion on this workload.
* **Trace premium, separately:** `X2` minus the direct run `D` is +2.29, +11.58 and −7.17 ms. The
  sign is not stable across three samples and the direct runtime itself varies by ±1.3 %, so this
  session does not resolve a trace premium. It does not need to: the miss cost that matters is the
  whole re-execution.
* **Pass rate:** a conversion must succeed on **0.34–0.38 %** of lookups to break even on this
  workload. For comparison, TJ-EXP-001 §2.4 put the compiler family at 1.0–32 %; this workload is
  cheaper because a 250 ms command is rewritten by a 6 ms hit.

### 2.5 The frozen rule's own count, and Amendment 1

The frozen TJ-EXP-001 §3 rule compares guard entries as canonical JSON. Run literally, it reports
**0 conversion opportunities** in 3 of 3 repetitions, because `fixed(R1) ≠ fixed(R2)` on those two
guards. That number is a property of the comparison, not of the guards' obligations, and it is
recorded here rather than dropped.

**Amendment 1 (made after the recorded run, before the verdict; disclosed, not silent).** The
comparison is repeated after removing the five leaf fields of §2.3 from `Permission` and
`ProcessUmask` — the pid, the process start time and the created inode. Nothing else is removed.
Result: fixed multisets equal, demotable multiset differs by one entry, so **1 conversion opportunity
per repetition, 3 of 3**. The definition of what was removed is fixed above, before any other count.

The reason that normalization is not a weakening of a safety condition is measured, not argued:

* `R1`'s 26 guards pass **26/26** in `X4`, and `R2`'s 27 guards pass **27/27** in `X3`.
* `X3` and `X4` have the same workspace pre-state (output absent, input unchanged), the same
  `cwd`, `argv`, executable and runtime identity, and the same environment except the probe.
* `R1` carries no entry for the probe, and every entry it does carry is unchanged between `X3` and
  `X4`. So evaluating `R1`'s guard set in `X3`'s state is evaluating 26 guards that already passed
  in a state differing only by the variable `R1` does not name.

The conversion is one-directional, and the guards make it so: `R2` does carry an `EnvironmentValue`
for the probe, so a demoted lookup of `R2` in a probe-absent environment fails closed (expected
`live-session-probe`, observed absent). Only the record made **without** the variable is reusable in
its presence, and only because the program never read it.

## 3. Experiment 2 — a warmed cache, then a hit whose destination already matches

The destination is **not** reset between hits. From `H1` on, the file on disk is what the record says
the post-state is. 13 hits per repetition, 39 in total; all 39 are `Reused` with 26/26 guards.

### 3.1 Raw numbers

| rep | direct ms | cold ms | first hit ms | restore ms | restore share |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 13.66 | 24.43 | 26.76 | 25.59 | 95.64 % |
| 2 | 14.18 | 21.31 | 28.58 | 27.28 | 95.46 % |
| 3 | 13.86 | 20.08 | 25.71 | 24.45 | 95.13 % |

| quantity | n | median | min | max | CV |
| --- | ---: | ---: | ---: | ---: | ---: |
| hit `runtime_ns` (ms) | 39 | **27.24** | 24.39 | 31.27 | 5.33 % |
| `cas_restore_ns` (ms) | 39 | **26.01** | 23.27 | 29.88 | 5.46 % |
| restore share | 39 | **0.9549** | 0.9498 | 0.9613 | **0.21 %** |

**The warmed hit whose restore costs ≥ 5 ms exists, 39 times over**: the minimum recorded restore is
**23.27 ms**, 4.7× the 5 ms threshold B1 used. **The restore is 95.5 % of the hit** (per-repetition
medians 95.55 %, 95.46 %, 95.46 %), with a spread of only 0.21 % across the session — the share is
more stable than either term that makes it.

The hit is about twice the direct run here (27.2 ms against 13.9 ms) because restoring 16 MiB costs
more than generating it. That is why this shape is the interesting one for H2: the work the elision
would skip is nearly the whole hit.

### 3.2 Is the equality test derivable from the record?

Every hit's pre-state was compared with the record's output artifact before the hit ran:

| rule | fields | matches | e |
| --- | --- | ---: | ---: |
| `strict` (TJ-EXP-001 §4) | type, mode, uid, gid, atime, mtime | **0 / 39** | 0.00 |
| `content_owner` (amendment 2) | type, mode, uid, gid | **39 / 39** | **1.00** |
| `content_only` | type + content | **39 / 39** | 1.00 |

Field by field (`H1`, repetition 1):

| field | record | destination | equal |
| --- | --- | --- | --- |
| type | 32768 (`S_IFREG`) | 32768 | yes |
| mode | 420 (`0644`) | 420 | yes |
| uid / gid | 194422715 / 1001 | 194422715 / 1001 | yes |
| mtime | 1797194847853983421 | 1797194847853983421 | yes |
| atime | 1797194847831983421 | 1797194847860983421 | **no** |
| size | **not recorded** | 16777216 | not comparable |
| content | 32-byte digest | sha256 equal to the cold output, session-wide | yes |

So the answer is: **mode, owner, type and mtime are derivable and true; `atime` is derivable but
always false; content equality is true but is not derivable without reading the destination.**

The `atime` failure is not noise and it is not a mutation by the harness. **`atime` is not a
fixpoint of this implementation.** The destination's `atime` is later than the recorded value on
**39 of 39** hits: 29 ms later at the first hit (1797194847860983421 against the recorded
1797194847831983421) and 133 ms later at the second (1797194847964983420), with nothing in the
harness touching the file. The recorded `atime` is also earlier than the recorded `mtime`, and
because `atime < mtime` holds, `relatime` lets any read of the file move `atime` again. The run
restores the recorded `atime`; it does not hold, and it is later again by the next hit. Which step
reads the destination was not identified (§7.7). A `strict` equality test therefore cannot be
satisfied by any repeated run — which is the failure mode TJ-EXP-001 amendment 2 saw in 81 of 95
committed cases, with the consequence now pinned on `atime` rather than on the harness.

`mtime`, by contrast, is a fixpoint: the restore sets it from the record and nothing moves it.

The record stores no **size** field, so a size-based shortcut is not available, and content equality
costs a read of the whole destination.

### 3.3 What the equality test would cost

| term | measured |
| --- | ---: |
| one `stat` (1 000 calls, median per call) | **1.68 µs** |
| full read of the 16 MiB destination (page cache, 3 measurements) | **1.28 ms** (median; 1.26–1.35) |

Against a 26.01 ms restore, the metadata half of the test costs 1.68 µs and the content half costs
1.28 ms, i.e. about **4.9 %** of the restore it would skip on this shape. Both terms scale with the
output, so the ratio is roughly size-invariant. This is arithmetic on measured terms, not a
measured elision: no elision was implemented.

## 4. Noise

| measurement | n | median | min–max | CV |
| --- | ---: | ---: | ---: | ---: |
| exp 1 hit, per repetition (3 hits each) | 3 × 3 | 6.57 / 9.00 / 6.40 ms | 5.30–12.19 | 12.4 % / 33.6 % / 8.3 % |
| exp 1 hit, pooled by repetition median | 3 | 6.40 ms | 6.09–6.57 | 3.86 % |
| exp 1 miss `X2` | 3 | 252.61 ms | 248.40–260.86 | 2.50 % |
| exp 1 direct `D` | 3 | 250.32 ms | 249.28–255.57 | 1.34 % |
| exp 1 guard validation `V` | 3 | 0.854 ms | 0.848–0.919 | 4.53 % |
| exp 2 hit runtime | 39 | 27.24 ms | 24.39–31.27 | 5.33 % |
| exp 2 restore | 39 | 26.01 ms | 23.27–29.88 | 5.46 % |
| exp 2 restore share | 39 | 0.9549 | 0.9498–0.9613 | 0.21 % |

The one large excursion is repetition 2's first hit, 12.19 ms against 6.1–6.6 ms elsewhere; it is a
single sample in a 2-vCPU shared container and it is left in. The `p*` values move by 10 % across
repetitions (0.00376 → 0.00339) with `V` and `M` moving in opposite directions, so `p*` should be
read as "about 0.35 %", not to three digits. The restore share is the most stable quantity measured:
0.21 % CV.

## 5. Decision per hypothesis, under the rules TJ-EXP-001 fixed

### H1 — the earlier kill is overturned

TJ-EXP-001 §5: H1 is killed if the conversion-opportunity count is 0, and survives to a prototype
gate if the count is ≥ 1 **and** `p* < 1`. Here:

* the second run **misses 3 of 3**, key-only, with 0 candidates, and every guard the first record
  imposes passes in the second run's state (26/26 in `X4`, 27/27 in `X3`, and the two states differ
  only by the probe);
* conversion opportunities: **0 under the literal canonical-JSON rule**, **3 of 3 after Amendment 1**
  (one per repetition);
* `p* = 0.0034–0.0038 < 1`.

The new evidence supports **"population exists, economics admit"**, so H1 survives to a prototype
gate. It overturns the earlier kill, and the earlier record already named the reason: its kill was
corpus-limited because "no committed benign session" existed. That session now exists.

The kill is not the only thing that changes. The audit's own instrument needs repair before it can
be used on live records at all: two fixed guard kinds carry the recording run's pid, start time and
created inode, so a canonical comparison calls every pair different. The prototype should not be
built on a count produced by the raw rule.

### H2 — the earlier "not decidable" is decided, and the test passes

TJ-EXP-001 §5: H2 is killed if `e < 0.10` on every measured population, and is not decidable if the
population is 0 or every member is degenerate. Here:

* population **39 hits**, not 0, and not degenerate (13 per repetition, 3 repetitions ≥ 10 cases);
* the population is **not** explained by the harness: the harness never mutates an output. The
  destination is exactly what the previous run published, which is the benign repeated-run regime
  that was missing;
* `e = 1.00` under `content_owner`, the rule the kill test is applied to; `content_only` also 1.00;
  `strict` 0.00 for a stated reason (`atime` is not a fixpoint), not because the destination is
  wrong.

So H2 is **not killed**: `1.00 ≥ 0.10` by a wide margin, on the only population that can decide it.
The earlier verdict of "not decidable" is resolved for this population — it is decidable, and it
favours H2. The upside is bounded and now measured: **95.5 % of a 27.24 ms hit is restore**, and the
test that would justify skipping it costs about 4.9 % of that restore.

This does not make H2 economical in general. A benign repeated run is exactly the case where the
destination matches; a `make` chain is not, and TJ-EXP-001's 0/29 still stands on the rebuild side.

## 6. Reproduce

```bash
cargo build --release --workspace
python3 research/tj-exp-002/run_session.py
```

The harness builds both workloads with `gcc`, creates a fresh cache and workspace per repetition
under `.tjexp002/session/`, runs the sequences in §4 of the protocol, reads the phase files and the
product's SQLite records read-only, and writes `research/tj-exp-002/session.json`. It took 5.5 s of
shell wall for 63 runs.

## 7. What remains unknown

1. **Other workload classes.** One workload family, one host, one libc, one filesystem, 2 vCPU. No
   claim about a compiler, a build system or any command whose output is larger than 16 MiB.
2. **A changed variable, not an added one.** Only insertion was measured. Removal is predicted to
   fail closed by the `EnvironmentValue` guard; it was not run. A variable the program *does* read
   was never exercised in this session.
3. **The H1 prototype.** No key demotion exists and none was costed. The 0.35 % pass rate is what a
   conversion must reach, not what one would reach; no session measured how often a real workload's
   environment changes by an unread variable.
4. **The H2 elision.** None was implemented. The 4.9 % test cost is a read from the page cache; a
   cold read of the destination would cost more. Whether the elision can avoid the content read
   (`mtime` plus a recorded **size**, which the record does not store) is unresolved. The
   `atime` re-application, concurrency and the validate-to-restore race are untouched.
5. **Whether the literal frozen H1 rule should be repaired in place.** Amendment 1 is declared here
   and applies to this record only; `research/tj-exp-001-protocol.md` and
   `research/tj-exp-001-reuse-audits.md` are not edited.
6. **The trace premium.** `X2 − D` spans −7.17 to +11.58 ms in three samples, so this session cannot
   say what a trace costs over a direct run. `p*` does not depend on it.
7. **Which step moves the destination's `atime`.** The destination's `atime` is later than the
   record's on 39 of 39 hits and later on each successive hit, but no traced step was attributed.
   An elision has to re-apply `atime` itself (`utimensat`) and must not depend on the destination
   already holding it.
