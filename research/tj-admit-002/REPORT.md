# TJ-ADMIT-002 — cross-host confirmation of the adaptive admission rule

Status: research record, draft for review. This record is the result of one frozen protocol, three
hosts and one holdout set. It does **not** merge: merging needs an independent review of this exact
head, then the consultant, then the owner.

| item | value |
| --- | --- |
| Question | Does the adaptive admission rule's single-host result hold on other hosts that calibrate their own cost model, on workloads that were not used before? |
| Base | `main` `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3`, PR #94's merge commit |
| Branch | `research/tj-admit-002-cross-host` |
| Frozen protocol | `research/tj-admit-002/PROTOCOL.md`, blob `660b17d1f5f3b5de5e87b0e822e98ebc2789d720`, sha256 `2ffd3781f0b3677a0e44bfc6fb60ac2e53be7741a4cdd02008571a82c88bed0c` at the freeze commit. The file now carries amendment A1 in §11 and hashes to `341dddf3131bf4dd4da9fc207bd7cde3b1e2301f5693e951757d436d3e0fcead`; no frozen value changed |
| Freeze commit | `623f4e4172b18b4b2b7d0582c3509737ccd9478e` — protocol, `measure_host.py` and `analyze.py`, pushed before any measured run |
| Workflow commit | `8c2dc9bf25c31c0a2b7af4abc802fc6aec3354b2` — the commit that predates the first measured run |
| Product code | not modified. No admission rule, threshold, guard, classifier or default changed |
| Verdict | **the single-host result does not reproduce across hosts.** Kept as measured |

## 1. What was measured, and where

Three hosts, the same frozen script at the same frozen source, the same generated inputs.

| role | host as read at run time | how it was reached |
| --- | --- | --- |
| host-a | AMD Ryzen 7 3800X, 2 vCPUs visible, kernel `7.0.0-38-generic`, 3 GiB RAM | this project's cloud workspace, `target/release/tracejit` built from the frozen commit |
| host-b | INTEL(R) XEON(R) PLATINUM 8573C, 4 vCPUs, kernel `6.8.0-1073-azure` | GitHub-hosted runner `ubuntu-22.04`, workflow run 49233704347, job 151463396979 |
| host-c | Intel(R) Xeon(R) 6975P-C, 4 vCPUs, kernel `7.0.0-1018-aws` | GitHub-hosted runner `ubuntu-24.04`, workflow run 49233704347, job 151463396637 |

Each host computed its own cost ceilings from its own calibration rows. Nothing was copied between
hosts. The evidence files are `evidence/host-a.json`, `evidence/host-b.json` and
`evidence/host-c.json`; each holds every raw per-invocation sample, the CPU model, the kernel and the
sha256 of the binary that produced it.

Hosts b and c are shared CI machines. Their samples are much tighter than host-a's, but they are not
a quiet laboratory, and the record does not call them one.

## 2. Cost terms per host (wall clock, process startup included)

One row per workload, milliseconds. `D` is the median of the five direct invocations in a round, `C`
the cold traced invocation, `H` the median of the four reused invocations; the bracketed interval is
the minimum and maximum of the three round values. The first five rows are the holdout set; the last
four are the calibration set, which is exposed and is never presented as a holdout.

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

Local ceilings from these rows: hit 27.535 ms, premium 127.211 ms, hit minimum 3.188 ms. The premium
is dominated by one noisy round: `cal-gzip-2m`'s cold invocation read 1,389.30 ms once.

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

Local ceilings: hit 35.542 ms, premium 176.083 ms, hit minimum 3.073 ms. The `C` and `H` columns of
the two output-file rows are values from invocations that did **not** reuse; see §5.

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

Local ceilings: hit 9.453 ms, premium 24.970 ms, hit minimum 2.686 ms.

## 3. The four policies, per host (frozen wall-clock comparison)

