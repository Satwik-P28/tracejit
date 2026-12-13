#!/usr/bin/env python3
"""TJ-EXP-001 Audit 1: key equivalence (H1).

Counts record pairs that differ ONLY in components the guard set compares exactly
(environment value, working directory, runtime identity, filesystem context).
Such a pair is a certain key miss today although every guard would have passed.

Read-only over the committed corpus. See research/tj-exp-001-protocol.md §3.
"""

import argparse
import glob
import gzip
import json
import os
import re
import sys

DEMOTABLE_RECORD = {"EnvironmentValue", "WorkingDirectory", "RuntimeIdentity", "FilesystemContext"}
DEMOTABLE_EXPLAIN = {"EnvironmentValue", "WorkingDirectory", "RuntimeIdentity", "filesystem statistics"}


def canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def decode_os(value):
    """Decode the project's serde form of OsString: {"Unix": [bytes]}."""
    if isinstance(value, dict) and "Unix" in value:
        return bytes(value["Unix"]).decode("utf-8", "surrogateescape")
    if isinstance(value, str):
        return value
    return canon(value)


def load_record(path):
    raw = gzip.open(path, "rb").read() if path.endswith(".gz") else open(path, "rb").read()
    return json.loads(raw)


def record_view(path):
    d = load_record(path)
    identity = d.get("identity") or {}
    entries = []
    for guard in d.get("guards") or []:
        kind = next(iter(guard))
        entries.append((kind, canon(guard)))
    return {
        "source": os.path.relpath(path),
        "exe_hash": canon(identity.get("executable_hash")),
        "argv": [decode_os(a) for a in identity.get("argv") or []],
        "contract": d.get("contract"),
        "cwd": identity.get("cwd"),
        "entries": entries,
        "classification": d.get("classification"),
    }


EXPLAIN_HEADER = re.compile(r"^([a-z][a-z ]+?)\s{2,}(.*)$")
GUARD_DETAIL = re.compile(r"^  ([A-Za-z][A-Za-z ]*?)( \{|$)")


def explain_view(path):
    text = open(path, "r", encoding="utf-8", errors="replace").read().splitlines()
    header = {}
    entries = []
    in_guard_detail = False
    for line in text:
        if line.strip() == "guard detail":
            in_guard_detail = True
            continue
        if in_guard_detail:
            if not line.startswith("  "):
                if line.strip():
                    in_guard_detail = False
                continue
            body = line.strip()
            kind = body.split(" {", 1)[0].strip()
            if kind.startswith("filesystem statistics"):
                kind = "filesystem statistics"
            entries.append((kind, body))
            continue
        m = EXPLAIN_HEADER.match(line)
        if m:
            header[m.group(1).strip()] = m.group(2).strip()
    exe_hash = None
    for kind, body in entries:
        if kind == "ExecutableHash":
            m = re.search(r"expected: Hash\(\[([^\]]*)\]\)", body)
            if m:
                exe_hash = canon([int(x) for x in m.group(1).split(",") if x.strip()])
            break
    command = header.get("command", "")
    return {
        "source": os.path.relpath(path),
        "exe_hash": exe_hash,
        "argv": command.split(" "),
        "contract": "<unknown>",
        "cwd": None,
        "entries": entries,
        "classification": header.get("classification"),
        "cache_decision": header.get("cache decision"),
    }


def split_entries(view, demotable):
    fixed, demotable_entries = [], []
    for kind, text in view["entries"]:
        (demotable_entries if kind in demotable else fixed).append(text)
    return fixed, demotable_entries


def count(views, demotable, label):
    groups = {}
    for view in views:
        key = (view["exe_hash"], tuple(view["argv"]), view["contract"])
        groups.setdefault(key, []).append(view)

    pairs_total = 0
    pairs_fixed_equal = 0
    fixed_mismatch = {}
    opportunities = []
    differing_components = {}
    for key, members in groups.items():
        fixed = [split_entries(v, demotable)[0] for v in members]
        demo = [split_entries(v, demotable)[1] for v in members]
        fixed_sorted = [sorted(f) for f in fixed]
        demo_sorted = [sorted(d) for d in demo]
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                pairs_total += 1
                if fixed_sorted[i] != fixed_sorted[j]:
                    diff_kinds = {
                        text.split(" {", 1)[0].split(" ")[0]
                        for text in set(fixed_sorted[i]) ^ set(fixed_sorted[j])
                    }
                    for k in diff_kinds:
                        fixed_mismatch[k] = fixed_mismatch.get(k, 0) + 1
                    continue
                pairs_fixed_equal += 1
                if demo_sorted[i] == demo_sorted[j]:
                    continue  # identical reuse state, not a conversion
                changed = sorted(set(demo_sorted[i]) ^ set(demo_sorted[j]))
                kinds = sorted({t.split(" {", 1)[0].split(" ")[0] for t in changed})
                for k in kinds:
                    differing_components[k] = differing_components.get(k, 0) + 1
                opportunities.append(
                    {
                        "group": {
                            "exe_hash": key[0],
                            "argv": list(key[1]),
                            "contract": key[2],
                        },
                        "records": [members[i]["source"], members[j]["source"]],
                        "differing_components": kinds,
                    }
                )

    return {
        "corpus": label,
        "records": len(views),
        "groups": len(groups),
        "max_group_size": max((len(m) for m in groups.values()), default=0),
        "groups_with_multiple_records": sum(1 for m in groups.values() if len(m) > 1),
        "group_sizes": sorted((len(m) for m in groups.values()), reverse=True),
        "pairs_total": pairs_total,
        "pairs_with_equal_fixed_guards": pairs_fixed_equal,
        "fixed_mismatch_by_kind": fixed_mismatch,
        "conversion_opportunities": len(opportunities),
        "differing_components_of_opportunities": differing_components,
        "degenerate": len(views) < 2 or max((len(m) for m in groups.values()), default=0) < 2,
        "opportunities": opportunities,
        "classifications": sorted({str(v["classification"]) for v in views}),
        "decisions": sorted({str(v.get("cache_decision")) for v in views if "cache_decision" in v}),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", nargs="*", default=[])
    ap.add_argument("--explain-dir", default=None)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    results = []
    for path in args.records:
        results.append(count([record_view(path)], DEMOTABLE_RECORD, os.path.relpath(path)))

    if args.explain_dir:
        paths = sorted(
            glob.glob(os.path.join(args.explain_dir, "**", "explain-*.txt"), recursive=True)
        )
        views = [explain_view(p) for p in paths]
        results.append(count(views, DEMOTABLE_EXPLAIN, "explain dumps (all)"))

    summary = {
        "protocol": "research/tj-exp-001-protocol.md",
        "audit": "1 key equivalence (H1)",
        "pairing_rule": "same (executable hash, argv, contract); equal multiset of non-demotable guard entries; differing demotable entries",
        "demotable": {"record": sorted(DEMOTABLE_RECORD), "explain": sorted(DEMOTABLE_EXPLAIN)},
        "corpora": results,
        "total_conversion_opportunities": sum(r["conversion_opportunities"] for r in results),
        "total_records": sum(r["records"] for r in results),
    }
    with open(args.out, "w") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "corpora"}, indent=2))
    for r in results:
        print(
            f"{r['corpus']}: records={r['records']} groups={r['groups']} "
            f"max_group={r['max_group_size']} pairs={r['pairs_total']} "
            f"fixed_equal={r['pairs_with_equal_fixed_guards']} "
            f"opportunities={r['conversion_opportunities']} degenerate={r['degenerate']}"
        )


if __name__ == "__main__":
    sys.exit(main())
