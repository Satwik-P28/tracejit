# Research limitations

Stated before they are asked about.

- No Rust toolchain and no C compiler benchmark path in this environment, so no measurement is transferred to the engine and no engine claim is made.
- Stage 8 (symbolic verification) is blocked: no Z3, Lean, Alloy or TLA+ and no network. Bounded exhaustive evidence is labelled as such everywhere.
- The cost model is operation counts, not wall time. Wall-clock numbers are deliberately absent because they are not reproducible inside a search loop.
- Domain B (shortest paths) is not activated: Phase 14 already falsified certificate reuse there and re-running it would consume budget without new information.
- Domain C (max flow) is not activated: its positive result needs a compiled solver to be meaningful, and Phase 14's own recommendation requires one.
- Bloom-prefilter measurements are not claimed; only the counting bound L1 is asserted.
- The bandit comparison uses three seeds and a small budget, so it can detect only large effects.
- Workloads are synthetic. The repository-backed authentic passes from Phase 14 were not re-run here because the working tree has uncommitted research code.
