#!/usr/bin/env python3
"""Publish matrix version 2 as a versioned amendment of the frozen v1 matrix.

The v1 matrix (`matrix.json`) is historical preregistration and is never rewritten. This script
loads it, repairs one malformed entry, annotates the two duplicate specifications, adds the
missing restoration-state forced-invalidation controls, tags each case with the scope its
conclusion may have, validates the schema of both versions and writes:

  matrix_v2.json            the amended matrix (new hash, new file)
  raw/matrix-report.json    schema validation, deduplication and amendment report
"""
import copy
import hashlib
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
V1 = HERE / "matrix.json"
V2 = HERE / "matrix_v2.json"
REPORT = HERE / "raw" / "matrix-report.json"

CONTROLS = {"positive_hit", "forced_invalidation", "hypothesis_probe", "isolation", "planted_mismatch"}
PREDICTION_DECISIONS = {"HIT", "DEOPT", "MISS"}
PREDICTION_OBSERVATIONS = {"same", "mode", "differs"}
FAMILIES = {
    "path_aliases", "rename_unlink_recreate", "descriptor_identity", "read_write_ordering",
    "metadata_control_flow", "negative_lookups", "runtime_contract", "hidden_userspace",
    "multiple_candidates", "restoration_state", "process_attributes",
}


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def new_case(identifier, family, argv, prestate, mutation, prediction, hypothesis, control, notes):
    return {
        "id": identifier,
        "family": family,
        "seed": 20261207,
        "hypothesis": hypothesis,
        "control": control,
        "command": {"argv": argv, "cwd": ".", "guard_mode": "strict", "contract": None},
        "runtime": {"env": {}, "umask": 0o022, "nofile": None, "stdin": {"kind": "devnull"}},
        "prestate": prestate,
        "mutation": mutation,
        "prediction": prediction,
        "notes": notes,
        "equivalence_scope": "native",
    }


def base_prestate():
    return {
        "dirs": [{"path": "sub", "mode": 0o755}],
        "files": [{"path": "input.txt", "data": "alpha\n", "mode": 0o644, "mtime": 1577836800}],
        "symlinks": [{"path": "link", "target": "input.txt"}],
        "hardlinks": [],
    }


def validate(cases, label):
    """Structured schema check. Returns a list of human-readable problems."""
    problems = []
    identifiers = set()
    required = ("id", "family", "seed", "hypothesis", "control", "command", "runtime",
                "prestate", "mutation", "prediction")
    for index, case in enumerate(cases):
        where = f"{label}[{index}] {case.get('id', '<missing id>')}"
        for field in required:
            if field not in case:
                problems.append(f"{where}: missing field {field}")
        if case.get("id") in identifiers:
            problems.append(f"{where}: duplicate id")
        identifiers.add(case.get("id"))
        if case.get("family") not in FAMILIES:
            problems.append(f"{where}: unknown family {case.get('family')!r}")
        if case.get("control") not in CONTROLS:
            problems.append(f"{where}: control is not a structured value: {case.get('control')!r}")
        command = case.get("command") or {}
        if not isinstance(command.get("argv"), list) or not command["argv"]:
            problems.append(f"{where}: command.argv must be a non-empty list")
        if command.get("guard_mode") not in ("strict", "fast"):
            problems.append(f"{where}: guard_mode must be strict or fast")
        runtime = case.get("runtime") or {}
        if not isinstance(runtime.get("umask"), int):
            problems.append(f"{where}: runtime.umask must be an integer")
        if runtime.get("nofile") is not None and not isinstance(runtime["nofile"], int):
            problems.append(f"{where}: runtime.nofile must be an integer or null")
        if not isinstance(runtime.get("stdin"), dict):
            problems.append(f"{where}: runtime.stdin must be an object")
        prestate = case.get("prestate") or {}
        for key in ("dirs", "files", "symlinks", "hardlinks"):
            if not isinstance(prestate.get(key), list):
                problems.append(f"{where}: prestate.{key} must be a list")
        prediction = case.get("prediction")
        if not isinstance(prediction, dict):
            problems.append(f"{where}: prediction must be an object, found {type(prediction).__name__}")
            continue
        if prediction.get("decision") not in PREDICTION_DECISIONS:
            problems.append(f"{where}: prediction.decision invalid: {prediction.get('decision')!r}")
        if prediction.get("warm") not in PREDICTION_DECISIONS:
            problems.append(f"{where}: prediction.warm invalid: {prediction.get('warm')!r}")
        if "observation" in prediction and prediction["observation"] not in PREDICTION_OBSERVATIONS:
            problems.append(f"{where}: prediction.observation invalid: {prediction['observation']!r}")
    return problems


def specification_key(case):
    return json.dumps(
        {
            "command": case["command"],
            "prestate": case["prestate"],
            "mutation": case["mutation"],
            "runtime": case["runtime"],
        },
        sort_keys=True,
    )


def duplicate_groups(cases):
    groups = {}
    for case in cases:
        groups.setdefault(specification_key(case), []).append(case["id"])
    return [members for members in groups.values() if len(members) > 1]


