# TJ-ADMIT-002: Cross-host confirmation fails

The cross-host confirmation failed: the single-host result of TJ-ADMIT-001 does not reproduce on
other hosts. This record keeps that negative result and the corrected arithmetic around it. No
product code, admission rule, threshold or guard changed, and no closed finding moved.

| item | value |
| --- | --- |
| Question | Does the adaptive admission rule's single-host result hold on other hosts that calibrate their own cost model, on workloads that were not used before? |
| Answer | **No. Criterion 1 fails on host-a and host-c; criterion 2 cannot be met on host-b; criterion 3 is met on the two valid hosts.** |
| Base | `main` `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3` |
| Branch | `research/tj-admit-002-cross-host` |
| Frozen protocol | `research/tj-admit-002/PROTOCOL.md`, blob `660b17d1f5f3b5de5e87b0e822e98ebc2789d720`, sha256 `2ffd3781f0b3677a0e44bfc6fb60ac2e53be7741a4cdd02008571a82c88bed0c` at the freeze commit |
| Freeze commit | `623f4e4172b18b4b2b7d0582c3509737ccd9478e` — protocol, `measure_host.py` and `analyze.py`, pushed before any measured run |
| Workflow commit | `8c2dc9bf25c31c0a2b7af4abc802fc6aec3354b2` — the commit that predates the first measured run |
| Analyser of this record | `cea3e608675efb8fc78291ee901374d8b2e6e0da`; every difference from the frozen analyser is in §8 |
| Product code | not modified |

## 1. What was measured, and where

Three hosts, the same frozen script at the same frozen source, the same generated inputs.

| role | host as read at run time | how it was reached |
| --- | --- | --- |
| host-a | AMD Ryzen 7 3800X, 2 vCPUs visible, kernel `7.0.0-38-generic`, 3 GiB RAM | this project's cloud workspace, release build of the frozen commit |
| host-b | INTEL(R) XEON(R) PLATINUM 8573C, 4 vCPUs, kernel `6.8.0-1073-azure` | GitHub runner `ubuntu-22.04`, run 49233704347, job 151463396979 |
| host-c | Intel(R) Xeon(R) 6975P-C, 4 vCPUs, kernel `7.0.0-1018-aws` | GitHub runner `ubuntu-24.04`, run 49233704347, job 151463396637 |

Each host computes its own ceilings from its own calibration rows. Nothing is copied between hosts.
Hosts b and c are shared CI machines, and the record does not call them quiet.

The holdout is fresh at the level of program and generated input. It is **not** fresh at the level of
workload family: `ho-gzip-1m5` is `/bin/gzip -6 -n -c` on new input, the same command line shape as
TJ-ADMIT-001's `mid-gzip`; `cal-gzip-2m` is the `-9` shape of `small-gzip`; `ho-writer-32m` and
`cal-writer-8m` repeat the writer program shape of `file-writer`; `ho-spin-250` and `cal-spin-150`
repeat the spin shape of `cpu-spin`. **The held-out element of this study is the host, not the
workload family.** The protocol's sentence that no command line appeared before was too strong; this
paragraph is the correction, and the protocol is not edited.

## 2. Cost terms per host (wall clock, process startup included)

Milliseconds. `D` is the median of the five direct invocations in a round, `C` the cold traced
invocation, `H` the median of the four reused invocations; brackets are the min and max of the three
round values. First five rows: holdout. Last four: calibration, exposed, never presented as a holdout.

### host-a

| workload | D ms | C ms | H ms |
| --- | --- | --- | --- |
| ho-spin-250 | 92.19 [82.78–105.31] | 215.64 [115.91–441.26] | 3.22 [2.96–5.73] |
| ho-digest-3m | 3.64 [3.61–4.65] | 41.18 [31.02–43.91] | 3.97 [3.85–7.88] |
| ho-copy-2m | 1.37 [1.24–4.04] | 49.42 [46.21–417.94] | 16.18 [14.49–19.19] |
| ho-gzip-1m5 | 11.36 [11.32–11.40] | 41.94 [40.66–51.15] | 7.30 [6.01–10.99] |
| ho-writer-32m | 16.58 [14.83–18.27] | 442.50 [199.05–491.32] | 77.03 [70.41–88.40] |
| cal-emit | 0.48 [0.43–0.67] | 35.83 [34.45–48.78] | 5.05 [2.63–8.19] |
| cal-spin-150 | 46.24 [42.51–57.92] | 142.69 [85.95–299.91] | 3.38 [2.94–4.25] |
| cal-gzip-2m | 28.78 [27.49–35.28] | 106.10 [82.24–1389.30] | 12.34 [9.11–13.20] |
| cal-writer-8m | 6.54 [6.10–6.56] | 133.61 [60.73–1590.15] | 53.37 [21.69–70.34] |

