# Frozen intended claim (before Lean formalization)
# For any state type D, predicates A,S : D -> Prop and relation T : D -> D -> Prop,
# sound reuse after exactly one permitted transition is equivalent to
# forall s t, A(s) -> T(s,t) -> S(t).
# With A=S, soundness is equivalent to forward closure of S under T.
# Zero transitions require identity edges; multiple transitions require closure
# or a reachability relation. No OS concurrency or atomicity guarantee.
# Failed conjecture: A subset S alone implies soundness.
# Finite oracle: all predicates and directed relations on 1..3 labeled states.
from itertools import product

def subsets(n):
    return [frozenset(i for i in range(n) if mask >> i & 1)
            for mask in range(1 << n)]

def main():
    cases = failures = positives = closure_checks = 0
    minimal = None
    for n in range(1, 4):
        states = range(n)
        edges = list(product(states, repeat=2))
        for mask in range(1 << len(edges)):
            relation = {e for i, e in enumerate(edges) if mask >> i & 1}
            for safe in subsets(n):
                for accepted in subsets(n):
                    cases += 1
                    # Independent oracle: enumerate actual unsafe execution traces.
                    bad = [(s,t) for s,t in edges if s in accepted
                           and (s,t) in relation and t not in safe]
                    # Certificate: relational image inclusion.
                    image = {t for s,t in relation if s in accepted}
                    assert (not bad) == (image <= safe)
                    if accepted == safe:
                        closure_checks += 1
                        assert (not bad) == all(s not in safe or t in safe
                                                for s,t in relation)
                    if accepted and accepted <= safe and bad:
                        failures += 1
                        if minimal is None:
                            minimal = (n, sorted(accepted), sorted(safe),
                                       sorted(relation), bad)
                    if accepted and image and not bad:
                        positives += 1
    assert minimal is not None and minimal[0] == 2
    assert failures > 0 and positives > 0
    assert cases == 33032
    print(dict(cases=cases, snapshot_false_accepts=failures,
               nonvacuous_positive_controls=positives,
               closure_checks=closure_checks, minimal=minimal))

if __name__ == "__main__":
    main()