Totals are the sum of five invocations, median of three rounds, interval min–max of the rounds.
The last column is the recalibrated arm's saving against native, from the medians.
`current` is the rule with the constants shipped in the product (hit 35.606 ms, premium 29.560 ms,
minimum 0.919 ms, measured on the TJ-ADMIT-001 host); `recalibrated` is the same rule with this
host's own ceilings.

### host-a

| workload | native | always-admit | current | recalibrated | recalibrated vs native |
| --- | --- | --- | --- | --- | --- |
| ho-spin-250 | 491.7 [429.7–515.9] | 235.6 [136.1–474.7] | 495.2 [230.9–695.3] | 495.2 [230.9–695.3] | −0.7 % |
| ho-digest-3m | 19.9 [18.4–23.4] | 65.4 [53.3–86.4] | 18.2 [18.0–65.8] | 18.2 [18.0–23.3] | +8.6 % |
| ho-copy-2m | 10.1 [9.9–23.6] | 122.9 [116.0–482.0] | 6.8 [6.2–20.2] | 6.8 [6.2–20.2] | +32.1 % |
| ho-gzip-1m5 | 56.3 [55.6–57.2] | 86.6 [79.8–87.8] | 87.0 [81.9–91.4] | 56.8 [56.6–57.0] | −0.8 % |
| ho-writer-32m | 95.9 [85.1–171.3] | 736.3 [499.8–858.5] | 557.4 [330.9–629.5] | 82.9 [74.2–330.9] | +13.6 % |

Verdicts: 3 wins, 0 losses, 5 of 5 not worse than current. Correctness gate passed.

### host-b

| workload | native | always-admit | current | recalibrated | recalibrated vs native |
| --- | --- | --- | --- | --- | --- |
| ho-spin-250 | 446.1 [445.8–447.3] | 122.7 [119.6–125.1] | 203.8 [202.5–207.9] | 203.8 [202.5–207.9] | +54.3 % |
| ho-digest-3m | 23.6 [22.4–24.1] | 39.2 [39.0–40.9] | 39.2 [37.7–40.1] | 23.7 [22.3–24.8] | −0.6 % |
| ho-copy-2m | not measured | not measured | not measured | not measured | — |
| ho-gzip-1m5 | 58.6 [58.4–61.0] | 58.3 [56.6–58.6] | 72.5 [70.4–73.7] | 57.8 [57.0–61.5] | +1.4 % |
| ho-writer-32m | not measured | not measured | not measured | not measured | — |

3 holdout rows measured, 2 not measured. 1 win, 0 losses, 3 of 3 not worse than current.

### host-c

| workload | native | always-admit | current | recalibrated | recalibrated vs native |
| --- | --- | --- | --- | --- | --- |
| ho-spin-250 | 393.1 [392.5–393.1] | 100.9 [100.2–102.1] | 174.8 [174.4–176.0] | 174.8 [174.4–176.0] | +55.5 % |
| ho-digest-3m | 20.0 [19.9–20.4] | 30.6 [29.6–31.0] | 19.7 [19.5–20.1] | 19.7 [19.5–20.1] | +1.2 % |
| ho-copy-2m | 5.3 [5.2–5.4] | 39.3 [37.6–40.5] | 5.0 [4.9–5.2] | 5.0 [4.9–5.2] | +5.8 % |
| ho-gzip-1m5 | 44.8 [44.7–44.9] | 47.3 [45.7–48.0] | 56.5 [55.7–57.0] | 56.5 [55.7–57.0] | −26.3 % |
| ho-writer-32m | 71.1 [68.9–72.1] | 193.7 [181.2–198.8] | 153.9 [137.4–156.8] | 153.9 [137.4–156.8] | −116.4 % |

Verdicts: 2 wins, 2 losses, 5 of 5 not worse than current.

The measured `--admission adaptive` binary, same unit (wall, startup included), so it is context and
not one of the four arms: host-a 294.2 / 100.2 / 55.0 / 135.8 / 311.2 ms; host-b 216.7 / 59.6 / — /
104.5 / —; host-c 183.8 / 32.4 / 18.0 / 72.2 / 183.0 ms, in holdout order.