Local ceilings: hit 27.535 ms, premium 127.211 ms, hit minimum 3.188 ms.

### host-b

| workload | D ms | C ms | H ms |
| --- | --- | --- | --- |
| ho-spin-250 | 89.43 [89.36–89.64] | 105.15 [103.15–108.74] | 3.23 [3.07–3.28] |
| ho-digest-3m | 4.75 [4.45–4.96] | 21.10 [20.47–21.34] | 3.89 [3.64–4.16] |
| ho-copy-2m | 1.61 [1.54–1.63] | 31.89 [31.10–33.84] | 17.64 [17.61–18.22] |
| ho-gzip-1m5 | 11.57 [11.41–12.30] | 30.89 [30.19–31.93] | 5.90 [5.87–5.99] |
| ho-writer-32m | 28.59 [28.27–28.62] | 286.92 [268.29–307.84] | 95.06 [93.65–97.41] |
| cal-emit | 0.47 [0.46–0.49] | 13.64 [13.38–14.62] | 2.98 [2.97–3.19] |
| cal-spin-150 | 53.69 [52.97–53.90] | 69.37 [68.94–73.37] | 3.16 [3.06–3.28] |
| cal-gzip-2m | 34.45 [33.61–34.68] | 56.18 [55.93–57.41] | 6.81 [6.61–6.84] |
| cal-writer-8m | 11.94 [11.89–11.98] | 188.02 [82.58–232.91] | 35.45 [35.43–35.72] |

Local ceilings, all calibration rows included: hit 35.542 ms, premium 176.083 ms, minimum 3.073 ms.
Local ceilings without `cal-writer-8m`, which never reused (§5): **hit 6.663 ms, premium 21.747 ms,
minimum 3.073 ms.** The corrected ceilings are the ones the analysis uses.

### host-c

| workload | D ms | C ms | H ms |
| --- | --- | --- | --- |
| ho-spin-250 | 78.58 [78.47–78.62] | 88.09 [88.03–89.42] | 2.66 [2.61–2.70] |
| ho-digest-3m | 3.94 [3.91–4.03] | 16.08 [15.64–16.40] | 3.21 [3.12–3.22] |
| ho-copy-2m | 0.99 [0.99–1.05] | 15.85 [15.52–16.69] | 5.27 [4.91–5.35] |
| ho-gzip-1m5 | 8.94 [8.94–8.96] | 24.66 [23.94–25.08] | 5.04 [4.90–5.10] |
| ho-writer-32m | 14.26 [13.81–14.39] | 86.25 [65.96–90.34] | 25.05 [24.90–28.27] |
| cal-emit | 0.44 [0.44–0.45] | 8.85 [8.58–9.73] | 2.65 [2.57–2.90] |
| cal-spin-150 | 47.58 [47.44–47.81] | 57.36 [57.00–57.41] | 2.85 [2.67–2.99] |
| cal-gzip-2m | 29.32 [29.28–29.35] | 48.41 [48.11–51.14] | 6.11 [6.03–6.34] |
| cal-writer-8m | 5.96 [5.91–5.99] | 30.91 [26.55–34.67] | 9.99 [9.34–10.35] |

Local ceilings: hit 9.453 ms, premium 24.970 ms, minimum 2.686 ms.

The ceilings are the pooled per-row medians of all samples, the method of
`calibrate_host.py::ceilings`. The `H` column above is the median of three round medians, so the
largest `H` in a table need not equal the hit ceiling; the two agree on every decision when the
§2-style values are used instead.

## 3. The four policies, one aggregation

All four arms use the aggregation PROTOCOL §5 defines: per round, native = 5 D, always = C + 4 H, and
both adaptive arms run the rule on that round's D, C and H. A workload is the median of three rounds;
brackets are the min–max of the rounds. `current` is the rule with the constants shipped in the
product; `recalibrated` is the same rule with this host's own corrected ceilings. Rows where the rule
refuses every trace execute the same five direct runs as native, so they read **0.00 %** and are
**ties**, not wins.

### host-a

