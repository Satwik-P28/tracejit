# TJ-EXP-001 — key equivalence (H1) and restore elision (H2), audited

| field | value |
| --- | --- |
| repo | `Satwik-P28/tracejit` |
| branch | `research/tj-exp-001-reuse-audits` |
| base | `4dc4266558458956e9e1ac87468a05b7088824c2` (`research/b1-reuse-hypotheses`) |
| protocol | `research/tj-exp-001-protocol.md`, frozen at `479b70a`, amended three times (§1.3) |
| scripts | `research/tj-exp-001/audit1_key_equivalence.py`, `audit2_restore_elision.py`, `break_even.py` |
| raw output | `research/tj-exp-001/audit1-counts.json`, `audit2-counts.json`, `break-even.json` |
| product code | none changed. No PR, no branch touched other than this one |
| spend | zero, local only |

Every number below was printed by one of the three scripts in this session.

## 0. Verdicts

| hypothesis | decision | basis |
| --- | --- | --- |
| **H1 key equivalence** | **killed** — conversion-opportunity count is 0 over 16 committed records | protocol §5: an empty population kills H1 |
| **H2 restore elision** | **not decidable** — the pre-declared metric gives 0.00, but every case in the population is a hit that follows a deliberate output mutation, so the corpus samples only the rebuild side | protocol §5: not decidable when each corpus population is degenerate and `e` is explained by the harness |

The kill for H1 is **corpus-limited** and the kill for H2 is **withheld** for the same reason: there
is no committed benign session. Both facts are in §5.

## 1. What was available

### 1.1 Corpora actually used

| id | path | unit | size | carries |
| --- | --- | --- | --- | --- |
| A1 | `benchmarks/results/phasex/record-compiler.json.gz` | `StoredExecution` JSON (`cc -O2 -c unit2.c -o unit2.o`, contract `tracejit.compiler-runtime.v1`) | **1 record** | identity, 388 guards, 2 outputs with content/mode/uid/gid/times |
| A2 | `benchmarks/results/**/explain-*.txt` | execution explanation | **15 dumps** | executable hash, argv, cwd, `RuntimeIdentity`, every `EnvironmentValue`, every input guard |
| B | `research/tj-q001/evidence/campaign/results.jsonl` | one case per line | **111 cases** | `pre_decision_state`, `cached_workspace`, `written_paths`, per-label decision |
| C | `research/p0/campaign/raw/run-{a,b,c,d}/results.jsonl` | same shape | **4 × 111 cases** | same, without `written_paths` |
| T1 | `benchmarks/results/phaseaa1/raw/*__compiler-runtime-v1.json` | one timed session per workload | **12 workloads** | direct, cold and warm medians, per-stage hit timings |
| T2 | `benchmarks/results/final_stab_pr4/warm_hit_phase_breakdown.json`, `benchmarks/results/final_stab_pr3/mandate_s4/harness_etl/latest.json` | one hit profile, one benchmark | 1 + 1 | c-etl hit phases, baseline and cached medians |

### 1.2 What was not available

There is no warmed cache, no pinned Lua or gzip corpus, and no Rust toolchain in the audit sandbox
(`which cargo` returns nothing), and the budget does not admit installing one and building the
workspace to produce a fresh session. So no new records were produced, and **the population is smaller
than ideal**: A1 is a single record and A2 has 15 dumps from benchmark harnesses, not a session.

### 1.3 Protocol amendments, disclosed in order

The protocol was committed before any count. Three amendments follow, each committed before the run
that uses it, and each one changes an instrument, not a threshold.

| commit | amendment | why |
| --- | --- | --- |
| `5d70a76` | 1: the C output-path derivation must not use the post-hit state | the first rule chose paths by comparing pre-state with post-state, so a destination that already matched could never enter the population. That run is withdrawn |
| `5e8bcfe` | 2: report three match rules, apply the kill test to `content_owner` | the 7-field rule failed 81 of 95 cases on `atime_ns` alone, and the corpus itself records those as measurement-induced. H2's obligations (E1–E3) require content, mode, owner and type, and re-apply timestamps |
| `d0d5529` | 3: the C derivation must ignore timestamps | a native run changes `atime` on every input it reads, so read-only workloads entered the population with phantom outputs. That run is withdrawn |

