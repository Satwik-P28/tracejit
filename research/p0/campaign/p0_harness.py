#!/usr/bin/env python3
"""Observation model, comparator and verdict accounting for the P0 campaign (version 3).

Design rules, each traceable to a review correction:

* verdict accounting is a set of independent fields, never an if/elif chain: a failed warm
  control cannot suppress a decision-stage divergence (review B1);
* the state comparator covers type, content, size, mode, ownership, link count, **canonical
  in-workspace hardlink equivalence groups** and nanosecond timestamps, and never reports
  unreadable content as equal (review B3);
* reconstruction validity is a separate question from observation correctness: unknown content
  makes a reconstruction partial, and a partially verified case is never counted as valid
  (review R2-1);
* timestamp differences are classified as output-boundary, measurement-induced or unexplained,
  and full observational equality is distinct from core-dimension equality (review R2-2);
* control satisfaction distinguishes demonstrated invalidation after a warm hit from non-reuse
  without one, and verified from unverified positive hits (review R2-3);
* predictions are evaluated explicitly against the observed decision and observation
  (review B5).

Nothing here consults TraceJIT's classifier, guard list or cache.
"""
import collections
import hashlib
import json
import os

# Dimensions compared as part of the observation tuple. `link_group` is the canonical sorted set
# of workspace paths sharing this entry's inode, so two states with identical link counts but
# different alias arrangements compare unequal.
CORE_STATE_FIELDS = ("type", "mode", "uid", "gid", "size", "target", "nlink", "link_group")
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
    treated as content-equal to another unverified file. Every entry carries `dev`/`ino` and a
    canonical `link_group` so alias topology is comparable, not just alias cardinality.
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
                    "dev": info.st_dev,
                    "ino": info.st_ino,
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
                    identity.setdefault((info.st_dev, info.st_ino), []).append(relative)
                else:
                    walk(entry.path, relative + "/")

    walk(root, "")
    for paths in identity.values():
        for relative in paths:
            entries[relative]["link_group"] = sorted(paths)
            entries[relative]["links_in_workspace"] = len(paths)
    for relative, record in entries.items():
        if record["type"] == "dir":
            record["link_group"] = [relative]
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
    separately), paths whose content could not be verified on both sides (never equality) and the
    only excluded field.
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


def modified_paths(before, after):
    """Paths the decision created or changed, measured against the pre-decision state.

    This is how a "restored output" is identified: it is a path the decision demonstrably wrote,
    never a path the harness assumes to be an output from the case definition.
    """
    changed = set()
    for relative in set(before) | set(after):
        left = before.get(relative)
        right = after.get(relative)
        if left is None or right is None:
            changed.add(relative)
            continue
        for field in ("type", "mode", "size", "sha256"):
            if left.get(field) != right.get(field):
                changed.add(relative)
                break
        else:
            # A path whose bytes and core metadata are unchanged but whose mtime moved was still
            # written (truncate-and-rewrite with identical content).
            if left.get("mtime_ns") != right.get("mtime_ns"):
                changed.add(relative)
    return changed


def _timestamp_kind(fields):
    if fields == {"mtime_ns"}:
        return "mtime_only"
    if fields == {"atime_ns"}:
        return "atime_only"
    if fields == {"mtime_ns", "atime_ns"}:
        return "combined"
    return "other"


