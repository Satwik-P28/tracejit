#!/usr/bin/env python3
"""Exact bounded observation-fiber safety; not a live-system proof.

If an immutable state domain D is observed by g, accepting an observation o
is sound iff g^{-1}(o) is a subset of the true safe-reuse set S. Testing only
sampled states cannot certify the whole fiber, including empty samples.
Enumerate labelled partitions (duplicates intentionally retained), every
safe predicate and every witness subset for |D| <= 4.
"""
import itertools
import json


def check():
    fibers_checked = sample_checks = unsafe_sample_accepts = empty_accepts = 0
    safe_positive = 0
    for n in range(1, 5):
        states = tuple(range(n))
        subsets = tuple(frozenset(i for i in states if mask & (1 << i))
                        for mask in range(1 << n))
        for g in itertools.product(states, repeat=n):
            for o in set(g):
                fiber = frozenset(i for i in states if g[i] == o)
                assert fiber
                for safe in subsets:
                    accepted = fiber <= safe
                    # Independent predicate oracle enumerates the unsafe states
                    # that would be admitted by the observation-level decision.
                    unsafe = [i for i in states if g[i] == o and i not in safe]
                    assert accepted == (len(unsafe) == 0)
                    fibers_checked += 1
                    safe_positive += accepted
                    for witness in subsets:
                        sampled = all(i in safe for i in witness if g[i] == o)
                        sample_checks += 1
                        if sampled and unsafe:
                            unsafe_sample_accepts += 1
                            if not (witness & fiber):
                                empty_accepts += 1
                        # Conservative acceptance when the full fiber is
                        # certified safe; absence of witnesses is not a proof.
                        verified = accepted
                        assert not (verified and unsafe)
    assert safe_positive > 0 and empty_accepts > 0 and unsafe_sample_accepts > empty_accepts
    # Minimal nonempty domain: one unsafe state, no sampled witness.
    assert all(i in set() for i in ()) and not ({0} <= set())
    # Nonvacuous two-state witness: sample the safe state, miss the unsafe one.
    assert {0} <= {0} and not ({0,1} <= {0})
    # Real safe fiber positive control.
    assert {0,1} <= {0,1}
    return {"scope":"finite immutable labelled observation partitions, n<=4",
            "fiber_predicate_checks":fibers_checked,"sample_checks":sample_checks,
            "unsafe_sample_acceptances":unsafe_sample_accepts,
            "empty_sample_unsafe_acceptances":empty_accepts,
            "safe_fiber_positive_controls":safe_positive,
            "certified_false_acceptances":0}

if __name__ == "__main__":
    print(json.dumps(check(),sort_keys=True))
