#!/usr/bin/env python3
"""Bounded exact resource-aware guard ordering; finite immutable model only.

Nonnegative per-guard costs and one-time acquisition costs; shared resources
stay warm for the remainder of the sequence. Every guard must accept E.
A state is (surviving states, warm resource set). Transitions that change
neither are redundant. State coordinates are monotone, hence recursion is
acyclic. Repeat guards are redundant because they cannot further restrict the
survivors or warm new resources. This is not a production TraceJIT policy.
"""
from fractions import Fraction as F
from functools import lru_cache
from itertools import permutations
import json
import random

def optimum(p, masks, c, req, rc, target):
    n=len(p); full=(1<<n)-1
    assert sum(p)==1 and all(x>=0 for x in p)
    assert all(x>=0 for x in c+rc) and all(m&target==target for m in masks)
    @lru_cache(None)
    def mass(s):
        return sum(p[i] for i in range(n) if s>>i&1)
    @lru_cache(None)
    def dp(s,w):
        if s==target:return (F(0),())
        options=[]
        for i,m in enumerate(masks):
            ns=s&m; nw=w|req[i]
            if (ns,nw)==(s,w):continue
            tail=dp(ns,nw)
            if tail is None:continue
            price=c[i]+sum(v for j,v in enumerate(rc) if (req[i]&~w)>>j&1)
            options.append((mass(s)*price+tail[0],(i,)+tail[1]))
        return min(options) if options else None
    ans=dp(full,0)
    return ans,dp.cache_info().currsize

def brute(p,masks,c,req,rc,target):
    # Independent state-by-state execution, no dynamic programming or mask
    # probability aggregation. All distinct guard permutations are considered.
    best=None; tested=0
    for k in range(len(masks)+1):
        for order in permutations(range(len(masks)),k):
            accepted=set(); cost=F(0); tested+=1
            for i,prob in enumerate(p):
                warm=set(); alive=True
                for g in order:
                    needed={j for j in range(len(rc)) if req[g]>>j&1}
                    cost+=prob*(c[g]+sum(rc[j] for j in needed-warm))
                    warm|=needed
                    if not masks[g]>>i&1:
                        alive=False; break
                if alive:accepted.add(i)
            if accepted=={i for i in range(len(p)) if target>>i&1}:
                candidate=(cost,order)
                if best is None or cost<best[0]:best=candidate
    return best,tested

def check():
    rng=random.Random(20261203); checked=seqs=states=infeasible=0
    # Existing four-state witness. No shared acquisitions.
    cases=[((F(1,10),F(1,20),F(1,20),F(4,5)),(3,5,9,7),(10,10,1,1),(0,0,0,0),(),1)]
    # Feasible shared-resource example and infeasible example.
    cases += [((F(1,3),)*3,(3,5),(1,1),(1,1),(5,),1),
              ((F(1,2),)*2,(3,),(1,),(1,),(2,),1)]
    for _ in range(48):
        n=rng.randrange(2,6); g=rng.randrange(2,7)
        weights=[rng.randrange(1,10) for i in range(n)]
        p=tuple(F(x,sum(weights)) for x in weights)
        cases.append((p,tuple(rng.randrange(1,1<<n)|1 for i in range(g)),
                      tuple(rng.randrange(0,8) for i in range(g)),
                      tuple(rng.randrange(4) for i in range(g)),
                      (rng.randrange(0,8),rng.randrange(0,8)),1))
    for case in cases:
        a,d=optimum(*case);b,n=brute(*case); checked+=1;seqs+=n;states+=d
        if a is None:
            assert b is None;infeasible+=1
        else:assert b is not None and a[0]==b[0],(case,a,b)
    a,_=optimum(*cases[0]);assert a[0]==F(6,5)
    a,_=optimum(*cases[1]);assert a[0]==F(20,3)
    assert infeasible>0 and checked>infeasible
    return {"scope":"synthetic finite immutable guard model, nonnegative costs and persistent resource warming",
            "instances":checked,"infeasible_instances":infeasible,"exhaustive_sequences":seqs,
            "dp_states":states,"cost_mismatches":0,"original_witness_optimum":"6/5",
            "shared_resource_positive_control":"20/3"}

if __name__=="__main__":print(json.dumps(check(),sort_keys=True))
