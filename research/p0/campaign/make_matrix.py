#!/usr/bin/env python3
"""Deterministic, preregistered case-matrix generator for the P0 audit.

The emitted matrix is frozen evidence: it is committed before the campaign runs, and
`run_campaign.py` refuses to run without it. Regenerating it must produce byte-identical
output, so there is no randomness here; each case carries a fixed seed used only for audit
identification.

Case shape
----------
prestate   complete description of the workspace state A (dirs, files, symlinks, hardlinks)
mutation   the paired-state edit that turns A into B (workspace edits plus runtime attributes:
           env, umask, rlimits, stdin, cwd)
runtime    process attributes applied to both A runs
prediction the preregistered expectation, recorded so a wrong prediction is visible rather
           than silently reconciled
"""
import copy
import json
import pathlib
import sys

SEED = 20261207
OUT = pathlib.Path(__file__).with_name("matrix.json")


def file(path, data, mode=0o644, mtime=1577836800):
    return {"path": path, "data": data, "mode": mode, "mtime": mtime}


def base_state():
    """The shared minimal pre-state used by most families."""
    return {
        "dirs": [{"path": "sub", "mode": 0o755}],
        "files": [file("input.txt", "alpha\n")],
        "symlinks": [{"path": "link", "target": "input.txt"}],
        "hardlinks": [],
    }


def with_extra(state, **changes):
    result = copy.deepcopy(state)
    for key, value in changes.items():
        if key in ("files", "dirs", "symlinks", "hardlinks"):
            result[key].extend(copy.deepcopy(value))
        else:
            raise KeyError(key)
    return result


def case(
    identifier,
    family,
    argv,
    prestate,
    mutation,
    prediction,
    hypothesis,
    control,
    notes="",
    runtime=None,
    cwd=".",
    guard_mode="strict",
    contract=None,
):
    runtime = runtime or {}
    runtime_block = {
        "env": runtime.get("env", {}),
        "umask": runtime.get("umask", 0o022),
        "nofile": runtime.get("nofile"),
        "stdin": runtime.get("stdin", {"kind": "devnull"}),
    }
    for extra in ("sequence", "sequence_env"):
        if extra in runtime:
            runtime_block[extra] = runtime[extra]
    return {
        "id": identifier,
        "family": family,
        "seed": SEED,
        "hypothesis": hypothesis,
        "control": control,
        "command": {
            "argv": argv,
            "cwd": cwd,
            "guard_mode": guard_mode,
            "contract": contract,
        },
        "runtime": runtime_block,
        "prestate": prestate,
        "mutation": mutation,
        "prediction": prediction,
        "notes": notes,
    }


def change(path, data, **kwargs):
    return {"files": [file(path, data, **kwargs)]}


