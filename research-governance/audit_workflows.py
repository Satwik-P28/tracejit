#!/usr/bin/env python3
"""Audit actual production workflow metadata; green CI is not a scientific claim."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import unittest

def instant(x):
    return datetime.fromisoformat(x.replace("Z","+00:00"))

def classify(runs, jobs, now, allowed, max_age):
    production=[r for r in runs if r.get("event") in allowed and r.get("head_branch")=="main"]
    if not production:
        return {"status":"not_observed","action":"verify first default-branch execution","runs_seen":0}
    r=max(production,key=lambda x:(instant(x["created_at"]),x["id"]))
    age=max(0,(now-instant(r["created_at"])).total_seconds()/3600)
    state=r["status"]; conclusion=r.get("conclusion")
    if state!="completed":
        status="pending"; action="inspect queue and elapsed time"
    elif conclusion!="success":
        status="failed_or_cancelled"; action="inspect exact failing jobs; repair root cause or explain cancellation"
    elif not jobs or not any(j["conclusion"]=="success" for j in jobs):
        status="no_successful_job"; action="inspect missing or skipped work"
    elif age>max_age:
        status="stale"; action="check scheduling, admission and dependencies"
    elif any(j["conclusion"]=="skipped" for j in jobs):
        status="completed_with_skips"; action="inspect explicit skip reason and evidence readiness"
    else:
        status="workflow_passed"; action="inspect actual measurements and nonvacuous controls"
    job_seconds=sum(max(0,(instant(j["completed_at"])-instant(j["started_at"])).total_seconds())
                    for j in jobs if j.get("completed_at") and j.get("started_at"))
    return {"status":status,"action":action,"runs_seen":len(production),"latest_run":r["id"],
            "source_commit":r["head_sha"],"event":r["event"],"conclusion":conclusion,
            "run_attempt":r.get("run_attempt",1),"age_hours":round(age,2),
            "job_seconds_estimate":round(job_seconds),"jobs":[{"name":j["name"],"conclusion":j["conclusion"]} for j in jobs],
            "scientific_claim_status":"unassessed; job status alone is insufficient"}

def api(endpoint):
    return json.loads(subprocess.check_output(["gh","api",endpoint],text=True,timeout=30))

class Tests(unittest.TestCase):
    def setUp(self):
        self.now=instant("2026-12-02T05:00:00Z")
        self.run={"id":1,"event":"schedule","head_branch":"main","head_sha":"a"*40,
                  "created_at":"2026-12-02T04:00:00Z","status":"completed","conclusion":"success"}
        self.allowed=["schedule","workflow_run","workflow_dispatch"]
    def test_pr_does_not_count(self):
        self.assertEqual(classify([{**self.run,"event":"pull_request"}],[],self.now,self.allowed,168)["status"],"not_observed")
    def test_skipped_not_pass(self):
        self.assertEqual(classify([self.run],[{"name":"collect","conclusion":"skipped"}],self.now,self.allowed,168)["status"],"no_successful_job")
    def test_partial(self):
        jobs=[{"name":"gate","conclusion":"success"},{"name":"collect","conclusion":"skipped"}]
        self.assertEqual(classify([self.run],jobs,self.now,self.allowed,168)["status"],"completed_with_skips")
    def test_failure(self):
        self.assertEqual(classify([{**self.run,"conclusion":"failure"}],[],self.now,self.allowed,168)["status"],"failed_or_cancelled")
    def test_pass_not_scientific_claim(self):
        r=classify([self.run],[{"name":"measure","conclusion":"success"}],self.now,self.allowed,168)
        self.assertEqual(r["status"],"workflow_passed")
        self.assertTrue(r["scientific_claim_status"].startswith("unassessed"))

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--repo")
    p.add_argument("--policy",type=Path,default=Path("research-governance/evidence-policy.json"))
    p.add_argument("--out",type=Path,default=Path("evidence/workflow-audit.json"))
    a=p.parse_args()
    if a.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    if not a.repo or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",a.repo): raise ValueError("invalid repo")
    policy=json.loads(a.policy.read_text()); p=policy["policy"]
    if a.repo.split("/")[-1]!=policy["project"] or not 1<=len(policy["workflows"])<=12: raise ValueError("invalid policy project or budget")
    now=datetime.now(timezone.utc)
    report={"repository":a.repo,"audited_at":now.isoformat(),"policy_sha256":hashlib.sha256(a.policy.read_bytes()).hexdigest(),
            "scope":"workflow health and evidence availability, not confirmation of results",
            "workflows":{},"errors":[]}
    a.out.parent.mkdir(parents=True,exist_ok=True)
    for role,w in policy["workflows"].items():
        try:
            if not re.fullmatch(r"[a-zA-Z0-9_.-]+\.yml",w): raise ValueError("invalid workflow path")
            runs=api(f"repos/{a.repo}/actions/workflows/{w}/runs?branch=main&per_page={p['max_runs_per_workflow']}")["workflow_runs"]
            prod=[r for r in runs if r.get("event") in p["production_events"] and r.get("head_branch")=="main"]
            jobs=[]
            if prod:
                r=max(prod,key=lambda x:(instant(x["created_at"]),x["id"]))
                jobs=api(f"repos/{a.repo}/actions/runs/{r['id']}/attempts/{r['run_attempt']}/jobs?per_page=100")["jobs"]
            report["workflows"][role]={"workflow":w,**classify(runs,jobs,now,p["production_events"],p["freshness_hours"])}
        except (ValueError,KeyError,subprocess.SubprocessError,OSError) as e:
            report["errors"].append({"role":role,"workflow":w,"error":str(e)[:500]})
        a.out.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({k:v["status"] for k,v in report["workflows"].items()},indent=2))
    return int(bool(report["errors"]))

if __name__=="__main__": raise SystemExit(main())