Withdrawn figures are not reported anywhere in this file. Every threshold (0 conversion pairs kills
H1; `e < 0.10` kills H2) is the one fixed in the first commit.

## 2. Audit 1 — key equivalence (H1)

### 2.1 Rule

Group by `(executable hash, argv, contract)`. Within a group, a pair is a **conversion opportunity**
when the multiset of non-demotable guard entries is equal and the demotable entries
(`EnvironmentValue`, `WorkingDirectory`, `RuntimeIdentity`, `FilesystemContext`) differ. That is a
record pair for which today's key misses and every guard would have accepted.

### 2.2 Counts

| corpus | records | groups | group sizes | same-group pairs | pairs with equal fixed guards | **conversion opportunities** | degenerate |
| --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| A1 record JSON | 1 | 1 | `[1]` | 0 | 0 | **0** | yes (one record) |
| A2 explain dumps | 15 | 5 | `[6, 6, 1, 1, 1]` | 30 | 0 | **0** | no |
| total | **16** | 6 | — | 30 | 0 | **0** | — |

The 15 dumps cover three workloads: `/agent/repos/tracejit-final-adv/.../c-etl/etl` (6 records,
three harness directories × hit and deopt), the same `c-etl` binary at
`/workspace/chats/c4bae51ae7d50b70f5bd4fc1/...` (6 records), and three one-off commands (`nm`, `sed`,
`tr`) at 1 record each.

### 2.3 Why the count is zero, not just small

30 pairs share a group, so the absence is not for lack of siblings. **None** of the 30 has equal
non-demotable guards. The differing kinds, counted per pair:

| guard kind that differs | pairs |
| --- | ---: |
| `FileMetadata` | 30 |
| `FileHash` | 18 |

The dumps record full file fingerprints, including `atime_ns` and `ctime_ns`, for the libraries and
locale files each run reads. Two runs of the same command on the same host therefore differ in
`FileMetadata` even when nothing observable changed. Under the frozen rule that is not an opportunity,
and correctly so: an H1 prototype would still have to re-validate those entries, but the pair is not
*only* an environment/cwd/runtime difference.

### 2.4 Break-even pass rate from recorded timings

`p* = V / (M − R)` with `V = guard_validation_ns + guard_recheck_ns`, `H = warm median`,
`R = H − V`, `M = direct median` (Auto) or `cold median` (traced miss). All inputs are recorded medians
from `benchmarks/results/phaseaa1/raw/*__compiler-runtime-v1.json`.

| workload | V ms | H ms | M direct ms | M cold ms | p* Auto | p* Always | restore ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| c-numeric-integration | 3.43 | 10.83 | 334.75 | 364.24 | **0.0105** | **0.0096** | 2.92 |
| cut-columns | 7.88 | 12.04 | 3.06 | 40.71 | (hit > direct) | **0.2157** | 2.78 |
| gcc-cc-heavy-tu | 49.81 | 63.77 | 470.27 | 735.42 | **0.1092** | **0.0690** | 3.97 |
| gcc-cpp-preprocess | 47.84 | 60.04 | 13.30 | 167.08 | 43.27 | **0.3089** | 3.18 |
| gcc-fanalyzer | 48.61 | 60.89 | 20.93 | 163.59 | 5.62 | **0.3213** | 3.53 |
| gcc-noopt-compile | 52.40 | 70.69 | 60.00 | 297.22 | 1.256 | **0.1879** | 6.16 |
| gcc-syntax-only | 48.24 | 59.69 | 23.99 | 219.09 | 3.85 | **0.2323** | 2.98 |
| gzip-6-stdout | 1.31 | 8.16 | 6.28 | 31.77 | (hit > direct) | **0.0527** | 1.69 |
| objdump-disassemble | 6.08 | 14.97 | 3.52 | 45.53 | (hit > direct) | **0.1659** | 1.87 |
| readelf-header | 6.37 | 14.58 | 2.22 | 40.15 | (hit > direct) | **0.1993** | 2.04 |
| sed-substitute-file | 5.15 | 14.75 | 10.25 | 64.19 | 7.98 | **0.0943** | 1.97 |
| zlib-compile-adler32 | 59.81 | 68.91 | 87.49 | 333.56 | **0.763** | **0.1844** | 3.83 |