def main():
    v1_document = json.loads(V1.read_text())
    cases = copy.deepcopy(v1_document["cases"])
    by_id = {case["id"]: case for case in cases}

    v1_problems = validate(v1_document["cases"], "v1")
    v1_duplicates = duplicate_groups(v1_document["cases"])

    amendments = []

    # ---- repair the malformed entry (its control/prediction fields hold prose and the family
    # hypothesis respectively, because the original generator dropped one positional argument).
    rename11 = by_id["RENAME-11"]
    dropped_prose = rename11["control"] if isinstance(rename11["control"], str) else ""
    dropped_hypothesis = rename11["prediction"] if isinstance(rename11["prediction"], str) else ""
    rename11["control"] = "positive_hit"
    rename11["prediction"] = {"warm": "HIT", "decision": "HIT", "observation": "same"}
    if dropped_hypothesis:
        rename11["hypothesis"] = dropped_hypothesis
    rename11["notes"] = dropped_prose
    amendments.append({
        "case": "RENAME-11",
        "change": "structured control and prediction restored",
        "reason": "v1 stored the family hypothesis in prediction and the note in control",
        "v1_control": dropped_prose,
        "v1_prediction": dropped_hypothesis,
    })

    # ---- annotate duplicate specifications; the cases themselves are unchanged.
    for members in v1_duplicates:
        for duplicate in members[1:]:
            by_id[duplicate]["duplicate_of"] = members[0]
            amendments.append({
                "case": duplicate,
                "change": "annotated duplicate_of",
                "reason": f"identical specification to {members[0]}",
            })

    # ---- scopes: a native oracle can support identity isolation, not controlled equivalence.
    scopes = {
        "CONTRACT-01": ("controlled_unverified",
                        "controlled record; a native oracle cannot certify controlled semantics"),
        "CONTRACT-02": ("identity_isolation",
                        "conclusion limited to identity isolation between native and controlled"),
        "CONTRACT-06": ("identity_isolation",
                        "conclusion limited to identity isolation between controlled and native"),
    }
    for case in cases:
        case.setdefault("equivalence_scope", "native")
    for identifier, (scope, reason) in scopes.items():
        by_id[identifier]["equivalence_scope"] = scope
        amendments.append({"case": identifier, "change": f"equivalence_scope={scope}",
                           "reason": reason})

    # ---- addition 1: forced invalidation after a successful warm hit (directory destination).
    cases.append(new_case(
        "RESTORE-11", "restoration_state",
        ["create_out", "out.txt", "payload"],
        base_prestate(),
        {"remove": ["out.txt"], "dirs": [{"path": "out.txt", "mode": 0o755}]},
        {"warm": "HIT", "decision": "DEOPT"},
        "A recorded producer must not replay when its destination pre-state class changed.",
        "forced_invalidation",
        "Added by amendment 2: the restoration family had no forced invalidation after a hit.",
    ))
    amendments.append({"case": "RESTORE-11", "change": "added",
                       "reason": "restoration-state family lacked a forced-invalidation control after a successful warm hit"})

    # ---- addition 2: forced invalidation after a hit (destination became a symlink).
    cases.append(new_case(
        "RESTORE-12", "restoration_state",
        ["create_out", "out.txt", "payload"],
        base_prestate(),
        {"remove": ["out.txt"], "symlinks": [{"path": "out.txt", "target": "redirected-target"}]},
        {"warm": "HIT", "decision": "DEOPT"},
        "A recorded producer must not write through a destination that became a symlink.",
        "forced_invalidation",
        "Added by amendment 2: destination type change after a hit.",
    ))
    amendments.append({"case": "RESTORE-12", "change": "added",
                       "reason": "destination type change after a successful warm hit"})

    v2_document = {
        "matrix_version": 2,
        "seed": v1_document["seed"],
        "amends": "matrix.json",
        "amends_sha256": sha256_file(V1),
        "amendment_policy": "v1 is historical preregistration; v2 is a separately hashed amendment",
        "amendments": amendments,
        "frozen": True,
        "case_count": len(cases),
        "distinct_specifications": len({specification_key(case) for case in cases}),
        "families": sorted({case["family"] for case in cases}),
        "cases": cases,
    }

    v2_problems = validate(cases, "v2")
    v2_duplicates = duplicate_groups(cases)

    V2.write_text(json.dumps(v2_document, indent=1, sort_keys=True) + "\n")

    report = {
        "v1": {
            "path": "matrix.json",
            "sha256": sha256_file(V1),
            "case_count": len(v1_document["cases"]),
            "distinct_specifications": len({specification_key(c) for c in v1_document["cases"]}),
            "duplicate_groups": v1_duplicates,
            "schema_problems": v1_problems,
        },
        "v2": {
            "path": "matrix_v2.json",
            "sha256": sha256_file(V2),
            "case_count": len(cases),
            "distinct_specifications": v2_document["distinct_specifications"],
            "duplicate_groups": v2_duplicates,
            "schema_problems": v2_problems,
        },
        "amendments": amendments,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")

    print(f"v1: {len(v1_document['cases'])} cases, "
          f"{report['v1']['distinct_specifications']} distinct, "
          f"{len(v1_problems)} schema problems, duplicate groups {v1_duplicates}")
    for problem in v1_problems[:5]:
        print(f"  v1 problem: {problem}")
    print(f"v2: {len(cases)} cases, {v2_document['distinct_specifications']} distinct, "
          f"{len(v2_problems)} schema problems, duplicate groups {v2_duplicates}")
    for problem in v2_problems:
        print(f"  v2 problem: {problem}")
    print(f"amendments: {len(amendments)} -> {REPORT}")
    if v2_problems:
        raise SystemExit("v2 matrix failed schema validation")


if __name__ == "__main__":
    main()