def cases():
    out = []
    add = out.append
    base = base_state()

    # ---------------------------------------------------------------- A. path aliases
    fam = "path_aliases"
    hyp = "An alias of a guarded inode is guarded by the bytes the process actually read."
    pre = base
    add(case("ALIAS-01", fam, ["read_print", "input.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Plain relative path; the content change must invalidate."))
    add(case("ALIAS-02", fam, ["read_print", "./input.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Dot-relative spelling of the same dependency."))
    add(case("ALIAS-03", fam, ["read_print", "sub/../input.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "No lexical .. collapse is claimed; the path the process passed is replayed."))
    add(case("ALIAS-04", fam, ["read_print", "link"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Symlink to the dependency; target bytes change."))
    add(case("ALIAS-05", fam, ["read_print", "link"],
             with_extra(pre, files=[file("other.txt", "beta\n")]),
             {"symlinks": [{"path": "link", "target": "other.txt"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Symlink retargeted onto different bytes before reuse."))
    add(case("ALIAS-06", fam, ["read_print", "link"],
             with_extra(pre, files=[file("other.txt", "alpha\n")]),
             {"symlinks": [{"path": "link", "target": "other.txt"}]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Retargeted symlink resolves to identical bytes: a hit whose observation is unchanged."))
    add(case("ALIAS-07", fam, ["read_print", "hard"],
             with_extra(pre, hardlinks=[{"path": "hard", "target": "input.txt"}]),
             {"rename": [{"from": "input.txt", "to": "input.renamed"}]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "The alias stays valid after the other name is renamed away; bytes are unchanged."))
    add(case("ALIAS-08", fam, ["read_print", "hard"],
             with_extra(pre, hardlinks=[{"path": "hard", "target": "input.txt"}]),
             {"remove": ["input.txt"], "files": [file("input.txt", "omega\n")]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Path recreated with different bytes; the alias still reaches the recorded inode."))
    add(case("ALIAS-09", fam, ["read_print", "hard"],
             with_extra(pre, hardlinks=[{"path": "hard", "target": "input.txt"}]),
             {"remove": ["hard"], "files": [file("hard", "gamma\n")]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "The alias name is replaced by a different inode with different bytes."))
    add(case("ALIAS-10", fam, ["read_two", "input.txt", "link"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Two spellings of one dependency in one command."))
    add(case("ALIAS-11", fam, ["read_print", "sub/input.txt"],
             with_extra(pre, files=[file("sub/input.txt", "nested\n")]),
             {"rename": [{"from": "sub/input.txt", "to": "sub/renamed.txt"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Directory-relative read whose target disappears."))
    add(case("ALIAS-12", fam, ["read_print", "dirlink/input.txt"],
             with_extra(pre, files=[file("sub/input.txt", "alpha\n"), file("sub2/input.txt", "alpha\n")],
                        dirs=[{"path": "sub2", "mode": 0o755}],
                        symlinks=[{"path": "dirlink", "target": "sub"}]),
             {"symlinks": [{"path": "dirlink", "target": "sub2"}]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Retargeted directory symlink resolves to identical bytes: sound hit."))
    add(case("ALIAS-13", fam, ["read_print", "dirlink/input.txt"],
             with_extra(pre, files=[file("sub/input.txt", "alpha\n"), file("sub2/input.txt", "delta\n")],
                        dirs=[{"path": "sub2", "mode": 0o755}],
                        symlinks=[{"path": "dirlink", "target": "sub"}]),
             {"symlinks": [{"path": "dirlink", "target": "sub2"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Retargeted directory symlink resolves to different bytes."))
    add(case("ALIAS-14", fam, ["read_print", "link2"],
             with_extra(pre, files=[file("other.txt", "beta\n")],
                        symlinks=[{"path": "link2", "target": "link"}]),
             {"symlinks": [{"path": "link", "target": "other.txt"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Two-hop symlink chain retargeted at the middle link."))

    # ------------------------------------------------------- B. rename / unlink / recreate
    fam = "rename_unlink_recreate"
    hyp = "Preconditions of a recorded mutation are re-checked, and a rename is an input when its source bytes were observed."
    add(case("RENAME-01", fam, ["copy_in", "input.txt", "output.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Producer output whose input changed."))
    add(case("RENAME-02", fam, ["copy_in", "input.txt", "output.txt"], pre, {"remove": ["input.txt"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Input removed: the fresh execution fails, so a hit would expose a different exit/streams."))
    add(case("RENAME-03", fam, ["copy_in", "input.txt", "output.txt"], pre,
             {"rename": [{"from": "input.txt", "to": "moved.txt"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Input renamed away; fresh execution cannot open it."))
    add(case("RENAME-04", fam, ["unlink_path", "input.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Deletion: the deleted bytes are an input, so a content change must invalidate."))
    add(case("RENAME-05", fam, ["unlink_path", "input.txt"], pre, {"remove": ["input.txt"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "A refused deletion must stay fatal rather than replay 'unlink-ok'."))
    add(case("RENAME-06", fam, ["rename_move", "input.txt", "renamed.txt"], pre,
             {"remove": ["input.txt"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Rename source vanished; the cached rename would succeed where fresh fails."))
    add(case("RENAME-07", fam, ["rename_move", "input.txt", "renamed.txt"], pre,
             {"files": [file("renamed.txt", "occupant\n")]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Rename over an existing destination replaces it; the observation is unchanged either way."))
    add(case("RENAME-08", fam, ["mkdir_existing", "sub"], pre, {"remove": ["sub"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "EEXIST became success; replaying 'mkdir-errno=17' would be a false hit."))
    add(case("RENAME-09", fam, ["truncate_path", "output.txt"],
             with_extra(pre, files=[file("output.txt", "occupant payload\n")]),
             {"remove": ["output.txt"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Truncate target removed; fresh execution fails."))
    add(case("RENAME-10", fam, ["append_out", "log.txt", "marker\n"],
             with_extra(pre, files=[file("log.txt", "line one\n")]),
             {"files": [file("log.txt", "line zero\nline one\n")]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Append result depends on the existing prefix, which changed."))
    add(case("RENAME-11", fam, ["write_then_read", "scratch.txt", "abc"],
             with_extra(pre, files=[file("scratch.txt", "a much longer pre-existing payload\n")]),
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Truncating create then read: the pre-existing contents cannot influence the result."))
    add(case("RENAME-12", fam, ["copy_in", "input.txt", "output.txt"], pre,
             {"rename": [{"from": "input.txt", "to": "input2.txt"}],
              "hardlinks": [{"path": "input.txt", "target": "input2.txt"}]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Rename plus hardlink restores the same inode at the recorded path."))

    # ------------------------------------------------------- C. descriptor identity
    fam = "descriptor_identity"
    hyp = "Descriptor-derived metadata is a guard on the named object the descriptor reached."
    add(case("FD-01", fam, ["fd_stat_print", "input.txt"], pre, change("input.txt", "alphab\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "The printed fstat projection includes size, so a longer rewrite must invalidate."))
    add(case("FD-02", fam, ["fd_stat_print", "input.txt"], pre,
             {"chmod": [{"path": "input.txt", "mode": 0o600}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Mode is printed, so a mode change must invalidate."))
    add(case("FD-03", fam, ["fd_stat_print", "link"],
             with_extra(pre, files=[file("other.txt", "alpha\n")]),
             {"symlinks": [{"path": "link", "target": "other.txt"}]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Alias retargeted onto a file with identical metadata: the projection is unchanged."))
    add(case("FD-04", fam, ["write_then_read", "scratch.txt", "xyz"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Intra-run create/write/read ordering with no mutation."))
    add(case("FD-05", fam, ["append_out", "log.txt", "marker\n"],
             with_extra(pre, files=[file("log.txt", "line one\n")]),
             {"files": [file("log.txt", "line one\nline two\n")]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Append precondition changed: the recorded result no longer describes the workspace."))
    add(case("FD-06", fam, ["create_out", "out.bin", "payload"],
             with_extra(pre, files=[file("out.bin", "previous\n")]),
             {"chmod": [{"path": "out.bin", "mode": 0o600}]},
             {"warm": "HIT", "decision": "HIT", "observation": "mode"}, hyp, "hypothesis_probe",
             "Output pre-state mode changed 0644 -> 0600. A fresh O_TRUNC keeps 0600, while a "
             "restore writes the recorded 0644. Output-metadata hypothesis."))
    add(case("FD-07", fam, ["create_out", "out.bin", "payload"],
             with_extra(pre, files=[file("out.bin", "previous\n")]), {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Output pre-state content differs but is truncated; result bytes are identical."))
    add(case("FD-08", fam, ["mkdir_out", "outdir"],
             with_extra(pre, dirs=[{"path": "outdir", "mode": 0o755}]), {},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "mkdir on an existing directory is EEXIST; fresh and cached must agree."))

    # --------------------------------------------------- D. read/write ordering
    fam = "read_write_ordering"
    hyp = "The order of reads and writes inside the recorded run does not change which pre-state bytes are guarded."
    add(case("ORDER-01", fam, ["read_two", "input.txt", "input.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "The same dependency read twice."))
    add(case("ORDER-02", fam, ["copy_in", "input.txt", "input.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Self-copy: the input and the output are the same path."))
    add(case("ORDER-03", fam, ["read_print", "input.txt"], pre,
             {"files": [file("input.txt", "beta\n", mtime=1577836800)]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Same-size rewrite with the original mtime restored (metadata cannot stand in for content)."))
    add(case("ORDER-04", fam, ["write_then_read", "scratch.txt", "abc"],
             with_extra(pre, files=[file("scratch.txt", "longer pre-existing payload\n")]), {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Write-before-read ordering makes the pre-state contents irrelevant."))
    add(case("ORDER-05", fam, ["write_then_read", "scratch.txt", "abc"],
             with_extra(pre, files=[file("scratch.txt", "protected\n", mode=0o400)]), {},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Read-only output pre-state: fresh fails, so reuse must not replay success."))
    add(case("ORDER-06", fam, ["read_two", "input.txt", "other.txt"],
             with_extra(pre, files=[file("other.txt", "other\n")]),
             change("other.txt", "changed\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Second dependency changed."))
    add(case("ORDER-07", fam, ["truncate_path", "output.txt"],
             with_extra(pre, files=[file("output.txt", "occupant payload\n")]), {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Truncate of an existing file with no mutation."))
    add(case("ORDER-08", fam, ["read_print", "input.txt"],
             with_extra(pre, files=[file("input.txt", "alpha\n")]), {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "No-op mutation: the positive-hit control for the family."))
    add(case("ORDER-09", fam, ["append_out", "log.txt", "marker\n"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Append to an absent file creates it; no mutation between runs."))
    add(case("ORDER-10", fam, ["copy_in", "input.txt", "sub/output.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Output in a subdirectory, input changed."))

    # ---------------------------------------------- E. metadata-dependent control flow
    fam = "metadata_control_flow"
    hyp = "Every metadata field that steers control flow is guarded, not only content."
    add(case("META-01", fam, ["mode_gate", "input.txt", "plain\n", "executable\n"], pre,
             {"chmod": [{"path": "input.txt", "mode": 0o000}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Executable-bit gate: 0644 -> 0000 flips the branch."))
    add(case("META-02", fam, ["mode_gate", "input.txt", "plain\n", "executable\n"], pre,
             {"chmod": [{"path": "input.txt", "mode": 0o755}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Executable-bit gate: 0644 -> 0755 flips the branch."))
    add(case("META-03", fam, ["mode_gate", "input.txt", "plain\n", "executable\n"], pre,
             {"chmod": [{"path": "input.txt", "mode": 0o604}]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Write-bit change that the gate does not read: the branch is the same."))
    add(case("META-04", fam, ["size_gate", "input.txt", "16", "small\n", "large\n"], pre,
             change("input.txt", "aaaaaaaaaaaaaaaaaaaaaaaa\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Size gate flips at 16 bytes."))
    add(case("META-05", fam, ["size_gate", "input.txt", "16", "small\n", "large\n"], pre,
             change("input.txt", "bravo\n"),
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Same-size rewrite below the threshold: the gate reads the same value."))
    add(case("META-06", fam, ["stat_print", "input.txt"], pre,
             {"touch": [{"path": "input.txt", "mtime": 1609459200}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "The command prints mtime, so a touch must invalidate."))
    add(case("META-07", fam, ["stat_print", "input.txt"], pre,
             change("input.txt", "alphb\n", mtime=1577836800),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Same mtime, same size, different bytes and different printed size? Size is printed, "
             "so the projection changes."))
    add(case("META-08", fam, ["fd_stat_print", "input.txt"], pre,
             {"hardlinks": [{"path": "alias", "target": "input.txt"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "nlink is printed and changes when a hardlink is added."))
    add(case("META-09", fam, ["stat_print", "sub"], pre,
             {"chmod": [{"path": "sub", "mode": 0o700}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Directory-mode metadata steers the printed projection."))
    add(case("META-10", fam, ["access_print", "input.txt"], pre,
             {"chmod": [{"path": "input.txt", "mode": 0o000}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Access check result flips."))
    add(case("META-11", fam, ["access_print", "input.txt"], pre,
             {"chmod": [{"path": "input.txt", "mode": 0o600}]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Still readable: the access answer is unchanged."))
    add(case("META-12", fam, ["stat_print", "input.txt"], pre,
             {"symlinks": [{"path": "input.txt", "target": "other.txt"}],
              "files": [file("other.txt", "alpha\n")]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "File replaced by a symlink to identical content: stat follows and reports equivalent "
             "metadata, so the printed projection is unchanged."))

    # ---------------------------------------------------- F. failed operations / negative
    fam = "negative_lookups"
    hyp = "A negative result is a guardable observation: absence that becomes presence must invalidate."
    add(case("NEG-01", fam, ["neg_lookup", "missing.txt"], pre,
             {"files": [file("missing.txt", "appeared\n")]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Absence became presence."))
    add(case("NEG-02", fam, ["neg_lookup", "input.txt"], pre, {"remove": ["input.txt"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Presence became absence."))
    add(case("NEG-03", fam, ["neg_lookup", "missing.txt"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Stable absence: positive-hit control."))
    add(case("NEG-04", fam, ["errno_print", "missing.txt"], pre,
             {"files": [file("missing.txt", "appeared\n")]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "ENOENT became success; replaying the errno would be a false hit."))
    add(case("NEG-05", fam, ["errno_print", "input.txt"], pre,
             {"chmod": [{"path": "input.txt", "mode": 0o000}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Permission failure replaced success."))
    add(case("NEG-06", fam, ["readlink_print", "link"], pre,
             {"symlinks": [{"path": "link", "target": "sub"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "readlink result changed."))
    add(case("NEG-07", fam, ["readlink_print", "input.txt"], pre,
             {"remove": ["input.txt"],
              "symlinks": [{"path": "input.txt", "target": "elsewhere"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "EINVAL became a target string."))
    add(case("NEG-08", fam, ["unlink_path", "missing.txt"], pre,
             {"files": [file("missing.txt", "appeared\n")]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "ENOENT became a successful deletion."))
    add(case("NEG-09", fam, ["mkdir_existing", "sub"], pre, {"remove": ["sub"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Directory present became absent; EEXIST became success."))
    add(case("NEG-10", fam, ["read_print", "dangling"],
             with_extra(pre, symlinks=[{"path": "dangling", "target": "nowhere.txt"}]),
             {"symlinks": [{"path": "dangling", "target": "input.txt"}]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Dangling symlink began resolving to real bytes."))

    # ------------------------------------------------------------- G. runtime contract
    fam = "runtime_contract"
    hyp = "Records from different execution contracts or environment identities are never interchangeable."
    add(case("CONTRACT-01", fam, ["create_out", "out.txt", "controlled"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Same contract on both runs; audited or refused, never mixed.", contract="allocator-entropy-v1"))
    add(case("CONTRACT-02", fam, ["read_print", "input.txt"], pre,
             {"contract": "allocator-entropy-v1"},
             {"warm": "HIT", "decision": "MISS"}, hyp, "isolation",
             "Native record, controlled invocation: the identity must not match.",
             contract=None))
    add(case("CONTRACT-03", fam, ["getenv_print", "P0_VAR"], pre,
             {"env": {"P0_VAR": "changed"}},
             {"warm": "HIT", "decision": "MISS"}, hyp, "forced_invalidation",
             "Environment is part of the identity, so this is an identity miss, not a guard deopt.",
             runtime={"env": {"P0_VAR": "original"}}))
    add(case("CONTRACT-04", fam, ["read_print", "input.txt"], pre, change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Fast guard mode still re-checks every recorded dependency.",
             guard_mode="fast"))
    add(case("CONTRACT-05", fam, ["append_out", "log.txt", "marker\n"], pre,
             change("input.txt", "beta\n"),
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Unrelated change under an unrelated dependency: sound hit.",
             guard_mode="fast"))
    add(case("CONTRACT-06", fam, ["read_print", "input.txt"], pre, {"contract": ""},
             {"warm": "HIT", "decision": "MISS"}, hyp, "isolation",
             "Controlled record, native invocation in B: the identity must not match.",
             contract="compiler-runtime-v1"))
    add(case("CONTRACT-07", fam, ["getenv_print", "TRACEJIT_ADMISSION"], pre,
             {"env": {"TRACEJIT_ADMISSION": "never"}},
             {"warm": "HIT", "decision": "MISS"}, hyp, "forced_invalidation",
             "A TraceJIT-namespaced variable is part of cache identity.",
             runtime={"env": {"TRACEJIT_ADMISSION": "always"}}))
    add(case("CONTRACT-08", fam, ["read_print", "input.txt"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Native, strict, no mutation: positive-hit control."))

    # ------------------------------------------------------- H. hidden userspace deps
    fam = "hidden_userspace"
    hyp = "A dependency that never crosses a modelled syscall is outside the claim; the campaign must still detect it."
    add(case("HIDDEN-01", fam, ["rdtsc_print"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "differs"}, hyp, "planted_mismatch",
             "RDTSC is a userspace-only observation. Documented boundary; used here as the "
             "end-to-end planted mismatch that the oracle must detect."))
    add(case("HIDDEN-02", fam, ["auxv_random_print"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "differs"}, hyp, "planted_mismatch",
             "AT_RANDOM is a userspace-only observation. Documented boundary; detector control."))
    add(case("HIDDEN-03", fam, ["rdtsc_print"], pre,
             {"files": [file("input.txt", "beta\n")]},
             {"warm": "HIT", "decision": "HIT", "observation": "differs"}, hyp, "planted_mismatch",
             "Planted mismatch with an unrelated workspace change."))
    add(case("HIDDEN-04", fam, ["auxv_random_print"], pre,
             {"files": [file("input.txt", "beta\n")]},
             {"warm": "HIT", "decision": "HIT", "observation": "differs"}, hyp, "planted_mismatch",
             "Second AT_RANDOM detector control."))
    add(case("HIDDEN-05", fam, ["getenv_print", "P0_VAR"], pre,
             {"env": {"P0_VAR": "second"}},
             {"warm": "HIT", "decision": "MISS"}, hyp, "forced_invalidation",
             "libc getenv dependency is covered by the environment hash.",
             runtime={"env": {"P0_VAR": "first"}}))
    add(case("HIDDEN-06", fam, ["cwd_print"], pre, {"cwd": "sub"},
             {"warm": "HIT", "decision": "MISS"}, hyp, "forced_invalidation",
             "Working directory is part of the identity."))
    add(case("HIDDEN-07", fam, ["read_stdin_print"],
             with_extra(pre, files=[file("stdin.txt", "alpha\n"), file("stdin2.txt", "beta\n")]),
             {"stdin": {"kind": "file", "path": "stdin2.txt"}},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Stdin content became a different file: the stream read must be guarded or refused.",
             runtime={"stdin": {"kind": "file", "path": "stdin.txt"}}))
    add(case("HIDDEN-08", fam, ["read_stdin_print"],
             with_extra(pre, files=[file("stdin.txt", "alpha\n")]), {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Same stdin file on both runs.",
             runtime={"stdin": {"kind": "file", "path": "stdin.txt"}}))
    add(case("HIDDEN-09", fam, ["read_stdin_print"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "/dev/null stdin: empty read is stable."))
    add(case("HIDDEN-10", fam, ["read_print", "input.txt"], pre,
             {"env": {"P0_UNRELATED": "x"}},
             {"warm": "HIT", "decision": "MISS"}, hyp, "forced_invalidation",
             "Any environment change is an identity miss, even if unused."))

    # ----------------------------------------------------- I. multiple retained candidates
    fam = "multiple_candidates"
    hyp = "A retained candidate is reusable only while its own guards still hold."
    roots = pathlib.Path(__file__).resolve().parent
    add(case("CANDIDATE-01", fam, ["read_print", "input.txt"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             notes="sequence_case", runtime={"sequence": [("input.txt", "beta\n"), ("input.txt", "alpha\n")]}))
    add(case("CANDIDATE-02", fam, ["read_print", "input.txt"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             notes="sequence_case", runtime={"sequence": [("input.txt", "beta\n"), ("input.txt", "gamma\n"), ("input.txt", "alpha\n")]}))
    add(case("CANDIDATE-03", fam, ["neg_lookup", "missing.txt"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             notes="sequence_case",
             runtime={"sequence": [("input.txt", "beta\n"), ("input.txt", "alpha\n")]}))
    add(case("CANDIDATE-04", fam, ["create_out", "out.txt", "payload"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             notes="sequence_case", runtime={"sequence": [("input.txt", "beta\n"), ("input.txt", "alpha\n")]}))
    add(case("CANDIDATE-05", fam, ["copy_in", "input.txt", "output.txt"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             notes="sequence_case", runtime={"sequence": [("input.txt", "beta\n"), ("input.txt", "alpha\n")]}))
    add(case("CANDIDATE-06", fam, ["read_two", "input.txt", "other.txt"],
             with_extra(pre, files=[file("other.txt", "other\n")]), {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             notes="sequence_case", runtime={"sequence": [("input.txt", "beta\n"), ("input.txt", "alpha\n")]}))
    add(case("CANDIDATE-07", fam, ["getenv_print", "P0_VAR"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             notes="sequence_case",
             runtime={"env": {"P0_VAR": "one"}, "sequence_env": [{"P0_VAR": "two"}, {"P0_VAR": "one"}]}))

    # -------------------------------------------------------- J. restoration / fs state
    fam = "restoration_state"
    hyp = "A restored observation matches the workspace a fresh execution from the same pre-state leaves."
    add(case("RESTORE-01", fam, ["create_out", "out.txt", "payload"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Single output restored on a hit."))
    add(case("RESTORE-02", fam, ["create_out", "out.txt", "payload"],
             with_extra(pre, files=[file("out.txt", "previous\n", mode=0o600)]),
             {"remove": ["out.txt"]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Output pre-state removed between record and reuse."))
    add(case("RESTORE-03", fam, ["create_out", "out.txt", "payload"],
             with_extra(pre, files=[file("out.txt", "previous\n")]),
             {"chmod": [{"path": "out.txt", "mode": 0o755}]},
             {"warm": "HIT", "decision": "HIT", "observation": "mode"}, hyp, "hypothesis_probe",
             "Output pre-state mode changed to 0755: the output-metadata hypothesis with an "
             "executable mode."))
    add(case("RESTORE-04", fam, ["mkdir_out", "outdir"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Directory output restored."))
    add(case("RESTORE-05", fam, ["symlink_make", "input.txt", "created-link"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Symlink output restored."))
    add(case("RESTORE-06", fam, ["delete_then_create", "out.txt", "payload"],
             with_extra(pre, files=[file("out.txt", "previous\n")]), {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Delete-and-recreate output over a differing pre-state."))
    add(case("RESTORE-07", fam, ["rename_move", "input.txt", "renamed.txt"], pre, {},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Rename restored: the source is gone and the destination exists."))
    add(case("RESTORE-08", fam, ["create_out", "out.txt", "payload"],
             with_extra(pre, symlinks=[{"path": "out.txt", "target": "elsewhere"}]), {},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Output destination is a symlink: restoration must refuse rather than follow."))
    add(case("RESTORE-09", fam, ["append_out", "log.txt", "marker\n"],
             with_extra(pre, files=[file("log.txt", "line one\n")]),
             {"remove": ["log.txt"]},
             {"warm": "HIT", "decision": "DEOPT"}, hyp, "forced_invalidation",
             "Append target removed: the fresh result differs from the recorded append."))
    add(case("RESTORE-10", fam, ["write_then_read", "scratch.txt", "abc"], pre,
             {"files": [file("scratch.txt", "stale payload that must be replaced\n")]},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Truncating output over a stale pre-state."))

    # --------------------------------------------------------- K. process attributes
    fam = "process_attributes"
    hyp = "Process attributes that change file creation or observable metadata outside env/cwd/argv are unobserved pre-state."
    add(case("PROC-01", fam, ["create_out", "out.txt", "payload"], pre, 
             {"remove": ["out.txt"], "umask": 0o077},
             {"warm": "HIT", "decision": "HIT", "observation": "mode"}, hyp, "hypothesis_probe",
             "Output removed and umask 022 -> 077: the fresh run creates 0600, a recorded restore "
             "writes 0644. umask is not in the identity list, so this is the leading hypothesis."))
    add(case("PROC-02", fam, ["mkdir_out", "outdir"], pre, 
             {"remove": ["outdir"], "umask": 0o077},
             {"warm": "HIT", "decision": "HIT", "observation": "mode"}, hyp, "hypothesis_probe",
             "Recreated directory under a changed umask."))
    add(case("PROC-03", fam, ["create_out", "out.txt", "payload"], pre, 
             {"remove": ["out.txt"], "umask": 0o002},
             {"warm": "HIT", "decision": "HIT", "observation": "mode"}, hyp, "hypothesis_probe",
             "Output removed and umask 022 -> 002: the fresh file becomes 0664."))
    add(case("PROC-04", fam, ["create_out", "out.txt", "payload"], pre, 
             {"remove": ["out.txt"], "umask": 0o022},
             {"warm": "HIT", "decision": "HIT", "observation": "mode"}, hyp, "hypothesis_probe",
             "Recorded under umask 077 (0600), recreated under 022 (0644): the reverse direction.",
             runtime={"umask": 0o077}))
    add(case("PROC-05", fam, ["create_out", "out.txt", "payload"], pre, 
             {"umask": 0o022},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "Unchanged umask: control."))
    add(case("PROC-06", fam, ["create_out", "out.txt", "payload"], pre, 
             {"nofile": 1024},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "RLIMIT_NOFILE change: no observable difference expected.",
             runtime={"nofile": 64}))
    add(case("PROC-07", fam, ["read_print", "input.txt"], pre, 
             {"nofile": 4096},
             {"warm": "HIT", "decision": "HIT", "observation": "same"}, hyp, "positive_hit",
             "RLIMIT_NOFILE change on a read-only command: no observable difference expected.",
             runtime={"nofile": 64}))
    add(case("PROC-08", fam, ["append_out", "log.txt", "marker\n"], pre, 
             {"remove": ["log.txt"], "umask": 0o077},
             {"warm": "HIT", "decision": "HIT", "observation": "mode"}, hyp, "hypothesis_probe",
             "Append creating a new file under a changed umask."))

    return out


def main():
    matrix = cases()
    identifiers = [entry["id"] for entry in matrix]
    if len(identifiers) != len(set(identifiers)):
        sys.exit("duplicate case identifier")
    document = {
        "matrix_version": 1,
        "seed": SEED,
        "generated_by": "research/p0/campaign/make_matrix.py",
        "frozen": True,
        "case_count": len(matrix),
        "families": sorted({entry["family"] for entry in matrix}),
        "cases": matrix,
    }
    text = json.dumps(document, indent=1, sort_keys=True) + "\n"
    OUT.write_text(text)
    families = {}
    for entry in matrix:
        families[entry["family"]] = families.get(entry["family"], 0) + 1
    print(f"wrote {OUT} with {len(matrix)} cases")
    for name in sorted(families):
        print(f"  {name}: {families[name]}")


if __name__ == "__main__":
    main()
