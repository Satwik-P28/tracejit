#!/usr/bin/env python3
"""Independent certificate checker, measured against deliberate malformations.

A valid certificate is produced by the engine (`certify`), then one field at a time is corrupted
and the standalone verifier is asked again. Every mutation must be rejected. The point is not that
the checker is clever: it is that it fails closed on each class we actually generate, and that the
report names what it checked.

The limitation this cannot remove: a certificate is the tracer's own testimony. A checker can prove
the record is internally consistent and bound to a contract; it cannot independently prove the
tracer observed every dependency in the first place.
"""
import copy
import json
import os
import shutil
import subprocess

TJ = os.path.abspath("target/release/tracejit")
RESULTS = "benchmarks/results/generations7"


def run(args, env):
    return subprocess.run([TJ] + args, capture_output=True, env=env)


def mutate(certificate, name):
    """Return the mutated certificate, or None if this class is not expressible."""
    if name == "unknown-schema":
        certificate["schema"] = "reuse-certificate.v99"
    elif name == "contract-version-bumped":
        certificate["contract_version"] += 1
    elif name == "tier-claims-enforced-without-proven":
        certificate["contract_tier"] = "T3"
    elif name == "tier-audited-without-contract":
        certificate["contract_tier"] = "T2"
    elif name == "observation-model-strict":
        certificate["observation_model"] = "strict"
    elif name == "assumptions-removed":
        certificate["assumptions"] = []
    elif name == "claim-full-equivalence":
        certificate["claim_strength"] = "FullEquivalenceProof"
    elif name == "stdout-digest-changed":
        # A distinct digest, not a swap: /bin/true's stdout and stderr are both empty, so a swap
        # is a no-op and would test nothing.
        certificate["content_identities"]["stdout"] = "11" * 32
    elif name == "guard-marked-failed":
        if not certificate["guards"]:
            return None
        certificate["guards"][0]["passed"] = False
    elif name == "execution-id-empty":
        certificate["execution_id"] = ""
    elif name == "guard-report-inconsistent":
        if certificate.get("guard_report") is None:
            return None
        certificate["guard_report"]["passed"] = certificate["guard_report"]["checked"] - 1
    elif name == "cas-object-removed":
        if not certificate["cas_objects"]:
            return None
        certificate["cas_objects"].pop()
    elif name == "missing-required-field":
        certificate.pop("contract_tier", None)
    else:
        raise SystemExit(f"unknown mutation {name}")
    return certificate


def main():
    work = "/tmp/p7/cert"
    cache = os.path.join(work, "cache")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    run(["run", "--json", "--", "/bin/true"], env)
    hit = run(["run", "--json", "--", "/bin/true"], env)
    if json.loads(hit.stdout)["cache_decision"] != "Reused":
        raise SystemExit("could not establish a reusable record")

    certificate_path = os.path.join(work, "certificate.json")
    issued = run(["certify", "--json", "--output", certificate_path], env)
    if issued.returncode != 0:
        raise SystemExit(f"certify failed: {issued.stderr.decode()}")
    base = json.loads(open(certificate_path).read())

    accepted = run(["verify-certificate", certificate_path, "--json"], env)
    baseline = json.loads(accepted.stdout)
    if not baseline["ok"]:
        raise SystemExit(f"baseline certificate did not verify: {baseline}")

    classes = [
        "unknown-schema",
        "contract-version-bumped",
        "tier-claims-enforced-without-proven",
        "tier-audited-without-contract",
        "observation-model-strict",
        "assumptions-removed",
        "claim-full-equivalence",
        "stdout-digest-changed",
        "guard-marked-failed",
        "execution-id-empty",
        "guard-report-inconsistent",
        "cas-object-removed",
        "missing-required-field",
    ]
    report = {
        "baseline_ok": baseline["ok"],
        "baseline_checked": baseline["checked"],
        "mutations": {},
    }
    failures = 0
    for name in classes:
        mutated = mutate(copy.deepcopy(base), name)
        if mutated is None:
            report["mutations"][name] = {"detected": None, "note": "not expressible here"}
            continue
        path = os.path.join(work, f"{name}.json")
        with open(path, "w") as handle:
            json.dump(mutated, handle)
        result = run(["verify-certificate", path, "--json"], env)
        if result.returncode == 0:
            # `verify-certificate` returns 0 only when the report says ok.
            report["mutations"][name] = {"detected": False}
            failures += 1
            print(f"{name:38s} NOT DETECTED")
            continue
        detail = json.loads(result.stdout) if result.stdout else {"rejected": ["unparseable"]}
        report["mutations"][name] = {
            "detected": True,
            "rejected": detail["rejected"],
        }
        print(f"{name:38s} detected: {detail['rejected'][0][:80]}")

    report["classes"] = len(report["mutations"])
    report["undetected"] = failures
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "certificate-mutations.json"), "w") as handle:
        json.dump(report, handle, indent=2)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
