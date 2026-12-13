# TJ-EXP-001 — audit protocol (frozen before measurement)

Two cheap audits over committed records. No product code, no benchmark campaign, no live session.

| field | value |
| --- | --- |
| experiment | TJ-EXP-001, reuse audits |
| branch | `research/tj-exp-001-reuse-audits` |
| base commit | `4dc4266558458956e9e1ac87468a05b7088824c2` (adds `research/b1-reuse-hypotheses.md`) |
| hypotheses under audit | H1 key equivalence (§4.8 of the B1 record), H2 restore elision (§5.9 of the B1 record) |
| spend | zero, local only |
| CPU budget | one session, under ten minutes total |

This file is committed **before** any counting command runs. Sections 2–6 fix the corpus, the pairing
rule, the counting rule, the decision rule and the commands. Section 7 fixes what may and may not be
reported.

## 1. Questions

* **H1** — a cache lookup keys on working directory, every inherited environment value, the executable
  hash and the full runtime identity, and the guards compare those fields exactly. A record pair that
  differs **only** in one of those components is a certain miss today, although every guard would have
  passed. Question: how many such pairs exist in the committed corpus?
* **H2** — a hit rewrites every output even when the destination already holds the recorded post-state.
  The record stores content hash, mode, uid, gid and timestamps, so the comparison is derivable.
  Question: on committed hits, what fraction of outputs already match?

## 2. Corpus (what the repository commits, at the base commit)

No warmed cache, no pinned Lua/gzip corpus and no Rust toolchain are present in the audit sandbox, so
no new records can be produced without a build. The audits therefore run over what is committed:

| id | path | unit | size at the base commit |
| --- | --- | --- | --- |
| A1 | `benchmarks/results/phasex/record-compiler.json.gz` | one `StoredExecution` JSON record (`gcc -O2 -c unit2.c -o unit2.o`, contract `tracejit.compiler-runtime.v1`) | 1 record |
| A2 | `benchmarks/results/**/explain-*.txt` (15 files, see §6 command) | one execution explanation per file, carrying `executable hash`, `argv`, `cwd`, `RuntimeIdentity`, every `EnvironmentValue` and every input guard as `guard detail` lines | 15 dumps |
| B | `research/tj-q001/evidence/campaign/results.jsonl` | one case per line: `pre_decision_state`, `cached_workspace`, `written_paths`, per-label `cache_decision` | 111 cases |
| C | `research/p0/campaign/raw/{run-a,run-b,run-c,run-d}/results.jsonl` | same shape as B, earlier campaign | 4 × 111 cases |
| T | `benchmarks/results/final_stab_pr4/warm_hit_phase_breakdown.json` and `benchmarks/results/final_stab_pr3/mandate_s4/harness_etl/latest.json` | recorded hit-phase medians and recorded `baseline`/`cached` medians for `c-etl` | 1 + 1 |

A2 has no `contract` field and no output post-state. A1 has both but is a single record. This asymmetry
is a property of the corpus and is reported, not corrected.

**Availability statement.** This corpus is smaller than ideal: it is not a session of a pinned corpus,
and A1 has one record. Section 7 forbids extrapolating from it. If a count is empty only because a
group holds one record, that is reported as degenerate, with the group-size diagnostic.

## 3. Audit 1 — pairing rule (H1)

For each record, extract:

* `exe_hash` — A1: `identity.executable_hash`; A2: the `expected` array of the first `ExecutableHash`
  guard in `guard detail`.
* `argv` — A1: `identity.argv` decoded from the `{"Unix": [bytes]}` form; A2: the `command` header line,
  split on single spaces (an approximation, reported as such).
* `contract` — A1: `contract`; A2: the literal token `<unknown>` (the dump does not carry it).
* `guard_entries` — A1: each element of `guards` as canonical JSON (sorted keys); A2: each line of the
  `guard detail` block, trimmed, taken as one entry.

**Group key** = `(exe_hash, argv, contract)`.

**Demotable kinds** = `EnvironmentValue`, `WorkingDirectory`, `RuntimeIdentity`, `FilesystemContext`
(A2 spells the last one `filesystem statistics <path>`). Everything else is **fixed**.

