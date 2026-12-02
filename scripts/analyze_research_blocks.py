#!/usr/bin/env python3
"""Analyze independent runner blocks, preserving paired measurements and failures.

Exploratory only: hierarchical bootstrap over runner blocks and within-block pairs,
with Bonferroni simultaneous intervals across the preregistered workload/policy family.
Never turn unmeasured or failed workloads into speedup claims.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import unittest

def require(ok, message):
    if not ok:
        raise ValueError(message)

def analyze(documents, plan, resamples=10000):
    require(resamples >= 1000, "insufficient bootstrap resamples")
    expected = {(w, p) for w in plan["workloads"] for p in plan["policies"]}
    n = plan["runner_blocks"]
    require(len(documents) == n >= 3, "missing independent runner blocks")
    seen = set()
    groups = {key: [] for key in expected}
    for document in documents:
        block = document["block"]
        require(block not in seen, "duplicate runner block")
        seen.add(block)
        require(document["commit"] == documents[0]["commit"], "mixed source revisions")
        require(document["run_id"] == documents[0]["run_id"], "mixed collection runs")
        require(document["protocol_sha256"] == documents[0]["protocol_sha256"], "mixed protocols")
        data = document["results"]
        require(data["protocol"]["seed"] == block, "seed mismatch")
        rows = data["workloads"]
        keys = [(r["workload_id"], r["policy"]) for r in rows]
        require(len(keys) == len(set(keys)) and set(keys) == expected, "missing, duplicate or extra arms")
        for row in rows:
            key = (row["workload_id"], row["policy"])
            timing = row.get("timing") or {}
            record = {"block": block, "qualification": row["status"], "timing": timing.get("status", "not_measured")}
            if row["status"] == "reused" and timing.get("status") == "measured":
                a, b = (timing[x]["samples_ns"] for x in ("direct", "warm"))
                require(len(a) == len(b) >= plan["minimum_pairs"], "unpaired or insufficient timing")
                require(all(type(x) is int and x > 0 for x in a+b), "invalid timing")
                require(timing["warm_stdout_mismatches"] == 0, "incorrect hit")
                record["logs"] = [math.log(x/y) for x, y in zip(a,b)]
            groups[key].append(record)
    family = len(expected)
    alpha = 0.05 / family
    output = []
    for key, records in sorted(groups.items()):
        row = {"workload": key[0], "policy": key[1],
               "blocks": [{k:v for k,v in r.items() if k != "logs"} for r in records]}
        valid = [r["logs"] for r in records if "logs" in r]
        if len(valid) != n:
            row["status"] = "inconclusive_missing_or_ineligible_block"
        else:
            rng = random.Random(f"{plan['analysis_seed']}:{key}")
            point = math.exp(statistics.mean(statistics.mean(x) for x in valid))
            draws = []
            for _ in range(resamples):
                blocks = rng.choices(valid, k=n)
                draws.append(statistics.mean(statistics.mean(rng.choices(x,k=len(x))) for x in blocks))
            draws.sort()
            lo = math.exp(draws[int(alpha/2*resamples)])
            hi = math.exp(draws[min(resamples-1,int((1-alpha/2)*resamples))])
            threshold = plan["minimum_speedup"]
            row.update(status="exploratory_measured", speedup=point, simultaneous_ci=[lo,hi],
                       runner_block_speedups=[math.exp(statistics.mean(x)) for x in valid],
                       exceeds_preregistered_threshold=lo > threshold,
                       pairs=sum(map(len,valid)))
        output.append(row)
    return {"scope":"exploratory only; runner blocks are separate hosted jobs, not independent labs",
            "runner_blocks":n,"family_size":family,"familywise_alpha":0.05,
            "interval_method":"paired log ratio; hierarchical percentile bootstrap; Bonferroni",
            "bootstrap_resamples":resamples,"workloads":output,
            "limitations":["few runner blocks imply unstable tail estimates","hosted hardware variation remains",
                           "only reuse-eligible workloads have timing estimates; no unconditional speedup claim"]}

class Tests(unittest.TestCase):
    def fixture(self):
        plan={"workloads":["w"],"policies":["native"],"runner_blocks":3,
              "minimum_pairs":3,"analysis_seed":7,"minimum_speedup":1.05}
        docs=[{"block":i,"commit":"a","run_id":"1","protocol_sha256":"p","results":{
            "protocol":{"seed":i},"workloads":[{"workload_id":"w","policy":"native","status":"reused",
            "timing":{"status":"measured","direct":{"samples_ns":[200]*3},"warm":{"samples_ns":[100]*3},
                      "warm_stdout_mismatches":0}}]}} for i in range(3)]
        return docs,plan
    def test_known_ratio(self):
        d,p=self.fixture(); result=analyze(d,p,1000)["workloads"][0]
        self.assertAlmostEqual(result["speedup"],2)
        self.assertTrue(result["exceeds_preregistered_threshold"])
    def test_missing_block(self):
        d,p=self.fixture()
        with self.assertRaises(ValueError): analyze(d[:2],p,1000)
    def test_ineligible_preserved(self):
        d,p=self.fixture();d[0]["results"]["workloads"][0]["status"]="refused"
        self.assertNotIn("speedup",analyze(d,p,1000)["workloads"][0])
    def test_mixed_commits(self):
        d,p=self.fixture();d[0]["commit"]="b"
        with self.assertRaises(ValueError): analyze(d,p,1000)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--plan",type=Path)
    parser.add_argument("--input",type=Path)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    if args.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    plan_bytes=args.plan.read_bytes()
    digest=hashlib.sha256(plan_bytes).hexdigest()
    docs=[json.loads(p.read_text()) for p in sorted(args.input.rglob("block.json"))]
    require(all(d["protocol_sha256"]==digest for d in docs),"collection protocol differs from analysis protocol")
    report=analyze(docs,json.loads(plan_bytes))
    args.output.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
