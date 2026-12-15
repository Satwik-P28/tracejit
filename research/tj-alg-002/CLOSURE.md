# TJ-ALG-002 — closure record

Final disposition: **KILLED_AT_DESIGN_GATE_MECHANISM_NOT_SEPARABLE**.

Status: closed at the design gate. Closed without execution. The consultant, speaking for the
owner, ruled the pilot killed. No workload, benchmark, pilot, trace, build, engine change,
dependency installation or timing was run. Spend was zero. No merge was done.

The mechanism-specific acceleration claim is **unsupported, not experimentally disproved**. The
pilot did not run, so this record does not say the proposed child-stage mechanism is wrong or
would fail. It says no defensible test of its claimed economic advantage over ordinary
child-stage memoisation was produced before the design gate.

---

## 1. Ruling and reason

The consultant found that two independent reviews identified the same fundamental attribution
problem: the experiment cannot separate the proposed mechanism's economic advantage from
ordinary child-stage memoisation. Option B — narrowing the claim to automatic discovery and
correctness only — would test correctness against an intentionally incomplete cache key rather
than against a competent dependency-aware cache. The owner therefore killed the pilot at the
design gate and rejected both the economic-superiority claim and that reformulation.

Both rejected designs and both attribution failures remain in the repository unchanged. No third
design and no reformulated safety experiment are authorised or recorded here.

---

## 2. Independent reviews and the attribution failure each found

### First independent review

- Record: `research/tj-alg-002/REVIEW.md` on branch `review/tj-alg-002`, head
  `084ddfab232c0620104d45e5c57f5971aa127cc3`, draft PR #117.
- Reviewed author design: branch `research/tj-alg-002`, head
  `9096ac49cfb47c26f6a9d648bf15f1b2d52ae1fa`, draft PR #116.
- Verdict: **NOT SUPPORTED**.
- Attribution failure: in the timed sessions the candidate and the handwritten explicit stage
  cache showed the same logical reuse pattern: cold miss, warm hits, one invalidation miss and
  warm recovery. The hidden-input probes were non-timed and outside the handwritten baseline's
  declared contract. A candidate win could therefore be explained by ordinary child-stage caching
  plus implementation overhead (including a shell/`sha256sum` baseline against in-process
  BLAKE3), not by TraceJIT's observation-derived mechanism. The timed economic benefit was not
  attributable to the proposed mechanism.

### Second independent review

- Record: `research/tj-alg-002/REVIEW-2.md` on branch `review/tj-alg-002-r2`, head
  `73837753ea79cea94481f32698777e2852103072`, draft PR #118.
- Reviewed author repair: branch `research/tj-alg-002`, head
  `2800805287f618077ea27cf3c78b321f78497801`, draft PR #116.
- Verdict: **NOT SUPPORTED**.
- Attribution failure: the repaired design moved a hidden-input state into timed invocation 6
  and disqualified the matched explicit-key cache from strongest-baseline selection on
  compilation and transformation because that key was deliberately incomplete. On those two
  workloads the candidate could then win against native or whole-command execution simply by
  ordinary child-stage memoisation plus engine overhead. The hidden state tested against an
  intentionally incomplete cache key, not against a competent dependency-aware cache whose key
  includes `hidden_config.h` and `transform.rule`. The same fundamental attribution gap remained:
  observation-derived reuse was not shown to beat a correct conventional cache by 20 %. Option B
  was rejected for the reason stated in §1.

---

## 3. Execution and spend

Closed without execution.

- No workload was run.
- No benchmark, pilot or timing measurement was run.
- No build, trace or input materialisation was run.
- No engine change, production code change or dependency installation was made.
- No paid compute or paid API was used.
- Spend was zero.
- Nothing was merged. Draft PR #116 stays a draft.

---

## 4. Preservation

- **Earlier screening and diagnostic stay unchanged.** Branch `research/tj-alg-001`, head
  `194e12597893a46509c8b225b1817db63d966dc6` (PR #115), with `research/tj-alg-001/SCREEN.md` and
  `research/tj-alg-001/DIAGNOSTIC.md`, remains as it is. TJ-ALG-001 is preserved as a bounded
  positive economic diagnostic for conventional child-stage reuse, not as evidence of
  TraceJIT-specific acceleration.
- **Both rejected designs remain in repository history unchanged.** Author design heads
  `9096ac49cfb47c26f6a9d648bf15f1b2d52ae1fa` and
  `2800805287f618077ea27cf3c78b321f78497801` on branch `research/tj-alg-002` and draft PR #116
  remain.
- **Both attribution-failure records remain unchanged.** First review branch
  `review/tj-alg-002` at `084ddfab232c0620104d45e5c57f5971aa127cc3` (PR #117) and second review
  branch `review/tj-alg-002-r2` at `73837753ea79cea94481f32698777e2852103072` (PR #118) remain.
- No file, branch, record or review was deleted, rewritten or merged.
- This closure adds `research/tj-alg-002/CLOSURE.md` and one pointer line each to
  `PROTOCOL.md` and `FEASIBILITY.md`.

---

## 5. Reopening condition

A defensible mechanism-specific hypothesis, a correctness-equivalent established comparator and
a qualifying execution host must all exist. Until all three exist, TJ-ALG-002 stays killed at the
design gate. No third design and no reformulated safety experiment are authorised by this
closure.