**Pair rule.** Within one group, for every unordered pair of distinct records `(r, s)`:

1. `fixed(r)` and `fixed(s)` must be equal as multisets of canonical entries. If they differ, the pair
   is not an opportunity: the difference is one H1 would not convert.
2. `demotable(r)` and `demotable(s)` must differ. If they are equal too, the records are duplicates of
   the same reuse state and are not an opportunity.
3. The pair must differ in at least one demotable entry. This is implied by (1)+(2)+record inequality
   and is checked explicitly.

A pair that satisfies 1–3 is one **conversion opportunity**: a key-only miss that every guard would
have accepted. Pairs are unordered and counted once.

Records are used regardless of `classification`; the count is of pairs, not of reusable pairs, because
H1's population is a property of the records.

## 4. Audit 2 — case rule (H2)

Population: every case in B (primary) and C (cross-check) whose `runs.decision.raw.cache_decision`
equals `Reused`. Rationale: `pre_decision_state` is the workspace snapshot taken immediately before
that invocation, and `cached_workspace` is the post-hit state, so the pair is exactly "destination at
hit time" against "recorded post-state".

A case is **in the population** when `Reused` holds and its output-path set is not empty. Cases with no
recorded output file are excluded and counted separately (`empty_output_cases`).

**Output-path set** — B stores it directly as `written_paths`. C does not store the field, so for C the
set is *derived* from the two snapshots: every path whose entry in `cached_workspace` is absent from
`prestate`, or whose `(type, sha256, mode, uid, gid, atime_ns, mtime_ns)` differ between them. The same
derivation is run on B as a consistency check; the agreement count between derived and recorded
`written_paths` is reported, so the C population cannot be read as if it were measured the same way.

### Amendment 1 (made after the first run, before the reported run)

The first derivation above was circular and is withdrawn. It chose the output paths by comparing
`pre_decision_state` with `cached_workspace`, so a path that already matched could never enter the
population and `e` was forced to 0 by construction. The run that used it is not reported as a count.

The replacement derivation for C uses only the native oracle: the output-path set is every path whose
entry in `oracle_workspace` is absent from `prestate`, or whose
`(type, sha256, mode, uid, gid, atime_ns, mtime_ns)` differ between them, minus paths absent from
`cached_workspace`. These are the paths the command's own effects touch, independent of the cache
decision and of the post-hit state, so the comparison against `cached_workspace` stays independent.
B keeps its recorded `written_paths`; the oracle derivation is still computed for B and the agreement
count is reported.

**Match rule per output path** `p` in `written_paths`: `pre_decision_state[p]` exists,
`cached_workspace[p]` exists, and for every field in
`(type, sha256, mode, uid, gid, atime_ns, mtime_ns)` the two values are equal. A missing path is a
non-match. `ctime_ns` and `ino` are excluded because restore cannot be required to preserve them.

**Case matches** when every output path matches.
`e = cases_matching / cases_in_population`.

Sub-populations, both reported:

* `all` — every case in the population;
* `output-mutated` — the case's `mutation.files` list contains the path of a recorded output, or the
  case's `written_paths` names a path that the pre-state does not hold. This is the make-rebuild-like
  regime, where `e` must approach zero.

The `warm` run label is **not** used: the corpus stores one pre-decision snapshot per case, not one per
invocation, so comparing a `warm` hit against a pre-state that may predate an intervening re-execution
would measure the harness, not the destination.

### Amendment 2 (made after the first reported run, before the final run)

The 7-field match rule of §4 is retained and reported, but it is not a valid proxy for H2. In the
measured population, 81 of 95 cases fail it only on `atime_ns`, and the corpus itself records those
differences as measurement-induced (`observation.measurement_induced_atime_differences`). H2's own
obligations (B1 §5.7 E1–E3) require content equality, mode, owner and type equality, and treat
timestamps as something the elision re-applies with `utimensat`; they never require the destination's
access clock to match before the decision.

Three match rules are therefore computed on the same population and all three are reported:

