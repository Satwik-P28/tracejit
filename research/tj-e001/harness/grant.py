"""Independently issued clearance grants for TJ-E001 revision 1.3.1.

Review item E001-B8. There is no in-process ``register_clearance`` call. A grant
is a JSON file issued outside this study tree by the clearance holder. It is
bound to:

* the study revision and the exact reviewed commit and tree;
* the SHA-256 of every frozen artifact the decision depends on;
* the environment fingerprint of the collected host pin and the tested binary;
* the permitted scope, workload set, repetition set and trial count.

A grant that does not match the current artifacts exactly is refused. A grant
whose ``test_mode`` flag is true may be issued against a dirty worktree for
synthetic tests, and it can never activate the production adapter.

No grant exists in revision 1.3.1. Every execution path refuses until one is
issued after independent review.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from .model import REPETITIONS, REVISION, TRIALS
from .registry import Population

STUDY_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = STUDY_ROOT.parent.parent

ARTIFACT_FILES = {
    "population": "population.json",
    "protocol": "protocol.json",
    "input_manifest": "corpus/input-manifest.json",
    "derived_manifest": "corpus/derived-manifest.json",
    "pinned_artifacts": "corpus/pinned-artifacts.json",
    "command_map": "corpus/command-map.json",
    "model": "harness/model.py",
    "runner": "harness/runner.py",
    "adapter": "harness/adapter.py",
    "experiment": "harness/experiment.py",
    "verifier": "harness/verifier.py",
    "accounting": "harness/accounting.py",
    "decision": "harness/decision.py",
}
PILOT_REPETITIONS: Tuple[int, ...] = (5,)
FULL_REPETITIONS: Tuple[int, ...] = REPETITIONS
GRANT_KEYS = (
    "study",
    "revision",
    "token",
    "scope",
    "workload_ids",
    "repetitions",
    "trials",
    "commit",
    "tree",
    "worktree_clean",
    "artifacts",
    "environment_fingerprint",
    "binary_sha256",
    "test_mode",
    "issued_by",
    "issued_at",
)


class ClearanceError(RuntimeError):
    """Workload execution is not authorised by a matching issued grant."""


@dataclass(frozen=True)
class Grant:
    token: str
    kind: str
    workload_ids: Tuple[str, ...]
    repetitions: Tuple[int, ...]
    trials: int
    test_mode: bool

    def covers(self, workload_id: str, n: int) -> None:
        if workload_id not in self.workload_ids:
            raise ClearanceError("%s is outside the cleared workload set" % workload_id)
        if n not in self.repetitions:
            raise ClearanceError("N=%d is outside the cleared repetition set" % n)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git(*arguments: str) -> str:
    result = subprocess.run(["git", "-C", str(REPO_ROOT), *arguments],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise ClearanceError("cannot read the reviewed commit: %s"
                             % (result.stderr.strip() or result.stdout.strip()))
    return result.stdout.strip()


def reviewed_artifacts() -> dict:
    """Digest the artifacts a grant must name. Never rewrites one."""
    artifacts = {}
    for name, relative in ARTIFACT_FILES.items():
        path = STUDY_ROOT / relative
        if not path.is_file():
            raise ClearanceError("reviewed artifact is missing: %s" % relative)
        artifacts[name] = _sha256(path)
    status = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "status", "--porcelain", "--",
         str(STUDY_ROOT.relative_to(REPO_ROOT))],
        capture_output=True, text=True)
    if status.returncode != 0:
        raise ClearanceError("cannot read the worktree state")
    return {
        "commit": _git("rev-parse", "HEAD"),
        "tree": _git("rev-parse", "HEAD^{tree}"),
        "worktree_clean": not status.stdout.strip(),
        "artifacts": artifacts,
    }


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ClearanceError(message)


def load_grant(path, *, kind: str, population: Population, artifacts: dict,
               environment_fingerprint: str, binary_sha256: str) -> Grant:
    """Load and validate one issued grant. Never creates or widens one."""
    grant_path = Path(path).resolve()
    _require(grant_path.is_file(), "clearance grant does not exist: %s" % grant_path)
    _require(STUDY_ROOT not in grant_path.parents and grant_path != STUDY_ROOT,
             "a clearance grant must be issued outside the study tree")
    try:
        data = json.loads(grant_path.read_text())
    except (OSError, ValueError) as error:
        raise ClearanceError("clearance grant is not readable JSON: %s" % error) from error
    _require(isinstance(data, dict), "clearance grant is not an object")
    _require(set(data) == set(GRANT_KEYS),
             "clearance grant does not name exactly the registered fields")
    _require(data["study"] == "TJ-E001", "clearance grant is for another study")
    _require(data["revision"] == REVISION,
             "clearance grant revision %r != %r" % (data["revision"], REVISION))
    _require(isinstance(data["token"], str) and len(data["token"]) == 64
             and all(character in "0123456789abcdef" for character in data["token"]),
             "clearance token must be 64 lowercase hex characters")
    _require(data["scope"] == kind,
             "clearance grant scope %r does not match the request %r"
             % (data["scope"], kind))
    _require(kind in ("pilot", "full"), "unregistered clearance scope: %r" % (kind,))

    expected_repetitions = PILOT_REPETITIONS if kind == "pilot" else FULL_REPETITIONS
    repetitions = tuple(data["repetitions"])
    _require(set(repetitions) == set(expected_repetitions),
             "clearance repetitions %r != registered %r"
             % (repetitions, expected_repetitions))
    _require(data["trials"] == TRIALS,
             "clearance must permit exactly %d independent trials" % TRIALS)

    expected_ids = tuple(population.scope_ids(kind))
    workload_ids = tuple(data["workload_ids"])
    _require(len(set(workload_ids)) == len(workload_ids),
             "clearance workload set has duplicates")
    _require(set(workload_ids) == set(expected_ids),
             "clearance workload set is not exactly the registered %s scope" % kind)

    test_mode = data["test_mode"]
    _require(isinstance(test_mode, bool), "test_mode must be boolean")
    if not test_mode:
        _require(data["worktree_clean"] is True,
                 "the production grant was issued against a dirty worktree")
        _require(artifacts["worktree_clean"] is True,
                 "the study worktree is dirty; a production grant cannot be used")
        _require(data["commit"] == artifacts["commit"],
                 "clearance commit does not match the reviewed HEAD")
        _require(data["tree"] == artifacts["tree"],
                 "clearance tree does not match the reviewed HEAD tree")
        _require(data["environment_fingerprint"] == environment_fingerprint,
                 "clearance environment fingerprint does not match the collected pin")
        _require(data["binary_sha256"] == binary_sha256,
                 "clearance binary digest does not match the tested binary")
    else:
        _require(environment_fingerprint == data["environment_fingerprint"],
                 "test grant environment fingerprint does not match the injected pin")

    _require(data["artifacts"] == artifacts["artifacts"],
             "clearance grant does not name the current frozen artifact digests")

    return Grant(
        token=data["token"],
        kind=kind,
        workload_ids=workload_ids,
        repetitions=repetitions,
        trials=data["trials"],
        test_mode=test_mode,
    )


def grant_payload(*, token: str, kind: str, population: Population, artifacts: dict,
                  environment_fingerprint: str, binary_sha256: str,
                  test_mode: bool = False, issued_by: str = "independent-reviewer",
                  issued_at: str = "") -> dict:
    """Authoring helper for an issuer. The runner never calls it."""
    repetitions = PILOT_REPETITIONS if kind == "pilot" else FULL_REPETITIONS
    return {
        "study": "TJ-E001",
        "revision": REVISION,
        "token": token,
        "scope": kind,
        "workload_ids": list(population.scope_ids(kind)),
        "repetitions": list(repetitions),
        "trials": TRIALS,
        "commit": artifacts["commit"],
        "tree": artifacts["tree"],
        "worktree_clean": artifacts["worktree_clean"],
        "artifacts": dict(artifacts["artifacts"]),
        "environment_fingerprint": environment_fingerprint,
        "binary_sha256": binary_sha256,
        "test_mode": test_mode,
        "issued_by": issued_by,
        "issued_at": issued_at,
    }
