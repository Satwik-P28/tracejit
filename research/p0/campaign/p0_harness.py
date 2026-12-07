#!/usr/bin/env python3
"""Observation model, comparator and verdict accounting for the P0 campaign (version 2).

Design rules, each traceable to a review correction:

* verdict accounting is a set of independent fields, never an if/elif chain: a failed warm
  control cannot suppress a decision-stage divergence (review B1);
* the state comparator covers type, content, size, mode, ownership, link count, in-workspace
  hardlink topology and nanosecond timestamps, and never reports unreadable content as equal
  (review B3);
* timestamps are compared at nanosecond resolution, and ctime is the only excluded field, with
  the exclusion stated in the result (review B3);
* predictions are evaluated explicitly against the observed decision and observation
  (review B5).

Nothing here consults TraceJIT's classifier, guard list or cache.
"""
import collections
import hashlib
import json
import os

# Dimensions compared as part of the observation tuple.
CORE_STATE_FIELDS = ("type", "mode", "uid", "gid", "size", "target", "nlink", "links_in_workspace")
TIME_FIELDS = ("mtime_ns", "atime_ns")
EXCLUDED_TIME_FIELDS = ("ctime_ns",)


def sha256_file(path):
    """Hash a file without updating its atime where the kernel permits it.

    Measurement must not perturb the state it measures: a plain read updates atime, which made
    two hardlinked names report different access times inside a single manifest.
    """
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_NOATIME", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        descriptor = os.open(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def measure(root):
    """Describe the workspace as the harness sees it, without any TraceJIT involvement.

    A file the harness cannot read is recorded with `content_state: unverified`; it is never
    treated as content-equal to another unverified file.
    """
    entries = {}
    identity = {}

    def walk(directory, prefix):
        with os.scandir(directory) as iterator:
            for entry in sorted(iterator, key=lambda item: item.name):
                relative = prefix + entry.name
                info = entry.stat(follow_symlinks=False)
                common = {
                    "mode": info.st_mode & 0o7777,
                    "uid": info.st_uid,
                    "gid": info.st_gid,
                    "size": info.st_size,
                    "nlink": info.st_nlink,
                    "mtime_ns": info.st_mtime_ns,
                    "atime_ns": info.st_atime_ns,
                    "ctime_ns": info.st_ctime_ns,
                }
                if entry.is_symlink():
                    record = dict(common, type="symlink", target=os.readlink(entry.path),
                                  sha256=None, content_state="not-applicable")
                elif entry.is_dir(follow_symlinks=False):
                    record = dict(common, type="dir", target=None,
                                  sha256=None, content_state="not-applicable")
                else:
                    try:
                        content = sha256_file(entry.path)
                        state = "verified"
                    except PermissionError:
                        content = None
                        state = "unverified"
                    record = dict(common, type="file", target=None, sha256=content,
                                  content_state=state)
                entries[relative] = record
                if record["type"] != "dir":
                    key = (info.st_dev, info.st_ino)
                    identity.setdefault(key, []).append(relative)
                if record["type"] == "dir":
                    walk(entry.path, relative + "/")

    walk(root, "")
    for paths in identity.values():
        for relative in paths:
            entries[relative]["links_in_workspace"] = len(paths)
    for relative, record in entries.items():
        if record["type"] == "dir":
            record["links_in_workspace"] = 1
    return entries


def normalize_times(root, reference):
    """Copy the reference atime/mtime onto a reconstruction.

    The oracle must start from the same pre-state, so its timestamps are reproduced from the
    measured state instead of being left at reconstruction time. ctime cannot be reproduced by
    any user-space rebuild; it is recorded as excluded and no fixture observes it.
    """
    current = measure(root)
    normalized = []
    # Directories are stamped last and deepest-first: touching a child updates its parent's
    # mtime, so a directory normalised before its contents would not keep the reference time.
    ordered = sorted(
        reference.items(),
        key=lambda item: (item[1].get("type") == "dir", -item[0].count("/")),
    )
    for relative, wanted in ordered:
        present = current.get(relative)
        if present is None or present["type"] != wanted["type"]:
            continue
        if wanted["type"] == "file":
            if wanted["content_state"] == "verified" and present["sha256"] != wanted["sha256"]:
                continue
            if wanted["content_state"] == "unverified" and present["size"] != wanted["size"]:
                continue
        try:
            os.utime(os.path.join(root, relative),
                     ns=(wanted["atime_ns"], wanted["mtime_ns"]),
                     follow_symlinks=False)
            normalized.append(relative)
        except OSError:
            pass
    return normalized


