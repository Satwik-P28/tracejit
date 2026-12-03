#!/usr/bin/env python3
"""Independently reconcile the pinned legacy correction log and its report.

Three historical same-status entries are explicit reaffirmation/amendments,
not relabelings. Validate exact pinned records, including evidence locators
(not covered by the legacy entry hash), and retain the original audit result.
This checks record integrity, not mathematical validity of any historical proof.
"""
import argparse
import ast
import copy
import hashlib
import json
from pathlib import Path

PIN = "07f1c76d07f23c5a22982cf49bc6675566d3d732"
RECORD_KINDS = {"N15-1": "reaffirmation", "Lemma A2": "amendment", "Lemma D5": "amendment"}

def expected_rows(source):
    tree = ast.parse(source.read_text(encoding="utf-8"))
    rows = [ast.literal_eval(n.value) for n in tree.body
            if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
            and n.target.id == "PHASE15_RELABELLING"]
    if len(rows) != 1 or len(rows[0]) != 8:
        raise ValueError("unexpected pinned correction registry")
    result = []
    for row in rows[0]:
        payload = {"subject": row["subject"], "previous": row["previous_status"],
                   "corrected": row["corrected_status"], "reason": row["reason"]}
        digest = hashlib.blake2b(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=True).encode(), digest_size=32).hexdigest()
        result.append({"kind": "correction", "schema_version": 1, **row,
                       "recorded_at": "2026-12-01", "entry_hash": digest})
    return result

def validate(rows, expected, reports):
    # Full equality catches missing, additional, reordered, changed-evidence or duplicate records.
    if rows != expected:
        raise ValueError("correction ledger differs from exact pinned registry")
    if len({r["entry_hash"] for r in rows}) != len(rows):
        raise ValueError("duplicate correction hash")
    same = [r for r in rows if r["previous_status"] == r["corrected_status"]]
    if set(r["subject"] for r in same) != set(RECORD_KINDS):
        raise ValueError("unexpected same-status amendment")
    count = 0
    legacy = []
    for report in reports:
        for cycle in report["results"]:
            for task in cycle["executed"]:
                if task["task"] != "report":
                    continue
                if task["outcome"] != "ok":
                    raise ValueError("report task failed")
                a = task["result"]["corrections"]["audit"]
                if (a["entries"] != len(rows) or a["subjects"] != len({r["subject"] for r in rows})
                        or a["nop_changes"] != same or a["ok"] is not False):
                    raise ValueError("unexpected legacy correction audit or inconsistent ledger")
                legacy.append(a)
                count += 1
    if not count:
        raise ValueError("no executed correction report")
    return {"ok": True, "entries": len(rows), "reports_checked": count,
            "same_status_classifications": RECORD_KINDS,
            "legacy_audits": legacy,
            "scope": "exact pinned correction record reconciliation, not proof verification"}

def self_test(expected):
    same = [r for r in expected if r["previous_status"] == r["corrected_status"]]
    a = {"entries": len(expected), "subjects": len({r["subject"] for r in expected}),
         "nop_changes": same, "ok": False}
    reports = [{"results": [{"executed": [{"task": "report", "outcome": "ok",
                 "result": {"corrections": {"audit": a}}}]}]}]
    assert validate(expected, expected, reports)["ok"]
    bad = copy.deepcopy(expected)
    bad[0]["evidence"] = {}
    for rows, rep in [(expected[:-1], reports), (expected + expected[:1], reports),
                      (bad, reports), (expected, []),
                      (expected, [{"results": [{"executed": []}]}])]:
        try:
            validate(rows, expected, rep)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid record/report accepted")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("reports", nargs="+", type=Path)
    a = p.parse_args()
    try:
        expected = expected_rows(a.root / "tj_evolve/evidence.py")
        self_test(expected)
        rows = [json.loads(l) for l in (a.root / "corrections/phase15_corrections.jsonl").read_text().splitlines() if l.strip()]
        result = validate(rows, expected, [json.loads(r.read_text()) for r in a.reports])
    except (ValueError, OSError, KeyError, TypeError, AssertionError) as exc:
        result = {"ok": False, "error": str(exc), "scope": "correction integrity"}
    a.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k:v for k,v in result.items() if k != "legacy_audits"}, sort_keys=True))
    return 0 if result["ok"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