def compare_observations(cached, oracle, written_paths=(), state=None, streams_differ=None):
    """Compare the observation TraceJIT exposed with the fresh-execution oracle's.

    `cached` and `oracle` are `{"stdout", "stderr", "exit", "manifest"}`. Timestamps are compared
    at nanosecond resolution and classified by whether the path was actually written by the
    decision:

    * written path, mtime differs  -> documented restored-output boundary;
    * written path, atime only      -> documented restored-output boundary (access time replayed
      from the record is the same boundary);
    * unwritten path, atime only    -> measurement-induced: two independent runs read the same
      input at different wall-clock times; never counted as equality or as a divergence;
    * unwritten path, mtime or both -> unexplained timestamp difference, reported separately and
      never claimed as equality.

    Unknown content is `matches_unverified_content`, never equality.
    """
    written = set(written_paths)
    state = state if state is not None else compare_states(cached["manifest"], oracle["manifest"])
    if streams_differ is None:
        streams_differ = bool(
            cached.get("stdout") != oracle.get("stdout")
            or cached.get("stderr") != oracle.get("stderr")
            or cached.get("exit") != oracle.get("exit")
        )
    else:
        streams_differ = bool(streams_differ)
    result = {
        "stream_differences": {},
        "state": None,
        "status": "matches",
        "time_differences": {},
        "unverified_content": [],
        "output_timestamp_differences": {},
        "measurement_induced_atime_differences": {},
        "unexplained_timestamp_differences": {},
        "timestamp_differences_on_diverged_paths": {},
        "full_equality": "exact",
        "excluded_fields": list(EXCLUDED_TIME_FIELDS),
    }
    if cached.get("stdout") is not None and cached["stdout"] != oracle["stdout"]:
        result["stream_differences"]["stdout"] = {
            "cached_sha256": hashlib.sha256(cached["stdout"]).hexdigest(),
            "oracle_sha256": hashlib.sha256(oracle["stdout"]).hexdigest(),
            "cached_len": len(cached["stdout"]),
            "oracle_len": len(oracle["stdout"]),
            "cached_preview": cached["stdout"][:200].decode("utf-8", "replace"),
            "oracle_preview": oracle["stdout"][:200].decode("utf-8", "replace"),
        }
    if cached.get("stderr") is not None and cached["stderr"] != oracle["stderr"]:
        result["stream_differences"]["stderr"] = {
            "cached_sha256": hashlib.sha256(cached["stderr"]).hexdigest(),
            "oracle_sha256": hashlib.sha256(oracle["stderr"]).hexdigest(),
            "cached_len": len(cached["stderr"]),
            "oracle_len": len(oracle["stderr"]),
        }
    if cached.get("exit") is not None and cached["exit"] != oracle["exit"]:
        result["stream_differences"]["exit"] = {"cached": cached["exit"], "oracle": oracle["exit"]}
    result["state"] = state
    result["time_differences"] = state["time_differences"]
    result["unverified_content"] = state["unverified_content"]

    for relative, times in state["time_differences"].items():
        if relative in state["differences"]:
            result["timestamp_differences_on_diverged_paths"][relative] = times
            continue
        kind = _timestamp_kind(set(times))
        entry = {"kind": kind, "fields": times, "written": relative in written}
        if relative in written:
            result["output_timestamp_differences"][relative] = entry
        elif kind == "atime_only":
            result["measurement_induced_atime_differences"][relative] = entry
        else:
            result["unexplained_timestamp_differences"][relative] = entry

    if streams_differ or state["differences"]:
        result["status"] = "differs"
        result["full_equality"] = "diverged"
    elif state["unverified_content"]:
        result["status"] = "matches_unverified_content"
        result["full_equality"] = "unverified_content"
    elif result["unexplained_timestamp_differences"]:
        result["full_equality"] = "unexplained_timestamp_difference"
    elif result["output_timestamp_differences"]:
        result["full_equality"] = "documented_output_timestamp_boundary"
    elif result["measurement_induced_atime_differences"]:
        result["full_equality"] = "measurement_induced_atime_only"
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


def reconstruction_status(equivalence):
    """Validity of the oracle's reconstructed starting state.

    Unknown content is never full validity: the reconstruction is *partial* and the case is
    excluded from verdict counts, exactly like a core or timestamp mismatch.
    """
    if equivalence["differences"]:
        return "reconstruction_inconclusive"
    if equivalence["time_differences"]:
        return "reconstruction_inconclusive_timestamps"
    if equivalence["unverified_content"]:
        return "reconstruction_partial_unverified_content"
    return "valid"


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
        "observational_equality": observation.get("full_equality", "unknown"),
        "outcome": outcome,
        "observational_status": observational_status,
        "equivalence_scope": scope,
        "supported_contract_divergence": outcome == "false_hit",
        "has_documented_output_timestamp_difference": bool(
            observation.get("output_timestamp_differences")
        ),
        "has_unexplained_timestamp_difference": bool(
            observation.get("unexplained_timestamp_differences")
        ),
        "equivalence": equivalence,
    }


