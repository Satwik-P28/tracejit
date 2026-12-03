#!/usr/bin/env python3
"""Independent closed-form reproduction of the finite observation-fiber oracle.

For n labelled states and n possible observation labels, a particular fiber
of size k has multiplicity n*C(n,k)*(n-1)^(n-k). A safe predicate on all states
has 2^n choices, with 2^(n-k) making a chosen fiber safe. For pairs of safe
predicate and witness set, each outside state has four choices; each fiber
state has three choices consistent with sampled acceptance. All-safe fiber
states have two choices. Empty-witness unsafe acceptances count (2^k-1)
possible non-all-safe predicates on the fiber, with no witnessed fiber state.

This independent implementation does not import the original oracle.
It verifies a finite immutable-state result, not concurrent OS correctness.
"""
from math import comb
import json
import argparse


def counts(max_n):
    out = dict(fiber_predicate_checks=0, sample_checks=0,
               unsafe_sample_acceptances=0, empty_sample_unsafe_acceptances=0,
               safe_fiber_positive_controls=0, certified_false_acceptances=0)
    for n in range(1,max_n+1):
        for k in range(1,n+1):
            m=n*comb(n,k)*(n-1)**(n-k)
            out["fiber_predicate_checks"]+=m*2**n
            out["sample_checks"]+=m*4**n
            out["safe_fiber_positive_controls"]+=m*2**(n-k)
            out["unsafe_sample_acceptances"]+=m*4**(n-k)*(3**k-2**k)
            out["empty_sample_unsafe_acceptances"]+=m*4**(n-k)*(2**k-1)
    return out


def compare(expected,observed):
    if any(type(observed.get(k)) is not int or observed[k]!=v for k,v in expected.items()):
        raise ValueError("independent combinatorial count mismatch")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("observed")
    a=p.parse_args()
    assert counts(1)==dict(fiber_predicate_checks=2,sample_checks=4,
         unsafe_sample_acceptances=1,empty_sample_unsafe_acceptances=1,
         safe_fiber_positive_controls=1,certified_false_acceptances=0)
    expected=counts(4)
    with open(a.observed) as f:
        actual=json.load(f)
    compare(expected,actual)
    for key in expected:
        bad=dict(actual);bad[key]+=1
        try: compare(expected,bad)
        except ValueError: pass
        else: raise AssertionError("mutated count accepted")
    print(json.dumps({"scope":"independent exact combinatorial counts; immutable finite domain",
                      "counts":expected,"mutated_count_controls":len(expected),
                      "matched":True},sort_keys=True))


if __name__=="__main__":
    main()
