#!/usr/bin/env python3
"""Recompute the restore-share numbers of the merged TJ-RESTORE-001 record.

The restore evidence for this record is a merged file, not a citation to an unmerged branch:

    research/tj-restore-001/README.md   at `main` c0a24f7, git blob 58693b6114af3d5043b922916ca8fd98f1d2b9b0
    research/tj-restore-001/session.json at the same commit, git blob 60c1018b153042e3bbfbc63249c762343b443eb9

A byte-identical copy of `session.json` ships beside this script as
`evidence/tj-restore-001-session.json`, so the numbers can be recomputed from this branch's own
revision. This script recomputes both arms from the per-hit samples and checks them against (a) the
session's own summary block and (b) the README's table, and writes `evidence/restore_share.json`.

    statistic   median of the per-hit `cas_restore_ns / runtime_ns` ratios, not a ratio of medians
    quoted figure   95.5 %: 26.01 ms of a 27.24 ms median hit, over 39 hits (the README attributes
                    that figure to TJ-EXP-002; this session measures the same shape at 0.9499)

Writes research/tj-admit-001/evidence/restore_share.json.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent / "evidence"
SESSION = EVIDENCE / "tj-restore-001-session.json"

# The README's table, at the precision it states.
README_TABLE = {
    "off": {"median_hit_ms": 29.423, "median_restore_ms": 27.902, "restore_share": 0.9499},
    "on": {"median_hit_ms": 7.120, "median_restore_ms": 5.604, "restore_share": 0.7842},
}
QUOTED = {
    "share": 0.955,
    "hit_ms": 27.24,
    "restore_ms": 26.01,
    "hits": 39,
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def arm_samples(session: dict, arm: str) -> list[dict]:
    names = session["arms"][arm]["sessions"]
    return [
        sample
        for run in session["sessions"]
        if run["name"] in names
        for sample in run["samples"]
    ]


def summarize(samples: list[dict]) -> dict:
    hit = [sample["runtime_ns"] for sample in samples]
    restore = [sample["cas_restore_ns"] for sample in samples]
    share = [sample["cas_restore_ns"] / sample["runtime_ns"] for sample in samples]
    return {
        "hits": len(samples),
        "median_hit_ms": round(statistics.median(hit) / 1e6, 6),
        "median_restore_ms": round(statistics.median(restore) / 1e6, 6),
        "median_restore_share": round(statistics.median(share), 12),
        "min_hit_ms": round(min(hit) / 1e6, 3),
        "max_hit_ms": round(max(hit) / 1e6, 3),
        "share_of_medians": round(statistics.median(restore) / statistics.median(hit), 6),
    }


def main() -> int:
    raw = SESSION.read_bytes()
    session = json.loads(raw)
    failures = []
    arms = {}
    for arm in ("off", "on"):
        computed = summarize(arm_samples(session, arm))
        arms[arm] = computed
        declared = session["arms"][arm]["pooled"]
        if computed["hits"] != declared["runtime_ns"]["n"]:
            failures.append(f"{arm}: {computed['hits']} samples vs {declared['runtime_ns']['n']} declared")
        if round(computed["median_hit_ms"] * 1e6) != round(declared["runtime_ns"]["median"]):
            failures.append(f"{arm}: median hit differs from the session summary")
        if round(computed["median_restore_ms"] * 1e6) != round(declared["cas_restore_ns"]["median"]):
            failures.append(f"{arm}: median restore differs from the session summary")
        if abs(computed["median_restore_share"] - declared["restore_share"]["median"]) > 1e-12:
            failures.append(f"{arm}: restore share differs from the session summary")
        expected = README_TABLE[arm]
        if round(computed["median_hit_ms"], 3) != expected["median_hit_ms"]:
            failures.append(f"{arm}: median hit {computed['median_hit_ms']} vs README {expected['median_hit_ms']}")
        if round(computed["median_restore_ms"], 3) != expected["median_restore_ms"]:
            failures.append(
                f"{arm}: median restore {computed['median_restore_ms']} vs README {expected['median_restore_ms']}"
            )
        if round(computed["median_restore_share"], 4) != expected["restore_share"]:
            failures.append(
                f"{arm}: restore share {computed['median_restore_share']} vs README {expected['restore_share']}"
            )

    print(f"session copy sha256 {sha(raw)}")
    print(f"build               {session['binary']} sha256 {session['binary_sha256']}")
    print(f"host                {session['host']} / {session['kernel']}, {session['hits_per_session']} hits per session")
    for arm in ("off", "on"):
        row = arms[arm]
        print(
            f"{arm:4} arm: {row['hits']} hits, median hit {row['median_hit_ms']:.3f} ms, "
            f"median restore {row['median_restore_ms']:.3f} ms, median share {row['median_restore_share']:.4f} "
            f"(share of medians {row['share_of_medians']:.4f})"
        )
    print(
        f"quoted figure: {QUOTED['share'] * 100:.1f} % = {QUOTED['restore_ms']:.2f} ms of a "
        f"{QUOTED['hit_ms']:.2f} ms median hit, over {QUOTED['hits']} hits (TJ-RESTORE-001 README)"
    )

    payload = {
        "record": {
            "path": "research/tj-restore-001/README.md",
            "ref": "main",
            "commit": "c0a24f7",
            "git_blob": "58693b6114af3d5043b922916ca8fd98f1d2b9b0",
            "bytes": 28453,
            "merged_as": "PR #91",
        },
        "session": {
            "path": "research/tj-restore-001/session.json",
            "git_blob": "60c1018b153042e3bbfbc63249c762343b443eb9",
            "bytes": 30564,
            "shipped_copy": "research/tj-admit-001/evidence/tj-restore-001-session.json",
            "shipped_copy_sha256": sha(raw),
            "workload_source_blob": "1f78eeb80b3f24ff0009dfe13b0f63ca78e9c071",
            "measure_script_blob": "b9ee2d907d64fc0ba450d7101a1a032a8809216b",
            "binary": session["binary"],
            "binary_sha256": session["binary_sha256"],
            "host": session["host"],
            "kernel": session["kernel"],
            "hits_per_session": session["hits_per_session"],
            "output_bytes": session["output_bytes"],
        },
        "statistic": (
            "median over the per-hit cas_restore_ns / runtime_ns ratios; the hit and restore medians are "
            "medians of the same samples"
        ),
        "quoted_figure": {
            **QUOTED,
            "attribution": "TJ-RESTORE-001 README attributes 26.01 of 27.24 ms and 95.5 % to TJ-EXP-002's 39 hits",
        },
        "recomputed_arms": arms,
    }
    (EVIDENCE / "restore_share.json").write_text(json.dumps(payload, indent=2) + "\n")

    if failures:
        print("\nRESTORE SHARE DOES NOT REPRODUCE")
        for failure in failures:
            print(f"  {failure}")
        return 1
    print("\nboth arms reproduce from the shipped session copy and match the README table")
    print(f"wrote {EVIDENCE / 'restore_share.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