def compare_states(reference, candidate):
    """Diff two measured workspaces.

    Returns core differences (which make an observation unequal), time differences (reported
    separately) and paths whose content could not be verified on both sides (never equality).
    """
    differences = {}
    time_differences = {}
    unverified_content = []
    for relative in sorted(set(reference) | set(candidate)):
        left = reference.get(relative)
        right = candidate.get(relative)
        if left is None or right is None:
            differences[relative] = {
                "presence": {"reference": left is not None, "candidate": right is not None}
            }
            continue
        entry = {}
        for field in CORE_STATE_FIELDS:
            if left.get(field) != right.get(field):
                entry[field] = {"reference": left.get(field), "candidate": right.get(field)}
        if left["type"] == "file":
            if left["content_state"] == "verified" and right["content_state"] == "verified":
                if left["sha256"] != right["sha256"]:
                    entry["sha256"] = {"reference": left["sha256"], "candidate": right["sha256"]}
            else:
                unverified_content.append(relative)
        if entry:
            differences[relative] = entry
        times = {}
        for field in TIME_FIELDS:
            if left.get(field) != right.get(field):
                times[field] = {"reference": left.get(field), "candidate": right.get(field)}
        if times:
            time_differences[relative] = times
    return {
        "differences": differences,
        "time_differences": time_differences,
        "unverified_content": unverified_content,
        "excluded_fields": list(EXCLUDED_TIME_FIELDS),
    }


def compare_observations(cached, oracle):
    """Compare the observation TraceJIT exposed with the fresh-execution oracle's.

    `cached` and `oracle` are `{"stdout", "stderr", "exit", "manifest"}`. Time differences are
    never folded into the verdict: a restored file carries its recorded mtime by design
    (contract section 8). They are reported, and a difference on a path whose content, size and
    mode match is labelled as a restored-output-mtime candidate.
    """
    result = {
        "stream_differences": {},
        "state": None,
        "status": "matches",
        "time_differences": {},
        "unverified_content": [],
        "restored_mtime_candidates": [],
        "atime_only_differences": [],
        "excluded_fields": list(EXCLUDED_TIME_FIELDS),
    }
    if cached["stdout"] != oracle["stdout"]:
        result["stream_differences"]["stdout"] = {
            "cached_sha256": hashlib.sha256(cached["stdout"]).hexdigest(),
            "oracle_sha256": hashlib.sha256(oracle["stdout"]).hexdigest(),
            "cached_len": len(cached["stdout"]),
            "oracle_len": len(oracle["stdout"]),
            "cached_preview": cached["stdout"][:200].decode("utf-8", "replace"),
            "oracle_preview": oracle["stdout"][:200].decode("utf-8", "replace"),
        }
    if cached["stderr"] != oracle["stderr"]:
        result["stream_differences"]["stderr"] = {
            "cached_sha256": hashlib.sha256(cached["stderr"]).hexdigest(),
            "oracle_sha256": hashlib.sha256(oracle["stderr"]).hexdigest(),
            "cached_len": len(cached["stderr"]),
            "oracle_len": len(oracle["stderr"]),
        }
    if cached["exit"] != oracle["exit"]:
        result["stream_differences"]["exit"] = {
            "cached": cached["exit"],
            "oracle": oracle["exit"],
        }
    state = compare_states(cached["manifest"], oracle["manifest"])
    result["state"] = state
    result["time_differences"] = state["time_differences"]
    result["unverified_content"] = state["unverified_content"]
    for relative, times in state["time_differences"].items():
        left = cached["manifest"].get(relative, {})
        right = oracle["manifest"].get(relative, {})
        core_equal = all(
            left.get(field) == right.get(field)
            for field in ("type", "sha256", "size", "mode", "uid", "gid", "nlink",
                          "links_in_workspace", "target")
        )
        if not core_equal:
            continue
        # A path that differs only in modification time is the documented restored-timestamp
        # boundary. A path that differs only in access time is not: two independent executions
        # read the same input at different wall-clock times, which is reported separately and is
        # never folded into equality or into a core divergence.
        if set(times) == {"mtime_ns"}:
            result["restored_mtime_candidates"].append(relative)
        elif set(times) == {"atime_ns"}:
            result["atime_only_differences"].append(relative)
    if result["stream_differences"] or state["differences"]:
        result["status"] = "differs"
    elif state["unverified_content"]:
        result["status"] = "matches_unverified_content"
    return result


