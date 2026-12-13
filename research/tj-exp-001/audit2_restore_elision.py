#!/usr/bin/env python3
"""TJ-EXP-001 Audit 2: restore elision (H2).

For every committed hit whose record has an output, compares the destination state
at hit time (pre_decision_state) with the recorded post-state (cached_workspace).
A case matches when every output path matches on content hash and the metadata the
restore would set.

Read-only over the committed corpus. See research/tj-exp-001-protocol.md §4.
"""

import argparse
import json
import os
import sys
from collections import Counter, defaultdict

COMPARE_FIELDS = ("type", "sha256", "mode", "uid", "gid", "atime_ns", "mtime_ns")


def entry_matches(pre, post):
    if pre is None or post is None:
        return False, ["missing"]
    diff = [f for f in COMPARE_FIELDS if pre.get(f) != post.get(f)]
    return (not diff), diff


def oracle_output_paths(prestate, oracle, cached):
    """Output paths from the native oracle only (protocol amendment 1).

    Independent of the cache decision and of the post-hit state: a path counts when
    the native run created or changed it, and it still exists after the hit.
    """
    paths = []
    for path, native in oracle.items():
        pre = prestate.get(path)
        if pre is None or any(pre.get(f) != native.get(f) for f in COMPARE_FIELDS):
            if path in cached:
                paths.append(path)
    return sorted(paths)


def run_label_decision(case):
    runs = case.get("runs") or {}
    decision = runs.get("decision")
    if not isinstance(decision, dict):
        return None
    return (decision.get("raw") or {}).get("cache_decision")


def workload_of(case):
    command = case.get("command") or {}
    argv = command.get("argv") or []
    return " ".join(argv) if argv else str(case.get("id"))


def audit_case(case, has_written_paths):
    prestate = case.get("pre_decision_state") or {}
    cached = case.get("cached_workspace") or {}
    if has_written_paths:
        outputs = list(case.get("written_paths") or [])
        derivation = "recorded"
    else:
        outputs = oracle_output_paths(prestate, case.get("oracle_workspace") or {}, cached)
        derivation = "oracle"
    matches, details = True, {}
    for path in outputs:
        ok, diff = entry_matches(prestate.get(path), cached.get(path))
        matches = matches and ok
        if not ok:
            details[path] = diff
    mutated = list(case.get("mutation") or {}) if isinstance(case.get("mutation"), dict) else []
    mutated_paths = set()
    if isinstance(case.get("mutation"), dict):
        for f in case["mutation"].get("files") or []:
            if isinstance(f, dict) and "path" in f:
                mutated_paths.add(f["path"])
    output_mutated = bool(set(outputs) & mutated_paths) or any(
        prestate.get(p) is None for p in outputs
    )
    return {
        "id": case.get("id"),
        "family": case.get("family"),
        "workload": workload_of(case),
        "outputs": outputs,
        "derivation": derivation,
        "all_match": matches,
        "non_matching": details,
        "output_mutated": output_mutated,
        "mutation_keys": sorted(case["mutation"].keys()) if isinstance(case.get("mutation"), dict) else [],
        "mutated_paths": sorted(mutated_paths),
    }


def consistency_check(cases_with_written_paths):
    agree = disagree = 0
    examples = []
    for case in cases_with_written_paths:
        recorded = sorted(case.get("written_paths") or [])
        derived = oracle_output_paths(
            case.get("prestate") or {},
            case.get("oracle_workspace") or {},
            case.get("cached_workspace") or {},
        )
        if recorded == derived:
            agree += 1
        else:
            disagree += 1
            if len(examples) < 5:
                examples.append({"id": case.get("id"), "recorded": recorded, "derived": derived})
    return {"agree": agree, "disagree": disagree, "examples": examples}


def summarise(population, label):
    n = len(population)
    matching = sum(1 for c in population if c["all_match"])
    mutated = [c for c in population if c["output_mutated"]]
    mutated_matching = sum(1 for c in mutated if c["all_match"])
    by_workload = defaultdict(lambda: [0, 0])
    by_family = defaultdict(lambda: [0, 0])
    for c in population:
        by_workload[c["workload"]][1] += 1
        by_workload[c["workload"]][0] += 1 if c["all_match"] else 0
        by_family[str(c["family"])][1] += 1
        by_family[str(c["family"])][0] += 1 if c["all_match"] else 0
    return {
        "corpus": label,
        "cases_in_population": n,
        "cases_matching": matching,
        "e_all": (matching / n) if n else None,
        "cases_output_mutated": len(mutated),
        "cases_output_mutated_matching": mutated_matching,
        "e_output_mutated": (mutated_matching / len(mutated)) if mutated else None,
        "per_workload": {k: {"matching": v[0], "cases": v[1]} for k, v in by_workload.items()},
        "per_family": {k: {"matching": v[0], "cases": v[1]} for k, v in by_family.items()},
        "decidable": n >= 10,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    results = []
    pooled = []
    for path in args.corpus:
        cases = [json.loads(line) for line in open(path) if line.strip()]
        has_written = any("written_paths" in c for c in cases[:1])
        decisions = Counter(run_label_decision(c) for c in cases)
        reused = [c for c in cases if run_label_decision(c) == "Reused"]
        population, no_outputs = [], 0
        for case in reused:
            entry = audit_case(case, has_written)
            if not entry["outputs"]:
                no_outputs += 1
                continue
            population.append(entry)
        summary = summarise(population, os.path.relpath(path))
        summary.update(
            {
                "cases": len(cases),
                "decision_labels": dict(decisions),
                "cases_with_reused_decision": len(reused),
                "excluded_empty_output_cases": no_outputs,
                "has_recorded_written_paths": has_written,
                "consistency_recorded_vs_derived": (
                    consistency_check([c for c in cases if "written_paths" in c])
                    if has_written
                    else None
                ),
                "population_cases": population,
            }
        )
        results.append(summary)
        pooled.extend((os.path.relpath(path), c) for c in population)

    pooled_entries = [c for _, c in pooled]
    pooled_summary = summarise(pooled_entries, "pooled (all corpora)")

    out = {
        "protocol": "research/tj-exp-001-protocol.md",
        "audit": "2 restore elision (H2)",
        "compare_fields": list(COMPARE_FIELDS),
        "population_rule": "runs.decision.raw.cache_decision == Reused, with a non-empty output-path set (recorded written_paths, else the oracle derivation of protocol amendment 1)",
        "corpora": results,
        "pooled": pooled_summary,
        "verdict_input": {
            "break_even": 0.10,
            "e_pooled": pooled_summary["e_all"],
            "e_output_mutated": pooled_summary["e_output_mutated"],
        },
    }
    with open(args.out, "w") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(pooled_summary, indent=2))
    for r in results:
        print(
            f"{r['corpus']}: cases={r['cases']} reused={r['cases_with_reused_decision']} "
            f"population={r['cases_in_population']} matching={r['cases_matching']} "
            f"e={r['e_all']} decidable={r['decidable']} empty_output={r['excluded_empty_output_cases']}"
        )


if __name__ == "__main__":
    sys.exit(main())