## 4. Across hosts

Direction of the recalibrated arm against native, from §3. `same` means the sign agrees on every
host that measured the row.

| workload | host-a | host-b | host-c | same direction |
| --- | --- | --- | --- | --- |
| ho-spin-250 | −0.7 % | +54.3 % | +55.5 % | no |
| ho-digest-3m | +8.6 % | −0.6 % | +1.2 % | no |
| ho-copy-2m | +32.1 % | not measured | +5.8 % | no |
| ho-gzip-1m5 | −0.8 % | +1.4 % | −26.3 % | no |
| ho-writer-32m | +13.6 % | not measured | −116.4 % | no |

The intervals behind these percentages are in §3; no percentage interval is computed, because three
rounds do not support one.

**The frozen criteria (§8) are not met.**

* host-a meets all three; host-b measures only 3 of 5 holdout rows and one of those is inside its
  ±5 % band, so the frozen 4-of-5 comparison cannot be made; host-c fails criterion 1 with two
  losses, `ho-gzip-1m5` at −26.3 % and `ho-writer-32m` at −116.4 %.
* 0 of 5 workloads keep the same direction on all hosts. The requirement was 4 of 5.

So `evidence/analysis.json` records `"reproduces": false`, and this record keeps that answer. The
single-host result of TJ-ADMIT-001 does not transfer as measured.

The divergence is a cost difference, not a contradiction in the rule. On `ho-spin-250` the traced
run costs 215.64 ms cold on host-a and 105.15 ms on host-b for the same 250 ms of work, and the
measured premium is 123.45 ms against 15.72 ms. On host-a the one-shot trace therefore fails its own
repayment gate, the rule abandons the record after the first hit, and the four near-free reuses
hosts b and c serve are never served. The same workload that a quiet host wins by 55 % is a 0.7 %
loss on host-a. That is a finding about calibrating and running a rule on a noisy machine, and it is
kept. The 1,389.30 ms `cal-gzip-2m` round that sets host-a's 127.211 ms premium ceiling is a separate
noise symptom; it is not what decides this row.

## 5. Host-b cannot reuse an output-file workload at all

On host-b, `ho-copy-2m` and `ho-writer-32m` were recorded `Unknown` in every round, with the reason
`permission completeness: output paths {...out.bin} but recorded filesystem obligations {}`. No
traced invocation reused, so the harness reports both rows as not measured, and the frozen failure
rule (§9) declares host-b's measurement invalid. It was not re-run to obtain a better answer.

This is the same capability boundary TJ-ADMIT-001 §16.4 names: a host that cannot answer the
mount-id question cannot record an output-file identity, and therefore cannot serve one. On host-b
that is not a test-gate artefact; the product itself refuses the record. Hosts a and c, on kernels
7.0, reused the same rows without trouble.

## 6. Post-hoc secondary check, in the product's own unit

Recorded as amendment A1 in `PROTOCOL.md` §11, after the primary result was seen. The rule's gates
are defined on the child runtime the cache stores, which excludes process startup. In that unit the
four arms are: native 5 D, always C + 4 H, and the two simulations. Medians with round intervals,
holdout rows:

