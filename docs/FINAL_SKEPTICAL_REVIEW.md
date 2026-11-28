# Final skeptical review of the manuscript

Reviewer stance: hostile. The question is not whether the paper is interesting but whether a
reader who assumes every claim is false can find one it cannot support. This review was written
after compiling `paper/main.pdf` and inspecting all 15 rendered pages, and after checking every
table against the generator that produced it and every citation against its primary source.

Not peer-reviewed, not submitted. Nothing here is a claim of acceptance.

## 1. Claim-by-claim verdicts

| claim in the manuscript | evidence | verdict |
| --- | --- | --- |
| 5.22× and 80.8 % less cumulative time for a 25-invocation `bzip2` session, cold cache | `benchmarks/results/phaseae/economics.json`, recomputed by `build_tables.py` (`check_headline`), identical rows in the competitive and session tables | supported; the ratio is native/session, the percentage is `1 − tj/native` |
| both Firebuild versions decline to reuse `bzip2 -9 -k` | same evidence, `hits = 0` for both arms; Phase AE/Firebuild reports | supported, with the scope "0.8.2 and 0.8.6.2, default and tuned, this host" |
| Firebuild is faster on `gzip -k`, tuned `sed`, hash-only work | competitive table rows (254.7/561.4/217.8 ms) | supported; the paper says so explicitly rather than hiding it |
| `ccache` is far faster than either on compilation | Phase AE comparison (4.54 ms vs 65.18 ms for one cached object) | supported; ccache's advantage is stated as a limitation of the niche |
| native eligibility 2/49 (4.1 %), 12/49 and 19/49 under the two contracts, 28/162 reused rows, 0 incorrect | census aggregate, reconciled by the table tests and `validate.py` | supported; the denominators differ by tier and the paper says "per cell, never summed" |
| `PROVEN` means seccomp + Landlock installed | policy tests, `enforce` lifecycle, doctor JSON | supported *as a label definition*; the paper never calls it an equivalence proof |
| full enforcement lifecycle for read-only commands on a capable host | `phaseaf/enforcement_lifecycle.json` (11 assertions, reproduced in AF1) | supported for the named arms; producer arm stays UNKNOWN, as reported |
| verified replay costs tens to hundreds of ms at 100 MiB | `phaseae/verified_replay.json`, serial cost model | supported as a *model*, explicitly not a lower bound |
| the validation-to-restore race can serve stale bytes | `phaseae/toctou_race.json` with a retained counterexample | supported; it is the paper's most important negative result |
| restored timestamps can make a downstream `make` skip work | `phaseac/stale_archive.json`, 2/4 projects | supported as a reproduced limitation, not a general law |
| no independent external reproduction | absence of a third-party operator | supported by honest absence; CI is described as portability evidence, not reproduction |

No numeric claim in the manuscript is hand-transcribed: every table is generated from committed
JSON, and `build_tables.py --check` fails when a document's headline disagrees with the rows.

## 2. PDF and table audit

| check | result |
| --- | --- |
| undefined citations / references | none (`??` absent in extracted text; `main.log` has no undefined-reference warning) |
| missing tables | one was found and fixed: `tab:break_even` was referenced but never included. All eight labels now resolve with page numbers |
| overfull boxes | zero after the generator and prose fixes (previously up to 613 pt, i.e. tables off the page) |
| tables off the page margin | none; wide numeric tables scale only when wider than the line, and the competition table wraps its workload column instead of shrinking to ~4 pt |
| mathematics | notation is limited to ratios, percentages and break-even ceilings; definitions appear where used |
| author information | "TraceJIT project", a research preprint, version `0.3.0-alpha.1`; no invented affiliation |
| terminology | `native`, `controlled contract`, `GUARDED`, `PROVEN`, `eligibility`, `reuse` are used consistently; eligibility is never conflated with reuse |
| novelty claims | the paper states the contribution is measurement and contract discipline, not a new caching primitive |
| limitations | an entire section, including low eligibility, the race, the timestamp effect, producer enforcement and the missing independent reproduction |
| two underfull lines | cosmetic loose spacing in the artifact-availability list; not overflow |

## 3. Bibliography verification

Every `\cite` key resolves to one of these 12 entries. Each was checked against its primary
source in this phase; two entries were wrong and are corrected.

| key | verified source | result |
| --- | --- | --- |
| `firebuild` | github.com/firebuild/firebuild releases; Ubuntu `firebuild 0.8.2-1` package, maintainer Balint Reczey | **corrected** author (was "Ákos Dudás"); versions 0.8.2 and 0.8.6.2 verified to exist |
| `ccache` | ccache.dev news/release notes: 4.10.2 released 2024-07-22 | version verified; authors corrected to Tridgell and Rosdahl and contributors |
| `sccache` | github.com/mozilla/sccache | verified |
| `nixos` | Dolstra, Löh, Pierron, ICFP 2008, pp. 367–378, DOI 10.1145/1411204.1411255 | verified |
| `vesta` | SRC Research Report 168, 9 March 2001, Heydon, Levin, Mann, Yu | **corrected** (was TN 1998-006, wrong author list and number) |
| `bazel` | Muschko, *Bazel: Up and Running*, O'Reilly, 2020 | verified |
| `rr` | O'Callahan et al., USENIX ATC 2017 | verified |
| `blake3` | IACR ePrint 2020/054 | verified |
| `lamport` | *Specifying Systems*, Addison-Wesley, 2002 | verified |
| `landlock`, `seccomp`, `ptrace` | Linux kernel documentation / man-pages | verified as documentation references, not papers |
| `reproduciblebuilds` | reproducible-builds.org | verified |

`gzip` and `bzip2` entries remain in `refs.bib` for provenance but are not cited; they do not
appear in the printed bibliography.

## 4. What a hostile reviewer will still say, and whether it is answerable

1. **"One host, one operator."** True and stated. Answering it needs a second operator, which
   the project cannot manufacture.
2. **"The niche is narrow."** True; that is the paper's thesis. The census (2/49) and the
   contract tiers quantify it rather than hide it.
3. **"The race is disqualifying."** It is an operating assumption, stated in the abstract,
   the correctness section and the limitations. The alternative — claiming atomicity — would be
   false.
4. **"`PROVEN` is a misleading name."** The name is fixed by API compatibility; the paper and
   the public docs define it as "policy installed", and the hit path now prints the class so a
   reader can see which record was reused.
5. **"Firebuild/ccache comparisons are stale or config-dependent."** They are pinned by version
   and configuration, and the paper says Firebuild wins on several workloads. A re-measurement
   on this host was not possible (neither tool is installed); that is recorded as a limitation.
6. **"No independent reproduction."** Recorded as a gap the authors cannot close. The
   reproduction package is executable and CI-hosted runs are labelled as portability evidence.

## 5. Submission readiness

Ready as an **arXiv-style preprint / research artifact report**, with the corrections above and
with the caveats stated in the paper. Not ready for a venue that requires independent
reproduction or a second-host performance study, and not ready to claim peer review. The
strongest submission framing is a measurement-and-negative-results paper about conservative
automatic reuse, not a systems-performance paper about being faster than Firebuild.
