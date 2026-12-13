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

MATCH_RULES = {
    "strict": ("type", "sha256", "mode", "uid", "gid", "atime_ns", "mtime_ns"),
    "content_owner": ("type", "sha256", "mode", "uid", "gid"),
    "content_only": ("type", "sha256"),
}


def entry_matches(pre, post, fields=COMPARE_FIELDS):
    if pre is None or post is None:
        return False, ["missing"]
    diff = [f for f in fields if pre.get(f) != post.get(f)]
    return (not diff), diff


ORACLE_CHANGE_FIELDS = ("type", "sha256", "mode", "uid", "gid")


def oracle_output_paths(prestate, oracle, cached):
    """Output paths from the native oracle only (protocol amendments 1 and 3).

    Independent of the cache decision and of the post-hit state: a path counts when
    the native run created it or changed its type, content, mode or owner, and it
    still exists after the hit. Timestamps are excluded, because a read changes atime
    and would otherwise make every input look like an output.
    """
    paths = []
    for path, native in oracle.items():
        pre = prestate.get(path)
        if pre is None or any(pre.get(f) != native.get(f) for f in ORACLE_CHANGE_FIELDS):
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
    details = {}
    field_hits = Counter()
    rule_matches = {name: True for name in MATCH_RULES}
    for path in outputs:
        ok, diff = entry_matches(prestate.get(path), cached.get(path))
        if not ok:
            details[path] = diff
            for f in diff:
                field_hits[f] += 1
        for name, fields in MATCH_RULES.items():
            rule_ok, _ = entry_matches(prestate.get(path), cached.get(path), fields)
            rule_matches[name] = rule_matches[name] and rule_ok
    matches = rule_matches["strict"]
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
        "matches": rule_matches,
        "differing_fields": dict(field_hits),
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
    mutated = [c for c in population if c["output_mutated"]]
    field_hits = Counter()
    cases_with_field = Counter()
    for c in population:
        for f, count in c["differing_fields"].items():
            field_hits[f] += count
            cases_with_field[f] += 1

    result = {
        "corpus": label,
        "cases_in_population": n,
        "cases_output_mutated": len(mutated),
        "decidable": n >= 10,
        "differing_fields_per_output": dict(field_hits),
        "cases_with_differing_field": dict(cases_with_field),
    }
    for rule in MATCH_RULES:
        matching = sum(1 for c in population if c["matches"][rule])
        mutated_matching = sum(1 for c in mutated if c["matches"][rule])
        result[rule] = {
            "cases_matching": matching,
            "e_all": (matching / n) if n else None,
            "cases_output_mutated_matching": mutated_matching,
            "e_output_mutated": (mutated_matching / len(mutated)) if mutated else None,
            "per_family": {
                fam: {
                    "matching": sum(
                        1 for c in population if str(c["family"]) == fam and c["matches"][rule]
                    ),
                    "cases": sum(1 for c in population if str(c["family"]) == fam),
                }
                for fam in sorted({str(c["family"]) for c in population})
            },
            "per_workload": {
                wl: {
                    "matching": sum(
                        1 for c in population if c["workload"] == wl and c["matches"][rule]
                    ),
                    "cases": sum(1 for c in population if c["workload"] == wl),
                }
                for wl in sorted({c["workload"] for c in population})
            },
        }
    result["cases_matching"] = result["strict"]["cases_matching"]
    result["e_all"] = result["strict"]["e_all"]
    return result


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
        "match_rules": {k: list(v) for k, v in MATCH_RULES.items()},
        "population_rule": "runs.decision.raw.cache_decision == Reused, with a non-empty output-path set (recorded written_paths, else the oracle derivation of protocol amendment 1)",
        "corpora": results,
        "pooled": pooled_summary,
        "verdict_input": {
            "break_even": 0.10,
            "decision_rule_metric": "content_owner",
            "e_pooled": {rule: pooled_summary[rule]["e_all"] for rule in MATCH_RULES},
            "e_output_mutated": {
                rule: pooled_summary[rule]["e_output_mutated"] for rule in MATCH_RULES
            },
            "kill_if_all_below": 0.10,
        },
    }
    with open(args.out, "w") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(
        json.dumps(
            {
                "population": pooled_summary["cases_in_population"],
                "output_mutated": pooled_summary["cases_output_mutated"],
                "differing_fields": pooled_summary["differing_fields_per_output"],
                "rules": {
                    rule: {
                        "matching": pooled_summary[rule]["cases_matching"],
                        "e": pooled_summary[rule]["e_all"],
                        "mutated_matching": pooled_summary[rule]["cases_output_mutated_matching"],
                        "e_mutated": pooled_summary[rule]["e_output_mutated"],
                    }
                    for rule in MATCH_RULES
                },
            },
            indent=2,
        )
    )
    for r in results:
        parts = " ".join(
            f"{rule}:{r[rule]['cases_matching']}/{r['cases_in_population']}" for rule in MATCH_RULES
        )
        print(
            f"{r['corpus']}: cases={r['cases']} reused={r['cases_with_reused_decision']} "
            f"population={r['cases_in_population']} {parts} decidable={r['decidable']} "
            f"empty_output={r['excluded_empty_output_cases']}"
        )


if __name__ == "__main__":
    sys.exit(main())