# --------------------------------------------------------------------------------- prediction
def evaluate_prediction(case, runs, observation, scope="native"):
    """Evaluate the declared prediction and, separately, control satisfaction.

    Control satisfaction distinguishes four things the previous version conflated: a successful
    warm hit, decision-stage reuse, demonstrated invalidation after a warm hit, and refusal or
    non-reuse with no established warm hit. A controlled-execution hit under an unverified
    equivalence scope is reported as such, never as a verified observational positive (review
    R3-2).
    """
    warm = run_result(runs["warm"])
    decision = run_result(runs["decision"])
    status = observation["status"]
    declared = case.get("prediction") or {}
    deviations = []

    def observed_decision_name():
        return {"hit": "HIT", "deoptimized": "DEOPT", "miss": "MISS", "refused": "REFUSED"}[decision]

    predicted_warm = declared.get("warm")
    if predicted_warm is not None:
        observed_warm = {"hit": "HIT", "deoptimized": "DEOPT", "miss": "MISS",
                         "refused": "REFUSED"}[warm]
        if predicted_warm != observed_warm:
            deviations.append(f"warm: predicted {predicted_warm}, observed {observed_warm}")

    predicted_decision = declared.get("decision")
    if predicted_decision is not None:
        observed = observed_decision_name()
        satisfied = predicted_decision == observed
        if not satisfied and predicted_decision == "MISS" and decision in ("miss", "refused"):
            satisfied = True
        if not satisfied:
            deviations.append(f"decision: predicted {predicted_decision}, observed {observed}")

    predicted_observation = declared.get("observation")
    if predicted_observation and decision == "hit":
        if predicted_observation == "same" and status != "matches":
            deviations.append("observation: predicted same, observed differs")
        elif predicted_observation == "differs" and status == "matches":
            deviations.append("observation: predicted a divergence, observed equality")
        elif predicted_observation == "mode":
            diffs = observation.get("state", {}).get("differences") or {}
            if not any("mode" in fields for fields in diffs.values()):
                deviations.append("observation: predicted a mode divergence, observed none")

    control = case.get("control")
    control_status = None
    core_equal = status == "matches"
    unverified = status == "matches_unverified_content"
    if control == "positive_hit":
        if warm == "hit" and decision == "hit" and core_equal and scope == "controlled_unverified":
            control_status = "positive_hit_unverified_equivalence"
        elif warm == "hit" and decision == "hit" and core_equal:
            control_status = "verified_positive_hit"
        elif warm == "hit" and decision == "hit" and unverified:
            control_status = "positive_hit_unverified_observation"
        else:
            control_status = "positive_hit_failed"
    elif control == "forced_invalidation":
        if warm == "hit" and decision != "hit":
            control_status = "demonstrated_invalidation"
        elif warm != "hit" and decision != "hit":
            control_status = "non_reuse_without_warm_hit"
        else:
            control_status = "reuse_after_warm_hit"
    elif control == "isolation":
        control_status = ("identity_isolation_demonstrated" if decision != "hit"
                          else "isolation_failed")
    elif control == "planted_mismatch":
        control_status = ("planted_detected" if decision == "hit" and status == "differs"
                          else "planted_not_detected")

    control_satisfied = None
    if control_status is not None:
        control_satisfied = control_status in (
            "verified_positive_hit", "demonstrated_invalidation",
            "identity_isolation_demonstrated", "planted_detected",
        )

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
        "control_status": control_status,
        "control_satisfied": control_satisfied,
    }


