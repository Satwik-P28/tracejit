# Unresolved questions

## Q1 — Does certificate reuse beat a compiled maximum-flow solver at augmentation-dominated scale?

- why unresolved: no Rust toolchain, no C compiler benchmark path, no network in this environment
- how to close: implement the flow certificate in Rust against a C solver at n >= 2,000
- priority: high

## Q2 — Is there an exact scan-free top-k repair in an augmented action space (e.g. an exact order index inside the certificate)?

- why unresolved: the current action space cannot express it; Lemma A2 shows it is impossible without an exact structure
- how to close: add an exact-order action, then re-run the enumerative search and compare cost against the sorted index
- priority: high

## Q3 — Do the recovered Phase 14 flow numbers survive a Rust/C reimplementation?

- why unresolved: the recorded numbers come from a Python Dinic whose cost is setup-dominated
- how to close: port both the certificate and the solver, then rerun the held-out sessions
- priority: medium

## Q4 — The 12,000-mutation shortest-path experiment reported to the principal investigator is not in the repository. Was it ever committed elsewhere?

- why unresolved: no branch, tag or artifact contains it
- how to close: the principal investigator confirms whether the artifact exists outside this repository
- priority: medium

## Q5 — Does the dependency-domain cone intersection generalise to attributed/branching change sets (adds and deletes, not just edits)?

- why unresolved: this phase models payload edits only
- how to close: extend the workload model with node insertion and deletion, then re-run the exhaustive box
- priority: medium