* `p* < 1` on **12 of 12** workloads under a traced miss (`Always`), range 0.0096 to 0.321.
* `p* < 1` on **3 of 12** under `Auto`, because on the other nine the hit already costs more than the
  direct run.
* An H1 conversion must therefore pass a guard set 10–32 % of the time on a compiler-class workload to
  break even, and near-certainly on `c-numeric-integration` (1 %). For comparison, the B1 record's
  arithmetic gives 0.105 for the small compiler TU under `Always`; this table puts the whole
  compiler family in that range.
* The single c-etl row from T2 is not admissible: `H = 4.430 ms` exceeds `M direct = 1.374 ms`, so
  `M − R` is negative and no pass rate helps.

**H1's economics are admissible; its population is not.** That is the finding.

## 3. Audit 2 — restore elision (H2)

### 3.1 Rule

Population: a case whose `runs.decision.raw.cache_decision` is `Reused` and whose output-path set is
non-empty. Outputs are B's recorded `written_paths`; for C they are derived from `prestate` against
`oracle_workspace` on `type, sha256, mode, uid, gid` (amendment 3). A case matches when every output
path's `pre_decision_state` entry equals its `cached_workspace` entry under the rule.

### 3.2 Counts

| corpus | cases | `Reused` decisions | population | excluded (no output) | strict | **content_owner** | content_only | output-mutated |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B `q001` | 111 | 31 | **1** | 30 | 0/1 | **0/1** | 0/1 | 1 |
| C `run-a` | 111 | 39 | **6** | 33 | 0/6 | **0/6** | 0/6 | 6 |
| C `run-b` | 111 | 39 | **6** | 33 | 0/6 | **0/6** | 0/6 | 6 |
| C `run-c` | 111 | 39 | **8** | 31 | 0/8 | **0/8** | 2/8 | 4 |
| C `run-d` | 111 | 39 | **8** | 31 | 0/8 | **0/8** | 2/8 | 4 |
| pooled | 555 | 187 | **29** | 158 | 0/29 | **0/29** = 0.00 | 4/29 = 0.138 | 25/29 |

`run-a` and `run-b` are two runs of the same campaign and give identical counts; they are not 12
independent observations.

### 3.3 Why it is zero, and what that samples

Field differences over the 29 cases (counted per output path):

| field | differing | note |
| --- | ---: | --- |
| output path absent from the pre-state | 20 | the campaign removed the output before the hit |
| `sha256` | 5 | content replaced |
| `mode` | 4 | permission changed |
| `atime_ns`, `mtime_ns` | 5 each | time changed |

25 of 29 cases are flagged `output-mutated` under the protocol rule, and the other 4 are the
`mode`-only cases. **Every hit in the corpus was preceded by a deliberate change to an output.** That
is what these campaigns test: a cache that must not expose a stale artifact. The measured 0.00 against
the 0.10 break-even is therefore the make-rebuild side of H2's model, and it agrees with the model:
"`e = 0` for every rebuild that deletes or edits its outputs" (B1 §5.4).

The corpus measures the side that kills H2, and contains almost nothing of the side that would confirm
it. A benign repeated run — cold, then hit with nothing touched — is not in B or C, by construction.

### 3.4 Recorded restore cost, the term H2 would remove

From the same 12 phase-AA sessions: `cas_restore` is **1.69–6.16 ms** and **5.0–26.9 %** of the hit
(`gcc-syntax-only` 5.0 %, `c-numeric-integration` 26.9 %; `gcc-noopt-compile` 6.16 ms of 70.69 ms;
`gzip-6-stdout` 1.69 of 8.16). Exactly one of the 12 workloads has `cas_restore ≥ 5 ms`, the threshold
B1 used to call elision worth measuring.