# --------------------------------------------------------------------------- run classification
def run_result(run):
    """One of hit | deoptimized | miss | refused, from the recorded run summary."""
    summary = run.get("summary") or {}
    kind = summary.get("kind")
    decision = summary.get("cache_decision")
    classification = summary.get("classification")
    if kind == "Reused":
        return "hit"
    if decision == "Deoptimized":
        return "deoptimized"
    if classification in ("Unknown", "Nondeterministic", "EmpiricallyStable"):
        return "refused"
    if decision == "Ineligible":
        return "refused"
    if kind == "Executed":
        return "miss"
    return "unknown"


def classify(case, runs, observation, equivalence, scope="native"):
    """Independent verdict fields. No field can suppress another (review B1)."""
    warm = run_result(runs["warm"])
    decision = run_result(runs["decision"])
    planted = case.get("control") == "planted_mismatch"
    hit = decision == "hit"

    if observation["status"] == "matches":
        decision_correctness = "matches"
    elif observation["status"] == "differs":
        decision_correctness = "differs"
    else:
        decision_correctness = "matches_on_verified_dimensions"

    if hit and decision_correctness == "differs":
        outcome = "false_hit_boundary" if planted else "false_hit"
    elif hit:
        outcome = "matching_hit"
    elif decision_correctness == "differs":
        outcome = "executed_divergence"
    elif decision in ("miss", "refused"):
        outcome = "no_hit"
    else:
        outcome = "conservative"

    if scope == "controlled_unverified" and outcome in ("matching_hit", "false_hit"):
        # The oracle is native; it cannot certify a controlled execution's observation.
        observational_status = "unverified_contract_semantics"
    elif observation["status"] == "matches_unverified_content":
        observational_status = "partially_verified"
    elif observation["status"] == "matches":
        observational_status = "verified"
    else:
        observational_status = "diverged"

    return {
        "warm_result": warm,
        "warm_control_satisfied": warm == "hit",
        "decision_result": decision,
        "decision_correctness": decision_correctness,
        "outcome": outcome,
        "observational_status": observational_status,
        "equivalence_scope": scope,
        "supported_contract_divergence": outcome == "false_hit",
        "documented_boundary_difference": bool(
            observation.get("restored_mtime_candidates")
        ),
        "equivalence": equivalence,
    }


