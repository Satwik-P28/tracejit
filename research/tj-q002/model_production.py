#!/usr/bin/env python3
"""TJ-Q002 Phase D: production conformance matrix over a frozen pair manifest.

Two modes:
  --freeze   compute the pair manifest from the frozen TJ-R001 model and write pair-manifest.json.
             No TraceJIT process is started. This is the freeze point.
  --run      execute the frozen pairs against one binary and write evidence/production/.

The model is imported read-only from research/tj-r001/model/perm_model.py. The fixture is the
research-only adapter in research/tj-q002/fixture/state_adapter.c. The initial state (parent mode,
destination, umask, inherited slots 3/4) is established outside the traced command, so the command
line is constant for a pair; the workspace is mutated in place between source and target, and the
fresh oracle is rebuilt in a separate directory.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[2]
STUDY = REPO / "research/tj-q002"
MODEL_DIR = REPO / "research/tj-r001/model"
FIXTURE = REPO / "target/tj-q002-fixture/state_adapter"
LAUNCHER = REPO / "target/tj-q002-fixture/state_launcher"
TMPROOT = REPO / "target/tj-q002-testtmp"
PAYLOAD = b"payload"
TEMP_FD = 15
SLOT_FD = {0: 3, 1: 4}

sys.path.insert(0, str(MODEL_DIR))
import perm_model as pm  # noqa: E402

MODEL_EQUAL = "model_equivalent_for_sequence"
SEQUENCES = set(pm.SEQ_NAMES)
STATES = set(pm.all_states())


# --------------------------------------------------------------------------- states

def S(parent, umask, dest, tree="parent", fd=None):
    """Canonical model state. fd=None means two absent slots and no open description."""
    if fd is None:
        fd = ("absent", "absent", None)
    return pm.make_state(parent, umask, dest, tree, fd)


def ser(state):
    parent, umask, dest, tree, fd = state
    ofd = fd[2]
    return {
        "parent": "0o%o" % parent,
        "umask": "0o%o" % umask,
        "dest": None if dest is None else "0o%o" % dest,
        "tree": tree,
        "fd": {
            "slots": [fd[0], fd[1]],
            "ofd": None if ofd is None else {"access": ofd[0], "bound": ofd[1]},
        },
    }


def deser(record):
    ofd = record["fd"]["ofd"]
    return pm.make_state(
        int(record["parent"], 8),
        int(record["umask"], 8),
        None if record["dest"] is None else int(record["dest"], 8),
        record["tree"],
        (record["fd"]["slots"][0], record["fd"]["slots"][1],
         None if ofd is None else (ofd["access"], ofd["bound"])),
    )


def model_observation(state, sequence):
    raw = pm.observe(state, pm.SEQ_OPS[sequence])
    if raw is None:
        return None
    events, present, final_mode = raw
    return {
        "events": [[int(ret), err, None if mode is None else int(mode)] for ret, err, mode in events],
        "present": bool(present),
        "final_mode": None if final_mode is None else int(final_mode),
    }


def family_of(sequence):
    ops = [op[0] for op in pm.SEQ_OPS[sequence]]
    names = {
        "create": "create", "create_trunc": "create", "create_excl": "create",
        "open_w": "open", "open_r": "open", "stat": "stat", "chmod": "chmod",
        "unlink": "unlink", "rename_over": "rename", "child_create": "child",
        "write_fd": "descriptor", "fchmod_fd": "descriptor", "close_fd": "descriptor",
    }
    families = []
    for op in ops:
        name = names[op]
        if name not in families:
            families.append(name)
    return "+".join(families)


# --------------------------------------------------------------------------- pair selection

def pair(identifier, category, command, sequence, source, target, expectation, note=""):
    if sequence not in SEQUENCES:
        raise SystemExit("unknown model sequence: %s" % sequence)
    for state in (source, target):
        if state not in STATES:
            raise SystemExit("state not in the revision-4 enumeration: %r" % (state,))
    source_obs = model_observation(source, sequence)
    target_obs = model_observation(target, sequence)
    if source_obs is None or target_obs is None:
        raise SystemExit("sequence %s is inapplicable to a selected state" % sequence)
    equivalent = source_obs == target_obs
    return {
        "id": identifier,
        "category": category,
        "command": command,
        "sequence": sequence,
        "family": family_of(sequence),
        "same_state": source == target,
        "source_state": ser(source),
        "target_state": ser(target),
        "model_source_observation": source_obs,
        "model_target_observation": target_obs,
        MODEL_EQUAL: equivalent,
        "expectation": expectation,
        "note": note,
    }


def build_pairs():
    pairs = []

    def add(identifier, category, command, sequence, source, target, expectation, note=""):
        pairs.append(pair(identifier, category, command, sequence, source, target, expectation, note))

    # A. same-state positive controls: the source is run, recorded and then reused on the same state.
    add("P01", "same_state_positive", "create666", "create666",
        S(0o755, 0o022, None), S(0o755, 0o022, None), "reuse",
        "output-producing control: creates the destination")
    add("P02", "same_state_positive", "create600", "create600",
        S(0o755, 0o022, None), S(0o755, 0o022, None), "reuse")
    add("P03", "same_state_positive", "stat", "stat",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644), "reuse",
        "read-only control: observes metadata and creates nothing")
    add("P04", "same_state_positive", "open_r", "open_r",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644), "reuse",
        "read-only control: opens for reading")
    add("P05", "same_state_positive", "chmod600", "chmod600",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644), "reuse",
        "metadata-producing control")
    add("P06", "same_state_positive", "unlink", "unlink",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644), "reuse",
        "removal control")
    add("P07", "same_state_positive", "rename_over666", "rename_over666",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644), "reuse",
        "replacement control")
    add("P08", "same_state_positive", "create_trunc666", "create_trunc666",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644), "reuse")
    add("P09", "same_state_positive", "child_create666", "child_create666",
        S(0o755, 0o022, None, "fork_same"), S(0o755, 0o022, None, "fork_same"), "reuse",
        "forking control; the child inherits the mask")

    # B. model-equivalent cross-state pairs: one command, two states, equal observation on that
    # sequence. The tree is latent when the sequence does not fork.
    add("P10", "cross_state_equivalent", "create666", "create666",
        S(0o755, 0o022, None), S(0o755, 0o022, None, "fork_same"), "reuse",
        "tree is latent: no fork in the sequence")
    add("P11", "cross_state_equivalent", "stat", "stat",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644, "fork_same"), "reuse",
        "tree is latent: no fork in the sequence")
    add("P12", "cross_state_equivalent", "chmod600", "chmod600",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644, "fork_same"), "reuse",
        "tree is latent: no fork in the sequence")
    add("P13", "cross_state_equivalent", "unlink", "unlink",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644, "fork_same"), "reuse",
        "tree is latent: no fork in the sequence")
    add("P14", "cross_state_equivalent", "rename_over666", "rename_over666",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644, "fork_same"), "reuse",
        "tree is latent: no fork in the sequence")
    add("P15", "cross_state_equivalent", "open_w", "open_w",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644, "fork_same"), "reuse",
        "tree is latent: no fork in the sequence")
    add("P16", "cross_state_equivalent", "create666", "create666",
        S(0o755, 0o022, None), S(0o775, 0o022, None), "reuse",
        "parent mode differs only in group/other bits; owner write+search is equal")
    add("P17", "cross_state_equivalent", "stat", "stat",
        S(0o755, 0o022, 0o644), S(0o775, 0o022, 0o644), "reuse",
        "parent mode differs only in group/other bits")
    add("P18", "cross_state_equivalent", "chmod600", "chmod600",
        S(0o755, 0o022, 0o644), S(0o775, 0o022, 0o644), "reuse",
        "parent mode differs only in group/other bits")
    add("P19", "cross_state_equivalent", "unlink", "unlink",
        S(0o755, 0o022, 0o644), S(0o775, 0o022, 0o644), "reuse",
        "parent mode differs only in group/other bits")
    add("P20", "cross_state_equivalent", "create600", "create600",
        S(0o755, 0o022, None), S(0o755, 0o077, None), "reuse",
        "a literal 0600 creation is mask-insensitive")
    add("P21", "cross_state_equivalent", "stat", "stat",
        S(0o755, 0o022, 0o644), S(0o755, 0o077, 0o644), "reuse",
        "no creation, so the mask changes nothing")
    add("P22", "cross_state_equivalent", "chmod600", "chmod600",
        S(0o755, 0o022, 0o644), S(0o755, 0o077, 0o644), "reuse",
        "no creation, so the mask changes nothing")
    add("P23", "cross_state_equivalent", "unlink", "unlink",
        S(0o755, 0o022, 0o644), S(0o755, 0o077, 0o644), "reuse",
        "no creation, so the mask changes nothing")
    add("P24", "cross_state_equivalent", "chmod600", "chmod600",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o664), "reuse",
        "existing destination with different permissions; chmod overwrites the mode")
    add("P25", "cross_state_equivalent", "rename_over666", "rename_over666",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o600), "reuse",
        "rename replaces the destination; the replaced mode is not read")
    add("P26", "cross_state_equivalent", "create_trunc666", "create_trunc666",
        S(0o755, 0o022, 0o644), S(0o755, 0o000, 0o644), "reuse",
        "truncation preserves the destination mode; the mask is unused")
    add("P27", "cross_state_equivalent", "rename_over666_stat", "rename_over666_stat",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o600), "reuse",
        "ordered replacement then metadata read; the replaced mode is 0644 on both sides")
    add("P28", "cross_state_equivalent", "create666_chmod600", "create666_chmod600",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o666), "reuse",
        "ordered creation then metadata change; the final mode is 0600 on both sides")

    # C. model-distinguishable mutation controls: the same command on two states whose observations
    # differ. A hit here would be an incorrect reuse.
    add("P29", "mutation_control", "create666", "create666",
        S(0o755, 0o022, None), S(0o755, 0o022, 0o444), "no_reuse",
        "absent versus present destination without write permission")
    add("P30", "mutation_control", "create_excl666", "create_excl666",
        S(0o755, 0o022, None), S(0o755, 0o022, 0o644), "no_reuse",
        "exclusive creation over an existing destination")
    add("P31", "mutation_control", "create_trunc666", "create_trunc666",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o444), "no_reuse",
        "write permission of the existing destination")
    add("P32", "mutation_control", "open_w", "open_w",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o444), "no_reuse",
        "write permission of the existing destination")
    add("P33", "mutation_control", "open_r", "open_r",
        S(0o755, 0o022, None), S(0o755, 0o022, 0o644), "no_reuse",
        "absent versus present destination")
    add("P34", "mutation_control", "stat", "stat",
        S(0o755, 0o022, None), S(0o755, 0o022, 0o644), "no_reuse",
        "absent versus present destination")
    add("P35", "mutation_control", "chmod600", "chmod600",
        S(0o755, 0o022, None), S(0o755, 0o022, 0o644), "no_reuse",
        "absent versus present destination")
    add("P36", "mutation_control", "unlink", "unlink",
        S(0o755, 0o022, None), S(0o755, 0o022, 0o644), "no_reuse",
        "absent unlink: ENOENT versus success")
    add("P37", "mutation_control", "rename_over666", "rename_over666",
        S(0o755, 0o022, 0o644), S(0o555, 0o022, 0o644), "no_reuse",
        "parent without write permission: EACCES versus success")
    add("P38", "mutation_control", "create666", "create666",
        S(0o555, 0o022, None), S(0o755, 0o022, None), "no_reuse",
        "parent without write permission: EACCES versus success")
    add("P39", "mutation_control", "child_create666", "child_create666",
        S(0o755, 0o022, 0o644, "fork_same"), S(0o755, 0o022, 0o444, "fork_same"), "no_reuse",
        "child creation into a destination without write permission")
    add("P40", "mutation_control", "create_excl666", "create_excl666",
        S(0o555, 0o022, None), S(0o755, 0o022, None), "no_reuse",
        "exclusive creation in a parent without write permission")
    add("P41", "mutation_control", "create666_chmod600", "create666_chmod600",
        S(0o755, 0o022, None), S(0o755, 0o022, 0o444), "no_reuse",
        "ordered creation then metadata change over an absent versus present destination")
    add("P42", "mutation_control", "stat_chmod600", "stat_chmod600",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o664), "no_reuse",
        "the stat reads the destination mode before the chmod")

    # D. the separating descriptor witnesses of TJ-R001: identical states except for the binding of
    # one shared description. Both need inherited slots 3/4.
    orphan = ("open", "absent", ("ro", False))
    bound = ("open", "absent", ("ro", True))
    add("P43", "descriptor_witness", "write_fd1", "write_fd1",
        S(0o755, 0o022, 0o644, "parent", orphan), S(0o755, 0o022, 0o644, "parent", bound),
        "refuse", "same observation on this sequence (the write succeeds on both)")
    add("P44", "descriptor_witness", "fchmod_fd600_1", "fchmod_fd600_1",
        S(0o755, 0o022, 0o644, "parent", orphan), S(0o755, 0o022, 0o644, "parent", bound),
        "no_reuse", "the bound description changes the path mode; the orphaned one does not")

    # E. categories the production contract is expected to refuse: failed effects.
    add("P45", "refused_category", "create_excl666", "create_excl666",
        S(0o755, 0o022, 0o644), S(0o755, 0o022, 0o644), "refuse",
        "exclusive creation fails with EEXIST on both sides; the failure is still an observation")
    add("P46", "refused_category", "unlink", "unlink",
        S(0o755, 0o022, None), S(0o755, 0o022, None), "refuse",
        "absent unlink: ENOENT; errno precedence is ENOENT before EACCES")
    add("P47", "refused_category", "rename_over666", "rename_over666",
        S(0o555, 0o022, 0o644), S(0o555, 0o022, 0o644), "refuse",
        "rename in a parent without write permission fails with EACCES")
    add("P48", "refused_category", "create666", "create666",
        S(0o555, 0o022, None), S(0o555, 0o022, None), "refuse",
        "creation in a parent without write permission fails with EACCES")
    return pairs


# --------------------------------------------------------------------------- filesystem

def clear_dir(path: pathlib.Path):
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    for entry in path.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def restore_dest(work: pathlib.Path, dest_mode):
    """Bring the destination to the modelled presence/mode/content in place.

    The inode is kept whenever the destination already exists, because the production contract
    observes the destination's identity: unlinking and recreating it would change a field the model
    does not have but the implementation does guard, and would turn a faithful same-state reuse
    attempt into an artificial mismatch.
    """
    dest = work / "dest"
    if dest_mode is None:
        if dest.exists() or dest.is_symlink():
            dest.unlink()
        return
    regular = dest.exists() and dest.is_file() and not dest.is_symlink()
    if regular:
        if dest.read_bytes() != PAYLOAD:
            os.chmod(dest, 0o600)
            with open(dest, "wb") as handle:
                handle.write(PAYLOAD)
    else:
        if dest.exists() or dest.is_symlink():
            dest.unlink()
        handle = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(handle, PAYLOAD)
        os.close(handle)
    if (os.stat(dest).st_mode & 0o7777) != dest_mode:
        os.chmod(dest, dest_mode)


def instantiate(work: pathlib.Path, state):
    """Establish the modelled state. Returns (None, prestate record)."""
    work.mkdir(parents=True, exist_ok=True)
    os.chmod(work, 0o700)
    for entry in work.iterdir():
        if entry.name == "dest":
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    parent, umask, dest_mode, tree, fd = state
    restore_dest(work, dest_mode)
    os.chmod(work, parent)
    return None, snapshot(work, state)


def snapshot(work: pathlib.Path, state, base=None):
    dest = work / "dest"
    parent, umask, dest_mode, tree, fd = state
    record = {
        "parent_mode": "0o%o" % (os.stat(work).st_mode & 0o7777),
        "entries": sorted(entry.name for entry in work.iterdir()),
        "dest_present": dest.exists(),
        "dest_mode": None,
        "dest_dev": None,
        "dest_ino": None,
        "dest_size": None,
        "dest_sha256": None,
    }
    if dest.exists():
        info = os.stat(dest)
        record.update({
            "dest_mode": "0o%o" % (info.st_mode & 0o7777),
            "dest_dev": info.st_dev,
            "dest_ino": info.st_ino,
            "dest_size": info.st_size,
            "dest_sha256": sha256_bytes(dest.read_bytes()),
        })
    return record


def launcher_argv(state, tail):
    """Build the launcher invocation that constructs umask and inherited slots, then execs tail."""
    parent, umask, dest_mode, tree, fd = state
    slots = ("1" if fd[0] == "open" else "0") + ("1" if fd[1] == "open" else "0")
    ofd = fd[2]
    access = ofd[0][0] if ofd is not None else "r"
    orphan = "1" if (ofd is not None and not ofd[1]) else "0"
    dest_text = "-" if dest_mode is None else "%o" % dest_mode
    return [str(LAUNCHER), "%o" % umask, slots, access, orphan, dest_text, "--"] + [str(item) for item in tail]


def clean_env(cache: pathlib.Path):
    return {
        "PATH": "/usr/bin:/bin",
        "LC_ALL": "C",
        "TRACEJIT_CACHE_DIR": str(cache),
        "TRACEJIT_ADMISSION": "always",
    }


# --------------------------------------------------------------------------- runs

def run_tracejit(binary, work, cache, command, state):
    argv = launcher_argv(state, [binary, "run", "--admission", "always", "--json", "--", FIXTURE, command])
    started = time.perf_counter()
    completed = subprocess.run(
        argv, cwd=str(work), env=clean_env(cache), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
    )
    elapsed = round(time.perf_counter() - started, 4)
    report = None
    parse_error = None
    try:
        report = json.loads(completed.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        parse_error = str(exc)
    return {
        "argv": argv,
        "returncode": completed.returncode,
        "elapsed_s": elapsed,
        "report": report,
        "parse_error": parse_error,
        "stderr_text": completed.stderr.decode("utf-8", "replace")[-4000:],
        "report_sha256": sha256_bytes(completed.stdout),
    }


def observation_from_report(report):
    if not report:
        return None
    raw = report.get("stdout_bytes")
    if raw is None:
        return None
    try:
        payload = bytes(raw).decode("utf-8")
        return json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return None


def run_native(work, command, state, cache):
    argv = launcher_argv(state, [FIXTURE, command])
    started = time.perf_counter()
    completed = subprocess.run(
        argv, cwd=str(work), env=clean_env(cache), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
    )
    elapsed = round(time.perf_counter() - started, 4)
    try:
        payload = json.loads(completed.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = None
    return {
        "argv": argv,
        "returncode": completed.returncode,
        "elapsed_s": elapsed,
        "stdout_text": completed.stdout.decode("utf-8", "replace"),
        "stderr_text": completed.stderr.decode("utf-8", "replace")[-4000:],
        "observation": payload,
        "stdout_sha256": sha256_bytes(completed.stdout),
    }


def normalise(observation):
    if observation is None:
        return None
    events = [
        [int(ret), err, None if mode is None else int(mode)]
        for ret, err, mode in observation["events"]
    ]
    final_mode = observation.get("final_mode")
    return {
        "events": events,
        "present": bool(observation.get("present")),
        "final_mode": None if final_mode is None else int(final_mode, 8),
    }


def decision_of(report):
    if report is None:
        return "harness_failure"
    raw = report.get("cache_decision")
    mapping = {
        "Reused": "reused",
        "Executed": "miss",
        "Deoptimized": "deoptimized",
        "Skipped": "refused",
        None: "refused",
    }
    return mapping.get(raw, "refused")


def guard_class(report):
    reasons = " ".join(
        str(item) for item in (report.get("reasons") or []) + [report.get("decision_reason") or ""]
    ).lower()
    if "inherited" in reasons and "descriptor" in reasons:
        return {
            "class": "inherited_descriptor_restriction",
            "source": "crates/tracejit-core/src/lib.rs:396-406 (run_direct; 'inherited descriptor beyond stdin is not modelled; reuse refused')",
        }
    if "umask" in reasons:
        return {"class": "stronger_observation_umask", "source": "permission obligations record the initial umask"}
    if "parent" in reasons or "directory" in reasons:
        return {"class": "stronger_observation_parent", "source": "parent directory obligation recorded by the merged contract"}
    if "fail" in reasons or "error" in reasons or "ineligible" in reasons:
        return {"class": "failed_effect_not_guardable", "source": "merged contract: a failed filesystem effect is not a guardable output"}
    if "identity" in reasons or "no eligible" in reasons:
        return {"class": "identity_or_pretate_mismatch", "source": "pre-execution identity comparison"}
    return {"class": "unclassified", "source": None}


# --------------------------------------------------------------------------- one pair

def execute_pair(pair_record, binary, root: pathlib.Path):
    started = time.perf_counter()
    source_state = deser(pair_record["source_state"])
    target_state = deser(pair_record["target_state"])
    command = pair_record["command"]
    work = root / "work"
    oracle_dir = root / "oracle"
    cache = root / "cache"
    for directory in (work, oracle_dir, cache):
        directory.mkdir(parents=True, exist_ok=True)
    clear_dir(cache)

    record = {
        "id": pair_record["id"],
        "category": pair_record["category"],
        "command": command,
        "sequence": pair_record["sequence"],
        "family": pair_record["family"],
        "same_state": pair_record["same_state"],
        "note": pair_record["note"],
        "source_state": pair_record["source_state"],
        "target_state": pair_record["target_state"],
        "model_source_observation": pair_record["model_source_observation"],
        "model_target_observation": pair_record["model_target_observation"],
        MODEL_EQUAL: pair_record[MODEL_EQUAL],
        "expectation": pair_record["expectation"],
    }

    # 1. source state, cold record.
    _, source_prestate = instantiate(work, source_state)
    cold = run_tracejit(binary, work, cache, command, source_state)
    record["source_prestate"] = source_prestate
    record["source_launcher_argv"] = launcher_argv(source_state, ["<binary>", "run", "--admission", "always", "--json", "--", "<fixture>", command])
    record["source_run"] = {
        "decision": decision_of(cold["report"]),
        "cache_decision": (cold["report"] or {}).get("cache_decision"),
        "kind": (cold["report"] or {}).get("kind"),
        "classification": (cold["report"] or {}).get("classification"),
        "eligible_for_reuse": (cold["report"] or {}).get("eligible_for_reuse"),
        "decision_reason": (cold["report"] or {}).get("decision_reason"),
        "reasons": (cold["report"] or {}).get("reasons"),
        "exit_code": (cold["report"] or {}).get("exit_code"),
        "process_returncode": cold["returncode"],
        "report_sha256": cold["report_sha256"],
        "parse_error": cold["parse_error"],
        "stderr_text": cold["stderr_text"],
    }
    source_observed = normalise(observation_from_report(cold["report"]))
    record["source_native_observation"] = source_observed
    record["source_model_agreement"] = (
        "agrees" if source_observed == pair_record["model_source_observation"]
        else ("disagrees" if source_observed is not None else "correspondence_unestablished")
    )

    # 2. same-state warm run: the identity must hit if the state is restored exactly.
    _, _ = instantiate(work, source_state)
    warm = run_tracejit(binary, work, cache, command, source_state)
    record["warm_same_state"] = {
        "decision": decision_of(warm["report"]),
        "cache_decision": (warm["report"] or {}).get("cache_decision"),
        "decision_reason": (warm["report"] or {}).get("decision_reason"),
        "reasons": (warm["report"] or {}).get("reasons"),
        "delivered_observation": normalise(observation_from_report(warm["report"])),
    }
    record["same_state_hit"] = decision_of(warm["report"]) == "reused"

    # 3. target pre-state in the same workspace, recorded before the decision run.
    _, target_prestate = instantiate(work, target_state)
    record["target_prestate"] = target_prestate
    record["target_prestate_sha256"] = sha256_bytes(
        json.dumps(target_prestate, sort_keys=True).encode()
    )
    decision = run_tracejit(binary, work, cache, command, target_state)
    report = decision["report"]
    record["decision_run"] = {
        "decision": decision_of(report),
        "cache_decision": (report or {}).get("cache_decision"),
        "kind": (report or {}).get("kind"),
        "classification": (report or {}).get("classification"),
        "eligible_for_reuse": (report or {}).get("eligible_for_reuse"),
        "decision_reason": (report or {}).get("decision_reason"),
        "reasons": (report or {}).get("reasons"),
        "exit_code": (report or {}).get("exit_code"),
        "process_returncode": decision["returncode"],
        "report_sha256": decision["report_sha256"],
        "parse_error": decision["parse_error"],
        "stderr_text": decision["stderr_text"],
        "report": report,
    }
    record["production_decision"] = decision_of(report)
    record["guard_class"] = guard_class(report) if decision_of(report) != "reused" else None
    delivered = normalise(observation_from_report(report))
    record["delivered_observation"] = delivered
    record["delivered_workspace"] = snapshot(work, target_state)

    # 4. fresh native oracle from an independently rebuilt target pre-state.
    _, oracle_prestate = instantiate(oracle_dir, target_state)
    native = run_native(oracle_dir, command, target_state, cache)
    record["oracle_prestate"] = oracle_prestate
    record["oracle_launcher_argv"] = launcher_argv(target_state, ["<fixture>", command])
    record["oracle_prestate_sha256"] = sha256_bytes(
        json.dumps(oracle_prestate, sort_keys=True).encode()
    )
    record["oracle"] = {
        "argv": native["argv"],
        "returncode": native["returncode"],
        "elapsed_s": native["elapsed_s"],
        "observation": normalise(native["observation"]),
        "stdout_sha256": native["stdout_sha256"],
        "stderr_text": native["stderr_text"],
        "workspace": snapshot(oracle_dir, target_state),
    }
    record["oracle_model_agreement"] = (
        "agrees" if record["oracle"]["observation"] == pair_record["model_target_observation"]
        else ("disagrees" if record["oracle"]["observation"] is not None else "correspondence_unestablished")
    )

    # 5. compare the delivered observation with the fresh oracle.
    if record["production_decision"] == "reused":
        delivered_matches = delivered == record["oracle"]["observation"]
        record["delivered_matches_oracle"] = delivered_matches
        record["correctness"] = "verified_matching_reuse" if delivered_matches else "supported_contract_incorrect_hit"
    else:
        record["delivered_matches_oracle"] = None
        if record["production_decision"] == "harness_failure":
            record["correctness"] = "harness_failure"
        elif pair_record[MODEL_EQUAL]:
            record["correctness"] = "conservative_refusal"
        else:
            record["correctness"] = "correct_non_reuse"

    if record["source_model_agreement"] == "disagrees" or record["oracle_model_agreement"] == "disagrees":
        record["model_agreement"] = "disagrees"
    elif record["source_model_agreement"] == "agrees" and record["oracle_model_agreement"] == "agrees":
        record["model_agreement"] = "agrees"
    else:
        record["model_agreement"] = "correspondence_unestablished"

    record["elapsed_s"] = round(time.perf_counter() - started, 4)
    clear_dir(work)
    clear_dir(oracle_dir)
    clear_dir(cache)
    return record


# --------------------------------------------------------------------------- environment

def environment(binary: pathlib.Path, manifest_sha: str) -> dict:
    uname = os.uname()
    doctor = subprocess.run([str(binary), "doctor", "--json"], capture_output=True, text=True)
    cc = subprocess.run([os.environ.get("CC", "cc"), "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    rustc_path = shutil.which("rustc") or str(pathlib.Path.home() / ".cargo/bin/rustc")
    rustc = subprocess.run([rustc_path, "--version"], capture_output=True, text=True).stdout.strip()
    mount = {}
    best_len = -1
    real_root = os.path.realpath(TMPROOT)
    for line in pathlib.Path("/proc/self/mountinfo").read_text().splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        point = parts[4]
        if (real_root == point or real_root.startswith(point.rstrip("/") + "/")) and len(point) > best_len:
            mount = {"mountinfo": line}
            best_len = len(point)
    return {
        "study": "TJ-Q002",
        "kernel": uname.release,
        "kernel_version": uname.version,
        "arch": uname.machine,
        "euid": os.geteuid(),
        "uid": os.getuid(),
        "unprivileged": os.geteuid() != 0,
        "capabilities": pathlib.Path("/proc/self/status").read_text().split("CapEff:")[1].split("\n")[0].strip(),
        "no_new_privs": "NoNewPrivs" in pathlib.Path("/proc/self/status").read_text(),
        "filesystem_type": fs_type(TMPROOT),
        "mount": mount,
        "compiler": cc,
        "rustc": rustc,
        "python": sys.version.split()[0],
        "glibc": os.confstr("CS_GNU_LIBC_VERSION"),
        "binary": {"path": str(binary), "sha256": sha256_bytes(binary.read_bytes()),
                   "size": binary.stat().st_size, "mtime": binary.stat().st_mtime},
        "fixture_source": [
            {"path": "research/tj-q002/fixture/state_adapter.c",
             "sha256": sha256_bytes((STUDY / "fixture/state_adapter.c").read_bytes())},
            {"path": "research/tj-q002/fixture/state_launcher.c",
             "sha256": sha256_bytes((STUDY / "fixture/state_launcher.c").read_bytes())},
        ],
        "fixture_executable": [
            {"path": str(FIXTURE), "sha256": sha256_bytes(FIXTURE.read_bytes()),
             "size": FIXTURE.stat().st_size},
            {"path": str(LAUNCHER), "sha256": sha256_bytes(LAUNCHER.read_bytes()),
             "size": LAUNCHER.stat().st_size},
        ],
        "doctor": json.loads(doctor.stdout) if doctor.returncode == 0 else {"stderr": doctor.stderr},
        "manifest_sha256": manifest_sha,
        "cache_isolation": "one fresh TRACEJIT_CACHE_DIR per pair; every run of a pair uses only that directory",
        "worktree": {
            "path": str(REPO / "target/tj-q002-src"),
            "commit": subprocess.run(["git", "-C", str(REPO / "target/tj-q002-src"), "rev-parse", "HEAD"],
                                     capture_output=True, text=True).stdout.strip(),
            "tree": subprocess.run(["git", "-C", str(REPO / "target/tj-q002-src"), "rev-parse", "HEAD^{tree}"],
                                   capture_output=True, text=True).stdout.strip(),
            "status": subprocess.run(["git", "-C", str(REPO / "target/tj-q002-src"), "status", "--porcelain"],
                                     capture_output=True, text=True).stdout,
        },
    }


def fs_type(path: pathlib.Path) -> str:
    best, best_len = None, -1
    real = os.path.realpath(path)
    for line in pathlib.Path("/proc/self/mountinfo").read_text().splitlines():
        pre, _, post = line.partition(" - ")
        if not post:
            continue
        point = pre.split()[4]
        if real == point or real.startswith(point.rstrip("/") + "/"):
            if len(point) > best_len:
                best, best_len = post.split()[0], len(point)
    return best


# --------------------------------------------------------------------------- modes

def freeze() -> int:
    pairs = build_pairs()
    identifiers = [item["id"] for item in pairs]
    if len(identifiers) != len(set(identifiers)):
        raise SystemExit("duplicate pair id")
    if len(pairs) > 96:
        raise SystemExit("pair cap exceeded")
    problems = []
    for item in pairs:
        if item["category"] in ("same_state_positive",) and not item[MODEL_EQUAL]:
            problems.append("%s: same-state pair is not model-equivalent" % item["id"])
        if item["category"] == "cross_state_equivalent" and not item[MODEL_EQUAL]:
            problems.append("%s: declared equivalent but the model separates it" % item["id"])
        if item["category"] == "mutation_control" and item[MODEL_EQUAL]:
            problems.append("%s: declared distinguishable but the model equates it" % item["id"])
        if item["expectation"] == "no_reuse" and item[MODEL_EQUAL]:
            problems.append("%s: expects no reuse but is model-equivalent" % item["id"])
    if problems:
        raise SystemExit("manifest inconsistency:\n" + "\n".join(problems))
    manifest = {
        "study": "TJ-Q002",
        "status": "frozen-before-production-run",
        "model_version": pm.MODEL_VERSION,
        "base_commit": "1fb25453a1cdeb3359d0ee04bb4396725132db92",
        "base_tree": "fe50619a560a6cd6681c87e220989e8292f90289",
        "pair_count": len(pairs),
        "pair_cap": 96,
        "categories": {category: sum(1 for item in pairs if item["category"] == category)
                       for category in sorted({item["category"] for item in pairs})},
        "sequences_used": len({item["sequence"] for item in pairs}),
        "families_used": sorted({item["family"] for item in pairs}),
        "fixture": {
            "sources": {
                "research/tj-q002/fixture/state_adapter.c": sha256_bytes((STUDY / "fixture/state_adapter.c").read_bytes()),
                "research/tj-q002/fixture/state_launcher.c": sha256_bytes((STUDY / "fixture/state_launcher.c").read_bytes()),
            },
            "executables": {
                "state_adapter": sha256_bytes(FIXTURE.read_bytes()),
                "state_launcher": sha256_bytes(LAUNCHER.read_bytes()),
            },
        },
        "protocol_sha256": sha256_bytes((STUDY / "PROTOCOL.md").read_bytes()),
        "correspondence_sha256": sha256_bytes((STUDY / "model-production-correspondence.md").read_bytes()),
        "selection_rule": "every pair is in the revision-4 enumeration; its model observations are computed from perm_model.observe and its equivalence class is recorded, not assumed",
        "pairs": pairs,
    }
    path = STUDY / "pair-manifest.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    print("frozen %d pairs -> %s" % (len(pairs), path))
    print("categories", manifest["categories"])
    print("sequences used", manifest["sequences_used"], "families", manifest["families_used"])
    print("manifest sha256", sha256_bytes(path.read_bytes()))
    return 0


def run(binary: pathlib.Path) -> int:
    manifest_path = STUDY / "pair-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest_sha = sha256_bytes(manifest_path.read_bytes())
    if binary.stat().st_mtime < manifest_path.stat().st_mtime:
        print("warning: binary is older than the frozen manifest", file=sys.stderr)
    TMPROOT.mkdir(parents=True, exist_ok=True)
    env = environment(binary, manifest_sha)
    out = STUDY / "evidence/production"
    out.mkdir(parents=True, exist_ok=True)
    (STUDY / "environment.json").write_text(json.dumps(env, indent=2) + "\n")

    results = []
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(dir=str(TMPROOT), prefix="pair-") as temporary:
        root = pathlib.Path(temporary)
        for index, item in enumerate(manifest["pairs"]):
            pair_root = root / item["id"]
            pair_root.mkdir(parents=True, exist_ok=True)
            record = execute_pair(item, binary, pair_root)
            results.append(record)
            print("%-4s %-24s %-14s %-22s %s" % (
                record["id"], record["command"], record["production_decision"],
                record["correctness"], record["model_agreement"]), flush=True)

    elapsed = round(time.perf_counter() - started, 2)
    counts = {}
    for record in results:
        counts[record["correctness"]] = counts.get(record["correctness"], 0) + 1
    payload = {
        "study": "TJ-Q002",
        "manifest_sha256": manifest_sha,
        "binary": env["binary"],
        "fixture": env["fixture_executable"],
        "pair_count": len(results),
        "elapsed_s": elapsed,
        "counts": counts,
        "pairs": results,
    }
    (out / "pairs.json").write_text(json.dumps(payload, indent=2) + "\n")
    (out / "manifest.sha256").write_text(manifest_sha + "  pair-manifest.json\n")
    print("wrote %d pair records in %.2fs" % (len(results), elapsed))
    print("counts", counts)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--binary", default=str(REPO / "target/tj-q002-src/target/release/tracejit"))
    args = parser.parse_args()
    if args.freeze == args.run:
        parser.error("choose exactly one of --freeze and --run")
    if args.freeze:
        return freeze()
    if os.geteuid() == 0:
        print("refusing: the modelled rules assume an unprivileged caller", file=sys.stderr)
        return 1
    return run(pathlib.Path(args.binary).resolve())


if __name__ == "__main__":
    sys.exit(main())