So the upside is real but bounded at roughly a fifth of a hit, and it applies only when `e ≥ 0.10`.

## 4. Decision per hypothesis

### H1 — killed, with the kill marked corpus-limited

The rule was: empty population kills H1. The count is 0 over 16 records, and it is 0 for a stated
reason: sibling runs of one command differ in file fingerprints, so no pair is "different only in
guarded components". No prototype should be built on this evidence. If the owner wants the hypothesis
tested rather than killed, the missing input is a session of the same binary invoked with a volatile
inherited variable and an unchanged workspace, twice — which needs a build, not an argument.

### H2 — not decidable, with the pre-declared test recorded as met

Under the letter of the pre-declared rule (`content_owner < 0.10` on every measured population), H2
is **killed**: 0/29 pooled and 0/6, 0/6, 0/8, 0/8, 0/1 per corpus. I do not report that as a kill,
for a reason the protocol permits: each corpus population is degenerate (1, 6, 6, 8, 8 cases; the
pooled 29 double-counts one campaign), and the 0.00 is produced by the harness, which mutates outputs
before every hit. A test that cannot come out above 0.10 is not evidence about H2.

What the audit does establish: the rebuild side is 0.00, as the model requires, and the term H2 would
remove is 1.7–6.2 ms, i.e. 5–27 % of a hit. What it does not establish: whether a benign session has
`e ≥ 0.10`.

## 5. Evidence still missing

1. **A benign repeated-run session with a warmed cache.** Cold, then several hits with the workspace
   untouched, on a workload with `cas_restore ≥ 5 ms`. This is the only population that can decide H2.
   It needs the workspace built and the cache kept between runs; neither exists here.
2. **A natural key-equivalence session for H1.** Records from one binary invoked with a changing
   unread variable (`CURSOR_REQUEST_ID`-class) and a stable workspace, so the guard sets are identical
   outside the demoted components. The A1 and A2 populations cannot show it: A2's fingerprints move
   between runs and A1 is one record.
3. **A per-record validation cost `V`.** A1 stores the direct runtime (753.48 ms) but no hit or
   validation timing, so `p*` for that exact record is not derivable. The 12-workload table in §2.4 is
   the closest substitute, and it is a different harness.
4. **A make-rebuild session per workload class.** §3.3 shows the rebuild side on an adversarial
   harness, not on `make` itself.

## 6. What this does not claim

* No claim about a real session's hit population. Both audits run on correctness campaigns and
  benchmark harnesses.
* No claim that H1's mechanism is sound; the domain guard it needs was not implemented or tested.
* No claim that H2 is economical. `e = 0.00` in one direction and an unmeasured benign population in
  the other is not an economic statement.
* No product code, no benchmark, no test was changed. The three scripts read committed files and write
  only under `research/tj-exp-001/`.

## 7. Reproduce

```bash
python3 research/tj-exp-001/audit1_key_equivalence.py \
  --records benchmarks/results/phasex/record-compiler.json.gz \
  --explain-dir benchmarks --out research/tj-exp-001/audit1-counts.json

python3 research/tj-exp-001/audit2_restore_elision.py \
  --corpus research/tj-q001/evidence/campaign/results.jsonl \
           research/p0/campaign/raw/run-a/results.jsonl \
           research/p0/campaign/raw/run-b/results.jsonl \
           research/p0/campaign/raw/run-c/results.jsonl \
           research/p0/campaign/raw/run-d/results.jsonl \
  --out research/tj-exp-001/audit2-counts.json

python3 research/tj-exp-001/break_even.py \
  --warm benchmarks/results/final_stab_pr4/warm_hit_phase_breakdown.json \
  --benchmark benchmarks/results/final_stab_pr3/mandate_s4/harness_etl/latest.json \
  --record-baseline benchmarks/results/phasex/record-compiler.json.gz \
  --phase-dir benchmarks/results/phaseaa1/raw \
  --out research/tj-exp-001/break-even.json
```

All three exit 0 and together took 0.57 s of wall time (shell `time` builtin). No build, no network.