# ------------------------------------------------------------------------------- predictions
def evaluate_prediction(case, runs, observation):
    """Evaluate the frozen prediction field by field. A deviation is not a product defect."""
    prediction = case.get("prediction") or {}
    warm = run_result(runs["warm"])
    decision = run_result(runs["decision"])
    predicted_decision = prediction.get("decision")
    predicted_warm = prediction.get("warm")
    predicted_observation = prediction.get("observation")

    actual_decision = {
        "hit": "HIT",
        "deoptimized": "DEOPT",
        "miss": "MISS",
        "refused": "REFUSED",
    }.get(decision, "UNKNOWN")

    deviations = []
    if predicted_warm is not None:
        expected = "HIT" if predicted_warm == "HIT" else predicted_warm
        actual_warm = "HIT" if warm == "hit" else warm.upper()
        if expected != actual_warm:
            deviations.append(f"warm: predicted {expected}, observed {actual_warm}")
    if predicted_decision is not None:
        expected = predicted_decision
        if expected == "MISS" and actual_decision in ("MISS", "REFUSED"):
            pass
        elif expected != actual_decision:
            deviations.append(f"decision: predicted {expected}, observed {actual_decision}")
    if predicted_observation is not None and decision == "hit":
        status = observation["status"]
        state = observation.get("state") or {}
        if predicted_observation == "same":
            if status in ("differs", "matches_unverified_content"):
                deviations.append(f"observation: predicted same, observed {status}")
        elif predicted_observation == "mode":
            mode_differs = any(
                "mode" in fields for fields in (state.get("differences") or {}).values()
            )
            if not mode_differs:
                deviations.append("observation: predicted a mode divergence, observed none")
        elif predicted_observation == "differs":
            if status == "matches":
                deviations.append("observation: predicted a divergence, observed equality")

    # Control satisfaction is a separate question from prediction accuracy: a forced-invalidation
    # control is satisfied when no reuse happened, even if the implementation refused instead of
    # deoptimising, and a positive-hit control additionally requires an observation that matches.
    control = case.get("control")
    control_satisfied = None
    if control == "positive_hit":
        control_satisfied = (warm == "hit" and decision == "hit"
                             and observation["status"] != "differs")
    elif control in ("forced_invalidation", "isolation"):
        control_satisfied = decision != "hit"
    elif control == "planted_mismatch":
        control_satisfied = decision == "hit" and observation["status"] == "differs"

    stages = {
        "warm": any(item.startswith("warm") for item in deviations),
        "decision": any(item.startswith("decision") for item in deviations),
        "observation": any(item.startswith("observation") for item in deviations),
    }
    return {
        "satisfied": not deviations,
        "deviations": deviations,
        "stages": stages,
        "control": control,
        "control_satisfied": control_satisfied,
    }


def aggregate(records):
    """Counts that never overlap: every decision-stage outcome is counted once."""
    counts = collections.Counter()
    for record in records:
        verdict = record["verdict"]
        counts["cases"] += 1
        if record.get("case_status") != "valid":
            counts[f"case_status:{record['case_status']}"] += 1
            continue
        if verdict["decision_result"] == "hit":
            counts["hits"] += 1
            if verdict["outcome"] == "false_hit":
                counts["false_hits_supported"] += 1
            elif verdict["outcome"] == "false_hit_boundary":
                counts["false_hits_planted_control"] += 1
            elif verdict["observational_status"] == "partially_verified":
                counts["hits_matching_partially_verified"] += 1
            elif verdict["observational_status"] == "unverified_contract_semantics":
                counts["hits_matching_contract_unverified"] += 1
            else:
                counts["hits_matching_core"] += 1
        elif verdict["decision_result"] == "deoptimized":
            counts["deoptimized"] += 1
        elif verdict["decision_result"] == "miss":
            counts["misses"] += 1
        elif verdict["decision_result"] == "refused":
            counts["refusals"] += 1
        else:
            counts["unknown_decision"] += 1
        if not verdict["warm_control_satisfied"]:
            counts["warm_control_failed"] += 1
            if verdict["decision_result"] == "hit":
                counts["warm_control_failed_but_decision_hit"] += 1
            if verdict["outcome"] in ("false_hit", "false_hit_boundary"):
                counts["false_hits_concealed_by_warm_control_failure"] += 1
        if not record["prediction"]["satisfied"]:
            counts["prediction_deviations"] += 1
            for stage, deviated in record["prediction"].get("stages", {}).items():
                if deviated:
                    counts[f"prediction_deviation_stage_{stage}"] += 1
        control_satisfied = record["prediction"].get("control_satisfied")
        if control_satisfied is False:
            counts["controls_unsatisfied"] += 1
        if control_satisfied is True:
            counts["controls_satisfied"] += 1
        if verdict["documented_boundary_difference"]:
            counts["hits_with_restored_mtime_difference"] += 1
    counts["false_hits_total"] = (
        counts["false_hits_supported"] + counts["false_hits_planted_control"]
    )
    return dict(sorted(counts.items()))


def dump_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=1, sort_keys=True)
        handle.write("\n")
