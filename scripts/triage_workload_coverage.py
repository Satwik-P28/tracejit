#!/usr/bin/env python3
"""Fail-closed development coverage audit and cost-aware candidate shortlist.

No timing estimate is treated as measured speedup. Only actual, oracle-checked
warm reuse is shortlisted. Refusals and unavailable tools are distinct outcomes.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import unittest

POLICIES=("native","allocator-entropy-v1","compiler-runtime-v1")
WORKLOADS=("gcc-cc-heavy-tu","gcc-fanalyzer","gzip-9-file","xz-0-file",
           "c-numeric-integration","node-compute","awk-reduce","sort-lines")
VALID=("reused","refused","eligible_but_no_hit","tool_unavailable")

def triage(manifest, report):
    declared={r["workload_id"]:r for r in manifest["workloads"] if r["split"]=="dev"}
    if not set(WORKLOADS)<=set(declared):
        raise ValueError("declared screen includes unknown or non-development workloads")
    expected={(w,p) for w in WORKLOADS for p in POLICIES}
    rows=report["workloads"]
    keys=[(r["workload_id"],r["policy"]) for r in rows]
    if set(keys)!=expected or len(keys)!=len(expected):
        raise ValueError("missing, extra or duplicate workload-policy cells")
    counts=Counter()
    refusals=Counter()
    candidates=[]
    invalid=[]
    for row in rows:
        w,p=row["workload_id"],row["policy"]
        status=row["status"]
        counts[status]+=1
        if status not in VALID:
            invalid.append({"workload":w,"policy":p,"status":status,"error":row.get("error")})
            continue
        if status!="tool_unavailable" and not (row.get("cold_equivalence") or {}).get("match"):
            invalid.append({"workload":w,"policy":p,"status":"missing native/cold equivalence"})
            continue
        if status=="refused":
            refusals.update(row.get("refusal_categories") or ["unspecified"])
        if status=="reused":
            warm=[d for d in row.get("decisions",[]) if d.get("step")=="warm"]
            if len(warm)!=1 or warm[0].get("kind")!="Reused" or not (row.get("warm_equivalence") or {}).get("match"):
                invalid.append({"workload":w,"policy":p,"status":"unverified warm hit"})
                continue
            candidates.append({"workload":w,"policy":p,"cost_class":declared[w]["cost_class"],
                               "family":declared[w]["family"],"classification":row.get("classification")})
    candidates.sort(key=lambda r:({"heavy":0,"medium":1,"light":2}.get(r["cost_class"],3),r["workload"],r["policy"]))
    return {"scope":"development qualification; not timing evidence or a holdout",
            "cells":len(rows),"counts":dict(counts),"refusal_categories":dict(refusals),
            "invalid":invalid,"candidates":candidates,
            "recommendation":"prioritize high-cost verified reuse for independent paired measurement; investigate refusal categories separately"}

class TestTriage(unittest.TestCase):
    def fixture(self):
        m={"workloads":[{"workload_id":w,"split":"dev","cost_class":"heavy","family":"test"} for w in WORKLOADS]}
        rows=[{"workload_id":w,"policy":p,"status":"refused","cold_equivalence":{"match":True}} for w in WORKLOADS for p in POLICIES]
        return m,{"workloads":rows}
    def test_missing_cell(self):
        m,r=self.fixture()
        r["workloads"].pop()
        with self.assertRaises(ValueError): triage(m,r)
    def test_vacuous_hit(self):
        m,r=self.fixture()
        r["workloads"][0]["status"]="reused"
        self.assertEqual(len(triage(m,r)["invalid"]),1)
    def test_parse_failure_not_green(self):
        m,r=self.fixture()
        r["workloads"][0]["status"]="tracejit_error"
        self.assertEqual(len(triage(m,r)["invalid"]),1)
    def test_valid_refusal(self):
        m,r=self.fixture()
        self.assertEqual(triage(m,r)["invalid"],[])

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--manifest",type=Path)
    p.add_argument("--report",type=Path)
    p.add_argument("--out",type=Path)
    a=p.parse_args()
    if a.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(TestTriage)).wasSuccessful() else 1
    result=triage(json.loads(a.manifest.read_text()),json.loads(a.report.read_text()))
    a.out.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
    return int(bool(result["invalid"]))

if __name__=="__main__":
    raise SystemExit(main())
