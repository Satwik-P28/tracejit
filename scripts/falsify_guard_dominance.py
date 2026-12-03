#!/usr/bin/env python3
"""Development-only exact guard optimization witness; no TraceJIT runtime claim.

For a finite state space, conjunction sufficiency relative to a target
acceptance set E holds iff every state outside E is rejected by some guard.
Pairwise implication elimination preserves the conjunction, but need not
preserve the minimum-cardinality set or the minimum expected short-circuit cost.
This is a finite set-cover/pipelined-cover example, not a novelty claim.
"""
from fractions import Fraction as F
from itertools import permutations
import json

P = (F(1,10), F(1,20), F(1,20), F(4,5))
G = ({0,1}, {0,2}, {0,3}, {0,1,2})
C = (10,10,1,1)
E = {0}

def evaluate(sequence):
    alive = set(range(len(P)))
    cost = F(0)
    for i in sequence:
        cost += C[i] * sum(P[s] for s in alive)
        alive.intersection_update(G[i])
    return alive, cost

def oracle(indices):
    sufficient = []
    evaluated = 0
    for k in range(1,len(indices)+1):
        for order in permutations(indices,k):
            alive,cost = evaluate(order)
            evaluated += 1
            if alive == E:
                sufficient.append((cost,order))
    assert sufficient
    return min(sufficient), min(len(order) for _,order in sufficient), evaluated

def main():
    assert sum(P) == 1
    pruned = tuple(i for i,g in enumerate(G) if not any(h < g for h in G))
    assert pruned == (0,1,2)
    assert set.intersection(*(G[i] for i in pruned)) == E
    full,card,n = oracle(tuple(range(len(G))))
    reduced,rcard,rn = oracle(pruned)
    assert full == (F(6,5),(3,2))
    assert reduced == (F(10),(2,0))
    assert card == rcard == 2 and len(pruned) == 3
    assert evaluate((0,1))[1] == F(23,2)
    assert evaluate((3,))[0] != E  # insufficient cheap guard negative control
    print(json.dumps({"scope":"exact finite development model",
        "full_optimum":str(full[0]), "pruned_optimum":str(reduced[0]),
        "ratio":str(reduced[0]/full[0]),"full_order":full[1],"pruned_order":reduced[1],
        "minimum_cardinality":card,"full_sequences":n,"pruned_sequences":rn},sort_keys=True))
if __name__ == "__main__":
    main()
