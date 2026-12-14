#!/usr/bin/env python3
"""Recompute the restore share from the raw TJ-EXP-002 session that ships with this record.

Revision 1 cited `research/tj-exp-002-live-session.md` for "restore is 95.5 % of the hit", but that
file exists only on an unmerged branch, so a reader of the pull request could not open it. The raw
session data now ships here, at this record's own revision:

    evidence/tj-exp-002-session.json
      source  `research/tj-exp-002/session.json` at commit 2315803 on branch
              research/tj-exp-002-live-session (base ed18578); git blob f1d125e9
      sha256  0d652a7aed9556c2ea71f0b70163d52516a25d0854b6b5f4d89cde6ed9a641c7

This script recomputes every statistic the record quotes from the 39 recorded hits and fails if any
of them differs from the value the session itself wrote down.

    statistic   median of the per-hit `cas_restore_ns / runtime_ns` ratios, not a ratio of medians
    build       tracejit 0.3.0-beta.1, binary sha256 6852c704… (recorded in the session file)
    host        the session's own host block

Writes research/tj-admit-001/evidence/restore_share.json.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent / "evidence"
SESSION = EVIDENCE / "tj-exp-002-session.json"
EXPECTED = {
    "hit_median_ns": 27_237_825,
    "restore_median_ns": 26_008_896,
    "share_median": 0.954868725889195,
    "hits": 39,
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    raw = SESSION.read_bytes()
    session = json.loads(raw)
    hits = [hit for repetition in session["experiment_two"] for hit in repetition["hits"]]
    if any(hit["decision"] != "Reused" for hit in hits):
        print("a recorded hit is not Reused", flush=True)
        return 1

    runtime = [hit["runtime_ns"] for hit in hits]
    restore = [hit["cas_restore_ns"] for hit in hits]
    share = [hit["restore_share"] for hit in hits]
    summary = session["summary"]["exp2"]
    recomputed = {
        "hits": len(hits),
        "hit_median_ns": statistics.median(runtime),
        "hit_min_ns": min(runtime),
        "hit_max_ns": max(runtime),
        "restore_median_ns": statistics.median(restore),
        "restore_min_ns": min(restore),
        "restore_max_ns": max(restore),
        "share_median": statistics.median(share),
        "share_min": min(share),
        "share_max": max(share),
        "share_of_medians": statistics.median(restore) / statistics.median(runtime),
    }

    print(f"session file sha256 {sha(raw)}")
    print(f"binary sha256       {session['toolchain']['tracejit_sha256']} ({session['toolchain']['tracejit_version']})")
    print(f"hits                {recomputed['hits']} over {len(session['experiment_two'])} repetitions")
    print(
        f"hit runtime ms      median {recomputed['hit_median_ns'] / 1e6:.3f} "
        f"min {recomputed['hit_min_ns'] / 1e6:.3f} max {recomputed['hit_max_ns'] / 1e6:.3f}"
    )
    print(
        f"restore ms          median {recomputed['restore_median_ns'] / 1e6:.3f} "
        f"min {recomputed['restore_min_ns'] / 1e6:.3f} max {recomputed['restore_max_ns'] / 1e6:.3f}"
    )
    print(f"median per-hit restore share {recomputed['share_median']:.4f}")
    print(f"share of the medians         {recomputed['share_of_medians']:.4f}")

    failures = []
    if recomputed["hits"] != EXPECTED["hits"]:
        failures.append(f"hit count {recomputed['hits']} != {EXPECTED['hits']}")
    for key in ("hit_median_ns", "restore_median_ns"):
        if recomputed[key] != EXPECTED[key]:
            failures.append(f"{key} {recomputed[key]} != {EXPECTED[key]}")
    if abs(recomputed["share_median"] - EXPECTED["share_median"]) > 1e-12:
        failures.append(f"share median {recomputed['share_median']} != {EXPECTED['share_median']}")
    # The session's own summary must agree with this recomputation.
    for key, field in (("restore_ns", "restore_median_ns"), ("hit_runtime_ns", "hit_median_ns")):
        declared = summary[key]["median"]
        if declared != recomputed[field]:
            failures.append(f"session summary {key}.median {declared} != recomputed {recomputed[field]}")
    if abs(summary["restore_share"]["median"] - recomputed["share_median"]) > 1e-12:
        failures.append("session summary restore_share.median disagrees with the recomputation")

    payload = {
        "source": {
            "path": "research/tj-exp-002/session.json",
            "commit": "2315803",
            "branch": "research/tj-exp-002-live-session",
            "git_blob": "f1d125e95128e6b7b062938152bb592e349f727b",
            "file_sha256": sha(raw),
            "workload_source": "research/tj-exp-002/workload.c",
            "binary_sha256": session["toolchain"]["tracejit_sha256"],
            "binary_version": session["toolchain"]["tracejit_version"],
        },
        "statistic": (
            "median over 39 hits of the per-hit cas_restore_ns / runtime_ns ratio; the hit and "
            "restore medians are the medians of the same 39 samples"
        ),
        "what_it_supports": (
            "for a 16 MiB output file on this one host, the CAS restore is 95.5 % of a warm hit"
        ),
        "what_it_does_not_support": (
            "not the hit intercept of any cost model (these hits are 24.4-31.3 ms on that host), "
            "and not the trace premium: the same session says X2 - D spans -7.17 to +11.58 ms in "
            "three samples, so it cannot resolve one"
        ),
        "recomputed": recomputed,
        "session_summary": summary,
    }
    (EVIDENCE / "restore_share.json").write_text(json.dumps(payload, indent=2) + "\n")

    if failures:
        print("\nRESTORE SHARE DOES NOT REPRODUCE", flush=True)
        for failure in failures:
            print(f"  {failure}")
        return 1
    print("\nrestore share reproduces from the shipped session data")
    print(f"wrote {EVIDENCE / 'restore_share.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
