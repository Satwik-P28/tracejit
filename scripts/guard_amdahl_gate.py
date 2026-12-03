#!/usr/bin/env python3
"""Profile-first prioritization using existing, archived Phase AE samples.

All guard validation is a deliberately optimistic upper bound for ordering:
hashing and IO are included, and phase overlap is not assumed absent. Do not
infer ordering is dominant or replace real end-to-end measurements.
"""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median

def require(ok,msg):
    if not ok:raise ValueError(msg)

def analyze(data,target=1.10):
    require(target>1,"target must exceed one")
    result=[]
    for case in data["cases"]:
        samples=[]
        for h in case["arms"]["tracejit"]["hits"]:
            require(h["decision"]=="Reused" and h["exit"]==0,"non-hit in hit profile")
            wall=h["wall_ns"];p=h["phases"]
            require(type(wall) is int and wall>0,"invalid wall time")
            guard=p["guard_validation_ns"]+p["guard_recheck_ns"]
            require(type(guard) is int and 0<=guard<=wall,"invalid guard attribution")
            f=guard/wall
            # At most the complete guard interval can disappear. Even this
            # is conditional on the other work remaining unchanged.
            ceiling=wall/(wall-guard) if guard<wall else None
            required_fraction=1-1/target
            samples.append({"wall_ns":wall,"guard_ns":guard,"guard_fraction":f,
                            "optimistic_speedup_ceiling":ceiling,
                            "minimum_guard_fraction_removed":required_fraction/f if f else None})
        require(bool(samples),"empty workload")
        f=median(s["guard_fraction"] for s in samples)
        result.append({"workload":case["name"],"samples":samples,"median_wall_ns":median(s["wall_ns"] for s in samples),
                       "median_guard_fraction":f,"target_speedup":target,
                       "median_optimistic_ceiling":1/(1-f) if f<1 else None,
                       "all_guard_elimination_insufficient":f<1-1/target,
                       "ordering_fraction_measured":False,
                       "decision":"profile ordering separately; no production promotion from solver benchmark"})
    return result

def self_test():
    def fixture(w,g):
        return {"cases":[{"name":"control","arms":{"tracejit":{"hits":[{"decision":"Reused","exit":0,
               "wall_ns":w,"phases":{"guard_validation_ns":g,"guard_recheck_ns":0}}]}}}]}
    assert analyze(fixture(100,5))[0]["all_guard_elimination_insufficient"]
    assert analyze(fixture(100,50))[0]["median_optimistic_ceiling"]==2
    for w,g in ((0,0),(100,-1),(100,101)):
        try:analyze(fixture(w,g))
        except ValueError:pass
        else:raise AssertionError("invalid timing accepted")
    x=fixture(100,50);x["cases"][0]["arms"]["tracejit"]["hits"][0]["decision"]="Executed"
    try:analyze(x)
    except ValueError:pass
    else:raise AssertionError("miss counted as hit")

if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--profile",type=Path,required=True);a.add_argument("--out",type=Path,required=True)
    p=a.parse_args();self_test()
    raw=p.profile.read_bytes();rows=analyze(json.loads(raw))
    report={"scope":"historical phase AE archived hit timings; optimistic conditional ceiling, not current runtime measurement",
            "profile_sha256":hashlib.sha256(raw).hexdigest(),"workloads":rows,"self_test":"passed",
            "decision":"require fresh measured decomposition of ordering vs hashing/IO before further optimizer promotion"}
    p.out.write_text(json.dumps(report,indent=2,sort_keys=True,allow_nan=False)+"\n")
    print(json.dumps({**report,"workloads":[{k:v for k,v in r.items() if k!="samples"} for r in rows]},sort_keys=True))
