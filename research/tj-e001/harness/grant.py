"""Authenticated clearance grants for TJ-E001 revision 1.3.3.

Review items E001-B8.2 and E001-B8.3.

A grant is a JSON file issued outside this study tree by the clearance holder.
Integrity binding alone is not authentication, so the grant carries a detached
Ed25519 signature over its canonical payload. Verification uses only the
reviewer public key pinned in ``corpus/reviewer-key.json``. The execution
operator cannot supply that key: no environment variable, command-line
argument or grant field is consulted for verification material.

A separate test path (``load_grant_for_test``) accepts an explicitly supplied
test public key and only a test-mode grant. The production loader
(``load_grant``) never accepts caller-supplied verification material and is the
only loader the execution entry point and runner use.

A grant is bound to:

* the study revision, reviewed commit, tree and clean worktree;
* the SHA-256 of every frozen artifact the decision depends on;
* the environment fingerprint of the collected host pin and the binary digest;
* the permitted scope and exactly 10 trials;
* the **exact registered schedule**: the seeded workload permutation, the
  registered repetition order, the guard-profile list and a digest of every
  (workload, N, trial, arm-order) entry.

No grant exists in revision 1.3.3. Every execution path refuses until a
reviewer pins a public key and issues an authenticated grant after independent
review.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence, Tuple

from . import signature
from .model import REPETITIONS, REVISION, TRIALS
from .registry import Population

STUDY_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = STUDY_ROOT.parent.parent
REVIEWER_KEY_PATH = STUDY_ROOT / "corpus" / "reviewer-key.json"

ARTIFACT_FILES = {
    "population": "population.json",
    "protocol": "protocol.json",
    "input_manifest": "corpus/input-manifest.json",
    "derived_manifest": "corpus/derived-manifest.json",
    "pinned_artifacts": "corpus/pinned-artifacts.json",
    "command_map": "corpus/command-map.json",
    "reviewer_key": "corpus/reviewer-key.json",
    "grant": "harness/grant.py",
    "approved_environment": "corpus/approved-environment.json",
    "generators": "corpus/generators.py",
    "prepare": "corpus/prepare.py",
    "validate": "corpus/validate.py",
    "seal": "corpus/seal.py",
    "model": "harness/model.py",
    "registry": "harness/registry.py",
    "timing": "harness/timing.py",
    "environment": "harness/environment.py",
    "runner": "harness/runner.py",
    "adapter": "harness/adapter.py",
    "oracle": "harness/oracle.py",
    "controls": "harness/controls.py",
    "contract_reference": "harness/contract_reference.py",
    "instrumentation": "harness/instrumentation.py",
    "instrumentation_dependencies":
        "corpus/instrumentation-dependencies.json",
    "production_identity": "harness/production_identity.py",
    "evidence": "harness/evidence.py",
    "reporting": "harness/reporting.py",
    "experiment": "harness/experiment.py",
    "verifier": "harness/verifier.py",
    "accounting": "harness/accounting.py",
    "decision": "harness/decision.py",
    "signature": "harness/signature.py",
}
PILOT_REPETITIONS: Tuple[int, ...] = (5,)
FULL_REPETITIONS: Tuple[int, ...] = REPETITIONS
FROZEN_GUARD_PROFILE_IDS: Tuple[str, ...] = ()
GUARD_PROFILE_IDS: Tuple[str, ...] = FROZEN_GUARD_PROFILE_IDS
GRANT_KEYS = (
    "study",
    "revision",
    "token",
    "scope",
    "workload_ids",
    "workload_order",
    "repetitions",
    "repetition_order",
    "guard_profile_ids",
    "schedule_sha256",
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
    "key_id",
    "signature",
)
SIGNED_KEYS = tuple(key for key in GRANT_KEYS if key != "signature")
SIGNATURE_HEX_LENGTH = 128


class ClearanceError(RuntimeError):
    """Workload execution is not authorised by a matching authenticated grant."""


_ISSUE_TOKEN = object()


@dataclass(frozen=True)
class Grant:
    token: str
    kind: str
    workload_ids: Tuple[str, ...]
    workload_order: Tuple[str, ...]
    repetitions: Tuple[int, ...]
    repetition_order: Tuple[int, ...]
    guard_profile_ids: Tuple[str, ...]
    schedule_sha256: str
    trials: int
    test_mode: bool
    key_id: str
    binary_sha256: str = ""
    environment_fingerprint: str = ""
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._token is not _ISSUE_TOKEN:
            raise ClearanceError(
                "a Grant is issued only by the authenticated loader or the test path")

    def covers(self, workload_id: str, n: int) -> None:
        if workload_id not in self.workload_ids:
            raise ClearanceError("%s is outside the cleared workload set" % workload_id)
        if workload_id not in self.workload_order:
            raise ClearanceError("%s is outside the cleared workload order" % workload_id)
        if n not in self.repetitions:
            raise ClearanceError("N=%d is outside the cleared repetition set" % n)


def _sha256_file(path: Path) -> str:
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
        artifacts[name] = _sha256_file(path)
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


def load_verification_key(path=None) -> dict:
    """Load the pinned reviewer public key. Unpinned material is refused."""
    target = Path(path or REVIEWER_KEY_PATH)
    try:
        payload = json.loads(target.read_text())
    except (OSError, ValueError) as error:
        raise ClearanceError("reviewer public key is not readable: %s" % error) from error
    if not isinstance(payload, dict):
        raise ClearanceError("reviewer public key is not an object")
    _require(payload.get("study") == "TJ-E001",
             "reviewer public key is for another study")
    if payload.get("status") != "APPROVED":
        raise ClearanceError(
            "the reviewer public key is %r; no grant can be authenticated"
            % (payload.get("status"),))
    _require(payload.get("algorithm") == "ed25519",
             "the pinned reviewer key algorithm must be ed25519")
    key_id = payload.get("key_id")
    public_key = payload.get("public_key")
    _require(isinstance(key_id, str) and key_id,
             "the pinned reviewer key has no key id")
    _require(isinstance(public_key, str) and len(public_key) == 64
             and all(character in "0123456789abcdef" for character in public_key),
             "the pinned reviewer public key is not 32 bytes of lowercase hex")
    return {"key_id": key_id, "public_key": public_key}


def schedule_entries(workload_order: Sequence[str], repetition_order: Sequence[int],
                     guard_profile_ids: Sequence[str] = ()) -> list:
    """Canonical ordered schedule entries. The realised order is the grant order."""
    from .runner import GUARD_PROFILE_TRIALS, arm_order

    guard = set(guard_profile_ids)
    entries = []
    for workload_id in workload_order:
        trials = GUARD_PROFILE_TRIALS if workload_id in guard else TRIALS
        for n in repetition_order:
            for trial in range(trials):
                entries.append([workload_id, n, trial, list(arm_order(workload_id, n, trial))])
    return entries


def schedule_sha256(workload_order: Sequence[str], repetition_order: Sequence[int],
                    guard_profile_ids: Sequence[str] = ()) -> str:
    payload = json.dumps(schedule_entries(workload_order, repetition_order,
                                          guard_profile_ids),
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def build_schedule(grant: Grant) -> list:
    """The exact TrialPlan list the grant authorises. Never reshuffles."""
    from .runner import TrialPlan

    return [TrialPlan(workload_id, n, trial, tuple(arms))
            for workload_id, n, trial, arms in schedule_entries(
                grant.workload_order, grant.repetition_order,
                grant.guard_profile_ids)]


def canonical_payload(payload: dict) -> bytes:
    body = {key: payload[key] for key in SIGNED_KEYS}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign_payload(payload: dict, secret_key_hex: str) -> str:
    """Detached issuer-side signature over the canonical payload."""
    return signature.sign(secret_key_hex, canonical_payload(payload))


def signed_grant(payload: dict, secret_key_hex: str) -> dict:
    """Attach the signature for an issuer. The runner never calls this."""
    _require(isinstance(payload.get("key_id"), str) and payload["key_id"],
             "grant has no key id")
    signed = dict(payload)
    signed["signature"] = sign_payload(payload, secret_key_hex)
    return signed


def _load(path, *, kind: str, population: Population, artifacts: dict,
          environment_fingerprint: str, binary_sha256: str,
          public_key_hex: str, key_id: str, test_only: bool) -> Grant:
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

    _require(isinstance(data["key_id"], str) and data["key_id"] == key_id,
             "clearance grant key id does not match the pinned reviewer key")
    detached = data["signature"]
    _require(isinstance(detached, str) and len(detached) == SIGNATURE_HEX_LENGTH
             and all(character in "0123456789abcdef" for character in detached),
             "clearance signature must be 128 lowercase hex characters")
    _require(signature.verify(public_key_hex, canonical_payload(data), detached),
             "clearance grant signature is not authentic")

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
    repetition_order = tuple(data["repetition_order"])
    _require(set(repetitions) == set(expected_repetitions),
             "clearance repetitions %r != registered %r"
             % (repetitions, expected_repetitions))
    _require(repetition_order == expected_repetitions,
             "clearance repetition order %r is not the registered order %r"
             % (repetition_order, expected_repetitions))
    _require(data["trials"] == TRIALS,
             "clearance must permit exactly %d independent trials" % TRIALS)

    expected_ids = tuple(population.scope_ids(kind))
    workload_ids = tuple(data["workload_ids"])
    workload_order = tuple(data["workload_order"])
    _require(len(set(workload_ids)) == len(workload_ids),
             "clearance workload set has duplicates")
    _require(set(workload_ids) == set(expected_ids),
             "clearance workload set is not exactly the registered %s scope" % kind)
    from .runner import workload_order as registered_workload_order
    registered_order = registered_workload_order(expected_ids)
    _require(workload_order == registered_order,
             "clearance workload order is not the registered seeded permutation")
    guard_ids = tuple(data["guard_profile_ids"])
    _require(len(set(guard_ids)) == len(guard_ids),
             "guard-profile list has duplicates")
    _require(guard_ids == FROZEN_GUARD_PROFILE_IDS,
             "clearance guard-profile subset %r is not the frozen subset %r"
             % (guard_ids, FROZEN_GUARD_PROFILE_IDS))
    _require(data["schedule_sha256"] == schedule_sha256(
        workload_order, repetition_order, guard_ids),
        "clearance schedule digest does not match the exact ordered schedule")

    test_mode = data["test_mode"]
    _require(isinstance(test_mode, bool), "test_mode must be boolean")
    if test_only:
        _require(test_mode is True,
                 "the test grant loader accepts only a test-mode grant")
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
        _token=_ISSUE_TOKEN,
        token=data["token"],
        kind=kind,
        workload_ids=workload_ids,
        workload_order=workload_order,
        repetitions=repetitions,
        repetition_order=repetition_order,
        guard_profile_ids=guard_ids,
        schedule_sha256=data["schedule_sha256"],
        trials=data["trials"],
        test_mode=test_mode,
        key_id=key_id,
        binary_sha256=data["binary_sha256"],
        environment_fingerprint=data["environment_fingerprint"],
    )


def load_grant(path, *, kind: str, population: Population, artifacts: dict,
               environment_fingerprint: str, binary_sha256: str) -> Grant:
    """Load and authenticate one issued grant against the pinned reviewer key.

    This is the only loader the execution entry point may use. No argument can
    replace the pinned public key.
    """
    pinned = load_verification_key()
    return _load(
        path, kind=kind, population=population, artifacts=artifacts,
        environment_fingerprint=environment_fingerprint,
        binary_sha256=binary_sha256,
        public_key_hex=pinned["public_key"], key_id=pinned["key_id"],
        test_only=False)


def load_grant_for_test(path, *, kind: str, population: Population, artifacts: dict,
                        environment_fingerprint: str, binary_sha256: str,
                        public_key_hex: str) -> Grant:
    """Test-only loader with an explicitly supplied public key.

    It accepts only a test-mode grant, so it can never produce a grant that
    authorises production evidence. Production code must not import it.
    """
    _require(isinstance(public_key_hex, str) and len(public_key_hex) == 64
             and all(character in "0123456789abcdef" for character in public_key_hex),
             "the test public key is not 32 bytes of lowercase hex")
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise ClearanceError("clearance grant is not readable JSON: %s" % error) from error
    _require(isinstance(raw, dict) and isinstance(raw.get("key_id"), str),
             "clearance grant has no key id")
    return _load(
        path, kind=kind, population=population, artifacts=artifacts,
        environment_fingerprint=environment_fingerprint,
        binary_sha256=binary_sha256,
        public_key_hex=public_key_hex, key_id=raw["key_id"], test_only=True)


def issue_test_grant(**fields) -> Grant:
    """Test-only issuance. A non-test-mode grant is refused."""
    if fields.get("test_mode") is not True:
        raise ClearanceError("the test grant issuer accepts only a test-mode grant")
    return Grant(_token=_ISSUE_TOKEN, **fields)


def grant_payload(*, token: str, kind: str, population: Population, artifacts: dict,
                  environment_fingerprint: str, binary_sha256: str,
                  key_id: str, test_mode: bool = False,
                  issued_by: str = "independent-reviewer",
                  issued_at: str = "",
                  workload_order: Optional[Sequence[str]] = None,
                  repetition_order: Optional[Sequence[int]] = None,
                  guard_profile_ids: Sequence[str] = GUARD_PROFILE_IDS) -> dict:
    """Authoring helper for an issuer. The runner never calls it."""
    from .runner import workload_order as registered_workload_order

    repetitions = PILOT_REPETITIONS if kind == "pilot" else FULL_REPETITIONS
    order = tuple(workload_order) if workload_order is not None else \
        registered_workload_order(population.scope_ids(kind))
    rep_order = tuple(repetition_order) if repetition_order is not None else repetitions
    return {
        "study": "TJ-E001",
        "revision": REVISION,
        "token": token,
        "scope": kind,
        "workload_ids": list(population.scope_ids(kind)),
        "workload_order": list(order),
        "repetitions": list(repetitions),
        "repetition_order": list(rep_order),
        "guard_profile_ids": list(guard_profile_ids),
        "schedule_sha256": schedule_sha256(order, rep_order, guard_profile_ids),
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
        "key_id": key_id,
    }