| host | ho-spin-250 | ho-digest-3m | ho-copy-2m | ho-gzip-1m5 | ho-writer-32m |
| --- | --- | --- | --- | --- | --- |
| host-a recalibrated | 209.5 [162.5–211.8] | 24.9 [23.6–27.4] | 17.1 [14.5–21.0] | 48.8 [47.4–58.3] | 74.3 [70.3–158.0] |
| host-a native | 550.1 [390.3–585.8] | 24.9 [23.6–27.4] | 17.1 [14.5–21.0] | 48.8 [47.4–58.3] | 74.3 [70.3–98.0] |
| host-b recalibrated | 185.4 [185.2–186.4] | 22.9 [22.8–23.1] | not measured | 57.4 [56.3–57.6] | not measured |
| host-b native | 444.8 [442.7–449.9] | 22.9 [22.8–23.1] | not measured | 57.4 [56.3–57.6] | not measured |
| host-c recalibrated | 162.9 [162.5–163.1] | 20.5 [20.4–20.6] | 5.7 [5.7–6.0] | 44.7 [44.6–45.1] | 107.9 [90.0–108.7] |
| host-c native | 391.7 [391.5–391.8] | 20.5 [20.4–20.6] | 5.7 [5.7–6.0] | 45.0 [44.9–45.3] | 69.6 [68.7–70.3] |

In this unit every host wins one row and ties the rest, except host-c's `ho-writer-32m`, where the
recalibrated arm admits a trace on a 14 ms direct run and loses 55.1 %. The frozen verdict still
stands: `analysis-runtime.json` also records `"reproduces": false`, with 2 of 5 rows agreeing in
direction. The unit change removes most of the wall-clock divergence; it does not make the result
reproduce.

## 7. What was not measured, and what could not be

* host-b's two output-file rows, for the reason in §5. They are not replaced and not estimated.
* A quieter measurement of host-a. It is a 2-vCPU shared VM; its `cal-gzip-2m` cold cost moved from
  82 ms to 1,389 ms across rounds, and that single round sets its premium ceiling.
* Any run on a kernel below 6.8 or on a machine with the mount-id capability absent but a writable
  cache. The three hosts cover only two kernels.
* The real product with the recalibrated constants compiled in. That is a product change, which this
  task forbids; the recalibrated arm is the frozen rule applied to measured costs.
* Per-identity measured costs inside a long session. Every session here is five invocations.
* A statistical interval beyond the range of three rounds. Nothing in this record claims one.

## 8. Reproduction

```bash
git checkout 8c2dc9bf25c31c0a2b7af4abc802fc6aec3354b2
cargo build --locked --release --bin tracejit
python3 research/tj-admit-002/measure_host.py --role host-a --out /tmp/host-a.json
python3 research/tj-admit-002/analyze.py /tmp/host-a.json /tmp/host-b.json /tmp/host-c.json
python3 research/tj-admit-002/analyze.py /tmp/host-a.json /tmp/host-b.json /tmp/host-c.json \
    --unit runtime --out /tmp/analysis-runtime.json
```

host-b and host-c are produced by `.github/workflows/tj-admit-002.yml` on run 49233704347 and
downloaded as artifacts `tj-admit-002-host-b-49233704347` and `tj-admit-002-host-c-49233704347`.

Evidence sha256 (what this record was written from):

| file | sha256 |
| --- | --- |
| `evidence/host-a.json` | `205dea6de13f3a48d8f0383b4d98a8018fff018eb37402ad873b3828e3b5bd63` |
| `evidence/host-b.json` | `79c5f4e614911861b80d3683b873d4086a96bca996ab2c030c4c8a9901a31ee4` |
| `evidence/host-c.json` | `16d17c0351e6fff12b20d96d13238fdd7d623437d47146353c1676b322bbc068` |
| `evidence/analysis.json` | `4c414ff12fd4001add007c07a54d3d7b8d8485e89a10dd191080756223b6da5e` |
| `evidence/analysis-runtime.json` | `e611251a28a342b80380d005031ccc70854f013d9dcbb7e6d0c04896124e6966` |

## 9. What holds

* The rule's gates were applied unchanged, in two units, and no threshold, guard or default moved.
* The correctness gate compared stdout bytes, stderr bytes, exit status and every declared output
  file (content, mode, size) against native on every invocation. host-a and host-c passed every
  comparison. host-b's 18 recorded failures are all "not reusable", not wrong bytes.
* One host of three reproduces the single-host result. That is the answer, and it is a negative one.