# ----------------------------------------------------------------------------------- aggregate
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
            counts[f"hits_equality:{verdict['observational_equality']}"] += 1
            if verdict["has_unexplained_timestamp_difference"]:
                counts["hits_with_unexplained_timestamp_difference"] += 1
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
        control_status = record["prediction"].get("control_status")
        if control_status is not None:
            counts[f"control:{control_status}"] += 1
            if record["prediction"].get("control_satisfied"):
                counts["controls_satisfied"] += 1
            else:
                counts["controls_unsatisfied"] += 1
            if control_status == "demonstrated_invalidation":
                counts["forced_invalidation_demonstrated"] += 1
            elif control_status == "non_reuse_without_warm_hit":
                counts["forced_invalidation_without_warm_hit"] += 1
            elif control_status == "verified_positive_hit":
                counts["positive_hit_verified"] += 1
            elif control_status == "positive_hit_unverified_observation":
                counts["positive_hit_unverified_observation"] += 1
            elif control_status == "positive_hit_unverified_equivalence":
                counts["positive_hit_unverified_equivalence"] += 1
            elif control_status == "positive_hit_failed":
                counts["positive_hit_failed"] += 1
    return dict(sorted(counts.items()))


CONTROL_FIELDS = (
    "positive_hit_controls", "native_core_matching_positive_hits",
    "controlled_hits_unverified_equivalence", "positive_hits_unverified_observation",
    "positive_hit_failures", "forced_invalidation_cases", "demonstrated_invalidations",
    "non_reuse_without_warm_hit", "reuse_after_warm_hit", "isolation_cases",
    "demonstrated_isolation", "planted_controls", "planted_controls_detected",
)


def _control_bucket():
    bucket = {field: 0 for field in CONTROL_FIELDS}
    bucket["cases"] = 0
    return bucket


def control_accounting(records):
    """Control populations, split by reconstruction validity (reviews R3-1 and R3-2).

    The verified population contains only records whose reconstruction is fully established; the
    partial population contains the rest. A demonstrated invalidation in a partial case is still
    an observed warm-hit-to-non-hit transition, but it is not a verified control and cannot enter
    the verified aggregate. Controlled-execution positive hits are reported separately from native
    core-matching positives because the native oracle cannot certify their observation.
    """
    populations = {"verified": _control_bucket(), "partial": _control_bucket()}
    families = {}
    for record in records:
        population = "verified" if record.get("case_status") == "valid" else "partial"
        status = (record.get("prediction") or {}).get("control_status")
        family = families.setdefault(record["family"], {"verified": _control_bucket(),
                                                         "partial": _control_bucket()})
        for bucket in (populations[population], family[population]):
            bucket["cases"] += 1
            control = record.get("control")
            if control == "positive_hit":
                bucket["positive_hit_controls"] += 1
                if status == "verified_positive_hit":
                    bucket["native_core_matching_positive_hits"] += 1
                elif status == "positive_hit_unverified_equivalence":
                    bucket["controlled_hits_unverified_equivalence"] += 1
                elif status == "positive_hit_unverified_observation":
                    bucket["positive_hits_unverified_observation"] += 1
                elif status == "positive_hit_failed":
                    bucket["positive_hit_failures"] += 1
            elif control == "forced_invalidation":
                bucket["forced_invalidation_cases"] += 1
                if status == "demonstrated_invalidation":
                    bucket["demonstrated_invalidations"] += 1
                elif status == "non_reuse_without_warm_hit":
                    bucket["non_reuse_without_warm_hit"] += 1
                elif status == "reuse_after_warm_hit":
                    bucket["reuse_after_warm_hit"] += 1
            elif control == "isolation":
                bucket["isolation_cases"] += 1
                if status == "identity_isolation_demonstrated":
                    bucket["demonstrated_isolation"] += 1
            elif control == "planted_mismatch":
                bucket["planted_controls"] += 1
                if status == "planted_detected":
                    bucket["planted_controls_detected"] += 1
    return {
        "verified": populations["verified"],
        "partial": populations["partial"],
        "families": {name: buckets for name, buckets in sorted(families.items())},
        "observed_invalidation_transitions": (
            populations["verified"]["demonstrated_invalidations"]
            + populations["partial"]["demonstrated_invalidations"]),
        "observed_transition_definition": (
            "warm hit followed by decision-stage non-reuse, counted regardless of "
            "reconstruction validity; not the verified-control count"
        ),
    }


def dump_json(path, document):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=1, sort_keys=True)
        handle.write("\n")