| workload | native | always | current | recalibrated | class | recalibrated vs native |
| --- | --- | --- | --- | --- | --- | --- |
| ho-spin-250 | 460.9 [413.9–526.5] | 227.5 [128.8–464.2] | 495.2 [230.9–695.3] | 495.2 [230.9–695.3] | loss | −7.42 % |
| ho-digest-3m | 18.2 [18.0–23.3] | 56.6 [46.9–75.4] | 18.2 [18.0–65.8] | 18.2 [18.0–23.3] | tie | 0.00 % |
| ho-copy-2m | 6.8 [6.2–20.2] | 123.0 [107.4–482.7] | 6.8 [6.2–20.2] | 6.8 [6.2–20.2] | tie | 0.00 % |
| ho-gzip-1m5 | 56.8 [56.6–57.0] | 75.2 [69.9–85.9] | 87.0 [81.9–91.4] | 56.8 [56.6–57.0] | tie | 0.00 % |
| ho-writer-32m | 82.9 [74.2–91.4] | 724.1 [507.2–844.9] | 557.4 [330.9–629.5] | 82.9 [74.2–330.9] | tie | 0.00 % |

**0 wins, 4 ties, 1 loss.** Correctness gate passed on every invocation.

### host-b

| workload | native | always | current | recalibrated | class | recalibrated vs native |
| --- | --- | --- | --- | --- | --- | --- |
| ho-spin-250 | 447.2 [446.8–448.2] | 117.4 [116.1–121.9] | 203.8 [202.5–207.9] | 203.8 [202.5–207.9] | win | +54.43 % |
| ho-digest-3m | 23.7 [22.3–24.8] | 36.0 [35.9–37.7] | 39.2 [37.7–40.1] | 23.7 [22.3–24.8] | tie | 0.00 % |
| ho-copy-2m | not measured | not measured | not measured | not measured | — | — |
| ho-gzip-1m5 | 57.8 [57.0–61.5] | 54.5 [54.2–55.4] | 72.5 [70.4–73.7] | 72.5 [70.4–73.7] | loss | −25.37 % |
| ho-writer-32m | not measured | not measured | not measured | not measured | — | — |

**1 win, 1 tie, 1 loss** on the 3 measured rows. The gzip loss is new here: it follows from the
corrected ceilings in §5, and the earlier report did not have it.

### host-c

| workload | native | always | current | recalibrated | class | recalibrated vs native |
| --- | --- | --- | --- | --- | --- | --- |
| ho-spin-250 | 392.9 [392.4–393.1] | 98.8 [98.5–100.1] | 174.8 [174.4–176.0] | 174.8 [174.4–176.0] | win | +55.52 % |
| ho-digest-3m | 19.7 [19.5–20.1] | 28.9 [28.1–29.3] | 19.7 [19.5–20.1] | 19.7 [19.5–20.1] | tie | 0.00 % |
| ho-copy-2m | 5.0 [4.9–5.2] | 36.9 [35.2–38.1] | 5.0 [4.9–5.2] | 5.0 [4.9–5.2] | tie | −0.02 % |
| ho-gzip-1m5 | 44.7 [44.7–44.8] | 44.8 [43.5–45.5] | 56.5 [55.7–57.0] | 56.5 [55.7–57.0] | loss | −26.49 % |
| ho-writer-32m | 71.3 [69.0–71.9] | 185.8 [179.0–190.5] | 153.9 [137.4–156.8] | 153.9 [137.4–156.8] | loss | −115.87 % |

**1 win, 2 ties, 2 losses.**

The measured `--admission adaptive` binary is kept as a diagnostic in its own wall-clock unit (round
sums, startup included), so it is not comparable to the four arms above: host-a 294.2 / 100.2 / 55.0 /
135.8 / 311.2 ms, host-b 216.7 / 59.6 / — / 104.5 / —, host-c 183.8 / 32.4 / 18.0 / 72.2 / 183.0 ms,
in holdout order.

## 4. The three frozen criteria, counted as frozen

| criterion (PROTOCOL §8) | host-a | host-b | host-c |
| --- | --- | --- | --- |
| 1. no loss on any holdout row | **fails** (`ho-spin-250` −7.42 %) | **fails** (`ho-gzip-1m5` −25.37 %) | **fails** (`ho-gzip-1m5` −26.49 %, `ho-writer-32m` −115.87 %) |
| 2. not worse than `current` on at least 4 of 5 | passes (5 of 5) | **fails** (3 of 5 rows; only 3 measured) | passes (5 of 5) |
| 3. same win / not-win direction on at least 4 of 5 | — | — | — |

