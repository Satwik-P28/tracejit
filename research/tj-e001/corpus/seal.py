"""Seal the TJ-E001 artifact hashes in ``protocol.json``.

Run from the study root after the last artifact edit:

    python3 corpus/seal.py

The script writes only ``protocol.json``. It records the SHA-256 of every
registered artifact, so a later edit to any of them is detectable as a new
revision instead of a silent change.
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDY_ROOT = HERE.parent
PROTOCOL_JSON = STUDY_ROOT / "protocol.json"

ARTIFACTS = {
    "protocol_md_sha256": "PROTOCOL.md",
    "population_sha256": "population.json",
    "generators_sha256": "corpus/generators.py",
    "prepare_sha256": "corpus/prepare.py",
    "validate_sha256": "corpus/validate.py",
    "command_map_sha256": "corpus/command-map.json",
    "input_manifest_sha256": "corpus/input-manifest.json",
    "derived_manifest_sha256": "corpus/derived-manifest.json",
    "pinned_artifacts_sha256": "corpus/pinned-artifacts.json",
    "adapter_sha256": "harness/adapter.py",
    "grant_sha256": "harness/grant.py",
    "signature_sha256": "harness/signature.py",
    "reviewer_key_sha256": "corpus/reviewer-key.json",
    "experiment_sha256": "harness/experiment.py",
    "controls_sha256": "harness/controls.py",
    "contract_reference_sha256": "harness/contract_reference.py",
    "instrumentation_sha256": "harness/instrumentation.py",
    "instrumentation_dependencies_sha256": "corpus/instrumentation-dependencies.json",
    "evidence_sha256": "harness/evidence.py",
    "reporting_sha256": "harness/reporting.py",
    "approved_environment_sha256": "corpus/approved-environment.json",
    "model_sha256": "harness/model.py",
    "registry_sha256": "harness/registry.py",
    "timing_sha256": "harness/timing.py",
    "environment_sha256": "harness/environment.py",
    "production_identity_sha256": "harness/production_identity.py",
    "blake3_differential_sha256": "tests/data/blake3-differential.json",
    "runner_sha256": "harness/runner.py",
    "accounting_sha256": "harness/accounting.py",
    "oracle_sha256": "harness/oracle.py",
    "decision_sha256": "harness/decision.py",
    "verifier_sha256": "harness/verifier.py",
    "tests_sha256": "tests",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tree_digest(path: Path) -> str:
    digest = hashlib.sha256()
    for item in sorted(path.rglob("*.py")):
        if "__pycache__" in item.parts:
            continue
        digest.update(item.relative_to(path).as_posix().encode())
        digest.update(b"\0")
        digest.update(sha256_file(item).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def main() -> None:
    protocol = json.loads(PROTOCOL_JSON.read_text())
    hashes = {}
    for key, relative in ARTIFACTS.items():
        target = STUDY_ROOT / relative
        if target.is_dir():
            hashes[key] = tree_digest(target)
        elif target.is_file():
            hashes[key] = sha256_file(target)
        else:
            raise SystemExit("missing artifact: %s" % target)
    protocol["hashes"] = hashes
    PROTOCOL_JSON.write_text(json.dumps(protocol, indent=2) + "\n")
    print("sealed", len(hashes), "artifact hashes")


if __name__ == "__main__":
    main()