| rule | fields | status |
| --- | --- | --- |
| `strict` | `type, sha256, mode, uid, gid, atime_ns, mtime_ns` | the §4 rule, kept as reported |
| `content_owner` | `type, sha256, mode, uid, gid` | the rule H2's E1–E3 actually impose |
| `content_only` | `type, sha256` | lower bound, ignores the metadata the restore sets |

`e` is reported for each rule. The §5 kill test is applied to `content_owner`, because that is the
condition under which an elision is sound; `strict` and `content_only` bracket it. This amendment can
only raise `e` relative to §4, so a kill under `content_owner` also kills under `strict`.

### Amendment 3 (made before the final run)

The amendment-1 derivation used all seven compared fields to decide which paths the native run
touched. That includes `atime_ns`, which a native run changes on every input it *reads*, so read-only
workloads entered the population with phantom outputs and inflated `e`. The primary run is withdrawn.

The derivation now uses `type, sha256, mode, uid, gid` only — a path counts as an output when the
native run created it or changed its type, content, mode or owner. Timestamps are excluded from the
derivation (they remain in the `strict` comparison). The consistency check against B's recorded
`written_paths` is re-run and reported for the final population.

## 5. Decision rules (fixed in advance)

* **H1 is killed** if the conversion-opportunity count is 0. That is the B1 §4.8 kill condition: if no
  two committed records differ only in guarded components, the hit population cannot grow this way.
* **H1 survives to a prototype gate** only if the count is ≥ 1 **and** the pairs sit on a workload whose
  recorded timings admit `p* = V/(M − R) < 1`. A count above zero on a workload where the hit already
  costs more than the direct run is reported as "population exists, economics refuse".
* **H2 is killed** if `e < 0.10` on **every** measured workload, and on the `output-mutated`
  sub-population. 0.10 is the break-even of B1 §5.3 (`h_d/(h+w+f)`, the 2.8 MB row). Under amendment 2
  the test is applied to the `content_owner` rule; the `strict` and `content_only` values are reported
  beside it.
* **H2 is not decidable** if the population is 0, or if every member is degenerate (fewer than 10
  cases, or a single workload whose `e` is explained by the harness rather than by the destination).
  A not-decidable verdict is a result; it is not replaced by a guess.
* A hypothesis may be killed and the kill recorded as corpus-limited. Both facts are stated.

## 6. Exact commands

```bash
# corpus inventory (must match §2 before anything else runs)
git ls-files | grep -E 'explain-.*\.txt$'
git ls-files benchmarks/results/phasex/record-compiler.json.gz

# audit 1 over A1 and A2
python3 research/tj-exp-001/audit1_key_equivalence.py \
  --records benchmarks/results/phasex/record-compiler.json.gz \
  --explain-dir benchmarks \
  --out research/tj-exp-001/audit1-counts.json

# audit 2 over B and C (B is primary, C is the cross-check)
python3 research/tj-exp-001/audit2_restore_elision.py \
  --corpus research/tj-q001/evidence/campaign/results.jsonl \
           research/p0/campaign/raw/run-a/results.jsonl \
           research/p0/campaign/raw/run-b/results.jsonl \
           research/p0/campaign/raw/run-c/results.jsonl \
           research/p0/campaign/raw/run-d/results.jsonl \
  --out research/tj-exp-001/audit2-counts.json

# recorded timings for the break-even inference
python3 research/tj-exp-001/break_even.py \
  --warm benchmarks/results/final_stab_pr4/warm_hit_phase_breakdown.json \
  --benchmark benchmarks/results/final_stab_pr3/mandate_s4/harness_etl/latest.json \
  --out research/tj-exp-001/break-even.json
```

All three scripts are read-only over committed files and write only under `research/tj-exp-001/`.

## 7. Reporting rules

* Every number in `research/tj-exp-001-reuse-audits.md` is copied from a file one of the commands above
  wrote in this session. No number is quoted from the B1 record.
* The counts always carry their corpus size, so a small denominator cannot be read as a strong result.
* No extrapolation to a live session, no "estimated" substitution for a missing population, no product
  change, no PR.
* The owner decides whether to merge. This protocol decides only the two verdicts in §5.
