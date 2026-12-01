# Application feasibility matrix (initial campaign)

Stage definitions follow §10 of the programme: 0 mathematical feasibility, 1 counterexample search,
2 lightweight prototype, 3 controlled experiments, 4 competitive evaluation, 5 authentic workload,
6 integration decision.

| Family | Certificate | Stage reached | Counterexamples | Strongest baseline | Verdict |
| --- | --- | --- | --- | --- | --- |
| A. Shortest paths (nonnegative weights) | distances + tight predecessors | 5 | zero-weight chain (refused); no soundness counterexample | tight-descendant incremental repair (Ramalingam–Reps style) | **contradicted economically**: reuse is 10.7× slower than repair |
| B. Minimum spanning trees | cycle/cut witness | 0 | not attempted | Kruskal + dynamic MST | not selected: no differential advantage over a maintained MST is evident from A's result |
| C. Maximum flow | feasible flow + min cut | 4 | infeasible warm starts; no soundness counterexample | Dinic recompute, feasible warm start | **preliminary positive**: 6.5–8.9× faster, survival 0.94, no authentic data |
| D. Linear programming | primal/dual feasibility + gap | 0 | — | simplex/basis warm start | blocked: no exact rational LP solver, no floating-point certification without an interval library |
| E. Convex/QP | KKT + gap | 0 | — | solver warm start | not attempted: no solver dependency available |
| F. Numerical linear algebra | residual + backward error | 0 | — | LAPACK/optimised libraries | blocked: no numpy/scipy; a pure-Python prototype would be an unfair baseline |
| G. Top-k ranking | sorted list + boundary + floor bound | 5 | boundary-growth counterexample (F4) | maintained top-k index | **preliminary, scale-dependent**: 3.2× faster at n=20,000 with sparse changes; loses in microbenchmark |
| H. SAT/SMT | assignment witness | 0 | — | incremental SAT/SMT solvers | blocked: no solver installed |
| I. Scientific pipelines | file/dependency closure | (Phase 12/13 results) | — | Snakemake-style declared inputs | unchanged: declared caching wins |
| J. Quantitative finance | constraint feasibility | 0 | — | warm-started optimiser | not attempted: no authentic dataset, and §J forbids performance-as-return claims |
| K. Procedural world compilation | connectivity/locality certificates | 0 | — | full recompilation | not attempted: no project artifacts available in this workspace |
| L. Other domains | — | 0 | — | — | not attempted; several require solvers absent here |

## Why three families

A (graph), C (optimisation), G (ranking/retrieval) were selected because they need no external
solver, have exact integer semantics, allow an independent oracle, and cover the three shapes the
brief asked for: a graph problem, an optimisation problem, and an authentic-workflow-adjacent problem.
Each was carried through Stages 2–4; A and G reached Stage 5 with real revision data; C could not.

## Families rejected before implementation

* **MST**: the certificate is a cut/cycle witness whose maintenance is already cheap (link-cut or
  Euler-tour trees), and A's result suggests certificates lose to maintained structures. No
  experiment would change the integration decision.
* **LP/QP**: without an exact solver, "verified optimality" would mean trusting the solver, which
  contradicts §5 of the brief.
* **Numerical linear algebra**: a pure-Python prototype against a hypothetical LAPACK baseline is
  exactly the unfair comparison §9 forbids.
