#!/usr/bin/env python3
"""Bounded, auditable prior-art discovery. Search results are leads, never novelty certificates."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request
import urllib.error
import unittest

def parse_response(payload,limit):
    data=json.loads(payload)
    if data.get("status")!="ok" or not isinstance(data.get("message",{}).get("items"),list):
        raise ValueError("unexpected Crossref response")
    out=[]
    seen=set()
    for item in data["message"]["items"][:limit]:
        doi=item.get("DOI","").lower()
        title=item.get("title") or []
        if not doi.startswith("10.") or "/" not in doi or not title or doi in seen:
            continue
        seen.add(doi)
        out.append({"doi":doi,"title":title[0],"url":"https://doi.org/"+doi,
                    "published":item.get("published",{}).get("date-parts",[]),
                    "venue":(item.get("container-title") or [""])[0],
                    "type":item.get("type","unknown")})
    return out

def retrieve(query,limit):
    url="https://api.crossref.org/works?"+urllib.parse.urlencode(
        {"query.bibliographic":query,"rows":limit,
         "select":"DOI,title,published,container-title,type"})
    req=urllib.request.Request(url,headers={"User-Agent":"ResearchEvidenceAudit/1.0 (public scholarly metadata search)"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req,timeout=20) as response:
                payload=response.read(2_000_001)
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429,500,502,503,504) or attempt==2: raise
            retry=e.headers.get("Retry-After","")
            # Do not bypass rate limits. If the required wait exceeds our
            # bounded worker budget, stop and preserve the failure.
            if retry and (not retry.isdigit() or int(retry)>30): raise
            time.sleep(max(2**(attempt+2),int(retry) if retry else 0))
        except OSError:
            if attempt==2: raise
            time.sleep(2**(attempt+2))
    if len(payload)>2_000_000: raise ValueError("metadata response exceeded budget")
    return {"query":query,"request_url":url,"response_sha256":hashlib.sha256(payload).hexdigest(),
            "records":parse_response(payload,limit)}

class Tests(unittest.TestCase):
    def test_dedup(self):
        a={"DOI":"10.1/ABC","title":["Example"]}
        b={"DOI":"10.1/abc","title":["Duplicate"]}
        self.assertEqual(len(parse_response(json.dumps({"status":"ok","message":{"items":[a,b]}}),8)),1)
    def test_invalid(self):
        with self.assertRaises(ValueError): parse_response(b'{"status":"error"}',8)
    def test_empty_not_novelty(self):
        self.assertEqual(parse_response(b'{"status":"ok","message":{"items":[]}}',8),[])

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--policy",type=Path,default=Path("research-governance/evidence-policy.json"))
    p.add_argument("--output",type=Path,default=Path("evidence/prior-art.json"))
    a=p.parse_args()
    if a.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    policy=json.loads(a.policy.read_text())
    qs=policy["queries"]; limit=policy["policy"]["max_search_results"]
    if not 1<=len(qs)<=6 or len(set(qs))!=len(qs) or not 1<=limit<=10: raise ValueError("search budget invalid")
    a.output.parent.mkdir(parents=True,exist_ok=True)
    report={"project":policy["project"],"searched_at":datetime.now(timezone.utc).isoformat(),
            "policy_sha256":hashlib.sha256(a.policy.read_bytes()).hexdigest(),
            "scope":"bibliographic search leads only; no claim of originality or exhaustive coverage",
            "required_next_review":"Read closest primary papers and implementations; compare mechanism, assumptions, guarantees, complexity and experimental baselines; record contradictions.",
            "searches":[],"errors":[]}
    for q in qs:
        try: report["searches"].append(retrieve(q,limit))
        except (OSError,ValueError) as e: report["errors"].append({"query":q,"error":str(e)[:500]})
        a.output.write_text(json.dumps(report,indent=2)+"\n")
        time.sleep(2)
    print(json.dumps({"queries":len(qs),"completed":len(report["searches"]),"errors":len(report["errors"]),
                      "unique_dois":len({r["doi"] for s in report["searches"] for r in s["records"]}),
                      "novelty_status":"unassessed"},indent=2))
    return int(bool(report["errors"]))

if __name__=="__main__": raise SystemExit(main())