Criterion 3 by the frozen definition (win against not-win, not the sign of a percentage):

* on the two valid hosts (host-a, host-c): **4 of 5** — `ho-copy-2m` (tie/tie), `ho-digest-3m`
  (tie/tie), `ho-gzip-1m5` (tie/loss) and `ho-writer-32m` (tie/loss) agree; `ho-spin-250`
  (loss/win) is the only disagreement. **Criterion 3 is met.**
* on the three hosts that measured every row (host-a, host-b, host-c): **2 of 3** — digest and gzip
  agree; spin does not. `ho-copy-2m` and `ho-writer-32m` cannot be counted, because host-b did not
  measure them.

**The verdict fails on criterion 1, on two of three hosts, and on criterion 2 on host-b.** It does not
fail on criterion 3. `analysis.json` records `"criterion_3_met_on_valid_hosts": true`,
`"hosts_meeting_frozen_criteria": []` and `"reproduces": false`.

An earlier version of this record said "0 of 5 workloads keep the same direction". That was the sign
of a percentage, which is not the frozen definition, and it is withdrawn.

## 5. host-b's calibration row, and both of its ceilings

On host-b, `cal-writer-8m` was `Ineligible` in **all 15 invocations of all three rounds**, with
`permission completeness: output paths {...out.bin} but recorded filesystem obligations {}`. Its `H`
of 35.45 ms is therefore a median of direct executions, not a hit cost, and it set host-b's 35.542 ms
hit ceiling.

| host-b ceilings | hit | premium | hit minimum |
| --- | ---: | ---: | ---: |
| with every calibration row (wrong for a hit ceiling) | 35.542 ms | 176.083 ms | 3.073 ms |
| without `cal-writer-8m` (used by this record) | **6.663 ms** | **21.747 ms** | 3.073 ms |

The hit ceiling falls by 81 %. A ceiling derived from a row that never reused is not a measured hit
ceiling, so the analysis excludes it and both values are printed. With the exclusion, host-b's
`ho-gzip-1m5` becomes a loss (−25.37 %) instead of a tie.

## 6. host-b cannot record an output-file workload

`ho-copy-2m` and `ho-writer-32m` were recorded `Unknown` on host-b in every round, so both rows are
not measured, and the frozen failure rule (§9) declares host-b's measurement invalid. It was not
re-run to obtain a better answer. This is the §16.4 capability boundary: a kernel-6.8 host cannot
record an output-file identity. Hosts a and c reused the same rows without trouble.

## 7. The `ho-spin-250` reading, corrected

The divergence is a cost difference. The trace costs 215.64 ms cold on host-a and 105.15 ms on
host-b for the same 250 ms of work, so the premium is 123.45 ms against 15.72 ms. On host-a the
recalibrated simulation fails its own repayment gate, abandons after the first hit, and pays direct
costs for the rest: **2 of 3 rounds** behave that way; the third round's premium is 10.6 ms, and it
admits and serves three hits.

This is a property of the **simulated** arm, not of the product. The measured `--admission adaptive`
binary serves `Skipped, Executed, Reused, Reused, Reused` in every round and is faster than native on
that row (294.2 ms against 460.9 ms, +36.2 %). An earlier sentence said the record "is abandoned after
one hit" without either qualification; it is withdrawn.

## 8. Differences between the analyser used and the frozen analyser

The protocol is not edited. These are deviations, stated with the commit that introduced each one.

1. **Frozen analyser, `623f4e4`** (blob `802b638953f848bec13264fc06e7b17193929900`): no not-measured
   exclusion, and `same_sign` taken from the sign of a percentage. Run on the three committed evidence
   files it produces a different file; the reviewer measured **217 diff lines** against the previously
   committed one. It records `same_sign_workloads: 1`, host-b `ho-copy-2m` at +0.59 % **as a
   measurement**, and host-b `ho-writer-32m` at **−226.48 %**, and its verdict is also
   `"reproduces": false`. I re-ran the frozen analyser at this head and reproduce those values
   exactly; the diff-line count is the reviewer's measurement, not mine.
2. **`da5dce0227f4081e78d0cfaae315f3eb665a5070`** added the not-measured exclusion and `--unit`.
   That changed the primary analysis after the run. The `analysis.json` committed at `deacbb1` is that
   analyser's output, not the frozen analyser's; the change was not disclosed in A1 until now. The
   gate is more faithful to PROTOCOL §9 than the frozen code, but it is still a post-run change, and
   it is recorded as one.
