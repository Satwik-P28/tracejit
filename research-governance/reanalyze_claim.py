#!/usr/bin/env python3
"""Independent arithmetic audit of recorded evidence, without importing experiment code.

This verifies report consistency, not an independently implemented execution oracle
or an external researcher replication. Never promotes a scientific claim.
"""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import statistics
import unittest

def require(condition,message):
    if not condition: raise ValueError(message)
def read(path): return json.loads(path.read_text())
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def ratio(a,b):
    require(len(a)==len(b)>0 and all(type(v) is int and v>0 for v in a+b),"invalid paired samples")
    return math.exp(math.fsum(math.log(x/y) for x,y in zip(a,b))/len(a))

def tracejit(folder,run):
    plan_path=folder/"plan"/"plan.json"; plan=read(plan_path)
    require(len(plan["workloads"])==len(plan["policies"])==1,"expected one preselected development cell")
    seeds=plan["block_seeds"]
    require(len(seeds)==len(set(seeds))==plan["runner_blocks"]>=3,"invalid block plan")
    analysis=read(folder/"analysis"/"analysis.json")
    require(sha(folder/"analysis"/"plan.json")==sha(plan_path),"analysis plan differs")
    values=[]; pairs=0; missing=[]
    for seed in seeds:
        bpath=folder/str(seed)/"block.json"; b=read(bpath)
        require(b["commit"]==plan["source_commit"] and str(b["run_id"])==str(run) and b["block"]==seed and b["protocol_sha256"]==sha(plan_path),"block identity mismatch")
        require(b["results"]["protocol"]["seed"]==seed and not b["results"]["aggregate"]["incorrect_hits"],"seed or incorrect hit failure")
        rows=b["results"]["workloads"]
        require(len(rows)==1,"wrong row count")
        r=rows[0]
        require([r["workload_id"]]==plan["workloads"] and [r["policy"]]==plan["policies"],"wrong workload/policy")
        t=r.get("timing",{})
        if r["status"]!="reused" or t.get("status")!="measured":
            missing.append(seed); continue
        require(r["cold_equivalence"]["match"] and r["warm_equivalence"]["match"] and t["calibration_equivalence"]["match"],"native equivalence missing")
        require(t["warm_stdout_mismatches"]==0 and t["warm_exit_mismatches"]==0,"timed output/exit mismatch")
        a=t["direct"]["samples_ns"]; c=t["warm"]["samples_ns"]
        require(len(a)>=plan["minimum_pairs"] and len(t["warm_decisions"])==len(a),"missing timing/decision samples")
        require(all(d["kind"]=="Reused" and d["cache_decision"]=="Reused" for d in t["warm_decisions"]),"non-reuse timing sample")
        values.append(ratio(a,c)); pairs+=len(a)
    result=analysis["workloads"]
    require(len(result)==1 and [result[0]["workload"]]==plan["workloads"] and [result[0]["policy"]]==plan["policies"],"analysis row identity mismatch")
    if missing:
        require(result[0]["status"]=="inconclusive_missing_or_ineligible_block" and "speedup" not in result[0],"inconclusive evidence presented as speedup")
        return {"status":"inconclusive","missing_blocks":missing,"measured_blocks":len(values)}
    speedup=statistics.geometric_mean(values)
    require(result[0]["status"]=="exploratory_measured" and math.isclose(speedup,result[0]["speedup"],rel_tol=1e-10) and pairs==result[0]["pairs"],"reported point estimate differs from independent calculation")
    return {"status":"arithmetic_reproduced","speedup":speedup,"pairs":pairs,"block_speedups":values,
            "source_commit":plan["source_commit"],"limitations":["same recorded data","interval not independently recomputed","development workload only"]}

