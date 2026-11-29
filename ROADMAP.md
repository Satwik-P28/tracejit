# Roadmap

V1 is whole-command reuse on Linux x86_64. The items below are not implemented. None of them is implied by the current CLI.

Final adversarial verified subset is summarized in [docs/final/FINAL_ANSWER.md](docs/final/FINAL_ANSWER.md). Short-command losses and low native census eligibility are retained on purpose.

## Next, and small enough to review

These are the concrete gaps already visible in this repository. Labels a maintainer can apply later are noted in [docs/launch/PROPOSED_ISSUES.md](docs/launch/PROPOSED_ISSUES.md). They are not open GitHub issues until someone creates them.

- Focused dependency bump for `libsqlite3-sys` / rusqlite addressing RUSTSEC-2026-0459 (deferred from TRA-28 audit).
- Model high-frequency census refusals (randomness/clock) only with minimal semantics + oracle + chaos — never silent admits.
- Complete-event proof obligation before any selective seccomp-BPF tracing experiment ([docs/final/P1_TRACING_ARCHITECTURE.md](docs/final/P1_TRACING_ARCHITECTURE.md)).
- vDSO `clock_gettime`, `gettimeofday`, and `time` are redirected to syscalls before the program runs. Other vDSO helpers, including the signal trampoline, are left in place.

## Deliberately later

- Partial-subgraph reuse.
- eBPF as a second tracer. It needs its own story for lost events before it can be compared with ptrace.
- A warm process that skips startup. The published hit-path notes say the safety checks would remain. Do not add a daemon to hide them.
- macOS, Windows, remote caches, GPU tracing, network replay, speculative execution, and a web UI.

## Not goals

TraceJIT is not trying to become Bazel, Nix, or ccache. If a command already has a correct declared graph, use that system.

## Public research roadmap

From `v0.3.0-beta.1` on, work is organised by question rather than by feature. Each item is an
experiment under [docs/RESEARCH_GUIDELINES.md](docs/RESEARCH_GUIDELINES.md): a falsifiable
hypothesis, prior art, a reproducible harness, acceptance criteria stated in advance, and negative
results kept in the repository.

| question | what would settle it | status |
| --- | --- | --- |
| Can the validate-to-restore window be closed without freezing the workspace? | a mechanism that is measurably sound under an adversarial writer, with its cost reported (see `docs/TOCTOU_MITIGATION_STUDY.md` for the rejected attempts) | open; the operating assumption is documented, not fixed |
| Can the native eligibility census rise without weakening classification? | effect coverage for the syscalls that make ordinary programs `NONDETERMINISTIC`, one adversarial fixture each, plus a measured census delta | open; never by reclassifying a read as harmless |
| Can a multi-output restore become crash-atomic? | a protocol with a durable journal and a recovery that is proven under a real kill at every boundary, with the extra cost reported | open; the current design is refuse-and-retrace |
| What is the honest economics of whole-command caching? | break-even models against native, ccache and Firebuild on identical inputs, published with the losses | partially answered (`docs/FINAL_RESEARCH_REPORT.md`); new workloads welcome |
| Does a selective tracer (eBPF) preserve the fail-closed guarantee? | a complete-event proof obligation and a lost-event story before any comparison | open; see the tracing architecture note |

Nothing in this table is a promise. An item moves only when evidence moves it, and a rejected
hypothesis stays in the repository as a negative result.

Five of these questions are written out as experiments anyone can claim in
[docs/RESEARCH_PROPOSALS.md](docs/RESEARCH_PROPOSALS.md): enforceably immutable execution inputs,
generalized runtime determinism, predictive economic admission, scientific pipeline integration and
independent benchmark reproduction. They are proposals only — none has been started, and taking one
on begins with the `research-proposal` issue template.

## Branch and release policy

- `main` is the **stable line**. Only released or release-qualified code, its documentation, and
  corrections to already-released behaviour belong there. `main` must never be broken.
- `research/<phase>` branches are **experimental**. They may carry unmerged measurements, failed
  prototypes and long-running experiments. They are not supported and may be abandoned; a negative
  result stays documented even when the branch is not merged.
- `hotfix/<topic>` branches carry a defect correction against a released behaviour and merge to
  `main` with a regression that fails before the fix.
- A release is cut from a `main` commit, qualified from a clean checkout of that commit, and only
  then tagged. Historical release artifacts and benchmark evidence are immutable: a new release
  supersedes them by adding evidence, never by editing the old files.
- `v0.2.0-beta.1` remains the previous published release and is not replaced by this beta. The
  `v0.3.0-alpha.1` candidate was never published; its artifact must not be published.
