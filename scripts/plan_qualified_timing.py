#!/usr/bin/env python3
"""Freeze a development timing plan from verified coverage, never from timing results."""
import argparse
import hashlib
import json
from pathlib import Path
import unittest
from triage_workload_coverage import triage, WORKLOADS, POLICIES

def plan_for(manifest, report, recorded, source_commit):
    actual=triage(manifest,report)
    if actual != recorded or actual["invalid"]:
        raise ValueError("coverage report disagrees with independent triage")
    candidates=actual["candidates"]
    if not candidates:
        return None
    return plan_for_candidate(candidates[0],source_commit)

def plan_for_candidate(candidate,commit):
    w,p=candidate["workload"],candidate["policy"]
    if w not in WORKLOADS or p not in POLICIES:
        raise ValueError("unexpected workload or policy")
    return {"scope":"post-screen development experiment, not prospective confirmation",
            "source_commit":commit,"workloads":[w],"policies":[p],
            "runner_blocks":3,"block_seeds":[7,29,101],"minimum_pairs":3,
            "analysis_seed":20261202,"minimum_speedup":1.05,"reps_scale":1.0}

class Tests(unittest.TestCase):
    def test_candidate_allowlist(self):
        with self.assertRaises(ValueError):
            plan_for_candidate({"workload":"unknown","policy":"native"},"a")
    def test_scope(self):
        p=plan_for_candidate({"workload":"gzip-9-file","policy":"allocator-entropy-v1"},"a")
        self.assertEqual(p["runner_blocks"],len(p["block_seeds"]))
    def test_empty_and_tampered(self):
        m={"workloads":[{"workload_id":w,"split":"dev","cost_class":"heavy","family":"test"} for w in WORKLOADS]}
        r={"workloads":[{"workload_id":w,"policy":p,"status":"refused","cold_equivalence":{"match":True}} for w in WORKLOADS for p in POLICIES]}
        t=triage(m,r)
        self.assertIsNone(plan_for(m,r,t,"a"))
        t["candidates"]=[{"workload":"gzip-9-file","policy":"native"}]
        with self.assertRaises(ValueError): plan_for(m,r,t,"a")

def main():
    a=argparse.ArgumentParser()
    a.add_argument("--self-test",action="store_true")
    a.add_argument("--coverage",type=Path)
    a.add_argument("--commit")
    a.add_argument("--out",type=Path)
    a.add_argument("--smoke",action="store_true")
    args=a.parse_args()
    if args.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    if args.smoke:
        plan=plan_for_candidate({"workload":"gzip-9-file","policy":"allocator-entropy-v1"},args.commit)
    else:
        c=args.coverage
        plan=plan_for(json.loads(Path("benchmarks/realworld_v2/manifest.json").read_text()),
                      json.loads((c/"results.json").read_text()),json.loads((c/"triage.json").read_text()),args.commit)
    if plan:
        args.out.write_text(json.dumps(plan,sort_keys=True,indent=2)+"\n")
        print("Selected development cell:",plan["workloads"],plan["policies"])
    else:
        print("No qualified candidate; no timing evidence generated.")
    return 0

if __name__=="__main__": raise SystemExit(main())