def cdg(folder):
    reports=[]
    for source in ("requests","flask","numpy"):
        p=folder/source; b=read(p/"benchmark.json"); m=read(p/"manifest.json")
        require(b["source"]==m["source"]["id"]==source,"source mismatch")
        docs=m["documents"]; tags=m["source"]["tags"]; paths=m["source"]["paths"]
        expected={(path,tag) for path in paths for tag in tags}
        require(len(docs)==len(expected) and {(x["path"],x["tag"]) for x in docs}==expected,"missing/duplicate manifest rows")
        require(all(x["commit"]==m["revisions"][x["tag"]] and len(x["sha256"])==64 and x["bytes"]>0 for x in docs),"invalid source manifest")
        histories=b["histories"]
        require(len(histories)==len(paths) and {x["path"] for x in histories}==set(paths),"missing/extra histories")
        for h in histories:
            obs=h["observations"]; require(h["versions"]==len(tags) and len(obs)==h["queries"]>0,"query coverage mismatch")
            seen=set(); speed=[]; comparisons=0
            for q in obs:
                key=(q["phrase_length"],q["query_sha256"])
                require(key not in seen and len(key[1])==64 and type(q["counts"]) is int and q["counts"]>=0,"invalid duplicate query or count")
                seen.add(key)
                t=q["samples_ns"]; a=t["native"]; c=t["gap"]
                require(len(a)==len(c)==5,"wrong repetition count")
                ratio(a,c)
                speed.append(statistics.median(a)/statistics.median(c))
                comparisons+=len(tags)*(len(a)+len(c))
            require(comparisons==h["exact_version_checks"],"comparison accounting mismatch")
            reports.append({"source":source,"path":h["path"],"queries":len(obs),"recorded_count_comparisons":comparisons,"median_query_median_speedup":statistics.median(speed)})
    return {"status":"arithmetic_reproduced","histories":reports,"total_recorded_comparisons":sum(x["recorded_count_comparisons"] for x in reports),
            "limitations":["same recorded data; count correctness requires separate source replay","median of per-query median ratios is descriptive","not storage-equivalent or a prospective holdout"]}

def atlas(report_path,questions_path):
    d=read(report_path); q=read(questions_path)["questions"]
    require(d["evaluation_label"]=="post_holdout_development","wrong evidence scope")
    ids={x["id"]:x for x in q}; require(len(ids)==len(q),"duplicate questions")
    rows={(r["id"],r["runner"]):r for r in d["results"]}
    require(len(rows)==len(d["results"]) and set(rows)=={(i,a) for i in ids for a in ("baseline","geometry")},"incomplete paired records")
    by=defaultdict(list); correct={"baseline":0,"geometry":0}; answerable=0
    for i,question in ids.items():
        a,b=(rows[i,arm] for arm in ("baseline","geometry"))
        require(a["gold_class"]==b["gold_class"]==question["gold_class"],"gold classification mismatch")
        require(not any(r["status"] in ("runner_error","error","evidence_missing") for r in (a,b)),"failed evaluation row")
        if question["gold_class"]=="xbrl_verified":
            require(type(a["correct"]) is type(b["correct"]) is bool,"missing correctness")
            answerable+=1;correct["baseline"]+=a["correct"];correct["geometry"]+=b["correct"]
            by[question["issuer_cik"]].append(int(b["correct"])-int(a["correct"]))
    for arm in correct:
        require(d["metrics"][arm]["correct"]==correct[arm] and d["metrics"][arm]["answerable"]==answerable,"embedded metric mismatch")
    return {"status":"arithmetic_reproduced","question_count":len(q),"issuer_count":len(by),"answerable":answerable,"correct":correct,
            "macro_paired_delta":math.fsum(math.fsum(v)/len(v) for v in by.values())/len(by),
            "source_commit":d["code_commit"],"input_sha256":[sha(report_path),sha(questions_path)],
            "limitations":["same exposed development data","not independent financial fact checking","not prospective or external replication"]}

class Tests(unittest.TestCase):
    def test_ratio(self): self.assertAlmostEqual(ratio([100,200],[50,100]),2)
    def test_missing(self):
        with self.assertRaises(ValueError): ratio([1],[1,2])
    def test_bad(self):
        with self.assertRaises(ValueError): ratio([10],[0])

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true");p.add_argument("--project")
    p.add_argument("--input",type=Path);p.add_argument("--run");p.add_argument("--out",type=Path,default=Path("evidence/reanalysis.json"))
    a=p.parse_args()
    if a.self_test: return int(not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful())
    if a.project=="tracejit": result=tracejit(a.input,a.run)
    elif a.project=="cdg-evidence-retrieval": result=cdg(a.input)
    elif a.project=="Atlas": result=atlas(Path("artifacts/answer_semantics/holdout_development_iter5.json"),Path("fixtures/answer_semantics/holdout_questions.json"))
    else: raise ValueError("unknown project")
    result["scope"]="independent arithmetic implementation, internal evidence only; no new empirical or novelty claim"
    a.out.parent.mkdir(parents=True,exist_ok=True); a.out.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
    return 0

if __name__=="__main__": raise SystemExit(main())
