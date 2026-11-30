#!/usr/bin/env python3
"""Generate every table in the generation research documents from the committed raw JSON.

No number in the documents is transcribed by hand: each table is written by this script into
``docs/research/generated/`` from ``benchmarks/results/generations/*.json``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RESULTS = REPO / "benchmarks/results/generations"
DOCS = REPO / "docs/research/generated"


def load(name: str) -> dict:
    path = RESULTS / name
    if not path.is_file():
        raise SystemExit(f"missing raw evidence: {path}")
    return json.loads(path.read_text())


def table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def adversarial() -> str:
    data = load("adversarial.json")
    parts = ["# Adversarial interleaving results (generated)\n",
             f"Source: `benchmarks/results/generations/adversarial.json`. "
             f"TraceJIT `{data['tracejit_version']}`, contract `{data['contract']}`, "
             f"{data['interleavings']} completed interleavings of {data['attempted']} attempted, "
             f"kernel `{data['environment']['kernel']}`.\n",
             "`correct_under_contract` means the observation equals native execution against the "
             "generation the hit is bound to; `stale_bytes` means a hit exposed bytes computed "
             "from a state the live workspace no longer has.\n"]
    headers = ["arm", "boundary", "cases", "hits", "stale bytes",
               "correct under contract", "correct for live state", "errors"]
    rows = []
    for key in sorted(data["summary"]):
        arm, boundary = key.split("/")
        value = data["summary"][key]
        rows.append([arm, boundary, value["cases"], value["hits"], value["stale_bytes"],
                     value["correct_under_contract"], value["correct_for_live_state"],
                     value["errors"]])
    parts.append(table(headers, rows))

    parts.append("\n## Per mutation class\n")
    by_mutation: dict[str, dict[str, int]] = {}
    for case in data["cases"]:
        if "error" in case:
            continue
        key = f"{case['arm']}/{case['mutation']}"
        bucket = by_mutation.setdefault(key, {"cases": 0, "stale": 0, "correct": 0})
        bucket["cases"] += 1
        bucket["stale"] += int(case["stale_bytes"])
        bucket["correct"] += int(case["correct_under_contract"])
    rows = [[key.split("/")[0], key.split("/")[1], value["cases"], value["stale"],
             value["correct"]] for key, value in sorted(by_mutation.items())]
    parts.append(table(["arm", "mutation", "cases", "stale bytes", "correct under contract"], rows))

    parts.append("\n## Coherence of generation construction under a racing writer\n")
    rows = [[entry["attempts"], "yes" if entry["verify_and_retry"] else "no",
             entry["coherent_generations"], entry["torn_generations"],
             entry["total_retries"], entry["max_retries_observed"]]
            for entry in data["coherence"]]
    parts.append(table(["attempts", "re-hash and retry", "coherent", "torn (matches neither state)",
                        "total retries", "max retries for one generation"], rows))

    errors = [case for case in data["cases"] if "error" in case]
    if errors:
        parts.append("\n## Recorded errors\n")
        rows = [[case["arm"], case["mutation"], case["error"]] for case in errors]
        parts.append(table(["arm", "mutation", "error"], rows))
    return "\n".join(parts)


def capabilities() -> str:
    data = load("capabilities.json")
    parts = ["# Host capability and isolation matrix (generated)\n",
             f"Source: `benchmarks/results/generations/capabilities.json`, kernel "
             f"`{data['kernel']}`, probed {data['timestamp']}.\n"]

    rows = []
    for name, value in data["filesystems"].items():
        rows.append([name, value.get("mount_point", ""), value.get("fstype", ""),
                     f"{value.get('free_bytes', 0) / 2**30:.1f} GiB"])
    parts.append("## Filesystems\n")
    parts.append(table(["probe root", "mount point", "fstype", "free"], rows))

    rows = []
    for name, value in data["reflink"].items():
        rows.append([f"reflink @ {name}", "yes" if value.get("available") else "no",
                     value.get("message", "")])
    for name, value in data["fs_verity"].items():
        rows.append([f"fs-verity @ {name}", "yes" if value.get("available") else "no",
                     value.get("message", "")])
    rows.append(["unprivileged user namespace",
                 "yes" if data["user_namespace"].get("available") else "no",
                 f"read-only bind mount: {data['user_namespace'].get('readonly_bind')}"])
    rows.append(["overlayfs in user namespace",
                 "yes" if data["overlayfs"].get("available") else "no",
                 data["overlayfs"].get("stderr", "")[:120]])
    rows.append(["chattr +i", "yes" if data["chattr_immutable"].get("available") else "no",
                 data["chattr_immutable"].get("stderr", "")[:120]])
    parts.append("\n## Mechanisms\n")
    parts.append(table(["mechanism", "available", "detail"], rows))

    parts.append("\n## Isolation of a materialised generation from an external writer\n")
    headers = ["strategy", "available", "declared immutability",
               "in-place write visible", "rename+replace visible", "truncate visible",
               "generation writable by owner"]
    rows = []
    for entry in data["isolation"]:
        if not entry.get("available"):
            rows.append([entry["strategy"], "no", entry.get("message", ""), "-", "-", "-", "-"])
            continue
        rows.append([entry["strategy"], "yes", entry["immutability"],
                     entry["external_inplace_write_visible"],
                     entry["external_rename_replace_visible"],
                     entry["external_truncate_visible"],
                     entry["generation_writable_by_owner"]])
    parts.append(table(headers, rows))
    return "\n".join(parts)


def economics() -> str:
    data = load("economics.json")
    parts = ["# Generation economics (generated)\n",
             f"Source: `benchmarks/results/generations/economics.json`. Kernel "
             f"`{data['environment']['kernel']}`, CPU `{data['environment']['cpu']}`, "
             f"contract `{data['contract']}`. Medians over the recorded repetitions; every "
             "generation cost is inside the timer.\n"]

    headers = ["size (MiB)", "arm", "cold (ms)", "warm (ms)", "changed input (ms)",
               "storage amplification", "break-even invocations", "warm decisions"]
    rows = []
    for size in data["sizes"]:
        for arm in data["arms"]:
            key = f"{arm}/{size}"
            value = data["summary"].get(key)
            if not value:
                continue
            rows.append([
                f"{size / 2**20:.0f}", arm,
                f"{value['cold']['median_s'] * 1000:.1f}",
                f"{value['warm']['median_s'] * 1000:.1f}",
                f"{value['update']['median_s'] * 1000:.1f}",
                f"{value['storage_amplification']:.2f}x",
                value["break_even_invocations"] if value["break_even_invocations"] else "never",
                ",".join(str(item) for item in value["warm_decisions"]),
            ])
    parts.append(table(headers, rows))

    rows = []
    for size in data["sizes"]:
        key = f"native/{size}"
        native = data["summary"].get(key)
        if not native:
            continue
        base = native["warm"]["median_s"]
        for arm in data["arms"]:
            value = data["summary"].get(f"{arm}/{size}")
            if not value or arm == "native":
                continue
            rows.append([f"{size / 2**20:.0f}", arm,
                         f"{(value['warm']['median_s'] / base - 1) * 100:+.1f}%",
                         f"{(value['cold']['median_s'] / base - 1) * 100:+.1f}%"])
    parts.append("\n## Relative to native execution\n")
    parts.append(table(["size (MiB)", "arm", "warm overhead vs native", "cold overhead vs native"],
                       rows))
    return "\n".join(parts)


def main() -> int:
    DOCS.mkdir(parents=True, exist_ok=True)
    outputs = {
        "GENERATION_ADVERSARIAL_TABLES.md": adversarial(),
        "GENERATION_CAPABILITY_TABLES.md": capabilities(),
        "GENERATION_ECONOMICS_TABLES.md": economics(),
    }
    for name, content in outputs.items():
        (DOCS / name).write_text(content)
        print(f"wrote {DOCS / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
