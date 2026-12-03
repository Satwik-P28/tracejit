#!/usr/bin/env python3
"""Validate append-only research receipts, not the truth of scientific claims.

This is a structural gate. Actual artifact bytes, executed jobs, independent
oracles and literature must still be independently reviewed before promotion.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path("research/claims")
STAGES = ("PROPOSED", "ASSIGNED", "IMPLEMENTED", "EXECUTED", "VERIFIED",
          "REPRODUCED", "PROMOTED")
PROTOCOL = ("hypothesis", "scope", "baseline", "oracle", "acceptance", "budget",
            "partition", "stopping_rule", "reproduction")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
IDENT = re.compile(r"RQ-[A-Z0-9-]{3,64}")
ROLES = {"manager", "algorithm", "verification", "proof", "publication", "human"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def positive(value):
    return type(value) is int and value > 0


def exact(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def protocol_digest(protocol):
    return hashlib.sha256(json.dumps(protocol, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def evidence(event, candidate, protocol):
    e = event.get("evidence")
    require(isinstance(e, dict), "missing evidence")
    require(e.get("candidate_sha") == candidate and e.get("protocol_sha256") == protocol,
            "candidate/protocol mismatch")
    require(exact(e.get("execution_sha"), SHA), "execution SHA required")
    for key in ("run_id", "job_id", "artifact_id"):
        require(positive(e.get(key)), "missing positive " + key)
    require(exact(e.get("artifact_sha256"), DIGEST), "missing artifact SHA256")
    require(nonempty(e.get("command")), "missing reproduction command")
    require(e.get("executed") is True, "skipped/nonexecuted evidence")
    require(e.get("result") == "passed", "failed evidence cannot advance")
    return e


def validate(doc):
    require(isinstance(doc, dict) and set(doc) == {"version","task","protocol","events"},
            "invalid receipt document keys")
    require(type(doc["version"]) is int and doc["version"] == 1, "invalid version")
    task = doc["task"]
    require(isinstance(task, dict) and exact(task.get("id"), IDENT), "invalid task ID")
    require(positive(task.get("issue")) and exact(task.get("base_sha"), SHA),
            "issue/base revision required")
    require(nonempty(task.get("branch")) and nonempty(task.get("path")), "missing continuation locator")
    p = doc["protocol"]
    require(isinstance(p, dict) and set(p) == set(PROTOCOL), "protocol fields missing")
    require(all(nonempty(p[k]) for k in PROTOCOL), "empty protocol field")
    digest = protocol_digest(p)
    events = doc["events"]
    require(isinstance(events, list) and events, "missing event history")
    stage = -1
    owner = author = candidate = None
    terminal = False
    run_ids = set()
    for seq, e in enumerate(events, 1):
        require(isinstance(e, dict) and type(e.get("seq")) is int and e["seq"] == seq,
                "noncontiguous sequence")
        require(e.get("actor") in ROLES and nonempty(e.get("next_action")), "actor/next action missing")
        require(not terminal, "terminal task cannot be rewritten")
        state = e.get("state")
        if state == "BLOCKED":
            require(stage >= 0 and nonempty(e.get("attempted_action"))
                    and nonempty(e.get("error")), "blocker requires actual attempt/error")
            continue
        if state == "REJECTED":
            require(stage >= 1 and nonempty(e.get("reason")), "rejection requires reason")
            terminal = True
            continue
        require(stage + 1 < len(STAGES) and state == STAGES[stage+1],
                "skipped or regressed stage")
        stage += 1
        if state == "ASSIGNED":
            owner = e.get("owner")
            require(owner in ROLES and e["actor"] in {"manager","human"}, "invalid assignment")
        elif state == "IMPLEMENTED":
            author = e["actor"]
            require(author == owner and exact(e.get("candidate_sha"), SHA)
                    and positive(e.get("pr")), "implementation requires owner, commit, PR")
            candidate = e["candidate_sha"]
        elif state in {"EXECUTED","VERIFIED","REPRODUCED"}:
            ev = evidence(e,candidate,digest)
            require(ev["run_id"] not in run_ids, "reuse of execution run")
            run_ids.add(ev["run_id"])
            if state in {"VERIFIED","REPRODUCED"}:
                require(e["actor"] != author, "candidate author cannot self-verify")
            if state == "VERIFIED":
                require(nonempty(e.get("independent_oracle"))
                        and positive(e.get("negative_controls"))
                        and type(e.get("mismatches")) is int and e["mismatches"] == 0,
                        "independent oracle and nonvacuous negative controls required")
            if state == "REPRODUCED":
                require(e.get("clean_environment") is True
                        and nonempty(e.get("environment_sha256"))
                        and exact(e.get("environment_sha256"), DIGEST)
                        and nonempty(e.get("confirmation_scope")),
                        "clean replay and explicit confirmation scope required")
        elif state == "PROMOTED":
            require(e["actor"] in {"manager","human"} and e["actor"] != author,
                    "promotion requires independent integration review")
            require(nonempty(e.get("claim")) and nonempty(e.get("limitations"))
                    and nonempty(e.get("prior_art")) and nonempty(e.get("novelty_disposition"))
                    and e.get("external_replication") is False,
                    "bounded claim, limitations, prior art; no external replication assertion")
            terminal = True
    return {"id":task["id"],"stage":STAGES[stage],"events":len(events),
            "terminal":terminal,"last_disposition":events[-1]["state"],
            "protocol_sha256":digest}


def append_only(old, new):
    require(all(old[k] == new[k] for k in ("version","task","protocol")),
            "frozen task/protocol changed; create a new task instead")
    require(new["events"][:len(old["events"])] == old["events"],
            "historical event deleted or rewritten")


def read_json(raw):
    def unique(items):
        result = {}
        for k,v in items:
            require(k not in result, "duplicate JSON key")
            result[k] = v
        return result
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite JSON")))


def audit(base=None):
    paths = sorted(ROOT.glob("*.json"))
    require(bool(paths), "empty claim queue")
    docs = {}
    for path in paths:
        require(not path.is_symlink() and path.is_file(), "unsafe manifest")
        doc = read_json(path.read_text())
        result = validate(doc)
        require(path.stem == result["id"] and result["id"] not in docs, "duplicate/mismatched task ID")
        docs[result["id"]] = doc
    if base:
        require(exact(base,SHA), "base must be exact commit SHA")
        names = subprocess.check_output(["git","ls-tree","-r","--name-only",base,"--",str(ROOT)],
                                         text=True).splitlines()
        for name in names:
            path = Path(name)
            if path.parent != ROOT or path.suffix != ".json":
                continue
            old = read_json(subprocess.check_output(["git","show",base+":"+name],text=True))
            validate(old)
            require(path.stem in docs, "historical task removed")
            append_only(old, docs[path.stem])
    return [validate(doc) for doc in docs.values()]


class Controls(unittest.TestCase):
    def setUp(self):
        self.p = {k:"explicit "+k for k in PROTOCOL}
        self.d = {"version":1,"task":{"id":"RQ-TEST-001","issue":1,"base_sha":"a"*40,
                 "branch":"research/test","path":"script.py"},"protocol":self.p,
                 "events":[{"seq":1,"actor":"manager","state":"PROPOSED","next_action":"assign"},
                           {"seq":2,"actor":"manager","state":"ASSIGNED","owner":"algorithm",
                            "next_action":"implement"}]}
        self.c = "b"*40

    def add(self,state,actor,**extra):
        self.d["events"].append(dict(seq=len(self.d["events"])+1,state=state,actor=actor,
                                     next_action="next operation",**extra))

    def ev(self,run):
        return dict(candidate_sha=self.c,protocol_sha256=protocol_digest(self.p),
                    execution_sha="c"*40,run_id=run,job_id=run+100,artifact_id=run+200,
                    artifact_sha256="d"*64,command="python test.py",executed=True,result="passed")

    def implementation(self):
        self.add("IMPLEMENTED","algorithm",candidate_sha=self.c,pr=42)

    def complete(self):
        self.implementation()
        self.add("EXECUTED","algorithm",evidence=self.ev(1))
        self.add("VERIFIED","verification",evidence=self.ev(2),independent_oracle="separate reference",
                 negative_controls=2,mismatches=0)
        self.add("REPRODUCED","proof",evidence=self.ev(3),clean_environment=True,
                 environment_sha256="e"*64,confirmation_scope="fresh runner, same frozen input")

    def test_positive(self):
        self.complete()
        self.add("PROMOTED","manager",claim="bounded result",limitations="finite",
                 prior_art="comparison",novelty_disposition="unresolved",external_replication=False)
        self.assertEqual(validate(self.d)["stage"],"PROMOTED")

    def test_skip(self):
        self.add("VERIFIED","verification")
        with self.assertRaises(ValueError): validate(self.d)

    def test_no_write(self):
        self.add("IMPLEMENTED","algorithm",pr=2)
        with self.assertRaises(ValueError): validate(self.d)

    def test_self_verify(self):
        self.implementation()
        self.add("EXECUTED","algorithm",evidence=self.ev(1))
        self.add("VERIFIED","algorithm",evidence=self.ev(2),independent_oracle="reference",
                 negative_controls=1,mismatches=0)
        with self.assertRaises(ValueError): validate(self.d)

    def test_reused_run(self):
        self.complete()
        self.d["events"][-1]["evidence"]["run_id"]=2
        with self.assertRaises(ValueError): validate(self.d)

    def test_wrong_candidate(self):
        self.complete()
        self.d["events"][-1]["evidence"]["candidate_sha"]="f"*40
        with self.assertRaises(ValueError): validate(self.d)

    def test_skipped_execution(self):
        self.implementation()
        ev=self.ev(1); ev["executed"]=False
        self.add("EXECUTED","algorithm",evidence=ev)
        with self.assertRaises(ValueError): validate(self.d)

    def test_vacuous_controls(self):
        self.complete()
        self.d["events"][-2]["negative_controls"]=0
        with self.assertRaises(ValueError): validate(self.d)

    def test_rewrite(self):
        new=copy.deepcopy(self.d); new["events"][0]["next_action"]="rewritten"
        with self.assertRaises(ValueError): append_only(self.d,new)

    def test_protocol_mutation(self):
        new=copy.deepcopy(self.d); new["protocol"]["acceptance"]="weakened"
        with self.assertRaises(ValueError): append_only(self.d,new)

    def test_fake_blocker(self):
        self.add("BLOCKED","algorithm",error="hypothetical")
        with self.assertRaises(ValueError): validate(self.d)

    def test_duplicate_json(self):
        with self.assertRaises(ValueError): read_json('{"a":1,"a":2}')


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    parser.add_argument("--base")
    args=parser.parse_args()
    if args.self_test:
        suite=unittest.defaultTestLoader.loadTestsFromTestCase(Controls)
        raise SystemExit(0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1)
    print(json.dumps({"schema_only":True,"receipts":audit(args.base)},sort_keys=True,indent=2))