3. **`cea3e608675efb8fc78291ee901374d8b2e6e0da`** made the four arms use one aggregation, excluded
   non-reused calibration rows from the ceilings, counted criterion 3 by win against not-win, and added
   the borrowed-hit-minimum sensitivity below. The counts in the previous version of this report are
   withdrawn and replaced by §3 and §4.
4. **Borrowed hit minimum, a direct contradiction of the frozen text.** PROTOCOL §4 says
   `1,100,000 ns`; the shipped rule in `admission_rule.py` has `919,000 ns`, and the runs used 919,000.
   Both values are recorded. Substituting 1,100,000 ns in the committed analyser changes **no host-a
   decision**: the only rows a hit minimum can gate are those with no measured hit and a direct cost
   below it, and host-a's direct costs are 1.24–4.04 ms (`ho-copy-2m`) and 14.8–18.3 ms
   (`ho-writer-32m`) per round, above both values. The review reports two host-a decisions changing
   under 1,100,000 ns; I could not reproduce that with the committed analyser, and the full per-row
   decision list under both values is in `analysis.json::borrowed_hit_min_sensitivity`.
5. **Host-b's ceilings** were computed from every calibration row, including the `Ineligible`
   `cal-writer-8m`. Corrected in `cea3e60`; both values are in §5.
6. **The workflow does not pin the measured commit.** It is `on: workflow_dispatch` only and takes
   whatever ref is dispatched. The measured commit is recorded in each evidence file's `git_commit`
   field (`8c2dc9b`), not enforced by the workflow.

## 9. A1, exploratory only

Recorded as amendment A1 in `PROTOCOL.md` §11, after the primary result was seen: the same comparison
in the product's own unit (child runtime, startup excluded), `evidence/analysis-runtime.json`. In that
unit host-a is 1 win / 0 losses, host-b 1 win / 0 losses, host-c 1 win / 1 loss
(`ho-writer-32m` −55.12 %); criterion 3 is met on the valid hosts (5 of 5); criterion 1 fails on
host-c; `"reproduces": false`. A1 does not rescue the verdict and is not the primary analysis.

## 10. What was not measured, and what could not be

* host-b's two output-file rows, for the reason in §6. Not replaced, not estimated.
* A quiet measurement of host-a. It is a 2-vCPU shared VM; its `cal-gzip-2m` cold cost moved from
  82.24 ms to 1,389.30 ms across rounds, and that single round sets its 127.211 ms premium ceiling.
* Any run on a kernel below 6.8. Three hosts, two kernels.
* The real product with the recalibrated constants compiled in; that is a product change.
* Per-identity measured costs inside a long session. Every session here is five invocations.
* Any statistical interval beyond the range of three rounds. Nothing claims one.
* The CI run and its artefacts cannot be checked from the repository: the evidence JSONs are the only
  record and carry no timestamp. host-a's binary (`8cfcc910…`) cannot be rebuilt and checked here.

## 11. Reproduction

The committed analysis is produced by the analyser at `cea3e608675efb8fc78291ee901374d8b2e6e0da`,
not by the frozen analyser (§8). Run:

```bash
git checkout cea3e608675efb8fc78291ee901374d8b2e6e0da
python3 research/tj-admit-002/analyze.py \
    research/tj-admit-002/evidence/host-a.json \
    research/tj-admit-002/evidence/host-b.json \
    research/tj-admit-002/evidence/host-c.json
python3 research/tj-admit-002/analyze.py \
    research/tj-admit-002/evidence/host-a.json \
    research/tj-admit-002/evidence/host-b.json \
    research/tj-admit-002/evidence/host-c.json \
    --unit runtime --out research/tj-admit-002/evidence/analysis-runtime.json
```

That reproduces `analysis.json` (sha256 `7941006c74b3a9c989e6574e381be88b3cb2b99d4eb32d64d3999ca57816efa3`)
and `analysis-runtime.json` (sha256 `17fb2dac27b678dfb82626170873d130882fafa11b21183ad581bc452a683ce8`).
The frozen analyser at `623f4e4` **cannot** reproduce either file; its output is recorded in §8.1.
`measure_host.py` at `8c2dc9b` produced the three host files, and `evidence/*.json` carry no
timestamps; the `git_commit` field in each is the only link to that run.
